class UsageRecoder:
    def __init__(self):
        self.usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0
        }
        self.breakdown = {}   # 各模块token
        self.history = []     # 每次记录

    def add(self, name: str, usage: dict):
        for category, tokens in usage.items():
            self.usage[category] += tokens
        self.breakdown[name] = self.breakdown.get(name, 0) + sum(usage.values())

    def snapshot(self, tag: str):
        self.history.append({
            "tag": tag,
            "usage": self.usage.copy(),
            "breakdown": self.breakdown.copy()
        })

    def reset(self):
        self.usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0
        }
        self.breakdown.clear()