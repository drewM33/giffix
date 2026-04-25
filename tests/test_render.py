"""Day 4 tests — verifies GIF/MP4 rendering from fix-step screenshots.

Run:
    python -m pytest tests/test_render.py -v
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from backend.render.gif import RenderResult, _collect_frames, _render_gif, render


def _create_frame(path: Path, width: int = 200, height: int = 150, color: str = "red") -> Path:
    img = Image.new("RGB", (width, height), color)
    img.save(path)
    img.close()
    return path


@pytest.fixture()
def artifacts_dir(tmp_path: Path) -> Path:
    d = tmp_path / "artifacts"
    d.mkdir()
    return d


# ---------------------------------------------------------------------------
# _collect_frames
# ---------------------------------------------------------------------------

def test_collect_frames_ordered(artifacts_dir: Path):
    _create_frame(artifacts_dir / "fix_step_003.png", color="blue")
    _create_frame(artifacts_dir / "fix_step_001.png", color="red")
    _create_frame(artifacts_dir / "fix_step_002.png", color="green")
    _create_frame(artifacts_dir / "fix_done.png", color="white")
    # unrelated file should be ignored
    _create_frame(artifacts_dir / "screenshot.png", color="gray")

    frames = _collect_frames(artifacts_dir)

    assert len(frames) == 4
    assert frames[0].name == "fix_step_001.png"
    assert frames[1].name == "fix_step_002.png"
    assert frames[2].name == "fix_step_003.png"
    assert frames[3].name == "fix_done.png"


def test_collect_frames_no_done(artifacts_dir: Path):
    _create_frame(artifacts_dir / "fix_step_001.png")
    _create_frame(artifacts_dir / "fix_step_002.png")

    frames = _collect_frames(artifacts_dir)

    assert len(frames) == 2
    assert all(f.name.startswith("fix_step_") for f in frames)


def test_collect_frames_empty(artifacts_dir: Path):
    frames = _collect_frames(artifacts_dir)
    assert frames == []


# ---------------------------------------------------------------------------
# _render_gif
# ---------------------------------------------------------------------------

def test_render_gif_creates_valid_gif(artifacts_dir: Path):
    colors = ["red", "green", "blue", "white"]
    for i, c in enumerate(colors, 1):
        _create_frame(artifacts_dir / f"fix_step_{i:03d}.png", color=c)

    frames = _collect_frames(artifacts_dir)
    out = artifacts_dir / "fix.gif"

    duration = _render_gif(
        frames, out,
        frame_ms=500, last_frame_ms=1500, max_width=960,
    )

    assert out.exists()
    assert out.stat().st_size > 0

    # 3 × 500ms + 1 × 1500ms = 3000ms = 3.0s
    assert duration == pytest.approx(3.0)

    gif = Image.open(out)
    assert gif.is_animated
    assert gif.n_frames == 4
    gif.close()


def test_render_gif_resizes_large_frames(artifacts_dir: Path):
    _create_frame(artifacts_dir / "fix_step_001.png", width=1920, height=1080)
    _create_frame(artifacts_dir / "fix_step_002.png", width=1920, height=1080)

    frames = _collect_frames(artifacts_dir)
    out = artifacts_dir / "fix.gif"

    _render_gif(frames, out, frame_ms=500, last_frame_ms=1000, max_width=960)

    gif = Image.open(out)
    assert gif.width == 960
    assert gif.height == 540
    gif.close()


def test_render_gif_preserves_small_frames(artifacts_dir: Path):
    _create_frame(artifacts_dir / "fix_step_001.png", width=640, height=480)
    _create_frame(artifacts_dir / "fix_step_002.png", width=640, height=480)

    frames = _collect_frames(artifacts_dir)
    out = artifacts_dir / "fix.gif"

    _render_gif(frames, out, frame_ms=500, last_frame_ms=1000, max_width=960)

    gif = Image.open(out)
    assert gif.width == 640
    assert gif.height == 480
    gif.close()


# ---------------------------------------------------------------------------
# render (async entry point)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_render_full_pipeline(artifacts_dir: Path):
    for i in range(1, 4):
        _create_frame(artifacts_dir / f"fix_step_{i:03d}.png", color="blue")
    _create_frame(artifacts_dir / "fix_done.png", color="green")

    with patch("backend.render.gif.RENDER_MP4", False):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert isinstance(result, RenderResult)
    assert result.gif_path.exists()
    assert result.mp4_path is None
    assert result.frame_count == 4
    assert result.duration_sec > 0


@pytest.mark.asyncio
async def test_render_skips_with_fewer_than_2_frames(artifacts_dir: Path):
    _create_frame(artifacts_dir / "fix_step_001.png")

    result = await render(artifacts_dir, "test-job")

    assert result is None
    assert not (artifacts_dir / "fix.gif").exists()


@pytest.mark.asyncio
async def test_render_skips_with_zero_frames(artifacts_dir: Path):
    result = await render(artifacts_dir, "test-job")
    assert result is None


@pytest.mark.asyncio
async def test_render_mp4_when_ffmpeg_available(artifacts_dir: Path):
    """MP4 is produced when ffmpeg is on PATH."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    for i in range(1, 4):
        _create_frame(artifacts_dir / f"fix_step_{i:03d}.png", width=200, height=150, color="red")
    _create_frame(artifacts_dir / "fix_done.png", width=200, height=150, color="green")

    with patch("backend.render.gif.RENDER_MP4", True):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert result.mp4_path is not None
    assert result.mp4_path.exists()
    assert result.mp4_path.stat().st_size > 0


@pytest.mark.asyncio
async def test_render_mp4_skipped_when_ffmpeg_missing(artifacts_dir: Path):
    """MP4 is gracefully skipped when ffmpeg is not found."""
    for i in range(1, 3):
        _create_frame(artifacts_dir / f"fix_step_{i:03d}.png")

    with patch("backend.render.gif.RENDER_MP4", True), \
         patch("backend.render.gif.shutil.which", return_value=None):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert result.gif_path.exists()
    assert result.mp4_path is None


# ---------------------------------------------------------------------------
# Video-render path (preferred — requires ffmpeg)
# ---------------------------------------------------------------------------


def _make_test_webm(out_path: Path, *, seconds: int = 1) -> bool:
    """Generate a tiny test .webm using ffmpeg's testsrc filter.

    Returns False if ffmpeg isn't available, so the calling test can skip.
    """
    if not shutil.which("ffmpeg"):
        return False
    cmd = [
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"testsrc=duration={seconds}:size=320x240:rate=15",
        "-c:v", "libvpx", "-b:v", "200k",
        str(out_path),
    ]
    try:
        import subprocess
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0
    except Exception:
        return False


@pytest.mark.asyncio
async def test_render_uses_video_when_webm_present(artifacts_dir: Path):
    """When session.webm exists and ffmpeg is on PATH, the video path is used."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    webm = artifacts_dir / "session.webm"
    if not _make_test_webm(webm, seconds=1):
        pytest.skip("could not generate test webm")

    # Frame screenshots also exist; the video path should win.
    _create_frame(artifacts_dir / "fix_step_001.png", color="red")
    _create_frame(artifacts_dir / "fix_step_002.png", color="green")

    with patch("backend.render.gif.RENDER_MP4", True):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert result.gif_path.exists()
    assert result.gif_path.stat().st_size > 0
    assert result.mp4_path is not None
    assert result.mp4_path.exists()
    assert result.duration_sec > 0
    # Video path produces many frames (15 fps × ~1s); frame stitching would only produce 2.
    assert result.frame_count > 2


@pytest.mark.asyncio
async def test_render_falls_back_when_video_render_fails(artifacts_dir: Path):
    """If session.webm is corrupt/empty, fall back to frame stitching."""
    # Empty webm so video render bails
    (artifacts_dir / "session.webm").write_bytes(b"")
    _create_frame(artifacts_dir / "fix_step_001.png", color="red")
    _create_frame(artifacts_dir / "fix_step_002.png", color="green")

    with patch("backend.render.gif.RENDER_MP4", False):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert result.gif_path.exists()
    # 2 frames came from the stitching fallback
    assert result.frame_count == 2


@pytest.mark.asyncio
async def test_render_falls_back_when_ffmpeg_missing_with_video(artifacts_dir: Path):
    """If session.webm exists but ffmpeg is missing, fall back to frame stitching."""
    (artifacts_dir / "session.webm").write_bytes(b"fake webm")
    _create_frame(artifacts_dir / "fix_step_001.png", color="red")
    _create_frame(artifacts_dir / "fix_step_002.png", color="green")

    with patch("backend.render.gif.shutil.which", return_value=None), \
         patch("backend.render.gif.RENDER_MP4", False):
        result = await render(artifacts_dir, "test-job")

    assert result is not None
    assert result.gif_path.exists()
    assert result.frame_count == 2
