"""The page's money formatting (UI-04, D-32).

The unit tests for it are plain Node (`scripts/ui_a11y/money.test.mjs`) and need no browser or
package. Running them from pytest means `make check` and the pytest job cover them, without a
change to any workflow. A machine without Node skips them, but CI must not.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_the_currency_table_is_written_from_the_kernels_list():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/gen_ui_currencies.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_money_formatter_passes_its_unit_tests():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("Node is needed in CI to test the page's money formatting")
        pytest.skip("Node is not installed")
    result = subprocess.run(
        [node, "--test", str(ROOT / "scripts/ui_a11y/money.test.mjs")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]


def test_the_page_builds_every_query_string_with_one_encoding_helper():
    """UI-14: the page encodes the posting time, the cursor and every other query value."""
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("Node is needed in CI to test the page's query strings")
        pytest.skip("Node is not installed")
    result = subprocess.run(
        [node, "--test", str(ROOT / "scripts/ui_a11y/query.test.mjs")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
