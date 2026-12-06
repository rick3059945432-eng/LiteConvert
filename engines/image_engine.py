"""Pillow-based image conversion and image-to-PDF engine for LiteConvert.

Only the Python standard library and Pillow (MIT-CMU licensed) are used here;
no GPL/LGPL/AGPL dependencies are involved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.engine_base import (
    BaseEngine,
    ConversionResult,
    ConversionTask,
    EngineStatus,
    ProgressCallback,
    normalize_ext,
    unique_output_path,
)

try:  # Pillow is an external runtime dependency and may be missing.
    from PIL import Image, ImageOps
except ImportError as exc:  # pragma: no cover - depends on the environment
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]
    _PIL_IMPORT_ERROR = str(exc)
else:
    _PIL_IMPORT_ERROR = ""

_PIL_AVAILABLE = Image is not None


class ImageEngine(BaseEngine):
    """Convert raster images with Pillow and combine images into a PDF."""

    engine_id = "image"
    display_name = "图片内置引擎 (Pillow)"
    builtin = True

    #: Input extensions accepted by this engine (lowercase, no leading dot).
    SUPPORTED_INPUTS: frozenset[str] = frozenset(
        {"png", "jpg", "jpeg", "webp", "bmp", "ico", "tiff", "tif", "gif"}
    )

    #: Target extensions this engine can write, in display order.
    SUPPORTED_TARGETS: tuple[str, ...] = (
        "png",
        "jpg",
        "webp",
        "bmp",
        "ico",
        "tiff",
        "pdf",
    )

    #: Common icon sizes generated for ICO output.
    ICO_SIZES: tuple[tuple[int, int], ...] = (
        (16, 16),
        (32, 32),
        (48, 48),
        (64, 64),
        (128, 128),
        (256, 256),
    )

    #: Output format names understood by Pillow.
    _SAVE_FORMATS: dict[str, str] = {
        "png": "PNG",
        "jpg": "JPEG",
        "webp": "WEBP",
        "bmp": "BMP",
        "ico": "ICO",
        "tiff": "TIFF",
    }

    #: Aliases normalised to a single canonical extension.
    _ALIASES: dict[str, str] = {"jpeg": "jpg", "tif": "tiff"}

    def status(self) -> EngineStatus:
        """Report whether Pillow can be imported in the current environment."""
        if _PIL_AVAILABLE:
            return EngineStatus(
                engine_id=self.engine_id,
                name=self.display_name,
                available=True,
                builtin=self.builtin,
            )
        hint = "未检测到 Pillow，请运行: pip install Pillow"
        if _PIL_IMPORT_ERROR:
            hint = f"{hint} ({_PIL_IMPORT_ERROR})"
        return EngineStatus(
            engine_id=self.engine_id,
            name=self.display_name,
            available=False,
            builtin=self.builtin,
            install_hint=hint,
        )

    def supported_targets(self, source_ext: str) -> list[str]:
        """Return target extensions for a source image extension.

        The target identical to the (alias-normalised) source is omitted, so
        ``jpg``/``jpeg`` both map to the canonical ``jpg`` target and ``tif``
        maps to ``tiff``.
        """
        source = normalize_ext(source_ext)
        if source not in self.SUPPORTED_INPUTS:
            return []
        canonical_source = self._ALIASES.get(source, source)
        return [
            target
            for target in self.SUPPORTED_TARGETS
            if target != canonical_source
        ]

    def supports_batch_combine(self, source_exts: list[str], target_ext: str) -> bool:
        """Return True when two or more images can be combined into one PDF."""
        if len(source_exts) < 2:
            return False
        if normalize_ext(target_ext) != "pdf":
            return False
        return all(
            normalize_ext(ext) in self.SUPPORTED_INPUTS for ext in source_exts
        )

    def convert(
        self,
        task: ConversionTask,
        on_progress: ProgressCallback | None = None,
    ) -> ConversionResult:
        """Execute an image conversion or image-to-PDF combine task."""
        self._report(on_progress, 0.0, "准备转换...")
        try:
            if not _PIL_AVAILABLE:
                return self._failure(
                    f"Pillow 不可用，无法转换图片: {_PIL_IMPORT_ERROR or '未安装 Pillow'}"
                )

            inputs = [Path(path) for path in task.inputs]
            if not inputs:
                return self._failure("没有可转换的输入文件")

            target = task.normalized_target()
            canonical_target = self._ALIASES.get(target, target)
            if canonical_target not in self.SUPPORTED_TARGETS:
                return self._failure(f"不支持的目标格式: {task.target_ext}")

            for source_path in inputs:
                if not source_path.is_file():
                    return self._failure(f"输入文件不存在: {source_path}")

            if canonical_target == "pdf":
                return self._convert_to_pdf(task, inputs, on_progress)
            return self._convert_images(task, inputs, canonical_target, on_progress)
        except Exception as exc:  # noqa: BLE001 - contract requires a result object
            return self._failure(f"图片转换失败: {exc}")

    def _convert_to_pdf(
        self,
        task: ConversionTask,
        inputs: list[Path],
        on_progress: ProgressCallback | None,
    ) -> ConversionResult:
        """Convert one or more images into a single PDF document."""
        total = len(inputs)
        pages: list[Any] = []
        try:
            for index, source_path in enumerate(inputs, start=1):
                self._report(
                    on_progress,
                    0.75 * (index - 1) / total,
                    f"正在读取图片 {index}/{total}: {source_path.name}",
                )
                pages.append(self._load_rgb_page(source_path))
                self._report(
                    on_progress,
                    0.75 * index / total,
                    f"已处理 {index}/{total} 张图片",
                )

            stem = self._pdf_output_stem(task, inputs)
            out_path = unique_output_path(Path(task.output_dir), stem, "pdf")

            self._report(on_progress, 0.85, "正在写入 PDF...")
            first, *rest = pages
            first.save(
                out_path,
                "PDF",
                resolution=100.0,
                save_all=True,
                append_images=rest,
            )
            self._report(on_progress, 1.0, "PDF 已生成")

            if total > 1:
                message = f"已将 {total} 张图片合并为 PDF: {out_path.name}"
            else:
                message = f"已生成 PDF: {out_path.name}"
            return ConversionResult(
                success=True,
                outputs=[out_path],
                message=message,
                engine_id=self.engine_id,
            )
        finally:
            for page in pages:
                page.close()

    def _convert_images(
        self,
        task: ConversionTask,
        inputs: list[Path],
        target: str,
        on_progress: ProgressCallback | None,
    ) -> ConversionResult:
        """Convert each input image to the requested non-PDF target format."""
        total = len(inputs)
        quality = self._quality(task.options)
        requested_stem = (
            self._clean_stem(task.output_name, "") if task.output_name else ""
        )
        outputs: list[Path] = []

        for index, source_path in enumerate(inputs, start=1):
            base = 0.9 * (index - 1) / total
            span = 0.9 / total
            self._report(
                on_progress,
                base,
                f"正在读取图片 {index}/{total}: {source_path.name}",
            )

            with Image.open(source_path) as source:
                oriented = ImageOps.exif_transpose(source)
                try:
                    prepared = self._prepare_for_target(oriented, target)
                finally:
                    oriented.close()

            try:
                stem = (
                    requested_stem
                    if requested_stem and total == 1
                    else source_path.stem
                )
                out_path = unique_output_path(Path(task.output_dir), stem, target)
                self._save_image(prepared, out_path, target, quality)
            finally:
                prepared.close()

            outputs.append(out_path)
            self._report(
                on_progress,
                min(1.0, base + span),
                f"已保存: {out_path.name}",
            )

        self._report(on_progress, 1.0, "转换完成")
        if len(outputs) > 1:
            message = f"已转换 {len(outputs)} 个文件"
        else:
            message = f"已生成: {outputs[0].name}"
        return ConversionResult(
            success=True,
            outputs=outputs,
            message=message,
            engine_id=self.engine_id,
        )

    def _load_rgb_page(self, source_path: Path) -> Any:
        """Load one image, honour EXIF orientation, and flatten it to RGB."""
        with Image.open(source_path) as source:
            oriented = ImageOps.exif_transpose(source)
            try:
                return self._flatten_to_rgb(oriented)
            finally:
                oriented.close()

    def _prepare_for_target(self, image: Any, target: str) -> Any:
        """Return a new image in a mode suitable for the target format."""
        if target in {"jpg", "bmp"}:
            return self._flatten_to_rgb(image)
        if target == "webp":
            mode = "RGBA" if self._has_alpha(image) else "RGB"
            return image.convert(mode)
        if target == "ico":
            return image.convert("RGBA")
        if target == "png":
            png_modes = {
                "1",
                "L",
                "LA",
                "P",
                "RGB",
                "RGBA",
                "I",
                "I;16",
                "I;16B",
                "I;16L",
            }
            if image.mode in png_modes:
                return image.copy()
            return image.convert("RGB")
        # TIFF supports a wide range of modes; keep the decoded data as-is.
        return image.copy()

    def _flatten_to_rgb(self, image: Any) -> Any:
        """Flatten transparency onto a white background and return RGB."""
        if self._has_alpha(image):
            rgba = image.convert("RGBA")
            try:
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                return background
            finally:
                rgba.close()
        return image.convert("RGB")

    @staticmethod
    def _has_alpha(image: Any) -> bool:
        """Return True when the image carries meaningful transparency."""
        if image.mode in {"RGBA", "LA", "PA", "RGBa", "La"}:
            return True
        return image.mode == "P" and "transparency" in image.info

    def _save_image(
        self,
        image: Any,
        out_path: Path,
        target: str,
        quality: int,
    ) -> None:
        """Write an image using the correct Pillow format and options."""
        if target == "webp":
            image.save(out_path, format="WEBP", quality=quality)
            return
        if target == "ico":
            image.save(out_path, format="ICO", sizes=list(self.ICO_SIZES))
            return
        format_name = self._SAVE_FORMATS.get(target)
        if format_name is None:  # Defensive: convert() validates the target.
            raise ValueError(f"不支持的图片格式: {target}")
        image.save(out_path, format=format_name)

    def _pdf_output_stem(self, task: ConversionTask, inputs: list[Path]) -> str:
        """Choose the PDF filename stem following the task conventions."""
        if task.output_name:
            return self._clean_stem(task.output_name, inputs[0].stem)
        if len(inputs) >= 2:
            return f"{inputs[0].stem}_merged"
        return inputs[0].stem

    @staticmethod
    def _clean_stem(name: str, fallback: str) -> str:
        """Turn a user-supplied output name into a safe filename stem."""
        text = Path(str(name).strip()).name
        if not text:
            return fallback
        lowered = text.lower()
        for ext in (
            ".jpeg",
            ".jpg",
            ".png",
            ".webp",
            ".bmp",
            ".ico",
            ".tiff",
            ".tif",
            ".gif",
            ".pdf",
        ):
            if lowered.endswith(ext):
                text = text[: -len(ext)]
                break
        return text or fallback

    @staticmethod
    def _quality(options: dict[str, Any] | None) -> int:
        """Read the WebP quality option, falling back to 90 and clamping."""
        raw = (options or {}).get("quality", 90)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 90
        return max(1, min(100, value))

    @staticmethod
    def _report(
        on_progress: ProgressCallback | None,
        fraction: float,
        message: str,
    ) -> None:
        """Invoke the progress callback with a clamped fraction."""
        if on_progress is None:
            return
        try:
            on_progress(max(0.0, min(1.0, float(fraction))), message)
        except Exception:  # noqa: BLE001 - UI callback must not break conversion
            pass

    def _failure(self, message: str) -> ConversionResult:
        """Build a failed result attributed to this engine."""
        return ConversionResult(
            success=False,
            message=message,
            engine_id=self.engine_id,
        )


__all__ = ["ImageEngine"]
