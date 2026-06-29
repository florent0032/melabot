"""长期记忆工具：让 agent 在对话中自主管理记忆。

通过依赖注入获取 MemoryService 的 CRUD 函数，避免 core → server 循环依赖。
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, List, Optional

from pydantic import BaseModel, Field

from .base import Tool

# ---------------------------------------------------------------------------
# 注入的函数类型
# ---------------------------------------------------------------------------

# search_memories(user_key, query, limit) -> list[dict]
SearchFn = Callable[[str, Optional[str], int], Awaitable[List[dict[str, Any]]]]
# add_memory(user_key, type, content, importance) -> dict
AddFn = Callable[[str, str, str, int], Awaitable[dict[str, Any]]]
# update_memory(user_key, mem_id, type, content, importance) -> Optional[dict]
UpdateFn = Callable[[str, str, str, str, int], Awaitable[Optional[dict[str, Any]]]]
# delete_memory(user_key, mem_id) -> bool
DeleteFn = Callable[[str, str], Awaitable[bool]]
# list_memories(user_key, limit) -> list[dict]
ListFn = Callable[[str, int], Awaitable[List[dict[str, Any]]]]


# ---------------------------------------------------------------------------
# 参数模型
# ---------------------------------------------------------------------------

class MemoryParams(BaseModel):
    action: str = Field(description="操作类型：search / add / update / delete / list")
    content: str = Field(default="", description="记忆内容（add/update 必填）")
    query: str = Field(default="", description="搜索关键词（search 时使用）")
    memory_id: str = Field(default="", description="记忆 ID（update/delete 时使用）")
    type: str = Field(default="fact", description="记忆类型：fact / preference / profile / episodic")
    importance: int = Field(default=3, ge=1, le=5, description="重要度 1-5")


# ---------------------------------------------------------------------------
# MemoryTool
# ---------------------------------------------------------------------------

class MemoryTool(Tool):
    def __init__(
        self,
        search_fn: Optional[SearchFn] = None,
        add_fn: Optional[AddFn] = None,
        update_fn: Optional[UpdateFn] = None,
        delete_fn: Optional[DeleteFn] = None,
        list_fn: Optional[ListFn] = None,
        user_key: str = "default",
    ):
        self._search_fn = search_fn
        self._add_fn = add_fn
        self._update_fn = update_fn
        self._delete_fn = delete_fn
        self._list_fn = list_fn
        self._user_key = user_key

    @property
    def name(self) -> str:
        return "memory"

    @property
    def toolset(self) -> str:
        return "Memory"

    @property
    def description(self) -> str:
        return (
            "管理你的长期记忆。你可以在对话中主动记住用户的偏好、事实、画像等信息，"
            "也可以搜索已有记忆。记忆会在未来的对话中自动注入你的上下文。\n"
            "可用 action：\n"
            "- search：按关键词搜索记忆\n"
            "- add：添加新记忆（type: fact/preference/profile/episodic, importance: 1-5）\n"
            "- update：更新已有记忆（需提供 memory_id）\n"
            "- delete：删除记忆（需提供 memory_id）\n"
            "- list：列出所有记忆"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "add", "update", "delete", "list"],
                    "description": "操作类型",
                },
                "content": {
                    "type": "string",
                    "description": "记忆内容（add/update 时必填）",
                },
                "query": {
                    "type": "string",
                    "description": "搜索关键词（search 时使用）",
                },
                "memory_id": {
                    "type": "string",
                    "description": "记忆 ID（update/delete 时使用，可从 search/list 结果中获取）",
                },
                "type": {
                    "type": "string",
                    "enum": ["fact", "preference", "profile", "episodic"],
                    "description": "记忆类型（add 时使用）",
                    "default": "fact",
                },
                "importance": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "description": "重要度 1-5（add 时使用，越高越容易被注入上下文）",
                    "default": 3,
                },
            },
            "required": ["action"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        p = MemoryParams.model_validate(params)
        action = p.action

        if action == "search":
            return await self._search(p.query)
        elif action == "add":
            return await self._add(p)
        elif action == "update":
            return await self._update(p)
        elif action == "delete":
            return await self._delete(p.memory_id)
        elif action == "list":
            return await self._list()
        else:
            return {"error": f"未知操作：{action}"}

    async def _search(self, query: str) -> dict:
        if not self._search_fn:
            return {"error": "搜索功能不可用"}
        if not query.strip():
            return {"error": "请提供搜索关键词"}
        try:
            results = await self._search_fn(self._user_key, query.strip(), 20)
            return {
                "action": "search",
                "query": query,
                "count": len(results),
                "memories": results,
            }
        except Exception as e:
            return {"error": f"搜索失败：{e}"}

    async def _add(self, p: MemoryParams) -> dict:
        if not self._add_fn:
            return {"error": "添加功能不可用"}
        if not p.content.strip():
            return {"error": "请提供记忆内容"}
        try:
            result = await self._add_fn(
                self._user_key, p.type, p.content.strip(), p.importance
            )
            return {
                "action": "add",
                "success": True,
                "memory": result,
            }
        except Exception as e:
            return {"error": f"添加失败：{e}"}

    async def _update(self, p: MemoryParams) -> dict:
        if not self._update_fn:
            return {"error": "更新功能不可用"}
        if not p.memory_id:
            return {"error": "请提供 memory_id（可从 search/list 结果中获取）"}
        if not p.content.strip():
            return {"error": "请提供新的记忆内容"}
        try:
            result = await self._update_fn(
                self._user_key, p.memory_id, p.type, p.content.strip(), p.importance
            )
            if result:
                return {"action": "update", "success": True, "memory": result}
            return {"error": f"未找到记忆 {p.memory_id}"}
        except Exception as e:
            return {"error": f"更新失败：{e}"}

    async def _delete(self, memory_id: str) -> dict:
        if not self._delete_fn:
            return {"error": "删除功能不可用"}
        if not memory_id:
            return {"error": "请提供 memory_id（可从 search/list 结果中获取）"}
        try:
            ok = await self._delete_fn(self._user_key, memory_id)
            if ok:
                return {"action": "delete", "success": True, "memory_id": memory_id}
            return {"error": f"未找到记忆 {memory_id}"}
        except Exception as e:
            return {"error": f"删除失败：{e}"}

    async def _list(self) -> dict:
        if not self._list_fn:
            return {"error": "列表功能不可用"}
        try:
            results = await self._list_fn(self._user_key, 50)
            return {
                "action": "list",
                "count": len(results),
                "memories": results,
            }
        except Exception as e:
            return {"error": f"列出失败：{e}"}
