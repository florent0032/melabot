import json
from typing import Any

from pydantic import BaseModel

from .message_registry import MESSAGE_REGISTRY


class MessageSerializer:
    """
    负责：
    - message -> json
    - json -> message
    """

    @staticmethod
    def dumps(message: BaseModel) -> str:
        payload = {
            "__message_type__": message.role,
            "data": message.model_dump(),
        }

        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def loads(data: str) -> Any:
        payload = json.loads(data)

        message_type = payload["__message_type__"]

        model_cls = MESSAGE_REGISTRY.get(message_type)

        if model_cls is None:
            raise ValueError(f"Unknown message type: {message_type}")

        return model_cls.model_validate(payload["data"])