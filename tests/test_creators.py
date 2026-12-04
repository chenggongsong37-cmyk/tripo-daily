from io import BytesIO

from openpyxl import load_workbook

from tripo_daily.cli import select_items
from tripo_daily.core import (
    Item, classify, export_xlsx, parse_creator_feed, parse_dt, render_report, select_top_stories, window_for,
)
from tripo_daily.creators import CREATOR_SECTION, CREATOR_SOURCE_TYPE
from tripo_daily.storage import build_feishu_card


DAY = "2026-12-04"
WHEN = "2026-12-04T08:00:00+08:00"
CHANNEL = "UC" + "A" * 22
COMPARISON = "我用同一张参考图对比 Tripo H3.5 和 Meshy 7。在 Blender 中修补网格的耗时从 65 秒降至 38 秒。"


def creator_post(index, title, description, author="工作流创作者", published=WHEN):
    return classify(Item(
        title, f"https://www.youtube.com/watch?v=creator{index:04d}", author,
        CREATOR_SOURCE_TYPE, parse_dt(published), description,
    ))


def test_creator_feed_uses_original_video_and_publish_time_from_the_pinned_channel():
    def entry(video_id, channel, published):
        return f"""
        <entry>
          <yt:videoId>{video_id}</yt:videoId><yt:channelId>{channel}</yt:channelId>
          <title>Tripo H3.5 网格实测</title><link href="https://example.com/not-the-video"/>
          <published>{published}</published><updated>{WHEN}</updated>
          <media:group><media:description>{COMPARISON}</media:description></media:group>
        </entry>"""

    body = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/">
        <id>yt:channel:{CHANNEL[2:]}</id>
        {entry("current0001", CHANNEL, WHEN)}
        {entry("oldvideo001", CHANNEL, "2026-12-03T08:00:00+08:00")}
        {entry("updated0001", CHANNEL, "")}
        {entry("foreign0001", "UC" + "B" * 22, WHEN)}
    </feed>"""
    posts = [classify(post) for post in parse_creator_feed(body, "核验频道", CHANNEL)]
    assert [post.url for post in posts] == [
        "https://www.youtube.com/watch?v=current0001", "https://www.youtube.com/watch?v=oldvideo001",
    ]
    assert select_items(posts, *window_for(DAY)) == [posts[0]]


def test_creator_evidence_filters_out_promotion_reposts_rumors_and_generic_demos():
    candidates = [
        creator_post(1, "Tripo H3.5 对比 Meshy", COMPARISON),
        creator_post(2, "Meshy 资产接入打印流程的复盘",
                     "我用 Meshy 在 Blender 中做打印件。导入 GLB 后出现三处非流形边，修复后才通过切片。"),
        creator_post(3, "图生三维实测中的材质兼容性",
                     "我用同一张参考图生成资产。导出后，结果丢失了两处材质接缝。"),
        creator_post(4, "Tripo H3.5 测评", COMPARISON + "使用折扣码可领取积分。"),
        creator_post(5, "Meshy 热门实测", "授权转载。" + COMPARISON),
        creator_post(6, "Tripo H3.5 下周发布功能的传闻", COMPARISON),
        creator_post(7, "Tripo 快速上手", "我用 Tripo 在 Blender 里导出了 GLB。"),
        creator_post(8, "Meshy 爆红！", "视频获得 50 万播放，模型看上去很酷。"),
        creator_post(9, "Rodin 雕塑翻模记录", "我用 Blender 建模。修复了两处自交，导出的 GLB 通过切片。"),
        creator_post(10, "Tripo H3.5 测评章节", "我用同一张参考图做比较。\n03:55 渲染失败，耗时 30 秒"),
    ]
    assert [post.reason for post in candidates[:3]] == [
        "Tripo/VAST 与竞品｜同条件实测", "竞品｜一手工作流复盘", "AI 3D 行业｜同条件实测",
    ]
    assert all(post.section == CREATOR_SECTION and post.relevance == 0 for post in candidates[3:])


def test_creator_observations_are_attributed_and_card_includes_at_most_one(monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDER", "builtin")
    first = creator_post(1, "H3.5 和 Meshy 7 的网格清理对比", COMPARISON, "作者甲")
    same_author = creator_post(
        2, "Tripo Maker 打印件交付", "我用 Tripo Maker 在 Blender 做资产，导入 GLB 后出现漏面。", "作者甲",
    )
    second = creator_post(
        3, "Meshy 到 Godot 的材质回归", "我用 Meshy 在 Godot 做场景。导出后丢失了一处 UV 接缝。", "作者乙",
    )
    third = creator_post(
        4, "图生三维道具渲染的复盘", "我在 Unity 中制作图生三维的游戏道具。导入 FBX 后出现非流形边。", "作者丙",
    )
    fourth = creator_post(
        5, "EdenLive 用于场景预览的经验", "我在 ComfyUI 中试了 EdenLive。结果丢失了 UV 接缝。", "作者丁",
    )
    official = classify(Item("Tripo AI 发布新 API", "https://example.com/official", "媒体", published=parse_dt(WHEN)))
    manual = classify(Item(
        "Meshy 发布三维生成接口", "https://weibo.com/123/post", "人工录入",
        "社交媒体公开线索", parse_dt(WHEN), COMPARISON,
    ))
    start, end = window_for(DAY)
    chosen = select_items([same_author, first, second, third, fourth, official, manual], start, end)
    assert [item for item in chosen if item.section == CREATOR_SECTION] == [first, second, third]
    assert [item for item in select_top_stories(chosen, start=start, end=end) if item.section == CREATOR_SECTION] == [first]

    report = render_report(DAY, start, end, chosen, {})
    observations = report.split("## KOL/KOC 观察", 1)[1].split("## 国际与国家级重大事件", 1)[0]
    assert "作者甲" in observations and "38 秒" in observations
    assert "作者丁" not in observations and "人工录入" not in observations
    rows = [{**item.__dict__, "published": item.published.isoformat()} for item in chosen]
    card = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert card.count("【KOL/KOC · ") == 1 and "【KOL/KOC · 作者甲】" in card
    assert "65 秒降至 38 秒" in card and manual.url not in card

    sheet = load_workbook(BytesIO(export_xlsx(chosen, DAY)), read_only=True).worksheets[0]
    assert any(row[0] == "作者甲" and row[6] == "KOL/KOC 观察" for row in sheet.values)
