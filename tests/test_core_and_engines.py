"""Unit and integration tests for LiteConvert core and conversion engines."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw
from pypdf import PdfReader

from core.engine_base import ConversionTask, normalize_ext, unique_output_path
from core.registry import EngineRegistry
from engines.image_engine import ImageEngine
from engines.media_engine import MediaEngine
from engines.office_engine import OfficeEngine
from engines.pdf_engine import PdfEngine
from utils.env_check import TOOL_SPECS, find_tool, get_hidden_creationflags


def _make_sample_image(path: Path, color: tuple[int, int, int, int], size: tuple[int, int] = (64, 64)) -> Path:
    img = Image.new("RGBA", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 8, size[0] - 8, size[1] - 8], fill=(255, 255, 255, 255))
    img.save(path)
    return path


def test_normalize_and_unique_output_path(tmp_path: Path) -> None:
    assert normalize_ext(".PNG") == "png"
    assert normalize_ext("jpg") == "jpg"

    first = unique_output_path(tmp_path, "sample", ".png")
    assert first == tmp_path / "sample.png"
    first.write_bytes(b"1")

    second = unique_output_path(tmp_path, "sample", "png")
    assert second == tmp_path / "sample_1.png"


def test_env_check_basics(tmp_path: Path) -> None:
    assert "ffmpeg" in TOOL_SPECS
    assert "soffice" in TOOL_SPECS
    assert "pandoc" in TOOL_SPECS
    fake_exe = tmp_path / "ffmpeg.exe"
    fake_exe.write_bytes(b"stub")
    assert find_tool("ffmpeg", extra_path=str(fake_exe)) == str(fake_exe)
    assert find_tool("unknown_tool") is None
    assert isinstance(get_hidden_creationflags(), int)


def test_image_engine_conversions_and_combine(tmp_path: Path) -> None:
    engine = ImageEngine()
    assert engine.status().available is True
    assert "pdf" in engine.supported_targets("png")
    assert "png" not in engine.supported_targets("png")
    assert engine.supports_batch_combine(["png", "jpg"], "pdf") is True
    assert engine.supports_batch_combine(["png"], "pdf") is False

    png_path = _make_sample_image(tmp_path / "alpha.png", (30, 120, 220, 180))
    out_dir = tmp_path / "out"

    for ext in ("jpg", "webp", "ico", "bmp", "pdf"):
        res = engine.convert(ConversionTask(inputs=[png_path], target_ext=ext, output_dir=out_dir))
        assert res.success, res.message
        assert len(res.outputs) == 1
        assert res.outputs[0].exists()
        assert res.outputs[0].suffix.lower() == f".{ext}"

    # Multi-image combine into 1 PDF
    second_img = _make_sample_image(tmp_path / "beta.png", (200, 60, 40, 255))
    combine_res = engine.convert(
        ConversionTask(
            inputs=[png_path, second_img],
            target_ext="pdf",
            output_dir=out_dir,
            output_name="combined_images",
        )
    )
    assert combine_res.success, combine_res.message
    assert len(combine_res.outputs) == 1
    reader = PdfReader(str(combine_res.outputs[0]))
    assert len(reader.pages) == 2


def test_pdf_engine_render_merge_and_docx_fallback(tmp_path: Path) -> None:
    img_engine = ImageEngine()
    pdf_engine = PdfEngine()
    assert pdf_engine.status().available is True
    assert pdf_engine.supports_batch_combine(["pdf", "pdf"], "pdf") is True

    img1 = _make_sample_image(tmp_path / "p1.png", (10, 90, 180, 255))
    img2 = _make_sample_image(tmp_path / "p2.png", (180, 90, 10, 255))

    pdf1_res = img_engine.convert(ConversionTask(inputs=[img1], target_ext="pdf", output_dir=tmp_path))
    pdf2_res = img_engine.convert(ConversionTask(inputs=[img2], target_ext="pdf", output_dir=tmp_path))
    assert pdf1_res.success and pdf2_res.success

    pdf1 = pdf1_res.outputs[0]
    pdf2 = pdf2_res.outputs[0]

    # Merge 2 PDFs
    merged_res = pdf_engine.convert(
        ConversionTask(
            inputs=[pdf1, pdf2],
            target_ext="pdf",
            output_dir=tmp_path / "merged",
            output_name="merged_doc",
        )
    )
    assert merged_res.success, merged_res.message
    merged_pdf = merged_res.outputs[0]
    assert len(PdfReader(str(merged_pdf)).pages) == 2

    # Render 2-page PDF -> PNG
    render_res = pdf_engine.convert(
        ConversionTask(inputs=[merged_pdf], target_ext="png", output_dir=tmp_path / "renders")
    )
    assert render_res.success, render_res.message
    assert len(render_res.outputs) == 2
    assert all(p.exists() and p.suffix == ".png" for p in render_res.outputs)

    # Image-only PDF -> DOCX fallback (should produce valid non-empty docx)
    docx_res = pdf_engine.convert(
        ConversionTask(inputs=[merged_pdf], target_ext="docx", output_dir=tmp_path / "docx_out")
    )
    assert docx_res.success, docx_res.message
    assert docx_res.outputs[0].exists()
    assert docx_res.outputs[0].stat().st_size > 1000

    # PDF -> TXT
    txt_res = pdf_engine.convert(
        ConversionTask(inputs=[merged_pdf], target_ext="txt", output_dir=tmp_path / "txt_out")
    )
    assert txt_res.success, txt_res.message
    assert txt_res.outputs[0].exists()


def test_registry_routing_and_external_engines_mocked(tmp_path: Path) -> None:
    registry = EngineRegistry([ImageEngine(), PdfEngine(), MediaEngine(), OfficeEngine()])
    assert "pdf" in registry.get_supported_targets("png")
    assert "m4a" in registry.get_supported_targets("mp3")
    assert "pdf" in registry.get_supported_targets("docx")
    assert registry.can_combine(["png", "jpg"], "pdf") is True
    assert registry.can_combine(["pdf", "pdf"], "pdf") is True

    # Verify MediaEngine cleanly invokes ffmpeg via subprocess when mocked
    src_mp3 = tmp_path / "song.mp3"
    src_mp3.write_bytes(b"fake-mp3")
    out_dir = tmp_path / "media_out"

    def fake_ffmpeg_run(cmd, **_kwargs):
        Path(cmd[-1]).write_bytes(b"fake-m4a")
        return MagicMock(returncode=0, stdout="", stderr="")

    with patch("engines.media_engine.find_tool", return_value="C:\\ffmpeg\\bin\\ffmpeg.exe"), \
         patch("engines.media_engine.subprocess.run", side_effect=fake_ffmpeg_run) as run_mock:
        res = MediaEngine().convert(ConversionTask(inputs=[src_mp3], target_ext="m4a", output_dir=out_dir))
        assert res.success, res.message
        assert res.outputs[0].suffix == ".m4a"
        assert res.outputs[0].exists()
        assert run_mock.called

    # Verify missing ffmpeg gives clean failure
    with patch("engines.media_engine.find_tool", return_value=None):
        res_missing = MediaEngine().convert(ConversionTask(inputs=[src_mp3], target_ext="m4a", output_dir=out_dir))
        assert res_missing.success is False
        assert "FFmpeg" in res_missing.message or "ffmpeg" in res_missing.message.lower()
