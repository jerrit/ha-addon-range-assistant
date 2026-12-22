"""Runs the Range Mode offline-queue unit tests (tests/js) when Node is installed."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_offline_queue_unit_tests():
    result = subprocess.run(
        ["node", "--test", str(ROOT / "js" / "offline.test.js")], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "fail 0" in result.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_plan_tick_queue_unit_tests():
    result = subprocess.run(
        ["node", "--test", str(ROOT / "js" / "planqueue.test.js")], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "fail 0" in result.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_shot_timer_unit_tests():
    result = subprocess.run(
        ["node", "--test", str(ROOT / "js" / "shottimer.test.js")], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "fail 0" in result.stdout


def test_offline_script_is_loaded_before_the_app():
    html = (ROOT.parent / "app" / "static" / "index.html").read_text()
    assert html.index("js/offline.js") < html.index("js/app.js")
