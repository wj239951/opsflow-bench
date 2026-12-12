"""Workspace2Dataset & Workspace2Bench exporters + OpenDCAI DataFlow operator adapter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .sandbox import SandboxManager
from .utils import canonical_json, utc_now_iso


class Workspace2DatasetExporter:
    """Exports recorded trajectories into SFT/RL-ready JSONL datasets with failure splits."""

    @staticmethod
    def trajectory_to_sft_record(traj: dict[str, Any]) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": "You are an industrial production and operations optimization agent.",
            },
            {
                "role": "user",
                "content": f"Solve task {traj['task_id']} (version {traj['task_version']}).",
            },
        ]

        for step in traj.get("steps", []):
            call_id = f"call_{step['step_index']}"
            messages.append(
                {
                    "role": "assistant",
                    "content": step.get("thought", ""),
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": step["tool_name"],
                                "arguments": json.dumps(step.get("tool_args", {}), ensure_ascii=False),
                            },
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": json.dumps(step.get("tool_output"), ensure_ascii=False),
                }
            )

        ver = traj.get("verification") or {}
        return {
            "run_id": traj["run_id"],
            "task_id": traj["task_id"],
            "task_version": traj["task_version"],
            "bundle_sha256": traj.get("bundle_sha256", ""),
            "source_type": traj.get("source_type", "unknown"),
            "model": traj.get("model", "unknown"),
            "verdict": ver.get("status", "FAIL"),
            "score": ver.get("total_score", 0.0),
            "failure_category": traj.get("failure_category", "none"),
            "messages": messages,
            "metrics": ver.get("metrics", {}),
        }

    @classmethod
    def export(cls, trajectory_files: list[Path], out_dir: Path) -> dict[str, Any]:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        passed_records: list[dict[str, Any]] = []
        failed_records: list[dict[str, Any]] = []

        for tf in trajectory_files:
            traj = json.loads(Path(tf).read_text(encoding="utf-8"))
            rec = cls.trajectory_to_sft_record(traj)
            if rec["verdict"] == "PASS":
                passed_records.append(rec)
            else:
                failed_records.append(rec)

        pass_path = out_dir / "verified_pass.jsonl"
        fail_path = out_dir / "failure_cases.jsonl"

        pass_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in passed_records) + ("\n" if passed_records else ""),
            encoding="utf-8",
        )
        fail_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in failed_records) + ("\n" if failed_records else ""),
            encoding="utf-8",
        )

        summary = {
            "exported_at_utc": utc_now_iso(),
            "total_trajectories": len(trajectory_files),
            "verified_pass_count": len(passed_records),
            "failure_case_count": len(failed_records),
            "verified_pass_file": str(pass_path),
            "failure_cases_file": str(fail_path),
        }
        (out_dir / "dataset_summary.json").write_text(canonical_json(summary), encoding="utf-8")
        return summary


class Workspace2BenchExporter:
    """Exports a frozen, version-locked benchmark manifest from one or more task bundles."""

    @staticmethod
    def export(bundle_dirs: list[Path], out_path: Path, bench_name: str = "OpsFlow-Bench-v0.1") -> dict[str, Any]:
        tasks: list[dict[str, Any]] = []
        for bdir in bundle_dirs:
            bdir = Path(bdir).resolve()
            spec = SandboxManager.load_spec(bdir)
            manifest = SandboxManager.load_manifest(bdir)
            tasks.append(
                {
                    "task_id": spec.task_id,
                    "version": spec.version,
                    "title": spec.title,
                    "domain": spec.domain,
                    "verifier_type": spec.verifier_type,
                    "bundle_sha256": manifest.get("bundle_sha256", ""),
                    "bundle_path": str(bdir),
                    "reference_metrics": spec.reference_metrics,
                    "tolerances": {
                        "max_makespan_ratio": spec.tolerances.max_makespan_ratio,
                        "max_total_tardiness": spec.tolerances.max_total_tardiness,
                        "allow_alternative_solutions": spec.tolerances.allow_alternative_solutions,
                    },
                }
            )

        payload = {
            "benchmark_name": bench_name,
            "created_at_utc": utc_now_iso(),
            "task_count": len(tasks),
            "tasks": tasks,
        }
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(canonical_json(payload), encoding="utf-8")
        return payload


class DataFlowTrajectoryOperator:
    """OpenDCAI DataFlow-compatible operator adapter for filtering & converting agent trajectories.

    Can be invoked standalone or wrapped inside an OpenDCAI/DataFlow pipeline DAG.
    """

    def __init__(self, min_score: float = 100.0, keep_failures: bool = True) -> None:
        self.min_score = min_score
        self.keep_failures = keep_failures

    def run(self, input_trajectories: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        accepted: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        for traj in input_trajectories:
            sft = Workspace2DatasetExporter.trajectory_to_sft_record(traj)
            if sft["verdict"] == "PASS" and float(sft["score"]) >= self.min_score:
                accepted.append(sft)
            elif self.keep_failures:
                failures.append(sft)
        return {"accepted": accepted, "failures": failures}
