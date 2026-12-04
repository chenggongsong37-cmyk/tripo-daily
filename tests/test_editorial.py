from tripo_daily.cli import select_items
from tripo_daily.core import Item, classify, parse_dt, render_report, select_top_stories, window_for
from tripo_daily.storage import build_feishu_card


DAY = "2026-12-04"


def article(title, slug, summary="", **metadata):
    fields = {
        "published": parse_dt("2026-12-04T08:00:00+08:00"),
        "source": "示例媒体",
        "summary": summary,
        **metadata,
    }
    return classify(Item(title, f"https://example.com/{slug}", **fields))


def test_web_and_feishu_highlight_substantive_in_window_progress(monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDER", "builtin")
    start, end = window_for(DAY)
    candidates = [
        article("车企完成机器人业务融资", "robotics-funding", "融资 9 亿美元，将用于人形机器人生产。"),
        article("零售商部署人形机器人运营便利店", "deployment", "项目覆盖 10 家门店。"),
        article("研究 Agent 改善 10 项基准表现", "evaluation", "团队发布了研究 Agent 的量化评测结果。"),
        article("AI 芯片服务商获债务融资采购算力", "compute", "企业获得 10 亿美元债务融资，用于采购 GPU。"),
        article("音乐出版商就 AI 训练数据提起版权诉讼", "lawsuit", "出版商指控研究机构未经许可使用受版权保护的资料。"),
        article("Tripo AI 发布网格编辑功能", "tripo", "新功能已支持线框编辑。", section="priority_media", attribution="示例频道"),
        article("Meshy 发布旧版材质编辑器", "stale", published=parse_dt("2026-12-03T08:00:00+08:00")),
        article("Meshy 展位预告", "booth", "Meshy 将参展，现场将展示已经发布的功能。"),
        article("车企发布新一代 AI 芯片座舱", "car", section="priority_media"),
        article("零售品牌完成大额融资", "unrelated", section="priority_media",
                content="公司为门店扩张完成了新一轮融资。" * 30 + "报道后段也提到 Meshy 和机器人业务。"),
        article("IF 创新大会参会指南", "guide", "两天议程里将讨论三维资产工具。", section="priority_media"),
    ]
    chosen = select_items(candidates, start, end)
    highlights = select_top_stories(chosen, start=start, end=end)
    assert [item.url.rsplit("/", 1)[1] for item in highlights] == [
        "tripo", "deployment", "evaluation", "lawsuit", "compute",
    ]
    assert candidates[0] in chosen  # Specific robotics financing remains eligible.
    assert candidates[9] in chosen and candidates[9].competitor is None
    assert candidates[10] in chosen  # Priority-media monitoring still includes the source entry.

    report = render_report(DAY, start, end, chosen, {})
    web_highlights = report.split("## 今日要点", 1)[1].split("## 自身动态", 1)[0]
    rows = [{**item.__dict__, "published": item.published.isoformat()} for item in chosen]
    push = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert web_highlights.count("https://example.com/") == 5
    assert push.count("https://example.com/") == 6
    assert sorted(highlights, key=lambda item: web_highlights.index(item.url)) == highlights
    ordered_push = highlights + [candidates[0]]
    assert sorted(ordered_push, key=lambda item: push.index(item.url)) == ordered_push
    assert "【示例频道】" in web_highlights and "【示例频道】" in push
    assert "项目覆盖 10 家门店。" in push


def test_daily_news_pool_keeps_candidates_beyond_the_website_limit():
    start, end = window_for(DAY)
    stories = [
        article("Tripo AI 发布网格编辑功能", "mesh"),
        article("人形机器人部署 10 家零售门店", "robots"),
        article("研究 Agent 改善 10 项基准表现", "benchmarks"),
        article("出版商就 AI 训练数据提起版权诉讼", "copyright"),
        article("算力服务商获得债务融资并采购芯片", "compute"),
        article("Meshy 推出可独立编辑的模型分件功能", "parts"),
    ]
    newer = article("行业观点", "commentary", "本文讨论 AI 3D 的行业背景。",
                    published=parse_dt("2026-12-04T09:00:00+08:00"))
    chosen = select_items([newer, *stories], start, end, limit=6)
    assert {item.url for item in chosen} == {item.url for item in stories}


def test_topic_keeps_an_in_window_original_over_google_redirects_and_later_reprints():
    start, end = window_for(DAY)
    original = article("Meshy 发布三维生成接口", "original", "本次发布支持批量调用。", published=start)
    aggregator = classify(Item(
        original.title, "https://news.google.com/rss/articles/duplicate", "聚合来源",
        published=parse_dt("2026-12-04T09:00:00+08:00"),
    ))
    later = article(original.title, "later-reprint", published=end)
    unrelated = article("出版商发布版权创作指南", "copyright-without-ai", section="priority_media")
    assert select_top_stories([aggregator, later, unrelated], start=start, end=end) == []

    chosen = select_items([original, aggregator, later, unrelated], start, end, limit=1)
    assert select_top_stories(chosen, start=start, end=end) == [original]
    assert [i["url"] for i in original.related_articles] == [aggregator.url]


def test_priority_media_uses_original_rss_when_google_news_repeats_a_headline():
    start, end = window_for(DAY)
    official = article("Agent 新版上线自主支付功能", "official", section="priority_media", attribution="示例频道")
    discovery = classify(Item(
        f"{official.title} - 示例频道", "https://news.google.com/rss/articles/same-article", "Google News",
        published=parse_dt("2026-12-04T09:00:00+08:00"), section="priority_media", attribution="示例频道",
    ))
    assert select_items([discovery, official], start, end) == [official]
