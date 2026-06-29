from flagent.core.configs.schemas import (
    LLMMessage,
    AssistantMessage,
    ContentBlock,
    TextBlock,
    ToolUseBlock,
    ToolResultBlock,
    UserMessage
)

from typing import List, Dict, Any, Optional
import json


def build_openai_messsage(role:str, message: ContentBlock) -> Dict[str, Any]:
    if isinstance(message, TextBlock):
        return{
            "role": role,
            "content": message.text
        }
    elif isinstance(message, ToolUseBlock):
        return {
            "role":"assistant",
            "content":"calling {} with param {}...".format(message.name, message.input)
        }
    elif isinstance(message, ToolResultBlock):
        return{
            "role": "tool",
            "name": message.name,
            "content": json.dumps(message.content, ensure_ascii=False)  if isinstance(message.content, dict) else message.content,
            "tool_call_id": message.tool_call_id
        }
        
def _process_assistant_message(msg: AssistantMessage):
    tool_calls: List[Dict] = []
    for tool_use_block in msg.tool_calls:
        tool_calls.append({
            "id": str(tool_use_block.id),
            "type":"function",
            "function":{
                "name":tool_use_block.name,
                "arguments":json.dumps(
                    tool_use_block.input,
                    ensure_ascii=False
                )
            }
        })
    
    if len(msg.content) and isinstance(msg.content[0], TextBlock):
        return ({
            "role":"assistant",
            "content": msg.content[0].text,
            "tool_calls": tool_calls
        })    
    else:
        return ({
            "role":"assistant",
            "content":"",
            "tool_calls":tool_calls
        })

def build_openai_message_list(messages: List[LLMMessage]) -> List[Dict[str, Any]]:
    """
    Prepend a system message if provided, then append conversation messages.
    """
    # print("messages是:", messages)
    
    result = []
    for msg in messages:
        if isinstance(msg, AssistantMessage):
            result.append(_process_assistant_message(msg))
            continue
        for content in msg.content:
            result.append(build_openai_messsage(msg.role, content)) 
            
    return result

