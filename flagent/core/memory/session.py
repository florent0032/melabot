from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Generic, Protocol, TypeVar, Optional, Literal

from abc import ABC, abstractmethod
from typing import Any, Generic, Protocol, TypeVar, Optional, Literal
from typing_extensions import TypedDict, TypeGuard


# ===== 基础类型 =====

TItem = TypeVar("TItem")


class SessionItem(TypedDict, total=False):
    """统一的 session 事件结构（你可以替换成自己的 item schema）"""
    role: str
    content: str
    meta: dict[str, Any]


# ===== 压缩能力（可选插件能力，不绑定 OpenAI）=====

class CompactionStrategy(TypedDict, total=False):
    mode: Literal["truncate", "summarize", "rolling_window"]
    threshold: int
    preserve_last_n: int


class CompactionCapable(Protocol):
    async def compact(self, strategy: CompactionStrategy | None = None) -> None:
        """压缩 session 历史（可选能力）"""
        ...


# ===== Session 核心抽象（你的主设计）=====

class BaseSession(ABC, Generic[TItem]):
    """
    Agent Session 核心抽象

    设计目标：
    - 不绑定任何 LLM provider
    - 不绑定存储实现
    - 专注：session 生命周期 + 行为钩子
    """

    def __init__(self, session_id: str):
        self.session_id = session_id

    # =========================
    # 基础能力（必须实现）
    # =========================

    @abstractmethod
    async def load(self) -> list[TItem]:
        """加载 session 历史"""
        raise NotImplementedError

    @abstractmethod
    async def insert(self, item: TItem) -> None:
        """追加一条记录"""
        raise NotImplementedError
    
    @abstractmethod
    async def insert_batch(self, items: list[TItem]) -> None:
        """批量追加记录（默认实现：循环调用 insert）"""
        for item in items:
            await self.insert(item)

    @abstractmethod
    async def delete_last(self) -> TItem | None:
        """删除最后一条记录"""
        raise NotImplementedError

    @abstractmethod
    async def clear(self) -> None:
        """清空 session"""
        raise NotImplementedError

    # =========================
    # 增强能力（可选 override）
    # =========================

    async def size(self) -> int:
        """默认实现：通过 load 计算"""
        return len(await self.load())

    async def get_recent(self, k: int) -> list[TItem]:
        """获取最近 k 条"""
        data = await self.load()
        return data[-k:] if k > 0 else []

    # =========================
    # Hook 系统（Agent 关键点）
    # =========================

    async def on_before_add(self, item: TItem) -> TItem:
        """写入前 hook（可用于过滤/改写）"""
        return item

    async def on_after_add(self, item: TItem) -> None:
        """写入后 hook（可用于日志/trace）"""
        return None

    async def on_clear(self) -> None:
        """清空前 hook"""
        return None


# ===== capability detection（替代 isinstance hack）=====

def is_compaction_capable(session: BaseSession) -> TypeGuard[CompactionCapable]:
    return hasattr(session, "compact") and callable(getattr(session, "compact"))