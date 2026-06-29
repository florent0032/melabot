"""验证 Phase 3.5 LLM 兜底搜索。

测试场景：
1. BM25 同语言命中（不触发 LLM）
2. BM25 跨语言空结果 → LLM 兜底命中
3. llm_fallback=False 时行为不变
"""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

from flagent.core.tools.tool_search import ToolSearchEngine, CatalogEntry, _tokenize


# ---- 模拟工具 schema ----

def make_tool_schema(name: str, description: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


MOCK_TOOLS = [
    make_tool_schema("search_mcdonalds", "Search for McDonald's restaurant locations near a given address"),
    make_tool_schema("find_starbucks", "Find Starbucks coffee shops nearby"),
    make_tool_schema("get_weather", "获取指定城市的天气信息"),  # 核心工具，不会被延迟
    make_tool_schema("translate_text", "Translate text between languages"),
    make_tool_schema("create_github_issue", "Create a new issue on GitHub repository"),
]


def test_bm25_same_language():
    """同语言查询应直接命中 BM25，不触发 LLM。"""
    print("\n=== Test 1: BM25 同语言命中 ===")
    engine = ToolSearchEngine(context_length=128000, threshold_pct=0.01)  # 低阈值强制激活
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"  # 排除核心工具
    ])

    # 英文查英文
    scored = engine.search("mcdonalds restaurant", limit=5)
    print(f"  query: 'mcdonalds restaurant'")
    print(f"  BM25 hits: {[(s, e.name) for s, e in scored]}")
    assert len(scored) > 0, "英文查英文应该命中"
    assert scored[0][1].name == "search_mcdonalds", f"应命中 search_mcdonalds，实际: {scored[0][1].name}"
    assert scored[0][0] > 0, "BM25 分数应 > 0"
    print("  ✅ 通过")


def test_bm25_cross_language_empty():
    """中文查英文工具，BM25 应返回空或极低分。"""
    print("\n=== Test 2: BM25 跨语言空结果 ===")
    engine = ToolSearchEngine(context_length=128000, threshold_pct=0.01)
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"
    ])

    scored = engine.search("北京大学附近的麦当劳门店", limit=5)
    print(f"  query: '北京大学附近的麦当劳门店'")
    print(f"  BM25 hits: {[(s, e.name) for s, e in scored]}")
    # 跨语言应为空（中文 token 无法匹配英文 token）
    if not scored:
        print("  ✅ BM25 零结果（符合预期，将触发 LLM 兜底）")
    else:
        print(f"  ⚠️ BM25 有结果但分数很低: {scored[0][0]}")
        # 即使有结果，分数也应该很低
        assert scored[0][0] < 2.0, "跨语言 BM25 分数应很低"


async def test_llm_fallback_triggered():
    """BM25 空结果时，LLM 兜底应被触发并返回正确工具。"""
    print("\n=== Test 3: LLM 兜底触发 ===")

    # Mock LLM adapter
    mock_adapter = MagicMock()
    mock_response = MagicMock()
    mock_response.content = ['["search_mcdonalds"]']
    mock_adapter.chat = AsyncMock(return_value=mock_response)

    engine = ToolSearchEngine(
        context_length=128000,
        threshold_pct=0.01,
        llm_fallback=True,
        llm_fallback_score=2.0,
        llm_adapter=mock_adapter,
        llm_model="test-model",
    )
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"
    ])

    result = await engine.dispatch_tool_search({"query": "北京大学附近的麦当劳门店"})
    parsed = json.loads(result)

    print(f"  search_method: {parsed['search_method']}")
    print(f"  matches: {[m['name'] for m in parsed['matches']]}")

    assert parsed["search_method"] == "llm", f"应使用 LLM 搜索，实际: {parsed['search_method']}"
    assert len(parsed["matches"]) > 0, "LLM 应返回匹配结果"
    assert parsed["matches"][0]["name"] == "search_mcdonalds"
    print("  ✅ 通过")

    # 验证 LLM 被正确调用
    mock_adapter.chat.assert_called_once()
    call_args = mock_adapter.chat.call_args
    prompt_content = call_args[0][0][1]["content"]  # user message
    print(f"  LLM prompt 包含: 'search_mcdonalds': {'search_mcdonalds' in prompt_content}")
    print(f"  LLM prompt 包含: 'McDonald': {'McDonald' in prompt_content}")


async def test_llm_fallback_disabled():
    """llm_fallback=False 时，BM25 空结果应直接返回空，不调 LLM。"""
    print("\n=== Test 4: LLM 兜底禁用 ===")

    mock_adapter = MagicMock()
    mock_adapter.chat = AsyncMock()

    engine = ToolSearchEngine(
        context_length=128000,
        threshold_pct=0.01,
        llm_fallback=False,  # 禁用
        llm_adapter=mock_adapter,
        llm_model="test-model",
    )
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"
    ])

    result = await engine.dispatch_tool_search({"query": "北京大学附近的麦当劳门店"})
    parsed = json.loads(result)

    print(f"  search_method: {parsed['search_method']}")
    print(f"  matches count: {len(parsed['matches'])}")

    assert parsed["search_method"] == "bm25", "禁用 LLM 时应为 bm25"
    mock_adapter.chat.assert_not_called()
    print("  ✅ 通过（LLM 未被调用）")


async def test_llm_fallback_no_adapter():
    """没有注入 LLM adapter 时，应安全降级。"""
    print("\n=== Test 5: 无 LLM adapter 安全降级 ===")

    engine = ToolSearchEngine(
        context_length=128000,
        threshold_pct=0.01,
        llm_fallback=True,  # 启用但无 adapter
        llm_adapter=None,    # 无 adapter
    )
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"
    ])

    result = await engine.dispatch_tool_search({"query": "北京大学附近的麦当劳门店"})
    parsed = json.loads(result)

    print(f"  search_method: {parsed['search_method']}")
    assert parsed["search_method"] == "bm25"
    print("  ✅ 通过（安全降级到 BM25）")


async def test_llm_fallback_with_markdown_response():
    """LLM 返回带 markdown 代码块的 JSON 时应正确解析。"""
    print("\n=== Test 6: LLM 返回 markdown 格式 ===")

    mock_adapter = MagicMock()
    mock_response = MagicMock()
    mock_response.content = ['```json\n["search_mcdonalds"]\n```']
    mock_adapter.chat = AsyncMock(return_value=mock_response)

    engine = ToolSearchEngine(
        context_length=128000,
        threshold_pct=0.01,
        llm_fallback=True,
        llm_adapter=mock_adapter,
        llm_model="test-model",
    )
    engine.build_catalog([
        t for t in MOCK_TOOLS
        if t["function"]["name"] != "get_weather"
    ])

    result = await engine.dispatch_tool_search({"query": "麦当劳"})
    parsed = json.loads(result)

    assert parsed["search_method"] == "llm"
    assert parsed["matches"][0]["name"] == "search_mcdonalds"
    print("  ✅ 通过（markdown 格式正确解析）")


async def main():
    print("=" * 50)
    print("Phase 3.5 LLM Fallback 测试")
    print("=" * 50)

    test_bm25_same_language()
    test_bm25_cross_language_empty()
    await test_llm_fallback_triggered()
    await test_llm_fallback_disabled()
    await test_llm_fallback_no_adapter()
    await test_llm_fallback_with_markdown_response()

    print("\n" + "=" * 50)
    print("🎉 所有测试通过！")
    print("=" * 50)


if __name__ == "__main__":
    asyncio.run(main())
