"""Read public creator posts from their original publishing services."""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode, urlsplit

from .core import Item, clean_text, parse_dt, parse_feed
from .creators import BLUESKY_CREATOR_TYPE, GITHUB_CREATOR_TYPE, RSS_CREATOR_TYPE, YOUTUBE_SEARCH_TYPE


def parse_bluesky_feed(payload, source):
    did = source["creator_did"]
    prefix = f"at://{did}/app.bsky.feed.post/"
    author = source.get("creator_author", source["name"])
    items = []
    for entry in payload.get("feed", []):
        post = entry.get("post") or {}
        record = post.get("record") or {}
        uri = post.get("uri") or ""
        if entry.get("reason") or "reply" in record or (post.get("author") or {}).get("did") != did:
            continue
        if not uri.startswith(prefix):
            continue
        key = uri.removeprefix(prefix)
        text = record.get("text") or ""
        published = parse_dt(record.get("createdAt"))
        if re.fullmatch(r"[A-Za-z0-9._~:-]+", key) and text and published:
            visible = clean_text(text)
            first_clause = re.split(r"[。！？，]|(?<=[.!?])\s+", visible, maxsplit=1)[0]
            title = first_clause if len(first_clause) >= 12 else visible
            excerpt = title if len(title) <= 100 else title[:99].rstrip() + "…"
            items.append(Item(
                excerpt, f"https://bsky.app/profile/{did}/post/{key}", author,
                BLUESKY_CREATOR_TYPE, published, text,
            ))
    return items


def parse_github_issues(payload, source):
    repositories = {
        f"https://api.github.com/repos/{repository}".casefold(): repository
        for repository in source["creator_repositories"]
    }
    items = []
    for issue in payload.get("items", []):
        user = issue.get("user") or {}
        repository = repositories.get((issue.get("repository_url") or "").casefold())
        if (
            not repository or "pull_request" in issue or user.get("type") != "User"
            or issue.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR"}
        ):
            continue
        number, author = issue.get("number"), user.get("login")
        title = clean_text(issue.get("title"))
        published = parse_dt(issue.get("created_at"))
        if isinstance(number, int) and number > 0 and author and title and published:
            items.append(Item(
                title, f"https://github.com/{repository}/issues/{number}", author,
                GITHUB_CREATOR_TYPE, published, issue.get("body") or "", attribution=repository,
            ))
    return items


def parse_creator_rss(xml, source):
    author = source.get("creator_author", source["name"])
    host = urlsplit(source["url"]).hostname.removeprefix("www.")
    path = source.get("creator_path", "/")
    items = []
    for post in parse_feed(xml, author, RSS_CREATOR_TYPE):
        try:
            link = urlsplit(post.url)
        except ValueError:
            continue
        if (
            not post.published or not link.hostname or link.scheme not in {"http", "https"}
            or link.username or link.hostname.removeprefix("www.") != host or not link.path.startswith(path)
        ):
            continue
        post.title = clean_text(post.title)
        if not post.title:
            continue
        if post.content and post.content != post.summary:
            post.summary = "\n".join(part for part in (post.summary, post.content) if part)
            post.content = ""
        items.append(post)
    return items


def youtube_search_items(source, start, end, key, read_body):
    """Search within the report window and fetch full descriptions before screening."""
    endpoint = "https://www.googleapis.com/youtube/v3"
    common = {"key": key, "maxResults": 25, "type": "video"}
    search_params = {
        **common, "part": "snippet", "q": source["query"], "order": "date",
        "publishedAfter": start.isoformat(), "publishedBefore": end.isoformat(),
        "fields": "items(id(videoId))",
    }
    hits = json.loads(read_body(f"{endpoint}/search?{urlencode(search_params)}", 6, 1))
    ids = {
        (row.get("id") or {}).get("videoId") or ""
        for row in hits.get("items", [])
    }
    ids = sorted(video_id for video_id in ids if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id))
    if not ids:
        return []
    details = {
        "key": key, "part": "snippet,status,paidProductPlacementDetails", "id": ",".join(ids),
        "fields": "items(id,snippet(channelId,channelTitle,title,description,publishedAt),"
                  "status(privacyStatus),paidProductPlacementDetails(hasPaidProductPlacement))",
    }
    payload = json.loads(read_body(f"{endpoint}/videos?{urlencode(details)}", 6, 1))
    items = []
    for video in payload.get("items", []):
        video_id = video.get("id")
        snippet = video.get("snippet") or {}
        if (
            video_id not in ids or (video.get("status") or {}).get("privacyStatus") != "public"
            or (video.get("paidProductPlacementDetails") or {}).get("hasPaidProductPlacement")
            or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", snippet.get("channelId") or "")
        ):
            continue
        author = clean_text(snippet.get("channelTitle"))
        title = clean_text(snippet.get("title"))
        published = parse_dt(snippet.get("publishedAt"))
        if author and title and published and start <= published < end:
            items.append(Item(
                title, f"https://www.youtube.com/watch?v={video_id}", author, YOUTUBE_SEARCH_TYPE,
                published, snippet.get("description") or "",
            ))
    return items
