"""Windows Explorer context menu integration (HKCU, no admin required)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if os.name == "nt":
    import winreg


_MENU_KEY_PATH = r"Software\Classes\*\shell\LiteConvert"
_CMD_KEY_PATH = r"Software\Classes\*\shell\LiteConvert\command"


def _resolve_launch_command() -> str:
    """Return the command string used by Windows Explorer to launch LiteConvert."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return f'"{exe}" "%1"'
    python_exe = Path(sys.executable).resolve()
    pythonw = python_exe.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else python_exe
    app_py = (Path(__file__).resolve().parent.parent / "app.py").resolve()
    return f'"{launcher}" "{app_py}" "%1"'


def is_context_menu_registered() -> bool:
    """Return True if the HKCU Explorer context menu entry exists."""
    if os.name != "nt":
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CMD_KEY_PATH):
            return True
    except FileNotFoundError:
        return False


def register_context_menu() -> tuple[bool, str]:
    """Register 'Convert with LiteConvert' under HKCU (no UAC needed)."""
    if os.name != "nt":
        return False, "仅支持 Windows 系统"
    try:
        cmd = _resolve_launch_command()
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _MENU_KEY_PATH) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "用 LiteConvert 转换格式")
            if getattr(sys, "frozen", False):
                winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, str(Path(sys.executable).resolve()))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CMD_KEY_PATH) as cmd_key:
            winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd)
        return True, "已添加到 Windows 右键菜单（无需管理员权限）"
    except OSError as exc:
        return False, f"注册右键菜单失败: {exc}"


def unregister_context_menu() -> tuple[bool, str]:
    """Remove the HKCU Explorer context menu entry."""
    if os.name != "nt":
        return False, "仅支持 Windows 系统"
    try:
        for subkey in (_CMD_KEY_PATH, _MENU_KEY_PATH):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
            except FileNotFoundError:
                pass
        return True, "已移除 Windows 右键菜单"
    except OSError as exc:
        return False, f"移除右键菜单失败: {exc}"
