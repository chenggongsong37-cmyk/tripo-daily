import base64
import hashlib
import hmac
from unittest.mock import Mock

import pytest
from requests import Request, Timeout

from tripo_daily.storage import build_feishu_card, send_feishu


DAY = "2026-12-04"


def story(title, slug, summary="", **metadata):
    return {
        "title": title,
        "url": f"https://example.com/{slug}",
        "source": "示例媒体",
        "published": "2026-12-04T08:00:00+08:00",
        "summary": summary,
        **metadata,
    }


def test_push_prioritizes_relevant_topics_and_includes_one_source_sentence(monkeypatch):
    rows = [
        story(f"Celebrity interview {n}", f"gossip-{n}", section="priority_media")
        for n in range(5)
    ] + [
        story(
            "PICO 新头显上市", "headset", "这款头显增加了两款机身配色。",
            content="报道末尾还提到 Tripo AI 3D。", section="self",
        ),
        story("Meshy 更新三维生成工具", "meshy-reprint"),
        story(
            "Meshy 更新三维生成工具", "meshy",
            "Meshy 更新三维生成工具，新增材质编辑功能。更多细节见原文。",
        ),
        story(
            "Tripo AI 发布新功能 [测试版]", "tripo(p2)",
            "Tripo AI P2.0 新增四边面网格导出，可用于游戏资产制作。第二句不进入播报。",
        ),
        story("VAST 发布旧版工具", "yesterday", published="2026-12-02T08:00:00+08:00"),
        story("Tripo AI 发布待核验功能", "unverified", verified=False),
    ]

    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "https://example.invalid/feishu")
    monkeypatch.delenv("FEISHU_SIGNING_SECRET", raising=False)
    post = Mock()
    post.return_value.json.return_value = {"code": 0}
    monkeypatch.setattr("tripo_daily.storage.requests.post", post)

    assert send_feishu(DAY, {"ok": 12, "failed": 1}, rows)
    post.assert_called_once()
    card = post.call_args.kwargs["json"]["card"]
    text = card["elements"][0]["content"]
    assert "**1. 【示例媒体】 [Tripo AI 发布新功能" in text
    assert "https://example.com/tripo%28p2%29" in text
    assert "Tripo AI P2.0 新增四边面网格导出，可用于游戏资产制作。" in text
    assert "第二句不进入播报" not in text
    assert text.count("https://example.com/meshy") == 1
    assert "Meshy 更新三维生成工具，新增材质编辑功能。" in text
    assert all(word not in text for word in ("Celebrity", "PICO", "yesterday", "unverified"))
    assert "查看完整日报" in text


def test_digest_caps_the_count_and_marks_missing_public_details():
    rows = [
        story("三启万物发布测试工作台", "workspace"),
        story("Tripo AI 推出手机扫描功能", "scanner"),
        story("JuJuBit 更新雕塑打印管线", "printing"),
        story("Meshy 更新贴图处理", "texture"),
        story("腾讯混元新增批量渲染服务", "rendering"),
        story("Deemos 发布场景重建模型", "reconstruction"),
        story("阿里 Happy Horse 推出游戏资产导入工具", "game-import"),
        story("Project Eden adds scene physics previews", "physics"),
        story("Tripo Maker 上线网页编辑器", "browser-editor"),
        story("Hyper3D 新增立体贴花接口", "decals"),
        story("监管机构发布 AI 训练数据版权规则", "policy"),
    ]
    text = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert text.count("https://example.com/") == 10
    assert "**10. " in text
    assert "公开来源仅提供标题，详细内容待核验。" in text
    assert "Only the headline is available from the public source." in text
    assert "https://example.com/policy" not in text


def test_signed_card_fits_feishu_request_limit_with_long_links(monkeypatch):
    webhook = "https://example.invalid/feishu"
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", webhook)
    monkeypatch.setenv("FEISHU_SIGNING_SECRET", "test-secret")
    post = Mock()
    post.return_value.json.return_value = {"code": 0}
    monkeypatch.setattr("tripo_daily.storage.requests.post", post)
    rows = [
        story("Tripo AI 发布材质编辑器", "oversized/" + "x" * 21_000),
        story("三启万物推出可批处理的网格插件", "long/" + "x" * 18_500),
        story("VAST 发布三维模型在线转换器", "overflow/" + "x" * 2_500),
        story("JuJuBit 新增模型打印预检", "short"),
    ]

    assert send_feishu(DAY, {}, rows)
    payload = post.call_args.kwargs["json"]
    assert len(Request("POST", webhook, json=payload).prepare().body) <= 20_000
    text = payload["card"]["elements"][0]["content"]
    assert "example.com/long/" in text and "**2. 【示例媒体】 [JuJuBit" in text
    assert "example.com/oversized/" not in text and "example.com/overflow/" not in text
    assert "查看完整日报" in text


def test_digest_reports_when_no_relevant_story_is_found():
    rows = [story("法式餐厅菜单更新", "menu", section="priority_media")]
    text = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert "暂无符合重点标准的可核验动态" in text
    assert "https://example.com/menu" not in text


def test_daily_digest_posts_once_to_each_group_with_its_own_signature(monkeypatch):
    destinations = {
        "https://example.invalid/original": "original-test-secret",
        "https://example.invalid/secondary": "secondary-test-secret",
    }
    for name, value in {
        "FEISHU_WEBHOOK_URL": "https://example.invalid/original",
        "FEISHU_SIGNING_SECRET": "original-test-secret",
        "FEISHU_SECONDARY_WEBHOOK_URL": "https://example.invalid/secondary",
        "FEISHU_SECONDARY_SIGNING_SECRET": "secondary-test-secret",
    }.items():
        monkeypatch.setenv(name, value)
    post = Mock()
    post.return_value.json.return_value = {"code": 0}
    monkeypatch.setattr("tripo_daily.storage.requests.post", post)

    assert send_feishu(DAY, {}, [])
    assert post.call_count == 2
    sent = {call.args[0]: call.kwargs["json"] for call in post.call_args_list}
    assert set(sent) == set(destinations)
    assert sent["https://example.invalid/secondary"]["card"] == sent["https://example.invalid/original"]["card"]
    for url, secret in destinations.items():
        key = f"{sent[url]['timestamp']}\n{secret}".encode()
        signature = base64.b64encode(hmac.new(key, digestmod=hashlib.sha256).digest()).decode()
        assert sent[url]["sign"] == signature

    post.reset_mock()
    assert send_feishu(DAY, {}, [], group="secondary")
    post.assert_called_once()
    assert post.call_args.args[0] == "https://example.invalid/secondary"


def test_one_group_failure_does_not_prevent_delivery_to_the_other(monkeypatch):
    primary, secondary = "https://example.invalid/original", "https://example.invalid/secondary"
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", primary)
    monkeypatch.setenv("FEISHU_SECONDARY_WEBHOOK_URL", secondary)
    successful = Mock()
    successful.json.return_value = {"code": 0}

    def post_to_group(url, **kwargs):
        if url == primary:
            raise Timeout(url)
        return successful

    post = Mock(side_effect=post_to_group)
    monkeypatch.setattr("tripo_daily.storage.requests.post", post)

    with pytest.raises(RuntimeError, match=r"default.*Timeout") as error:
        send_feishu(DAY, {}, [])
    assert primary not in str(error.value)
    assert {call.args[0] for call in post.call_args_list} == {primary, secondary}


def test_digest_keeps_each_brief_in_its_source_language():
    english = "The researchers test interactive world models over several minutes to one hour."
    chinese = "团队公开了三维网格修补的测试结果。"
    rows = [
        story("WBench for interactive world models", "wbench", english + " A second detail follows."),
        story("Tripo AI 发布网格修补工具", "mesh-repair", chinese + "另附使用说明。"),
    ]

    text = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert "[WBench for interactive world models](https://example.com/wbench)" in text
    assert english in text and chinese in text
    assert "A second detail follows" not in text and "另附使用说明" not in text


def test_digest_preserves_original_terms_in_mixed_language_brief():
    original = "NVIDIA comments on 出口管制 and its plans to comply with the rules."
    rows = [story("NVIDIA comments as new AI chip export controls restrict sales", "export-controls", original)]

    text = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert original in text
