# -*- coding: utf-8 -*-
"""
连通性自检：只验证麦当劳 MCP 能否连上并列出工具，不调用 LLM、不花 token。

    cd FlAgent
    venv/bin/python tests/scenario_mcd/check_mcd_connection.py
"""

import sys
import asyncio
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

from flagent.core.tools import StdioMCPClient, HttpMCPClient, load_mcp_meta

MCD_SERVER_NAME = "mcd-mcp"


async def main():
    meta = load_mcp_meta()
    cfg = meta.get("mcpServers", {}).get(MCD_SERVER_NAME)
    if cfg is None:
        print(f"[FAIL] mcp_servers.json 里没有 '{MCD_SERVER_NAME}'")
        return

    print(f"[info] 配置：{cfg}")
    client = (StdioMCPClient if "command" in cfg else HttpMCPClient)(
        name=MCD_SERVER_NAME, params=cfg
    )

    try:
        print(f"[info] 连接 {cfg.get('url', cfg.get('command'))} ...")
        await client.connect_to_server()
        print("[ OK ] 连接成功")
        res = await client.list_tools_and_save()
        tools = getattr(res, "tools", [])
        print(f"[ OK ] 暴露 {len(tools)} 个工具：")
        for t in tools:
            desc = (t.description or "").strip().replace("\n", " ")
            print(f"   - {t.name}: {desc[:100]}")
            schema = getattr(t, "inputSchema", None)
            if schema and schema.get("properties"):
                print(f"       入参: {list(schema['properties'].keys())}")
    except Exception as e:
        print(f"[FAIL] {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
    finally:
        try:
            await client.cleanup()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
