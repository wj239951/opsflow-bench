"""Standard JSON-RPC 2.0 MCP Stdio Server for OpsFlow-Bench.

Enables DataFlow-Harness, Claude Code, Cursor, or any MCP-compatible host to invoke
Workspace2Dataset / Workspace2Bench operations directly over stdin/stdout.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .calibration import VerifierCalibrator
from .dataflow_adapter import Workspace2DatasetPipeline
from .packager import WorkspacePackager
from .reference_solver import solve_workspace
from .runner import ReplayEngine
from .sandbox import SandboxManager
from .verifier import ShopfloorScheduleVerifier

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "opsflow_pack_workspace",
        "description": "Pack a raw shopfloor CSV directory into a versioned, SHA256-verified resettable Task Bundle.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_dir": {"type": "string", "description": "Path to raw workspace directory with CSV files."},
                "out_dir": {"type": "string", "description": "Destination directory for the Task Bundle."},
                "task_id": {"type": "string", "description": "Unique identifier for the task."},
                "title": {"type": "string", "description": "Optional human-readable task title."},
                "compute_ref": {"type": "boolean", "default": True},
            },
            "required": ["raw_dir", "out_dir", "task_id"],
        },
    },
    {
        "name": "opsflow_reset_sandbox",
        "description": "Reset a workspace directory from a Task Bundle and verify byte-for-byte SHA256 manifest integrity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle_dir": {"type": "string"},
                "workdir": {"type": "string"},
            },
            "required": ["bundle_dir", "workdir"],
        },
    },
    {
        "name": "opsflow_verify_workspace",
        "description": "Run dual-layer deterministic verification (artifacts, hard constraints, objective tolerances, grounding) on a workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle_dir": {"type": "string"},
                "workdir": {"type": "string"},
                "trajectory_path": {"type": "string", "description": "Optional trajectory JSON for process grounding."},
            },
            "required": ["bundle_dir", "workdir"],
        },
    },
    {
        "name": "opsflow_replay_trajectory",
        "description": "Deterministically replay a recorded trajectory in a clean reset directory and compare score & artifact SHA256.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle_dir": {"type": "string"},
                "trajectory_path": {"type": "string"},
                "replay_workdir": {"type": "string"},
                "sandbox_mode": {"type": "string", "enum": ["local", "docker"], "default": "local"},
            },
            "required": ["bundle_dir", "trajectory_path", "replay_workdir"],
        },
    },
    {
        "name": "opsflow_calibrate_bundle",
        "description": "Run the 6-case verifier calibration suite (PASS, alternative PASS, subtle constraint PARTIAL, ungrounded PARTIAL, FAIL, material_missing).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle_dir": {"type": "string"},
                "work_root": {"type": "string"},
            },
            "required": ["bundle_dir", "work_root"],
        },
    },
    {
        "name": "opsflow_run_dataflow_pipeline",
        "description": "Execute the DataFlow-compatible Workspace2Dataset pipeline (ReplayVerify -> SFT Filter & Failure Split) from a benchmark directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bench_dir": {"type": "string"},
                "out_dir": {"type": "string"},
                "min_score": {"type": "number", "default": 100.0},
                "sandbox_mode": {"type": "string", "enum": ["local", "docker"], "default": "local"},
            },
            "required": ["bench_dir", "out_dir"],
        },
    },
]


def dispatch_mcp_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one OpsFlow-Bench MCP tool and return a JSON-serializable result dict."""
    if name == "opsflow_pack_workspace":
        raw_dir = Path(arguments["raw_dir"])
        out_dir = Path(arguments["out_dir"])
        compute_ref = bool(arguments.get("compute_ref", True))
        ref_metrics = solve_workspace(raw_dir)["metrics"] if compute_ref else None
        return WorkspacePackager.pack(
            raw_dir=raw_dir,
            output_dir=out_dir,
            task_id=str(arguments["task_id"]),
            title=arguments.get("title"),
            reference_metrics=ref_metrics,
        )

    if name == "opsflow_reset_sandbox":
        return SandboxManager.reset(Path(arguments["bundle_dir"]), Path(arguments["workdir"]))

    if name == "opsflow_verify_workspace":
        bundle_dir = Path(arguments["bundle_dir"])
        spec = SandboxManager.load_spec(bundle_dir)
        traj_path = arguments.get("trajectory_path")
        traj_obj = json.loads(Path(traj_path).read_text(encoding="utf-8")) if traj_path else None
        res = ShopfloorScheduleVerifier.verify(Path(arguments["workdir"]), spec, trajectory=traj_obj)
        return res.to_dict()

    if name == "opsflow_replay_trajectory":
        return ReplayEngine.replay(
            bundle_dir=Path(arguments["bundle_dir"]),
            trajectory_path=Path(arguments["trajectory_path"]),
            replay_workdir=Path(arguments["replay_workdir"]),
            sandbox_mode=str(arguments.get("sandbox_mode", "local")),
        )

    if name == "opsflow_calibrate_bundle":
        return VerifierCalibrator.calibrate(Path(arguments["bundle_dir"]), Path(arguments["work_root"]))

    if name == "opsflow_run_dataflow_pipeline":
        bench_dir = Path(arguments["bench_dir"])
        out_dir = Path(arguments["out_dir"])
        entry = Workspace2DatasetPipeline.build_entry_from_bench_dir(
            bench_dir, out_dir / "entry_trajectories.jsonl"
        )
        pipe = Workspace2DatasetPipeline(
            entry_jsonl=entry,
            output_root=out_dir,
            min_score=float(arguments.get("min_score", 100.0)),
            sandbox_mode=str(arguments.get("sandbox_mode", "local")),
        )
        return pipe.forward()

    raise ValueError(f"Unknown MCP tool: {name}")


def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Handle a single JSON-RPC 2.0 MCP request; return None for notifications."""
    method = msg.get("method")
    req_id = msg.get("id")

    # Notifications (no id) do not receive responses
    if req_id is None and method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "opsflow-bench-mcp", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        params = msg.get("params") or {}
        tool_name = str(params.get("name", ""))
        tool_args = params.get("arguments") or {}
        try:
            result = dispatch_mcp_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Run line-delimited JSON-RPC 2.0 MCP loop on stdin/stdout."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        else:
            resp = handle_jsonrpc_message(msg)

        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
