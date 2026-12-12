"""Trajectory recording, reference/LLM execution runners, and deterministic replay engine."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from .sandbox import SandboxManager
from .schemas import FailureCategory, ManifestEntry, StepRecord, TaskSpec, Trajectory
from .tools import WorkspaceToolset
from .utils import canonical_json, sha256_file, snapshot_directory, utc_now_iso
from .verifier import ShopfloorScheduleVerifier


REFERENCE_SOLVER_SCRIPT = '''"""Auto-generated reference solver script executed inside workspace."""
import json
from pathlib import Path
from opsflow_bench.reference_solver import solve_workspace, write_solution_artifacts

sol = solve_workspace(Path("."))
written = write_solution_artifacts(Path("."), sol)
print(json.dumps({"written": written, "metrics": sol["metrics"]}, ensure_ascii=False))
'''


class TrajectoryRecorder:
    """Records step-level tool invocations, workspace file diffs, and verification outcomes."""

    def __init__(
        self,
        bundle_dir: Path,
        workdir: Path,
        spec: TaskSpec,
        source_type: str,
        model: str,
        provider: str,
    ) -> None:
        self.bundle_dir = Path(bundle_dir).resolve()
        self.workdir = Path(workdir).resolve()
        self.spec = spec
        self.manifest = SandboxManager.load_manifest(self.bundle_dir)
        self.toolset = WorkspaceToolset(self.workdir, spec)
        self.run_id = f"run_{uuid.uuid4().hex[:10]}"
        self.started_at = utc_now_iso()
        self.source_type = source_type
        self.model = model
        self.provider = provider
        self.steps: list[StepRecord] = []
        self.token_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def execute_tool(
        self,
        actor: str,
        thought: str,
        tool_name: str,
        tool_args: dict[str, Any] | None = None,
    ) -> StepRecord:
        args = dict(tool_args or {})
        before = snapshot_directory(self.workdir)
        t0 = time.perf_counter()
        success = True
        error_msg: str | None = None
        output: Any = None
        try:
            output = self.toolset.dispatch(tool_name, args)
        except Exception as exc:
            success = False
            error_msg = f"{type(exc).__name__}: {exc}"
            output = {"error": error_msg}
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        after = snapshot_directory(self.workdir)
        changed = SandboxManager.diff_snapshots(before, after)

        rec = StepRecord(
            step_index=len(self.steps) + 1,
            timestamp_utc=utc_now_iso(),
            actor=actor,
            thought=thought,
            tool_name=tool_name,
            tool_args=args,
            tool_output=output,
            success=success,
            duration_ms=elapsed_ms,
            files_changed=changed,
            error=error_msg,
        )
        self.steps.append(rec)
        return rec

    def finalize(self, save_path: Path | None = None) -> Trajectory:
        artifacts: list[ManifestEntry] = []
        for rel in self.spec.expected_artifacts:
            p = self.workdir / rel
            if p.is_file():
                artifacts.append(
                    ManifestEntry(path=rel, sha256=sha256_file(p), size_bytes=p.stat().st_size)
                )

        traj = Trajectory(
            run_id=self.run_id,
            task_id=self.spec.task_id,
            task_version=self.spec.version,
            bundle_sha256=self.manifest.get("bundle_sha256", ""),
            source_type=self.source_type,
            model=self.model,
            provider=self.provider,
            started_at_utc=self.started_at,
            finished_at_utc=utc_now_iso(),
            token_usage=self.token_usage,
            steps=self.steps,
            artifacts=artifacts,
        )

        ver = ShopfloorScheduleVerifier.verify(self.workdir, self.spec, trajectory=traj)
        traj.verification = ver.to_dict()
        traj.failure_category = ver.failure_category.value

        if save_path is not None:
            save_path = Path(save_path)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(canonical_json(traj.to_dict()), encoding="utf-8")

        return traj


class ReferenceRunner:
    """Executes a verified multi-step reference demonstration from a clean workspace reset."""

    @staticmethod
    def run(bundle_dir: Path, workdir: Path, trajectory_out: Path | None = None) -> Trajectory:
        bundle_dir = Path(bundle_dir).resolve()
        workdir = Path(workdir).resolve()
        SandboxManager.reset(bundle_dir, workdir)
        spec = SandboxManager.load_spec(bundle_dir)

        rec = TrajectoryRecorder(
            bundle_dir=bundle_dir,
            workdir=workdir,
            spec=spec,
            source_type="reference_demo",
            model="opsflow-reference-v1",
            provider="local_deterministic",
        )

        rec.execute_tool("reference", "Inspect all files in the reset workspace.", "list_files", {})
        rec.execute_tool("reference", "Read task brief and constraints.", "read_file", {"path": "brief.md"})
        rec.execute_tool(
            "reference",
            "Query machines and maintenance windows from workspace.db to understand capacity and downtime.",
            "query_sqlite",
            {"sql": "SELECT machine_id, start_time, end_time, reason FROM maintenance_windows ORDER BY machine_id, start_time"},
        )
        rec.execute_tool(
            "reference",
            "Query jobs and due dates from workspace.db.",
            "query_sqlite",
            {"sql": "SELECT job_id, priority, release_time, due_time FROM jobs ORDER BY due_time"},
        )
        rec.execute_tool(
            "reference",
            "Write deterministic scheduling solver script to solve.py.",
            "write_file",
            {"path": "solve.py", "content": REFERENCE_SOLVER_SCRIPT},
        )
        rec.execute_tool(
            "reference",
            "Execute solve.py to generate schedule.json and report.md.",
            "run_python",
            {"script_path": "solve.py"},
        )
        rec.execute_tool(
            "reference",
            "Verify generated schedule against all engineering constraints and tolerances.",
            "check_schedule",
            {},
        )
        return rec.finalize(save_path=trajectory_out)


class OpenAIAgentRunner:
    """Runs an OpenAI-compatible LLM (DeepSeek, Qwen, Ollama, etc.) inside the resettable sandbox."""

    @staticmethod
    def run(
        bundle_dir: Path,
        workdir: Path,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        provider: str = "openai_compatible",
        trajectory_out: Path | None = None,
    ) -> Trajectory:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "openai package is required for LLM mode. Install with: pip install 'opsflow-bench[llm]'"
            ) from exc

        bundle_dir = Path(bundle_dir).resolve()
        workdir = Path(workdir).resolve()
        SandboxManager.reset(bundle_dir, workdir)
        spec = SandboxManager.load_spec(bundle_dir)

        client = OpenAI(
            api_key=api_key or os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY", ""),
            base_url=base_url or os.getenv("OPENAI_BASE_URL") or os.getenv("DEEPSEEK_BASE_URL"),
        )

        rec = TrajectoryRecorder(
            bundle_dir=bundle_dir,
            workdir=workdir,
            spec=spec,
            source_type="agent_run",
            model=model,
            provider=provider,
        )

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are an industrial operations optimization engineer working inside a sandboxed workspace. "
                    "Use the provided tools to inspect data, write and run a Python optimization script, "
                    "produce schedule.json and report.md, and call check_schedule to verify all constraints before finishing."
                ),
            },
            {
                "role": "user",
                "content": f"Task: {spec.title}\nObjective: {spec.objective}\n\n{spec.description}",
            },
        ]
        tools = WorkspaceToolset.openai_tool_schemas()

        for _ in range(spec.max_steps):
            if rec.token_usage["total_tokens"] >= spec.token_budget:
                break
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                temperature=0.0,
            )
            if resp.usage:
                rec.token_usage["prompt_tokens"] += resp.usage.prompt_tokens or 0
                rec.token_usage["completion_tokens"] += resp.usage.completion_tokens or 0
                rec.token_usage["total_tokens"] += resp.usage.total_tokens or 0

            msg = resp.choices[0].message
            assistant_entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                assistant_entry["tool_calls"] = [tc.model_dump() for tc in msg.tool_calls]
            messages.append(assistant_entry)

            if not msg.tool_calls:
                break

            for tc in msg.tool_calls:
                try:
                    parsed_args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    parsed_args = {}
                step = rec.execute_tool(
                    actor="agent",
                    thought=(msg.content or "").strip(),
                    tool_name=tc.function.name,
                    tool_args=parsed_args,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(step.tool_output, ensure_ascii=False),
                    }
                )

        return rec.finalize(save_path=trajectory_out)


class ReplayEngine:
    """Deterministically replays a recorded trajectory in a fresh reset workspace and re-verifies it."""

    @staticmethod
    def replay(
        bundle_dir: Path,
        trajectory_path: Path,
        replay_workdir: Path,
    ) -> dict[str, Any]:
        bundle_dir = Path(bundle_dir).resolve()
        replay_workdir = Path(replay_workdir).resolve()
        traj_data = json.loads(Path(trajectory_path).read_text(encoding="utf-8"))

        reset_report = SandboxManager.reset(bundle_dir, replay_workdir)
        spec = SandboxManager.load_spec(bundle_dir)

        rec = TrajectoryRecorder(
            bundle_dir=bundle_dir,
            workdir=replay_workdir,
            spec=spec,
            source_type="replay",
            model=traj_data.get("model", "replay"),
            provider=traj_data.get("provider", "replay"),
        )

        for step in traj_data.get("steps", []):
            rec.execute_tool(
                actor="replay",
                thought=step.get("thought", ""),
                tool_name=step["tool_name"],
                tool_args=step.get("tool_args", {}),
            )

        replayed_traj = rec.finalize()
        orig_ver = traj_data.get("verification") or {}
        new_ver = replayed_traj.verification or {}

        orig_artifacts = {a["path"]: a["sha256"] for a in traj_data.get("artifacts", [])}
        new_artifacts = {a.path: a.sha256 for a in replayed_traj.artifacts}

        score_match = orig_ver.get("total_score") == new_ver.get("total_score")
        status_match = orig_ver.get("status") == new_ver.get("status")
        artifact_match = orig_artifacts == new_artifacts

        return {
            "replay_ok": score_match and status_match and artifact_match,
            "reset_verified": reset_report["ok"],
            "bundle_sha256_match": traj_data.get("bundle_sha256") == reset_report["bundle_sha256"],
            "status_match": status_match,
            "score_match": score_match,
            "artifact_sha256_match": artifact_match,
            "original_status": orig_ver.get("status"),
            "replayed_status": new_ver.get("status"),
            "original_score": orig_ver.get("total_score"),
            "replayed_score": new_ver.get("total_score"),
            "steps_replayed": len(replayed_traj.steps),
            "replayed_verification": new_ver,
        }
