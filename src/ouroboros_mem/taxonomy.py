"""legacy core四套分类轴的纯函数层。

不导入 ``api``/``store``，避免循环依赖；分类全部确定性，不调用 LLM。
"""
from __future__ import annotations

import math
import re

from .errors import InvalidPayload

NODE_TYPES = frozenset({
    "fact", "rule", "goal", "episode", "concept", "entity", "relation",
    "procedure", "paper", "project", "pattern", "hypothesis", "punishment",
    "identity", "preference", "belief",
})
MEMORY_TYPES = frozenset({"procedural", "critical", "core", "normal", "background"})
NETWORKS = frozenset({"experience", "semantic", "procedural", "episodic"})
MEMORY_TIERS = frozenset({
    "raw", "working", "short_term", "long_term", "semantic", "episodic",
    "procedural", "archive",
})

# 5 个 kind 的默认落点；reflective/metric 不在 13 NodeType 中，退化为 concept/fact。
KIND_MAP = {
    "episodic":   ("episode", "normal", "episodic", "episodic"),
    "semantic":   ("fact", "core", "semantic", "semantic"),
    "procedural": ("procedure", "procedural", "procedural", "procedural"),
    "reflective": ("concept", "core", "semantic", "semantic"),
    "metric":     ("fact", "normal", "semantic", "long_term"),
}
_DEFAULT = ("concept", "normal", "semantic", "long_term")

_NODE_RULES = (
    (re.compile(r"(步骤|流程|安装|部署|启动|runbook|procedure|steps?|deploy|install)", re.I), "procedure"),
    (re.compile(r"(必须|禁止|始终|绝不|规则|约束|must|always|never|rule|invariant)", re.I), "rule"),
    (re.compile(r"(目标|计划|goal|plan|objective)", re.I), "goal"),
    (re.compile(r"(假设|hypothesis|suppose|推测)", re.I), "hypothesis"),
    (re.compile(r"(arXiv|论文|paper|preprint)", re.I), "paper"),
    (re.compile(r"(github|仓库|repo|项目地址|project)", re.I), "project"),
    (re.compile(r"(模式|pattern|模板)", re.I), "pattern"),
    (re.compile(r"(惩罚|驳回|拒绝|punish|reject|penalty)", re.I), "punishment"),
)

_MEMORY_RULES = (
    (re.compile(r"(runbook|步骤|流程|安装|部署|procedure|steps?|deploy|install)", re.I), "procedural"),
    (re.compile(r"(安全|约束|不变量|架构|rule|invariant|critical|security)", re.I), "critical"),
    (re.compile(r"(偏好|配置|项目状态|preference|config|project_state)", re.I), "core"),
    (re.compile(r"(临时|调试|trace|debug|temp|scratch|低优先)", re.I), "background"),
)

_NETWORK_RULES = (
    (re.compile(r"(经历|体验|事件|episode|experience|event|anomaly)", re.I), "experience"),
    (re.compile(r"(步骤|流程|procedure|skill|runbook|howto)", re.I), "procedural"),
    (re.compile(r"(过去|当时|昨天|上次|时间线|when|timeline)", re.I), "episodic"),
)

_TYPE_PARAMS = {
    # (shape, scale_hours); shape=0 => 不衰减
    "procedural": (0.0, 1.0),
    "critical": (0.8, 1200.0),
    "core": (1.0, 240.0),
    "normal": (1.5, 100.0),
    "background": (2.0, 4.0),
}


def validate_taxonomy(*, node_type=None, memory_type=None, network=None,
                      memory_tier=None, kind=None) -> dict:
    """校验并补默认；非法值抛 ``InvalidPayload``。"""
    base = KIND_MAP.get(str(kind), _DEFAULT)
    out = {
        "node_type": base[0] if node_type is None else str(node_type),
        "memory_type": base[1] if memory_type is None else str(memory_type),
        "network": base[2] if network is None else str(network),
        "memory_tier": base[3] if memory_tier is None else str(memory_tier),
    }
    if out["node_type"] not in NODE_TYPES:
        raise InvalidPayload(f"unknown node_type: {out['node_type']}")
    if out["memory_type"] not in MEMORY_TYPES:
        raise InvalidPayload(f"unknown memory_type: {out['memory_type']}")
    if out["network"] not in NETWORKS:
        raise InvalidPayload(f"unknown network: {out['network']}")
    if out["memory_tier"] not in MEMORY_TIERS:
        raise InvalidPayload(f"unknown memory_tier: {out['memory_tier']}")
    return out


def _tags_text(tags) -> str:
    if not tags:
        return ""
    if isinstance(tags, str):
        return tags
    return " ".join(str(t) for t in tags)


def classify_node_type(kind: str, content: str,
                       structured: dict | None = None) -> str:
    """显式 structured.node_type > 内容规则 > kind 默认；结果始终在白名单内。"""
    if isinstance(structured, dict):
        explicit = structured.get("node_type")
        if explicit is not None:
            return validate_taxonomy(kind=kind, node_type=explicit)["node_type"]
    text = str(content or "")
    for pattern, node_type in _NODE_RULES:
        if pattern.search(text):
            return node_type
    return KIND_MAP.get(str(kind), _DEFAULT)[0]


def classify_memory_type(kind: str, node_type: str, content: str,
                         tags=None) -> str:
    """标签/内容规则 > node_type > kind 默认。"""
    text = str(content or "") + " " + _tags_text(tags)
    for pattern, memory_type in _MEMORY_RULES:
        if pattern.search(text):
            return memory_type
    if node_type == "procedure":
        return "procedural"
    if node_type in ("rule", "punishment"):
        return "critical"
    if node_type in ("goal", "pattern"):
        return "core"
    return KIND_MAP.get(str(kind), _DEFAULT)[1]


def classify_network(kind: str, node_type: str, content: str) -> str:
    """N2: 强 experience 信号先行，再按 node_type，最后按内容规则/kind。

    procedure node 恒 procedural（步骤类不夺）；其余 node_type 命中强 experience
    信号词（经历/体验/亲历/事件复盘）时优先落 experience 系——修复前 episode/fact
    的 node 分发把这类内容全截胡到 episodic/semantic，experience 系只剩个位数。
    """
    text = str(content or "")
    # 强 experience 信号先行（含“经历/部署故障”这类叙事型内容）；
    # 纯步骤型（无强信号词）仍由 procedure node 短路到 procedural。
    if re.search(r"(经历|体验|亲历|事件复盘|亲身经历|实测经历)", text):
        return "experience"
    if node_type == "procedure":
        return "procedural"
    if node_type in ("episode", "punishment"):
        return "episodic"
    if node_type in ("fact", "concept", "rule", "relation", "entity"):
        return "semantic"
    for pattern, network in _NETWORK_RULES:
        if pattern.search(text):
            return network
    return KIND_MAP.get(str(kind), _DEFAULT)[2]


def resolve_taxonomy(kind: str, content: str, structured: dict | None = None,
                     *, node_type=None, memory_type=None, network=None,
                     memory_tier=None) -> dict:
    """写入路径的统一解析：显式参数优先，其余由确定性分类器补。"""
    st = structured if isinstance(structured, dict) else {}
    resolved_node = node_type or classify_node_type(kind, content, st)
    resolved_mem = memory_type or classify_memory_type(
        kind, resolved_node, content, st.get("tags"))
    resolved_net = network or classify_network(kind, resolved_node, content)
    resolved_tier = memory_tier or KIND_MAP.get(str(kind), _DEFAULT)[3]
    return validate_taxonomy(
        kind=kind, node_type=resolved_node, memory_type=resolved_mem,
        network=resolved_net, memory_tier=resolved_tier,
    )


def decay_weight(memory_type: str, age_seconds: float) -> float:
    """legacy core ActivationDecay 的 Weibull 近似；procedural 恒 1.0。"""
    if memory_type not in MEMORY_TYPES:
        memory_type = "normal"
    shape, scale_hours = _TYPE_PARAMS[memory_type]
    if shape == 0.0:
        return 1.0
    age_hours = max(0.0, float(age_seconds)) / 3600.0
    return float(math.exp(-((age_hours / scale_hours) ** shape)))
