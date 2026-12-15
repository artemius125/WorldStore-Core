"""Run the browser crypto module without an actual vault or network."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_vault_uses_existing_routes():
    from ws.vault import router

    assert not router.routes


def test_vault_ws1():
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js 22+ required for Web Crypto tests")
    root = Path(__file__).resolve().parents[1]
    subprocess.run([node, "tests/test_vault.cjs"], cwd=root, check=True, timeout=60)
