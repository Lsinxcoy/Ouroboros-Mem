#!/usr/bin/env python3
"""S4 schema 预检探针（强化方案第 4 项）：端点门 + 三臂分解，不开任何 schema flags。

防烧轮次纪律：重跑 E3 前先测端点并发基线。端点在 1 线程下 p50 > 30ms
（共享端点已被其它负载占用）→ 直接退出码 2 延期，不烧判门轮次。

三臂（同口径、quiet 态、persisted 对库）：
  A lexical baseline：query()          —— 基准
  B hybrid-off：query_hybrid_v2(use_schema=False)
  C hybrid-on：query_hybrid_v2(use_schema=True)（仅测量，不开生产 flags）

纪律（本仓 E2/E3 教训）：
- schema-on 臂可能因排除 schema 单位扫描而比 hybrid-off 快，差值不读作通道成本；
  结论必须三臂齐报。
- 环境指纹：臂间差 ~2ms 而门禁差 30ms+ ⇒ 环境干扰，唯一剩余杠杆是安静主机/独立端点。
- 判门阈值不在本脚本内：本脚本只出预检数字，判门走 SCHEMA_MEM_RESULTS 预注册口径。

用法（仓外 persisted 对库 + 本机 embedder）：
    python scripts/schema_preflight.py --baseline-db DB --schema-db DB \
        --embedder integrations.embeddings.openai_embedder:OpenAIEmbedder ...

退出码：0=预检通过（端点达标）；2=端点不达标延期；1=参数/环境错误。
"""
from __future__ import annotations

import argparse
import importlib
import json
import statistics
import sys
import threading
import time


def _load_embedder(spec: str):
    module_path, _, cls_name = spec.partition(":")
    mod = importlib.import_module(module_path)
    return getattr(mod, cls_name)


def _p50_p95_ms(samples_ms: list[float]) -> dict:
    if not samples_ms:
        return {"p50": None, "p95": None, "n": 0}
    s = sorted(samples_ms)
    def q(p):
        idx = min(len(s) - 1, int(p * len(s)))
        return round(s[idx], 3)
    return {"p50": round(statistics.median(s), 3), "p95": q(0.95), "n": len(s)}


def probe_endpoint(embedder, threads_list=(1, 3, 6), n_per=20) -> dict:
    """端点并发扩展性：每档线程数各跑 n_per 次 embed，报 p50/p95。

    共享 Ollama 在并发下串行化（1→14.7ms, 3→42.3ms, 6→84.3ms 实测）；
    单线程 p50 即超标说明端点已被外部负载占用。
    """
    out = {}
    for t in threads_list:
        results: list[list[float]] = [[] for _ in range(t)]

        def worker(slot: int):
            for i in range(n_per):
                t0 = time.perf_counter()
                embedder.embed([f"preflight probe text {slot}-{i} alpha"])
                results[slot].append((time.perf_counter() - t0) * 1000.0)

        ths = [threading.Thread(target=worker, args=(i,)) for i in range(t)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        flat = [x for r in results for x in r]
        out[str(t)] = _p50_p95_ms(flat)
    return out


def three_arm(core_base, core_schema, queries: list[str]) -> dict:
    """三臂 quiet 态分解（墙钟）。调用方负责 warm-up 与钉住。"""
    def timed(fn):
        samples = []
        for q in queries:
            t0 = time.perf_counter()
            fn(q)
            samples.append((time.perf_counter() - t0) * 1000.0)
        return _p50_p95_ms(samples)

    return {
        "lexical": timed(lambda q: core_base.query(q, k=8, track=False)),
        "hybrid_off": timed(lambda q: core_base.query_hybrid_v2(
            q, k=8, record_event=False)),
        "hybrid_on": timed(lambda q: core_schema.query_hybrid_v2(
            q, k=8, use_schema=True, record_event=False)),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="schema preflight (endpoint gate + three-arm)")
    ap.add_argument("--baseline-db", required=True)
    ap.add_argument("--schema-db", required=True)
    ap.add_argument("--embedder", default="embeddings.openai_embedder:OpenAIEmbedder",
                    help="module:Class（默认仓内 OpenAIEmbedder）")
    ap.add_argument("--n-queries", type=int, default=20)
    ap.add_argument("--endpoint-p50-max-ms", type=float, default=30.0)
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    try:
        from ouroboros_mem import MemoryCore
    except ImportError:
        print(json.dumps({"error": "ouroboros_mem not importable; set PYTHONPATH=src"}))
        return 1

    try:
        embedder = _load_embedder(args.embedder)
        if hasattr(embedder, "from_env"):
            embedder = embedder.from_env()
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"embedder load failed: {e}"}))
        return 1

    print("endpoint probe...", file=sys.stderr)
    probe = probe_endpoint(embedder)
    p50_1 = (probe.get("1") or {}).get("p50")
    report: dict = {"endpoint": probe, "endpoint_p50_1thread_ms": p50_1}
    if p50_1 is None or p50_1 > args.endpoint_p50_max_ms:
        report["decision"] = "DEFER: endpoint p50 over budget; do not burn gate rounds"
        print(json.dumps(report, ensure_ascii=False))
        return 2

    core_b = MemoryCore(args.baseline_db, embedder=embedder)
    core_s = MemoryCore(args.schema_db, embedder=embedder)
    try:
        queries = [f"preflight schema query {i} alpha beta" for i in range(args.n_queries)]
        # warm-up 一轮（钉住后首查仍可能冷）
        for q in queries[:3]:
            core_b.query(q, k=8, track=False)
        arms = three_arm(core_b, core_s, queries)
    finally:
        core_b.close()
        core_s.close()
    report["arms"] = arms
    report["decision"] = "OK: endpoint within budget; three-arm above"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
