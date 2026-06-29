# MCP 连接断开修复方案

## 问题描述

MCP 服务器连接在空闲一段时间后会断开，导致后续请求无法获取工具列表，错误信息：

```
anyio.ClosedResourceError
```

**时间线示例**：
```
23:13:42 - MCP 工具注册成功（46个工具）
23:14:04 - 最后一次成功的工具调用
23:16:08 - 重新获取工具时失败（约 2 分钟后）
23:16:08 - MCP 工具全部丢失（0 个工具）
```

## 根本原因

### 问题链条

```
1. MCP session 空闲 2+ 分钟
   ↓
2. Session 被关闭（服务器超时/网络问题/SSE 超时）
   ↓
3. 下次请求时调用 convert_mcp_tools()
   ↓
4. list_tools_and_save() 没有重连机制 ❌
   ↓
5. 抛出 anyio.ClosedResourceError
   ↓
6. MCP 工具全部丢失（0 个工具）
```

### 关键代码对比

**有重连机制** ✅ (`call_tool_with_reconnect`):
```python
async def call_tool_with_reconnect(self, tool_name, arguments, ...):
    @retry(
        retry=retry_if_exception_type(anyio.ClosedResourceError),
        stop=stop_after_attempt(2),
        ...
    )
    async def _call_with_retry():
        try:
            return await self.session.call_tool(...)
        except anyio.ClosedResourceError:
            await self._reconnect()  # ✅ 有重连
            raise
```

**没有重连机制** ❌ (`list_tools_and_save` - 修复前):
```python
async def list_tools_and_save(self) -> ListToolsResult:
    if not self.session:
        raise Exception("MCP client is not initialized")
    response = await self.session.list_tools()  # ❌ 直接调用，没有重连
    self.tools = response.tools
    return response
```

## 修复方案

### 方案 1：为 list_tools_and_save 添加重连机制（已实施）

**修改文件**：`flagent/core/tools/mcp/session.py`

**修改内容**：
```python
async def list_tools_and_save(self) -> ListToolsResult:
    if not self.session:
        raise Exception("MCP client is not initialized")

    @retry(
        retry=retry_if_exception_type(anyio.ClosedResourceError),
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=1, min=1, max=3),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    async def _list_tools_with_retry():
        try:
            response = await self.session.list_tools()
            self.tools = response.tools
            return response
        except anyio.ClosedResourceError:
            logger.warning(f"Connection closed while listing tools, triggering reconnect...")
            await self._reconnect()
            raise

    return await _list_tools_with_retry()
```

### 重试策略

- **重试次数**：最多 2 次（stop_after_attempt(2)）
- **等待策略**：指数退避（1-3 秒）
- **重试条件**：仅在 `anyio.ClosedResourceError` 时重试
- **日志记录**：重试前记录警告日志

## 测试验证

运行测试：
```bash
python test_mcp_reconnect.py
```

**测试场景**：
1. ✅ 正常情况下的 list_tools_and_save
2. ✅ session 关闭后自动重连
3. ✅ 重连后仍然失败时正确抛出异常
4. ✅ session 为 None 时正确处理

## 影响范围

### 修改的文件
- `flagent/core/tools/mcp/session.py` - 添加重连机制

### 新增的文件
- `test_mcp_reconnect.py` - 测试脚本
- `docs/mcp-reconnect-fix.md` - 本文档

### 向后兼容性
- ✅ 完全向后兼容
- ✅ 不影响现有 API
- ✅ 不改变函数签名

## 预期效果

修复后：
1. MCP 连接断开时自动重连
2. 重连成功后继续正常工作
3. 用户无感知，无需手动干预
4. 提高系统稳定性

## 监控建议

关注以下日志：
```
Connection closed while listing tools, triggering reconnect...
```

如果频繁出现，可能需要：
1. 检查 MCP 服务器稳定性
2. 调整超时配置
3. 考虑添加 keepalive 机制（方案 3）

## 后续优化建议

1. **添加 keepalive/heartbeat 机制**（方案 3）
   - 定期发送 ping 消息保持连接活跃
   - 防止长时间空闲导致断开

2. **连接池管理**
   - 支持多个连接实例
   - 自动切换到备用连接

3. **健康检查**
   - 定期检查连接状态
   - 主动重建不健康的连接

---

**修复日期**：2026-06-08
**修复版本**：v1.0
**测试状态**：✅ 全部通过
