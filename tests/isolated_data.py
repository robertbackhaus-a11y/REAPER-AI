# Copyright (c) 2026 Robert Backhaus

"""Isolate every test from the user's REAPER-AI data directory.

Import this module before any ``reaper_ai`` module: ``reaper_ai.api`` creates its
``Store()`` on import, and ``Store()``/``mcp_client`` resolve their default paths
from ``REAPER_DATA_DIR``. Child processes started by tests inherit the variable.
"""

import atexit
import os
import shutil
import sys
import tempfile

if "reaper_ai.api" in sys.modules:
    raise RuntimeError("tests/isolated_data.py must be imported before reaper_ai.api creates its store")

DATA_DIR = tempfile.mkdtemp(prefix="reaper-ai-tests-")
os.environ["REAPER_DATA_DIR"] = DATA_DIR
os.environ.pop("REAPER_MCP_CONFIG", None)
# Credential Manager entries of the suite get their own target prefix, never the user's keys.
os.environ["REAPER_CREDENTIAL_TARGET"] = f"REAPER-AI-tests-{os.path.basename(DATA_DIR)}"
atexit.register(shutil.rmtree, DATA_DIR, ignore_errors=True)
