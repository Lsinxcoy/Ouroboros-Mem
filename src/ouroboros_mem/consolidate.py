"""巩固：滑窗分块 + 抽取式压缩（不调 LLM）。"""
import re

_KEY = re.compile(r"\d|结论|因此|所以|导致|因为|必须|禁止|should|must|never")


def is_key(text: str) -> bool:
    """关键事实：含数值或含因果/约束词。  # paper:2603.11768"""
    return bool(_KEY.search(text or ""))


def summarize(segment: list[dict], target_chars: int) -> str:
    """抽取式摘要：先保全部关键事实，再用高 importance 条目补足。  # paper:2601.02553 §3

    **关键事实不受 target 约束** —— 「保留实体、数值、结论」是硬要求，
    为了压到某个比例而丢关键事实，等于用压缩比换掉了记忆本身。

    但 non-key 部分必须**严格**落在剩余预算内：连接符 `。` 也占字符，
    原来没扣这部分开销，于是实测压缩比停在 2.97 而不是 3.0。
    """
    keys = [it for it in segment if is_key(it["content"])]
    others = sorted((it for it in segment if not is_key(it["content"])),
                    key=lambda it: -float(it["importance"]))
    parts = [it["content"] for it in keys]
    used = sum(len(p) for p in parts) + max(0, len(parts) - 1)   # 连接符也算
    for it in others:
        nxt = len(it["content"]) + 1            # +1 = 追加时的 "。"
        if used + nxt > target_chars:
            break
        parts.append(it["content"])
        used += nxt
    return "。".join(parts)


def window_chunks(items: list[dict], window: int = 20, overlap: int = 4,
                  min_len: int = 3):
    """滑窗切分（step = window - overlap）。窗口不足 min_len 时不出块。"""
    step = max(1, window - overlap)
    i = 0
    while i + min_len <= len(items):
        yield i, items[i:i + window]
        i += step
