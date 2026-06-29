# -*- coding: utf-8 -*-
"""
真实场景测试：麦当劳「50 元预算最优性价比套餐」推荐

场景设定
--------
预算 50 元，目标城市：长春市朝阳区。
让 Agent 通过麦当劳 MCP 接口（mcd-mcp，已配置于 .config/mcp_servers.json），
结合「营养成分 / 套餐构成 / 销售情况 / 附近门店」等信息，
在 50 元以内挑出最具性价比的套餐组合。

附近门店：如果 MCP 不支持按区域查询门店，就跳过这部分，不强求。

运行方式
--------
    cd FlAgent
    venv/bin/python tests/scenario_mcd/run_mcd_value_meal.py

可选环境变量：
    MCD_PROVIDER   LLM 提供商，默认 zhipu
    MCD_MODEL      模型名，默认 glm-4.5-air
    MCD_BUDGET     预算（元），默认 50
    MCD_CITY       城市/区域，默认「长春市朝阳区」
"""

import os
import sys
import asyncio
from pathlib import Path

# 让脚本无论从哪里运行都能 import flagent，并加载项目根目录的 .env
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

from flagent.core.agent import Agent, AgentConfig, AgentRunner, RunContextWrapper
from flagent.core.tools import (
    StdioMCPClient,
    HttpMCPClient,
    load_mcp_meta,
    convert_mcp_tools,
)


# --------------------------------------------------------------------------- #
# 配置（可用环境变量覆盖）
# --------------------------------------------------------------------------- #
PROVIDER = os.getenv("MCD_PROVIDER", "zhipu")
MODEL = os.getenv("MCD_MODEL", "glm-4.5-air")
BUDGET = float(os.getenv("MCD_BUDGET", "50"))
CITY = os.getenv("MCD_CITY", "长春市朝阳区")

# 只启动麦当劳 MCP，不去拉起 playwright 浏览器（节省时间、避免干扰）
MCD_SERVER_NAME = "mcd-mcp"


SYSTEM_PROMPT = f"""你是一个精打细算的「麦当劳点单助手」。

你的任务：在 **{BUDGET:.0f} 元预算**以内，为用户在 **{CITY}** 找出**最具性价比**的套餐组合。

你可以调用麦当劳（mcd-mcp）提供的工具来获取真实数据。请按下面的思路工作：

1. 先调用工具**列出/检索可售套餐与单品**，拿到真实的名称与价格。
2. 尽量获取每个候选套餐的**营养成分**（热量、蛋白质等）与**销售情况/热度**（如果接口提供）。
3. 关于**附近门店**：尝试查询「{CITY}」附近的门店；如果接口不支持按区域查询门店，就**直接跳过**，不要编造门店，也不要因此中断任务。
4. 基于真实数据做**性价比评估**。性价比建议综合考虑：
   - 总价是否在 {BUDGET:.0f} 元预算内（这是硬约束）；
   - 单位价格能买到的热量/蛋白质（管饱程度）；
   - 套餐的受欢迎程度（如有销量/热度数据）。

硬性要求：
- **不要编造**价格、套餐名、营养数据或门店。所有结论必须来自工具返回的真实数据。
- 如果某类数据接口拿不到，就如实说明「该数据不可得」，并基于已有数据继续推荐。
- 最终给出 1~2 个推荐方案，列出：套餐内容、合计价格、是否在预算内、为什么性价比高。

最后用中文清晰总结，并附一句「数据来源：麦当劳 MCP 接口」。
"""

USER_PROMPT = (
    f"我在{CITY}，预算{BUDGET:.0f}元，想买麦当劳。"
    f"请结合套餐价格、营养成分、销售情况（以及附近门店，如果查得到的话），"
    f"帮我挑一个最有性价比的套餐组合。"
)


# --------------------------------------------------------------------------- #
# 只连接麦当劳这一个 MCP server
# --------------------------------------------------------------------------- #
async def connect_mcd_client():
    """从 .config/mcp_servers.json 里读取 mcd-mcp 配置并单独连接。"""
    meta = load_mcp_meta()
    servers = meta.get("mcpServers", {})
    cfg = servers.get(MCD_SERVER_NAME)
    if cfg is None:
        raise RuntimeError(
            f"未在 mcp_servers.json 中找到 '{MCD_SERVER_NAME}'，"
            f"现有的有：{list(servers.keys())}"
        )

    if "command" in cfg:
        client = StdioMCPClient(name=MCD_SERVER_NAME, params=cfg)
    elif "url" in cfg:
        client = HttpMCPClient(name=MCD_SERVER_NAME, params=cfg)
    else:
        raise RuntimeError(f"'{MCD_SERVER_NAME}' 配置缺少 command/url：{cfg}")

    print(f"[setup] 正在连接麦当劳 MCP：{cfg.get('url', cfg.get('command'))} ...")
    await client.connect_to_server()
    return client


async def main():
    print("=" * 70)
    print(f"场景：{CITY} | 预算 {BUDGET:.0f} 元 | 模型 {PROVIDER}/{MODEL}")
    print("=" * 70)

    client = None
    try:
        # 1) 连接麦当劳 MCP
        try:
            client = await connect_mcd_client()
        except Exception as e:
            print(f"\n[FATAL] 连接麦当劳 MCP 失败：{type(e).__name__}: {e}")
            print("        请检查 .config/mcp_servers.json 里的 url / Authorization，"
                  "以及网络是否可达 https://mcp.mcd.cn")
            return

        # 2) 列出该接口暴露的工具，方便确认能力边界
        tools_result = await client.list_tools_and_save()
        tool_names = [t.name for t in getattr(tools_result, "tools", [])]
        print(f"\n[setup] 麦当劳 MCP 可用工具（{len(tool_names)} 个）：")
        for t in getattr(tools_result, "tools", []):
            desc = (t.description or "").strip().replace("\n", " ")
            print(f"  - {t.name}: {desc[:80]}")

        if not tool_names:
            print("\n[WARN] 该 MCP 没有暴露任何工具，Agent 将无法获取真实数据。")

        # 3) 把 MCP 工具挂到 Agent 上
        mcp_tools = await convert_mcp_tools({client.name: client})

        agent = Agent(
            name="mcd_value_meal_agent",
            provider=PROVIDER,
            model=MODEL,
            instruction=SYSTEM_PROMPT,
            config=AgentConfig(
                name="mcd_value_meal_agent",
                model=MODEL,
                provider=PROVIDER if PROVIDER in
                ("openai", "gemini", "zhipu", "qwen", "grok") else None,
                temperature=0.3,
                maxTurns=12,          # 允许多轮：检索 -> 营养 -> 门店 -> 汇总
                maxTokens=4000,
            ),
            mcp_servers=[client],
        )
        # 直接把已连接好的 MCP 工具注册进去（client 已 connect，复用之）
        for tool in mcp_tools:
            await agent.register_tool(tool)

        # 4) 运行
        runner = AgentRunner()
        ctx = RunContextWrapper(context={"scenario": "mcd_value_meal", "budget": BUDGET})

        print("\n[run] 用户请求：")
        print(f"      {USER_PROMPT}\n")
        print("[run] Agent 工作中（会多轮调用麦当劳接口）...\n")

        result = await runner.run(
            prompt=USER_PROMPT,
            agent=agent,
            context=ctx,
            auto_compact=False,
        )

        # 5) 结果与诊断
        print("=" * 70)
        print("结果")
        print("=" * 70)
        print(f"success      : {result.success}")
        print(f"tool calls   : {len(result.toolCalls)}")
        for tc in result.toolCalls:
            name = getattr(tc, "name", None) or getattr(tc, "tool_name", "?")
            print(f"   -> {name}")
        tu = result.tokenUsage
        print(f"token usage  : in={tu.input_tokens} out={tu.output_tokens} "
              f"total={tu.total_tokens}")

        print("\n----- Agent 最终回答 -----")
        print(result.output or _last_assistant_text(result.messages) or "(无文本输出)")
        print("--------------------------")

    finally:
        if client is not None:
            try:
                await client.cleanup()
            except Exception as e:
                print(f"[cleanup] 关闭 MCP 连接时出错（忽略）：{e}")


def _last_assistant_text(messages):
    """兜底：从消息列表里取最后一条 assistant 文本。"""
    for msg in reversed(messages or []):
        if getattr(msg, "role", None) == "assistant":
            content = getattr(msg, "content", None)
            if isinstance(content, str) and content.strip():
                return content
            if isinstance(content, list):
                parts = []
                for blk in content:
                    txt = getattr(blk, "text", None)
                    if txt:
                        parts.append(txt)
                if parts:
                    return "\n".join(parts)
    return None


if __name__ == "__main__":
    asyncio.run(main())
