"""ARY News MCP server.

Exposes ARY News (arynews.tv) WordPress RSS feeds, including per-category
feeds, as tools that any MCP-compatible AI agent can call.

Tools
-----
list_categories    Discover category names/slugs seen in the latest feed.
get_latest_posts   Latest articles, optionally for one category.
search_posts       Keyword search (all words must match) over recent articles.
get_post_content   Full text of an article, fetched from its page.

Run
---
    python server.py                      # stdio  (Claude Desktop, Claude Code, ...)
    MCP_TRANSPORT=streamable-http python server.py   # HTTP at http://127.0.0.1:8000/mcp
"""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timezone
from typing import Annotated

import feedparser
import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# --------------------------------------------------------------------------
# Configuration (all overridable through environment variables)
# --------------------------------------------------------------------------
BASE_URL = os.getenv("ARY_BASE_URL", "https://arynews.tv").rstrip("/")
CACHE_TTL = int(os.getenv("ARY_CACHE_TTL", "300"))  # seconds
REQUEST_TIMEOUT = float(os.getenv("ARY_TIMEOUT", "15"))
MAX_LIMIT = 50
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ARYNewsMCP/1.0)"}

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

mcp = MCPServer("ary-news")

# url -> (monotonic timestamp, parsed feed)
_cache: dict[str, tuple[float, feedparser.FeedParserDict]] = {}


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------
class Post(BaseModel):
    title: str
    link: str
    published: str | None = Field(None, description="ISO 8601 timestamp (UTC)")
    author: str | None = None
    categories: list[str] = Field(default_factory=list)
    summary: str = ""


class PostWithContent(Post):
    content: str = Field("", description="Full article text with HTML removed")


class Category(BaseModel):
    name: str
    slug: str = Field(description="Pass this as the `category` argument")
    posts_in_latest_feed: int


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def clean(raw: str | None) -> str:
    """Strip HTML tags/entities and collapse whitespace."""
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug


def feed_url(category: str | None) -> str:
    if not category:
        return f"{BASE_URL}/feed/"
    slug = slugify(category)
    if not SLUG_RE.match(slug):
        raise ToolError(f"Invalid category: {category!r}")
    return f"{BASE_URL}/category/{slug}/feed/"


def iso_date(entry) -> str | None:
    parsed = entry.get("published_parsed")
    if not parsed:
        return entry.get("published") or None
    return datetime(*parsed[:6], tzinfo=timezone.utc).isoformat()


def to_post(entry) -> Post:
    return Post(
        title=clean(entry.get("title")),
        link=entry.get("link", ""),
        published=iso_date(entry),
        author=entry.get("author") or None,
        categories=[t.term for t in entry.get("tags", []) if t.get("term")],
        summary=clean(entry.get("summary")),
    )


async def fetch_feed(category: str | None = None) -> feedparser.FeedParserDict:
    """Fetch and parse a feed, with a small in-memory TTL cache."""
    url = feed_url(category)
    cached = _cache.get(url)
    if cached and time.monotonic() - cached[0] < CACHE_TTL:
        return cached[1]

    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT, follow_redirects=True, headers=HEADERS
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 404 and category:
            raise ToolError(
                f"Category {category!r} was not found. "
                "Call list_categories to see valid category slugs."
            ) from exc
        raise ToolError(f"ARY News feed returned HTTP {code}") from exc
    except httpx.HTTPError as exc:
        raise ToolError(f"Could not reach the ARY News feed: {exc}") from exc

    feed = feedparser.parse(response.content)
    if feed.bozo and not feed.entries:
        raise ToolError("The feed response could not be parsed as RSS/Atom.")
    if category and not feed.entries:  # WordPress answers 200 with an empty feed for unknown slugs
        raise ToolError(
            f"Category {category!r} has no posts or does not exist. "
            "Call list_categories to see valid category slugs."
        )

    _cache[url] = (time.monotonic(), feed)
    return feed


Limit = Annotated[
    int, Field(ge=1, le=MAX_LIMIT, description=f"Number of results (1-{MAX_LIMIT})")
]
CategoryArg = Annotated[
    str | None,
    Field(
        description=(
            "Optional category slug, e.g. 'sports' or 'entertainment'. "
            "Use list_categories to discover valid values."
        )
    ),
]


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
@mcp.tool()
async def list_categories() -> list[Category]:
    """List the news categories that appear in the latest ARY News feed,
    with the slug to use as the `category` argument in the other tools."""
    feed = await fetch_feed()
    counts: dict[str, int] = {}
    for entry in feed.entries:
        for tag in entry.get("tags", []):
            term = tag.get("term")
            if term:
                counts[term] = counts.get(term, 0) + 1
    return [
        Category(name=name, slug=slugify(name), posts_in_latest_feed=n)
        for name, n in sorted(counts.items(), key=lambda kv: -kv[1])
    ]


@mcp.tool()
async def get_latest_posts(limit: Limit = 10, category: CategoryArg = None) -> list[Post]:
    """Get the latest ARY News articles, newest first.
    Optionally restrict to a single category."""
    feed = await fetch_feed(category)
    return [to_post(e) for e in feed.entries[:limit]]


@mcp.tool()
async def search_posts(
    query: Annotated[str, Field(min_length=1, description="Keywords, e.g. 'budget' or 'karachi rain'")],
    limit: Limit = 5,
    category: CategoryArg = None,
) -> list[Post]:
    """Search recent ARY News article titles and summaries.
    Every word in the query must appear (case-insensitive). Only articles
    currently in the feed are searched, not the whole archive."""
    feed = await fetch_feed(category)
    terms = query.lower().split()
    results: list[Post] = []
    for entry in feed.entries:
        haystack = f"{clean(entry.get('title'))} {clean(entry.get('summary'))}".lower()
        if all(term in haystack for term in terms):
            results.append(to_post(entry))
            if len(results) >= limit:
                break
    return results


@mcp.tool()
async def get_post_content(
    url: Annotated[str, Field(description="Article link, as returned by the other tools")],
) -> PostWithContent:
    """Get the full text of an ARY News article from its link (any article
    on the site, not only ones in the latest feed)."""
    if not url.startswith(BASE_URL + "/"):
        raise ToolError(f"Only {BASE_URL} article links are supported.")
    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT, follow_redirects=True, headers=HEADERS
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ToolError(f"Article page returned HTTP {exc.response.status_code}.") from exc
    except httpx.HTTPError as exc:
        raise ToolError(f"Could not reach the article page: {exc}") from exc

    soup = BeautifulSoup(response.text, "html.parser")
    body = soup.select_one("div.post__content")
    if body is None:
        raise ToolError("Could not find article text on that page (is it an article link?).")
    for junk in body(["script", "style", "iframe", "figure", "aside"]):
        junk.decompose()
    paragraphs = [p.get_text(" ", strip=True) for p in body.find_all("p")]
    h1 = soup.find("h1")
    cats = [a.get_text(strip=True) for a in soup.select("a.post-category")]
    # Feed metadata (date, author) is best-effort: the article may have left the feed.
    entry = next((e for e in (await fetch_feed()).entries if e.get("link") == url), None)
    meta = to_post(entry).model_dump() if entry else {"link": url, "categories": cats}
    meta["title"] = h1.get_text(" ", strip=True) if h1 else meta.get("title", "")
    return PostWithContent(**{"title": "", "link": url, **meta},
                           content="\n\n".join(p for p in paragraphs if p))


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def main() -> None:
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    if transport == "stdio":
        mcp.run()
    else:
        mcp.run(transport=transport)


if __name__ == "__main__":
    main()
