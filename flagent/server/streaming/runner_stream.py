"""服务端聊天流式循环：复用核心 Agent / AgentRunner，yield StreamEvent。

设计：
- 用 `build_agent` 造一个**真实** Agent（dashboard 凭证 + builtin/MCP 工具）。
- 调 `AgentRunner.run(stream=True, on_event=...)`，核心通过事件回调推送进度。
- 这里用 asyncio.Queue 把"回调式 emit"桥接成"async generator yield SSE"。

core 不再被绕过；server 只负责凭证解析、会话解析、事件→SSE 翻译、用量记账。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, AsyncIterator, List, Optional

from loguru import logger

from flagent.core.agent import AgentRunner, RunContextWrapper
from flagent.core.agent.events import RunEvent
from flagent.core.agent.tool_labels import friendly_tool_label

from ..schemas.chat import ChatRequest, StreamEvent
from ..services.provider_registry import get_registry
from ..services.session_service import get_session_service
from ..services.usage_service import get_usage_service
from ..services.user_service import get_user_service
from .agent_factory import build_agent

# server 端对工具文案的额外覆盖（如有需要可在此扩展）。
_TOOL_LABEL_OVERRIDES: dict[str, str] = {}


# ---- Slash Command 支持 ----

def _parse_slash_command(message: str) -> tuple[str | None, str]:
    """解析 /skill-name args 格式。

    返回 (skill_name, args)，如果不是 slash command 则返回 (None, original_message)。
    """
    if not message.startswith("/"):
        return None, message

    # 去掉 / 前缀，分割命令名和参数
    parts = message[1:].split(None, 1)
    skill_name = parts[0] if parts else ""
    args = parts[1] if len(parts) > 1 else ""

    return skill_name, args


def _expand_skill_instructions(skill_dto, args: str) -> str:
    """将 skill 指令展开为 user message。

    将 SKILL.md 指令 + 用户参数组合为一条完整的消息。
    """
    parts = [skill_dto.instructions]
    if args:
        parts.append(f"\n\n## 用户输入\n{args}")
    return "\n".join(parts)


def _ev(seq: int, etype: str, data: Any, session_id: Optional[str] = None) -> StreamEvent:
    return StreamEvent(type=etype, seq=seq, ts=time.time(), sessionId=session_id, data=data)


def _run_event_to_sse(
    ev: RunEvent,
    nxt,
    session_id: Optional[str],
) -> List[StreamEvent]:
    """把核心 RunEvent 翻译成 0~N 个 SSE StreamEvent。"""
    t = ev.type
    if t == "thinking":
        return [nxt("status", {"phase": "thinking", "detail": "正在思考…"}, session_id)]
    if t == "token":
        return [nxt("text_delta", {"text": ev.data.get("text", "")}, session_id)]
    if t == "tool_call":
        label = friendly_tool_label(ev.tool or ev.data.get("name", ""), _TOOL_LABEL_OVERRIDES)
        return [
            nxt("tool_call", ev.data, session_id),
            nxt(
                "status",
                {"phase": "tool_calling", "detail": label, "tool": ev.tool},
                session_id,
            ),
        ]
    if t == "tool_result":
        return [nxt("tool_result", ev.data, session_id)]
    if t == "reconnecting":
        return [nxt("reconnecting", ev.data, session_id)]
    if t == "persisting":
        return [nxt("status", {"phase": "persisting", "detail": "存入记忆中…"}, session_id)]
    if t == "compacting":
        return [nxt("status", {"phase": "compacting", "detail": "压缩记忆中…"}, session_id)]
    if t == "usage":
        return [nxt("usage", ev.data, session_id)]
    if t == "done":
        return [nxt("done", ev.data, session_id)]
    if t == "error":
        return [nxt("error", ev.data, session_id)]
    return []


async def stream_agent_run(
    req: ChatRequest,
    user_key: str,
) -> AsyncIterator[StreamEvent]:
    seq = 0

    def nxt(etype: str, data: Any, sid: Optional[str] = None) -> StreamEvent:
        nonlocal seq
        seq += 1
        return _ev(seq, etype, data, sid)

    registry = get_registry()
    session_service = get_session_service()
    usage_service = get_usage_service()

    # ---- 解析供应商/模型 ----
    # 优先级：请求显式指定 > 用户「我的」里设置的默认模型 > 可用模型列表第一个
    provider_id = req.provider
    model = req.model
    if not provider_id or not model:
        user = get_user_service().get_public(user_key)
        if user and user.preferences:
            provider_id = provider_id or user.preferences.defaultProvider
            model = model or user.preferences.defaultModel

    refs = registry.list_model_refs(only_enabled=True)
    if not refs:
        yield nxt("error", {"message": "尚未配置任何可用的供应商/模型，请先到「供应商」页配置。"})
        return

    # 若仍未确定，或所选模型已被禁用/删除（不在可用列表中），回落到列表第一个。
    enabled = {(r.providerId, r.modelId) for r in refs}
    if not provider_id or not model or (provider_id, model) not in enabled:
        ref = refs[0]
        provider_id = ref.providerId
        model = ref.modelId

    try:
        base_url, api_key = registry.resolve_credentials(provider_id)
    except ValueError as e:
        yield nxt("error", {"message": str(e)})
        return
    if not api_key or not base_url:
        yield nxt("error", {"message": f"供应商 {provider_id} 未配置 apiKey 或 baseUrl"})
        return

    # ---- 解析/创建会话（提前确定 session_id，供所有 SSE 事件携带）----
    session_id = req.sessionId
    if not session_id or await session_service.get(session_id) is None:
        meta = await session_service.create(
            user_key, title="", model=model, provider=provider_id
        )
        session_id = meta.sessionId

    yield nxt("status", {"phase": "preparing", "detail": "正在装配工具与历史…"}, session_id)

    # ---- 构建真实 Agent ----
    try:
        agent = await build_agent(req, provider_id, model, user_key=user_key)
    except Exception as e:
        logger.exception("构建 Agent 失败")
        yield nxt("error", {"message": f"初始化失败：{e}"}, session_id)
        return

    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    # ---- Slash Command 检测与展开 ----
    user_message = req.message
    skill_name, slash_args = _parse_slash_command(req.message)
    if skill_name:
        from ..services.skill_service import get_skill_service
        skill_svc = get_skill_service()
        skill_dto = skill_svc.get(skill_name)
        if skill_dto and skill_dto.enabled:
            user_message = _expand_skill_instructions(skill_dto, slash_args)
            logger.info("Slash command 展开: /{} → skill '{}'", skill_name, skill_dto.name)
        else:
            # skill 不存在或未启用，按普通消息处理
            logger.info("Slash command 未匹配: /{}，按普通消息处理", skill_name)

    # ---- 回调 → 队列 → SSE 桥接 ----
    queue: asyncio.Queue = asyncio.Queue()
    _DONE = object()
    started_at = time.time()

    async def on_event(ev: RunEvent) -> None:
        await queue.put(ev)

    async def drive() -> None:
        try:
            result = await runner.run(
                prompt=user_message,
                agent=agent,
                context=ctx,
                session_manager=session_service.manager,
                user_key=user_key,
                session_id=session_id,
                stream=True,
                on_event=on_event,
            )
            await queue.put(("__result__", result))
        except Exception as e:  # noqa: BLE001
            logger.exception("runner 执行异常")
            await queue.put(("__error__", e))
        finally:
            await queue.put(_DONE)

    task = asyncio.create_task(drive())
    generating_started = False

    try:
        while True:
            item = await queue.get()
            if item is _DONE:
                break

            if isinstance(item, tuple):
                tag, payload = item
                if tag == "__error__":
                    yield nxt("error", {"message": str(payload)}, session_id)
                elif tag == "__result__":
                    # dashboard 用量记账（整轮一次；session 元数据由 runner 内部 touch_usage 负责）。
                    u = payload.tokenUsage
                    latency_ms = (time.time() - started_at) * 1000
                    usage_service.record(
                        user_key=user_key,
                        provider=provider_id,
                        model=model,
                        input_tokens=u.input_tokens,
                        output_tokens=u.output_tokens,
                        total_tokens=u.total_tokens,
                        session_id=session_id,
                        agent_name="flagent",
                        latency_ms=latency_ms,
                    )
                continue

            # item 是核心 RunEvent
            ev: RunEvent = item
            if ev.type == "thinking":
                generating_started = False  # 新一轮，token 来临时重新提示"生成中"
            if ev.type == "token" and not generating_started:
                generating_started = True
                yield nxt("status", {"phase": "generating", "detail": "正在生成…"}, session_id)

            for se in _run_event_to_sse(ev, nxt, session_id):
                yield se
    except asyncio.CancelledError:
        task.cancel()
        raise
    finally:
        if not task.done():
            task.cancel()
        with contextlib.suppress(Exception):
            await task
