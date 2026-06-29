from typing import List
from flagent.core.configs.schemas import (
    LLMMessage,
    ToolUseBlock,
    ToolResultBlock,
    TextBlock
)


class ContextTruncator:

    # ----------------------------
    # 工具函数
    # ----------------------------
    def _is_tool_call(self, msg: LLMMessage) -> bool:
        if msg.role != "assistant":
            return False
        return any(isinstance(c, ToolUseBlock) for c in msg.content)

    def _is_tool_result(self, msg: LLMMessage) -> bool:
        return msg.role == "tool"

    def _split_system(self, messages: List[LLMMessage]):
        idx = 0
        for i, m in enumerate(messages):
            if m.role != "system":
                idx = i
                break
        return messages[:idx], messages[idx:]

    # ----------------------------
    # 核心：修复 tool 链
    # ----------------------------
    def fix_tool_pairs(self, messages: List[LLMMessage]) -> List[LLMMessage]:
        fixed = []
        pending_call = None
        pending_results = []

        def flush():
            nonlocal pending_call, pending_results
            if pending_call and pending_results:
                fixed.append(pending_call)
                fixed.extend(pending_results)
            pending_call = None
            pending_results = []

        for msg in messages:
            if self._is_tool_result(msg):
                if pending_call:
                    pending_results.append(msg)
                continue

            if self._is_tool_call(msg):
                flush()
                pending_call = msg
                continue

            # 普通消息
            flush()
            fixed.append(msg)

        flush()
        return fixed

    # ----------------------------
    # 确保 system 后面是 user
    # ----------------------------
    def ensure_user_after_system(
        self,
        system_msgs,
        truncated,
        original
    ):
        if truncated and truncated[0].role == "user":
            return system_msgs + truncated

        first_user = next((m for m in original if m.role == "user"), None)
        if not first_user:
            return system_msgs + truncated

        return system_msgs + [first_user] + truncated

    # ----------------------------
    # 按“轮”截断
    # ----------------------------
    def truncate_by_turns(
        self,
        messages: List[LLMMessage],
        keep_turns: int = 4
    ) -> List[LLMMessage]:

        if keep_turns <= 0:
            return messages

        system_msgs, rest = self._split_system(messages)

        # 只看 user/assistant/tool
        turns = []
        current_turn = []

        for msg in rest:
            current_turn.append(msg)

            if msg.role == "assistant":
                turns.append(current_turn)
                current_turn = []

        if current_turn:
            turns.append(current_turn)

        # 保留最近 N 轮
        turns = turns[-keep_turns:]

        truncated = [m for turn in turns for m in turn]

        # 确保 user 开头
        result = self.ensure_user_after_system(system_msgs, truncated, messages)

        # 修复 tool 调用链
        result = self.fix_tool_pairs(result)

        return result

    # ----------------------------
    # 更推荐：按条数截断（简单稳定）
    # ----------------------------
    def truncate_by_messages(
        self,
        messages: List[LLMMessage],
        max_messages: int = 20
    ) -> List[LLMMessage]:

        if len(messages) <= max_messages:
            return messages

        system_msgs, rest = self._split_system(messages)

        truncated = rest[-max_messages:]

        result = self.ensure_user_after_system(system_msgs, truncated, messages)

        return self.fix_tool_pairs(result)