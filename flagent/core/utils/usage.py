from flagent.core.configs.schemas import TokenUsage

from typing import List

def merge_usages(usages: List[TokenUsage]):
    input_tokens, output_tokens, total_tokens = 0, 0, 0
    
    for usage in usages:
        input_tokens += usage.input_tokens
        output_tokens += usage.output_tokens
        total_tokens += usage.total_tokens
        
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens
    )