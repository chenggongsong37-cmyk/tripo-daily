from __future__ import annotations
import argparse, os, re, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from time import sleep
from pathlib import Path
try:
    import requests
except ImportError:  # 允许未安装可选依赖时仍运行样本/本地模式
    requests = None
from urllib.request import Request, urlopen
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from .core import *
from .creator_sources import parse_bluesky_feed, parse_creator_rss, parse_github_issues, youtube_search_items
from .creators import CREATOR_REPORT_LIMIT, CREATOR_SECTION, CREATOR_SOURCE_TYPES
from .editorial import FEISHU_HIGHLIGHT_LIMIT, headline_key, publisher_link
from .research import research_resources, research_venue

ROOT=Path(__file__).resolve().parents[1]; DEFAULT_SOURCES=ROOT/"config/sources.json"
CREATOR_ADAPTERS = {"youtube_creator", "bluesky_creator", "creator_rss", "github_creator", "youtube_search"}

def sources_config(path):
    if not Path(path).exists(): return []
    return json.loads(Path(path).read_text())
def _crossref_paper(record, source):
    if record.get("type") not in {"journal-article", "proceedings-article"}:
        return None
    published = None
    # The API's creation/indexing time is not the paper's release date.
    for field in ("published-online", "published-print", "published"):
        parts = (record.get(field, {}).get("date-parts") or [[]])[0]
        if len(parts) == 3:
            try:
                published = datetime(*parts, tzinfo=CN).astimezone(UTC)
            except (ValueError, TypeError):
                continue
            break
    title = clean_text(" ".join(record.get("title") or []))
    doi = record.get("DOI")
    url = f"https://doi.org/{doi}" if doi else record.get("URL")
    if not title or not url or not published:
        return None
    abstract = record.get("abstract") or ""
    return Item(
        title, url, source["name"], source.get("type", "正式发表论文元数据"), published, clean_text(abstract),
        paper_stage="published",
        paper_venue=research_venue(" ".join(record.get("container-title") or [])),
        paper_date_only=True,
        paper_resources=research_resources(abstract),
    )


def _hf_paper(entry, source):
    paper = entry.get("paper") or {}
    arxiv_id = paper.get("id") or ""
    title = clean_text(paper.get("title") or entry.get("title"))
    published = parse_dt(paper.get("publishedAt"))
    if not title or not published or not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", arxiv_id):
        return None
    abstract = paper.get("summary") or entry.get("summary") or ""
    votes = paper.get("upvotes")
    return Item(
        title, f"https://arxiv.org/abs/{arxiv_id}", source["name"], source["type"], published, abstract,
        paper_stage="preprint",
        paper_resources=research_resources(abstract, paper.get("githubRepo") or ""),
        paper_upvotes=votes if isinstance(votes, int) and votes > 0 else 0,
    )


def _source_url(source, publication_day, start):
    url = source["url"]
    adapter = source.get("adapter")
    if adapter not in {"crossref", "hf_papers", "github_creator"}:
        return url
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    if adapter == "hf_papers":
        query["date"] = publication_day
    elif adapter == "github_creator":
        repositories = " ".join(f"repo:{repository}" for repository in source["creator_repositories"])
        query["q"] = f"{repositories} is:issue created:>={start:%Y-%m-%dT%H:%M:%SZ}"
    else:
        filters = [query["filter"]] if query.get("filter") else []
        filters.extend((f"from-pub-date:{publication_day}", f"until-pub-date:{publication_day}"))
        query["filter"] = ",".join(filters)
    return urlunsplit(parts._replace(query=urlencode(query)))


def collect(sources, sample=False, *, report_day=None):
    all_items=[]; failures=[]; ok=0
    if sample:
        all_items=[Item("样本：Tripo AI 发布新的 3D 生成能力", "https://example.invalid/sample-tripo", "本地样本", "新闻稿", datetime.now(UTC)-timedelta(hours=2), "样本数据，仅用于演示。", sample=True), Item("样本：监管机构发布 AI 版权讨论稿", "https://example.invalid/sample-policy", "本地样本", "监管原文", datetime.now(UTC)-timedelta(hours=3), "样本数据，仅用于演示。", sample=True)]
        return all_items, [], 1
    start, end = window_for(report_day or datetime.now(CN))
    publication_day = start.astimezone(CN).date().isoformat()
    youtube_key = os.getenv("YOUTUBE_DATA_API_KEY")
    enabled = [
        s for s in sources
        if s.get("enabled", True) and (s.get("adapter") != "youtube_search" or youtube_key)
    ]
    def json_items(payload, s):
        adapter=s.get("adapter"); source_type=s.get("type","公开 API")
        if adapter == "gdelt":
            return [Item(a.get("title") or "(无标题)", a.get("url") or "", a.get("domain") or s["name"], source_type, parse_dt(a.get("seendate")), a.get("title") or "") for a in payload.get("articles",[])]
        if adapter == "semantic_scholar":
            return [Item(a.get("title") or "(无标题)", a.get("url") or "", s["name"], source_type, parse_dt(a.get("publicationDate")), a.get("abstract") or "", attribution="研究论文") for a in payload.get("data",[])]
        if adapter == "openalex":
            out=[]
            for a in payload.get("results",[]):
                loc=a.get("primary_location") or {}; url=(loc.get("landing_page_url") or a.get("doi") or a.get("id") or "")
                out.append(Item(a.get("display_name") or "(无标题)", url, s["name"], source_type, parse_dt(a.get("publication_date")), "", attribution="研究论文"))
            return out
        if adapter == "crossref":
            papers = (_crossref_paper(row, s) for row in payload.get("message", {}).get("items", []))
            return [paper for paper in papers if paper is not None]
        if adapter == "hf_papers":
            papers = (_hf_paper(row, s) for row in payload)
            return [paper for paper in papers if paper is not None]
        if adapter == "federal_register":
            return [Item(a.get("title") or "(无标题)", a.get("html_url") or a.get("pdf_url") or "", s["name"], source_type, parse_dt(a.get("publication_date")), a.get("abstract") or "", attribution="美国监管原文") for a in payload.get("results",[])]
        return []
    def read_body(url, timeout=9, attempts=2):
        headers = {"User-Agent": os.getenv("USER_AGENT", "tripo-daily/0.1")}
        if requests:
            # Public APIs occasionally throttle or return a transient 5xx.
            # Retry only those recoverable responses so a brief provider-side
            # fluctuation does not mark the whole daily report incomplete.
            for attempt in range(attempts):
                r = requests.get(url, timeout=timeout, headers=headers)
                if r.status_code not in {429, 500, 502, 503, 504} or attempt == attempts - 1:
                    break
                sleep(1.5 * (attempt + 1))
            r.raise_for_status()
            return r.content
        with urlopen(Request(url, headers=headers), timeout=timeout) as response:
            return response.read()

    def fetch(s):
        adapter = s.get("adapter")
        if adapter == "youtube_search":
            return youtube_search_items(s, start, end, youtube_key, read_body)
        url = _source_url(s, publication_day, start)
        body = read_body(url, 6, 1) if adapter in CREATOR_ADAPTERS else read_body(url)
        if adapter in {"gdelt","semantic_scholar","openalex","crossref","hf_papers","federal_register"}:
            items = json_items(json.loads(body),s)
        elif adapter == "youtube_creator":
            items = parse_creator_feed(body, s.get("creator_author", s["name"]), s["creator_channel"])
        elif adapter == "bluesky_creator":
            items = parse_bluesky_feed(json.loads(body), s)
        elif adapter == "creator_rss":
            items = parse_creator_rss(body, s)
        elif adapter == "github_creator":
            items = parse_github_issues(json.loads(body), s)
        else:
            items = parse_feed(body, s["name"], s.get("type", "媒体报道"), arxiv=s.get("adapter") == "arxiv")
        if s.get("priority_media"):
            for item in items:
                item.section = "priority_media"
                item.relevance = 1.0
                item.paywall = bool(s.get("paywall"))
                item.attribution = s.get("priority_media")
        return items
    # Sources are independent. Parallel collection keeps the Vercel refresh
    # within its function limit even as the public-source catalog grows.
    with ThreadPoolExecutor(max_workers=min(16, max(1, len(enabled)))) as pool:
        futures = {pool.submit(fetch, s): s for s in enabled}
        for future in as_completed(futures):
            s = futures[future]
            try:
                all_items += future.result(); ok += 1
            except Exception as e:
                failures.append(f"{s.get('name',s.get('url'))}: {type(e).__name__}")
    return all_items, failures, ok


def _select_research(candidates, start, end, limit=4):
    papers = sorted(
        (i for i in candidates if i.section == "research" and i.relevance > 0 and in_window(i, start, end)),
        key=lambda i: (i.paper_stage == "published", i.relevance, i.paper_upvotes, i.published),
        reverse=True,
    )
    selected = []
    for paper in papers:
        existing = next(
            (i for i in selected if i.canonical_url == paper.canonical_url or same_topic(i, paper)),
            None,
        )
        if existing is None:
            if len(selected) < limit:
                selected.append(paper)
        else:
            if paper.url != existing.url and all(a["url"] != paper.url for a in existing.related_articles):
                existing.related_articles.append({
                    "title": paper.title, "url": paper.url, "source": paper.source,
                    "source_type": paper.source_type, "published": paper.published,
                })
            existing.summary = existing.summary or paper.summary
            existing.paper_resources = list(dict.fromkeys(existing.paper_resources + paper.paper_resources))[:2]
            existing.paper_upvotes = max(existing.paper_upvotes, paper.paper_upvotes)
    return selected


def _select_creator_posts(candidates, start, end):
    qualified = (
        item for item in candidates
        if item.source_type in CREATOR_SOURCE_TYPES and item.relevance > 0
        and item.verified and in_window(item, start, end)
    )
    selected = []
    authors = set()
    for item in sorted(qualified, key=lambda i: (i.relevance, i.published), reverse=True):
        if item.source in authors or any(
            item.canonical_url == other.canonical_url or same_topic(item, other) for other in selected
        ):
            continue
        selected.append(item)
        authors.add(item.source)
        if len(selected) >= CREATOR_REPORT_LIMIT:
            break
    return selected


def select_items(candidates, start, end, limit=30):
    priority = []
    seen_urls, seen_titles = set(), set()
    media = [item for item in candidates if item.section == "priority_media" and in_window(item, start, end)]
    for item in sorted(media, key=lambda i: (publisher_link(i.url), i.published), reverse=True):
        key = (item.attribution, headline_key(item.title, item.attribution))
        if item.canonical_url in seen_urls or key in seen_titles:
            continue
        priority.append(item)
        seen_urls.add(item.canonical_url)
        seen_titles.add(key)
    priority.sort(key=lambda i: i.published, reverse=True)

    regular = dedupe(
        [i for i in candidates if i.section not in {"priority_media", "research", CREATOR_SECTION}
         and (i.sample or (i.published is not None and i.published < end and i.relevance > 0))],
        start=start, end=end,
    )
    current = sorted(
        (i for i in regular if i.sample or topic_has_window_article(i, start, end)),
        key=lambda i: i.published or datetime.min.replace(tzinfo=UTC), reverse=True,
    )
    featured = select_top_stories(current, limit=min(FEISHU_HIGHLIGHT_LIMIT, limit), start=start, end=end)
    news_ids = {i.id for i in featured}
    for item in current:
        if len(news_ids) >= limit:
            break
        news_ids.add(item.id)
    news = [i for i in current if i.id in news_ids]
    return priority + news + _select_research(candidates, start, end) + _select_creator_posts(candidates, start, end)

def run(day, sample=False, preview=False, db="data/tripo.db", sources=DEFAULT_SOURCES):
    start,end=window_for(day); raw, failures, ok=collect(sources_config(sources),sample,report_day=day); candidates=[classify(i) for i in raw]; chosen=select_items(candidates,start,end); pending=dedupe([i for i in candidates if i.published is None and i.relevance>0])
    if preview:
        for i in candidates: print(f"{'入选' if i in chosen else '待审核'} | {i.title} | {i.reason} | {i.url}")
        return 0
    store=Store(db)
    for i in chosen: store.put(i)
    md=render_report(day,start,end,chosen,{"ok":ok,"failed":len(failures),"candidates":len(candidates)},failures,pending)
    out=ROOT/"reports"; out.mkdir(exist_ok=True); date=str(day); (out/f"{date}.md").write_text(md,encoding="utf-8"); (out/f"{date}.html").write_text(html_report(md),encoding="utf-8"); print(out/f"{date}.md"); return 1 if failures else 0
def main(argv=None):
    p=argparse.ArgumentParser(prog="tripo-daily"); sub=p.add_subparsers(dest="cmd",required=True)
    for n in ("run","preview","backfill"):
        q=sub.add_parser(n); q.add_argument("--date",default=None); q.add_argument("--sample",action="store_true")
    q=sub.add_parser("sources"); q.add_argument("action",choices=["check"])
    a=p.parse_args(argv)
    if a.cmd=="sources":
        _,fails,ok=collect(sources_config(DEFAULT_SOURCES)); print(f"成功 {ok}，失败 {len(fails)}"); [print(x) for x in fails]; return 1 if fails else 0
    day=a.date or datetime.now(CN).date().isoformat()
    if a.cmd=="backfill": return run(day,a.sample)
    return run(day,a.sample,a.cmd=="preview")
if __name__=="__main__": sys.exit(main())
