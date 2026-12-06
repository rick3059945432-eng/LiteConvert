# Third-Party Notices

LiteConvert itself is licensed under the **MIT License**.

## Bundled / Direct Python Dependencies (Permissive Licenses)

| Package | License | Purpose |
|---|---|---|
| Python 3.10 Standard Library (`tkinter`, etc.) | PSF License | Native GUI runtime & core utilities |
| `customtkinter` | MIT License | Modern native desktop UI widgets |
| `tkinterdnd2` | MIT License | Native drag-and-drop support |
| `Pillow` | MIT-CMU License | Image conversions & image-to-PDF |
| `pypdfium2` | Apache-2.0 / BSD-3-Clause | PDF rendering (PDFium binding) |
| `pypdf` | BSD-3-Clause | PDF merge & text extraction |
| `python-docx` | MIT License | DOCX generation |

Build-time packaging uses `PyInstaller` (GPL-2.0 with bootloader exception explicitly permitting non-GPL distribution of packaged executables).

## Optional External CLI Tools (Not Bundled)

LiteConvert does **not** bundle or redistribute the following external tools. When installed separately by the user on their system, LiteConvert invokes them solely as external command-line subprocesses:

- **FFmpeg** (`ffmpeg`) — audio/video conversions
- **LibreOffice** (`soffice`) — Office document (`DOCX`/`PPTX`/`XLSX`/`ODT`) conversions
- **Pandoc** (`pandoc`) — Markdown/HTML/LaTeX document conversions
