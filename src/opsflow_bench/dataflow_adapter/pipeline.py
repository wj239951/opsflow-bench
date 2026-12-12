"""End-to-end OpenDCAI DataFlow-style Workspace2Dataset pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils import canonical_json
from .compat import DATAFLOW_INSTALLED, JsonlFileStorage
from .operators import TrajectoryReplayVerifyOperator, Workspace2DatasetFilterOperator


class Workspace2DatasetPipeline:
    """Runs ReplayVerify -> SFT Filter & Failure Split using step-versioned DataFlow storage."""

    def __init__(
        self,
        entry_jsonl: Path | str,
        output_root: Path | str,
        min_score: float = 100.0,
        require_replay_ok: bool = True,
        sandbox_mode: str = "local",
    ) -> None:
        self.output_root = Path(output_root).resolve()
        self.storage = JsonlFileStorage(
            first_entry_file_name=entry_jsonl,
            cache_path=self.output_root / "dataflow_cache",
            file_name_prefix="opsflow_df_step",
        )
        self.replay_verify_op = TrajectoryReplayVerifyOperator(
            replay_root=self.output_root / "replays",
            sandbox_mode=sandbox_mode,
        )
        self.filter_export_op = Workspace2DatasetFilterOperator(
            export_dir=self.output_root / "dataset",
            min_score=min_score,
            require_replay_ok=require_replay_ok,
        )

    def forward(self) -> dict[str, Any]:
        step1 = self.replay_verify_op.run(storage=self.storage.step())
        step2 = self.filter_export_op.run(storage=self.storage.step())
        summary = {
            "dataflow_native_installed": DATAFLOW_INSTALLED,
            "step1_replay_verify": step1,
            "step2_filter_export": step2,
        }
        (self.output_root / "pipeline_summary.json").write_text(
            canonical_json(summary), encoding="utf-8"
        )
        return summary

    @staticmethod
    def build_entry_from_bench_dir(bench_dir: Path | str, entry_out: Path | str) -> Path:
        """Build a DataFlow pipeline input JSONL from an `opsflow bench` output directory."""
        bench_dir = Path(bench_dir).resolve()
        summary = json.loads((bench_dir / "baseline_summary.json").read_text(encoding="utf-8"))
        bundles_dir = bench_dir / "bundles"

        rows = []
        for r in summary["results"]:
            rows.append(
                {
                    "task_id": r["task_id"],
                    "agent": r["agent"],
                    "split": r["split"],
                    "difficulty": r["difficulty"],
                    "bundle_dir": str((bundles_dir / r["task_id"]).resolve()),
                    "trajectory_path": str(Path(r["trajectory_path"]).resolve()),
                }
            )

        entry_out = Path(entry_out).resolve()
        entry_out.parent.mkdir(parents=True, exist_ok=True)
        entry_out.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + ("\n" if rows else ""),
            encoding="utf-8",
        )
        return entry_out
