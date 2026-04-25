"""Render the fix into a GIF (and MP4) for the user.

Two render paths, in order of preference:

1. **Video path** — if ``session.webm`` (Playwright's continuous recording of
   the whole fix session) exists *and* ffmpeg is on PATH, convert that video
   into a smooth GIF + MP4 using ffmpeg's two-pass palette pipeline. This
   produces video-quality, motion-rich output.

2. **Frame-stitch fallback** — collect numbered ``fix_step_*.png`` /
   ``fix_done.png`` screenshots and stitch them into a slideshow GIF. Used
   when no video was recorded (e.g. tests, headless mode where recording
   was disabled, or ffmpeg is missing).

Outputs in the artifacts directory:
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


# ---------------------------------------------------------------------------
# Frame-stitch path (legacy; used as fallback)
# ---------------------------------------------------------------------------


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
    """Create an animated GIF from PNG frames. Returns total duration in seconds."""
    imgs: list[Image.Image] = []
    for p in frames:
        im = Image.open(p).convert("RGBA")
        im = _resize(im, max_width)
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
    """Create an MP4 from frame PNGs via ffmpeg. Returns None if ffmpeg is missing."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("ffmpeg not found on PATH — skipping MP4 render")
        return None

    fps = 1000 / frame_ms
    tmp_dir = out_path.parent / "_mp4_frames"
    tmp_dir.mkdir(exist_ok=True)

    try:
        for i, p in enumerate(frames):
            im = Image.open(p).convert("RGB")
            im = _resize(im, max_width)
            w, h = im.size
            if w % 2:
                w -= 1
            if h % 2:
                h -= 1
            if (w, h) != im.size:
                im = im.crop((0, 0, w, h))
            im.save(tmp_dir / f"frame_{i:04d}.png")
            im.close()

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


# ---------------------------------------------------------------------------
# Video path (preferred; uses Playwright's continuous .webm recording)
# ---------------------------------------------------------------------------


# Target frames per second for the rendered GIF / MP4. We don't need 30+ fps
# for a UI walkthrough — 15 fps keeps the output smooth while keeping file
# size reasonable.
_VIDEO_FPS = 15


def _ffprobe_duration(ffmpeg_bin: str, video_path: Path) -> float | None:
    """Best-effort: read the video's duration in seconds. Returns None on failure."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
    except Exception:  # noqa: BLE001
        return None
    return None


def _video_to_gif(
    ffmpeg_bin: str,
    video_path: Path,
    out_gif: Path,
    *,
    max_width: int,
    fps: int,
) -> bool:
    """Two-pass palettegen → paletteuse pipeline for high-quality GIF."""
    palette = out_gif.parent / "_palette.png"
    try:
        # Pass 1: build an optimized palette from the video
        gen_cmd = [
            ffmpeg_bin, "-y",
            "-i", str(video_path),
            "-vf", f"fps={fps},scale='min({max_width},iw)':-1:flags=lanczos,palettegen=stats_mode=diff",
            str(palette),
        ]
        r = subprocess.run(gen_cmd, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            logger.error("ffmpeg palettegen failed: %s", (r.stderr or "")[-500:])
            return False

        # Pass 2: render the GIF using that palette
        use_cmd = [
            ffmpeg_bin, "-y",
            "-i", str(video_path),
            "-i", str(palette),
            "-lavfi",
            f"fps={fps},scale='min({max_width},iw)':-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5",
            str(out_gif),
        ]
        r = subprocess.run(use_cmd, capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            logger.error("ffmpeg paletteuse failed: %s", (r.stderr or "")[-500:])
            return False
        return True
    finally:
        palette.unlink(missing_ok=True)


def _video_to_mp4(
    ffmpeg_bin: str,
    video_path: Path,
    out_mp4: Path,
    *,
    max_width: int,
) -> bool:
    """Re-encode the .webm into a web-friendly H.264 MP4 (yuv420p, even dims)."""
    cmd = [
        ffmpeg_bin, "-y",
        "-i", str(video_path),
        "-vf", f"scale='min({max_width},iw)':-2:flags=lanczos",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "fast",
        "-crf", "23",
        "-movflags", "+faststart",
        "-an",
        str(out_mp4),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        logger.error("ffmpeg mp4 encode failed: %s", (r.stderr or "")[-500:])
        return False
    return True


def _render_from_video(
    video_path: Path,
    artifacts_dir: Path,
    *,
    max_width: int,
    want_mp4: bool,
) -> RenderResult | None:
    """Convert ``session.webm`` into fix.gif (+ optional fix.mp4)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("ffmpeg not on PATH — cannot use video render path")
        return None

    if not video_path.exists() or video_path.stat().st_size == 0:
        logger.warning("video missing or empty: %s", video_path)
        return None

    gif_path = artifacts_dir / "fix.gif"
    mp4_path = artifacts_dir / "fix.mp4"

    if not _video_to_gif(ffmpeg, video_path, gif_path, max_width=max_width, fps=_VIDEO_FPS):
        return None

    mp4_result: Path | None = None
    if want_mp4:
        if _video_to_mp4(ffmpeg, video_path, mp4_path, max_width=max_width):
            mp4_result = mp4_path

    duration = _ffprobe_duration(ffmpeg, video_path) or 0.0
    # Approximate frame count for the metadata field
    frame_count = max(1, int(duration * _VIDEO_FPS))

    logger.info(
        "video rendered: %s (gif=%s mp4=%s duration=%.1fs)",
        video_path.name, gif_path.exists(), mp4_result is not None, duration,
    )

    return RenderResult(
        gif_path=gif_path,
        mp4_path=mp4_result,
        frame_count=frame_count,
        duration_sec=duration,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def render(artifacts_dir: Path, job_id: str) -> RenderResult | None:
    """Render the fix output. Prefer the video path; fall back to frame stitching.

    Runs blocking I/O in a thread so the event loop stays free.
    Returns None if there is nothing renderable.
    """
    import asyncio

    loop = asyncio.get_running_loop()

    # --- Preferred path: continuous video recording ---
    video_path = artifacts_dir / "session.webm"
    if video_path.exists() and shutil.which("ffmpeg"):
        result = await loop.run_in_executor(
            None,
            lambda: _render_from_video(
                video_path,
                artifacts_dir,
                max_width=GIF_MAX_WIDTH,
                want_mp4=RENDER_MP4,
            ),
        )
        if result is not None:
            return result
        logger.warning("[%s] video render failed; falling back to frame stitching", job_id)

    # --- Fallback: stitch numbered PNG screenshots ---
    frames = _collect_frames(artifacts_dir)
    if len(frames) < 2:
        logger.warning("[%s] only %d frame(s) found — nothing to render", job_id, len(frames))
        return None

    gif_path = artifacts_dir / "fix.gif"
    mp4_path = artifacts_dir / "fix.mp4"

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
