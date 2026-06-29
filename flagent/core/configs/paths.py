from pathlib import Path
import os

_CURRENT_PATH = Path(__file__).resolve().parent

CORE_MODULES_PATH = _CURRENT_PATH.parent

RUNTIME_LOG_OUTPUT_DIR = CORE_MODULES_PATH.parent / "output" / "logs"

MCP_META_FILE_PATH = CORE_MODULES_PATH.parent.parent / ".config" / "mcp_servers.json"