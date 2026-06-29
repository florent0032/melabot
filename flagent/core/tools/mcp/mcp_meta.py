import json

from flagent.core.configs.paths import *

def load_mcp_meta(meta_file_path = MCP_META_FILE_PATH):
    try:
        with open(meta_file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise FileNotFoundError(f"MCP meta file not found at {meta_file_path}")
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid MCP meta file format: {e}")