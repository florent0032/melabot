"""为聊天流式端点构建一个**真实**的核心 Agent。

替代旧的 _AgentShim：
- provider 注入 dashboard 配置的适配器（带正确 base_url/api_key + 流式能力）；
- 合并 builtin 工具 + 已启动的 MCP 工具到 agent.tool_registry；
- 系统提示 / AgentConfig 取自请求。

skills / plugins 暂不接入（见下方 TODO）。
"""

from __future__ import annotations

import asyncio
from typing import Optional

from loguru import logger

from flagent.core.agent import Agent, AgentConfig
from flagent.core.tools.get_weather import WeatherTool
from flagent.core.tools.shell import ShellTool
from flagent.core.tools.kb_tool import (
    KBManager,
    UniversalSearchTool,
)
from flagent.core.tools.corpus_tool import CorpusListTool, CorpusSearchTool
from flagent.core.tools.file_tools import (
    ReadFileTool,
    WriteFileTool,
    EditFileTool,
    GlobFileTool,
    GrepFileTool,
)
from flagent.core.tools.memory_tool import MemoryTool
from flagent.core.skills import SkillLoader

from ..config import SKILLS_DIR
from ..schemas.chat import ChatRequest
from ..services.provider_registry import get_registry

DEFAULT_SYSTEM_PROMPT = "你是一个ai助手"

# builtin 工具类（这些模块没有顶层自注册，需在此显式实例化登记）。
_BUILTIN_TOOL_CLASSES = [
    WeatherTool,
    ShellTool,
    ReadFileTool,
    WriteFileTool,
    EditFileTool,
    GlobFileTool,
    GrepFileTool,
    KBManager,
    UniversalSearchTool,
    CorpusListTool,
    CorpusSearchTool,
]


async def _attach_builtin_tools(
    agent: Agent,
    allow: list[str] | None,
    toolsets: list[str] | None = None,
    exclude_toolsets: list[str] | None = None,
) -> None:
    """把 builtin 工具注册进 agent.tool_registry（register_tool 已幂等）。

    过滤规则：req.tools 白名单（若有）+ 全局禁用集（高级页「工具」开关）
    + toolset 白名单 + toolset 黑名单。
    """
    from ..services.tool_service import get_tool_service

    disabled = get_tool_service().disabled_names()
    for cls in _BUILTIN_TOOL_CLASSES:
        try:
            tool = cls()
            if allow is not None and tool.name not in allow:
                continue
            if tool.name in disabled:  # 被全局禁用
                continue
            # toolset 白名单过滤
            if toolsets and tool.toolset not in toolsets:
                continue
            # toolset 黑名单过滤
            if exclude_toolsets and tool.toolset in exclude_toolsets:
                continue
            await agent.register_tool(tool)
        except Exception as e:  # 单个工具失败不影响其它
            logger.warning("注册 builtin 工具 {} 失败：{}", getattr(cls, "__name__", cls), e)


async def _attach_mcp_tools(
    agent: Agent,
    req: ChatRequest,
    toolsets: list[str] | None = None,
    exclude_toolsets: list[str] | None = None,
) -> None:
    """把已连接的 MCP server 的工具挂到 agent.tool_registry。

    注意：MCPManager 启动 server 后并不会把工具登记进共享 registry，
    所以这里走和 CLI 场景一致的路子——从 active_clients 用 convert_mcp_tools
    现转成 MCPTool（名形如 ``server:tool``）再注册。

    - 显式指定 ``mcpServers``：只挂这些 server。
    - 未指定（None/空）：默认挂**所有**已连接的 MCP server，
      这样在 dashboard 启用的 MCP（如 mcd-mcp）无需前端传参即可被调用。
    - toolsets / exclude_toolsets：按 toolset 过滤（MCP 工具的 toolset 为 "mcp:<server>"）。
    """
    from flagent.core.tools import convert_mcp_tools
    from ..services.mcp_service import get_mcp_service

    svc = get_mcp_service()
    try:
        await svc.ensure_started()
    except Exception as e:
        logger.warning("MCP 启动失败，本轮无 MCP 工具：{}", e)
        return

    clients = svc.manager.active_clients
    if not clients:
        logger.info("没有已连接的 MCP server，本轮无 MCP 工具。")
        return

    allowed = set(req.mcpServers) if req.mcpServers else None
    selected = {
        c.name: c for c in clients if allowed is None or c.name in allowed
    }
    if not selected:
        logger.info("指定的 MCP server 未连接（mcpServers={}）。", req.mcpServers)
        return

    try:
        mcp_tools = await convert_mcp_tools(selected)
    except Exception as e:
        logger.warning("转换 MCP 工具失败，本轮无 MCP 工具：{}", e)
        return

    from ..services.tool_service import get_tool_service

    disabled = get_tool_service().disabled_names()
    for tool in mcp_tools:
        try:
            if getattr(tool, "name", None) in disabled:  # 被全局禁用
                continue
            # toolset 白名单过滤（MCP 工具 toolset 格式为 "mcp:<server>"）
            if toolsets and tool.toolset not in toolsets:
                continue
            # toolset 黑名单过滤
            if exclude_toolsets and tool.toolset in exclude_toolsets:
                continue
            await agent.register_tool(tool)
        except Exception as e:  # 单个工具失败不影响其它
            logger.warning("注册 MCP 工具 {} 失败：{}", getattr(tool, "name", "?"), e)

    logger.info(
        "挂载 MCP 工具 {} 个到 agent（servers={}）",
        len(mcp_tools),
        list(selected.keys()),
    )


def _mem_to_dict(m) -> dict:
    """将 MemoryDTO 转为 dict。"""
    if m is None:
        return None
    return {
        "id": m.id,
        "type": m.type,
        "content": m.content,
        "importance": m.importance,
        "tags": m.tags,
    }


async def _attach_memory_tool(
    agent: Agent, user_key: str, allow: list[str] | None
) -> None:
    """注册 MemoryTool（需要注入 MemoryService 函数）。"""
    from ..schemas.advanced import MemoryUpsert
    from ..services.memory_service import get_memory_service
    from ..services.tool_service import get_tool_service

    disabled = get_tool_service().disabled_names()
    if "memory" in disabled:
        return
    if allow is not None and "memory" not in allow:
        return

    svc = get_memory_service()

    async def _search(uid: str, query: Optional[str], limit: int) -> list[dict]:
        return [_mem_to_dict(m) for m in svc.list(uid, query=query, limit=limit)]

    async def _add(uid: str, typ: str, content: str, importance: int) -> dict:
        return _mem_to_dict(svc.create(uid, MemoryUpsert(type=typ, content=content, importance=importance)))

    async def _update(uid: str, mid: str, typ: str, content: str, importance: int) -> Optional[dict]:
        return _mem_to_dict(svc.update(uid, mid, MemoryUpsert(type=typ, content=content, importance=importance)))

    async def _delete(uid: str, mid: str) -> bool:
        return svc.delete(uid, mid)

    async def _list(uid: str, limit: int) -> list[dict]:
        return [_mem_to_dict(m) for m in svc.list(uid, limit=limit)]

    tool = MemoryTool(
        search_fn=_search,
        add_fn=_add,
        update_fn=_update,
        delete_fn=_delete,
        list_fn=_list,
        user_key=user_key,
    )
    await agent.register_tool(tool)


def _load_enabled_skills() -> list:
    """加载已启用的 Skill 列表（从文件系统 + JSON 状态合并）。"""
    from ..services.skill_service import get_skill_service
    try:
        svc = get_skill_service()
        dtos = svc.list()
        # 将 SkillDTO 转回 core Skill 对象
        from flagent.core.skills import Skill
        skills = []
        for dto in dtos:
            if not dto.enabled:
                continue
            skills.append(Skill(
                name=dto.id,
                display_name=dto.name,
                description=dto.description,
                path="",  # path 由 SkillLoader 填充，这里用 id 兜底
                instructions=dto.instructions,
                enabled=dto.enabled,
                source=dto.source,
                trigger=dto.trigger,
                when_to_use=getattr(dto, "when_to_use", ""),
                tools=dto.tools,
                icon=dto.icon,
                version=dto.version,
                status=dto.status,
                meta=dto.meta,
            ))
        # 对于有文件系统的 skill，用 loader 补全 path
        loader = SkillLoader(SKILLS_DIR)
        for skill in skills:
            if not skill.path:
                loaded = loader.get(skill.name)
                if loaded:
                    skill.path = loaded.path
        return skills
    except Exception as e:
        logger.warning("加载 skills 失败（不影响对话）：{}", e)
        return []


async def build_agent(
    req: ChatRequest,
    provider_id: str,
    model: str,
    user_key: str = "default",
) -> Agent:
    """构建带 dashboard 凭证 + 工具 + 记忆的真实 Agent。"""
    # 注入带 dashboard 配置（base_url/api_key）的适配器；自动获得 chat_stream。
    adapter = get_registry().build_adapter(provider_id, model)

    config = AgentConfig(
        model=model,
        tools=req.tools,
        temperature=req.temperature if req.temperature is not None else 0.7,
        maxTokens=req.maxTokens or 5000,
        maxTurns=req.maxTurns or 20,
        schemaMode=req.schemaMode or "full",
        toolSearch=req.toolSearch,
        contextLength=req.contextLength,
    )

    # 记忆查询函数：从 MemoryService 查询，转为 dict 列表传给 Agent。
    async def _memory_provider(uid: str) -> list[dict]:
        from ..services.memory_service import get_memory_service
        memories = get_memory_service().list(uid)
        return [
            {
                "id": m.id,
                "type": m.type,
                "content": m.content,
                "importance": m.importance,
                "tags": m.tags,
            }
            for m in memories
        ]

    # Phase 3: LLM 选择器，复用当前 provider 的 adapter。
    async def _selector_llm(messages: list[dict], sel_model: str) -> str:
        resp = await adapter.chat(messages, model=sel_model or model, tools=[])
        content = resp.content if hasattr(resp, "content") else str(resp)
        # content 可能是 str 或 list[ContentBlock]，统一转为 str
        if isinstance(content, list):
            parts = []
            for block in content:
                if hasattr(block, "text"):
                    parts.append(block.text)
                elif isinstance(block, dict) and "text" in block:
                    parts.append(block["text"])
                else:
                    parts.append(str(block))
            return " ".join(parts)
        return str(content)

    agent = Agent(
        name="flagent",
        provider=provider_id,          # 仅作记录；实际用 provider_adapter
        model=model,
        instruction=req.systemPrompt or DEFAULT_SYSTEM_PROMPT,
        config=config,
        provider_adapter=adapter,
        user_key=user_key,
        memory_provider=_memory_provider,
        selector_llm=_selector_llm,
    )

    # 工具：builtin（受 req.tools 白名单约束）+ MCP（受 req.mcpServers 约束）
    # + toolset 白名单/黑名单过滤。
    await _attach_builtin_tools(
        agent, req.tools,
        toolsets=req.toolsets,
        exclude_toolsets=req.excludeToolsets,
    )

    # MemoryTool 需要注入 service 函数，单独处理。
    await _attach_memory_tool(agent, user_key, req.tools)

    await _attach_mcp_tools(
        agent, req,
        toolsets=req.toolsets,
        exclude_toolsets=req.excludeToolsets,
    )

    # 加载 skills（从文件系统 + JSON 状态合并）
    agent._skills = _load_enabled_skills()

    # 注册 SkillViewerTool（让 LLM 能读取 skill 全文）
    if agent._skills:
        from flagent.core.tools.skill_viewer import SkillViewerTool
        from ..services.skill_service import get_skill_service

        # 使用统计回调：记录每次技能调用
        async def _on_skill_used(skill_name: str, used_at: str) -> None:
            try:
                get_skill_service().record_usage(skill_name, used_at)
            except Exception as e:
                logger.warning("记录 skill 使用统计失败: {}", e)

        await agent.register_tool(SkillViewerTool(agent._skills, on_used=_on_skill_used))

        # 验证 skill 关联的工具是否已注册
        for skill in agent._skills:
            for tool_name in skill.tools:
                if not agent.tool_registry.has(tool_name):
                    logger.warning(
                        "Skill '{}' 引用了未注册的工具: {}",
                        skill.name, tool_name,
                    )

        # 初始化 Skill Harness（自动触发 + 指令注入）
        from flagent.core.skills import TriggerMatcher, SkillInjector
        agent._trigger_matcher = TriggerMatcher(agent._skills)
        agent._skill_injector = SkillInjector()
        auto_count = len([s for s in agent._skills if s.trigger_mode == "auto"])
        if auto_count > 0:
            logger.info("Skill Harness 已初始化: {} 个 skills ({} 个自动触发)", len(agent._skills), auto_count)

    # TODO(plugins): 接入 plugins（当前留白）。

    return agent
