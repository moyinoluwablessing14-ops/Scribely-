"""Read-only MCP server for Scribely, mounted on the existing FastAPI app at /mcp.

It reads the same in-memory `jobs` dict the website already uses. Nothing here can
create, edit or delete a transcript. The SDK is imported lazily so the pure
functions below can be tested without it.
"""
import hmac
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated
from urllib.parse import urlparse

MAX_WORDS = 8000        # cap per get_transcript response
DEFAULT_WINDOW = 600    # seconds returned when no range is given (10 minutes)
CHAPTER_SECONDS = 1800  # overview marker every 30 minutes
RATE_LIMIT = 60         # requests per minute per IP on /mcp


# ---------- pure helpers (no SDK needed) ----------
def fmt(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def platform_of(url):
    if not url:
        return "Upload"
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("twitch.tv"):
        return "Twitch"
    if host.endswith("kick.com"):
        return "Kick"
    if host.endswith("youtube.com") or host.endswith("youtu.be"):
        return "YouTube"
    return host or "Link"


def _duration(segs):
    return max((s["end"] for s in segs), default=0.0)


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None


def _lookup(jobs, tid):
    job = jobs.get(tid)
    if job is None:
        return None, (f'No transcript with id "{tid}" was found. Call list_transcripts to see valid ids. '
                      "Transcripts are also cleared when the server restarts.")
    status = job.get("status")
    if status == "error":
        return None, f'Transcript "{tid}" failed: {job.get("error", "unknown error")}'
    if status != "done":
        pct = job.get("progress")
        extra = f", {int(pct)}% downloaded" if status == "downloading" and pct else ""
        return None, f'Transcript "{tid}" is still processing (status: {status}{extra}). Try again in a minute.'
    return job, None


def list_items(jobs, limit=20):
    rows = sorted(jobs.items(), key=lambda kv: kv[1].get("created") or 0, reverse=True)[:limit]
    items = []
    for tid, j in rows:
        segs = j.get("segments") or []
        dur = _duration(segs)
        items.append({
            "id": tid,
            "title": j.get("name"),
            "platform": platform_of(j.get("url")),
            "source_url": j.get("url"),
            "duration": fmt(dur) if segs else None,
            "date_created": _iso(j.get("created")),
            "status": j.get("status"),
        })
    return {"count": len(items), "total_available": len(jobs), "transcripts": items}


def get_range(jobs, tid, start=None, end=None, max_words=MAX_WORDS):
    job, err = _lookup(jobs, tid)
    if err:
        return err
    segs = job.get("segments") or []
    total = _duration(segs)
    if not segs:
        return f'Transcript "{tid}" finished but no speech was detected.'
    explicit = start is not None or end is not None
    s = 0.0 if start is None else float(start)
    e = s + DEFAULT_WINDOW if end is None else float(end)
    if s < 0 or e < 0:
        return "start_time and end_time must be zero or greater (in seconds)."
    if e <= s:
        return "end_time must be greater than start_time."
    if s >= total:
        return (f"start_time {int(s)}s is past the end of this transcript, "
                f"which is {fmt(total)} long ({int(total)} seconds).")
    lines, words, last_end, truncated = [], 0, s, False
    for seg in segs:
        if seg["end"] <= s:
            continue
        if seg["start"] >= e:
            break
        w = len(seg["text"].split())
        if lines and words + w > max_words:
            truncated = True
            break
        lines.append(f'[{fmt(seg["start"])}] {seg["text"]}')
        words += w
        last_end = seg["end"]
    shown_end = min(e, total) if not truncated else last_end
    head = f"Transcript {tid}, {fmt(s)} to {fmt(shown_end)} of {fmt(total)}"
    if not lines:
        return f"{head}\n(No speech in this range.)"
    if truncated:
        foot = (f"[Truncated at about {max_words} words. To continue, call get_transcript "
                f"with start_time={int(last_end)}.]")
    elif e < total:
        what = "Showing the requested range" if explicit else "Showing the first 10 minutes"
        foot = (f"[{what}. The transcript is {fmt(total)} long. For the next part, call "
                f"get_transcript with start_time={int(e)} and an end_time in seconds.]")
    else:
        foot = "[End of transcript.]"
    return head + "\n" + "\n".join(lines) + "\n" + foot


def search(jobs, tid, query, max_results=10):
    job, err = _lookup(jobs, tid)
    if err:
        return err
    q = (query or "").strip().lower()
    if not q:
        return "Please provide a non-empty query."
    segs = job.get("segments") or []
    hits = [i for i, s in enumerate(segs) if q in s["text"].lower()]
    if not hits and len(q.split()) > 1:
        words = q.split()
        hits = [i for i, s in enumerate(segs) if all(w in s["text"].lower() for w in words)]
    if not hits:
        return f'No matches for "{query}" in transcript {tid}. Try a shorter or different keyword.'
    out = []
    for i in hits[:max_results]:
        prev = segs[i - 1]["text"] if i > 0 else ""
        nxt = segs[i + 1]["text"] if i + 1 < len(segs) else ""
        out.append(f'[{fmt(segs[i]["start"])}] {prev} >> {segs[i]["text"]} << {nxt}'.strip())
    head = f'{len(out)} of {len(hits)} matches for "{query}" in transcript {tid} (match is between >> and <<):'
    foot = ("[More matches exist. Raise max_results or narrow the query.]" if len(hits) > len(out)
            else "[Use get_transcript with start_time a little before a timestamp to read more.]")
    return head + "\n" + "\n".join(out) + "\n" + foot


def overview(jobs, tid):
    job, err = _lookup(jobs, tid)
    if err:
        return err
    segs = job.get("segments") or []
    total = _duration(segs)
    chapters = []
    for mark in range(0, int(total) + 1, CHAPTER_SECONDS):
        first = next((s for s in segs if s["start"] >= mark), None)
        if first and first["start"] < mark + CHAPTER_SECONDS:
            chapters.append({"at": fmt(mark), "seconds": mark, "first_line": first["text"][:140]})
    return {
        "id": tid,
        "title": job.get("name"),
        "platform": platform_of(job.get("url")),
        "source_url": job.get("url"),
        "language": job.get("language"),
        "date_created": _iso(job.get("created")),
        "duration": fmt(total),
        "duration_seconds": round(total),
        "segments": len(segs),
        "words": sum(len(s["text"].split()) for s in segs),
        "chapters": chapters,
    }


# ---------- MCP wiring ----------
def build_mcp(jobs):
    from mcp.server.fastmcp import FastMCP
    from pydantic import Field

    kwargs = {}
    try:  # the SDK blocks unknown Host headers by default; our public URL needs this off
        from mcp.server.transport_security import TransportSecuritySettings
        kwargs["transport_security"] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    except ImportError:
        pass
    mcp = FastMCP(
        "Scribely",
        instructions=("Read-only access to transcripts of long Twitch and Kick streams with timestamps. "
                      "Start with list_transcripts, then get_transcript_overview, then search_transcript "
                      "or get_transcript for the part you need. Never ask for a whole 10-hour transcript at once."),
        stateless_http=True, json_response=True, streamable_http_path="/mcp", **kwargs)
    tool_kwargs = {}
    try:
        from mcp.types import ToolAnnotations
        tool_kwargs["annotations"] = ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    except ImportError:
        pass
    Tid = Annotated[str, Field(min_length=1, max_length=64, description="Transcript id from list_transcripts")]

    @mcp.tool(**tool_kwargs)
    def list_transcripts(limit: Annotated[int, Field(ge=1, le=100, description="How many to return")] = 20) -> dict:
        """List available transcripts, newest first: id, title, platform (Twitch/Kick), source URL, duration, date created and status."""
        return list_items(jobs, limit)

    @mcp.tool(**tool_kwargs)
    def get_transcript(
        transcript_id: Tid,
        start_time: Annotated[float | None, Field(ge=0, description="Start in seconds. Default 0.")] = None,
        end_time: Annotated[float | None, Field(ge=0, description="End in seconds. Default is start + 600.")] = None,
    ) -> str:
        """Get transcript text with timestamps for one time range. With no range it returns only the first 10 minutes. Long ranges are cut at about 8,000 words and the reply says which start_time to use next."""
        return get_range(jobs, transcript_id, start_time, end_time)

    @mcp.tool(**tool_kwargs)
    def search_transcript(
        transcript_id: Tid,
        query: Annotated[str, Field(min_length=1, max_length=200, description="Keyword or phrase")],
        max_results: Annotated[int, Field(ge=1, le=25)] = 10,
    ) -> str:
        """Find where a keyword or phrase is said. Returns matching passages with timestamps and the lines around them."""
        return search(jobs, transcript_id, query, max_results)

    @mcp.tool(**tool_kwargs)
    def get_transcript_overview(transcript_id: Tid) -> dict:
        """Get metadata plus a short outline: total duration, number of segments, and a marker with the first line every 30 minutes."""
        return overview(jobs, transcript_id)

    return mcp


_hits = defaultdict(deque)


def attach(app, jobs):
    """Add /mcp to the existing FastAPI app without touching its other routes."""
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse

    mcp = build_mcp(jobs)
    mcp_app = mcp.streamable_http_app()
    key = os.environ.get("MCP_API_KEY")
    if not key:
        print("WARNING: MCP_API_KEY is not set, so /mcp is open to anyone who has the URL.", flush=True)

    @app.middleware("http")
    async def mcp_guard(request, call_next):
        if not request.url.path.startswith("/mcp") or request.method == "OPTIONS":
            return await call_next(request)
        fwd = request.headers.get("x-forwarded-for")
        ip = (fwd or (request.client.host if request.client else "?")).split(",")[0].strip()
        now, q = time.time(), _hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return JSONResponse({"error": "Too many requests. Please slow down."},
                                status_code=429, headers={"Retry-After": "30"})
        q.append(now)
        if key:
            got = request.headers.get("authorization", "").encode()
            if not hmac.compare_digest(got, f"Bearer {key}".encode()):
                return JSONResponse({"error": "Missing or invalid bearer token."},
                                    status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
                       allow_headers=["*"], expose_headers=["Mcp-Session-Id"])

    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):
        async with original(a):
            async with mcp.session_manager.run():
                yield

    app.router.lifespan_context = lifespan
    app.mount("/", mcp_app)  # last, so every existing route still wins
    print("MCP server ready at /mcp", flush=True)
