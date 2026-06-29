from typing import Any, Dict, List, Optional
from flagent.core.configs.schemas import LLMMessage, TextBlock, ToolUseBlock, ToolResultBlock, ContentBlock
import json


"""
    单个消息message:LLMMessage的格式形如：
    {
        "role": "user",
        "content": [
            {
                "type": "text",
                "text": "告诉我1+1等于几"
            }
        ]
    }
    需要转换成OpenAI API要求的格式：
    [
    {"role": "user", "content": "告诉我1+1等于几"}
    ]
"""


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
            "content": json.dumps(message.content, ensure_ascii=False)  if isinstance(message.content, dict) else message.content,
            "tool_use_id": message.tool_use_id
        }

def build_openai_message_list(messages: List[LLMMessage]) -> List[Dict[str, Any]]:
    """
    Prepend a system message if provided, then append conversation messages.
    """
    # print("messages是:", messages)
    
    result = []
    for msg in messages:
        for content in msg.content:
                result.append(build_openai_messsage(msg.role, content)) 
            
    return result

    """messages接收到的内容参考如下：
    [LLMMessage(
        role='system',
        content=(
            [
                TextBlock(
                    type='text',
                    text='你是一个出色的助手'
                )
            ]
        )
    ),
    LLMMessage(
        role='user',
        content=[
            TextBlock(
                type='text',
                text='你知道北京今天的天气吗？'
            )
        ]
    ),
    LLMMessage(
        role='assistant',
        content=[
            TextBlock(
                type='text',
                text='我来帮你查询一下北京今天的天气！'
            ),
            ToolUseBlock(
                type='tool_use',
                id='call_-7695600114663943820',
                name='get_weather',
                input={'city': '北京'}
            )
        ]
    ),
    LLMMessage(
        role='tool',
        content=[
            ToolResultBlock(
                type='tool_result',
                tool_use_id='68245795-e132-43ff-8079-ed52f84a11b7',
                content={
                    'city': {'city': '北京'},
                    'temperature': '25°C',
                    'condition': '晴朗'
                },
                is_error=False
            )
        ]
    ),
    LLMMessage(
        role='assistant',
        content=[
            TextBlock(
                type='text',
                text='根据查询结果，北京今天的天气情况如下：\n\n🌤️ **北京今日天气**\n- **温度**：25°C\n- **天气状况**：晴朗\n\n今天北京天气不错，温度适宜，是个晴朗的好天气！记得根据温度适当增减衣物哦。'
            )
        ]
    )
]
    """
