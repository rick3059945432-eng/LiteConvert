"""Audio/video conversion engine backed by the FFmpeg command line tool."""

from __future__ import annotations

import subprocess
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


AUDIO_INPUT_EXTENSIONS = frozenset(
    {"mp3", "m4a", "wav", "flac", "ogg", "aac", "opus", "wma"}
)
VIDEO_INPUT_EXTENSIONS = frozenset({"mp4", "mkv", "mov", "avi", "webm", "flv"})

AUDIO_TARGET_EXTENSIONS = ["mp3", "m4a", "wav", "flac", "ogg", "aac", "opus"]
VIDEO_TARGET_EXTENSIONS = [
    "mp4",
    "mkv",
    "mov",
    "webm",
    "mp3",
    "m4a",
    "wav",
    "flac",
    "gif",
]

# FFmpeg output options for the audio-only targets.
_AUDIO_ARGS: dict[str, list[str]] = {
    "mp3": ["-vn", "-c:a", "libmp3lame", "-q:a", "2"],
    "m4a": ["-vn", "-c:a", "aac", "-b:a", "192k"],
    "aac": ["-vn", "-c:a", "aac", "-b:a", "192k"],
    "wav": ["-vn", "-c:a", "pcm_s16le"],
    "flac": ["-vn", "-c:a", "flac"],
    "ogg": ["-vn", "-c:a", "libvorbis", "-q:a", "5"],
    "opus": ["-vn", "-c:a", "libopus", "-b:a", "128k"],
}

_GIF_ARGS = ["-vf", "fps=12,scale=720:-1:flags=lanczos", "-an", "-loop", "0"]


class MediaEngine(BaseEngine):
    """Convert audio and video files by invoking FFmpeg as a subprocess."""

    engine_id = "media"
    display_name = "音视频引擎 (FFmpeg)"
    builtin = False

    def status(self) -> EngineStatus:
        """Report whether the FFmpeg executable can be located."""
        path = find_tool("ffmpeg")
        return EngineStatus(
            engine_id=self.engine_id,
            name=self.display_name,
            available=bool(path),
            builtin=self.builtin,
            binary_path=path,
            winget_id="Gyan.FFmpeg",
            install_hint="需要 FFmpeg 命令行工具（可通过界面一键安装）",
        )

    def supported_targets(self, source_ext: str) -> list[str]:
        """Return the target formats supported for the given source extension."""
        clean_ext = normalize_ext(source_ext)
        if clean_ext in AUDIO_INPUT_EXTENSIONS:
            return list(AUDIO_TARGET_EXTENSIONS)
        if clean_ext in VIDEO_INPUT_EXTENSIONS:
            return list(VIDEO_TARGET_EXTENSIONS)
        return []

    def convert(
        self,
        task: ConversionTask,
        on_progress: ProgressCallback | None = None,
    ) -> ConversionResult:
        """Convert every input file with FFmpeg and collect the generated paths."""
        target = task.normalized_target()
        if not task.inputs:
            return ConversionResult(
                success=False,
                message="没有待转换的文件。",
                engine_id=self.engine_id,
            )

        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            return ConversionResult(
                success=False,
                message="未找到 FFmpeg，请先安装 FFmpeg 命令行工具（可通过界面一键安装）。",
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

            output_path = unique_output_path(output_dir, source.stem, target)
            attempts = self._build_attempts(target)
            succeeded = False
            last_error = "FFmpeg 转换失败。"

            for attempt_index, option_args in enumerate(attempts):
                if attempt_index > 0:
                    self._remove_quietly(output_path)

                command = [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(source),
                    *option_args,
                    str(output_path),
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
                    last_error = f"无法启动 FFmpeg: {exc}"
                    break

                if completed.returncode == 0:
                    succeeded = True
                    break

                last_error = self._format_error("FFmpeg", completed)
                self._remove_quietly(output_path)

            if succeeded:
                outputs.append(output_path)
            else:
                failures.append(f"{source.name}: {last_error}")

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

    @staticmethod
    def _build_attempts(target: str) -> list[list[str]]:
        """Return FFmpeg option sets to try in order for one target format."""
        if target == "gif":
            return [list(_GIF_ARGS)]
        if target in _AUDIO_ARGS:
            return [list(_AUDIO_ARGS[target])]
        if target in {"mp4", "mov"}:
            return [
                [
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                ]
            ]
        if target == "webm":
            return [
                [
                    "-c:v",
                    "libvpx-vp9",
                    "-b:v",
                    "0",
                    "-crf",
                    "30",
                    "-c:a",
                    "libopus",
                ]
            ]
        if target == "mkv":
            # Remux first because it is lossless and fast; transcode when the
            # input codecs cannot be stored in Matroska.
            return [
                ["-c:v", "copy", "-c:a", "copy"],
                ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"],
            ]
        return [[]]

    @staticmethod
    def _format_error(tool_name: str, completed: subprocess.CompletedProcess[str]) -> str:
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
    def _remove_quietly(path: Path) -> None:
        """Delete a partial output file without masking the real error."""
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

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
