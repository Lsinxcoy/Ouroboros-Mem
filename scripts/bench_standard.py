#!/usr/bin/env python3
"""Run the E6 real-embedding benchmark on a standard memory dataset.

Dataset files are supplied by the caller and are not committed. The core does
not call the network; this script constructs the optional host adapter.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "src"))

from integrations.embeddings import OpenAIEmbedder  # noqa: E402
from ouroboros_mem.intelligence.standard_bench import (  # noqa: E402
    run_standard,
    write_report,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True,
                        choices=("locomo", "longmemeval"))
    parser.add_argument("--path", required=True, help="dataset JSON path")
    parser.add_argument("--limit", type=int, default=None,
                        help="max samples/instances (for a smoke run)")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--n-boot", type=int, default=1000)
    parser.add_argument("--no-warmup", action="store_true",
                        help="skip the discarded model warmup call")
    parser.add_argument("--out", default="bench-standard.json")
    parser.add_argument("--report", default=None,
                        help="markdown path (default: <out>.md)")
    args = parser.parse_args(argv)

    if not os.path.exists(args.path):
        parser.error(f"dataset not found: {args.path}")
    embedder = OpenAIEmbedder.from_env()
    result = run_standard(
        args.dataset, args.path, embedder,
        limit=args.limit, k=args.k, n_boot=args.n_boot,
        warmup=not args.no_warmup,
    )

    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    report_path = args.report or (os.path.splitext(args.out)[0] + ".md")
    write_report(report_path, result)

    summary = {
        "dataset": result["dataset"],
        "model": result["model_id"],
        "samples": result["n_samples"],
        "baseline": result["baseline"]["metrics"],
        "hybrid_v2": result["experiment"]["metrics"],
        "gate": result["gate"],
        "out": os.path.abspath(args.out),
        "report": os.path.abspath(report_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
