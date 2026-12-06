"""Engine registry and format-routing logic for LiteConvert."""

from __future__ import annotations

from core.engine_base import BaseEngine, EngineStatus, normalize_ext


class EngineRegistry:
    """Maintains registered conversion engines and routes formats to engines."""

    def __init__(self, engines: list[BaseEngine] | None = None) -> None:
        self._engines: list[BaseEngine] = list(engines) if engines else []

    def register(self, engine: BaseEngine) -> None:
        """Register an engine instance in priority order."""
        self._engines.append(engine)

    @property
    def engines(self) -> list[BaseEngine]:
        """Return registered engines in priority order."""
        return list(self._engines)

    def get_all_statuses(self) -> list[EngineStatus]:
        """Return current availability status for all registered engines."""
        return [engine.status() for engine in self._engines]

    def get_supported_targets(self, source_ext: str) -> list[str]:
        """Return deduplicated list of target extensions supported for source_ext."""
        clean_ext = normalize_ext(source_ext)
        seen: set[str] = set()
        targets: list[str] = []
        for engine in self._engines:
            for target in engine.supported_targets(clean_ext):
                t = normalize_ext(target)
                if t and t not in seen:
                    seen.add(t)
                    targets.append(t)
        return targets

    def get_common_targets(self, source_exts: list[str]) -> list[str]:
        """Return target extensions supported across all given source extensions."""
        if not source_exts:
            return []
        ordered = self.get_supported_targets(source_exts[0])
        allowed_sets = [set(self.get_supported_targets(ext)) for ext in source_exts[1:]]
        return [t for t in ordered if all(t in s for s in allowed_sets)]

    def can_combine(self, source_exts: list[str], target_ext: str) -> bool:
        """Return True if any registered engine can combine the inputs into target_ext."""
        clean_target = normalize_ext(target_ext)
        clean_sources = [normalize_ext(e) for e in source_exts]
        return any(
            engine.supports_batch_combine(clean_sources, clean_target)
            for engine in self._engines
        )

    def find_engine(self, source_ext: str, target_ext: str) -> BaseEngine | None:
        """Find the highest-priority engine that supports source_ext -> target_ext."""
        clean_source = normalize_ext(source_ext)
        clean_target = normalize_ext(target_ext)
        for engine in self._engines:
            if clean_target in [normalize_ext(t) for t in engine.supported_targets(clean_source)]:
                return engine
        return None

    def find_combine_engine(self, source_exts: list[str], target_ext: str) -> BaseEngine | None:
        """Find the highest-priority engine that can combine multiple inputs."""
        clean_sources = [normalize_ext(e) for e in source_exts]
        clean_target = normalize_ext(target_ext)
        for engine in self._engines:
            if engine.supports_batch_combine(clean_sources, clean_target):
                return engine
        return None
