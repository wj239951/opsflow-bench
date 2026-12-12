"""Compatibility shim for OpenDCAI/DataFlow OperatorABC, Registry, and step-based Storage.

When `open-dataflow` is installed, operators inherit directly from `dataflow.core.OperatorABC`
and register into `dataflow.utils.registry.OPERATOR_REGISTRY`. When running standalone without
`open-dataflow`, lightweight zero-dependency equivalents provide the identical contract.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

try:
    from dataflow.core import OperatorABC as _DFOperatorABC  # type: ignore
    from dataflow.utils.registry import OPERATOR_REGISTRY as _DFRegistry  # type: ignore

    OperatorABC = _DFOperatorABC
    OPERATOR_REGISTRY = _DFRegistry
    DATAFLOW_INSTALLED = True
except ImportError:
    DATAFLOW_INSTALLED = False

    class OperatorABC(ABC):  # type: ignore[no-redef]
        """Fallback OperatorABC mirroring OpenDCAI/DataFlow's interface."""

        @abstractmethod
        def run(self, storage: Any, **kwargs: Any) -> Any:
            raise NotImplementedError

    class _LocalOperatorRegistry:
        def __init__(self) -> None:
            self._items: dict[str, type] = {}

        def register(self, name: str | None = None) -> Callable[[type], type]:
            def decorator(cls: type) -> type:
                key = name or cls.__name__
                self._items[key] = cls
                return cls

            return decorator

        def get(self, name: str) -> type:
            return self._items[name]

        def list_names(self) -> list[str]:
            return sorted(self._items.keys())

    OPERATOR_REGISTRY = _LocalOperatorRegistry()  # type: ignore[assignment]


class JsonlFileStorage:
    """Step-versioned JSONL storage compatible with DataFlow's FileStorage.step()/read()/write()."""

    def __init__(
        self,
        first_entry_file_name: Path | str,
        cache_path: Path | str,
        file_name_prefix: str = "opsflow_step",
    ) -> None:
        self.first_entry_file_name = Path(first_entry_file_name).resolve()
        self.cache_path = Path(cache_path).resolve()
        self.cache_path.mkdir(parents=True, exist_ok=True)
        self.file_name_prefix = file_name_prefix
        self.operator_step = -1

    def _current_input_file(self) -> Path:
        if self.operator_step <= 0:
            return self.first_entry_file_name
        return self.cache_path / f"{self.file_name_prefix}_{self.operator_step}.jsonl"

    def _current_output_file(self) -> Path:
        step_num = max(self.operator_step, 0) + 1
        return self.cache_path / f"{self.file_name_prefix}_{step_num}.jsonl"

    def step(self) -> "JsonlFileStorage":
        self.operator_step += 1
        return self

    def read(self, output_type: str = "records") -> list[dict[str, Any]]:
        path = self._current_input_file()
        if not path.is_file():
            raise FileNotFoundError(f"Storage input file not found: {path}")
        records: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
        if output_type == "dataframe":
            try:
                import pandas as pd  # type: ignore

                return pd.DataFrame(records)  # type: ignore[return-value]
            except ImportError:
                return records
        return records

    def write(self, data: Any) -> str:
        out_path = self._current_output_file()
        if hasattr(data, "to_dict"):
            records = data.to_dict(orient="records")
        else:
            records = list(data)
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
        if text:
            text += "\n"
        out_path.write_text(text, encoding="utf-8")
        return str(out_path)


def read_records_from_storage(storage: Any) -> tuple[list[dict[str, Any]], bool]:
    """Read rows as list[dict] from either DataFlow FileStorage (pandas) or JsonlFileStorage."""
    if isinstance(storage, JsonlFileStorage):
        return storage.read("records"), False
    df = storage.read("dataframe")
    if hasattr(df, "to_dict"):
        return df.to_dict(orient="records"), True
    return list(df), False


def write_records_to_storage(storage: Any, records: list[dict[str, Any]], as_dataframe: bool) -> Any:
    """Write rows back to storage preserving pandas DataFrame format when used with DataFlow."""
    if as_dataframe:
        import pandas as pd  # type: ignore

        return storage.write(pd.DataFrame(records))
    return storage.write(records)
