"""渐进式工具披露引擎（Progressive Tool Disclosure）。

当可延迟工具的 token 开销超过上下文窗口阈值时，
将它们替换为三个轻量级桥接工具（tool_search / tool_describe / tool_call），
模型通过 BM25 搜索按需发现和调用工具。

核心工具永远不被延迟（见 CORE_TOOLS）。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from flagent.core.llm.adapter import LLMAdapter

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

CHARS_PER_TOKEN = 4.0
DEFAULT_THRESHOLD_PCT = 10.0

# 核心工具：永远不被延迟
CORE_TOOLS = frozenset({
    "execute_shell",
    "read_file", "write_file", "edit_file", "glob_file", "grep_file",
    "memory",
    "kb_manager", "kb_search",
    "corpus_list", "corpus_search",
    "get_weather",
})

TOOL_SEARCH_NAME = "tool_search"
TOOL_DESCRIBE_NAME = "tool_describe"
TOOL_CALL_NAME = "tool_call"

BRIDGE_TOOL_NAMES = frozenset({TOOL_SEARCH_NAME, TOOL_DESCRIBE_NAME, TOOL_CALL_NAME})

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolSearchConfig:
    """工具搜索配置。"""
    enabled: str = "auto"       # "auto" | "on" | "off"
    threshold_pct: float = DEFAULT_THRESHOLD_PCT
    search_default_limit: int = 5
    max_search_limit: int = 20
    llm_fallback: bool = True          # 是否启用 LLM 语义搜索兜底
    llm_fallback_score: float = 2.0    # BM25 最高分低于此值时触发 LLM
    llm_fallback_model: str = ""       # 兜底模型，空字符串 = 复用主模型
    llm_fallback_max_tools: int = 200  # 发给 LLM 的最大工具数

    @classmethod
    def from_raw(cls, raw: Any) -> "ToolSearchConfig":
        if raw is True:
            return cls()
        if raw is False:
            return cls(enabled="off")
        if not isinstance(raw, dict):
            return cls()
        enabled = str(raw.get("enabled", "auto")).strip().lower()
        if enabled in ("true", "1", "yes"):
            enabled = "on"
        elif enabled in ("false", "0", "no"):
            enabled = "off"
        elif enabled not in ("auto", "on", "off"):
            enabled = "auto"
        pct = _safe_float(raw.get("threshold_pct"), DEFAULT_THRESHOLD_PCT)
        pct = max(0.0, min(100.0, pct))
        default_limit = max(1, min(50, _safe_int(raw.get("search_default_limit"), 5)))
        max_limit = max(1, min(100, _safe_int(raw.get("max_search_limit"), 20)))
        default_limit = min(default_limit, max_limit)
        # LLM 兜底配置
        llm_fallback = raw.get("llm_fallback", True)
        if isinstance(llm_fallback, str):
            llm_fallback = llm_fallback.lower() not in ("false", "0", "no")
        llm_fallback = bool(llm_fallback)
        llm_fallback_score = max(0.0, _safe_float(raw.get("llm_fallback_score"), 2.0))
        llm_fallback_model = str(raw.get("llm_fallback_model", "") or "")
        llm_fallback_max_tools = max(10, min(500, _safe_int(raw.get("llm_fallback_max_tools"), 200)))
        return cls(enabled=enabled, threshold_pct=pct,
                   search_default_limit=default_limit, max_search_limit=max_limit,
                   llm_fallback=llm_fallback, llm_fallback_score=llm_fallback_score,
                   llm_fallback_model=llm_fallback_model,
                   llm_fallback_max_tools=llm_fallback_max_tools)


def _safe_int(v: Any, fb: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return fb


def _safe_float(v: Any, fb: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return fb


# ---------------------------------------------------------------------------
# 分词 & BM25
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[A-Za-z0-9一-鿿]+")
_CJK_RANGE = re.compile(r"[一-鿿㐀-䶿]")


def _is_cjk(ch: str) -> bool:
    return bool(_CJK_RANGE.match(ch))


def _tokenize(text: str) -> List[str]:
    """分词：英文按空格/标点拆分，中文额外生成 bigram。

    例如 "北京大学附近麦当劳" → ["北", "京", "大", "学", "附", "近", "麦", "当", "劳",
                                "北京", "京大", "大学", "学附", "附近", "近麦", "麦当", "当劳"]
    bigram 让中文短语匹配更精准。
    """
    if not text:
        return []
    tokens = []
    for raw in _TOKEN_RE.findall(text):
        word = raw.lower()
        # 判断是否含中文
        has_cjk = any(_is_cjk(ch) for ch in word)
        if has_cjk:
            # 中文：逐字 + bigram
            cjk_chars = [ch for ch in word if _is_cjk(ch)]
            tokens.extend(cjk_chars)
            for i in range(len(cjk_chars) - 1):
                tokens.append(cjk_chars[i] + cjk_chars[i + 1])
            # 非中文部分单独加
            non_cjk = [ch for ch in word if not _is_cjk(ch)]
            if non_cjk:
                tokens.append("".join(non_cjk))
        else:
            tokens.append(word)
    return tokens


def _build_search_text(name: str, desc: str, params: dict) -> str:
    """为工具构建搜索文本：名称拆词 + 描述 + 参数名。"""
    name_words = name.replace("_", " ").replace(".", " ").replace("-", " ").replace(":", " ")
    param_names = " ".join((params or {}).get("properties", {}).keys())
    return f"{name_words} {desc} {param_names}"


def _bm25_score(
    query_tokens: List[str],
    doc_tokens: List[str],
    doc_freq: Dict[str, int],
    n_docs: int,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    """标准 BM25 评分，内联实现无外部依赖。"""
    if not doc_tokens:
        return 0.0
    score = 0.0
    dl = len(doc_tokens)
    doc_tf: Dict[str, int] = {}
    for t in doc_tokens:
        doc_tf[t] = doc_tf.get(t, 0) + 1
    for q in query_tokens:
        df = doc_freq.get(q, 0)
        if df == 0:
            continue
        idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
        tf = doc_tf.get(q, 0)
        if tf == 0:
            continue
        norm = tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / max(dl, 1.0)))
        score += idf * norm
    return score


# ---------------------------------------------------------------------------
# 目录条目
# ---------------------------------------------------------------------------


@dataclass
class CatalogEntry:
    name: str
    description: str
    schema: Dict[str, Any]
    toolset: str
    _tokens: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# ToolSearchEngine
# ---------------------------------------------------------------------------


class ToolSearchEngine:
    """渐进式工具披露引擎。

    用法::

        engine = ToolSearchEngine(context_length=128000)
        assembled, activated = engine.assemble(raw_tool_schemas)
        # assembled 发给 LLM
        # 如果 activated，模型会调用桥接工具，由 dispatch_* 方法处理
    """

    def __init__(
        self,
        context_length: int = 128000,
        threshold_pct: float = DEFAULT_THRESHOLD_PCT,
        llm_fallback: bool = True,
        llm_fallback_score: float = 2.0,
        llm_fallback_model: str = "",
        llm_fallback_max_tools: int = 200,
        llm_adapter: Optional["LLMAdapter"] = None,
        llm_model: str = "",
    ):
        self.context_length = context_length
        self.threshold_pct = threshold_pct
        self._catalog: List[CatalogEntry] = []
        self._raw_schemas: Dict[str, Dict[str, Any]] = {}  # name → 原始 schema
        # LLM 兜底配置
        self.llm_fallback = llm_fallback
        self.llm_fallback_score = llm_fallback_score
        self.llm_fallback_model = llm_fallback_model
        self.llm_fallback_max_tools = llm_fallback_max_tools
        self._llm_adapter = llm_adapter
        self._llm_model = llm_model

    # ----- 分类 -----

    def classify(
        self, tool_schemas: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """将工具分为 (核心/可见, 可延迟) 两组。"""
        visible: List[Dict[str, Any]] = []
        deferrable: List[Dict[str, Any]] = []
        for td in tool_schemas:
            fn = td.get("function") or {}
            name = fn.get("name", "")
            if name in BRIDGE_TOOL_NAMES:
                continue
            if name in CORE_TOOLS:
                visible.append(td)
            else:
                deferrable.append(td)
        return visible, deferrable

    # ----- token 估算 -----

    @staticmethod
    def estimate_tokens(schemas: List[Dict[str, Any]]) -> int:
        total_chars = sum(
            len(json.dumps(s, ensure_ascii=False, separators=(",", ":")))
            for s in schemas
        )
        return int(math.ceil(total_chars / CHARS_PER_TOKEN))

    # ----- 阈值门控 -----

    def should_activate(self, deferrable_tokens: int) -> bool:
        threshold = int(self.context_length * (self.threshold_pct / 100.0))
        return deferrable_tokens >= threshold

    # ----- 目录构建 -----

    def build_catalog(self, deferrable: List[Dict[str, Any]]) -> None:
        self._catalog = []
        self._raw_schemas = {}
        for td in deferrable:
            fn = td.get("function") or {}
            name = fn.get("name", "")
            if not name:
                continue
            desc = fn.get("description", "") or ""
            params = fn.get("parameters") or {}
            search_text = _build_search_text(name, desc, params)
            self._catalog.append(CatalogEntry(
                name=name,
                description=desc,
                schema=td,
                toolset="",
                _tokens=_tokenize(search_text),
            ))
            self._raw_schemas[name] = td

    # ----- BM25 搜索 -----

    def search(self, query: str, limit: int = 5) -> List[Tuple[float, CatalogEntry]]:
        """BM25 搜索，返回 [(score, entry), ...] 按分数降序。"""
        query_tokens = _tokenize(query)
        if not query_tokens or not self._catalog:
            return []

        # 文档频率
        doc_freq: Dict[str, int] = {}
        for e in self._catalog:
            for t in set(e._tokens):
                doc_freq[t] = doc_freq.get(t, 0) + 1
        n_docs = len(self._catalog)

        scored: List[Tuple[float, CatalogEntry]] = []
        for entry in self._catalog:
            s = _bm25_score(query_tokens, entry._tokens, doc_freq, n_docs)
            if s > 0:
                scored.append((s, entry))

        # 子串回退
        if not scored:
            ql = query.lower()
            for entry in self._catalog:
                if ql in entry.name.lower():
                    scored.append((0.1, entry))

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:limit]

    def search_entries(self, query: str, limit: int = 5) -> List[CatalogEntry]:
        """返回纯 entry 列表（不带分数），供不需要分数的场景使用。"""
        return [e for _, e in self.search(query, limit)]

    # ----- 桥接工具 Schema -----

    def bridge_tool_schemas(self, deferred_count: int) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": TOOL_SEARCH_NAME,
                    "description": (
                        f"搜索 {deferred_count} 个按需加载的工具。"
                        "返回匹配的工具名称和描述。"
                        f"然后用 {TOOL_DESCRIBE_NAME} 获取完整参数，"
                        f"再用 {TOOL_CALL_NAME} 调用。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "描述你需要的能力，如 '创建GitHub issue'",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "返回数量，默认5",
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": TOOL_DESCRIBE_NAME,
                    "description": (
                        f"加载 {TOOL_SEARCH_NAME} 返回的某个工具的完整参数 Schema。"
                        f"必须在 {TOOL_CALL_NAME} 之前调用。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "工具名称（tool_search 返回的 name）",
                            },
                        },
                        "required": ["name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": TOOL_CALL_NAME,
                    "description": (
                        "调用一个延迟工具。参数格式见 tool_describe 返回的 Schema。"
                        "策略、hook、审批流程与直接列出的工具完全一致。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "工具名称"},
                            "arguments": {"type": "object", "description": "工具参数"},
                        },
                        "required": ["name", "arguments"],
                    },
                },
            },
        ]

    # ----- 组装入口 -----

    def assemble(
        self, tool_schemas: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """组装最终发送给 LLM 的工具列表。

        返回 (assembled_schemas, activated)。
        activated=True 时需要处理桥接工具调用。
        """
        visible, deferrable = self.classify(tool_schemas)
        if not deferrable:
            return tool_schemas, False

        deferrable_tokens = self.estimate_tokens(deferrable)
        if not self.should_activate(deferrable_tokens):
            return tool_schemas, False

        self.build_catalog(deferrable)
        bridge = self.bridge_tool_schemas(len(deferrable))

        logger.info(
            "tool_search activated: {} core visible, {} deferred (~{} tokens, threshold ~{})",
            len(visible), len(deferrable), deferrable_tokens,
            int(self.context_length * (self.threshold_pct / 100.0)),
        )

        return visible + bridge, True

    # ----- 桥接工具 dispatch -----

    async def dispatch_tool_search(self, args: Dict[str, Any]) -> str:
        """执行 tool_search 桥接工具，返回 JSON 字符串。

        BM25 快速路径 + LLM 语义兜底（跨语言场景）。
        """
        query = str(args.get("query") or "").strip()
        if not query:
            return json.dumps({"error": "query is required"}, ensure_ascii=False)

        raw_limit = args.get("limit")
        limit = min(
            self.search_default_limit if raw_limit is None else max(1, _safe_int(raw_limit, 5)),
            self.max_search_limit,
        ) if hasattr(self, "search_default_limit") else _safe_int(raw_limit, 5)

        # Step 1: BM25 快速路径
        scored_hits = self.search(query, limit=limit)
        top_score = scored_hits[0][0] if scored_hits else 0.0
        used_llm = False

        # Step 2: LLM 语义兜底（跨语言 / BM25 低分）
        need_llm = (
            self.llm_fallback
            and self._llm_adapter is not None
            and (
                not scored_hits                         # BM25 零结果
                or top_score < self.llm_fallback_score  # 最高分太低
            )
        )
        if need_llm:
            logger.info(
                "[Phase3] BM25 低分({:.2f})或空结果，触发 LLM 语义搜索: query=\"{}\"",
                top_score, query,
            )
            llm_hits = await self._llm_search(query, limit)
            if llm_hits:
                scored_hits = [(0.0, e) for e in llm_hits]
                used_llm = True

        hits = [entry for _, entry in scored_hits]
        return json.dumps({
            "query": query,
            "total_available": len(self._catalog),
            "search_method": "llm" if used_llm else "bm25",
            "matches": [
                {
                    "name": h.name,
                    "toolset": h.toolset,
                    "description": h.description[:400],
                }
                for h in hits
            ],
        }, ensure_ascii=False)

    async def _llm_search(self, query: str, limit: int) -> List[CatalogEntry]:
        """用 LLM 从工具目录中语义选择匹配的工具（跨语言兜底）。"""
        # 构建工具列表（只发 name + description，省 token）
        tool_list = []
        for entry in self._catalog[: self.llm_fallback_max_tools]:
            tool_list.append(f"- {entry.name}: {entry.description[:200]}")
        tools_text = "\n".join(tool_list)

        messages = [
            {
                "role": "system",
                "content": (
                    "你是一个工具搜索助手。根据用户的查询，从工具列表中选出最相关的工具。"
                    "只返回一个 JSON 数组，包含匹配的工具名称，如 [\"tool_a\", \"tool_b\"]。"
                    "如果没有匹配的工具，返回空数组 []。不要解释。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"用户查询：{query}\n\n"
                    f"可用工具（共 {len(self._catalog)} 个）：\n{tools_text}"
                ),
            },
        ]

        model = self.llm_fallback_model or self._llm_model
        try:
            resp = await self._llm_adapter.chat(messages, model=model, tools=[])
            # LLMResponse.content 是 List[str]，拼接取文本
            content = "".join(resp.content).strip()
            # 提取 JSON 数组（兼容 LLM 返回 ```json [...]``` 的情况）
            m = re.search(r"\[.*\]", content, re.DOTALL)
            if not m:
                logger.warning("LLM fallback: 无法从响应中提取 JSON 数组: {}", content[:200])
                return []
            selected_names = json.loads(m.group())
            if not isinstance(selected_names, list):
                return []
            # 按名称匹配回 catalog
            name_to_entry = {e.name: e for e in self._catalog}
            result = [name_to_entry[n] for n in selected_names if n in name_to_entry]
            logger.info(
                "[Phase3] LLM 语义搜索: query=\"{}\" → 选出 {} 个工具: {}",
                query, len(result), [e.name for e in result[:5]],
            )
            return result[:limit]
        except Exception as e:
            logger.warning("LLM fallback failed: {}", e)
            return []  # 降级回 BM25 结果

    def dispatch_tool_describe(self, args: Dict[str, Any]) -> str:
        """执行 tool_describe 桥接工具，返回 JSON 字符串。"""
        name = str(args.get("name") or "").strip()
        if not name:
            return json.dumps({"error": "name is required"}, ensure_ascii=False)
        if name in BRIDGE_TOOL_NAMES:
            return json.dumps({"error": f"'{name}' is a bridge tool, not a deferred tool"}, ensure_ascii=False)
        if name in CORE_TOOLS:
            return json.dumps({
                "error": f"'{name}' is a core tool and already visible. Call it directly."
            }, ensure_ascii=False)

        schema = self._raw_schemas.get(name)
        if not schema:
            return json.dumps({
                "error": f"'{name}' not found. Run tool_search to refresh."
            }, ensure_ascii=False)

        fn = schema.get("function") or {}
        return json.dumps({
            "name": name,
            "description": fn.get("description", ""),
            "parameters": fn.get("parameters", {}),
        }, ensure_ascii=False)

    def dispatch_tool_call(self, args: Dict[str, Any]) -> Tuple[Optional[str], Dict[str, Any], Optional[str]]:
        """解析 tool_call 桥接工具参数，返回 (tool_name, arguments, error)。

        调用方拿到 tool_name 后直接通过 ToolExecutor 执行。
        """
        name = str(args.get("name") or "").strip()
        if not name:
            return None, {}, "tool_call requires a 'name' argument"
        if name in BRIDGE_TOOL_NAMES:
            return None, {}, f"tool_call cannot invoke '{name}' (it is itself a bridge tool)"
        if name in CORE_TOOLS:
            return None, {}, f"'{name}' is a core tool. Call it directly, not via tool_call."
        if name not in self._raw_schemas:
            return None, {}, f"'{name}' is not in the deferred catalog. Run tool_search to refresh."

        raw_args = args.get("arguments")
        if raw_args is None:
            raw_args = {}
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args)
            except json.JSONDecodeError as e:
                return None, {}, f"tool_call 'arguments' is not valid JSON: {e}"
        if not isinstance(raw_args, dict):
            return None, {}, "tool_call 'arguments' must be an object"

        return name, raw_args, None

    # ----- 便捷属性 -----

    @property
    def search_default_limit(self) -> int:
        return 5

    @property
    def max_search_limit(self) -> int:
        return 20

    @property
    def catalog_size(self) -> int:
        return len(self._catalog)

    @property
    def is_active(self) -> bool:
        return len(self._catalog) > 0


__all__ = [
    "ToolSearchConfig",
    "ToolSearchEngine",
    "CORE_TOOLS",
    "BRIDGE_TOOL_NAMES",
    "TOOL_SEARCH_NAME",
    "TOOL_DESCRIBE_NAME",
    "TOOL_CALL_NAME",
]
