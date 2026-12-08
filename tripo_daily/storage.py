"""Optional Supabase persistence and Feishu delivery via public REST APIs."""
from __future__ import annotations
import base64
import hashlib
import hmac
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import quote

import requests

from .core import (
    Item, classify, clean_editorial_boilerplate, clean_text, parse_dt, select_top_stories, window_for,
)
from .creators import CREATOR_SECTION
from .editorial import FEISHU_HIGHLIGHT_LIMIT

FEISHU_DESTINATIONS = {
    "default": ("FEISHU_WEBHOOK_URL", "FEISHU_SIGNING_SECRET"),
    "secondary": ("FEISHU_SECONDARY_WEBHOOK_URL", "FEISHU_SECONDARY_SIGNING_SECRET"),
}

def configured(): return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY"))

def _headers(prefer="return=representation"):
    key=os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    return {"apikey":key,"Authorization":f"Bearer {key}","Content-Type":"application/json","Prefer":prefer}

def save_report(day, markdown, html, status, items):
    if not configured(): return False
    payload={"report_date":str(day),"markdown":markdown,"html":html,"status":status,"items":items,"generated_at":datetime.utcnow().isoformat()+"Z"}
    url=os.environ["SUPABASE_URL"].rstrip("/")+"/rest/v1/daily_reports?on_conflict=report_date"
    r=requests.post(url,headers=_headers("resolution=merge-duplicates,return=minimal"),data=json.dumps(payload,ensure_ascii=False),timeout=8); r.raise_for_status(); return True

def latest_report():
    if not configured(): return None
    url=os.environ["SUPABASE_URL"].rstrip("/")+"/rest/v1/daily_reports?select=*&order=report_date.desc&limit=1"
    r=requests.get(url,headers=_headers(),timeout=6); r.raise_for_status(); rows=r.json(); return rows[0] if rows else None

_FEISHU_CARD_BYTE_LIMIT = 20_000 - 128  # Leave room for the webhook timestamp and signature.
_HAN = re.compile(r"[\u4e00-\u9fff]")
_SENTENCE_BREAK = re.compile(r"(?<=[。！？])\s*|(?<!\b[A-Z]\.)(?<=[.!?])\s+")
_PROMO_STARTS = (
    "作者：", "编辑：", "点开这篇", "点击阅读", "阅读全文", "更多细节", "欢迎关注", "扫码",
    "read more", "continue reading", "click here", "subscribe", "follow us",
)


def _article_brief(item: Item) -> str:
    """Use one sentence in the language of the public source."""
    title = item.title.casefold().rstrip("。.!！")
    excerpts = (item.content,) if item.section == CREATOR_SECTION else (item.summary, item.content)
    for raw in excerpts:
        text = clean_editorial_boilerplate(raw)
        for sentence in _SENTENCE_BREAK.split(text):
            sentence = sentence.strip()
            if (
                len(sentence) < 12
                or sentence.endswith(("?", "？"))
                or (item.section != CREATOR_SECTION and sentence.casefold().rstrip("。.!！") == title)
                or sentence.casefold().startswith(_PROMO_STARTS)
            ):
                continue
            if len(sentence) > 180:
                excerpt = sentence[:179]
                # End a long excerpt at a clause or word break if possible.
                cut = max(excerpt.rfind(mark) for mark in "，；,; ")
                return (excerpt[:cut] if cut >= 90 else excerpt).rstrip() + "…"
            return sentence
    if _HAN.search(item.title):
        return "公开来源仅提供标题，详细内容待核验。"
    return "Only the headline is available from the public source."


def _feishu_highlights(day, rows):
    start, end = window_for(day)
    candidates = []
    for row in rows:
        article = Item(
            title=clean_text(row.get("title")),
            url=row.get("url") or "",
            source=row.get("source") or "",
            source_type=row.get("source_type") or "媒体报道",
            published=parse_dt(row.get("published")),
            verified=row.get("verified", True),
            summary=row.get("summary") or "",
            content=row.get("content") or "",
            attribution=row.get("attribution") or "",
            section=row.get("section") or "industry",
            paywall=bool(row.get("paywall")),
            paper_stage=row.get("paper_stage") or "",
            paper_venue=row.get("paper_venue") or "",
            paper_date_only=bool(row.get("paper_date_only")),
            paper_resources=row.get("paper_resources") or [],
            paper_upvotes=row.get("paper_upvotes") or 0,
        )
        if article.title:
            candidates.append(classify(article))

    return select_top_stories(candidates, limit=FEISHU_HIGHLIGHT_LIMIT, start=start, end=end)


def _feishu_markdown_text(text: str) -> str:
    return re.sub(r"([\\`*_\[\]~])", r"\\\1", html.escape(text, quote=False))


def build_feishu_card(day, status, items):
    highlights = _feishu_highlights(day, items)
    blocks = ["**今日重点**"]
    footer = [
        f"采集状态：成功 {status.get('ok', 0)}，失败 {status.get('failed', 0)}，入选 {len(items)}",
        "[查看完整日报](https://tripo-daily.vercel.app/)",
    ]
    markdown = {"tag": "markdown", "content": ""}
    message = {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text", "content": f"{day} Tripo AI 舆情日报"}, "template": "blue"},
            "elements": [markdown],
        },
    }
    for item in highlights:
        brief = _article_brief(item)
        title = _feishu_markdown_text(item.title)
        url = quote(item.url, safe=":/?#[]@!$&'*+,;=%~")
        source = _feishu_markdown_text(item.attribution or item.source)
        stage = {"published": "【论文·正式发表】 ", "preprint": "【论文·预印本】 "}.get(
            item.paper_stage, f"【{source}】 " if source else "",
        )
        if item.section == CREATOR_SECTION:
            stage = f"【KOL/KOC · {_feishu_markdown_text(item.source)}】 "
        block = f"**{len(blocks)}. {stage}[{title}]({url})**\n{_feishu_markdown_text(brief)}"
        markdown["content"] = "\n\n".join([*blocks, block, *footer])
        # Match the ASCII JSON encoding used by requests.post(json=...).
        if len(json.dumps(message)) <= _FEISHU_CARD_BYTE_LIMIT:
            blocks.append(block)
    if not highlights:
        blocks.append("本次日报暂无符合重点标准的可核验动态。")
    elif len(blocks) == 1:
        blocks.append("本次重点超出卡片容量，详见完整日报。")
    markdown["content"] = "\n\n".join(blocks + footer)
    return message


def _post_feishu(webhook, secret, message):
    content = message.copy()
    if secret:
        timestamp = str(int(time.time()))
        string_to_sign = f"{timestamp}\n{secret}".encode()
        signature = base64.b64encode(hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()).decode()
        content.update(timestamp=timestamp, sign=signature)
    try:
        response = requests.post(webhook, json=content, timeout=8)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"发送请求失败（{type(exc).__name__}）") from None
    try:
        result = response.json()
    except ValueError as exc:
        raise RuntimeError("飞书返回了无法解析的响应") from exc
    if not isinstance(result, dict):
        raise RuntimeError("飞书返回了无法解析的响应")
    # Custom bot responses use either `code` or the legacy `StatusCode`.
    # HTTP 200 alone does not mean that Feishu accepted the message.
    code = result.get("code", result.get("StatusCode", 0))
    if code not in (0, "0", None):
        detail = str(result.get("msg") or result.get("StatusMessage") or "未知错误")
        for credential in (webhook, secret):
            if credential:
                detail = detail.replace(credential, "[已隐藏]")
        raise RuntimeError(f"飞书拒绝消息（{code}，{detail}）")


def send_feishu(day, status, items, *, group=None):
    groups = FEISHU_DESTINATIONS if group is None else (group,)
    targets = {}
    for name in groups:
        url_key, secret_key = FEISHU_DESTINATIONS[name]
        webhook = os.getenv(url_key)
        if webhook:
            targets.setdefault(webhook, (name, os.getenv(secret_key)))
    if not targets:
        return False

    message = build_feishu_card(day, status, items)
    failures = []
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        deliveries = {
            name: pool.submit(_post_feishu, webhook, secret, message)
            for webhook, (name, secret) in targets.items()
        }
        for name, delivery in deliveries.items():
            try:
                delivery.result()
            except RuntimeError as exc:
                failures.append(f"{name}（{exc}）")
    if failures:
        raise RuntimeError("；".join(failures))
    return True
