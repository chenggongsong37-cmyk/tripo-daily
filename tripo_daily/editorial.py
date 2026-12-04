"""Editorial signals for the shared website and Feishu highlights."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit


HIGHLIGHT_LIMIT = 5
FEISHU_HIGHLIGHT_LIMIT = 10

_AREAS = (
    ("AI 3D 与空间智能", r"\b(?:ai 3d|3d[- ]generation|3d assets?|(?:text|image)-to-3d|"
     r"world models?|spatial intelligence|3d printing|synthetic(?: training)? data)\b"
     r"|三维生成|三维资产|3d生成|世界模型|空间智能|3d\s*打印|合成数据"),
    ("Physical AI 落地", r"\b(?:physical ai|embodied ai|humanoids?|humanoid robots?|robotics|"
     r"(?:warehouse|industrial|delivery) robots?|robots?[- ]operated|robot simulation)\b"
     r"|具身智能|机器人业务|工业机器人|仓储机器人|人形机器人|机器人仿真|实体机器人"),
    ("AI 治理与版权", r"\b(?:copyright|training data|export controls?|ai safety|cyber risks?|"
     r"cybersecurity|agent security|licens(?:ing|es)|data provenance|ai regulation|governance)\b"
     r"|版权|著作权|训练数据|出口管制|ai安全|ai 安全|网络风险|监管|身份权限|合规"),
    ("算力与芯片", r"\b(?:ai (?:chips?|infrastructure|compute|cloud|memory)|gpus?|hbm|neocloud|"
     r"data cent(?:er|re)s?|inference costs?|semiconductors?)\b|算力|ai芯片|ai 芯片|半导体|高带宽内存|ai内存|推理成本"),
    ("Agent 能力与生产部署", r"\b(?:self[- ]improv(?:ing|ement)|research agents?|"
     r"agentic workflows?|ai agents?|agent wallets?|know-your-agent)\b"
     r"|研究型\s*agent|研究\s*agent|自改进\s*ai|自我改进|ai\s*agent|自主支付"),
)
_ACTIONS = (
    ("部署与应用", r"\b(?:deploy(?:s|ed|ment|ments)?|operat(?:es|ing) at|rolls? out|"
     r"opens? (?:its |the )?(?:first |new |\d+ )?(?:stores?|sites?|facilit(?:y|ies))|"
     r"customer sites?|goes into production)\b|落地|投产|量产|开设|部署|上线|投入运营"),
    ("实测与评估", r"\b(?:outperforms?|improv(?:e[sd]?|ement)|benchmarks?|evaluat(?:ed|ion)|"
     r"test(?:s|ed)?|cuts? (?:inference |compute )?(?:costs?|latency))\b|实测|评测|基准|降低延迟|节省成本|改善表现"),
    ("治理与风险", r"\b(?:sue[sd]?|lawsuits?|file[sd]? (?:a |an )?(?:lawsuit|complaint)|"
     r"new (?:rules|regulations)|restrict(?:s|ed|ions?)?|approv(?:es|ed)|"
     r"hearing|watchdog|report finds|discloses?)\b|起诉|诉讼|批准|出台|生效|披露|规则|听证|发布.{0,12}风险报告|警示"),
    ("技术与产品发布", r"\b(?:launch(?:es|ed)?|releas(?:e[sd]?)|introduc(?:es|ed)|unveil(?:s|ed)?|"
     r"adds|ships|new (?:api|model|tool|feature)|updates?|open weights?|getting wallets)\b"
     r"|发布|开放权重|开源|更新|推出|新增|开始持有钱包"),
    ("业务与资金进展", r"\b(?:rais(?:es|ed)|secur(?:es|ed)|funding|debt financing|procurement|"
     r"(?:revenues?|profits?|sales) (?:ris(?:e[sn]?|ing)|grows?|surges?|jumps?|falls?|drops?)|"
     r"swings? to profit|r&d (?:spending|investment)|(?:ploughs?|pours?) [^.!?]{0,48} into r&d|taps? debt)\b"
     r"|融资|债务融资|营收(?:增|降|达|升)|净利润(?:增|降|达|升)|扭亏|采购|研发支出"),
)
_MEASURE = re.compile(
    r"\$\s*\d|\d[\d,.]*\s*(?:%|亿元|亿美元|万元|万吨|万台|家|个网点|台机器人|项基准|"
    r"毫秒|小时|percent\b|million\b|billion\b|benchmarks?\b|robots?\b|GPUs?\b)", re.I,
)
_ROUNDUP = re.compile(
    r"早报|早知道|日报|盘点|回顾|参会指南|morning brief|daily brief|roundup|weekly digest|retrospective", re.I,
)
_SPECULATION = re.compile(r"据传|网传|尚未证实|\brumou?rs?\b|\bunconfirmed\b", re.I)
_EVENT_PREVIEW = re.compile(r"将参展|展位|will exhibit|booth\b|event preview|参会预告", re.I)


@dataclass(frozen=True)
class NewsSignal:
    area: str
    action: str
    measured: bool
    from_headline: bool


def _area(text: str, context: str) -> str:
    for label, pattern in _AREAS:
        if re.search(pattern, text, re.I):
            if label == "AI 治理与版权" and not re.search(
                r"\b(?:ai|machine learning|models?|agents?|anthropic|openai|ai chips?|gpus?)\b|人工智能|大模型|训练数据|ai芯片",
                context, re.I,
            ):
                continue
            return label
    return ""


def news_signal(title: str, lead: str, *, direct: bool = False) -> NewsSignal | None:
    """Require both an industry connection and a concrete reported change."""
    if _ROUNDUP.search(title) or _SPECULATION.search(title):
        return None
    if _EVENT_PREVIEW.search(title) and not re.search(r"正式发布|已上线|可下载|available now|released", title, re.I):
        return None
    context = f"{title} {lead}"
    headline_area = _area(title, context)
    area = "自身与竞品" if direct else headline_area or _area(lead, context)
    if not area:
        return None
    # Prefer a substantive headline. A background mention in a long article
    # is insufficient to assign either a business topic or a milestone.
    for text, from_headline in ((title, True), (lead, False)):
        for action, pattern in _ACTIONS:
            if re.search(pattern, text, re.I):
                return NewsSignal(area, action, bool(_MEASURE.search(context)), from_headline)
    return None


def headline_key(title: str, publisher: str = "") -> str:
    headline, separator, suffix = title.rpartition(" - ")
    if separator and publisher and suffix.casefold() == publisher.casefold():
        title = headline
    return re.sub(r"\W+", "", title.casefold())


def publisher_link(url: str) -> bool:
    try:
        link = urlsplit(url)
        return (
            link.scheme in {"https", "http"}
            and bool(link.hostname and link.path.strip("/"))
            and link.hostname != "news.google.com"
            and not link.username
        )
    except ValueError:
        return False
