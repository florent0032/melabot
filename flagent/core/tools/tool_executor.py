from flagent.core.configs.schemas import (
    ToolCallRecord,
    ToolUseBlock,
    ToolResultInput,
    ToolResultBlock
)
from flagent.core.utils.logger import trace_error

from typing import List, Any
from loguru import logger
import json

class ToolExecutor:
    def __init__(
        self,
        agent,
        context
    ):
        self.agent = agent
        self.context = context
        self.tool_calls: List[ToolCallRecord] = []
        
    async def execute_single_tool(
        self,
        tool_call: ToolUseBlock
    ) -> ToolResultBlock:

        result = None
        result_block = None

        try:
            logger.debug(f"🧰开始执行工具 {tool_call.name} ...")

            tool = self.agent.tool_registry.get(tool_call.name)

            # 检测 _raw 参数（JSON 解析失败的 fallback）
            input_params = tool_call.input
            if "_raw" in input_params and len(input_params) == 1:
                raw = input_params["_raw"]
                logger.warning(
                    "工具 '{}' 收到畸形参数（_raw），尝试返回错误给 LLM 重试",
                    tool_call.name,
                )
                result_block = ToolResultBlock(
                    type="tool_result",
                    name=tool_call.name,
                    tool_call_id=tool_call.id,
                    content=json.dumps({
                        "status": "error",
                        "detail": (
                            f"参数格式错误。你传入的参数无法解析为 JSON 对象。"
                            f"请严格按照工具的参数 schema 重新调用。"
                            f"原始内容（前 200 字符）：{raw[:200]}"
                        ),
                    }, ensure_ascii=False),
                    is_error=True,
                )
            else:
                result = await tool.handler(input_params)
                result_block = ToolResultBlock(
                    type="tool_result",
                    name=tool_call.name,
                    tool_call_id=tool_call.id,
                    content=json.dumps(result, ensure_ascii=False),
                    is_error=False,
                )
                logger.debug(f"工具执行成功: {tool_call.name}")

        except Exception as e:
            trace_error(e)
            result = None
            result_block = ToolResultBlock(
                type="tool_result",
                name=tool_call.name,
                tool_call_id=tool_call.id,
                content=json.dumps(
                    {"status": "error", "detail": str(e)}, ensure_ascii=False
                ),
                is_error=True,
            )
        finally:
            self.tool_calls.append(
                ToolCallRecord(
                    tool_name=tool_call.name,
                    input=tool_call.input,
                    output=result,
                    is_error=result is None and result_block is not None and result_block.is_error
                )
            )

        return result_block
    
    async def execute_tool_calls(
        self,
        tool_calls: List[ToolUseBlock] = []
    ) -> List[ToolResultBlock]:
        
        result_blocks = []
        
        if not len(tool_calls): return result_blocks
        
        for tool_call in tool_calls:
            result = await self.execute_single_tool(tool_call)   
            result_blocks.append(result)
        
        return result_blocks
        
    
