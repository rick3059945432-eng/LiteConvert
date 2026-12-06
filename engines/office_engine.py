"""Document conversion engine backed by LibreOffice and Pandoc subprocesses."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from core.engine_base import (
    BaseEngine,
    ConversionResult,
    ConversionTask,
    EngineStatus,
    ProgressCallback,
    normalize_ext,
    unique_output_path,
)
from utils.env_check import find_tool, get_hidden_creationflags


LIBREOFFICE_INPUT_EXTENSIONS = frozenset(
    {"docx", "doc", "pptx", "ppt", "xlsx", "xls", "odt", "ods", "odp", "rtf"}
)
PANDOC_INPUT_EXTENSIONS = frozenset(
    {"md", "markdown", "html", "htm", "rst", "tex", "txt"}
)

# Target formats handled by a direct LibreOffice conversion.
LIBREOFFICE_TARGETS: dict[str, list[str]] = {
    "doc": ["pdf", "docx", "txt", "html"],
    "odt": ["pdf", "docx", "txt", "html"],
    "rtf": ["pdf", "docx", "txt", "html"],
    "docx": ["pdf", "txt", "html", "odt"],
    "pptx": ["pdf"],
    "ppt": ["pdf"],
    "odp": ["pdf"],
    "xlsx": ["pdf", "csv"],
    "xls": ["pdf", "csv"],
    "ods": ["pdf", "csv"],
}

# Target formats handled by a direct Pandoc conversion. PDF is added at
# runtime when LibreOffice is available for the final conversion step.
PANDOC_TARGETS: dict[str, list[str]] = {
    "md": ["docx", "html", "txt"],
    "markdown": ["docx", "html", "txt"],
    "rst": ["docx", "html", "txt"],
    "tex": ["docx", "html", "txt"],
    "html": ["docx", "md", "txt"],
    "htm": ["docx", "md", "txt"],
    "txt": ["docx", "html", "md"],
}

_PANDOC_READERS: dict[str, str] = {
    "md": "markdown",
    "markdown": "markdown",
    "rst": "rst",
    "tex": "latex",
    "html": "html",
    "htm": "html",
    "txt": "markdown",
}

_PANDOC_WRITERS: dict[str, str] = {
    "docx": "docx",
    "html": "html5",
    "txt": "plain",
    "md": "markdown",
}


class OfficeEngine(BaseEngine):
    """Convert documents with LibreOffice and markup files with Pandoc."""

    engine_id = "office"
    display_name = "文档引擎 (LibreOffice / Pandoc)"
    builtin = False

    def status(self) -> EngineStatus:
        """Report availability when at least one external converter exists."""
        soffice_path = find_tool("soffice")
        pandoc_path = find_tool("pandoc")

        # LibreOffice is the primary converter for this engine; fall back to the
        # Pandoc path when only Pandoc is installed.
        binary_path = soffice_path or pandoc_path

        return EngineStatus(
            engine_id=self.engine_id,
            name=self.display_name,
            available=bool(soffice_path or pandoc_path),
            builtin=self.builtin,
            binary_path=binary_path,
            winget_id="TheDocumentFoundation.LibreOffice",
            install_hint=(
                "Office 文档与 PDF 转换依赖 LibreOffice (soffice)，"
                "Markdown、HTML 等格式依赖 Pandoc（可通过界面一键安装）"
            ),
        )

    def supported_targets(self, source_ext: str) -> list[str]:
        """Return supported targets, adding PDF when LibreOffice can finish it."""
        clean_ext = normalize_ext(source_ext)
        if clean_ext in LIBREOFFICE_TARGETS:
            return list(LIBREOFFICE_TARGETS[clean_ext])

        targets = list(PANDOC_TARGETS.get(clean_ext, []))
        if targets and find_tool("soffice"):
            targets.append("pdf")
        return targets

    def convert(
        self,
        task: ConversionTask,
        on_progress: ProgressCallback | None = None,
    ) -> ConversionResult:
        """Convert every input file and return all successfully written paths."""
        target = task.normalized_target()
        if not task.inputs:
            return ConversionResult(
                success=False,
                message="没有待转换的文件。",
                engine_id=self.engine_id,
            )

        soffice_path = find_tool("soffice")
        pandoc_path = find_tool("pandoc")
        if not soffice_path and not pandoc_path:
            return ConversionResult(
                success=False,
                message=(
                    "未找到 LibreOffice 或 Pandoc。Office 文档与 PDF 转换需要 "
                    "LibreOffice，Markdown、HTML 等格式需要 Pandoc（可通过界面一键安装）。"
                ),
                engine_id=self.engine_id,
            )

        output_dir = Path(task.output_dir)
        outputs: list[Path] = []
        failures: list[str] = []
        total = len(task.inputs)

        for index, raw_source in enumerate(task.inputs, start=1):
            source = Path(raw_source)
            self._report(
                on_progress,
                (index - 1) / total,
                f"正在转换 {index}/{total}: {source.name}",
            )

            if not source.is_file():
                failures.append(f"{source.name}: 文件不存在。")
                continue

            source_ext = normalize_ext(source.suffix)
            if target not in self.supported_targets(source_ext):
                failures.append(
                    f"{source.name}: 不支持将 .{source_ext} 转换为 {target}。"
                )
                continue

            output_path, error = self._convert_one(
                source=source,
                target=target,
                output_dir=output_dir,
                soffice_path=soffice_path,
                pandoc_path=pandoc_path,
            )
            if output_path is not None:
                outputs.append(output_path)
            else:
                failures.append(f"{source.name}: {error}")

            self._report(
                on_progress,
                index / total,
                f"已完成 {index}/{total}: {source.name}",
            )

        self._report(on_progress, 1.0, "处理完成")

        if failures:
            detail = "\n".join(failures[:5])
            if len(failures) > 5:
                detail += f"\n……另有 {len(failures) - 5} 个文件失败。"
            return ConversionResult(
                success=False,
                outputs=outputs,
                message=f"成功 {len(outputs)} 个，失败 {len(failures)} 个。\n{detail}",
                engine_id=self.engine_id,
            )

        return ConversionResult(
            success=True,
            outputs=outputs,
            message=f"成功转换 {len(outputs)} 个文件。",
            engine_id=self.engine_id,
        )

    def _convert_one(
        self,
        source: Path,
        target: str,
        output_dir: Path,
        soffice_path: str | None,
        pandoc_path: str | None,
    ) -> tuple[Path | None, str]:
        """Route one source file to LibreOffice or Pandoc."""
        source_ext = normalize_ext(source.suffix)
        if source_ext in LIBREOFFICE_INPUT_EXTENSIONS:
            if not soffice_path:
                return None, "未找到 LibreOffice (soffice)，请先安装 LibreOffice。"
            return self._convert_with_libreoffice(
                soffice_path=soffice_path,
                source=source,
                target=target,
                output_dir=output_dir,
            )

        if source_ext in PANDOC_INPUT_EXTENSIONS:
            return self._convert_with_pandoc(
                pandoc_path=pandoc_path,
                soffice_path=soffice_path,
                source=source,
                target=target,
                output_dir=output_dir,
            )

        return None, f"不支持的文件类型 .{source_ext}。"

    def _convert_with_libreoffice(
        self,
        soffice_path: str,
        source: Path,
        target: str,
        output_dir: Path,
    ) -> tuple[Path | None, str]:
        """Convert one file with a throw-away LibreOffice user profile."""
        staging_dir = Path(tempfile.mkdtemp(prefix="liteconvert_office_"))
        try:
            produced, error = self._run_libreoffice(
                soffice_path=soffice_path,
                source=source,
                target=target,
                staging_dir=staging_dir,
            )
            if produced is None:
                return None, error

            final_path = unique_output_path(output_dir, source.stem, target)
            try:
                shutil.move(str(produced), str(final_path))
            except OSError as exc:
                return None, f"移动输出文件失败: {exc}"
            return final_path, ""
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    def _convert_with_pandoc(
        self,
        pandoc_path: str | None,
        soffice_path: str | None,
        source: Path,
        target: str,
        output_dir: Path,
    ) -> tuple[Path | None, str]:
        """Convert markup with Pandoc, chaining LibreOffice for PDF output."""
        source_ext = normalize_ext(source.suffix)

        if target == "pdf":
            if not soffice_path:
                return None, "转换为 PDF 需要 LibreOffice (soffice)，请先安装 LibreOffice。"
            if not pandoc_path and source_ext != "txt":
                return None, "未找到 Pandoc，请先安装 Pandoc。"

            staging_dir = Path(tempfile.mkdtemp(prefix="liteconvert_office_"))
            try:
                if pandoc_path:
                    intermediate = staging_dir / f"{source.stem}_intermediate.docx"
                    ok, error = self._run_pandoc(
                        pandoc_path=pandoc_path,
                        source=source,
                        destination=intermediate,
                    )
                    if not ok:
                        return None, error
                    pdf_source = intermediate
                else:
                    # Plain text can be sent straight to LibreOffice when
                    # Pandoc is unavailable.
                    pdf_source = source

                produced, error = self._run_libreoffice(
                    soffice_path=soffice_path,
                    source=pdf_source,
                    target="pdf",
                    staging_dir=staging_dir,
                )
                if produced is None:
                    return None, error

                final_path = unique_output_path(output_dir, source.stem, "pdf")
                try:
                    shutil.move(str(produced), str(final_path))
                except OSError as exc:
                    return None, f"移动输出文件失败: {exc}"
                return final_path, ""
            finally:
                shutil.rmtree(staging_dir, ignore_errors=True)

        if not pandoc_path:
            return None, "未找到 Pandoc，请先安装 Pandoc。"

        staging_dir = Path(tempfile.mkdtemp(prefix="liteconvert_office_"))
        try:
            staged_output = staging_dir / f"{source.stem}.{target}"
            ok, error = self._run_pandoc(
                pandoc_path=pandoc_path,
                source=source,
                destination=staged_output,
            )
            if not ok:
                return None, error

            final_path = unique_output_path(output_dir, source.stem, target)
            try:
                shutil.move(str(staged_output), str(final_path))
            except OSError as exc:
                return None, f"移动输出文件失败: {exc}"
            return final_path, ""
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    def _run_libreoffice(
        self,
        soffice_path: str,
        source: Path,
        target: str,
        staging_dir: Path,
    ) -> tuple[Path | None, str]:
        """Run headless LibreOffice with an isolated profile and output dir."""
        profile_dir = Path(tempfile.mkdtemp(prefix="liteconvert_lo_profile_"))
        convert_dir = Path(tempfile.mkdtemp(prefix="liteconvert_lo_out_"))
        try:
            profile_posix = profile_dir.resolve().as_posix()
            profile_uri = f"file:///{profile_posix}"
            command = [
                soffice_path,
                f"-env:UserInstallation={profile_uri}",
                "--headless",
                "--norestore",
                "--convert-to",
                target,
                "--outdir",
                str(convert_dir),
                str(source),
            ]
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=get_hidden_creationflags(),
                )
            except OSError as exc:
                return None, f"无法启动 LibreOffice: {exc}"

            produced = self._find_converted_file(convert_dir, source.stem, target)
            if produced is None:
                error = self._format_error("LibreOffice", completed)
                return None, f"{error}（未生成目标文件）"

            staging_dir.mkdir(parents=True, exist_ok=True)
            staged_output = staging_dir / f"{source.stem}.{target}"
            suffix = 1
            while staged_output.exists():
                staged_output = staging_dir / f"{source.stem}_{suffix}.{target}"
                suffix += 1
            try:
                shutil.move(str(produced), str(staged_output))
            except OSError as exc:
                return None, f"移动 LibreOffice 输出文件失败: {exc}"
            return staged_output, ""
        finally:
            shutil.rmtree(profile_dir, ignore_errors=True)
            shutil.rmtree(convert_dir, ignore_errors=True)

    def _run_pandoc(
        self,
        pandoc_path: str,
        source: Path,
        destination: Path,
    ) -> tuple[bool, str]:
        """Convert one file with Pandoc into the requested staging path."""
        source_ext = normalize_ext(source.suffix)
        target_ext = normalize_ext(destination.suffix)
        reader = _PANDOC_READERS.get(source_ext, "markdown")
        writer = _PANDOC_WRITERS.get(target_ext)
        if writer is None:
            return False, f"Pandoc 不支持输出格式 .{target_ext}。"

        command = [
            pandoc_path,
            "-f",
            reader,
            str(source),
            "-t",
            writer,
        ]
        if writer == "html5":
            command.append("--standalone")
        elif writer == "plain":
            command.append("--wrap=none")
        command.extend(["-o", str(destination)])

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=get_hidden_creationflags(),
            )
        except OSError as exc:
            return False, f"无法启动 Pandoc: {exc}"

        if completed.returncode != 0:
            return False, self._format_error("Pandoc", completed)
        if not destination.is_file() or destination.stat().st_size == 0:
            return False, "Pandoc 未生成有效的输出文件。"
        return True, ""

    @staticmethod
    def _find_converted_file(
        convert_dir: Path,
        source_stem: str,
        target: str,
    ) -> Path | None:
        """Locate the file LibreOffice wrote, tolerating stem changes."""
        expected = convert_dir / f"{source_stem}.{target}"
        if expected.is_file() and expected.stat().st_size > 0:
            return expected

        try:
            candidates = sorted(convert_dir.iterdir())
        except OSError:
            return None
        for candidate in candidates:
            if (
                candidate.is_file()
                and normalize_ext(candidate.suffix) == target
                and candidate.stat().st_size > 0
            ):
                return candidate
        return None

    @staticmethod
    def _format_error(
        tool_name: str,
        completed: subprocess.CompletedProcess[str],
    ) -> str:
        """Return the final, most useful lines of a failed CLI run."""
        text = (completed.stderr or "").strip()
        if not text:
            text = (completed.stdout or "").strip()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return f"{tool_name} 退出码 {completed.returncode}，未提供错误信息。"
        tail = " | ".join(lines[-5:])
        return f"{tool_name} 退出码 {completed.returncode}: {tail}"

    @staticmethod
    def _report(
        on_progress: ProgressCallback | None,
        percent: float,
        message: str,
    ) -> None:
        """Invoke the optional progress callback without breaking conversion."""
        if on_progress is None:
            return
        try:
            on_progress(percent, message)
        except Exception:  # noqa: BLE001 - UI callbacks must not abort a conversion
            pass
