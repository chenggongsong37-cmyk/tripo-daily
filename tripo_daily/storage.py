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
from dataclasses import replace
from datetime import datetime
from urllib.parse import quote, urlsplit

import requests

from .core import (
    Item, builtin_translate, classify, clean_editorial_boilerplate, clean_text,
    in_window, parse_dt, same_topic, select_top_stories, translate_to_chinese,
    window_for,
)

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

_FEISHU_LIMIT = 5
_FEISHU_RESEARCH_LIMIT = 2
_HAN = re.compile(r"[\u4e00-\u9fff]")
_SENTENCE_BREAK = re.compile(r"(?<=[。！？])\s*|(?<!\b[A-Z]\.)(?<=[.!?])\s+")
_PROMO_STARTS = (
    "作者：", "编辑：", "点开这篇", "点击阅读", "阅读全文", "更多细节", "欢迎关注", "扫码",
    "read more", "continue reading", "click here", "subscribe", "follow us",
)


def _article_brief(item: Item) -> str:
    """Use one sentence of public source text, preferring the feed abstract."""
    title = item.title.casefold().rstrip("。.!！")
    for raw in (item.summary, item.content):
        text = clean_editorial_boilerplate(raw)
        for sentence in _SENTENCE_BREAK.split(text):
            sentence = sentence.strip()
            if (
                len(sentence) < 12
                or sentence.endswith(("?", "？"))
                or sentence.casefold().rstrip("。.!！") == title
                or sentence.casefold().startswith(_PROMO_STARTS)
            ):
                continue
            if len(sentence) > 180:
                excerpt = sentence[:179]
                # End a long excerpt at a clause or word break if possible.
                cut = max(excerpt.rfind(mark) for mark in "，；,; ")
                return (excerpt[:cut] if cut >= 90 else excerpt).rstrip() + "…"
            return sentence
    return ""


def _feishu_highlights(day, rows):
    start, end = window_for(day)
    candidates = []
    headline_priority = {}
    for row in rows:
        title = clean_text(row.get("title"))
        url = row.get("url") or ""
        try:
            link = urlsplit(url)
        except ValueError:
            continue
        if not title or link.scheme not in {"https", "http"} or not link.hostname:
            continue
        article = Item(
            title=title,
            url=url,
            source=row.get("source") or "",
            source_type=row.get("source_type") or "媒体报道",
            published=parse_dt(row.get("published")),
            verified=row.get("verified", True),
            summary=row.get("summary") or "",
            content=row.get("content") or "",
            related_articles=row.get("related_articles") or [],
            paper_stage=row.get("paper_stage") or "",
            paper_venue=row.get("paper_venue") or "",
            paper_date_only=bool(row.get("paper_date_only")),
            paper_resources=row.get("paper_resources") or [],
            paper_upvotes=row.get("paper_upvotes") or 0,
        )
        if not article.verified or not in_window(article, start, end):
            continue
        brief = _article_brief(article)
        if article.paper_stage or article.source_type == "研究论文":
            # Assess research against the complete public abstract and release
            # metadata, then shorten just the displayed Feishu brief.
            ranked = classify(article)
            if ranked.relevance > 0:
                ranked.summary = brief
                headline_priority[ranked.id] = 0
                candidates.append(ranked)
            continue
        # Rank by the headline and the source lead. A passing mention in a
        # long article should not qualify it for a chat notification.
        headline = classify(replace(article, summary="", content=""))
        ranked = classify(replace(article, summary=brief, content=""))
        if ranked.relevance <= 0 and headline.relevance <= 0:
            continue
        if headline.relevance > ranked.relevance:
            ranked = replace(headline, summary=brief)
        ranked.confidence = row.get("confidence") or ranked.confidence
        headline_priority[ranked.id] = {"self": 2, "competitor": 1}.get(headline.section, 0)
        candidates.append(ranked)

    ranked_items = select_top_stories(candidates, limit=len(candidates))
    ranked_items.sort(
        key=lambda item: (headline_priority[item.id], bool(item.summary)),
        reverse=True,
    )
    selected = []
    research_count = 0
    for item in ranked_items:
        if item.paper_stage and research_count >= _FEISHU_RESEARCH_LIMIT:
            continue
        if any(item.canonical_url == other.canonical_url or same_topic(item, other) for other in selected):
            continue
        selected.append(item)
        if item.paper_stage:
            research_count += 1
        if len(selected) == _FEISHU_LIMIT:
            break
    return selected


def _feishu_markdown_text(text: str) -> str:
    return re.sub(r"([\\`*_\[\]~])", r"\\\1", html.escape(text, quote=False))


def _is_chinese_brief(text: str) -> bool:
    han = len(_HAN.findall(text))
    return han >= 4 and han * 3 >= len(re.findall(r"[a-zA-Z]", text))


def _feishu_chinese_brief(item: Item) -> str:
    brief = item.summary
    if not brief:
        return "公开来源仅提供标题，详细内容待核验。"
    if _is_chinese_brief(brief):
        return brief

    translated = translate_to_chinese(brief, force=bool(_HAN.search(brief)), timeout=10)
    # The shared translator's offline fallback replaces individual terms.
    # A partly translated English excerpt is not a Chinese sentence.
    sentence = _SENTENCE_BREAK.split(translated, maxsplit=1)[0].strip()
    if translated != builtin_translate(brief) and _is_chinese_brief(sentence):
        if not sentence.endswith(("。", "！", "？", "…")):
            sentence = sentence.rstrip(".!?") + "。"
        return sentence
    return "中文简介暂未生成，请查看原文。"


def build_feishu_card(day, status, items):
    highlights = _feishu_highlights(day, items)
    with ThreadPoolExecutor(max_workers=_FEISHU_LIMIT) as pool:
        briefs = list(pool.map(_feishu_chinese_brief, highlights))
    blocks = ["**今日重点**"]
    for index, (item, brief) in enumerate(zip(highlights, briefs), 1):
        title = _feishu_markdown_text(item.title)
        url = quote(item.url, safe=":/?#[]@!$&'*+,;=%~")
        stage = {"published": "【论文·正式发表】 ", "preprint": "【论文·预印本】 "}.get(item.paper_stage, "")
        blocks.append(f"**{index}. {stage}[{title}]({url})**\n{_feishu_markdown_text(brief)}")
    if not highlights:
        blocks.append("本次日报暂无符合重点标准的可核验动态。")
    blocks.append(f"采集状态：成功 {status.get('ok', 0)}，失败 {status.get('failed', 0)}，入选 {len(items)}")
    blocks.append("[查看完整日报](https://tripo-daily.vercel.app/)")
    return {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text", "content": f"{day} Tripo AI 舆情日报"}, "template": "blue"},
            "elements": [{"tag": "markdown", "content": "\n\n".join(blocks)}],
        },
    }


def send_feishu(day, status, items):
    webhook=os.getenv("FEISHU_WEBHOOK_URL")
    if not webhook: return False
    content = build_feishu_card(day, status, items)
    secret=os.getenv("FEISHU_SIGNING_SECRET")
    if secret:
        timestamp=str(int(time.time())); string_to_sign=f"{timestamp}\n{secret}".encode(); sign=base64.b64encode(hmac.new(string_to_sign,digestmod=hashlib.sha256).digest()).decode(); content.update({"timestamp":timestamp,"sign":sign})
    r=requests.post(webhook,json=content,timeout=8); r.raise_for_status()
    try:
        result=r.json()
    except ValueError as exc:
        raise RuntimeError("飞书返回了无法解析的响应") from exc
    # Custom bot responses use either `code` or the legacy `StatusCode`.
    # HTTP 200 alone does not mean that Feishu accepted the message.
    code=result.get("code", result.get("StatusCode", 0))
    if code not in (0, "0", None):
        message=result.get("msg") or result.get("StatusMessage") or "未知错误"
        raise RuntimeError(f"飞书拒绝消息（{code}）：{message}")
    return True
