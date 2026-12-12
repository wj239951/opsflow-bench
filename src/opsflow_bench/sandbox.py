"""Resettable local sandbox with SHA256 state verification."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .schemas import TaskSpec
from .utils import sha256_file, snapshot_directory


class SandboxManager:
    """Manages clean-room workspace resets and state integrity checks."""

    @staticmethod
    def load_spec(bundle_dir: Path) -> TaskSpec:
        spec_path = Path(bundle_dir) / "task_spec.json"
        if not spec_path.is_file():
            raise FileNotFoundError(f"Missing task_spec.json in bundle: {bundle_dir}")
        data = json.loads(spec_path.read_text(encoding="utf-8"))
        return TaskSpec.from_dict(data)

    @staticmethod
    def load_manifest(bundle_dir: Path) -> dict[str, Any]:
        manifest_path = Path(bundle_dir) / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing manifest.json in bundle: {bundle_dir}")
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    @classmethod
    def reset(cls, bundle_dir: Path, workdir: Path) -> dict[str, Any]:
        """Wipe workdir, restore initial_workspace from bundle, and verify SHA256 manifest."""
        bundle_dir = Path(bundle_dir).resolve()
        workdir = Path(workdir).resolve()
        init_ws = bundle_dir / "initial_workspace"
        if not init_ws.is_dir():
            raise FileNotFoundError(f"Missing initial_workspace/ in bundle: {bundle_dir}")

        if workdir.exists():
            shutil.rmtree(workdir)
        shutil.copytree(init_ws, workdir)

        ok, report = cls.verify_initial_state(bundle_dir, workdir)
        if not ok:
            raise RuntimeError(f"Sandbox reset verification failed: {report}")
        return report

    @classmethod
    def verify_initial_state(cls, bundle_dir: Path, workdir: Path) -> tuple[bool, dict[str, Any]]:
        """Check that workdir matches the bundle's manifest.json byte-for-byte."""
        manifest = cls.load_manifest(bundle_dir)
        expected = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
        actual = snapshot_directory(workdir)

        missing = sorted(set(expected.keys()) - set(actual.keys()))
        extra = sorted(set(actual.keys()) - set(expected.keys()))
        mismatched = sorted(
            p for p in (set(expected.keys()) & set(actual.keys())) if expected[p] != actual[p]
        )

        ok = not missing and not extra and not mismatched
        return ok, {
            "ok": ok,
            "bundle_sha256": manifest.get("bundle_sha256", ""),
            "expected_files": len(expected),
            "verified_files": len(expected) - len(missing) - len(mismatched),
            "missing": missing,
            "extra": extra,
            "mismatched": mismatched,
        }

    @staticmethod
    def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> list[str]:
        """Return sorted list of files created, modified, or deleted between two snapshots."""
        changed: list[str] = []
        all_paths = sorted(set(before.keys()) | set(after.keys()))
        for p in all_paths:
            if before.get(p) != after.get(p):
                changed.append(p)
        return changed
