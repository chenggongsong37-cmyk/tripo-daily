"""Evidence required for independent creator observations in the daily report."""
from __future__ import annotations

import re
from dataclasses import dataclass


CREATOR_SOURCE_TYPE = "YouTube 创作者原帖"
YOUTUBE_SEARCH_TYPE = "YouTube 创作者原帖（主题检索）"
BLUESKY_CREATOR_TYPE = "Bluesky 创作者原帖"
RSS_CREATOR_TYPE = "作者公开 RSS"
GITHUB_CREATOR_TYPE = "GitHub 开发者原帖"
CREATOR_SOURCE_TYPES = frozenset({
    CREATOR_SOURCE_TYPE, YOUTUBE_SEARCH_TYPE, BLUESKY_CREATOR_TYPE, RSS_CREATOR_TYPE, GITHUB_CREATOR_TYPE,
})
CREATOR_SECTION = "creator"
CREATOR_LABEL = "KOL/KOC 观察"
CREATOR_REPORT_LIMIT = 3

CREATOR_INDUSTRY = re.compile(
    r"\b(?:ai[- ](?:3d|generated 3d)|3d[- ]generation|(?:text|image)[- ]to[- ]3d|"
    r"3d (?:generators?|reconstruction models?)|interactive world models?|spatial intelligence|"
    r"gaussian splatting|trellis[ .-]?2|ia 3d|génération 3d)\b"
    r"|三维生成|图生三维|文生三维|生成式\s*3d|3d\s*生成|3d\s*重建模型|高斯溅射|空间智能|交互式世界模型",
    re.I,
)
_PROMOTION = re.compile(
    r"\b(?:sponsor(?:ed|ship)|paid (?:promotion|partnership|collaboration)|affiliate|"
    r"(?:discount|promo|coupon|referral) code|bonus credits|[0-9]+\s*% off|re[- ]?upload(?:ed)?|reposted|"
    r"patrocinad[oa]|código de descuento|código promocional|enlace de afiliado|"
    r"sponsorisé|partenariat rémunéré|lien affilié)\b"
    r"|广告合作|品牌合作|商业合作|赞助|返佣|折扣码|优惠码|赠送积分|推广链接|授权转载|搬运",
    re.I,
)
_SPECULATION = re.compile(r"\brumou?rs?\b|\bleak(?:ed|s)?\b|据传|网传|传闻|爆料", re.I)
_FIRSTHAND = re.compile(
    r"\b(?:i|we)\s+(?:have\s+)?(?:test(?:ed)?|compar(?:e|ed)|used|benchmarked|ran|"
    r"measured|found|printed|exported|built|reproduced)\b|\b(?:probé|comparé|usé|medí|imprimí|"
    r"testei|comparei|usei|medi)\b|\bj['’]ai (?:testé|comparé|mesuré|imprimé)\b"
    r"|亲测|实测|我(?:们)?(?:用|测|对比|复现|发现|在|导出|打印)",
    re.I,
)
_CONTROLLED_INPUT = re.compile(
    r"\b(?:same (?:reference )?(?:images?|inputs?|prompts?|models?|mesh|seed|dataset)|"
    r"identical (?:inputs?|images?|prompts?)|fixed seed|controlled test|"
    r"misma (?:imagen|referencia)|mismas imágenes|mesma imagem|même image|mêmes entrées)\b"
    r"|同(?:一|样)(?:张|份|段|组|个|套)?(?:参考图|输入|图片|模型|提示词|数据集|网格)|同条件|固定种子",
    re.I,
)
_WORKFLOW = re.compile(
    r"\b(?:blender|comfyui|houdini|maya|unity|unreal engine|godot|fusion 360|"
    r"prusa\s*slicer|orca\s*slicer|bambu studio|production pipeline|client project)\b"
    r"|生产管线|项目交付|切片软件|打印流程|游戏引擎",
    re.I,
)
_RESULT = re.compile(
    r"\b(?:took|spent|failed|passed|reduced|dropped|increased|reached|found|"
    r"preserv(?:ed|es)|lost|repaired|fixed|tardó|falló|redujo|reduziu|perdió|conservó|demorou|falhou|"
    r"a pris|a échoué|a diminué|a réduit|a perdu)\b"
    r"|耗时|用时|失败|通过切片|降至|减少|增加|发现|保留了|丢失|出现|修复了|修复后",
    re.I,
)
_MEASUREMENT = re.compile(
    r"[0-9][0-9,.]*\s*(?:%|ms\b|s\b|seconds?\b|minutes?\b|hours?\b|mb\b|gb\b|"
    r"mm\b|faces?\b|polygons?\b|vertices\b|segundos?\b|minutos?\b|horas?\b|secondes?\b|"
    r"秒|分钟|小时|毫秒|毫米|处|个面|万个面|个顶点)",
    re.I,
)
_MESH_DETAIL = re.compile(
    r"\b(?:glb|gltf|stl|fbx|3mf|manifold|watertight|self[- ]intersections?|"
    r"uvs?|topology|retopology|seams?|geometry|mesh holes?|malla|malha|maillage|topología|topologia|topologie)\b"
    r"|网格孔洞|破面|漏面|非流形|自交|拓扑|材质接缝|四边面|切片",
    re.I,
)
_SENTENCES = re.compile(r"(?<=[。！？])\s*|(?<=[.!?])\s+|[\r\n]+")
_VIDEO_CHAPTER = re.compile(r"^\d{1,2}:\d{2}\b")


@dataclass(frozen=True)
class CreatorEvidence:
    label: str
    result: str
    weight: float


def creator_evidence(title: str, description: str) -> CreatorEvidence | None:
    public_text = f"{title}\n{description}"
    if _SPECULATION.search(title) or _PROMOTION.search(re.sub(r"\bnot sponsored\b", "", public_text, flags=re.I)):
        return None
    details = description[:2400]
    if not _FIRSTHAND.search(f"{title}\n{details}"):
        return None

    controlled = bool(_CONTROLLED_INPUT.search(details))
    workflow = bool(_WORKFLOW.search(details))
    strongest = None
    for sentence in _SENTENCES.split(details):
        result = sentence.strip()
        if _VIDEO_CHAPTER.match(result) or not _RESULT.search(result):
            continue
        numeric = bool(_MEASUREMENT.search(result))
        has_mesh_detail = bool(_MESH_DETAIL.search(result))
        if controlled and (numeric or has_mesh_detail):
            evidence = CreatorEvidence("同条件实测", result, .96 if numeric else .88)
        elif workflow and has_mesh_detail:
            evidence = CreatorEvidence("一手工作流复盘", result, .89 if numeric else .8)
        else:
            continue
        if strongest is None or evidence.weight > strongest.weight:
            strongest = evidence
    return strongest
