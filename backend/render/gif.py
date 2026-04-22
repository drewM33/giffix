"""Stitch numbered fix-step PNGs into an animated GIF (and optionally MP4).

Expected inputs in the artifacts directory:
    fix_step_001.png, fix_step_002.png, …, fix_done.png

Output files written to the same directory:
    fix.gif              — animated GIF
    fix.mp4              — H.264 MP4 (only when ffmpeg is available)
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from backend.config import (
    GIF_FRAME_DURATION_MS,
    GIF_LAST_FRAME_HOLD_MS,
    GIF_MAX_WIDTH,
    RENDER_MP4,
)

logger = logging.getLogger(__name__)


@dataclass
class RenderResult:
    gif_path: Path
    mp4_path: Path | None
    frame_count: int
    duration_sec: float


def _collect_frames(artifacts_dir: Path) -> list[Path]:
    """Return fix-step PNGs in pipeline order, ending with fix_done if present."""
    numbered = sorted(artifacts_dir.glob("fix_step_*.png"))
    done = artifacts_dir / "fix_done.png"
    if done.exists():
        numbered.append(done)
    return numbered


def _resize(img: Image.Image, max_width: int) -> Image.Image:
    if img.width <= max_width:
        return img
    ratio = max_width / img.width
    new_h = int(img.height * ratio)
    return img.resize((max_width, new_h), Image.LANCZOS)


def _render_gif(
    frames: list[Path],
    out_path: Path,
    *,
    frame_ms: int,
    last_frame_ms: int,
    max_width: int,
) -> float:
    """Create an animated GIF. Returns total duration in seconds."""
    imgs: list[Image.Image] = []
    for p in frames:
        im = Image.open(p).convert("RGBA")
        im = _resize(im, max_width)
        # GIF doesn't support full alpha — composite onto white
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.paste(im, mask=im)
        imgs.append(bg.convert("RGB"))

    durations = [frame_ms] * len(imgs)
    durations[-1] = last_frame_ms

    imgs[0].save(
        out_path,
        save_all=True,
        append_images=imgs[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )

    total_ms = sum(durations)
    logger.info("GIF saved: %s (%d frames, %.1fs)", out_path, len(imgs), total_ms / 1000)
    for im in imgs:
        im.close()
    return total_ms / 1000


def _render_mp4(
    frames: list[Path],
    out_path: Path,
    *,
    frame_ms: int,
    last_frame_ms: int,
    max_width: int,
) -> Path | None:
    """Create an MP4 from the same frames via ffmpeg. Returns None if ffmpeg is missing."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("ffmpeg not found on PATH — skipping MP4 render")
        return None

    fps = 1000 / frame_ms
    tmp_dir = out_path.parent / "_mp4_frames"
    tmp_dir.mkdir(exist_ok=True)

    try:
        # Write resized frames as sequentially-numbered PNGs for ffmpeg
        for i, p in enumerate(frames):
            im = Image.open(p).convert("RGB")
            im = _resize(im, max_width)
            # ffmpeg needs even dimensions for H.264
            w, h = im.size
            if w % 2:
                w -= 1
            if h % 2:
                h -= 1
            if (w, h) != im.size:
                im = im.crop((0, 0, w, h))
            im.save(tmp_dir / f"frame_{i:04d}.png")
            im.close()

        # Duplicate the last frame to hold it longer
        extra_frames = max(1, round(last_frame_ms / frame_ms)) - 1
        last_idx = len(frames) - 1
        for j in range(1, extra_frames + 1):
            src = tmp_dir / f"frame_{last_idx:04d}.png"
            dst = tmp_dir / f"frame_{last_idx + j:04d}.png"
            shutil.copy2(src, dst)

        cmd = [
            ffmpeg, "-y",
            "-framerate", str(fps),
            "-i", str(tmp_dir / "frame_%04d.png"),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-preset", "fast",
            "-crf", "23",
            str(out_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            logger.error("ffmpeg failed: %s", result.stderr[-500:] if result.stderr else "(no stderr)")
            return None

        logger.info("MP4 saved: %s", out_path)
        return out_path

    except Exception:
        logger.exception("MP4 render failed")
        return None

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def render(artifacts_dir: Path, job_id: str) -> RenderResult | None:
    """Main entry point — collect frames, produce GIF (+ optional MP4).

    Returns None if there are fewer than 2 frames (nothing to animate).
    Runs blocking I/O in a thread so the event loop stays free.
    """
    import asyncio

    frames = _collect_frames(artifacts_dir)
    if len(frames) < 2:
        logger.warning("[%s] only %d frame(s) found — skipping render", job_id, len(frames))
        return None

    gif_path = artifacts_dir / "fix.gif"
    mp4_path = artifacts_dir / "fix.mp4"

    loop = asyncio.get_running_loop()

    duration_sec = await loop.run_in_executor(
        None,
        lambda: _render_gif(
            frames, gif_path,
            frame_ms=GIF_FRAME_DURATION_MS,
            last_frame_ms=GIF_LAST_FRAME_HOLD_MS,
            max_width=GIF_MAX_WIDTH,
        ),
    )

    mp4_result: Path | None = None
    if RENDER_MP4:
        mp4_result = await loop.run_in_executor(
            None,
            lambda: _render_mp4(
                frames, mp4_path,
                frame_ms=GIF_FRAME_DURATION_MS,
                last_frame_ms=GIF_LAST_FRAME_HOLD_MS,
                max_width=GIF_MAX_WIDTH,
            ),
        )

    return RenderResult(
        gif_path=gif_path,
        mp4_path=mp4_result,
        frame_count=len(frames),
        duration_sec=duration_sec,
    )
