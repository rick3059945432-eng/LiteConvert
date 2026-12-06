"""外部工具链检测与 winget 安装辅助。"""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

_GLOB_CHARS = frozenset("*?[")
_OUTPUT_LIMIT = 4000


@dataclass(frozen=True)
class ToolSpec:
    """描述一个外部工具的查找规则和安装信息。"""

    tool_id: str
    exe_names: tuple[str, ...]
    winget_id: str
    display_name: str
    search_globs: tuple[str, ...]


TOOL_SPECS: dict[str, ToolSpec] = {
    "ffmpeg": ToolSpec(
        tool_id="ffmpeg",
        exe_names=("ffmpeg.exe", "ffmpeg"),
        winget_id="Gyan.FFmpeg",
        display_name="FFmpeg",
        search_globs=(
            r"C:\ffmpeg\bin\ffmpeg.exe",
            r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\**\ffmpeg.exe",
            r"%LOCALAPPDATA%\Programs\ffmpeg\bin\ffmpeg.exe",
            r"C:\ProgramData\chocolatey\bin\ffmpeg.exe",
        ),
    ),
    "soffice": ToolSpec(
        tool_id="soffice",
        exe_names=("soffice.exe", "soffice"),
        winget_id="TheDocumentFoundation.LibreOffice",
        display_name="LibreOffice",
        search_globs=(
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ),
    ),
    "pandoc": ToolSpec(
        tool_id="pandoc",
        exe_names=("pandoc.exe", "pandoc"),
        winget_id="JohnMacFarlane.Pandoc",
        display_name="Pandoc",
        search_globs=(
            r"C:\Program Files\Pandoc\pandoc.exe",
            r"%LOCALAPPDATA%\Pandoc\pandoc.exe",
        ),
    ),
}


def _has_glob_chars(text: str) -> bool:
    """判断路径片段是否包含 glob 通配符。"""
    return any(char in _GLOB_CHARS for char in text)


def _iter_glob_files(pattern: str) -> Iterator[Path]:
    """展开环境变量并逐个产出 glob 匹配到的文件。"""
    expanded = os.path.expandvars(os.path.expanduser(pattern))
    path = Path(expanded)

    if not _has_glob_chars(expanded):
        if path.is_file():
            yield path
        return

    anchor_parts: list[str] = []
    for part in path.parts:
        if _has_glob_chars(part):
            break
        anchor_parts.append(part)

    relative_parts = path.parts[len(anchor_parts) :]
    if not relative_parts:
        return

    anchor = Path(*anchor_parts) if anchor_parts else Path(".")
    relative_pattern = str(Path(*relative_parts))
    try:
        for candidate in anchor.glob(relative_pattern):
            if candidate.is_file():
                yield candidate
    except (OSError, ValueError):
        return


def _glob_matches(spec: ToolSpec) -> list[str]:
    """按可执行文件名优先级返回去重后的 glob 搜索结果。"""
    exe_rank = {name.casefold(): index for index, name in enumerate(spec.exe_names)}
    matches: dict[str, tuple[int, str]] = {}

    for pattern in spec.search_globs:
        for candidate in _iter_glob_files(pattern):
            rank = exe_rank.get(candidate.name.casefold())
            if rank is None:
                continue
            key = os.path.normcase(os.path.abspath(str(candidate)))
            matches.setdefault(key, (rank, str(candidate)))

    return [value[1] for value in sorted(matches.values())]


def find_tool(tool_id: str, extra_path: str | None = None) -> str | None:
    """查找指定工具，依次检查额外路径、PATH 和内置常见路径。"""
    spec = TOOL_SPECS.get(tool_id)
    if spec is None:
        return None

    if extra_path:
        candidate = Path(os.path.expandvars(os.path.expanduser(extra_path)))
        if candidate.is_file():
            return str(candidate)

    for exe_name in spec.exe_names:
        found = shutil.which(exe_name)
        if found:
            return found

    for found in _glob_matches(spec):
        if Path(found).is_file():
            return found

    return None


def find_winget() -> str | None:
    """返回 winget 可执行文件路径，未找到时返回 None。"""
    return shutil.which("winget")


def install_tool_via_winget(tool_id: str) -> tuple[bool, str]:
    """通过 winget 安装指定工具，并返回是否成功及日志消息。"""
    spec = TOOL_SPECS.get(tool_id)
    if spec is None:
        return False, f"未知工具: {tool_id}"

    winget = find_winget()
    if winget is None:
        return False, f"未找到 winget，无法自动安装 {spec.display_name}。"

    command = [
        winget,
        "install",
        "--id",
        spec.winget_id,
        "-e",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=get_hidden_creationflags(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"启动 winget 安装 {spec.display_name} 时出错: {exc}"

    output_parts = [
        part.strip()
        for part in (completed.stdout, completed.stderr)
        if part and part.strip()
    ]
    output = "\n".join(output_parts)
    if len(output) > _OUTPUT_LIMIT:
        output = output[-_OUTPUT_LIMIT:]

    if completed.returncode == 0:
        message = f"{spec.display_name} 已通过 winget 安装成功。"
        return True, f"{message}\n{output}" if output else message

    message = (
        f"winget 安装 {spec.display_name} 失败（退出码 {completed.returncode}），"
        f"包 ID: {spec.winget_id}。"
    )
    return False, f"{message}\n{output}" if output else message


def get_hidden_creationflags() -> int:
    """在 Windows 上隐藏子进程窗口，其他平台返回 0。"""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
