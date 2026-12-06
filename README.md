# LiteConvert

极简、纯本地、MIT 开源的 Windows 桌面全能文件后缀转换器——拥有独立原生图形界面，**不依赖 Edge / Chromium / WebView**，打包单文件 `.exe` 仅约 26 MB。

## 为什么做 LiteConvert？

市面上的全能转换器大多依赖在线上传、浏览器套壳或体积庞大的 GPL 全家桶。LiteConvert 采用**极简原生桌面架构 + 纯宽松协议内核 + 外部命令行松耦合调度**：

- **原生窗口，拒绝浏览器套壳**：基于 `CustomTkinter` + `tkinterdnd2`，支持批量拖放文件与 Windows 资源管理器右键菜单集成（写入 `HKCU`，无需管理员权限）。
- **零传染版权风险**：主程序与全部直接内嵌依赖严格选用 **MIT / BSD / Apache-2.0 / PSF** 协议（见 [`LICENSE`](LICENSE) 与 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)）。
- **开箱即用 + 按需扩展**：图片与常见 PDF 能力内置即可运行；音视频和复杂 Office 文档通过子进程调用本机工具，缺哪个可在界面顶部点击状态灯通过 `winget` 一键安装。

---

## 支持格式一览

| 引擎 | 驱动方式 | 支持输入 | 可转目标格式 |
|---|---|---|---|
| **图片引擎** | 内置 (`Pillow`, MIT-CMU) | `PNG`, `JPG/JPEG`, `WebP`, `BMP`, `ICO`, `TIFF`, `GIF` | 图片互转、多尺寸 `ICO`、单图/多图合并为 `PDF` |
| **PDF 引擎** | 内置 (`pypdfium2` + `pypdf` + `python-docx`) | `PDF` | `PNG`, `JPG`, `WebP`, `TXT`, `DOCX`（无文字层时自动嵌入页面图像）, 多 PDF 合并 |
| **音视频引擎** | 外部 CLI (`FFmpeg`) | `MP3`, `M4A`, `WAV`, `FLAC`, `OGG`, `AAC`, `OPUS`, `WMA`, `MP4`, `MKV`, `MOV`, `AVI`, `WebM`, `FLV` | 音频互转、视频互转、视频提取音频、视频转 `GIF` |
| **文档引擎** | 外部 CLI (`LibreOffice` / `Pandoc`) | `DOCX`, `DOC`, `PPTX`, `XLSX`, `ODT`, `RTF`, `MD`, `HTML`, `RST`, `TEX`, `TXT` | `PDF`, `DOCX`, `TXT`, `HTML`, `MD`, `ODT`, `CSV` |

---

## 快速开始

### 方式 1：直接运行根目录 `.exe`
克隆或下载本仓库后，直接双击根目录的 `LiteConvert.exe`（或从 GitHub Releases 下载）即可运行。

### 方式 2：从源码运行与打包

```powershell
git clone https://github.com/rick3059945432-eng/LiteConvert.git
cd LiteConvert

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# 启动图形界面
.\.venv\Scripts\python.exe app.py

# 运行测试
.\.venv\Scripts\python.exe -m pytest -v

# 打包单文件 LiteConvert.exe（直接输出到项目根目录）
.\build.ps1 -Clean
```

---

## 目录结构

```text
LiteConvert/
├── LiteConvert.exe            # 开箱即用的独立桌面程序
├── app.py                     # 程序入口
├── core/
│   ├── engine_base.py         # 引擎基类、任务与结果契约
│   ├── registry.py            # 格式路由与多引擎注册表
│   └── task_runner.py         # 后台线程池任务调度
├── engines/
│   ├── image_engine.py        # 图片互转与多图合 PDF
│   ├── pdf_engine.py          # PDF 渲染/合并/TXT/DOCX
│   ├── media_engine.py        # FFmpeg 音视频调度
│   └── office_engine.py       # LibreOffice / Pandoc 文档调度
├── ui/
│   └── main_window.py         # 原生拖放桌面窗口
├── utils/
│   ├── env_check.py           # 外部工具检测与 winget 安装
│   └── win_shell.py           # Windows 右键菜单注册 (HKCU)
├── tests/
│   └── test_core_and_engines.py
├── build.ps1                  # PyInstaller 打包脚本
├── LICENSE                    # MIT License
└── THIRD_PARTY_NOTICES.md     # 第三方许可声明
```

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。外部可选命令行工具（`FFmpeg`、`LibreOffice`、`Pandoc`）不由本仓库捆绑分发，均由用户在本地独立安装并在运行时作为外部子进程调用。
