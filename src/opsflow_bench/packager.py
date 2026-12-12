"""WorkspacePackager: converts raw shopfloor optimization materials into a resettable Task Bundle."""

from __future__ import annotations

import csv
import json
import platform
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .schemas import ManifestEntry, SourceAttribution, TaskSpec, ToleranceSpec
from .utils import canonical_json, sha256_bytes, sha256_file

REQUIRED_SHOPFLOOR_FILES = (
    "machines.csv",
    "jobs.csv",
    "operations.csv",
    "maintenance_windows.csv",
)


def build_sqlite_from_csvs(workspace_dir: Path, db_name: str = "workspace.db") -> Path:
    """Create a deterministic SQLite database mirroring the shopfloor CSV tables."""
    db_path = workspace_dir / db_name
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE machines (
                machine_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                capacity_units INTEGER NOT NULL,
                hourly_cost REAL NOT NULL
            );
            CREATE TABLE jobs (
                job_id TEXT PRIMARY KEY,
                product TEXT NOT NULL,
                priority INTEGER NOT NULL,
                release_time INTEGER NOT NULL,
                due_time INTEGER NOT NULL
            );
            CREATE TABLE operations (
                op_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                step_order INTEGER NOT NULL,
                machine_id TEXT NOT NULL,
                duration INTEGER NOT NULL,
                FOREIGN KEY (job_id) REFERENCES jobs(job_id),
                FOREIGN KEY (machine_id) REFERENCES machines(machine_id)
            );
            CREATE TABLE maintenance_windows (
                window_id TEXT PRIMARY KEY,
                machine_id TEXT NOT NULL,
                start_time INTEGER NOT NULL,
                end_time INTEGER NOT NULL,
                reason TEXT NOT NULL,
                FOREIGN KEY (machine_id) REFERENCES machines(machine_id)
            );
            """
        )

        with (workspace_dir / "machines.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cur.execute(
                    "INSERT INTO machines VALUES (?, ?, ?, ?)",
                    (row["machine_id"], row["name"], int(row["capacity_units"]), float(row["hourly_cost"])),
                )

        with (workspace_dir / "jobs.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cur.execute(
                    "INSERT INTO jobs VALUES (?, ?, ?, ?, ?)",
                    (
                        row["job_id"],
                        row["product"],
                        int(row["priority"]),
                        int(row["release_time"]),
                        int(row["due_time"]),
                    ),
                )

        with (workspace_dir / "operations.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cur.execute(
                    "INSERT INTO operations VALUES (?, ?, ?, ?, ?)",
                    (
                        row["op_id"],
                        row["job_id"],
                        int(row["step_order"]),
                        row["machine_id"],
                        int(row["duration"]),
                    ),
                )

        with (workspace_dir / "maintenance_windows.csv").open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cur.execute(
                    "INSERT INTO maintenance_windows VALUES (?, ?, ?, ?, ?)",
                    (
                        row["window_id"],
                        row["machine_id"],
                        int(row["start_time"]),
                        int(row["end_time"]),
                        row["reason"],
                    ),
                )
        conn.commit()
    finally:
        conn.close()
    return db_path


class WorkspacePackager:
    """Packs raw industrial workspace materials into a versioned, resettable Task Bundle."""

    @staticmethod
    def pack(
        raw_dir: Path,
        output_dir: Path,
        task_id: str,
        title: str | None = None,
        version: str = "1.0.0",
        source_origin: str = "synthetic_industrial_case",
        source_license: str = "Apache-2.0",
        max_makespan_ratio: float = 1.05,
        max_total_tardiness: float = 0.0,
        reference_metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_dir = Path(raw_dir).resolve()
        output_dir = Path(output_dir).resolve()

        missing = [f for f in REQUIRED_SHOPFLOOR_FILES if not (raw_dir / f).is_file()]
        if missing:
            raise FileNotFoundError(
                f"Raw workspace '{raw_dir}' is missing required files: {', '.join(missing)}"
            )

        if output_dir.exists():
            shutil.rmtree(output_dir)
        init_ws = output_dir / "initial_workspace"
        init_ws.mkdir(parents=True, exist_ok=True)

        # Copy all files from raw_dir into initial_workspace/
        for item in sorted(raw_dir.iterdir()):
            if item.name.startswith(".") or item.name == "__pycache__":
                continue
            dst = init_ws / item.name
            if item.is_dir():
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)

        # Generate deterministic SQLite database for SQL-capable agents
        if not (init_ws / "workspace.db").exists():
            build_sqlite_from_csvs(init_ws)

        # Ensure brief.md exists so agents always have a clear workspace brief
        brief_path = init_ws / "brief.md"
        if not brief_path.exists():
            brief_path.write_text(
                f"# Task Brief: {title or task_id}\n\n"
                "Schedule all operations in `operations.csv` (also mirrored in `workspace.db`) "
                "respecting machine non-overlap, job release/precedence, and `maintenance_windows.csv`.\n"
                "Write the final schedule to `schedule.json` and a concise summary to `report.md`.\n",
                encoding="utf-8",
            )

        # Build file manifest
        manifest_entries: list[ManifestEntry] = []
        for fpath in sorted(init_ws.rglob("*")):
            if fpath.is_file():
                rel = fpath.relative_to(init_ws).as_posix()
                manifest_entries.append(
                    ManifestEntry(
                        path=rel,
                        sha256=sha256_file(fpath),
                        size_bytes=fpath.stat().st_size,
                    )
                )

        # Read brief text for description if available
        description = brief_path.read_text(encoding="utf-8").strip()

        spec = TaskSpec(
            task_id=task_id,
            version=version,
            domain="production_operations_optimization",
            title=title or f"Shopfloor Scheduling with Maintenance Windows ({task_id})",
            objective=(
                "Minimize makespan and keep total tardiness within tolerance while satisfying "
                "all machine capacity, precedence, release time, and maintenance window constraints."
            ),
            description=description,
            source=SourceAttribution(
                origin=source_origin,
                license=source_license,
                notes="Packed automatically by OpsFlow-Bench WorkspacePackager.",
            ),
            required_inputs=list(REQUIRED_SHOPFLOOR_FILES) + ["workspace.db", "brief.md"],
            expected_artifacts=["schedule.json", "report.md"],
            verifier_type="shopfloor_schedule_v1",
            tolerances=ToleranceSpec(
                max_makespan_ratio=max_makespan_ratio,
                max_total_tardiness=max_total_tardiness,
                allow_alternative_solutions=True,
            ),
            environment={
                "python_version": platform.python_version(),
                "platform": sys.platform,
                "reset_method": "directory_copy_and_sha256_verify",
            },
            reference_metrics=dict(reference_metrics or {}),
        )

        spec_json = canonical_json(spec.to_dict())
        manifest_payload = {
            "task_id": task_id,
            "version": version,
            "files": [
                {"path": e.path, "sha256": e.sha256, "size_bytes": e.size_bytes}
                for e in manifest_entries
            ],
        }
        manifest_json = canonical_json(manifest_payload)

        bundle_sha256 = sha256_bytes((spec_json + "\n" + manifest_json).encode("utf-8"))
        manifest_payload["bundle_sha256"] = bundle_sha256

        (output_dir / "task_spec.json").write_text(spec_json, encoding="utf-8")
        (output_dir / "manifest.json").write_text(canonical_json(manifest_payload), encoding="utf-8")

        return {
            "task_id": task_id,
            "version": version,
            "bundle_dir": str(output_dir),
            "bundle_sha256": bundle_sha256,
            "file_count": len(manifest_entries),
        }
