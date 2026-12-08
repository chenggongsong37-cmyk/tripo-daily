"""Vercel serverless entrypoint; reports are generated in memory."""
from __future__ import annotations
import json, os
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit
from tripo_daily.web import PAGE
from tripo_daily.cli import collect, sources_config, DEFAULT_SOURCES, select_items
from tripo_daily.core import CN, Item, parse_dt, classify, dedupe, in_window, render_report, window_for, html_report, export_xlsx, summary_text, translate_to_chinese, translate_to_english, topic_has_window_article
from tripo_daily.storage import FEISHU_DESTINATIONS, latest_report, save_report, send_feishu

_latest_html = ""
_latest_priority_html = ""
_latest_self_html = ""
_latest_day = None
_latest_source_status = {"configured": 0, "ok": 0, "failed": 0}
_latest_items = []
_manual_social_items = []

def make_report(day=None):
    global _latest_html, _latest_priority_html, _latest_self_html, _latest_day, _latest_source_status, _latest_items
    day = day or datetime.now(CN).date().isoformat()
    start, end = window_for(day)
    raw, failures, ok = collect(sources_config(DEFAULT_SOURCES), report_day=day)
    _latest_source_status = {"configured": ok + len(failures), "ok": ok, "failed": len(failures)}
    candidates = [classify(i) for i in raw]
    manual = [i for i in _manual_social_items if i.published is None or in_window(i, start, end)]
    chosen = select_items(candidates + manual, start, end)
    _latest_items = chosen
    pending = dedupe([i for i in candidates if i.published is None and i.relevance > 0])
    # Translation calls are independent. Warm their caches concurrently so a
    # report does not spend up to six seconds per item in sequence.
    def pretranslate(item):
        text = summary_text(item)
        if any("\u4e00" <= c <= "\u9fff" for c in text): translate_to_english(text)
        else: translate_to_chinese(text)
    # A priority-media day can contain 80+ entries. Translation is I/O-bound,
    # so a wider pool keeps the serverless request comfortably below Vercel's
    # execution limit while preserving every selected article.
    with ThreadPoolExecutor(max_workers=32) as pool:
        list(pool.map(pretranslate, chosen))
    status={"configured":ok+len(failures),"ok":ok,"failed":len(failures),"candidates":len(candidates),"chosen":len(chosen)}
    md = render_report(day, start, end, chosen, status, failures, pending)
    marker = "## 自身动态"
    media_marker = "## 重点关注媒体"
    next_marker = "## 竞品动态追踪"
    before, rest = md.split(marker, 1)
    self_body, rest_after_self = rest.split(media_marker, 1)
    rest = media_marker + rest_after_self
    priority_body, after = rest.split(next_marker, 1)
    main_md = before + next_marker + after
    # The priority-media page is an exhaustive media monitor, so the general
    # daily highlights block would be redundant there. Keep only report
    # metadata plus the media section.
    priority_header = before.split("## 今日要点", 1)[0]
    priority_md = priority_header + media_marker + priority_body
    self_header = before.split("## 今日要点", 1)[0]
    self_md = self_header + marker + self_body
    _latest_html, _latest_priority_html, _latest_self_html, _latest_day = html_report(main_md), html_report(priority_md), html_report(self_md), day
    serialized = [
        {
            "title": item.title, "url": item.url, "source": item.source, "source_type": item.source_type,
            "published": item.published.isoformat() if item.published else None,
            "summary": item.summary, "content": item.content, "competitor": item.competitor,
            "section": item.section, "impact": item.impact, "reason": item.reason, "action": item.action,
            "confidence": item.confidence, "verified": item.verified, "paywall": item.paywall,
            "attribution": item.attribution, "paper_stage": item.paper_stage, "paper_venue": item.paper_venue,
            "paper_date_only": item.paper_date_only, "paper_resources": item.paper_resources,
            "paper_upvotes": item.paper_upvotes,
            "related_articles": [
                {**article, "published": article["published"].isoformat() if article.get("published") else None}
                for article in item.related_articles
            ],
        }
        for item in chosen
    ]
    save_report(day,md,_latest_html,status,serialized)
    return _latest_html, failures, len(candidates), len(chosen)

def restore_report():
    global _latest_html, _latest_priority_html, _latest_self_html
    global _latest_day, _latest_source_status, _latest_items
    if _latest_html:
        return
    saved = latest_report()
    if not saved:
        return
    before, rest = saved["markdown"].split("## 自身动态", 1)
    self_body, rest = rest.split("## 重点关注媒体", 1)
    priority_body, _ = rest.split("## 竞品动态追踪", 1)
    header = before.split("## 今日要点", 1)[0]
    priority_html = html_report(header + "## 重点关注媒体" + priority_body)
    self_html = html_report(header + "## 自身动态" + self_body)
    items = []
    for row in saved.get("items", []):
        data = dict(row)
        data["published"] = parse_dt(data.get("published"))
        data["related_articles"] = [
            {**article, "published": parse_dt(article.get("published"))}
            for article in data.get("related_articles", [])
        ]
        items.append(Item(**{k: v for k, v in data.items() if k in Item.__dataclass_fields__}))
    _latest_items = items
    _latest_day = saved["report_date"]
    _latest_source_status = saved.get("status", {})
    _latest_priority_html = priority_html
    _latest_self_html = self_html
    _latest_html = saved["html"]

class handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def send_body(self, body, content_type="text/html; charset=utf-8", code=200):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", content_type); self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        global _latest_html
        path = self.path.split("?", 1)[0]
        if path in ("/", "/priority", "/self"): return self.send_body(PAGE)
        report_pages = {"/api/report", "/api/self", "/api/priority"}
        if path in report_pages | {"/api/status", "/api/export.xlsx"}:
            try:
                restore_report()
            except Exception:
                return self.send_body(
                    json.dumps({"message": "暂时无法读取已保存的日报"}, ensure_ascii=False),
                    "application/json; charset=utf-8", 503,
                )
        if path == "/api/status":
            payload = {
                "url": "/api/report" if _latest_html else None,
                "message": f"最新日报：{_latest_day}" if _latest_html else "尚未生成日报，请点击刷新日报",
                "sources": _latest_source_status if _latest_html else {
                    "configured": len(sources_config(DEFAULT_SOURCES)), "ok": 0, "failed": 0,
                },
            }
            return self.send_body(json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
        if path in report_pages:
            page = {"/api/report": _latest_html, "/api/self": _latest_self_html,
                    "/api/priority": _latest_priority_html}[path]
            return self.send_body(page or "暂无日报，请点击刷新日报")
        if path == "/api/social":
            return self.send_body(json.dumps({"items":[{"title":i.title,"url":i.url,"source":i.source,"published":i.published.isoformat() if i.published else None,"section":i.section,"verified":i.verified} for i in _manual_social_items]},ensure_ascii=False),"application/json; charset=utf-8")
        if path == "/api/export.xlsx":
            if not _latest_html: return self.send_body("请先点击刷新日报，再导出 Excel", "text/plain; charset=utf-8", 409)
            body = export_xlsx(_latest_items, _latest_day)
            self.send_response(200); self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"); self.send_header("Content-Disposition", f'attachment; filename="tripo-daily-{_latest_day}.xlsx"'); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if path == "/api/cron/daily":
            auth=self.headers.get("Authorization",""); secret=os.getenv("CRON_SECRET","")
            if secret and auth != f"Bearer {secret}": return self.send_body("Unauthorized","text/plain",401)
            try:
                _,failures,candidates,chosen=make_report()
            except Exception as exc:
                return self.send_body(json.dumps({"ok":False,"stage":"report","error":type(exc).__name__},ensure_ascii=False),"application/json; charset=utf-8",500)
            saved=latest_report()
            try:
                sent=send_feishu(_latest_day,_latest_source_status,(saved or {}).get("items",[]))
            except Exception as exc:
                return self.send_body(json.dumps({"ok":False,"stage":"feishu","day":_latest_day,"report_saved":True,"error":str(exc)},ensure_ascii=False),"application/json; charset=utf-8",502)
            return self.send_body(json.dumps({"ok":not failures,"day":_latest_day,"candidates":candidates,"chosen":chosen,"feishu_sent":sent},ensure_ascii=False),"application/json; charset=utf-8")
        if path == "/api/cron/feishu":
            auth=self.headers.get("Authorization",""); secret=os.getenv("CRON_SECRET","")
            if secret and auth != f"Bearer {secret}": return self.send_body("Unauthorized","text/plain",401)
            group = parse_qs(urlsplit(self.path).query).get("group", ["default"])[0]
            if group not in FEISHU_DESTINATIONS:
                return self.send_body(json.dumps({"ok":False,"error":"未知的飞书接收群"},ensure_ascii=False),"application/json; charset=utf-8",400)
            try:
                saved=latest_report()
                today=datetime.now(CN).date().isoformat()
                if not saved or saved.get("report_date") != today:
                    return self.send_body(json.dumps({"ok":False,"stage":"feishu","error":"今日的日报尚未生成"},ensure_ascii=False),"application/json; charset=utf-8",409)
                sent=send_feishu(today,saved.get("status",{}),saved.get("items",[]),group=group)
                return self.send_body(json.dumps({"ok":True,"day":today,"feishu_sent":sent},ensure_ascii=False),"application/json; charset=utf-8")
            except Exception as exc:
                return self.send_body(json.dumps({"ok":False,"stage":"feishu","error":str(exc)},ensure_ascii=False),"application/json; charset=utf-8",502)
        self.send_error(404)
    def do_POST(self):
        global _manual_social_items
        if self.path.split("?", 1)[0] == "/api/social/ingest":
            try:
                length=int(self.headers.get("Content-Length","0")); data=json.loads(self.rfile.read(length) or b"{}")
                platform=str(data.get("platform","")).strip().lower(); title=str(data.get("title","")).strip(); url=str(data.get("url","")).strip(); summary=str(data.get("summary","")).strip(); published=parse_dt(data.get("published"))
                if platform not in {"weibo","xiaohongshu"}: raise ValueError("platform must be weibo or xiaohongshu")
                if not title or not url.startswith(("http://","https://")): raise ValueError("title and a public http(s) URL are required")
                host=urlsplit(url).hostname or ""
                allowed=(host=="weibo.com" or host.endswith(".weibo.com")) if platform=="weibo" else (host in {"xiaohongshu.com","www.xiaohongshu.com","xhslink.com"} or host.endswith(".xiaohongshu.com"))
                if not allowed: raise ValueError("链接域名与所选平台不匹配")
                source="微博（人工录入）" if platform=="weibo" else "小红书（人工录入）"
                item=classify(Item(title,url,source,"社交媒体公开线索",published,summary,verified=bool(published)))
                _manual_social_items=[i for i in _manual_social_items if i.canonical_url != item.canonical_url]; _manual_social_items.append(item)
                return self.send_body(json.dumps({"ok":True,"section":item.section,"verified":item.verified,"message":"已录入；未填写发布时间的内容会进入待核验"},ensure_ascii=False),"application/json; charset=utf-8")
            except Exception as exc:
                return self.send_body(json.dumps({"ok":False,"error":str(exc)},ensure_ascii=False),"application/json; charset=utf-8",400)
        if self.path.split("?", 1)[0] != "/api/refresh": return self.send_error(404)
        try:
            _, failures, candidates, chosen = make_report()
            msg = "刷新完成" if not failures else "刷新完成，但部分来源失败；请查看报告顶部状态"
            return self.send_body(json.dumps({"ok": not failures, "message": msg, "candidates": candidates, "chosen": chosen, "day": _latest_day, "html": _latest_html, "self_html": _latest_self_html, "priority_html": _latest_priority_html, "sources": _latest_source_status}, ensure_ascii=False), "application/json; charset=utf-8")
        except Exception as e:
            return self.send_body(json.dumps({"ok":False,"message":f"刷新失败：{type(e).__name__}"}, ensure_ascii=False), "application/json; charset=utf-8", 500)
