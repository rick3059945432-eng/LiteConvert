"""Native desktop GUI window for LiteConvert (CustomTkinter + TkinterDnD2)."""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from core.engine_base import ConversionResult, ConversionTask, EngineStatus, normalize_ext
from core.registry import EngineRegistry
from core.task_runner import QueuedJob, TaskRunner
from utils.env_check import find_winget, install_tool_via_winget
from utils.win_shell import (
    is_context_menu_registered,
    register_context_menu,
    unregister_context_menu,
)


@dataclass
class QueueItemState:
    """Tracks one file row inside the UI queue."""

    item_id: str
    path: Path
    source_ext: str
    target_var: ctk.StringVar
    status_var: ctk.StringVar
    row_frame: ctk.CTkFrame | None = None
    target_menu: ctk.CTkOptionMenu | None = None
    status_label: ctk.CTkLabel | None = None


class _TkDndCTk(ctk.CTk, TkinterDnD.DnDWrapper):
    """CTk root window enhanced with native TkinterDnD2 file drop support."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        try:
            self.TkdndVersion = TkinterDnD._require(self)
            self._dnd_enabled = True
        except Exception:  # noqa: BLE001
            self._dnd_enabled = False


class LiteConvertWindow(_TkDndCTk):
    """Main desktop application window for LiteConvert."""

    def __init__(
        self,
        registry: EngineRegistry,
        initial_files: list[Path] | None = None,
    ) -> None:
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        super().__init__()

        self._registry = registry
        self._runner = TaskRunner(max_workers=2)
        self._items: dict[str, QueueItemState] = {}
        self._item_order: list[str] = []
        self._running = False
        self._pending_jobs = 0
        self._completed_jobs = 0
        self._failed_jobs = 0
        self._last_output_dir: Path | None = None

        self.title("LiteConvert — 极简全能格式转换")
        self.geometry("900x640")
        self.minsize(780, 540)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_layout()
        self._refresh_engine_pills()
        self._refresh_context_menu_btn()

        if self._dnd_enabled:
            try:
                self.drop_target_register(DND_FILES)
                self.dnd_bind("<<Drop>>", self._on_drop_files)
            except Exception:  # noqa: BLE001
                pass

        if initial_files:
            self.add_files(initial_files)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # 1. Header bar
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        header.grid_columnconfigure(1, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_box,
            text="LiteConvert",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).pack(side="left")
        ctk.CTkLabel(
            title_box,
            text="  纯本地 · 零浏览器内核 · MIT 开源",
            font=ctk.CTkFont(size=12),
            text_color=("gray45", "gray65"),
        ).pack(side="left", pady=(4, 0))

        actions_box = ctk.CTkFrame(header, fg_color="transparent")
        actions_box.grid(row=0, column=1, sticky="e")

        self._ctx_btn = ctk.CTkButton(
            actions_box,
            text="添加右键菜单",
            width=116,
            height=28,
            font=ctk.CTkFont(size=12),
            fg_color=("gray82", "gray28"),
            text_color=("gray15", "gray90"),
            hover_color=("gray72", "gray36"),
            command=self._toggle_context_menu,
        )
        self._ctx_btn.pack(side="right", padx=(8, 0))

        self._refresh_btn = ctk.CTkButton(
            actions_box,
            text="检测引擎",
            width=82,
            height=28,
            font=ctk.CTkFont(size=12),
            fg_color=("gray82", "gray28"),
            text_color=("gray15", "gray90"),
            hover_color=("gray72", "gray36"),
            command=self._refresh_engine_pills,
        )
        self._refresh_btn.pack(side="right")

        # 2. Engine Status Pill Strip
        self._pills_frame = ctk.CTkFrame(self, corner_radius=10)
        self._pills_frame.grid(row=1, column=0, sticky="ew", padx=18, pady=(2, 8))

        # 3. Main Content: Drop Zone + Queue
        center = ctk.CTkFrame(self, corner_radius=12)
        center.grid(row=2, column=0, sticky="nsew", padx=18, pady=4)
        center.grid_columnconfigure(0, weight=1)
        center.grid_rowconfigure(2, weight=1)

        # Toolbar inside center card
        toolbar = ctk.CTkFrame(center, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        toolbar.grid_columnconfigure(3, weight=1)

        ctk.CTkButton(
            toolbar,
            text="+ 添加文件",
            width=102,
            height=30,
            command=self._pick_files,
        ).grid(row=0, column=0, padx=(0, 6))

        ctk.CTkButton(
            toolbar,
            text="+ 添加文件夹",
            width=112,
            height=30,
            fg_color=("gray80", "gray30"),
            text_color=("gray10", "gray92"),
            hover_color=("gray70", "gray38"),
            command=self._pick_folder,
        ).grid(row=0, column=1, padx=(0, 6))

        ctk.CTkButton(
            toolbar,
            text="清空列表",
            width=82,
            height=30,
            fg_color=("gray80", "gray30"),
            text_color=("gray10", "gray92"),
            hover_color=("gray70", "gray38"),
            command=self._clear_queue,
        ).grid(row=0, column=2)

        # Batch target & combine options on the right
        batch_box = ctk.CTkFrame(toolbar, fg_color="transparent")
        batch_box.grid(row=0, column=3, sticky="e")

        self._combine_var = ctk.BooleanVar(value=False)
        self._combine_chk = ctk.CTkCheckBox(
            batch_box,
            text="合并为单个文件",
            variable=self._combine_var,
            font=ctk.CTkFont(size=12),
            command=self._on_combine_toggled,
        )
        self._combine_chk.pack(side="left", padx=(0, 12))
        self._combine_chk.configure(state="disabled")

        ctk.CTkLabel(
            batch_box,
            text="批量目标：",
            font=ctk.CTkFont(size=12),
        ).pack(side="left")

        self._batch_target_var = ctk.StringVar(value="分别设置")
        self._batch_target_menu = ctk.CTkOptionMenu(
            batch_box,
            variable=self._batch_target_var,
            values=["分别设置"],
            width=110,
            height=28,
            command=self._on_batch_target_selected,
        )
        self._batch_target_menu.pack(side="left")

        # Drop banner
        drop_hint = (
            "把需要转换的文件拖到这里（支持批量图片、PDF、音视频、Office 文档）"
            if self._dnd_enabled
            else "点击上方“添加文件”或“添加文件夹”导入待转换文件"
        )
        self._drop_banner = ctk.CTkLabel(
            center,
            text=drop_hint,
            height=34,
            corner_radius=8,
            fg_color=("gray88", "gray20"),
            text_color=("gray35", "gray72"),
            font=ctk.CTkFont(size=12),
        )
        self._drop_banner.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))

        # Scrollable file list
        self._queue_scroll = ctk.CTkScrollableFrame(center, corner_radius=8)
        self._queue_scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._queue_scroll.grid_columnconfigure(0, weight=1)

        self._empty_label = ctk.CTkLabel(
            self._queue_scroll,
            text="当前列表为空\n支持：PNG/JPG/WebP ↔ PDF · PDF ↔ PNG/DOCX/TXT · MP3 ↔ M4A/WAV · DOCX ↔ PDF",
            font=ctk.CTkFont(size=13),
            text_color=("gray50", "gray60"),
            justify="center",
        )
        self._empty_label.grid(row=0, column=0, pady=64)

        # 4. Bottom Output & Run Bar
        footer = ctk.CTkFrame(self, corner_radius=12)
        footer.grid(row=3, column=0, sticky="ew", padx=18, pady=(6, 14))
        footer.grid_columnconfigure(1, weight=1)

        self._same_dir_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            footer,
            text="输出到原文件目录",
            variable=self._same_dir_var,
            font=ctk.CTkFont(size=12),
            command=self._on_same_dir_toggled,
        ).grid(row=0, column=0, padx=(12, 8), pady=(10, 4), sticky="w")

        self._out_dir_var = ctk.StringVar(value=str(Path.home() / "Desktop"))
        self._out_dir_entry = ctk.CTkEntry(
            footer,
            textvariable=self._out_dir_var,
            height=28,
            state="disabled",
        )
        self._out_dir_entry.grid(row=0, column=1, padx=4, pady=(10, 4), sticky="ew")

        self._browse_out_btn = ctk.CTkButton(
            footer,
            text="浏览...",
            width=72,
            height=28,
            state="disabled",
            fg_color=("gray80", "gray30"),
            text_color=("gray10", "gray92"),
            command=self._pick_output_dir,
        )
        self._browse_out_btn.grid(row=0, column=2, padx=4, pady=(10, 4))

        self._open_out_btn = ctk.CTkButton(
            footer,
            text="打开目录",
            width=82,
            height=28,
            fg_color=("gray80", "gray30"),
            text_color=("gray10", "gray92"),
            command=self._open_output_dir,
        )
        self._open_out_btn.grid(row=0, column=3, padx=(4, 12), pady=(10, 4))

        # Progress & Start button row
        self._status_var = ctk.StringVar(value="就绪")
        ctk.CTkLabel(
            footer,
            textvariable=self._status_var,
            font=ctk.CTkFont(size=12),
            anchor="w",
        ).grid(row=1, column=0, columnspan=2, padx=(12, 8), pady=(4, 10), sticky="ew")

        self._progress = ctk.CTkProgressBar(footer, height=10)
        self._progress.grid(row=1, column=2, padx=6, pady=(4, 10), sticky="ew")
        self._progress.set(0.0)

        self._start_btn = ctk.CTkButton(
            footer,
            text="开始转换",
            width=120,
            height=34,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._start_conversion,
        )
        self._start_btn.grid(row=1, column=3, padx=(4, 12), pady=(4, 10))

    # ------------------------------------------------------------------
    # Engine Status & Optional Install
    # ------------------------------------------------------------------

    def _refresh_engine_pills(self) -> None:
        for child in self._pills_frame.winfo_children():
            child.destroy()

        statuses = self._registry.get_all_statuses()
        ctk.CTkLabel(
            self._pills_frame,
            text="引擎状态：",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="left", padx=(12, 6), pady=8)

        for st in statuses:
            color = ("#15803D", "#166534") if st.available else ("#B45309", "#92400E")
            hover = ("#166534", "#14532D") if st.available else ("#92400E", "#78350F")
            badge_text = f"● {st.name}" if st.available else f"○ {st.name} (未安装)"
            btn = ctk.CTkButton(
                self._pills_frame,
                text=badge_text,
                height=24,
                corner_radius=12,
                font=ctk.CTkFont(size=11),
                fg_color=color,
                hover_color=hover,
                command=lambda s=st: self._on_engine_pill_click(s),
            )
            btn.pack(side="left", padx=4, pady=6)

    def _on_engine_pill_click(self, status: EngineStatus) -> None:
        if status.available:
            detail = status.binary_path or "内置在当前软件中（MIT / Apache-2.0 / BSD 宽松协议）"
            messagebox.showinfo(status.name, f"状态：已就绪\n路径/说明：{detail}")
            return

        if not status.winget_id:
            messagebox.showinfo(status.name, status.install_hint or "请手动安装对应命令行工具。")
            return

        has_winget = find_winget() is not None
        if not has_winget:
            messagebox.showwarning(
                status.name,
                f"{status.install_hint}\n\n未检测到 winget，请手动下载安装后点击“检测引擎”。",
            )
            return

        ok = messagebox.askyesno(
            f"安装 {status.name}",
            f"{status.install_hint}\n\n是否通过 Windows 官方 winget 自动安装 ({status.winget_id})？\n"
            "注：外部命令行工具独立安装在你的系统中，不捆绑进本程序。",
        )
        if not ok:
            return

        tool_key = "ffmpeg" if status.engine_id == "media" else "soffice"
        self._status_var.set(f"正在通过 winget 安装 {status.name}，请稍候...")
        self._start_btn.configure(state="disabled")

        def _install() -> None:
            success, msg = install_tool_via_winget(tool_key)
            self.after(0, lambda: self._on_winget_done(status.name, success, msg))

        threading.Thread(target=_install, daemon=True).start()

    def _on_winget_done(self, name: str, success: bool, msg: str) -> None:
        self._start_btn.configure(state="normal")
        self._refresh_engine_pills()
        self._status_var.set("就绪" if success else f"{name} 安装未完成")
        if success:
            messagebox.showinfo("安装完成", msg)
        else:
            messagebox.showerror("安装失败", msg)

    # ------------------------------------------------------------------
    # Context Menu Toggle
    # ------------------------------------------------------------------

    def _refresh_context_menu_btn(self) -> None:
        registered = is_context_menu_registered()
        self._ctx_btn.configure(
            text="已启用右键菜单" if registered else "添加右键菜单",
        )

    def _toggle_context_menu(self) -> None:
        if is_context_menu_registered():
            ok, msg = unregister_context_menu()
        else:
            ok, msg = register_context_menu()
        self._refresh_context_menu_btn()
        if ok:
            self._status_var.set(msg)
        else:
            messagebox.showwarning("右键菜单", msg)

    # ------------------------------------------------------------------
    # File Queue Management
    # ------------------------------------------------------------------

    def _on_drop_files(self, event: Any) -> None:
        raw = getattr(event, "data", "")
        if not raw:
            return
        paths = [Path(p) for p in self.tk.splitlist(raw)]
        self.add_files(paths)

    def _pick_files(self) -> None:
        chosen = filedialog.askopenfilenames(title="选择要转换的文件")
        if chosen:
            self.add_files([Path(p) for p in chosen])

    def _pick_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择包含待转换文件的文件夹")
        if not folder:
            return
        files = [p for p in Path(folder).iterdir() if p.is_file()]
        if files:
            self.add_files(files)

    def add_files(self, paths: list[Path]) -> None:
        """Add valid files into the conversion queue UI."""
        existing = {item.path.resolve() for item in self._items.values()}
        added = 0
        for raw_path in paths:
            if raw_path.is_dir():
                for child in raw_path.iterdir():
                    if child.is_file():
                        added += self._add_single_file(child, existing)
            elif raw_path.is_file():
                added += self._add_single_file(raw_path, existing)

        if added > 0:
            self._relayout_queue()
            self._update_batch_controls()
            self._status_var.set(f"已载入 {len(self._item_order)} 个文件")

    def _add_single_file(self, path: Path, existing: set[Path]) -> int:
        resolved = path.resolve()
        if resolved in existing:
            return 0
        ext = normalize_ext(path.suffix)
        targets = self._registry.get_supported_targets(ext)
        if not targets:
            return 0

        existing.add(resolved)
        item_id = uuid.uuid4().hex[:10]
        default_target = self._pick_default_target(ext, targets)
        state = QueueItemState(
            item_id=item_id,
            path=path,
            source_ext=ext,
            target_var=ctk.StringVar(value=default_target),
            status_var=ctk.StringVar(value="待转换"),
        )
        self._create_row_widget(state, targets)
        self._items[item_id] = state
        self._item_order.append(item_id)
        return 1

    @staticmethod
    def _pick_default_target(source_ext: str, targets: list[str]) -> str:
        preferred = {
            "png": "pdf",
            "jpg": "png",
            "jpeg": "png",
            "webp": "png",
            "pdf": "docx",
            "mp3": "m4a",
            "m4a": "mp3",
            "wav": "mp3",
            "mp4": "mp3",
            "docx": "pdf",
            "md": "pdf",
        }
        want = preferred.get(source_ext)
        if want and want in targets:
            return want
        return targets[0]

    def _create_row_widget(self, state: QueueItemState, targets: list[str]) -> None:
        row = ctk.CTkFrame(self._queue_scroll, corner_radius=8)
        row.grid_columnconfigure(0, weight=1)

        name_label = ctk.CTkLabel(
            row,
            text=state.path.name,
            anchor="w",
            font=ctk.CTkFont(size=12),
        )
        name_label.grid(row=0, column=0, padx=(10, 6), pady=7, sticky="ew")

        ext_badge = ctk.CTkLabel(
            row,
            text=state.source_ext.upper(),
            width=52,
            corner_radius=6,
            fg_color=("gray82", "gray26"),
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        ext_badge.grid(row=0, column=1, padx=4, pady=7)

        ctk.CTkLabel(row, text="→", width=20).grid(row=0, column=2, padx=2)

        target_menu = ctk.CTkOptionMenu(
            row,
            variable=state.target_var,
            values=[t.upper() for t in targets],
            width=92,
            height=26,
            command=lambda val, s=state: self._on_row_target_changed(s, val),
        )
        state.target_var.set(state.target_var.get().upper())
        target_menu.grid(row=0, column=3, padx=4, pady=7)

        status_label = ctk.CTkLabel(
            row,
            textvariable=state.status_var,
            width=120,
            anchor="e",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
        )
        status_label.grid(row=0, column=4, padx=6, pady=7)

        rm_btn = ctk.CTkButton(
            row,
            text="×",
            width=26,
            height=26,
            fg_color="transparent",
            hover_color=("gray80", "gray30"),
            text_color=("gray40", "gray70"),
            command=lambda iid=state.item_id: self._remove_item(iid),
        )
        rm_btn.grid(row=0, column=5, padx=(2, 8), pady=7)

        state.row_frame = row
        state.target_menu = target_menu
        state.status_label = status_label

    def _on_row_target_changed(self, state: QueueItemState, value: str) -> None:
        state.target_var.set(value.upper())
        self._update_batch_controls()

    def _relayout_queue(self) -> None:
        if not self._item_order:
            self._empty_label.grid(row=0, column=0, pady=64)
            return
        self._empty_label.grid_forget()
        for idx, item_id in enumerate(self._item_order):
            row = self._items[item_id].row_frame
            if row is not None:
                row.grid(row=idx, column=0, sticky="ew", padx=4, pady=3)

    def _remove_item(self, item_id: str) -> None:
        if self._running:
            return
        state = self._items.pop(item_id, None)
        if state and state.row_frame:
            state.row_frame.destroy()
        if item_id in self._item_order:
            self._item_order.remove(item_id)
        self._relayout_queue()
        self._update_batch_controls()

    def _clear_queue(self) -> None:
        if self._running:
            return
        for state in self._items.values():
            if state.row_frame:
                state.row_frame.destroy()
        self._items.clear()
        self._item_order.clear()
        self._progress.set(0.0)
        self._relayout_queue()
        self._update_batch_controls()
        self._status_var.set("已清空")

    def _update_batch_controls(self) -> None:
        if not self._item_order:
            self._batch_target_menu.configure(values=["分别设置"])
            self._batch_target_var.set("分别设置")
            self._combine_var.set(False)
            self._combine_chk.configure(state="disabled")
            return

        exts = [self._items[iid].source_ext for iid in self._item_order]
        common = self._registry.get_common_targets(exts)
        options = ["分别设置"] + [t.upper() for t in common]
        self._batch_target_menu.configure(values=options)
        if self._batch_target_var.get() not in options:
            self._batch_target_var.set("分别设置")

        self._refresh_combine_checkbox(exts)

    def _refresh_combine_checkbox(self, exts: list[str] | None = None) -> None:
        if exts is None:
            exts = [self._items[iid].source_ext for iid in self._item_order]
        if len(exts) < 2:
            self._combine_var.set(False)
            self._combine_chk.configure(state="disabled")
            return

        targets = {normalize_ext(self._items[iid].target_var.get()) for iid in self._item_order}
        if len(targets) == 1:
            only_target = next(iter(targets))
            if self._registry.can_combine(exts, only_target):
                self._combine_chk.configure(state="normal")
                return
        self._combine_var.set(False)
        self._combine_chk.configure(state="disabled")

    def _on_batch_target_selected(self, choice: str) -> None:
        if choice == "分别设置":
            return
        for iid in self._item_order:
            self._items[iid].target_var.set(choice.upper())
        self._refresh_combine_checkbox()

    def _on_combine_toggled(self) -> None:
        if self._combine_var.get():
            self._status_var.set("已开启合并模式：多文件将输出为单个目标文件")

    # ------------------------------------------------------------------
    # Output Directory & Conversion Execution
    # ------------------------------------------------------------------

    def _on_same_dir_toggled(self) -> None:
        state = "disabled" if self._same_dir_var.get() else "normal"
        self._out_dir_entry.configure(state=state)
        self._browse_out_btn.configure(state=state)

    def _pick_output_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择输出目录")
        if chosen:
            self._out_dir_var.set(chosen)

    def _open_output_dir(self) -> None:
        target = self._last_output_dir
        if target is None and not self._same_dir_var.get():
            target = Path(self._out_dir_var.get())
        elif target is None and self._item_order:
            target = self._items[self._item_order[0]].path.parent
        if target and target.exists() and os.name == "nt":
            os.startfile(str(target))  # noqa: S606

    def _resolve_output_dir(self, first_input: Path) -> Path:
        if self._same_dir_var.get():
            return first_input.parent
        custom = self._out_dir_var.get().strip()
        return Path(custom) if custom else first_input.parent

    def _start_conversion(self) -> None:
        if self._running or not self._item_order:
            return

        self._running = True
        self._runner.reset_cancel()
        self._start_btn.configure(state="disabled", text="转换中...")
        self._progress.set(0.0)
        self._completed_jobs = 0
        self._failed_jobs = 0

        if self._combine_var.get() and len(self._item_order) >= 2:
            self._start_combine_job()
        else:
            self._start_individual_jobs()

    def _start_combine_job(self) -> None:
        items = [self._items[iid] for iid in self._item_order]
        exts = [item.source_ext for item in items]
        target_ext = normalize_ext(items[0].target_var.get())
        engine = self._registry.find_combine_engine(exts, target_ext)
        if engine is None:
            self._finish_batch(0, len(items), "没有可用的合并引擎")
            return

        out_dir = self._resolve_output_dir(items[0].path)
        self._last_output_dir = out_dir
        for item in items:
            item.status_var.set("合并排队中")
            if item.status_label:
                item.status_label.configure(text_color=("gray40", "gray70"))

        self._pending_jobs = 1
        job = QueuedJob(
            item_id="combine",
            engine=engine,
            task=ConversionTask(
                inputs=[item.path for item in items],
                target_ext=target_ext,
                output_dir=out_dir,
            ),
        )
        self._runner.submit(
            job,
            on_progress=self._handle_combine_progress,
            on_done=self._handle_combine_done,
        )

    def _start_individual_jobs(self) -> None:
        jobs: list[QueuedJob] = []
        for iid in self._item_order:
            item = self._items[iid]
            target_ext = normalize_ext(item.target_var.get())
            engine = self._registry.find_engine(item.source_ext, target_ext)
            if engine is None:
                item.status_var.set("无可用引擎")
                if item.status_label:
                    item.status_label.configure(text_color=("#DC2626", "#F87171"))
                self._failed_jobs += 1
                continue

            out_dir = self._resolve_output_dir(item.path)
            self._last_output_dir = out_dir
            item.status_var.set("排队中...")
            if item.status_label:
                item.status_label.configure(text_color=("gray40", "gray70"))
            jobs.append(
                QueuedJob(
                    item_id=iid,
                    engine=engine,
                    task=ConversionTask(
                        inputs=[item.path],
                        target_ext=target_ext,
                        output_dir=out_dir,
                    ),
                )
            )

        self._pending_jobs = len(jobs)
        if not jobs:
            self._finish_batch(0, self._failed_jobs, "没有可执行的任务")
            return

        for job in jobs:
            self._runner.submit(
                job,
                on_progress=self._handle_item_progress,
                on_done=self._handle_item_done,
            )

    def _handle_combine_progress(self, _item_id: str, pct: float, msg: str) -> None:
        self.after(0, lambda: self._apply_combine_progress(pct, msg))

    def _apply_combine_progress(self, pct: float, msg: str) -> None:
        self._progress.set(max(0.0, min(1.0, pct)))
        self._status_var.set(msg or "正在合并...")

    def _handle_combine_done(self, _item_id: str, result: ConversionResult) -> None:
        self.after(0, lambda: self._apply_combine_done(result))

    def _apply_combine_done(self, result: ConversionResult) -> None:
        for iid in self._item_order:
            item = self._items[iid]
            item.status_var.set("已合并" if result.success else "失败")
            if item.status_label:
                color = ("#15803D", "#4ADE80") if result.success else ("#DC2626", "#F87171")
                item.status_label.configure(text_color=color)
        self._progress.set(1.0 if result.success else 0.0)
        msg = result.message or ("合并完成" if result.success else "合并失败")
        self._finish_batch(1 if result.success else 0, 0 if result.success else 1, msg)

    def _handle_item_progress(self, item_id: str, pct: float, msg: str) -> None:
        self.after(0, lambda: self._apply_item_progress(item_id, pct, msg))

    def _apply_item_progress(self, item_id: str, pct: float, _msg: str) -> None:
        item = self._items.get(item_id)
        if item:
            item.status_var.set(f"{int(pct * 100)}%")

    def _handle_item_done(self, item_id: str, result: ConversionResult) -> None:
        self.after(0, lambda: self._apply_item_done(item_id, result))

    def _apply_item_done(self, item_id: str, result: ConversionResult) -> None:
        item = self._items.get(item_id)
        if item:
            if result.success:
                item.status_var.set("✓ 完成")
                if item.status_label:
                    item.status_label.configure(text_color=("#15803D", "#4ADE80"))
            else:
                item.status_var.set("× 失败")
                if item.status_label:
                    item.status_label.configure(text_color=("#DC2626", "#F87171"))

        if result.success:
            self._completed_jobs += 1
        else:
            self._failed_jobs += 1

        total = max(1, self._pending_jobs)
        done_count = self._completed_jobs + self._failed_jobs
        self._progress.set(min(1.0, done_count / total))

        if done_count >= self._pending_jobs:
            summary = f"完成：成功 {self._completed_jobs} 项"
            if self._failed_jobs:
                summary += f"，失败 {self._failed_jobs} 项"
            self._finish_batch(self._completed_jobs, self._failed_jobs, summary)
            if not result.success and result.message:
                messagebox.showwarning("部分任务失败", result.message)

    def _finish_batch(self, _ok: int, _fail: int, summary: str) -> None:
        self._running = False
        self._start_btn.configure(state="normal", text="开始转换")
        self._status_var.set(summary)

    def _on_close(self) -> None:
        self._runner.shutdown()
        self.destroy()
