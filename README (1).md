# Scribely

Transcribes Twitch and Kick videos (and uploaded files) into text with timestamps. Built for up to 10 hours of audio.

## Remote MCP server (read-only)

AI apps such as Claude and ChatGPT can connect to `https://YOUR-SITE/mcp` and read transcripts in chat.
It reuses the site's existing in-memory `jobs` store, so it adds no database. Nothing can be created, edited or deleted through it.

### Tools
| Tool | What it does |
|---|---|
| `list_transcripts(limit=20)` | id, title, platform, source URL, duration, date created, status |
| `get_transcript(transcript_id, start_time?, end_time?)` | Text with timestamps for a range. No range = first 10 minutes. Capped at about 8,000 words; the reply says which `start_time` to use next. |
| `search_transcript(transcript_id, query, max_results=10)` | Matching passages with timestamps and the lines around them |
| `get_transcript_overview(transcript_id)` | Duration, segment count, and the first line every 30 minutes |

Bad ids and unfinished transcripts return a plain-English message, not an error.

### Environment variables
| Name | Needed | Notes |
|---|---|---|
| `DEEPGRAM_API_KEY` | yes | Speech-to-text key (already set on Render) |
| `MCP_API_KEY` | no | If set, `/mcp` requires `Authorization: Bearer <value>`. If not set, `/mcp` is open and a warning is logged. |

Claude can send a fixed header (Request headers in the connector dialog), but header names are reviewed by Anthropic and ChatGPT's custom connectors offer OAuth or no authentication, so leave `MCP_API_KEY` unset when connecting ChatGPT.

### Run locally
```
pip install -r requirements.txt
DEEPGRAM_API_KEY=test uvicorn main:app --port 8000
```
MCP endpoint: `http://localhost:8000/mcp`

### Test
```
python tests/test_mcp_server.py        # logic tests, no SDK needed
npx @modelcontextprotocol/inspector    # then choose "Streamable HTTP" and enter http://localhost:8000/mcp
python smoke_test.py https://YOUR-SITE.onrender.com   # against a deployed server
```

### Deploy
Commit to GitHub and Render rebuilds automatically. `/mcp` is not a web page, so check it with `smoke_test.py` or by adding the connector in Claude or ChatGPT (see the Connect to AI section on the site).

### Limits
- Transcripts live in server memory, so they disappear when the free Render server restarts or sleeps.
- The site has no accounts, so anyone with the `/mcp` URL can read every transcript on the server.
- Rate limit: 60 requests per minute per IP on `/mcp`.
