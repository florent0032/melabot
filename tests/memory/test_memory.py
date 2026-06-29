"""
Memory 持久化测试（无需网络）。

覆盖阶段 0~3：
- 序列化往返（pydantic message <-> DB）+ dict 向后兼容
- tool_call_id/tool_name 独立列
- active 软删
- SessionManager 生命周期 + 跨实例恢复
- summarize 压缩（含 rolling）
- 旧库迁移
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.memory import SQLiteSessionStore, SessionManager
from flagent.core.configs.schemas import (
    UserMessage,
    AssistantMessage,
    ToolMessage,
    SystemMessage,
    TextBlock,
)
from flagent.core.configs.schemas.tool import ToolUseBlock, ToolResultBlock


def _tmp_db() -> str:
    return os.path.join(tempfile.gettempdir(), f"flagent_test_{uuid.uuid4().hex}.db")


async def test_serialization_roundtrip():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)
    user = UserMessage(content=[TextBlock(text="你好，介绍一下自己")])
    asst = AssistantMessage(
        content=[TextBlock(text="调用工具")],
        tool_calls=[ToolUseBlock(id="t1", name="search", input={"q": "天气"})],
    )
    tool = ToolMessage(content=[ToolResultBlock(name="search", tool_call_id="t1", content="晴天")])
    await store.insert_batch([user, asst, tool])

    loaded = await store.load()
    assert len(loaded) == 3
    assert isinstance(loaded[0], UserMessage)
    assert isinstance(loaded[1], AssistantMessage)
    assert isinstance(loaded[2], ToolMessage)
    assert loaded[1].tool_calls[0].name == "search"
    assert loaded[2].content[0].content == "晴天"


async def test_dict_backward_compat():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)
    await store.insert({"role": "user", "item_type": "note", "content": "摘要"})
    loaded = await store.load()
    assert isinstance(loaded[0], dict) and loaded[0]["content"] == "摘要"


async def test_tool_columns():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)
    await store.insert_batch([
        UserMessage(content=[TextBlock(text="hi")]),
        AssistantMessage(content=[TextBlock(text="call")], tool_calls=[ToolUseBlock(id="t1", name="search", input={})]),
        ToolMessage(content=[ToolResultBlock(name="search", tool_call_id="t1", content="ok")]),
    ])
    rows = sqlite3.connect(db).execute(
        "select role, tool_call_id, tool_name from messages order by id"
    ).fetchall()
    assert rows[1][1] == "t1" and rows[1][2] == "search"
    assert rows[2][1] == "t1" and rows[2][2] == "search"


async def test_soft_delete():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)
    for i in range(4):
        await store.insert(UserMessage(content=[TextBlock(text=f"m{i}")]))
    n = await store.deactivate_before(keep_last_n=2)
    assert n == 2
    assert len(await store.load()) == 2
    assert len(await store.load(include_inactive=True)) == 4


async def test_session_manager_lifecycle():
    db = _tmp_db()
    sm = SessionManager(db_path=db)
    meta = await sm.new(user_key="cli:u1", title="第一个", model="glm-4")
    sid = meta.session_id
    assert await sm.get_current_id("cli:u1") == sid

    store = sm.get_store(sid)
    await store.insert(UserMessage(content=[TextBlock(text="hi")]))

    await sm.touch_usage(sid, input_tokens=10, output_tokens=5, total_tokens=15)
    assert (await sm.get_meta(sid)).total_tokens == 15

    await sm.new(user_key="cli:u1", title="第二个")
    lst = await sm.list(user_key="cli:u1")
    assert len(lst) == 2 and lst[0].title == "第二个"  # 最近更新在前

    await sm.rename(sid, "改名了")
    assert (await sm.get_meta(sid)).title == "改名了"

    await sm.delete(sid)
    assert await sm.get_meta(sid) is None
    assert len(await sm.get_store(sid).load(include_inactive=True)) == 0


async def test_cross_instance_recovery():
    db = _tmp_db()
    sm = SessionManager(db_path=db)
    meta = await sm.new(user_key="cli:u1")
    await sm.get_store(meta.session_id).insert_batch([
        UserMessage(content=[TextBlock(text="a")]),
        AssistantMessage(content=[TextBlock(text="b")], tool_calls=[]),
    ])
    # 模拟重启：新 manager 读同库
    sm2 = SessionManager(db_path=db)
    assert await sm2.get_current_id("cli:u1") == meta.session_id  # DB 回落
    assert len(await sm2.get_store(meta.session_id).load()) == 2


async def test_summarize_compaction():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)

    async def fake_summarizer(old):
        return f"摘要了{len(old)}条"

    for i in range(5):
        await store.insert(UserMessage(content=[TextBlock(text=f"q{i}")]))
        await store.insert(AssistantMessage(content=[TextBlock(text=f"a{i}")], tool_calls=[]))

    did = await store.compact({"mode": "summarize", "preserve_last_n": 4}, summarizer=fake_summarizer)
    assert did is True

    active = await store.load()
    assert len(active) == 5
    assert isinstance(active[0], SystemMessage) and "摘要了6条" in active[0].content[0].text  # summary 领头
    assert active[-1].content[0].text == "a4"
    assert len(await store.load(include_inactive=True)) == 11  # 6 软删 + 4 + 1 摘要
    assert len(await store.get_by_type("summary")) == 1

    # rolling：再来一轮，旧摘要被合并/软删，只保留最新一条
    for i in range(5, 8):
        await store.insert(UserMessage(content=[TextBlock(text=f"q{i}")]))
        await store.insert(AssistantMessage(content=[TextBlock(text=f"a{i}")], tool_calls=[]))
    await store.compact({"mode": "summarize", "preserve_last_n": 4}, summarizer=fake_summarizer)
    active2 = await store.load()
    assert len([m for m in active2 if isinstance(m, SystemMessage)]) == 1
    assert active2[-1].content[0].text == "a7"


async def test_summarize_skips_when_short():
    db = _tmp_db()
    store = SQLiteSessionStore(session_id="s1", db_path=db)

    async def fake_summarizer(old):
        return "x"

    await store.insert(UserMessage(content=[TextBlock(text="only one")]))
    did = await store.compact({"mode": "summarize", "preserve_last_n": 4}, summarizer=fake_summarizer)
    assert did is False


async def test_old_db_migration():
    db = _tmp_db()
    # 造一个没有 tool_call_id/tool_name/active 列的旧表
    c = sqlite3.connect(db)
    c.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,"
        " role TEXT, item_type TEXT NOT NULL DEFAULT 'message', data TEXT NOT NULL,"
        " created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    c.execute(
        "INSERT INTO messages (session_id, role, item_type, data) VALUES (?,?,?,?)",
        ("s1", "user", "message",
         '{"__message_type__":"user","data":{"role":"user","content":[{"type":"text","text":"旧消息"}]}}'),
    )
    c.commit()
    c.close()

    store = SQLiteSessionStore(session_id="s1", db_path=db)  # 触发迁移
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(messages)").fetchall()}
    assert {"tool_call_id", "tool_name", "active"} <= cols
    loaded = await store.load()
    assert len(loaded) == 1 and isinstance(loaded[0], UserMessage)
    assert loaded[0].content[0].text == "旧消息"


TESTS = [
    test_serialization_roundtrip,
    test_dict_backward_compat,
    test_tool_columns,
    test_soft_delete,
    test_session_manager_lifecycle,
    test_cross_instance_recovery,
    test_summarize_compaction,
    test_summarize_skips_when_short,
    test_old_db_migration,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "memory")
