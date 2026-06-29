from pydantic import BaseModel
from typing import Any, Literal

class StreamEvent(BaseModel):
    type: Literal[
        "text",
        "tool_use",
        "tool_result",
        "loop_detected",
        "budget_exceeded",
        "done",
        "error",
    ] = "text"
    data: Any = None