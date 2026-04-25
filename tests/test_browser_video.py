"""Verify that BrowserSession records a session.webm during a real run.

Run:
    python -m pytest tests/test_browser_video.py -v
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from backend.browser.session import BrowserSession


_TEST_HTML = textwrap.dedent("""\
    <!DOCTYPE html>
    <html><body>
    <h1 id="t">video test</h1>
    <button id="b" onclick="document.getElementById('t').textContent='clicked'">click</button>
    </body></html>
""")


def _scenario(html_path: Path) -> dict:
    return {
        "id": "video_test",
        "software": "test",
        "title": "Video recording test",
        "url": f"file://{html_path}",
        "auth_file": "",
        "setup_steps": [],
        "fix_description": "",
    }


@pytest.fixture()
def html_file(tmp_path: Path) -> Path:
    p = tmp_path / "video.html"
    p.write_text(_TEST_HTML)
    return p


@pytest.fixture()
def artifacts_dir(tmp_path: Path) -> Path:
    d = tmp_path / "artifacts"
    d.mkdir()
    return d


@pytest.mark.asyncio
async def test_session_records_webm(html_file: Path, artifacts_dir: Path):
    """Default behaviour: a session.webm appears in artifacts after close()."""
    async with BrowserSession("video-test", _scenario(html_file), artifacts_dir) as session:
        await session.page.locator("#b").click()

    webm = artifacts_dir / "session.webm"
    assert webm.exists(), f"expected {webm} to exist"
    assert webm.stat().st_size > 0
    assert session.video_path == webm

    # Only one .webm should be left (we clean up the temp original)
    webms = list(artifacts_dir.glob("*.webm"))
    assert len(webms) == 1, f"expected 1 .webm, found {webms}"


@pytest.mark.asyncio
async def test_session_skips_recording_when_disabled(html_file: Path, artifacts_dir: Path):
    """record_video=False produces no .webm and no video_path."""
    async with BrowserSession(
        "video-off", _scenario(html_file), artifacts_dir, record_video=False,
    ) as session:
        await session.page.locator("#b").click()

    assert session.video_path is None
    assert list(artifacts_dir.glob("*.webm")) == []
