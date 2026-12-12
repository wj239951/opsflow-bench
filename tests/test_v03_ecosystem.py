"""v0.3 tests: OpenDCAI DataFlow operators & pipeline, MCP Stdio Server subprocess, and Docker sandbox."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from opsflow_bench.benchmark import BenchmarkSuiteRunner
from opsflow_bench.dataflow_adapter import (
    JsonlFileStorage,
    OPERATOR_REGISTRY,
    TrajectoryReplayVerifyOperator,
    Workspace2DatasetFilterOperator,
    Workspace2DatasetPipeline,
    WorkspacePackOperator,
)
from opsflow_bench.docker_sandbox import (
    DockerSandboxConfig,
    build_docker_run_command,
    run_python_in_docker,
)
from opsflow_bench.packager import WorkspacePackager
from opsflow_bench.reference_solver import solve_workspace
from opsflow_bench.sandbox import SandboxManager
from opsflow_bench.tools import WorkspaceToolset

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_01 = REPO_ROOT / "examples" / "raw_workspaces" / "shopfloor_maint_01"
RAW_02 = REPO_ROOT / "examples" / "raw_workspaces" / "shopfloor_maint_02"
SUITE_MANIFEST = REPO_ROOT / "examples" / "suite_manifest.json"


def test_dataflow_pack_operator_and_full_pipeline(tmp_path: Path) -> None:
    # 1. Verify operators are registered in OPERATOR_REGISTRY
    if hasattr(OPERATOR_REGISTRY, "list_names"):
        names = OPERATOR_REGISTRY.list_names()
        assert "WorkspacePackOperator" in names
        assert "TrajectoryReplayVerifyOperator" in names
        assert "Workspace2DatasetFilterOperator" in names

    # 2. Run WorkspacePackOperator via step-based JsonlFileStorage
    raw_entry = tmp_path / "raw_entry.jsonl"
    raw_entry.write_text(
        "\n".join(
            [
                json.dumps({"task_id": "df_case_01", "raw_dir": str(RAW_01)}),
                json.dumps({"task_id": "df_case_02", "raw_dir": str(RAW_02)}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    storage = JsonlFileStorage(raw_entry, tmp_path / "pack_cache")
    pack_op = WorkspacePackOperator(bundles_root=tmp_path / "df_bundles")
    pack_res = pack_op.run(storage=storage.step())
    assert pack_res["packed_count"] == 2
    assert (tmp_path / "df_bundles" / "df_case_01" / "manifest.json").is_file()
    assert (tmp_path / "df_bundles" / "df_case_02" / "manifest.json").is_file()

    # 3. Run full Workspace2DatasetPipeline (ReplayVerify -> SFT Filter & Failure Split)
    bench_out = tmp_path / "bench_out"
    BenchmarkSuiteRunner.run_suite(
        suite_manifest_path=SUITE_MANIFEST,
        out_root=bench_out,
        agents=["reference", "naive_ignore_maint"],
    )
    df_out = tmp_path / "df_pipeline_out"
    entry_jsonl = Workspace2DatasetPipeline.build_entry_from_bench_dir(
        bench_out, df_out / "entry_trajectories.jsonl"
    )
    pipe = Workspace2DatasetPipeline(entry_jsonl=entry_jsonl, output_root=df_out, min_score=100.0)
    summary = pipe.forward()

    assert summary["step1_replay_verify"]["total_replayed"] == 12
    assert summary["step1_replay_verify"]["replay_ok_count"] == 12
    assert summary["step2_filter_export"]["accepted_count"] == 6
    assert summary["step2_filter_export"]["failure_count"] == 6
    assert (df_out / "dataset" / "verified_pass.jsonl").is_file()
    assert (df_out / "dataset" / "failure_cases.jsonl").is_file()
    assert (df_out / "pipeline_summary.json").is_file()


def test_mcp_stdio_server_subprocess_roundtrip(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "mcp_bundle"
    workdir = tmp_path / "mcp_work"
    cal_dir = tmp_path / "mcp_cal"

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "opsflow_pack_workspace",
                "arguments": {
                    "raw_dir": str(RAW_01),
                    "out_dir": str(bundle_dir),
                    "task_id": "mcp_case_01",
                    "compute_ref": True,
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "opsflow_reset_sandbox",
                "arguments": {"bundle_dir": str(bundle_dir), "workdir": str(workdir)},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "opsflow_calibrate_bundle",
                "arguments": {"bundle_dir": str(bundle_dir), "work_root": str(cal_dir)},
            },
        },
    ]

    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "opsflow_bench.mcp_server"],
        input=stdin_payload,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"MCP server exited {proc.returncode}: {proc.stderr}"

    responses = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    # Notification produces no response -> 6 responses for ids 1..6
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5, 6]

    # Check initialize
    assert responses[0]["result"]["serverInfo"]["name"] == "opsflow-bench-mcp"
    # Check tools/list exposes all 6 tools
    tool_names = [t["name"] for t in responses[2]["result"]["tools"]]
    assert len(tool_names) == 6
    assert "opsflow_run_dataflow_pipeline" in tool_names

    # Check pack -> reset -> calibrate tool calls all succeeded
    pack_out = json.loads(responses[3]["result"]["content"][0]["text"])
    assert responses[3]["result"]["isError"] is False
    assert pack_out["task_id"] == "mcp_case_01"

    reset_out = json.loads(responses[4]["result"]["content"][0]["text"])
    assert responses[4]["result"]["isError"] is False
    assert reset_out["ok"] is True

    cal_out = json.loads(responses[5]["result"]["content"][0]["text"])
    assert responses[5]["result"]["isError"] is False
    assert cal_out["all_calibrated"] is True
    assert cal_out["passed_cases"] == 6


def test_docker_sandbox_command_and_toolset_routing(tmp_path: Path) -> None:
    cfg = DockerSandboxConfig(
        image="opsflow-sandbox:0.3",
        network="none",
        memory_limit="512m",
        cpu_limit="1.0",
        pids_limit=64,
        timeout_s=20,
    )
    cmd = build_docker_run_command(tmp_path, "solve.py", cfg)
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "--network" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert "--memory" in cmd and cmd[cmd.index("--memory") + 1] == "512m"
    assert "--cpus" in cmd and cmd[cmd.index("--cpus") + 1] == "1.0"
    assert "--pids-limit" in cmd and cmd[cmd.index("--pids-limit") + 1] == "64"
    assert "--security-opt" in cmd and cmd[cmd.index("--security-opt") + 1] == "no-new-privileges"
    assert cmd[-2:] == ["python", "solve.py"]

    # When Docker daemon is unavailable, raise an actionable RuntimeError
    with mock.patch("opsflow_bench.docker_sandbox.is_docker_available", return_value=False):
        with pytest.raises(RuntimeError, match="Docker daemon is not running"):
            run_python_in_docker(tmp_path, "solve.py", cfg)

    # Verify WorkspaceToolset routes run_python to docker backend when sandbox_mode='docker'
    bundle_dir = tmp_path / "b1"
    workdir = tmp_path / "w1"
    ref = solve_workspace(RAW_01)
    WorkspacePackager.pack(RAW_01, bundle_dir, "docker_route_test", reference_metrics=ref["metrics"])
    SandboxManager.reset(bundle_dir, workdir)
    spec = SandboxManager.load_spec(bundle_dir)
    (workdir / "hello.py").write_text("print('ok')\n", encoding="utf-8")

    ts = WorkspaceToolset(workdir, spec, sandbox_mode="docker")
    fake_res = {"returncode": 0, "stdout": "ok\n", "stderr": "", "sandbox_mode": "docker"}
    with mock.patch("opsflow_bench.tools.run_python_in_docker", return_value=fake_res) as mocked:
        out = ts.run_python("hello.py")
        assert out["sandbox_mode"] == "docker"
        mocked.assert_called_once()
