"""Evidence used to screen newly released AI 3D research."""
from __future__ import annotations

import re
from urllib.parse import urlsplit


_TOPICS = (
    (
        "三维内容生成",
        r"\b(?:text|image|video|sketch|multi[- ]view)[ -]+to[ -]+3d\b|"
        r"\b3d[ -]+(?:(?:assets?|objects?|scenes?|geometry|meshes?|models?|content)[ -]+)?"
        r"(?:generation|synthesis|editing|generative|stylization)\b|"
        r"\b(?:generation|synthesis) of 3d (?:assets?|objects?|scenes?|geometry|meshes?)\b|"
        r"三维(?:内容|资产)?生成|文生\s*3d|图生\s*3d",
    ),
    (
        "网格与材质",
        r"\b(?:mesh (?:generation|editing|retopology|texturing)|(?:quad|quadrilateral) meshes?|"
        r"retopology|uv unwrapping)\b|四边面网格|拓扑重构|三维材质重建",
    ),
    (
        "三维重建与渲染",
        r"\b(?:3d[ -]+(?:scene[ -]+)?reconstruction|novel view synthesis|(?:3d|4d) gaussian splatting|"
        r"3dgs|neural radiance fields?)\b|三维重建|新视角合成|高斯泼溅",
    ),
    (
        "交互式世界模型",
        r"\b(?:interactive|spatial|3d|4d)[ -]+(?:video[ -]+)?world models?\b|交互式世界模型|三维世界模型|空间世界模型",
    ),
)
_VENUES = (
    ("ACM TOG", r"\bacm transactions on graphics\b|\bacm tog\b"),
    ("IEEE TPAMI", r"\btransactions on pattern analysis and machine intelligence\b|\bieee tpami\b"),
    ("SIGGRAPH Asia", r"\bsiggraph asia\b"),
    ("SIGGRAPH", r"\bsiggraph\b"),
    ("CVPR", r"\bcvpr\b|\bconference on computer vision and pattern recognition\b"),
    ("ICCV", r"\biccv\b|\binternational conference on computer vision\b"),
    ("ECCV", r"\beccv\b|\beuropean conference on computer vision\b|\bcomputer vision\s*[-–—]\s*eccv\b"),
    ("3DV", r"\b3dv\b|\binternational conference on 3d vision\b"),
)
_OUT_OF_SCOPE = re.compile(
    r"\b(?:clinical|surgical|radiotherapy|magnetic resonance|computed tomography|"
    r"medical imaging|microscopy|cardiac|dentistry|molecular|seismic|astrophysical)\b|临床|医学影像|手术|分子结构", re.I,
)
_CONTRIBUTION = re.compile(
    r"\b(?:we (?:introduce|present|propose|release)|this (?:paper|work) (?:introduces|presents|proposes))\b"
    r"[^。.!?]{1,160}|(?:本文|我们)(?:提出|发布|引入)[^。！？]{1,100}", re.I,
)
_MILESTONE = re.compile(r"\b(?:benchmarks?|datasets?|foundation models?|open recipe and data)\b|基准|数据集|基础模型", re.I)


def research_topic(title: str, abstract: str) -> str:
    """Require a technical topic in the title or the paper's own contribution."""
    if _OUT_OF_SCOPE.search(title):
        return ""
    contributions = " ".join(_CONTRIBUTION.findall(abstract))
    for text in (title, contributions):
        for label, pattern in _TOPICS:
            if re.search(pattern, text, re.I):
                return label
    return ""


def research_venue(text: str) -> str:
    if re.search(r"\b(?:workshops?|tutorials?|posters?|companion)\b", text, re.I):
        return ""
    for label, pattern in _VENUES:
        if re.search(pattern, text, re.I):
            return label
    return ""


def arxiv_venue(journal_ref: str, comment: str) -> str:
    # Author-supplied metadata can be a useful signal, but the entry is
    # displayed as a preprint even when it mentions a conference.
    label = research_venue(journal_ref)
    if label:
        return label
    if re.search(r"\b(?:accepted|to appear|oral|spotlight)\b", comment, re.I):
        return research_venue(comment)
    return ""


def research_resources(*texts: str) -> list[str]:
    """Keep repository/model links provided in the public paper metadata."""
    links = []
    for text in texts:
        for match in re.findall(r"https://[^\s<>\[\]\"']+", text or ""):
            url = match.rstrip(".,;:!?})")
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            path = [part for part in parts.path.split("/") if part]
            if parts.hostname in {"github.com", "gitlab.com", "huggingface.co"} and len(path) >= 2:
                if url not in links:
                    links.append(url)
    return links[:2]


def research_evidence(stage: str, venue: str, resources: list[str], votes: int, title: str, abstract: str):
    if stage == "published" and venue:
        return 0.96, f"{venue} 正式发表"
    if resources:
        return 0.87, "论文附有公开代码或模型链接"
    if stage == "preprint" and venue:
        return 0.82, f"作者标注发表渠道：{venue}"
    if stage == "preprint" and votes >= 20:
        return 0.78, f"Hugging Face Daily Papers 已获 {votes} 票"
    if stage == "preprint" and _MILESTONE.search(" ".join([title, *_CONTRIBUTION.findall(abstract)])):
        return 0.72, "论文介绍了新模型、数据集或评测基准"
    return 0.0, ""
