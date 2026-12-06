"""Built-in PDF engine powered by pypdfium2, pypdf and python-docx.

The engine intentionally depends only on permissive libraries that are already
part of LiteConvert's bundled runtime.  All optional imports are performed
lazily so importing this module never fails when a dependency is missing.
"""

from __future__ import annotations

import importlib
import importlib.util
import math
import tempfile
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

_IMAGE_TARGETS = ("png", "jpg", "webp")
_PDF_TARGETS = ["png", "jpg", "webp", "docx", "txt", "pdf"]

# (import name, user-facing package name)
_DEPENDENCIES = (
    ("pypdfium2", "pypdfium2"),
    ("pypdf", "pypdf"),
    ("docx", "python-docx"),
    ("PIL", "Pillow"),
)

_SCAN_HINT = "未检测到可选中文字层，已按页面图像嵌入"


def _module_available(module_name: str) -> bool:
    """Return True when *module_name* can be found or imported.

    ``find_spec`` keeps normal startups light; the import fallback also covers
    frozen applications whose bundled-module specs are not discoverable.
    """
    try:
        if importlib.util.find_spec(module_name) is not None:
            return True
    except (ImportError, AttributeError, ValueError):
        pass
    try:
        importlib.import_module(module_name)
        return True
    except Exception:  # noqa: BLE001 - a broken install is simply unavailable
        return False


def _notify(
    callback: ProgressCallback | None,
    percent: float,
    message: str,
) -> None:
    """Invoke a progress callback defensively (UI errors must not fail a job)."""
    if callback is None:
        return
    try:
        fraction = max(0.0, min(1.0, float(percent) / 100.0))
        callback(fraction, message)
    except Exception:  # noqa: BLE001 - progress reporting is best effort
        pass


def _close_quietly(obj: Any) -> None:
    """Close a pypdfium2/pypdf/Pillow object when it exposes close()."""
    if obj is None:
        return
    close = getattr(obj, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - cleanup must not mask conversion result
            pass


def _output_stem(output_name: str | None, default_stem: str, target_ext: str) -> str:
    """Build a safe output stem from task.output_name, honouring the target ext."""
    if not output_name:
        return default_stem
    name = Path(str(output_name)).name.strip()
    if not name:
        return default_stem
    suffix = f".{normalize_ext(target_ext)}"
    if name.lower().endswith(suffix):
        name = name[: -len(suffix)].strip()
    return name or default_stem


def _scale_from_options(options: dict[str, Any] | None) -> float:
    """Convert the requested DPI to a PDFium render scale (72 DPI == scale 1)."""
    raw_dpi = (options or {}).get("dpi", 150)
    try:
        dpi = float(raw_dpi)
    except (TypeError, ValueError):
        dpi = 150.0
    if not math.isfinite(dpi) or dpi <= 0:
        dpi = 150.0
    return dpi / 72.0


def _extract_page_text(page: Any) -> str:
    """Extract one page's text, degrading to an empty string on bad content."""
    try:
        text = page.extract_text()
    except Exception:  # noqa: BLE001 - a single broken page should not abort the job
        return ""
    return text if isinstance(text, str) else ""


def _render_page_image(document: Any, page_index: int, scale: float) -> Any:
    """Render one PDFium page to an independent PIL image.

    ``PdfBitmap.to_pil()`` shares memory with the bitmap for some pixel modes,
    so those images are copied before the bitmap and page are closed.
    """
    page = document[page_index]
    bitmap = None
    try:
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil()
        if getattr(image, "mode", "") in {"RGBA", "RGBX", "L"}:
            image = image.copy()
        return image
    finally:
        _close_quietly(bitmap)
        _close_quietly(page)


class PdfEngine(BaseEngine):
    """Native PDF engine: render, merge, extract text and build Word files."""

    engine_id = "pdf"
    display_name = "PDF 内置引擎 (PDFium/pypdf)"
    builtin = True

    def status(self) -> EngineStatus:
        """Report availability based on the bundled permissive dependencies."""
        missing = [
            package
            for module, package in _DEPENDENCIES
            if not _module_available(module)
        ]
        available = not missing
        install_hint = ""
        if missing:
            install_hint = (
                "缺少依赖: "
                + ", ".join(missing)
                + "；请运行: pip install pypdfium2 pypdf python-docx pillow"
            )
        return EngineStatus(
            engine_id=self.engine_id,
            name=self.display_name,
            available=available,
            builtin=self.builtin,
            install_hint=install_hint,
        )

    def supported_targets(self, source_ext: str) -> list[str]:
        """Return the target formats available for PDF input."""
        if normalize_ext(source_ext) == "pdf":
            return list(_PDF_TARGETS)
        return []

    def supports_batch_combine(self, source_exts: list[str], target_ext: str) -> bool:
        """Only multiple PDF files can be combined, and only into one PDF."""
        return (
            len(source_exts) >= 2
            and normalize_ext(target_ext) == "pdf"
            and all(normalize_ext(ext) == "pdf" for ext in source_exts)
        )

    def convert(
        self,
        task: ConversionTask,
        on_progress: ProgressCallback | None = None,
    ) -> ConversionResult:
        """Execute a PDF conversion task."""
        try:
            inputs = [Path(item) for item in task.inputs]
            if not inputs:
                raise ValueError("没有可转换的 PDF 文件")

            for source in inputs:
                if normalize_ext(source.suffix) != "pdf":
                    raise ValueError(
                        f"不支持的输入格式: {source.suffix or '未知'}（仅支持 PDF）"
                    )

            target_ext = task.normalized_target()
            if target_ext not in _PDF_TARGETS:
                raise ValueError(
                    f"不支持的目标格式: {target_ext or '未知'}"
                )

            output_dir = Path(task.output_dir)

            if target_ext == "pdf":
                outputs = self._write_pdf(inputs, task, output_dir, on_progress)
            elif target_ext in _IMAGE_TARGETS:
                outputs = self._render_images(
                    inputs, target_ext, task, output_dir, on_progress
                )
            elif target_ext == "txt":
                outputs = self._extract_txt(inputs, task, output_dir, on_progress)
            else:  # target_ext == "docx"
                outputs = self._build_docx(inputs, task, output_dir, on_progress)

            if not outputs:
                raise RuntimeError("转换未生成任何输出文件")

            return ConversionResult(
                success=True,
                outputs=outputs,
                message=f"已生成 {len(outputs)} 个文件",
                engine_id=self.engine_id,
            )
        except Exception as exc:  # noqa: BLE001 - failure is reported as a result
            return ConversionResult(
                success=False,
                message=f"PDF 转换失败: {exc}",
                engine_id=self.engine_id,
            )

    # ------------------------------------------------------------------
    # PDF -> PDF (single rewrite or multiple-file merge)
    # ------------------------------------------------------------------
    def _write_pdf(
        self,
        inputs: list[Path],
        task: ConversionTask,
        output_dir: Path,
        on_progress: ProgressCallback | None,
    ) -> list[Path]:
        from pypdf import PdfWriter

        merging = len(inputs) >= 2
        default_stem = f"{inputs[0].stem}_merged" if merging else inputs[0].stem
        output_path = unique_output_path(
            output_dir,
            _output_stem(task.output_name, default_stem, "pdf"),
            "pdf",
        )

        writer = PdfWriter()
        try:
            total = len(inputs)
            for index, source in enumerate(inputs, start=1):
                writer.append(str(source))
                verb = "合并" if merging else "读取"
                _notify(
                    on_progress,
                    index * 90.0 / total,
                    f"正在{verb} PDF {index}/{total}: {source.name}",
                )
            writer.write(str(output_path))
        finally:
            _close_quietly(writer)

        _notify(on_progress, 100.0, "PDF 合并完成" if merging else "PDF 重写完成")
        return [output_path]

    # ------------------------------------------------------------------
    # PDF -> PNG / JPG / WebP
    # ------------------------------------------------------------------
    def _render_images(
        self,
        inputs: list[Path],
        target_ext: str,
        task: ConversionTask,
        output_dir: Path,
        on_progress: ProgressCallback | None,
    ) -> list[Path]:
        import pypdfium2

        scale = _scale_from_options(task.options)
        documents: list[tuple[Path, Any]] = []
        outputs: list[Path] = []

        try:
            for source in inputs:
                documents.append((source, pypdfium2.PdfDocument(str(source))))

            total_pages = sum(max(len(document), 0) for _, document in documents)
            if total_pages <= 0:
                raise ValueError("PDF 文档没有可渲染的页面")

            processed_pages = 0
            single_input = len(inputs) == 1

            for source, document in documents:
                page_count = len(document)
                for page_index in range(page_count):
                    image = _render_page_image(document, page_index, scale)
                    try:
                        if target_ext == "jpg" and getattr(image, "mode", "") != "RGB":
                            rgb_image = image.convert("RGB")
                            _close_quietly(image)
                            image = rgb_image

                        page_number = page_index + 1
                        if single_input and task.output_name:
                            base_stem = _output_stem(
                                task.output_name, source.stem, target_ext
                            )
                        else:
                            base_stem = source.stem

                        if page_count == 1:
                            page_stem = base_stem
                        else:
                            page_stem = f"{base_stem}_page_{page_number:03d}"

                        output_path = unique_output_path(
                            output_dir, page_stem, target_ext
                        )
                        image.save(output_path)
                    finally:
                        _close_quietly(image)

                    outputs.append(output_path)
                    processed_pages += 1
                    _notify(
                        on_progress,
                        processed_pages * 100.0 / total_pages,
                        f"正在渲染第 {processed_pages}/{total_pages} 页: {source.name}",
                    )
        finally:
            for _, document in documents:
                _close_quietly(document)

        return outputs

    # ------------------------------------------------------------------
    # PDF -> TXT
    # ------------------------------------------------------------------
    def _extract_txt(
        self,
        inputs: list[Path],
        task: ConversionTask,
        output_dir: Path,
        on_progress: ProgressCallback | None,
    ) -> list[Path]:
        from pypdf import PdfReader

        outputs: list[Path] = []
        total = len(inputs)

        for index, source in enumerate(inputs, start=1):
            reader = PdfReader(str(source))
            try:
                texts = [_extract_page_text(page) for page in reader.pages]
            finally:
                _close_quietly(reader)

            default_stem = source.stem
            stem = (
                _output_stem(task.output_name, default_stem, "txt")
                if total == 1
                else default_stem
            )
            output_path = unique_output_path(output_dir, stem, "txt")
            output_path.write_text("\n\n".join(texts), encoding="utf-8")
            outputs.append(output_path)

            _notify(
                on_progress,
                index * 100.0 / total,
                f"已提取文本 {index}/{total}: {source.name}",
            )

        return outputs

    # ------------------------------------------------------------------
    # PDF -> DOCX
    # ------------------------------------------------------------------
    def _build_docx(
        self,
        inputs: list[Path],
        task: ConversionTask,
        output_dir: Path,
        on_progress: ProgressCallback | None,
    ) -> list[Path]:
        from docx import Document
        from pypdf import PdfReader

        outputs: list[Path] = []
        total = len(inputs)

        for index, source in enumerate(inputs, start=1):
            reader = PdfReader(str(source))
            try:
                texts = [_extract_page_text(page) for page in reader.pages]
            finally:
                _close_quietly(reader)

            document = Document()
            if any(text.strip() for text in texts):
                for page_index, text in enumerate(texts):
                    document.add_paragraph(text)
                    if page_index < len(texts) - 1:
                        document.add_page_break()
            else:
                # Scanned/image-only PDF: never return a blank Word document.
                document.add_paragraph(_SCAN_HINT)
                self._append_page_images(document, source, task)

            default_stem = source.stem
            stem = (
                _output_stem(task.output_name, default_stem, "docx")
                if total == 1
                else default_stem
            )
            output_path = unique_output_path(output_dir, stem, "docx")
            document.save(str(output_path))
            outputs.append(output_path)

            _notify(
                on_progress,
                index * 100.0 / total,
                f"已生成 Word {index}/{total}: {source.name}",
            )

        return outputs

    def _append_page_images(
        self,
        document: Any,
        source: Path,
        task: ConversionTask,
    ) -> None:
        """Render every page to a temporary PNG and embed it in a Word document."""
        import pypdfium2

        scale = _scale_from_options(task.options)
        pdf = pypdfium2.PdfDocument(str(source))
        try:
            page_count = len(pdf)
            if page_count <= 0:
                document.add_paragraph("（该 PDF 没有可渲染的页面）")
                return

            width = None
            try:
                section = document.sections[0]
                width = (
                    section.page_width
                    - section.left_margin
                    - section.right_margin
                )
                if width <= 0:
                    width = None
            except Exception:  # noqa: BLE001 - fall back to native image size
                width = None

            with tempfile.TemporaryDirectory(prefix="liteconvert_pdf_") as tmp_dir:
                for page_index in range(page_count):
                    image = _render_page_image(pdf, page_index, scale)
                    png_path = Path(tmp_dir) / f"page_{page_index + 1:04d}.png"
                    try:
                        image.save(png_path, format="PNG")
                    finally:
                        _close_quietly(image)

                    if page_index > 0:
                        document.add_page_break()
                    if width is not None:
                        document.add_picture(str(png_path), width=width)
                    else:
                        document.add_picture(str(png_path))
        finally:
            _close_quietly(pdf)
