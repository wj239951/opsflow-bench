"""Pure-Python deterministic reference solver for shopfloor scheduling with maintenance windows.

Requires no external solver packages so clean-room reproduction works out of the box.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Machine:
    machine_id: str
    name: str
    capacity_units: int
    hourly_cost: float


@dataclass(frozen=True)
class Job:
    job_id: str
    product: str
    priority: int
    release_time: int
    due_time: int


@dataclass(frozen=True)
class Operation:
    op_id: str
    job_id: str
    step_order: int
    machine_id: str
    duration: int


@dataclass(frozen=True)
class MaintenanceWindow:
    window_id: str
    machine_id: str
    start_time: int
    end_time: int
    reason: str


@dataclass
class ShopfloorInstance:
    machines: dict[str, Machine]
    jobs: dict[str, Job]
    operations: dict[str, Operation]
    maintenance_windows: list[MaintenanceWindow]

    @classmethod
    def from_workspace(cls, workspace_dir: Path) -> "ShopfloorInstance":
        workspace_dir = Path(workspace_dir)
        machines: dict[str, Machine] = {}
        with (workspace_dir / "machines.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                m = Machine(
                    machine_id=r["machine_id"].strip(),
                    name=r["name"].strip(),
                    capacity_units=int(r["capacity_units"]),
                    hourly_cost=float(r["hourly_cost"]),
                )
                machines[m.machine_id] = m

        jobs: dict[str, Job] = {}
        with (workspace_dir / "jobs.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                j = Job(
                    job_id=r["job_id"].strip(),
                    product=r["product"].strip(),
                    priority=int(r["priority"]),
                    release_time=int(r["release_time"]),
                    due_time=int(r["due_time"]),
                )
                jobs[j.job_id] = j

        operations: dict[str, Operation] = {}
        with (workspace_dir / "operations.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                op = Operation(
                    op_id=r["op_id"].strip(),
                    job_id=r["job_id"].strip(),
                    step_order=int(r["step_order"]),
                    machine_id=r["machine_id"].strip(),
                    duration=int(r["duration"]),
                )
                operations[op.op_id] = op

        windows: list[MaintenanceWindow] = []
        with (workspace_dir / "maintenance_windows.csv").open(
            "r", encoding="utf-8-sig", newline=""
        ) as f:
            for r in csv.DictReader(f):
                windows.append(
                    MaintenanceWindow(
                        window_id=r["window_id"].strip(),
                        machine_id=r["machine_id"].strip(),
                        start_time=int(r["start_time"]),
                        end_time=int(r["end_time"]),
                        reason=r["reason"].strip(),
                    )
                )

        return cls(
            machines=machines,
            jobs=jobs,
            operations=operations,
            maintenance_windows=windows,
        )


def _find_earliest_slot(
    earliest_start: int,
    duration: int,
    blocked_intervals: list[tuple[int, int]],
) -> int:
    """Find earliest integer start >= earliest_start not overlapping any blocked [s, e)."""
    candidate = earliest_start
    sorted_blocks = sorted(blocked_intervals)
    changed = True
    while changed:
        changed = False
        cand_end = candidate + duration
        for bs, be in sorted_blocks:
            if candidate < be and cand_end > bs:
                candidate = be
                cand_end = candidate + duration
                changed = True
    return candidate


def _simulate_dispatch(
    inst: ShopfloorInstance,
    rule: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a feasible non-delay schedule using a dispatching priority rule."""
    # Group operations by job sorted by step_order
    job_ops: dict[str, list[Operation]] = {}
    for op in inst.operations.values():
        job_ops.setdefault(op.job_id, []).append(op)
    for ops in job_ops.values():
        ops.sort(key=lambda o: o.step_order)

    # Precompute remaining work per operation
    rem_work: dict[str, int] = {}
    for jid, ops in job_ops.items():
        acc = 0
        for op in reversed(ops):
            acc += op.duration
            rem_work[op.op_id] = acc

    # Track blocked intervals per machine (maintenance windows + already scheduled ops)
    machine_blocks: dict[str, list[tuple[int, int]]] = {mid: [] for mid in inst.machines}
    for w in inst.maintenance_windows:
        machine_blocks.setdefault(w.machine_id, []).append((w.start_time, w.end_time))

    next_idx: dict[str, int] = {jid: 0 for jid in job_ops}
    job_ready: dict[str, int] = {jid: inst.jobs[jid].release_time for jid in job_ops}

    scheduled: list[dict[str, Any]] = []
    total_ops = len(inst.operations)

    while len(scheduled) < total_ops:
        ready_ops: list[tuple[Operation, int]] = []
        for jid, ops in job_ops.items():
            idx = next_idx[jid]
            if idx < len(ops):
                op = ops[idx]
                est = _find_earliest_slot(
                    job_ready[jid], op.duration, machine_blocks[op.machine_id]
                )
                ready_ops.append((op, est))

        def sort_key(item: tuple[Operation, int]) -> tuple[Any, ...]:
            op, est = item
            job = inst.jobs[op.job_id]
            ect = est + op.duration
            if rule == "edd":
                return (job.due_time, est, -job.priority, op.op_id)
            if rule == "mwkr":
                return (est, -rem_work[op.op_id], job.due_time, op.op_id)
            if rule == "spt":
                return (est, op.duration, job.due_time, op.op_id)
            if rule == "ect_edd":
                return (ect, job.due_time, -job.priority, op.op_id)
            if rule == "slack":
                slack = job.due_time - (est + rem_work[op.op_id])
                return (slack, est, -job.priority, op.op_id)
            if rule == "priority_edd":
                return (-job.priority, job.due_time, est, op.op_id)
            # reverse tie-break for generating valid alternative solutions
            if rule == "edd_alt":
                return (job.due_time, est, job.priority, tuple(-ord(c) for c in op.op_id))
            return (est, op.op_id)

        ready_ops.sort(key=sort_key)
        chosen_op, start_t = ready_ops[0]
        end_t = start_t + chosen_op.duration

        machine_blocks[chosen_op.machine_id].append((start_t, end_t))
        job_ready[chosen_op.job_id] = end_t
        next_idx[chosen_op.job_id] += 1

        scheduled.append(
            {
                "op_id": chosen_op.op_id,
                "job_id": chosen_op.job_id,
                "step_order": chosen_op.step_order,
                "machine_id": chosen_op.machine_id,
                "start_time": start_t,
                "end_time": end_t,
            }
        )

    scheduled.sort(key=lambda x: (x["start_time"], x["machine_id"], x["op_id"]))
    metrics = compute_schedule_metrics(inst, scheduled)
    return scheduled, metrics


def compute_schedule_metrics(
    inst: ShopfloorInstance,
    schedule: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute makespan, total tardiness, and per-job completion times."""
    job_completion: dict[str, int] = {}
    makespan = 0
    for item in schedule:
        end_t = int(item["end_time"])
        makespan = max(makespan, end_t)
        jid = item["job_id"]
        job_completion[jid] = max(job_completion.get(jid, 0), end_t)

    total_tardiness = 0
    tardy_jobs: list[str] = []
    for jid, job in inst.jobs.items():
        comp = job_completion.get(jid, 0)
        tard = max(0, comp - job.due_time)
        total_tardiness += tard
        if tard > 0:
            tardy_jobs.append(jid)

    return {
        "makespan": makespan,
        "total_tardiness": total_tardiness,
        "tardy_jobs": sorted(tardy_jobs),
        "job_completion": dict(sorted(job_completion.items())),
        "scheduled_operations": len(schedule),
    }


def solve_workspace(
    workspace_dir: Path,
    rules: tuple[str, ...] = ("slack", "edd", "ect_edd", "mwkr", "spt", "priority_edd"),
) -> dict[str, Any]:
    """Run multiple dispatching heuristics and pick the best feasible schedule."""
    inst = ShopfloorInstance.from_workspace(workspace_dir)
    best_sched: list[dict[str, Any]] | None = None
    best_metrics: dict[str, Any] | None = None
    best_rule = ""

    for rule in rules:
        sched, metrics = _simulate_dispatch(inst, rule)
        if best_metrics is None or (
            metrics["total_tardiness"],
            metrics["makespan"],
        ) < (best_metrics["total_tardiness"], best_metrics["makespan"]):
            best_sched = sched
            best_metrics = metrics
            best_rule = rule

    assert best_sched is not None and best_metrics is not None
    return {
        "solver": f"opsflow_reference_dispatch:{best_rule}",
        "metrics": best_metrics,
        "schedule": best_sched,
    }


def write_solution_artifacts(workspace_dir: Path, solution: dict[str, Any]) -> list[str]:
    """Write schedule.json and report.md into workspace_dir."""
    workspace_dir = Path(workspace_dir)
    sched_path = workspace_dir / "schedule.json"
    report_path = workspace_dir / "report.md"

    sched_path.write_text(
        json.dumps(solution, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    m = solution["metrics"]
    lines = [
        "# Shopfloor Scheduling Optimization Report",
        "",
        f"- Solver: `{solution.get('solver', 'unknown')}`",
        f"- Makespan: **{m['makespan']}**",
        f"- Total Tardiness: **{m['total_tardiness']}**",
        f"- Scheduled Operations: **{m['scheduled_operations']}**",
        "",
        "## Job Completion Summary",
        "",
    ]
    for jid, comp in sorted(m.get("job_completion", {}).items()):
        lines.append(f"- `{jid}`: completion = {comp}")
    lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")

    return ["schedule.json", "report.md"]
