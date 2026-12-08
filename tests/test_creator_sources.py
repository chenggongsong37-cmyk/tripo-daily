import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from tripo_daily.cli import collect, select_items
from tripo_daily.core import classify, window_for
from tripo_daily.creator_sources import parse_bluesky_feed, parse_creator_rss, parse_github_issues
from tripo_daily.creators import CREATOR_SECTION
from tripo_daily.storage import build_feishu_card


DAY = "2026-12-04"
WHEN = "2026-12-04T08:00:00+08:00"
OLD = "2026-12-03T08:00:00+08:00"
COMPARISON = "我用同一张参考图分别实测 Tripo H3.5 和 Meshy 7。生成耗时从 65 秒降至 38 秒。"


def test_bluesky_uses_pinned_originals_and_preserves_a_one_sentence_post():
    did = "did:plc:example-author"
    post = {
        "uri": f"at://{did}/app.bsky.feed.post/3abc",
        "author": {"did": did},
        "record": {"text": "我用同一张参考图实测了 Tripo H3.5，模型生成耗时 38 秒。", "createdAt": WHEN},
    }
    payload = {"feed": [
        {"post": post},
        {"post": post, "reason": {"$type": "app.bsky.feed.defs#reasonRepost"}},
        {"post": {**post, "record": {**post["record"], "reply": {}}}},
        {"post": {**post, "author": {"did": "did:plc:someone-else"}}},
    ]}
    posts = parse_bluesky_feed(payload, {"name": "创作者", "creator_did": did})
    assert len(posts) == 1
    item = classify(posts[0])
    assert item.section == CREATOR_SECTION and item.relevance > 0
    assert item.url == f"https://bsky.app/profile/{did}/post/3abc"
    rows = [{**item.__dict__, "published": item.published.isoformat()}]
    card = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert "【KOL/KOC · 创作者】" in card and card.count("模型生成耗时 38 秒") == 1


def test_public_rss_requires_a_pinned_original_link_and_publish_time():
    feed = f"""<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Tripo H3.5 网格对比</title>
        <link href="https://blog.example.com/notes/tripo"/><published>{WHEN}</published>
        <summary>{COMPARISON}</summary>
      </entry>
      <entry><title>旧文重新编辑</title>
        <link href="https://blog.example.com/notes/edited"/><updated>{WHEN}</updated>
        <summary>{COMPARISON}</summary>
      </entry>
      <entry><title>外站转载</title>
        <link href="https://different.example/notes/tripo"/><published>{WHEN}</published>
        <summary>{COMPARISON}</summary>
      </entry>
    </feed>"""
    config = {"creator_author": "作者", "name": "博客订阅", "url": "https://blog.example.com/feed", "creator_path": "/notes/"}
    posts = [classify(item) for item in parse_creator_rss(feed, config)]
    assert [(p.source, p.url) for p in posts] == [("作者", "https://blog.example.com/notes/tripo")]
    assert select_items(posts, *window_for(DAY)) == posts


def test_github_uses_tracked_repository_authors_and_issue_creation_time():
    repository = "Tencent-Hunyuan/Hunyuan3D-2.1"
    issue = {
        "repository_url": f"https://api.github.com/repos/{repository}",
        "number": 1, "title": "Blender import loses UV seams",
        "user": {"login": "mesh-contributor", "type": "User"}, "author_association": "CONTRIBUTOR",
        "created_at": WHEN, "body": "I used Blender for a client project. I found that the mesh lost UV seams.",
    }
    payload = {"items": [
        issue,
        {**issue, "number": 2, "author_association": "NONE"},
        {**issue, "number": 3, "created_at": OLD, "updated_at": WHEN},
        {**issue, "number": 4, "pull_request": {}},
        {**issue, "number": 5, "repository_url": "https://api.github.com/repos/other/repo"},
    ]}
    posts = [
        classify(item)
        for item in parse_github_issues(payload, {"creator_repositories": [repository]})
    ]
    assert [item.url.rsplit("/", 1)[1] for item in posts] == ["1", "3"]
    assert select_items(posts, *window_for(DAY)) == [posts[0]]
    assert posts[0].reason == "竞品｜一手工作流复盘"


def test_youtube_discovery_uses_full_metadata_and_skips_paid_or_weak_results(monkeypatch):
    source = {"name": "YouTube · AI 3D", "adapter": "youtube_search", "query": "Tripo 3D|Meshy 3D"}
    monkeypatch.delenv("YOUTUBE_DATA_API_KEY", raising=False)
    post = Mock()
    monkeypatch.setattr("tripo_daily.cli.requests.get", post)
    assert collect([source], report_day=DAY) == ([], [], 0)
    post.assert_not_called()
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "example-test-key")

    def video(video_id, description=COMPARISON, **metadata):
        return {
            "id": video_id, "status": {"privacyStatus": "public"},
            "snippet": {
                "title": "Tripo H3.5 工具评测", "channelTitle": "新作者", "channelId": "UC" + "A" * 22,
                "publishedAt": WHEN, "description": description,
            },
            **metadata,
        }

    videos = [
        video("current0001"),
        video("current0002", paidProductPlacementDetails={"hasPaidProductPlacement": True}),
        video("current0003", "我用 Tripo 在 Blender 做打印件。导入后出现三处非流形边。"),
        video("current0004", COMPARISON + "使用我的折扣码可领积分。"),
    ]

    def get(url, **options):
        path = urlsplit(url)
        query = parse_qs(path.query)
        if path.path.endswith("/search"):
            assert query["q"] == [source["query"]] and query["type"] == ["video"]
            assert query["publishedAfter"] == [window_for(DAY)[0].isoformat()]
            data = {"items": [{"id": {"videoId": item["id"]}} for item in videos]}
        else:
            assert path.path.endswith("/videos") and "paidProductPlacementDetails" in query["part"][0]
            data = {"items": videos}
        response = Mock(status_code=200, content=json.dumps(data).encode())
        return response

    post.side_effect = get
    posts, failures, ok = collect([source], report_day=DAY)
    assert ok == 1 and not failures and post.call_count == 2
    selected = select_items([classify(item) for item in posts], *window_for(DAY))
    assert [item.url for item in selected] == ["https://www.youtube.com/watch?v=current0001"]
