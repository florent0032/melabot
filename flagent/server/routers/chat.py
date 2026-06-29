"""聊天：SSE 流式端点（思考/生成/工具调用/重连等状态事件）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from ..deps import current_user_key
from ..schemas.chat import ChatRequest
from ..streaming.runner_stream import stream_agent_run

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("")
async def chat_stream(req: ChatRequest, user_key: str = Depends(current_user_key)):
    async def event_gen():
        try:
            async for event in stream_agent_run(req, user_key):
                yield event.sse()
        except Exception as e:  # 兜底，保证连接优雅关闭
            from ..schemas.chat import StreamEvent

            yield StreamEvent(type="error", data={"message": str(e)}).sse()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 关闭 nginx 缓冲，确保实时
        },
    )
