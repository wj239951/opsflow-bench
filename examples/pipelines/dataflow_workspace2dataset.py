"""Standalone example: run OpsFlow-Bench Workspace2Dataset pipeline in DataFlow operator style.

Usage:
    python examples/pipelines/dataflow_workspace2dataset.py --bench-dir runs/baseline_v0_2 --out-dir runs/dataflow_out
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from opsflow_bench.dataflow_adapter import Workspace2DatasetPipeline


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DataFlow-compatible Workspace2Dataset pipeline.")
    parser.add_argument("--bench-dir", required=True, type=Path, help="Output directory from `opsflow bench`.")
    parser.add_argument("--out-dir", required=True, type=Path, help="Directory for DataFlow cache and exported dataset.")
    parser.add_argument("--min-score", type=float, default=100.0)
    parser.add_argument("--sandbox", choices=["local", "docker"], default="local")
    args = parser.parse_args()

    entry_jsonl = Workspace2DatasetPipeline.build_entry_from_bench_dir(
        args.bench_dir,
        args.out_dir / "entry_trajectories.jsonl",
    )
    pipe = Workspace2DatasetPipeline(
        entry_jsonl=entry_jsonl,
        output_root=args.out_dir,
        min_score=args.min_score,
        sandbox_mode=args.sandbox,
    )
    summary = pipe.forward()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
