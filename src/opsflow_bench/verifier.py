"""Dual-layer (process + result) deterministic verifier for shopfloor scheduling tasks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .packager import REQUIRED_SHOPFLOOR_FILES
from .reference_solver import ShopfloorInstance, compute_schedule_metrics, solve_workspace
from .schemas import CheckItem, FailureCategory, TaskSpec, Trajectory, VerdictStatus, VerificationResult


class ShopfloorScheduleVerifier:
    """Verifies artifacts, hard engineering constraints, objective tolerances, and process grounding."""

    @classmethod
    def verify(
        cls,
        workspace_dir: Path,
        spec: TaskSpec,
        trajectory: Trajectory | dict[str, Any] | None = None,
    ) -> VerificationResult:
        workspace_dir = Path(workspace_dir)
        checks: list[CheckItem] = []

        # 0. Check input materials exist (distinguish material_missing from agent_error)
        missing_inputs = [
            f for f in REQUIRED_SHOPFLOOR_FILES if not (workspace_dir / f).is_file()
        ]
        if missing_inputs:
            checks.append(
                CheckItem(
                    check_id="input_materials_present",
                    category="artifact",
                    passed=False,
                    severity="hard",
                    score=0.0,
                    max_score=10.0,
                    message=f"Missing required input files: {', '.join(missing_inputs)}",
                    evidence={"missing_inputs": missing_inputs},
                )
            )
            return VerificationResult(
                task_id=spec.task_id,
                task_version=spec.version,
                status=VerdictStatus.FAIL,
                total_score=0.0,
                max_score=100.0,
                hard_constraints_passed=False,
                failure_category=FailureCategory.MATERIAL_MISSING,
                checks=checks,
                metrics={},
                summary="Verification aborted: required input materials missing.",
            )

        inst = ShopfloorInstance.from_workspace(workspace_dir)

        # 1. Artifact presence & schema checks (20 pts)
        sched_path = workspace_dir / "schedule.json"
        report_path = workspace_dir / "report.md"

        files_ok = sched_path.is_file() and sched_path.stat().st_size > 0 and report_path.is_file() and report_path.stat().st_size > 0
        checks.append(
            CheckItem(
                check_id="artifact_files_exist",
                category="artifact",
                passed=files_ok,
                severity="hard",
                score=10.0 if files_ok else 0.0,
                max_score=10.0,
                message="Both schedule.json and report.md exist and are non-empty."
                if files_ok
                else "Missing or empty schedule.json / report.md.",
                evidence={
                    "schedule_exists": sched_path.is_file(),
                    "report_exists": report_path.is_file(),
                },
            )
        )

        if not sched_path.is_file():
            return VerificationResult(
                task_id=spec.task_id,
                task_version=spec.version,
                status=VerdictStatus.FAIL,
                total_score=0.0,
                max_score=100.0,
                hard_constraints_passed=False,
                failure_category=FailureCategory.AGENT_ERROR,
                checks=checks,
                metrics={},
                summary="schedule.json was not produced.",
            )

        try:
            raw_payload = json.loads(sched_path.read_text(encoding="utf-8"))
            schedule_list = raw_payload["schedule"] if isinstance(raw_payload, dict) else raw_payload
            if not isinstance(schedule_list, list):
                raise ValueError("'schedule' must be a list")
        except Exception as exc:
            checks.append(
                CheckItem(
                    check_id="schedule_schema_valid",
                    category="artifact",
                    passed=False,
                    severity="hard",
                    score=0.0,
                    max_score=10.0,
                    message=f"Invalid schedule.json format: {exc}",
                    evidence={"error": str(exc)},
                )
            )
            return VerificationResult(
                task_id=spec.task_id,
                task_version=spec.version,
                status=VerdictStatus.FAIL,
                total_score=sum(c.score for c in checks),
                max_score=100.0,
                hard_constraints_passed=False,
                failure_category=FailureCategory.AGENT_ERROR,
                checks=checks,
                metrics={},
                summary="schedule.json failed schema parsing.",
            )

        schema_errors: list[str] = []
        seen_ops: set[str] = set()
        duplicate_ops: list[str] = []
        unknown_ops: list[str] = []
        mismatched_ops: list[dict[str, Any]] = []
        parsed_ops: dict[str, dict[str, Any]] = {}

        for idx, entry in enumerate(schedule_list):
            if not isinstance(entry, dict):
                schema_errors.append(f"Row {idx} is not an object")
                continue
            for field in ("op_id", "job_id", "machine_id", "start_time", "end_time"):
                if field not in entry:
                    schema_errors.append(f"Row {idx} missing field '{field}'")
            if schema_errors:
                continue

            op_id = str(entry["op_id"])
            if op_id in seen_ops:
                duplicate_ops.append(op_id)
                continue
            seen_ops.add(op_id)

            if op_id not in inst.operations:
                unknown_ops.append(op_id)
                continue

            ref_op = inst.operations[op_id]
            try:
                st = int(entry["start_time"])
                et = int(entry["end_time"])
            except (TypeError, ValueError):
                schema_errors.append(f"Op {op_id} has non-integer start/end time")
                continue

            if (
                str(entry["job_id"]) != ref_op.job_id
                or str(entry["machine_id"]) != ref_op.machine_id
                or (et - st) != ref_op.duration
                or st < 0
            ):
                mismatched_ops.append(
                    {
                        "op_id": op_id,
                        "expected": {
                            "job_id": ref_op.job_id,
                            "machine_id": ref_op.machine_id,
                            "duration": ref_op.duration,
                        },
                        "actual": {
                            "job_id": entry["job_id"],
                            "machine_id": entry["machine_id"],
                            "start_time": st,
                            "end_time": et,
                        },
                    }
                )
            parsed_ops[op_id] = {
                "op_id": op_id,
                "job_id": ref_op.job_id,
                "machine_id": ref_op.machine_id,
                "step_order": ref_op.step_order,
                "start_time": st,
                "end_time": et,
            }

        missing_ops = sorted(set(inst.operations.keys()) - seen_ops)
        schema_ok = (
            not schema_errors
            and not duplicate_ops
            and not unknown_ops
            and not missing_ops
            and not mismatched_ops
        )
        checks.append(
            CheckItem(
                check_id="all_operations_valid",
                category="artifact",
                passed=schema_ok,
                severity="hard",
                score=10.0 if schema_ok else 0.0,
                max_score=10.0,
                message="All operations are scheduled once with exact job, machine, and duration."
                if schema_ok
                else "Operation coverage or attribute mismatch detected.",
                evidence={
                    "schema_errors": schema_errors[:5],
                    "missing_ops": missing_ops[:10],
                    "duplicate_ops": duplicate_ops[:10],
                    "unknown_ops": unknown_ops[:10],
                    "mismatched_ops": mismatched_ops[:5],
                },
            )
        )

        # 2. Hard Engineering Constraints (50 pts total: 10 + 15 + 15 + 10)
        # 2a. Release time
        release_violations: list[dict[str, Any]] = []
        for op_id, item in parsed_ops.items():
            job = inst.jobs[item["job_id"]]
            if item["start_time"] < job.release_time:
                release_violations.append(
                    {
                        "op_id": op_id,
                        "job_id": job.job_id,
                        "start_time": item["start_time"],
                        "release_time": job.release_time,
                    }
                )
        checks.append(
            CheckItem(
                check_id="release_time_respected",
                category="hard_constraint",
                passed=len(release_violations) == 0,
                severity="hard",
                score=10.0 if not release_violations else 0.0,
                max_score=10.0,
                message="All operations start on or after their job release_time."
                if not release_violations
                else f"{len(release_violations)} operation(s) violate job release_time.",
                evidence={"violations": release_violations},
            )
        )

        # 2b. Job precedence
        precedence_violations: list[dict[str, Any]] = []
        by_job: dict[str, list[dict[str, Any]]] = {}
        for item in parsed_ops.values():
            by_job.setdefault(item["job_id"], []).append(item)
        for jid, items in by_job.items():
            items.sort(key=lambda x: x["step_order"])
            for prev_op, next_op in zip(items, items[1:]):
                if next_op["start_time"] < prev_op["end_time"]:
                    precedence_violations.append(
                        {
                            "job_id": jid,
                            "prev_op": prev_op["op_id"],
                            "prev_end": prev_op["end_time"],
                            "next_op": next_op["op_id"],
                            "next_start": next_op["start_time"],
                        }
                    )
        checks.append(
            CheckItem(
                check_id="precedence_respected",
                category="hard_constraint",
                passed=len(precedence_violations) == 0,
                severity="hard",
                score=15.0 if not precedence_violations else 0.0,
                max_score=15.0,
                message="All job step precedence constraints are satisfied."
                if not precedence_violations
                else f"{len(precedence_violations)} precedence violation(s) found.",
                evidence={"violations": precedence_violations},
            )
        )

        # 2c. Machine non-overlap
        overlap_violations: list[dict[str, Any]] = []
        by_machine: dict[str, list[dict[str, Any]]] = {}
        for item in parsed_ops.values():
            by_machine.setdefault(item["machine_id"], []).append(item)
        for mid, items in by_machine.items():
            items.sort(key=lambda x: (x["start_time"], x["end_time"]))
            for a, b in zip(items, items[1:]):
                if b["start_time"] < a["end_time"]:
                    overlap_violations.append(
                        {
                            "machine_id": mid,
                            "op_a": a["op_id"],
                            "interval_a": [a["start_time"], a["end_time"]],
                            "op_b": b["op_id"],
                            "interval_b": [b["start_time"], b["end_time"]],
                        }
                    )
        checks.append(
            CheckItem(
                check_id="machine_non_overlap",
                category="hard_constraint",
                passed=len(overlap_violations) == 0,
                severity="hard",
                score=15.0 if not overlap_violations else 0.0,
                max_score=15.0,
                message="No machine has overlapping operations."
                if not overlap_violations
                else f"{len(overlap_violations)} machine overlap conflict(s) found.",
                evidence={"violations": overlap_violations},
            )
        )

        # 2d. Maintenance windows
        maint_violations: list[dict[str, Any]] = []
        for item in parsed_ops.values():
            for w in inst.maintenance_windows:
                if w.machine_id == item["machine_id"]:
                    if item["start_time"] < w.end_time and item["end_time"] > w.start_time:
                        maint_violations.append(
                            {
                                "op_id": item["op_id"],
                                "machine_id": item["machine_id"],
                                "op_interval": [item["start_time"], item["end_time"]],
                                "window_id": w.window_id,
                                "window_interval": [w.start_time, w.end_time],
                            }
                        )
        checks.append(
            CheckItem(
                check_id="maintenance_windows_respected",
                category="hard_constraint",
                passed=len(maint_violations) == 0,
                severity="hard",
                score=10.0 if not maint_violations else 0.0,
                max_score=10.0,
                message="No operation collides with any scheduled maintenance window."
                if not maint_violations
                else f"{len(maint_violations)} maintenance window collision(s) found.",
                evidence={"violations": maint_violations},
            )
        )

        # 3. Objective quality & tolerance (20 pts: 10 makespan + 10 tardiness)
        metrics = compute_schedule_metrics(inst, list(parsed_ops.values()))
        ref_makespan = spec.reference_metrics.get("makespan")
        if ref_makespan is None:
            ref_sol = solve_workspace(workspace_dir)
            ref_makespan = ref_sol["metrics"]["makespan"]
        metrics["reference_makespan"] = ref_makespan

        makespan_limit = ref_makespan * spec.tolerances.max_makespan_ratio
        makespan_ok = metrics["makespan"] <= makespan_limit + 1e-9
        checks.append(
            CheckItem(
                check_id="makespan_within_tolerance",
                category="objective",
                passed=makespan_ok,
                severity="soft",
                score=10.0 if makespan_ok else 0.0,
                max_score=10.0,
                message=(
                    f"Makespan {metrics['makespan']} <= tolerance limit {makespan_limit:.2f} "
                    f"(ref={ref_makespan}, ratio={spec.tolerances.max_makespan_ratio})."
                ),
                evidence={
                    "actual_makespan": metrics["makespan"],
                    "reference_makespan": ref_makespan,
                    "limit": makespan_limit,
                },
            )
        )

        tardiness_ok = metrics["total_tardiness"] <= spec.tolerances.max_total_tardiness + 1e-9
        checks.append(
            CheckItem(
                check_id="tardiness_within_tolerance",
                category="objective",
                passed=tardiness_ok,
                severity="soft",
                score=10.0 if tardiness_ok else 0.0,
                max_score=10.0,
                message=(
                    f"Total tardiness {metrics['total_tardiness']} <= tolerance "
                    f"{spec.tolerances.max_total_tardiness}."
                ),
                evidence={
                    "actual_total_tardiness": metrics["total_tardiness"],
                    "tardy_jobs": metrics["tardy_jobs"],
                    "limit": spec.tolerances.max_total_tardiness,
                },
            )
        )

        # 4. Process & report grounding (10 pts: 5 report + 5 trajectory tool grounding)
        report_text = report_path.read_text(encoding="utf-8") if report_path.is_file() else ""
        has_makespan_num = bool(re.search(rf"\b{metrics['makespan']}\b", report_text))
        has_tardiness_num = bool(re.search(rf"\b{metrics['total_tardiness']}\b", report_text))
        report_grounded = has_makespan_num and has_tardiness_num
        checks.append(
            CheckItem(
                check_id="report_numeric_grounding",
                category="process",
                passed=report_grounded,
                severity="soft",
                score=5.0 if report_grounded else 0.0,
                max_score=5.0,
                message="report.md accurately reports the computed makespan and total tardiness."
                if report_grounded
                else "report.md is missing or inconsistent with computed makespan/tardiness.",
                evidence={
                    "expected_makespan": metrics["makespan"],
                    "makespan_found": has_makespan_num,
                    "expected_tardiness": metrics["total_tardiness"],
                    "tardiness_found": has_tardiness_num,
                },
            )
        )

        traj_ok = True
        traj_msg = "No trajectory provided; process tool check skipped (full credit)."
        traj_evidence: dict[str, Any] = {"checked": False}
        if trajectory is not None:
            steps = trajectory.steps if isinstance(trajectory, Trajectory) else trajectory.get("steps", [])
            tool_names = [
                (s.tool_name if hasattr(s, "tool_name") else s.get("tool_name", ""))
                for s in steps
            ]
            read_tools = {"list_files", "read_file", "query_sqlite"}
            inspected = any(t in read_tools for t in tool_names)
            traj_ok = inspected and len(steps) > 0
            traj_msg = (
                "Agent inspected workspace inputs via tools before producing outputs."
                if traj_ok
                else "Trajectory shows no workspace inspection before writing outputs."
            )
            traj_evidence = {"checked": True, "step_count": len(steps), "tools_used": tool_names}
        checks.append(
            CheckItem(
                check_id="process_tool_grounding",
                category="process",
                passed=traj_ok,
                severity="soft",
                score=5.0 if traj_ok else 0.0,
                max_score=5.0,
                message=traj_msg,
                evidence=traj_evidence,
            )
        )

        # Aggregate verdict
        hard_checks = [c for c in checks if c.severity == "hard"]
        failed_hard = [c for c in hard_checks if not c.passed]
        hard_all_passed = len(failed_hard) == 0

        objective_checks = [c for c in checks if c.category == "objective"]
        objective_all_passed = all(c.passed for c in objective_checks)

        total_score = round(sum(c.score for c in checks), 2)
        max_score = round(sum(c.max_score for c in checks), 2)

        if hard_all_passed and objective_all_passed and report_grounded and traj_ok:
            status = VerdictStatus.PASS
            failure_cat = FailureCategory.NONE
            summary = f"PASS ({total_score}/{max_score}): all hard constraints, tolerances, and grounding checks passed."
        elif hard_all_passed:
            status = VerdictStatus.PARTIAL
            failure_cat = FailureCategory.AGENT_ERROR
            summary = f"PARTIAL ({total_score}/{max_score}): feasible schedule, but objective tolerance or report grounding failed."
        elif schema_ok and len(failed_hard) == 1:
            status = VerdictStatus.PARTIAL
            failure_cat = FailureCategory.AGENT_ERROR
            summary = (
                f"PARTIAL ({total_score}/{max_score}): schedule covers all operations but violates "
                f"hard constraint '{failed_hard[0].check_id}'."
            )
        else:
            status = VerdictStatus.FAIL
            failure_cat = FailureCategory.AGENT_ERROR
            summary = (
                f"FAIL ({total_score}/{max_score}): {len(failed_hard)} hard check(s) failed "
                f"({', '.join(c.check_id for c in failed_hard)})."
            )

        return VerificationResult(
            task_id=spec.task_id,
            task_version=spec.version,
            status=status,
            total_score=total_score,
            max_score=max_score,
            hard_constraints_passed=hard_all_passed,
            failure_category=failure_cat,
            checks=checks,
            metrics=metrics,
            summary=summary,
        )
