"""Core interfaces and data models for LiteConvert conversion engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


ProgressCallback = Callable[[float, str], None]


@dataclass(frozen=True)
class EngineStatus:
    """Runtime availability status for a conversion engine."""

    engine_id: str
    name: str
    available: bool
    builtin: bool
    binary_path: str | None = None
    winget_id: str | None = None
    install_hint: str = ""


@dataclass
class ConversionTask:
    """Describes a single conversion or multi-file combine job."""

    inputs: list[Path]
    target_ext: str
    output_dir: Path
    output_name: str | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def normalized_target(self) -> str:
        """Return lowercase target extension without leading dot."""
        return self.target_ext.lower().lstrip(".")


@dataclass
class ConversionResult:
    """Outcome returned by an engine after executing a ConversionTask."""

    success: bool
    outputs: list[Path] = field(default_factory=list)
    message: str = ""
    engine_id: str = ""


def normalize_ext(ext: str) -> str:
    """Normalize a file extension to lowercase without a leading dot."""
    return ext.lower().lstrip(".")


def unique_output_path(output_dir: Path, stem: str, ext: str) -> Path:
    """Return a non-colliding output path inside output_dir."""
    clean_ext = normalize_ext(ext)
    output_dir.mkdir(parents=True, exist_ok=True)
    candidate = output_dir / f"{stem}.{clean_ext}"
    if not candidate.exists():
        return candidate
    index = 1
    while True:
        candidate = output_dir / f"{stem}_{index}.{clean_ext}"
        if not candidate.exists():
            return candidate
        index += 1


class BaseEngine(ABC):
    """Abstract base class implemented by every conversion engine."""

    engine_id: str = "base"
    display_name: str = "Base Engine"
    builtin: bool = True

    @abstractmethod
    def status(self) -> EngineStatus:
        """Inspect whether this engine is ready to run on the current system."""

    @abstractmethod
    def supported_targets(self, source_ext: str) -> list[str]:
        """Return supported target extensions (without dot) for source_ext."""

    def supports_batch_combine(self, source_exts: list[str], target_ext: str) -> bool:
        """Return True if multiple inputs can be combined into a single output."""
        return False

    @abstractmethod
    def convert(
        self,
        task: ConversionTask,
        on_progress: ProgressCallback | None = None,
    ) -> ConversionResult:
        """Execute the conversion task and return a ConversionResult."""
