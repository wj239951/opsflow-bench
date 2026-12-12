"""End-to-end tests covering all three Track 8.1 acceptance criteria:
1. Clean-room reset, run, and deterministic replay
2. Same-scenario material swap (pack -> run -> verify -> replay on a new dataset)
3. Verifier calibration (reference PASS, valid alternative PASS, subtle constraint PARTIAL, ungrounded report PARTIAL, FAIL, MATERIAL_MISSING)
4. Workspace2Dataset, Workspace2Bench, and DataFlow operator export
"""

from __future__ import annotations

import json
from pathlib import Path

from opsflow_bench.benchmark import BenchmarkSuiteRunner
from opsflow_bench.calibration import VerifierCalibrator
from opsflow_bench.exporter import (
    DataFlowTrajectoryOperator,
    Workspace2BenchExporter,
    Workspace2DatasetExporter,
)
from opsflow_bench.packager import WorkspacePackager
from opsflow_bench.reference_solver import (
    ShopfloorInstance,
    _simulate_dispatch,
    compute_schedule_metrics,
    solve_workspace,
    write_solution_artifacts,
)
from opsflow_bench.runner import ReferenceRunner, ReplayEngine
from opsflow_bench.sandbox import SandboxManager
from opsflow_bench.schemas import FailureCategory, VerdictStatus
from opsflow_bench.verifier import ShopfloorScheduleVerifier

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_01 = REPO_ROOT / "examples" / "raw_workspaces" / "shopfloor_maint_01"
RAW_02 = REPO_ROOT / "examples" / "raw_workspaces" / "shopfloor_maint_02"


def _pack_case(raw_dir: Path, out_dir: Path, task_id: str) -> dict:
    ref = solve_workspace(raw_dir)
    return WorkspacePackager.pack(
        raw_dir=raw_dir,
        output_dir=out_dir,
        task_id=task_id,
        reference_metrics=ref["metrics"],
    )


def test_acceptance_1_clean_reset_run_and_replay(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundles" / "case01"
    workdir = tmp_path / "work" / "case01"
    replay_dir = tmp_path / "replay" / "case01"
    traj_path = tmp_path / "runs" / "case01_ref.json"

    pack_info = _pack_case(RAW_01, bundle_dir, "shopfloor_maint_01")
    assert pack_info["file_count"] >= 6

    # Verify reset integrity
    reset_report = SandboxManager.reset(bundle_dir, workdir)
    assert reset_report["ok"] is True

    # Run reference multi-step demonstration
    traj = ReferenceRunner.run(bundle_dir, workdir, trajectory_out=traj_path)
    assert traj.verification is not None
    assert traj.verification["status"] == VerdictStatus.PASS.value
    assert traj.verification["total_score"] == 100.0
    assert len(traj.steps) == 7

    # Replay in a completely separate clean directory
    replay_report = ReplayEngine.replay(bundle_dir, traj_path, replay_dir)
    assert replay_report["replay_ok"] is True
    assert replay_report["reset_verified"] is True
    assert replay_report["bundle_sha256_match"] is True
    assert replay_report["artifact_sha256_match"] is True
    assert replay_report["replayed_score"] == 100.0


def test_acceptance_2_same_scenario_material_swap(tmp_path: Path) -> None:
    """Swap in a completely different 4-machine / 5-job / 12-op dataset with zero code changes."""
    bundle_dir = tmp_path / "bundles" / "case02"
    workdir = tmp_path / "work" / "case02"
    replay_dir = tmp_path / "replay" / "case02"
    traj_path = tmp_path / "runs" / "case02_ref.json"

    _pack_case(RAW_02, bundle_dir, "shopfloor_maint_02")
    traj = ReferenceRunner.run(bundle_dir, workdir, trajectory_out=traj_path)
    assert traj.verification is not None
    assert traj.verification["status"] == VerdictStatus.PASS.value
    assert traj.verification["metrics"]["scheduled_operations"] == 12

    replay_report = ReplayEngine.replay(bundle_dir, traj_path, replay_dir)
    assert replay_report["replay_ok"] is True


def test_acceptance_3_verifier_calibration_suite(tmp_path: Path) -> None:
    """Verify PASS (reference & alternative), PARTIAL (subtle constraint / ungrounded report), FAIL, and MATERIAL_MISSING."""
    bundle_dir = tmp_path / "bundles" / "cal01"
    _pack_case(RAW_01, bundle_dir, "shopfloor_maint_01")
    spec = SandboxManager.load_spec(bundle_dir)

    # Case A: Reference optimal solution -> PASS (100/100)
    ws_ref = tmp_path / "cal_ref"
    SandboxManager.reset(bundle_dir, ws_ref)
    sol_ref = solve_workspace(ws_ref)
    write_solution_artifacts(ws_ref, sol_ref)
    res_ref = ShopfloorScheduleVerifier.verify(ws_ref, spec)
    assert res_ref.status == VerdictStatus.PASS
    assert res_ref.total_score == 100.0

    # Case B: Valid alternative solution (different schedule order / shifted idle op within tolerance) -> PASS
    ws_alt = tmp_path / "cal_alt"
    SandboxManager.reset(bundle_dir, ws_alt)
    inst = ShopfloorInstance.from_workspace(ws_alt)
    alt_sched, alt_metrics = _simulate_dispatch(inst, "edd_alt")
    # Also ensure it's distinct from sol_ref or shift a non-critical op by +1 if identical
    if alt_sched == sol_ref["schedule"]:
        alt_sched = [dict(x) for x in sol_ref["schedule"]]
        # Shift last operation on M2 or M3 by +1 if within tolerance and no collision
        for item in reversed(alt_sched):
            if item["end_time"] < sol_ref["metrics"]["makespan"]:
                item["start_time"] += 1
                item["end_time"] += 1
                break
        alt_metrics = compute_schedule_metrics(inst, alt_sched)
    write_solution_artifacts(ws_alt, {"solver": "alternative_valid", "metrics": alt_metrics, "schedule": alt_sched})
    res_alt = ShopfloorScheduleVerifier.verify(ws_alt, spec)
    assert res_alt.hard_constraints_passed is True
    assert res_alt.status == VerdictStatus.PASS

    # Case C: Subtle partial bug — all ops valid, looks complete, but 1 op collides with maintenance window -> PARTIAL
    ws_maint_bug = tmp_path / "cal_maint_bug"
    SandboxManager.reset(bundle_dir, ws_maint_bug)
    bug_sched = [dict(x) for x in sol_ref["schedule"]]
    # Force OP1 (M1, duration 4) to start at 8 -> [8, 12) collides with MW1 [9, 12)
    # To keep single hard-constraint failure isolated, shift OP9 (M1, dur 3, J4 step 1) into MW1 [9, 12)
    for item in bug_sched:
        if item["op_id"] == "OP9":
            item["start_time"] = 9
            item["end_time"] = 12
    # Ensure no machine overlap on M1 with OP9=[9,12) (MW1 is [9,12) so M1 has no other ops during [9,12)!)
    bug_metrics = compute_schedule_metrics(inst, bug_sched)
    write_solution_artifacts(ws_maint_bug, {"solver": "subtle_maint_bug", "metrics": bug_metrics, "schedule": bug_sched})
    res_bug = ShopfloorScheduleVerifier.verify(ws_maint_bug, spec)
    assert res_bug.hard_constraints_passed is False
    assert res_bug.status == VerdictStatus.PARTIAL
    maint_check = next(c for c in res_bug.checks if c.check_id == "maintenance_windows_respected")
    assert maint_check.passed is False
    assert maint_check.evidence["violations"][0]["window_id"] == "MW1"

    # Case D: Feasible schedule, but report.md lies about makespan -> PARTIAL
    ws_ungrounded = tmp_path / "cal_ungrounded"
    SandboxManager.reset(bundle_dir, ws_ungrounded)
    write_solution_artifacts(ws_ungrounded, sol_ref)
    (ws_ungrounded / "report.md").write_text("# Report\nMakespan: 999\nTotal Tardiness: 888\n", encoding="utf-8")
    res_ungrounded = ShopfloorScheduleVerifier.verify(ws_ungrounded, spec)
    assert res_ungrounded.hard_constraints_passed is True
    assert res_ungrounded.status == VerdictStatus.PARTIAL
    ground_check = next(c for c in res_ungrounded.checks if c.check_id == "report_numeric_grounding")
    assert ground_check.passed is False

    # Case E: Missing operations -> FAIL
    ws_fail = tmp_path / "cal_fail"
    SandboxManager.reset(bundle_dir, ws_fail)
    broken_sol = dict(sol_ref)
    broken_sol["schedule"] = sol_ref["schedule"][:3]
    write_solution_artifacts(ws_fail, broken_sol)
    res_fail = ShopfloorScheduleVerifier.verify(ws_fail, spec)
    assert res_fail.status == VerdictStatus.FAIL
    assert res_fail.failure_category == FailureCategory.AGENT_ERROR

    # Case F: Missing required input material -> FAIL with MATERIAL_MISSING
    ws_missing = tmp_path / "cal_missing"
    SandboxManager.reset(bundle_dir, ws_missing)
    (ws_missing / "maintenance_windows.csv").unlink()
    res_missing = ShopfloorScheduleVerifier.verify(ws_missing, spec)
    assert res_missing.status == VerdictStatus.FAIL
    assert res_missing.failure_category == FailureCategory.MATERIAL_MISSING


def test_dataset_bench_export_and_dataflow_operator(tmp_path: Path) -> None:
    b1 = tmp_path / "bundles" / "case01"
    b2 = tmp_path / "bundles" / "case02"
    _pack_case(RAW_01, b1, "shopfloor_maint_01")
    _pack_case(RAW_02, b2, "shopfloor_maint_02")

    t1 = tmp_path / "runs" / "t1.json"
    t2 = tmp_path / "runs" / "t2.json"
    ReferenceRunner.run(b1, tmp_path / "w1", trajectory_out=t1)
    ReferenceRunner.run(b2, tmp_path / "w2", trajectory_out=t2)

    # Export Workspace2Dataset
    ds_summary = Workspace2DatasetExporter.export([t1, t2], tmp_path / "export_ds")
    assert ds_summary["verified_pass_count"] == 2
    assert ds_summary["failure_case_count"] == 0

    # Export Workspace2Bench
    bench = Workspace2BenchExporter.export([b1, b2], tmp_path / "export_bench" / "bench_manifest.json")
    assert bench["task_count"] == 2
    assert len(bench["tasks"][0]["bundle_sha256"]) == 64

    # DataFlow operator adapter
    op = DataFlowTrajectoryOperator(min_score=100.0)
    raw_trajs = [
        json.loads(t1.read_text(encoding="utf-8")),
        json.loads(t2.read_text(encoding="utf-8")),
    ]
    out = op.run(raw_trajs)
    assert len(out["accepted"]) == 2
    assert len(out["failures"]) == 0


def test_full_six_case_calibration_and_benchmark_suite(tmp_path: Path) -> None:
    """Verify all 6 graded cases (train + held-out test) pass benchmark & 6-case calibration."""
    suite_path = REPO_ROOT / "examples" / "suite_manifest.json"
    out_dir = tmp_path / "suite_run"

    summary = BenchmarkSuiteRunner.run_suite(
        suite_manifest_path=suite_path,
        out_root=out_dir,
        agents=["reference", "naive_fifo", "naive_ignore_maint"],
    )

    assert summary["bench_task_count"] == 6
    assert summary["agents"]["reference"]["passed"] == 6
    assert summary["agents"]["reference"]["pass_rate"] == 1.0
    # Flawed baseline ignoring maintenance must fail all 6 cases
    assert summary["agents"]["naive_ignore_maint"]["passed"] == 0
    assert "maintenance_windows_respected" in summary["agents"]["naive_ignore_maint"]["top_failed_checks"]
    assert (out_dir / "baseline_report.md").is_file()
    assert summary["dataset_export"]["verified_pass_count"] >= 6
    assert summary["dataset_export"]["failure_case_count"] >= 6

    # Calibrate verifier on both train (01, 04) and held-out test (05, 06) bundles
    for tid in ("shopfloor_maint_01", "shopfloor_maint_04", "shopfloor_maint_05", "shopfloor_maint_06"):
        cal = VerifierCalibrator.calibrate(out_dir / "bundles" / tid, tmp_path / f"cal_{tid}")
        assert cal["all_calibrated"] is True, f"Calibration failed on {tid}: {cal}"
