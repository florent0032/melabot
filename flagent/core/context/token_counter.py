import json
from typing import List, Optional, Union
from flagent.core.configs.schemas import (
    LLMMessage, 
    TextBlock, 
    ToolUseBlock, 
    ToolResultBlock
)

class TokenCounter:
    """
     Token 估算器
    """

    def __init__(self):
        pass

    def get_total_tokens(
        self, 
        messages: List[LLMMessage], 
        trusted_token_usage: Optional[int] = None
        ) -> int:
        """
        核心逻辑：
        1. 如果有 trusted_token_usage，且最后一条不是 tool 角色，直接返回信任值。
        2. 否则，执行递归计算。
        """
        if trusted_token_usage is not None and messages:
            # 检查最后一条消息是否为 tool 角色
            # 逻辑：如果最后一条是 tool，说明上下文刚发生了工具调用返回，trusted 往往是旧的或不准的
            if messages[-1].role != 'tool':
                return trusted_token_usage

        # 执行手动计算
        total = 0
        for msg in messages:
            total += self._count_msg_tokens(msg)
        
        # 整体安全系数
        return int(total * 1.1)

    def _count_msg_tokens(self, msg: LLMMessage) -> int:
        """
        计算单条 LLMMessage 的 token
        """
        msg_total = 0
        
        # 1. 计算 content 列表中的各 Block
        if isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, TextBlock):
                    # 文本块：使用你的中文/英文比例算法
                    msg_total += self._estimate_tokens(block.text)
                
                elif isinstance(block, ToolUseBlock):
                    # 工具调用块：通常包含 id, name, input
                    # 转为 JSON 字符串并增加 20% 的膨胀系数（LLM 处理 key/value 结构开销较大）
                    tc_str = json.dumps({
                        "id": block.id,
                        "name": block.name,
                        "input": block.input
                    }, ensure_ascii=False)
                    msg_total += self._estimate_tokens(tc_str) * 1.2

                elif isinstance(block, ToolResultBlock):
                    # 工具结果块：包含 content
                    tr_str = json.dumps(block.content, ensure_ascii=False)
                    msg_total += self._estimate_tokens(tr_str) * 1.2
        
        elif isinstance(msg.content, str):
            msg_total += self._estimate_tokens(msg.content)

        # 2. 计算 role 标签开销 (每个 message 通常有固定 header)
        msg_total += 4 

        return msg_total

    def _estimate_tokens(self, text: str) -> int:
        """
        实现要求的计算方法：
        中文按 1.0 计算，英文/特殊字符按 0.5 计算
        """
        if not text:
            return 0
        
        chinese_chars = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
        other_chars = len(text) - chinese_chars

        # 中文 1:1，其他 (英文、数字、标点) 2:1
        return int(chinese_chars * 1.0 + other_chars * 0.5)

# --- 使用示例 ---
# counter = TokenCounter(messages, trusted_token_usage=1250)
# total = counter.get_total_tokens()