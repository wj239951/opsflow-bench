"""Sandboxed toolset exposed to agents inside a resettable task workspace."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from .docker_sandbox import DockerSandboxConfig, run_python_in_docker
from .schemas import TaskSpec
from .verifier import ShopfloorScheduleVerifier


class WorkspaceToolset:
    """Path-jailed tools operating strictly inside a task workdir."""

    def __init__(
        self,
        workdir: Path,
        spec: TaskSpec,
        timeout_s: int = 30,
        sandbox_mode: str = "local",
        docker_config: DockerSandboxConfig | None = None,
    ) -> None:
        if sandbox_mode not in ("local", "docker"):
            raise ValueError(f"Unsupported sandbox_mode: {sandbox_mode}")
        self.workdir = Path(workdir).resolve()
        self.spec = spec
        self.timeout_s = timeout_s
        self.sandbox_mode = sandbox_mode
        self.docker_config = docker_config or DockerSandboxConfig(timeout_s=timeout_s)

    def _safe_path(self, rel_path: str) -> Path:
        candidate = (self.workdir / rel_path).resolve()
        if candidate != self.workdir and self.workdir not in candidate.parents:
            raise ValueError(f"Path escapes workspace sandbox: {rel_path}")
        return candidate

    def list_files(self) -> dict[str, Any]:
        files = sorted(
            p.relative_to(self.workdir).as_posix()
            for p in self.workdir.rglob("*")
            if p.is_file()
        )
        return {"files": files, "count": len(files)}

    def read_file(self, path: str, max_chars: int = 8000) -> dict[str, Any]:
        target = self._safe_path(path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found in workspace: {path}")
        text = target.read_text(encoding="utf-8", errors="replace")
        truncated = len(text) > max_chars
        return {
            "path": path,
            "content": text[:max_chars],
            "truncated": truncated,
            "total_chars": len(text),
        }

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        target = self._safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"path": path, "bytes_written": len(content.encode("utf-8"))}

    def query_sqlite(self, sql: str, db_path: str = "workspace.db", max_rows: int = 100) -> dict[str, Any]:
        cleaned = sql.strip()
        if not cleaned.lower().startswith("select"):
            raise ValueError("Only read-only SELECT statements are permitted in query_sqlite.")
        target = self._safe_path(db_path)
        if not target.is_file():
            raise FileNotFoundError(f"SQLite database not found: {db_path}")
        conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
        try:
            cur = conn.execute(cleaned)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows)
            return {
                "columns": cols,
                "rows": [dict(zip(cols, r)) for r in rows],
                "row_count": len(rows),
            }
        finally:
            conn.close()

    def run_python(self, script_path: str) -> dict[str, Any]:
        target = self._safe_path(script_path)
        if not target.is_file():
            raise FileNotFoundError(f"Python script not found: {script_path}")
        if self.sandbox_mode == "docker":
            rel = target.relative_to(self.workdir).as_posix()
            return run_python_in_docker(self.workdir, rel, config=self.docker_config)
        proc = subprocess.run(
            [sys.executable, str(target)],
            cwd=str(self.workdir),
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
            "sandbox_mode": "local",
        }

    def check_schedule(self) -> dict[str, Any]:
        """Allow agent to run deterministic constraint diagnostics on its current artifacts."""
        res = ShopfloorScheduleVerifier.verify(self.workdir, self.spec, trajectory=None)
        return {
            "status": res.status.value,
            "total_score": res.total_score,
            "max_score": res.max_score,
            "hard_constraints_passed": res.hard_constraints_passed,
            "metrics": res.metrics,
            "failed_checks": [
                {"check_id": c.check_id, "message": c.message, "evidence": c.evidence}
                for c in res.checks
                if not c.passed
            ],
        }

    def dispatch(self, tool_name: str, tool_args: dict[str, Any]) -> Any:
        handlers = {
            "list_files": self.list_files,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "query_sqlite": self.query_sqlite,
            "run_python": self.run_python,
            "check_schedule": self.check_schedule,
        }
        if tool_name not in handlers:
            raise ValueError(f"Unknown tool: {tool_name}")
        return handlers[tool_name](**tool_args)

    @staticmethod
    def openai_tool_schemas() -> list[dict[str, Any]]:
        """OpenAI function-calling schema definitions for LLM agents."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "List all files inside the current task workspace.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a text file (CSV, Markdown, JSON, Python) inside the workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "max_chars": {"type": "integer", "default": 8000},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Write or overwrite a file inside the workspace (e.g. solve.py, schedule.json, report.md).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "query_sqlite",
                    "description": "Execute a read-only SELECT query on workspace.db.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "sql": {"type": "string"},
                            "db_path": {"type": "string", "default": "workspace.db"},
                        },
                        "required": ["sql"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_python",
                    "description": "Run a Python script located in the workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {"script_path": {"type": "string"}},
                        "required": ["script_path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "check_schedule",
                    "description": "Run deterministic constraint and tolerance verification on schedule.json and report.md.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
        ]
