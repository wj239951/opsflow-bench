"""Hardened Docker container execution backend for running untrusted agent scripts."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DockerSandboxConfig:
    image: str = "opsflow-sandbox:0.3"
    network: str = "none"
    memory_limit: str = "512m"
    cpu_limit: str = "1.0"
    pids_limit: int = 64
    timeout_s: int = 30


def is_docker_available() -> bool:
    """Return True if Docker CLI is installed and the Docker daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


def build_docker_run_command(
    workdir: Path,
    script_rel_path: str,
    config: DockerSandboxConfig | None = None,
) -> list[str]:
    """Construct a hardened, network-isolated `docker run` command for executing a workspace script."""
    cfg = config or DockerSandboxConfig()
    abs_workdir = Path(workdir).resolve()
    posix_script = Path(script_rel_path).as_posix()
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        cfg.network,
        "--memory",
        cfg.memory_limit,
        "--cpus",
        cfg.cpu_limit,
        "--pids-limit",
        str(cfg.pids_limit),
        "--security-opt",
        "no-new-privileges",
        "-v",
        f"{abs_workdir}:/workspace",
        "-w",
        "/workspace",
        cfg.image,
        "python",
        posix_script,
    ]


def run_python_in_docker(
    workdir: Path,
    script_rel_path: str,
    config: DockerSandboxConfig | None = None,
) -> dict[str, Any]:
    """Execute a workspace Python script inside an isolated Docker container."""
    cfg = config or DockerSandboxConfig()
    if not is_docker_available():
        raise RuntimeError(
            "Docker sandbox requested (`--sandbox docker`), but Docker daemon is not running or unreachable. "
            "Start Docker Desktop/daemon (and build image via `docker build -f Dockerfile.sandbox -t opsflow-sandbox:0.3 .`), "
            "or use `--sandbox local`."
        )
    cmd = build_docker_run_command(workdir, script_rel_path, cfg)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=cfg.timeout_s,
    )
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-4000:],
        "sandbox_mode": "docker",
    }
