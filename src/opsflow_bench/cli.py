"""Command-line interface for OpsFlow-Bench (Workspace2Dataset & Workspace2Bench)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .benchmark import BenchmarkSuiteRunner
from .calibration import VerifierCalibrator
from .dataflow_adapter import Workspace2DatasetPipeline
from .exporter import Workspace2BenchExporter, Workspace2DatasetExporter
from .mcp_server import serve_stdio
from .packager import WorkspacePackager
from .reference_solver import solve_workspace
from .runner import OpenAIAgentRunner, ReferenceRunner, ReplayEngine
from .sandbox import SandboxManager
from .verifier import ShopfloorScheduleVerifier


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="opsflow",
        description="OpsFlow-Bench: Workspace2Dataset & Workspace2Bench toolkit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # pack
    p_pack = sub.add_parser("pack", help="Pack raw industrial data into a resettable Task Bundle.")
    p_pack.add_argument("--raw-dir", required=True, type=Path)
    p_pack.add_argument("--out-dir", required=True, type=Path)
    p_pack.add_argument("--task-id", required=True)
    p_pack.add_argument("--title", default=None)
    p_pack.add_argument("--version", default="1.0.0")
    p_pack.add_argument("--source-origin", default="synthetic_industrial_case")
    p_pack.add_argument("--source-license", default="Apache-2.0")
    p_pack.add_argument("--compute-ref", action="store_true", help="Compute reference metrics during pack.")

    # reset
    p_reset = sub.add_parser("reset", help="Reset a workdir from a Task Bundle and verify SHA256.")
    p_reset.add_argument("--bundle", required=True, type=Path)
    p_reset.add_argument("--workdir", required=True, type=Path)

    # run
    p_run = sub.add_parser("run", help="Run reference demo or LLM agent in a fresh reset workspace.")
    p_run.add_argument("--bundle", required=True, type=Path)
    p_run.add_argument("--workdir", required=True, type=Path)
    p_run.add_argument("--mode", choices=["reference", "llm"], default="reference")
    p_run.add_argument("--model", default="deepseek-chat")
    p_run.add_argument("--base-url", default=None)
    p_run.add_argument("--sandbox", choices=["local", "docker"], default="local")
    p_run.add_argument("--trajectory-out", required=True, type=Path)

    # verify
    p_ver = sub.add_parser("verify", help="Verify workspace artifacts against TaskSpec constraints.")
    p_ver.add_argument("--bundle", required=True, type=Path)
    p_ver.add_argument("--workdir", required=True, type=Path)
    p_ver.add_argument("--trajectory", default=None, type=Path)

    # replay
    p_rep = sub.add_parser("replay", help="Replay a recorded trajectory in a clean workspace and re-verify.")
    p_rep.add_argument("--bundle", required=True, type=Path)
    p_rep.add_argument("--trajectory", required=True, type=Path)
    p_rep.add_argument("--workdir", required=True, type=Path)
    p_rep.add_argument("--sandbox", choices=["local", "docker"], default="local")

    # export
    p_exp = sub.add_parser("export", help="Export Workspace2Dataset or Workspace2Bench artifacts.")
    p_exp.add_argument("target", choices=["dataset", "bench"])
    p_exp.add_argument("--inputs", nargs="+", required=True, type=Path)
    p_exp.add_argument("--out", required=True, type=Path)

    # calibrate
    p_cal = sub.add_parser("calibrate", help="Run 6-case verifier calibration suite on a Task Bundle.")
    p_cal.add_argument("--bundle", required=True, type=Path)
    p_cal.add_argument("--workdir", required=True, type=Path)

    # bench
    p_bench = sub.add_parser("bench", help="Run a multi-task, multi-agent benchmark suite and generate report.")
    p_bench.add_argument("--suite", required=True, type=Path)
    p_bench.add_argument("--out-dir", required=True, type=Path)
    p_bench.add_argument(
        "--agents",
        nargs="+",
        default=["reference", "naive_fifo", "naive_ignore_maint"],
        help="Agent specs: reference, naive_fifo, naive_ignore_maint, or llm:<model>",
    )
    p_bench.add_argument("--base-url", default=None)
    p_bench.add_argument("--sandbox", choices=["local", "docker"], default="local")
    p_bench.add_argument("--resume", action="store_true", help="Reuse cached trajectories if present.")

    # dataflow-run
    p_df = sub.add_parser("dataflow-run", help="Run DataFlow-compatible Workspace2Dataset pipeline.")
    p_df.add_argument("--bench-dir", required=True, type=Path, help="Output directory from `opsflow bench`.")
    p_df.add_argument("--out-dir", required=True, type=Path)
    p_df.add_argument("--min-score", type=float, default=100.0)
    p_df.add_argument("--sandbox", choices=["local", "docker"], default="local")

    # mcp
    sub.add_parser("mcp", help="Start JSON-RPC 2.0 MCP Stdio server (compatible with DataFlow-Harness).")

    args = parser.parse_args(argv)

    if args.command == "pack":
        ref_metrics = None
        if args.compute_ref:
            ref_metrics = solve_workspace(args.raw_dir)["metrics"]
        res = WorkspacePackager.pack(
            raw_dir=args.raw_dir,
            output_dir=args.out_dir,
            task_id=args.task_id,
            title=args.title,
            version=args.version,
            source_origin=args.source_origin,
            source_license=args.source_license,
            reference_metrics=ref_metrics,
        )
        _print_json(res)
        return 0

    if args.command == "reset":
        res = SandboxManager.reset(args.bundle, args.workdir)
        _print_json(res)
        return 0

    if args.command == "run":
        if args.mode == "reference":
            traj = ReferenceRunner.run(
                args.bundle, args.workdir, trajectory_out=args.trajectory_out, sandbox_mode=args.sandbox
            )
        else:
            traj = OpenAIAgentRunner.run(
                args.bundle,
                args.workdir,
                model=args.model,
                base_url=args.base_url,
                trajectory_out=args.trajectory_out,
                sandbox_mode=args.sandbox,
            )
        _print_json(
            {
                "run_id": traj.run_id,
                "task_id": traj.task_id,
                "steps": len(traj.steps),
                "verification": traj.verification,
                "trajectory_out": str(args.trajectory_out),
            }
        )
        return 0

    if args.command == "verify":
        spec = SandboxManager.load_spec(args.bundle)
        traj_obj = json.loads(args.trajectory.read_text(encoding="utf-8")) if args.trajectory else None
        res = ShopfloorScheduleVerifier.verify(args.workdir, spec, trajectory=traj_obj)
        _print_json(res.to_dict())
        return 0 if res.status.value == "PASS" else 1

    if args.command == "replay":
        res = ReplayEngine.replay(args.bundle, args.trajectory, args.workdir, sandbox_mode=args.sandbox)
        _print_json(res)
        return 0 if res["replay_ok"] else 1

    if args.command == "export":
        if args.target == "dataset":
            res = Workspace2DatasetExporter.export(args.inputs, args.out)
        else:
            res = Workspace2BenchExporter.export(args.inputs, args.out)
        _print_json(res)
        return 0

    if args.command == "calibrate":
        res = VerifierCalibrator.calibrate(args.bundle, args.workdir)
        _print_json(res)
        return 0 if res["all_calibrated"] else 1

    if args.command == "bench":
        res = BenchmarkSuiteRunner.run_suite(
            suite_manifest_path=args.suite,
            out_root=args.out_dir,
            agents=args.agents,
            base_url=args.base_url,
            resume=args.resume,
            sandbox_mode=args.sandbox,
        )
        _print_json(
            {
                "suite_name": res["suite_name"],
                "agents": res["agents"],
                "dataset_export": res["dataset_export"],
                "report_md": str(args.out_dir / "baseline_report.md"),
            }
        )
        return 0

    if args.command == "dataflow-run":
        entry = Workspace2DatasetPipeline.build_entry_from_bench_dir(
            args.bench_dir, args.out_dir / "entry_trajectories.jsonl"
        )
        pipe = Workspace2DatasetPipeline(
            entry_jsonl=entry,
            output_root=args.out_dir,
            min_score=args.min_score,
            sandbox_mode=args.sandbox,
        )
        _print_json(pipe.forward())
        return 0

    if args.command == "mcp":
        return serve_stdio()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
