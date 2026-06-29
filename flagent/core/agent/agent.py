from abc import ABC, abstractmethod
import time
from typing import List, Optional, Dict, Any, Callable, Awaitable, Union, Generic, TypeVar
from pydantic import BaseModel, Field
from uuid import uuid4
from loguru import logger

from flagent.core.llm.adapter import LLMAdapter
from flagent.core.llm.factory import LLMFactory
from flagent.core.tools import (
    Tool,
    ToolRegistry,
    MCPClient,
    convert_mcp_tools
)
from flagent.core.memory.retriever import MemoryProvider, LLMCallFn, format_memories, build_memory_block, select_relevant_memories
from flagent.core.skills import Skill, build_skills_prompt
from .hook import AgentHook
from .handoff import HandOff
from .run_context import RunContextWrapper, TContext



class AgentConfig(BaseModel):
    model: Optional[str] = ""
    tools: Optional[List[str]] = None
    disallowedTools: Optional[List[str]] = None
    timeOutMs: Optional[int] = 30_000
    temperature: Optional[float] = .7
    maxTokens: Optional[int] = 5000
    maxTurns: Optional[int] = 20
    maxTokenBudget: Optional[int] = 100000
    schemaMode: Optional[str] = "full"  # "full" | "light" | "param"
    toolSearch: Any = None              # Phase 3: 工具搜索配置；None=auto
    contextLength: Optional[int] = None # Phase 3: 上下文窗口大小

class Agent(Generic[TContext]):
    def __init__(
        self,
        name: str,
        provider: str,
        model: str,
        instruction:str = "You are a good assistant",
        config: Optional[AgentConfig] = None,
        tools: Optional[List[Tool]] = None,
        mcp_servers: Optional[List[MCPClient]] = None,
        hook: AgentHook = None,
        provider_adapter: Optional[LLMAdapter] = None,
        user_key: str = "default",
        memory_provider: Optional[MemoryProvider] = None,
        selector_llm: Optional[LLMCallFn] = None,
        selector_model: str = "",
        skills: Optional[List[Skill]] = None,
    ):
        """_summary_

        Args:
            name (str): Agent名
            provider (str): LLM供应商
            model (str): LLM模型
            config (AgentConfig, optional): agent配置
            tools (List[Tool], optional): 可用的工具列表. Defaults to [].
            mcp_servers (List[MCPClient], optional): mcp服务列表. Defaults to [].
            hook (AgentHook, optional): _description_. Defaults to None.
            provider_adapter (LLMAdapter, optional): 直接注入的 LLM 适配器；
                提供时优先于按 ``provider`` 名经 LLMFactory 创建（默认 None，
                CLI 行为不变）。server 可注入带 dashboard 凭证的适配器。
            user_key (str): 用户标识，用于查询长期记忆。
            memory_provider (MemoryProvider): 可选的记忆查询函数，
                接受 user_key 返回记忆 dict 列表。server 层注入以避免循环依赖。
            selector_llm (LLMCallFn): 可选的 LLM 调用函数，用于 Phase 3 相关性选择。
            selector_model (str): 选择器使用的模型名（空字符串=用默认模型）。
            skills (List[Skill]): 可选的技能列表，注入到 system prompt。
        """

        ## 随机生成一个 ID，或者使用 UUID
        self.id = str(uuid4())[:8]
        self.name = name if name else f"agent-{self.id}"
        # self.state: AgentState = state
        # 注入优先；否则按 provider 名经工厂创建（基于环境变量取凭证）。
        self.provider = provider_adapter or LLMFactory.create(provider=provider)
        self.model = model

        # 用 None 作哨兵，避免可变默认参数被多个实例共享。
        self.config = config or AgentConfig()
        self.tools = list(tools or [])
        self.mcp_servers = list(mcp_servers or [])

        self.tool_registry = ToolRegistry()
        self.hook = hook
        self.handoff = HandOff()

        # MCP 工具转换结果缓存，避免重复连接/转换。
        self._mcp_tools_cache: Optional[List[Tool]] = None

        self.base_system_prompt = instruction
        self.user_key = user_key
        self._memory_provider = memory_provider
        self._selector_llm = selector_llm
        self._selector_model = selector_model
        self._pending_user_query: str = ""  # 当前用户消息，供 selector 使用
        self._skills = list(skills or [])

        # Fallback 模型链：[(provider_name, model_name), ...]
        self._fallback_providers: list[tuple[str, str]] = []
        self._current_fallback_index: int = 0
        self._primary_provider = self.provider  # 保存原始 provider 用于恢复
        self._primary_model = self.model        # 保存原始 model 用于恢复

        # Skill Harness 组件（Step 7 由 agent_factory 初始化）
        self._trigger_matcher = None   # TriggerMatcher 实例
        self._skill_injector = None    # SkillInjector 实例
        self._active_skills = []       # 当前对话激活的 skills
        
    def add_fallback(self, provider: str, model: str) -> None:
        """添加 fallback 模型。按添加顺序依次尝试。"""
        self._fallback_providers.append((provider, model))

    def _try_activate_fallback(self) -> bool:
        """尝试切换到下一个 fallback 模型。

        Returns:
            True 表示切换成功，False 表示 fallback 链已耗尽。
        """
        if self._current_fallback_index >= len(self._fallback_providers):
            return False
        provider_name, model = self._fallback_providers[self._current_fallback_index]
        self._current_fallback_index += 1
        try:
            self.provider = LLMFactory.create(provider=provider_name)
            self.model = model
            logger.warning("切换到 fallback 模型: {}/{}", provider_name, model)
            return True
        except Exception as e:
            logger.error("创建 fallback provider 失败: {}", e)
            return False

    def _restore_primary(self) -> None:
        """恢复到主模型（每个 run 开始时调用）。"""
        if self._current_fallback_index > 0:
            self.provider = self._primary_provider
            self.model = self._primary_model
            self._current_fallback_index = 0
            logger.info("恢复到主模型: {}", self._primary_model)

    def match_skills(self, user_message: str) -> list:
        """调用 TriggerMatcher 匹配 skills。

        Returns:
            匹配的 skills 列表。无 matcher 时返回空列表。
        """
        if not self._trigger_matcher:
            return []
        return self._trigger_matcher.match_rules(user_message)

    def get_system_prompt_with_active_skills(self, active_skills: list) -> str:
        """调用 SkillInjector 注入激活的 skill 指令到系统 prompt。

        Args:
            active_skills: 要注入的 skills 列表

        Returns:
            注入后的系统 prompt。无 injector 时返回 build_skills_prompt 的结果。
        """
        from flagent.core.skills import build_skills_prompt, build_active_skills_prompt

        # 元数据部分（现有逻辑）
        metadata_prompt = build_skills_prompt(self._skills)

        # 如果有 injector，注入完整指令
        if self._skill_injector and active_skills:
            active_prompt = self._skill_injector.inject_as_system(
                active_skills, ""
            )
            return metadata_prompt + active_prompt

        return metadata_prompt

    async def register_tool(self, tool: Tool):
        # 幂等：已注册同名工具则跳过，避免重复注册时被 registry 拒绝并刷错误日志。
        if self.tool_registry.has(tool.name):
            return
        self.tool_registry.register(tool)

    async def get_available_mcp_tools(self) -> List[Tool]:
        """
        将当前 Agent 的 mcp_servers 转化为 MCPTool 列表。
        这些工具会被注册到工具库中，供 Agent 在运行时调用。
        结果会被缓存，避免每次调用都重新连接/转换。
        """
        if not self.mcp_servers:
            return []
        if self._mcp_tools_cache is None:
            self._mcp_tools_cache = await convert_mcp_tools(
                {server.name: server for server in self.mcp_servers}
            )
        return self._mcp_tools_cache

    async def get_available_tools(self) -> List[Tool]:
        """
        获取当前 Agent 可用的工具列表，包括静态工具和 MCP 工具。
        register_tool 已幂等，可安全地反复调用。
        """
        mcp_tools = await self.get_available_mcp_tools()

        for tool in self.tools + mcp_tools:
            await self.register_tool(tool)

        return self.tools + mcp_tools
    
    async def get_system_prompt(self) -> str:
        base = self.base_system_prompt
        memory_block = await self._load_memory_block()
        skills_block = self._load_skills_block()
        parts = [base]
        if memory_block:
            parts.append(memory_block)
        if skills_block:
            parts.append(skills_block)
        return "\n\n".join(parts)

    async def _load_memory_block(self) -> str:
        """查询长期记忆并格式化为 prompt 块。失败时静默返回空字符串。"""
        if not self._memory_provider:
            return ""
        try:
            memories = await self._memory_provider(self.user_key)
            if not memories:
                return ""

            # Phase 3: 如果有 selector_llm，用 LLM 选择相关记忆
            if self._selector_llm and len(memories) > 5:
                memories = await select_relevant_memories(
                    memories=memories,
                    current_query=self._pending_user_query or "",
                    llm_call=self._selector_llm,
                    model=self._selector_model,
                )

            text = format_memories(memories)
            return build_memory_block(text)
        except Exception as e:
            logger.warning("加载长期记忆失败（不影响对话）：{}", e)
            return ""

    def _load_skills_block(self) -> str:
        """格式化技能列表为 prompt 块。无 skill 时返回空字符串。"""
        if not self._skills:
            return ""
        return build_skills_prompt(self._skills)

    async def get_tool_registry(self) -> ToolRegistry:
        await self.get_available_tools()
        
        return self.tool_registry
    
    
