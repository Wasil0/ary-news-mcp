# ARY News MCP Server

A [Model Context Protocol](https://modelcontextprotocol.io) server that gives AI agents live access to **ARY News** (`arynews.tv`) articles through its WordPress RSS feeds, including per-category feeds.

Once connected, you can ask your agent things like:

- "What are the latest headlines on ARY News?"
- "Show me the latest sports news."
- "Search ARY News for anything about the budget."
- "Give me the full text of the first article and summarise it."

## Tools

| Tool | What it does |
| --- | --- |
| `list_categories` | Lists categories found in the latest feed, with the slug to use elsewhere. |
| `get_latest_posts(limit, category?)` | Newest articles, optionally for one category (e.g. `sports`). |
| `search_posts(query, limit, category?)` | Keyword search over titles and summaries. Every word must match. |
| `get_post_content(url)` | Full article text, fetched from the article page. Works for any arynews.tv article link. |

Each article is returned as structured data: `title`, `link`, `published` (ISO 8601, UTC), `author`, `categories`, `summary`.

## How it works

```
AI agent  <--MCP-->  server.py  --HTTPS-->  https://arynews.tv/feed/
                                            https://arynews.tv/category/<slug>/feed/
```

- Feeds are fetched with `httpx` (async) and parsed with `feedparser`.
- Responses are cached in memory for 5 minutes, so repeated agent calls do not hit the site every time.
- HTML is stripped from summaries and article bodies.
- Network and lookup problems are returned to the agent as clear tool errors (for example, an unknown category suggests calling `list_categories`).
- Category slugs are validated before they are placed in a URL.

## Requirements

- Python 3.11 (developed and tested with 3.11.1)
- Packages pinned in `requirements.txt` (`mcp==2.4.0`, `httpx==0.28.1`, `feedparser==6.0.14`, `beautifulsoup4==4.13.1`, `pydantic==2.14.4`)

The pinned `mcp` version matters: the server imports `MCPServer` from `mcp.server.mcpserver`, which is the MCP Python SDK 2.x API.

## Install

```bash
git clone https://github.com/Wasil0/ary-news-mcp.git
cd ary-news-mcp

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

## Run

**stdio (default)**, for desktop agents that start the server themselves:

```bash
python server.py
```

**HTTP**, for agents that connect by URL:

```bash
# macOS / Linux
MCP_TRANSPORT=streamable-http python server.py

# Windows PowerShell
$env:MCP_TRANSPORT="streamable-http"; python server.py
```

The endpoint is then `http://127.0.0.1:8000/mcp`.

## Test it before connecting an agent

Use the official MCP Inspector:

```bash
npx @modelcontextprotocol/inspector python server.py
```

Open the printed URL, press **Connect**, go to **Tools**, and run `get_latest_posts`.

## Connect an AI agent

### Claude Code

```bash
# stdio
claude mcp add ary-news -- /absolute/path/to/.venv/bin/python /absolute/path/to/server.py

# Windows (PowerShell)
claude mcp add ary-news -- C:\path\to\.venv\Scripts\python.exe C:\path\to\server.py

# or HTTP (server already running)
claude mcp add --transport http ary-news http://127.0.0.1:8000/mcp
```

### Claude Desktop (stdio)

Edit `claude_desktop_config.json` and restart the app:

```json
{
  "mcpServers": {
    "ary-news": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["/absolute/path/to/server.py"]
    }
  }
}
```

On Windows use the venv's `Scripts\python.exe` and double backslashes in the JSON paths.
Use the **absolute** path to the venv's Python so the server finds its installed packages.

### Cursor / VS Code / other MCP clients

Most clients accept the same stdio block shown above in their MCP settings file (`mcp.json`). For clients that support remote servers, point them at `http://127.0.0.1:8000/mcp` after starting the HTTP transport.

### Make it reachable from another machine

Run the HTTP transport, then expose it with a tunnel, for example:

```bash
ngrok http 8000
```

Give the agent the resulting `https://<id>.ngrok-free.app/mcp` URL. Note that this has no authentication, so only share the URL temporarily and for demos.

## Configuration

All optional, set as environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` |
| `ARY_BASE_URL` | `https://arynews.tv` | Site to read feeds from |
| `ARY_CACHE_TTL` | `300` | Cache lifetime in seconds |
| `ARY_TIMEOUT` | `15` | HTTP timeout in seconds |

## Limitations

- RSS only lists the most recent articles, so search and full-text lookup cover **recent** articles, not the full archive.
- `get_post_content` scrapes the article page (`div.post__content`); if ARY changes its page layout, extraction will need updating.
- Category slugs come from WordPress; if `list_categories` shows a name whose slug returns an error, use the slug from the site's own category URL.
- Read-only: the server never writes anywhere.

## Project structure

```
ary-news-mcp/
├── server.py
├── requirements.txt
├── .gitignore
└── README.md
```

## Tested with

- Python: `3.11.1`
- `mcp`: `2.4.0`
- OS: Windows 11
