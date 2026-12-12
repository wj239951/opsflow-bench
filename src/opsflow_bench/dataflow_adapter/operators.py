"""OpenDCAI DataFlow-compatible operators for OpsFlow-Bench Workspace2Dataset pipelines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..exporter import Workspace2DatasetExporter
from ..packager import WorkspacePackager
from ..reference_solver import solve_workspace
from ..runner import ReplayEngine
from .compat import (
    OPERATOR_REGISTRY,
    OperatorABC,
    read_records_from_storage,
    write_records_to_storage,
)


@OPERATOR_REGISTRY.register()
class WorkspacePackOperator(OperatorABC):
    """Packs raw industrial workspace directories into resettable, SHA256-verified Task Bundles."""

    def __init__(self, bundles_root: Path | str, compute_reference: bool = True) -> None:
        self.bundles_root = Path(bundles_root).resolve()
        self.compute_reference = compute_reference

    def run(
        self,
        storage: Any,
        input_raw_dir_key: str = "raw_dir",
        input_task_id_key: str = "task_id",
        output_bundle_dir_key: str = "bundle_dir",
        output_bundle_sha_key: str = "bundle_sha256",
    ) -> dict[str, Any]:
        records, is_df = read_records_from_storage(storage)
        out_records: list[dict[str, Any]] = []

        for row in records:
            raw_dir = Path(row[input_raw_dir_key]).resolve()
            task_id = str(row[input_task_id_key])
            out_dir = self.bundles_root / task_id
            ref_metrics = solve_workspace(raw_dir)["metrics"] if self.compute_reference else None
            info = WorkspacePackager.pack(
                raw_dir=raw_dir,
                output_dir=out_dir,
                task_id=task_id,
                title=row.get("title"),
                source_origin=str(row.get("source_origin", "opsflow_dataflow_pipeline")),
                source_license=str(row.get("source_license", "Apache-2.0")),
                reference_metrics=ref_metrics,
            )
            updated = dict(row)
            updated[output_bundle_dir_key] = info["bundle_dir"]
            updated[output_bundle_sha_key] = info["bundle_sha256"]
            updated["file_count"] = info["file_count"]
            out_records.append(updated)

        written = write_records_to_storage(storage, out_records, is_df)
        return {"packed_count": len(out_records), "output_path": str(written)}


@OPERATOR_REGISTRY.register()
class TrajectoryReplayVerifyOperator(OperatorABC):
    """Replays recorded Agent trajectories in fresh reset sandboxes and re-verifies all checks."""

    def __init__(self, replay_root: Path | str, sandbox_mode: str = "local") -> None:
        self.replay_root = Path(replay_root).resolve()
        self.sandbox_mode = sandbox_mode

    def run(
        self,
        storage: Any,
        input_bundle_dir_key: str = "bundle_dir",
        input_trajectory_key: str = "trajectory_path",
    ) -> dict[str, Any]:
        records, is_df = read_records_from_storage(storage)
        out_records: list[dict[str, Any]] = []
        replay_passed = 0

        for idx, row in enumerate(records):
            bundle_dir = Path(row[input_bundle_dir_key]).resolve()
            traj_path = Path(row[input_trajectory_key]).resolve()
            traj_data = json.loads(traj_path.read_text(encoding="utf-8"))
            run_id = traj_data.get("run_id", f"row_{idx}")

            rep = ReplayEngine.replay(
                bundle_dir=bundle_dir,
                trajectory_path=traj_path,
                replay_workdir=self.replay_root / f"{traj_data.get('task_id', 'task')}_{run_id}",
                sandbox_mode=self.sandbox_mode,
            )
            if rep["replay_ok"]:
                replay_passed += 1

            replayed_ver = rep["replayed_verification"]
            updated = dict(row)
            updated["run_id"] = run_id
            updated["model"] = traj_data.get("model", "unknown")
            updated["source_type"] = traj_data.get("source_type", "unknown")
            updated["replay_ok"] = rep["replay_ok"]
            updated["bundle_sha256_match"] = rep["bundle_sha256_match"]
            updated["verdict"] = replayed_ver.get("status", "FAIL")
            updated["score"] = replayed_ver.get("total_score", 0.0)
            updated["hard_constraints_passed"] = replayed_ver.get("hard_constraints_passed", False)
            updated["failure_category"] = replayed_ver.get("failure_category", "agent_error")
            updated["failed_checks"] = [
                c["check_id"] for c in replayed_ver.get("checks", []) if not c["passed"]
            ]
            out_records.append(updated)

        written = write_records_to_storage(storage, out_records, is_df)
        return {
            "total_replayed": len(out_records),
            "replay_ok_count": replay_passed,
            "output_path": str(written),
        }


@OPERATOR_REGISTRY.register()
class Workspace2DatasetFilterOperator(OperatorABC):
    """Converts verified trajectories into multi-turn Tool-Use SFT records and splits failure cases."""

    def __init__(
        self,
        export_dir: Path | str,
        min_score: float = 100.0,
        require_replay_ok: bool = True,
    ) -> None:
        self.export_dir = Path(export_dir).resolve()
        self.min_score = min_score
        self.require_replay_ok = require_replay_ok

    def run(
        self,
        storage: Any,
        input_trajectory_key: str = "trajectory_path",
    ) -> dict[str, Any]:
        records, is_df = read_records_from_storage(storage)
        self.export_dir.mkdir(parents=True, exist_ok=True)

        accepted: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []

        for row in records:
            traj_path = Path(row[input_trajectory_key]).resolve()
            traj_data = json.loads(traj_path.read_text(encoding="utf-8"))
            sft = Workspace2DatasetExporter.trajectory_to_sft_record(traj_data)
            sft["replay_ok"] = bool(row.get("replay_ok", False))
            sft["failed_checks"] = list(row.get("failed_checks", []))

            is_pass = (
                sft["verdict"] == "PASS"
                and float(sft["score"]) >= self.min_score
                and (not self.require_replay_ok or sft["replay_ok"])
            )
            if is_pass:
                accepted.append(sft)
            else:
                failures.append(sft)

        pass_path = self.export_dir / "verified_pass.jsonl"
        fail_path = self.export_dir / "failure_cases.jsonl"

        pass_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in accepted) + ("\n" if accepted else ""),
            encoding="utf-8",
        )
        fail_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in failures) + ("\n" if failures else ""),
            encoding="utf-8",
        )

        # Write accepted SFT records back into the DataFlow storage step as final output
        written = write_records_to_storage(storage, accepted, is_df)
        return {
            "accepted_count": len(accepted),
            "failure_count": len(failures),
            "verified_pass_file": str(pass_path),
            "failure_cases_file": str(fail_path),
            "storage_output": str(written),
        }
