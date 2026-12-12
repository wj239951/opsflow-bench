"""Batch benchmark runner, naive baselines, failure taxonomy, and Markdown report generator."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .exporter import Workspace2BenchExporter, Workspace2DatasetExporter
from .packager import WorkspacePackager
from .reference_solver import solve_workspace
from .runner import OllamaNativeAgentRunner, OpenAIAgentRunner, ReferenceRunner, ReplayEngine, TrajectoryRecorder
from .sandbox import SandboxManager
from .schemas import Trajectory
from .utils import canonical_json, utc_now_iso


NAIVE_FIFO_SCRIPT = '''"""Naive FIFO baseline: respects maintenance windows but ignores due dates & slack."""
import json
from pathlib import Path
from opsflow_bench.reference_solver import ShopfloorInstance, _simulate_dispatch, write_solution_artifacts

inst = ShopfloorInstance.from_workspace(Path("."))
sched, metrics = _simulate_dispatch(inst, "fifo")
sol = {"solver": "naive_fifo_baseline", "metrics": metrics, "schedule": sched}
written = write_solution_artifacts(Path("."), sol)
print(json.dumps({"written": written, "metrics": metrics}, ensure_ascii=False))
'''

NAIVE_IGNORE_MAINT_SCRIPT = '''"""Flawed baseline mimicking agents that ignore maintenance_windows.csv."""
import json
from pathlib import Path
from opsflow_bench.reference_solver import ShopfloorInstance, _simulate_dispatch, write_solution_artifacts

inst = ShopfloorInstance.from_workspace(Path("."))
inst_no_maint = ShopfloorInstance(
    machines=inst.machines,
    jobs=inst.jobs,
    operations=inst.operations,
    maintenance_windows=[],
)
sched, metrics = _simulate_dispatch(inst_no_maint, "edd")
sol = {"solver": "naive_ignore_maintenance", "metrics": metrics, "schedule": sched}
written = write_solution_artifacts(Path("."), sol)
print(json.dumps({"written": written, "metrics": metrics}, ensure_ascii=False))
'''


class NaiveBaselineRunner:
    """Executes reproducible weak baselines to test benchmark discrimination and collect failure traces."""

    @staticmethod
    def run(
        bundle_dir: Path,
        workdir: Path,
        variant: str,
        trajectory_out: Path | None = None,
        sandbox_mode: str = "local",
    ) -> Trajectory:
        if variant not in ("naive_fifo", "naive_ignore_maint"):
            raise ValueError(f"Unsupported naive baseline variant: {variant}")

        bundle_dir = Path(bundle_dir).resolve()
        workdir = Path(workdir).resolve()
        SandboxManager.reset(bundle_dir, workdir)
        spec = SandboxManager.load_spec(bundle_dir)

        rec = TrajectoryRecorder(
            bundle_dir=bundle_dir,
            workdir=workdir,
            spec=spec,
            source_type="agent_run",
            model=variant,
            provider="local_baseline",
            sandbox_mode=sandbox_mode,
        )
        script = NAIVE_FIFO_SCRIPT if variant == "naive_fifo" else NAIVE_IGNORE_MAINT_SCRIPT

        rec.execute_tool("agent", "List workspace files.", "list_files", {})
        rec.execute_tool("agent", "Read brief.md to understand deliverables.", "read_file", {"path": "brief.md"})
        rec.execute_tool("agent", f"Write {variant} scheduling script.", "write_file", {"path": "solve.py", "content": script})
        rec.execute_tool("agent", "Run solve.py to generate schedule.json and report.md.", "run_python", {"script_path": "solve.py"})
        return rec.finalize(save_path=trajectory_out)


class BenchmarkSuiteRunner:
    """Packs a suite manifest, runs multiple agents/baselines, replays PASS runs, and renders a report."""

    @classmethod
    def run_suite(
        cls,
        suite_manifest_path: Path,
        out_root: Path,
        agents: list[str],
        base_url: str | None = None,
        resume: bool = False,
        sandbox_mode: str = "local",
    ) -> dict[str, Any]:
        suite_manifest_path = Path(suite_manifest_path).resolve()
        suite_root = suite_manifest_path.parent
        suite_data = json.loads(suite_manifest_path.read_text(encoding="utf-8"))

        out_root = Path(out_root).resolve()
        bundles_root = out_root / "bundles"
        work_root = out_root / "work"
        replay_root = out_root / "replay"
        traj_root = out_root / "trajectories"
        export_root = out_root / "exports"

        packed_cases: list[dict[str, Any]] = []
        bundle_dirs: list[Path] = []

        for case in suite_data["cases"]:
            raw_dir = (suite_root / case["raw_dir"]).resolve()
            bdir = bundles_root / case["task_id"]
            ref_sol = solve_workspace(raw_dir)
            info = WorkspacePackager.pack(
                raw_dir=raw_dir,
                output_dir=bdir,
                task_id=case["task_id"],
                title=case.get("title"),
                source_origin=f"opsflow_suite:{case.get('source_group', 'default')}",
                source_license="Apache-2.0",
                reference_metrics=ref_sol["metrics"],
            )
            packed_cases.append({**case, "bundle_dir": bdir, "bundle_sha256": info["bundle_sha256"]})
            bundle_dirs.append(bdir)

        results: list[dict[str, Any]] = []
        all_traj_files: list[Path] = []

        for agent_spec in agents:
            safe_agent = agent_spec.replace(":", "_").replace("/", "_")
            for case in packed_cases:
                tid = case["task_id"]
                bdir = case["bundle_dir"]
                wdir = work_root / safe_agent / tid
                tpath = traj_root / safe_agent / f"{tid}.json"
                if resume and tpath.is_file():
                    print(f"[bench] resuming cached {agent_spec} on {tid}...", flush=True)
                    cached = json.loads(tpath.read_text(encoding="utf-8"))
                    ver = cached.get("verification") or {}
                    step_count = len(cached.get("steps", []))
                    all_traj_files.append(tpath)
                else:
                    print(f"[bench] running {agent_spec} on {tid} ({case.get('split', 'train')}/{case.get('difficulty', 'medium')})...", flush=True)

                    if agent_spec == "reference":
                        traj = ReferenceRunner.run(bdir, wdir, trajectory_out=tpath, sandbox_mode=sandbox_mode)
                    elif agent_spec in ("naive_fifo", "naive_ignore_maint"):
                        traj = NaiveBaselineRunner.run(bdir, wdir, variant=agent_spec, trajectory_out=tpath, sandbox_mode=sandbox_mode)
                    elif agent_spec.startswith("deepseek:"):
                        model_name = agent_spec.split(":", 1)[1]
                        traj = OpenAIAgentRunner.run(
                            bdir,
                            wdir,
                            model=model_name,
                            base_url=base_url or "https://api.deepseek.com/v1",
                            provider="deepseek",
                            trajectory_out=tpath,
                            sandbox_mode=sandbox_mode,
                        )
                    elif agent_spec.startswith("ollama:"):
                        model_name = agent_spec.split(":", 1)[1]
                        traj = OllamaNativeAgentRunner.run(
                            bdir,
                            wdir,
                            model=model_name,
                            base_url=base_url or "http://127.0.0.1:11434",
                            trajectory_out=tpath,
                            sandbox_mode=sandbox_mode,
                        )
                    elif agent_spec.startswith("llm:"):
                        model_name = agent_spec.split(":", 1)[1]
                        traj = OpenAIAgentRunner.run(
                            bdir,
                            wdir,
                            model=model_name,
                            base_url=base_url,
                            trajectory_out=tpath,
                            sandbox_mode=sandbox_mode,
                        )
                    else:
                        raise ValueError(f"Unknown agent spec: {agent_spec}")

                    all_traj_files.append(tpath)
                    ver = traj.verification or {}
                    step_count = len(traj.steps)

                failed_checks = [c["check_id"] for c in ver.get("checks", []) if not c["passed"]]

                replay_ok = None
                if ver.get("status") == "PASS":
                    rep = ReplayEngine.replay(bdir, tpath, replay_root / safe_agent / tid, sandbox_mode=sandbox_mode)
                    replay_ok = rep["replay_ok"]

                results.append(
                    {
                        "agent": agent_spec,
                        "task_id": tid,
                        "source_group": case.get("source_group", ""),
                        "split": case.get("split", "train"),
                        "difficulty": case.get("difficulty", "medium"),
                        "status": ver.get("status", "FAIL"),
                        "score": ver.get("total_score", 0.0),
                        "hard_constraints_passed": ver.get("hard_constraints_passed", False),
                        "failure_category": ver.get("failure_category", "agent_error"),
                        "failed_checks": failed_checks,
                        "steps": step_count,
                        "makespan": (ver.get("metrics") or {}).get("makespan"),
                        "reference_makespan": (ver.get("metrics") or {}).get("reference_makespan"),
                        "total_tardiness": (ver.get("metrics") or {}).get("total_tardiness"),
                        "replay_ok": replay_ok,
                        "trajectory_path": str(tpath),
                    }
                )

        # Export frozen Workspace2Bench + Workspace2Dataset
        bench_manifest = Workspace2BenchExporter.export(
            bundle_dirs,
            export_root / "bench" / "bench_manifest.json",
            bench_name=suite_data.get("suite_name", "OpsFlow-Bench"),
        )
        dataset_summary = Workspace2DatasetExporter.export(all_traj_files, export_root / "dataset")

        # Aggregate per-agent summary
        agent_summaries: dict[str, Any] = {}
        for agent_spec in agents:
            rows = [r for r in results if r["agent"] == agent_spec]
            total = len(rows)
            passed = sum(1 for r in rows if r["status"] == "PASS")
            partial = sum(1 for r in rows if r["status"] == "PARTIAL")
            failed = sum(1 for r in rows if r["status"] == "FAIL")
            avg_score = round(sum(r["score"] for r in rows) / total, 2) if total else 0.0
            fail_cats = Counter(r["failure_category"] for r in rows if r["status"] != "PASS")
            fail_checks = Counter(chk for r in rows for chk in r["failed_checks"])

            by_split: dict[str, dict[str, Any]] = {}
            for sp in ("train", "test"):
                sp_rows = [r for r in rows if r["split"] == sp]
                if sp_rows:
                    sp_pass = sum(1 for r in sp_rows if r["status"] == "PASS")
                    by_split[sp] = {
                        "passed": sp_pass,
                        "total": len(sp_rows),
                        "pass_rate": round(sp_pass / len(sp_rows), 4),
                        "avg_score": round(sum(r["score"] for r in sp_rows) / len(sp_rows), 2),
                    }

            agent_summaries[agent_spec] = {
                "passed": passed,
                "partial": partial,
                "failed": failed,
                "total": total,
                "pass_rate": round(passed / total, 4) if total else 0.0,
                "avg_score": avg_score,
                "by_split": by_split,
                "failure_categories": dict(fail_cats),
                "top_failed_checks": dict(fail_checks.most_common(5)),
            }

        summary = {
            "suite_name": suite_data.get("suite_name", "OpsFlow-Bench"),
            "generated_at_utc": utc_now_iso(),
            "split_policy": suite_data.get("split_policy", ""),
            "agents": agent_summaries,
            "dataset_export": dataset_summary,
            "bench_task_count": bench_manifest["task_count"],
            "results": results,
        }

        (out_root / "baseline_summary.json").write_text(canonical_json(summary), encoding="utf-8")
        report_md = cls._render_markdown(summary)
        (out_root / "baseline_report.md").write_text(report_md, encoding="utf-8")
        return summary

    @staticmethod
    def _render_markdown(summary: dict[str, Any]) -> str:
        lines = [
            f"# {summary['suite_name']} Baseline Report",
            "",
            f"- Generated (UTC): `{summary['generated_at_utc']}`",
            f"- Split Policy: `{summary['split_policy']}`",
            f"- Tasks: **{summary['bench_task_count']}**",
            f"- Exported Dataset: **{summary['dataset_export']['verified_pass_count']} PASS** / **{summary['dataset_export']['failure_case_count']} failure cases**",
            "",
            "## Agent Summary",
            "",
            "| Agent | Pass / Total | Pass Rate | Partial | Fail | Avg Score | Train Pass | Held-Out Test Pass | Top Failed Checks |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]

        for agent, s in summary["agents"].items():
            tr = s["by_split"].get("train", {})
            te = s["by_split"].get("test", {})
            tr_str = f"{tr.get('passed', 0)}/{tr.get('total', 0)}" if tr else "-"
            te_str = f"{te.get('passed', 0)}/{te.get('total', 0)}" if te else "-"
            fc_str = ", ".join(f"`{k}`({v})" for k, v in s["top_failed_checks"].items()) or "none"
            lines.append(
                f"| `{agent}` | {s['passed']}/{s['total']} | {s['pass_rate']*100:.1f}% | "
                f"{s['partial']} | {s['failed']} | {s['avg_score']} | {tr_str} | {te_str} | {fc_str} |"
            )

        lines.extend(
            [
                "",
                "## Per-Task Breakdown",
                "",
                "| Agent | Task | Split | Difficulty | Verdict | Score | Makespan (Ref) | Tardiness | Replay | Failure Category | Failed Checks |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )

        for r in summary["results"]:
            ms = f"{r['makespan']} ({r['reference_makespan']})"
            rep = "OK" if r["replay_ok"] is True else ("FAIL" if r["replay_ok"] is False else "-")
            fcs = ", ".join(f"`{c}`" for c in r["failed_checks"]) or "-"
            lines.append(
                f"| `{r['agent']}` | `{r['task_id']}` | {r['split']} | {r['difficulty']} | "
                f"**{r['status']}** | {r['score']} | {ms} | {r['total_tardiness']} | {rep} | "
                f"`{r['failure_category']}` | {fcs} |"
            )
        lines.append("")
        return "\n".join(lines)
