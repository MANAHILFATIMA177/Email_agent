"""Launcher for MCP clients that start servers as subprocesses (stdio transport).

Works from any working directory, so the client config only needs absolute paths:
    command: /full/path/to/venv/bin/python
    args:    ["/full/path/to/email-agent/mcp_stdio.py"]
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)  # so .env and relative paths (data/...) resolve
sys.path.insert(0, str(ROOT))

from app.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    main()
