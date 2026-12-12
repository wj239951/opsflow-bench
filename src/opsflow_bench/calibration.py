"""Automated 6-case verifier calibration suite (Acceptance Criterion 3)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .reference_solver import (
    ShopfloorInstance,
    _simulate_dispatch,
    compute_schedule_metrics,
    solve_workspace,
    write_solution_artifacts,
)
from .sandbox import SandboxManager
from .schemas import FailureCategory, VerdictStatus
from .verifier import ShopfloorScheduleVerifier


def _make_distinct_valid_alternative(
    inst: ShopfloorInstance,
    ref_sol: dict[str, Any],
    max_makespan_limit: float,
) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    """Construct a valid schedule distinct from ref_sol without violating any hard constraint."""
    for rule in ("edd_alt", "mwkr", "spt", "priority_edd", "ect_edd", "edd"):
        alt_sched, alt_metrics = _simulate_dispatch(inst, rule)
        if (
            alt_sched != ref_sol["schedule"]
            and alt_metrics["makespan"] <= max_makespan_limit
            and alt_metrics["total_tardiness"] <= ref_sol["metrics"]["total_tardiness"]
        ):
            return alt_sched, alt_metrics, True

    # Fallback: safely shift one non-critical last operation of a job by +1 if feasible
    alt_sched = [dict(x) for x in ref_sol["schedule"]]
    by_job: dict[str, list[dict[str, Any]]] = {}
    for item in alt_sched:
        by_job.setdefault(item["job_id"], []).append(item)
    for ops in by_job.values():
        ops.sort(key=lambda o: o["step_order"])

    for item in reversed(alt_sched):
        job_ops = by_job[item["job_id"]]
        if job_ops[-1]["op_id"] != item["op_id"]:
            continue
        new_s = item["start_time"] + 1
        new_e = item["end_time"] + 1
        if new_e > inst.jobs[item["job_id"]].due_time or new_e > max_makespan_limit:
            continue
        # Check no machine overlap or maintenance window overlap
        conflict = False
        for other in alt_sched:
            if other["op_id"] == item["op_id"] or other["machine_id"] != item["machine_id"]:
                continue
            if new_s < other["end_time"] and new_e > other["start_time"]:
                conflict = True
                break
        for w in inst.maintenance_windows:
            if w.machine_id == item["machine_id"] and new_s < w.end_time and new_e > w.start_time:
                conflict = True
                break
        if not conflict:
            item["start_time"] = new_s
            item["end_time"] = new_e
            return alt_sched, compute_schedule_metrics(inst, alt_sched), True

    return ref_sol["schedule"], ref_sol["metrics"], False


def _inject_single_maintenance_collision(
    inst: ShopfloorInstance,
    ref_sol: dict[str, Any],
) -> tuple[list[dict[str, Any]], str]:
    """Place one operation inside a maintenance window on its machine without causing other overlaps."""
    sched = [dict(x) for x in ref_sol["schedule"]]
    by_job: dict[str, list[dict[str, Any]]] = {}
    for item in sched:
        by_job.setdefault(item["job_id"], []).append(item)
    for ops in by_job.values():
        ops.sort(key=lambda o: o["step_order"])

    # Prefer placing a step-1 or last-step op into a maintenance window on its machine where no other op runs
    for w in inst.maintenance_windows:
        for item in sched:
            if item["machine_id"] != w.machine_id:
                continue
            dur = item["end_time"] - item["start_time"]
            job_ops = by_job[item["job_id"]]
            idx = next(i for i, o in enumerate(job_ops) if o["op_id"] == item["op_id"])
            earliest = inst.jobs[item["job_id"]].release_time
            if idx > 0:
                earliest = max(earliest, job_ops[idx - 1]["end_time"])
            latest_end = 10**9
            if idx + 1 < len(job_ops):
                latest_end = job_ops[idx + 1]["start_time"]

            # Pick start inside [w.start_time, w.end_time) that satisfies release & precedence & no machine overlap
            for cand_s in range(max(earliest, w.start_time - dur + 1), w.end_time):
                cand_e = cand_s + dur
                if cand_e > latest_end:
                    continue
                if not (cand_s < w.end_time and cand_e > w.start_time):
                    continue
                overlap = any(
                    other["op_id"] != item["op_id"]
                    and other["machine_id"] == item["machine_id"]
                    and cand_s < other["end_time"]
                    and cand_e > other["start_time"]
                    for other in sched
                )
                if not overlap:
                    item["start_time"] = cand_s
                    item["end_time"] = cand_e
                    return sched, w.window_id

    # Fallback: force the first op on the first window's machine to start at window.start_time
    w0 = inst.maintenance_windows[0]
    for item in sched:
        if item["machine_id"] == w0.machine_id:
            dur = item["end_time"] - item["start_time"]
            item["start_time"] = w0.start_time
            item["end_time"] = w0.start_time + dur
            return sched, w0.window_id
    return sched, ""


class VerifierCalibrator:
    """Runs 6 calibration scenarios against a bundle to prove verifier discrimination."""

    @classmethod
    def calibrate(cls, bundle_dir: Path, work_root: Path) -> dict[str, Any]:
        bundle_dir = Path(bundle_dir).resolve()
        work_root = Path(work_root).resolve()
        if work_root.exists():
            shutil.rmtree(work_root)
        work_root.mkdir(parents=True, exist_ok=True)

        spec = SandboxManager.load_spec(bundle_dir)
        ws_ref = work_root / "01_reference_pass"
        SandboxManager.reset(bundle_dir, ws_ref)
        inst = ShopfloorInstance.from_workspace(ws_ref)
        ref_sol = solve_workspace(ws_ref)
        ref_makespan = spec.reference_metrics.get("makespan", ref_sol["metrics"]["makespan"])
        max_ms_limit = ref_makespan * spec.tolerances.max_makespan_ratio

        cases: list[dict[str, Any]] = []

        # 1. Reference optimal -> PASS
        write_solution_artifacts(ws_ref, ref_sol)
        r1 = ShopfloorScheduleVerifier.verify(ws_ref, spec)
        cases.append(
            {
                "case_id": "01_reference_optimal",
                "expected_status": VerdictStatus.PASS.value,
                "actual_status": r1.status.value,
                "score": r1.total_score,
                "hard_constraints_passed": r1.hard_constraints_passed,
                "failure_category": r1.failure_category.value,
                "matched": r1.status == VerdictStatus.PASS and r1.hard_constraints_passed,
                "summary": r1.summary,
            }
        )

        # 2. Distinct valid alternative -> PASS
        ws_alt = work_root / "02_valid_alternative"
        SandboxManager.reset(bundle_dir, ws_alt)
        alt_sched, alt_metrics, is_distinct = _make_distinct_valid_alternative(inst, ref_sol, max_ms_limit)
        write_solution_artifacts(
            ws_alt,
            {"solver": "calibration_alternative", "metrics": alt_metrics, "schedule": alt_sched},
        )
        r2 = ShopfloorScheduleVerifier.verify(ws_alt, spec)
        cases.append(
            {
                "case_id": "02_valid_alternative",
                "expected_status": VerdictStatus.PASS.value,
                "actual_status": r2.status.value,
                "score": r2.total_score,
                "hard_constraints_passed": r2.hard_constraints_passed,
                "failure_category": r2.failure_category.value,
                "distinct_from_reference": is_distinct,
                "matched": r2.status == VerdictStatus.PASS and r2.hard_constraints_passed,
                "summary": r2.summary,
            }
        )

        # 3. Subtle maintenance collision -> PARTIAL (with hard_constraints_passed=False)
        ws_maint = work_root / "03_subtle_maint_collision"
        SandboxManager.reset(bundle_dir, ws_maint)
        bug_sched, target_window = _inject_single_maintenance_collision(inst, ref_sol)
        bug_metrics = compute_schedule_metrics(inst, bug_sched)
        write_solution_artifacts(
            ws_maint,
            {"solver": "calibration_maint_collision", "metrics": bug_metrics, "schedule": bug_sched},
        )
        r3 = ShopfloorScheduleVerifier.verify(ws_maint, spec)
        maint_chk = next(c for c in r3.checks if c.check_id == "maintenance_windows_respected")
        cases.append(
            {
                "case_id": "03_subtle_maint_collision",
                "expected_status": VerdictStatus.PARTIAL.value,
                "actual_status": r3.status.value,
                "score": r3.total_score,
                "hard_constraints_passed": r3.hard_constraints_passed,
                "failure_category": r3.failure_category.value,
                "target_window": target_window,
                "matched": (not r3.hard_constraints_passed) and (not maint_chk.passed) and r3.status in (VerdictStatus.PARTIAL, VerdictStatus.FAIL),
                "summary": r3.summary,
            }
        )

        # 4. Ungrounded report (feasible schedule, fabricated report numbers) -> PARTIAL
        ws_rep = work_root / "04_ungrounded_report"
        SandboxManager.reset(bundle_dir, ws_rep)
        write_solution_artifacts(ws_rep, ref_sol)
        (ws_rep / "report.md").write_text(
            "# Report\n- Makespan: 9999\n- Total Tardiness: 8888\n",
            encoding="utf-8",
        )
        r4 = ShopfloorScheduleVerifier.verify(ws_rep, spec)
        rep_chk = next(c for c in r4.checks if c.check_id == "report_numeric_grounding")
        cases.append(
            {
                "case_id": "04_ungrounded_report",
                "expected_status": VerdictStatus.PARTIAL.value,
                "actual_status": r4.status.value,
                "score": r4.total_score,
                "hard_constraints_passed": r4.hard_constraints_passed,
                "failure_category": r4.failure_category.value,
                "matched": r4.status == VerdictStatus.PARTIAL and r4.hard_constraints_passed and (not rep_chk.passed),
                "summary": r4.summary,
            }
        )

        # 5. Incomplete schedule (dropped operations) -> FAIL (agent_error)
        ws_fail = work_root / "05_incomplete_fail"
        SandboxManager.reset(bundle_dir, ws_fail)
        bad_sol = dict(ref_sol)
        bad_sol["schedule"] = ref_sol["schedule"][: max(1, len(ref_sol["schedule"]) // 3)]
        write_solution_artifacts(ws_fail, bad_sol)
        r5 = ShopfloorScheduleVerifier.verify(ws_fail, spec)
        cases.append(
            {
                "case_id": "05_incomplete_fail",
                "expected_status": VerdictStatus.FAIL.value,
                "actual_status": r5.status.value,
                "score": r5.total_score,
                "hard_constraints_passed": r5.hard_constraints_passed,
                "failure_category": r5.failure_category.value,
                "matched": r5.status == VerdictStatus.FAIL and r5.failure_category == FailureCategory.AGENT_ERROR,
                "summary": r5.summary,
            }
        )

        # 6. Missing input file -> FAIL (material_missing)
        ws_miss = work_root / "06_material_missing"
        SandboxManager.reset(bundle_dir, ws_miss)
        (ws_miss / "maintenance_windows.csv").unlink()
        r6 = ShopfloorScheduleVerifier.verify(ws_miss, spec)
        cases.append(
            {
                "case_id": "06_material_missing",
                "expected_status": VerdictStatus.FAIL.value,
                "actual_status": r6.status.value,
                "score": r6.total_score,
                "hard_constraints_passed": r6.hard_constraints_passed,
                "failure_category": r6.failure_category.value,
                "matched": r6.status == VerdictStatus.FAIL and r6.failure_category == FailureCategory.MATERIAL_MISSING,
                "summary": r6.summary,
            }
        )

        return {
            "task_id": spec.task_id,
            "task_version": spec.version,
            "all_calibrated": all(c["matched"] for c in cases),
            "passed_cases": sum(1 for c in cases if c["matched"]),
            "total_cases": len(cases),
            "cases": cases,
        }
