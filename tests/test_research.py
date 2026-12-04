from tripo_daily.cli import _crossref_paper, _hf_paper, select_items
from tripo_daily.core import Item, classify, parse_dt, parse_feed, render_report, window_for
from tripo_daily.storage import build_feishu_card


DAY = "2026-12-04"
ARXIV = (
    ("2601.00001", "QuadForge: Mesh Retopology", "2026-12-03T11:00:00Z",
     "We propose a retopology system. Code: https://github.com/quadforge/quadforge", ""),
    ("2601.00002", "OpenScene: A Benchmark for Interactive World Models", "2026-12-02T11:00:00Z",
     "We introduce a benchmark.", ""),
    ("2601.00003", "Language Models for Document QA", "2026-12-03T11:00:00Z",
     "We introduce a question answering benchmark. World models are discussed in related work.", "Accepted at CVPR"),
    ("2601.00004", "3D Reconstruction for Medical Imaging", "2026-12-03T11:00:00Z",
     "Code is at https://github.com/medical/scan", "Accepted at CVPR"),
    ("2601.00005", "ViewBox: A Benchmark for Interactive World Models", "2026-12-03T11:00:00Z",
     "We introduce a benchmark for long interactions.", "Accepted at CVPR"),
)
CROSSREF = {"name": "Crossref", "type": "正式会议论文元数据"}
FORMAL = {
    "type": "proceedings-article", "DOI": "10.5555/quadforge",
    "title": ["QuadForge: Mesh Retopology"],
    "container-title": ["IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)"],
    "published-online": {"date-parts": [[2026, 12, 3]]},
}


def arxiv_items():
    entries = []
    for identifier, title, published, summary, comments in ARXIV:
        entries.append(f"""
        <entry>
          <id>https://arxiv.org/abs/{identifier}v2</id>
          <title>{title}</title><summary>{summary}</summary>
          <published>{published}</published><updated>2026-12-04T01:00:00Z</updated>
          <arxiv:comment>{comments}</arxiv:comment>
        </entry>
        """)
    feed = '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
    return [classify(i) for i in parse_feed(feed + "".join(entries) + "</feed>", "arXiv", "arXiv 预印本", arxiv=True)]


def test_preprints_need_relevant_work_and_evidence_in_the_original_release_window():
    start, end = window_for(DAY)
    selected = select_items(arxiv_items(), start, end)
    assert {i.url.rsplit("/", 1)[-1] for i in selected} == {"2601.00001v2", "2601.00005v2"}
    assert all(i.paper_stage == "preprint" for i in selected)
    assert any(i.paper_venue == "CVPR" for i in selected)
    assert any(i.paper_resources == ["https://github.com/quadforge/quadforge"] for i in selected)


def test_formal_record_uses_publication_day_and_merges_matching_preprint(monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDER", "builtin")
    start, end = window_for(DAY)
    paper = classify(_crossref_paper(FORMAL, CROSSREF))
    selected = select_items([paper, *arxiv_items()], start, end)
    assert len(selected) == 2
    assert selected[0].url == "https://doi.org/10.5555/quadforge"
    assert selected[0].related_articles[0]["url"] == "https://arxiv.org/abs/2601.00001v2"
    assert selected[0].summary == "We propose a retopology system. Code: https://github.com/quadforge/quadforge"

    report = render_report(DAY, start, end, selected, {})
    assert "值得关注的论文发布" in report
    assert "发布日期：2026-12-03（来源只提供日期）" in report
    assert "发表阶段：正式发表" in report and "发表阶段：arXiv 预印本" in report
    assert "发表渠道（作者标注）：CVPR" in report
    assert "正式发表" in selected[0].reason

    without_release = {key: value for key, value in FORMAL.items() if key != "published-online"}
    without_release["created"] = {"date-parts": [[2026, 12, 3]]}
    assert _crossref_paper(without_release, CROSSREF) is None
    without_release["published"] = {"date-parts": [[2026, 12]]}
    assert _crossref_paper(without_release, CROSSREF) is None


def test_papers_have_a_separate_report_limit_and_can_enter_the_chinese_feishu_card():
    start, end = window_for(DAY)
    news = classify(Item("Tripo AI 发布新的三维产品", "https://example.com/news", "媒体", published=parse_dt("2026-12-04T08:00:00+08:00")))
    papers = [
        classify(Item(
            title + ": Image-to-3D Generation", f"https://example.com/paper/{n}", "Crossref",
            published=parse_dt("2026-12-03T00:00:00+08:00"),
            summary="研究团队提出了一种从单张图像生成三维模型的方案。",
            paper_stage="published", paper_venue="CVPR", paper_date_only=True,
        ))
        for n, title in enumerate(("Quartz", "Jade", "Foam", "Copper", "Onyx"))
    ]
    chosen = select_items([news, *papers], start, end, limit=1)
    assert chosen[0] is news
    assert sum(i.section == "research" for i in chosen) == 4
    rows = [{**i.__dict__, "published": i.published.isoformat()} for i in chosen]
    text = build_feishu_card(DAY, {}, rows)["card"]["elements"][0]["content"]
    assert text.count("【论文·正式发表】") == 2
    assert "https://example.com/news" in text
    assert "从单张图像生成三维模型" in text


def test_community_votes_help_relevant_new_papers_and_do_not_refresh_old_ones():
    hf = {"name": "Hugging Face Daily Papers", "type": "arXiv 预印本（社区精选）"}
    paper = {
        "id": "2601.00006", "title": "A Faster Approach to 3D Mesh Editing",
        "summary": "This study improves editing speed.",
        "publishedAt": "2026-12-03T12:00:00Z", "upvotes": 36,
    }
    selected = classify(_hf_paper({"paper": paper}, hf))
    unrelated = classify(_hf_paper({"paper": {**paper, "title": "A Better Language Model", "upvotes": 900}}, hf))
    old = classify(_hf_paper({
        "paper": {**paper, "publishedAt": "2026-12-01T12:00:00Z", "submittedOnDailyAt": "2026-12-03T22:00:00Z"},
    }, hf))
    start, end = window_for(DAY)
    assert select_items([unrelated, old, selected], start, end) == [selected]
    assert "36 票" in selected.reason
