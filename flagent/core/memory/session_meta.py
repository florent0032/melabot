from __future__ import annotations

from pydantic import BaseModel, Field


class SessionMeta(BaseModel):
    """
    一个会话的元数据（与 messages 表分离）。

    存储层只持久化这一份「会话级」信息：标题、归属用户、用的 model/persona、
    累计 token、时间戳、是否归档。消息正文仍在 messages 表里。
    """

    session_id: str
    # 借 AstrBot 的 UMO 思路：platform:type:id，用于按用户/渠道归类会话。
    # 单机/CLI 场景可以只填一个固定值。
    user_key: str = "default"
    title: str = ""
    model: str = ""
    persona_id: str = ""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    created_at: str = ""
    updated_at: str = ""

    archived: bool = False

    meta: dict = Field(default_factory=dict)
