# AstrBot Session 机制分析

## 架构概述

AstrBot 区分**会话**（聊天窗口）和**对话**（LLM 对话）。一个会话可以有多个对话，用户可以切换。三层存储：

- **SQLite 数据库**：主持久化存储
- **SharedPreferences (sp)**：键值偏好存储，同一数据库支撑
- **内存字典**：`session_conversations` 快速缓存会话到对话的映射

## 会话标识：unified_msg_origin

```python
# astrbot/core/platform/message_session.py (lines 7-30)
# 格式：{platform_id}:{message_type}:{session_id}
# 示例：aiocqhttp:GroupMessage:123456
#        telegram:FriendMessage:789
#        webchat:OtherMessage:uuid-here

@dataclass
class MessageSession:
    platform_id: str      # 平台适配器实例 ID
    message_type: str     # GroupMessage / FriendMessage / OtherMessage
    session_id: str       # 平台特定标识（群 ID、用户 ID、webchat UUID）

    def __str__(self):
        return f"{self.platform_id}:{self.message_type}:{self.session_id}"
```

## 会话-对话分离

```python
# astrbot/core/conversation_mgr.py (lines 17-418)
class ConversationManager:
    session_conversations: dict[str, str]  # umo -> conversation_id（内存缓存）
    db: BaseDatabase                        # 数据库句柄

    def new_conversation(self, umo, ...):
        conv_id = uuid4().hex
        db.create_conversation(ConversationV2(
            conversation_id=conv_id,
            user_id=umo,           # 存储 unified_msg_origin
            content=[],            # JSON 数组，OpenAI 格式消息
            ...
        ))
        session_conversations[umo] = conv_id
        sp.session_put(umo, "sel_conv_id", conv_id)  # 持久化选择

    def switch_conversation(self, umo, conv_id):
        session_conversations[umo] = conv_id
        sp.session_put(umo, "sel_conv_id", conv_id)

    def get_curr_conversation_id(self, umo):
        # 先查内存缓存，再查 SharedPreferences
        if umo in session_conversations:
            return session_conversations[umo]
        conv_id = sp.session_get(umo, "sel_conv_id")
        session_conversations[umo] = conv_id
        return conv_id
```

## 数据库 Schema

### ConversationV2（对话表）

```sql
-- astrbot/core/db/po.py (line 65)
CREATE TABLE conversations (
    inner_conversation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT UNIQUE,         -- UUID
    platform_id     TEXT,
    user_id         TEXT,                -- 存储 unified_msg_origin
    content         TEXT,                -- JSON 数组：OpenAI 格式消息
    title           TEXT,
    persona_id      TEXT,
    token_usage     INTEGER,
    created_at      DATETIME,
    updated_at      DATETIME
);
```

### Preference（偏好表）

```sql
-- astrbot/core/db/po.py (line 199)
CREATE TABLE preferences (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    scope    TEXT,         -- "umo" / "global" / "plugin"
    scope_id TEXT,         -- umo 字符串或 "global"
    key      TEXT,         -- "sel_conv_id", "session_service_config" 等
    value    TEXT,         -- JSON: {"val": <实际值>}
    UNIQUE(scope, scope_id, key)
);
```

### PlatformMessageHistory（平台消息历史）

```sql
-- astrbot/core/db/po.py (line 226)
CREATE TABLE platform_message_history (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    platform_id       TEXT,
    user_id           TEXT,
    sender_id         TEXT,
    sender_name       TEXT,
    content           TEXT,    -- JSON 消息链
    llm_checkpoint_id TEXT     -- 关联到对话历史的检查点
);
CREATE INDEX idx_pmh_checkpoint ON platform_message_history(llm_checkpoint_id);
```

## 检查点系统

检查点是嵌入对话历史的特殊 `_checkpoint` 角色消息，用于关联平台消息历史和 LLM 对话的特定位置。

```python
# astrbot/core/agent/message.py (lines 186-362)
class CheckpointData(BaseModel):
    id: str  # UUID

class CheckpointMessageSegment(Message):
    role = "_checkpoint"
    content: CheckpointData

def bind_checkpoint_messages(messages):
    """加载持久化历史时，将检查点消息移除，附加到前一条消息的 _checkpoint_after 属性"""
    ...

def dump_messages_with_checkpoints(messages):
    """保存时，重新插入检查点消息，过滤 _no_save 标记的部分"""
    ...
```

### 检查点流程

1. Chat 路由为每个请求生成 `llm_checkpoint_id`（UUID）
2. Agent 完成后，`dump_messages_with_checkpoints` 序列化消息，附加 CheckpointMessageSegment
3. 检查点 ID 也存储在 `PlatformMessageHistory.llm_checkpoint_id`
4. 编辑/重新生成时，`_find_turn_range` 定位检查点，识别要修改的轮次
5. Agent 加载历史时，`bind_checkpoint_messages` 将检查点绑定到前一条消息

## SharedPreferences 系统

```python
# astrbot/core/utils/shared_preferences.py (lines 1-229)
class SharedPreferences:
    """三作用域键值存储"""
    # "umo" 作用域：per-session 偏好
    # "global" 作用域：全局偏好
    # "plugin" 作用域：插件配置

    def session_get(umo, key):    # 获取 per-session 偏好
    def session_put(umo, key, val):  # 设置 per-session 偏好
    def global_get(key):           # 全局获取
    def global_put(key, val):      # 全局设置

# 存储格式：value 始终为 {"val": <实际值>}
# 用途：会话-对话映射、会话级 LLM/TTS 开关、自定义 persona、provider 覆盖
```

## 上下文压缩

```python
# astrbot/core/agent/context/manager.py (lines 45-121)
class ContextManager:
    def process(self, messages):
        # 阶段 1：按轮次截断
        if enforce_max_turns != -1:
            messages = truncate_by_turns(messages, enforce_max_turns)

        # 阶段 2：基于 token 的压缩
        if max_context_tokens > 0:
            tokens = count_tokens(messages)
            if tokens > max_context_tokens:
                messages = self.compressor.compress(messages)
```

### 压缩策略

```python
# TruncateByTurnsCompressor (compressor.py:60)
# 阈值：82% token 使用率
# 策略：直接丢弃最旧的 N 轮

# LLMSummaryCompressor (compressor.py:115)
# 使用独立 LLM 总结旧对话历史
# 将消息分为轮次，总结旧轮次，保留最近轮次精确内容
# 摘要注入为 user/assistant 消息对
# 如果摘要仍超限，回退到截断一半
```

### Token 计数

```python
# token_counter.py (line 38)
class EstimateTokenCounter:
    # 中文字符：0.6 token/字
    # 其他字符：0.3 token/字
    # 图片：765 token
    # 音频：500 token
    # 如果 trusted_token_usage > 0（来自 API 响应），使用该值
```

## 多平台会话隔离

每个平台适配器生成唯一的 `platform_id`。umo 格式确保完全隔离：
- 两个不同的 Telegram bot 有不同的 `platform_id`
- 同一用户的群消息和私聊是不同的会话（不同 `message_type`）
- WebChat 会话使用 UUID-based session ID

`PlatformSession` 表存储 webchat 特定的会话信息。非 webchat 平台通过 `ConversationV2.user_id` 隐式存在。

## 搜索能力

```python
# sqlite.py (line 278)
def get_filtered_conversations(platform_ids, search_query, message_types, ...):
    # 搜索 title、content (ILIKE)、user_id、conversation_id
    # 按 message_type 模式过滤
    # 分页支持

# sqlite.py (line 408)
def get_session_conversations(...):
    # JOIN Preference + ConversationV2 + Persona 表
    # 搜索 session_id、对话标题、persona 名称
```

## 关键文件

| 文件 | 用途 |
|------|------|
| `astrbot/core/conversation_mgr.py` | 会话-对话映射、CRUD |
| `astrbot/core/agent/message.py` | 消息模型、检查点系统 |
| `astrbot/core/agent/context/manager.py` | 上下文压缩编排 |
| `astrbot/core/agent/context/compressor.py` | 截断和 LLM 摘要策略 |
| `astrbot/core/agent/context/token_counter.py` | Token 估算 |
| `astrbot/core/agent/context/truncator.py` | 轮次截断、折半截断 |
| `astrbot/core/db/po.py` | 数据库模型 |
| `astrbot/core/db/sqlite.py` | SQLite 实现（2104 行） |
| `astrbot/core/utils/shared_preferences.py` | 键值偏好存储 |
| `astrbot/core/platform/message_session.py` | MessageSession (umo 构造) |
| `astrbot/core/platform_message_history_mgr.py` | 平台消息历史 CRUD |
