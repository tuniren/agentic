# Python 后端导读

应用入口为 `src/agentic/__main__.py`，通过 Uvicorn 启动 FastAPI。`app.py` 管理连接池、HTTP 客户端生命周期，注册健康、阅读、搜索与 MCP 路由。

`config.py` 提供类型化配置和集中默认值；配置仍来自环境变量，支持已有 JDBC PostgreSQL URL 以及旧 API key 别名。不自动读取 `.env`。

`domain.py` 放置纯校验、内容哈希和分块函数。分块窗口继续以 UTF-16 单元计数，因此中文、emoji 的索引边界与原版本一致。`embeddings.py` 分批调用 OpenAI 兼容接口，检查索引、维度、有限数值与非零向量。

`services.py` 串联校验、读取、模型调用与提交；`store.py` 使用 psycopg 参数化 SQL。文档正文及全部分块在一个事务中更新，模型调用在写事务前完成。记忆使用全局递增 revision，并在 SQL 更新/删除时再次校验 expectedRevision，防止并发覆盖。

`database.py` 管理异步连接池和迁移。统一使用 `agentic` schema，保留历史表名及原 SQL 字节，使用 `agentic_schema_history` 校验迁移文件。已有表在结构与维度检查后被接管，Flyway 历史保持原样；新数据库执行同一组 SQL。

`mcp.py` 实现无会话 Streamable HTTP，`tools.json` 是十一项工具的公开 schema。参数类型错误产生 JSON-RPC 错误，业务校验失败产生 isError 工具结果。namespace 缺省为全库访问；更新已有 source/key 时保留其分组，歧义时要求消歧。

测试位于 `tests/`，运行与真实数据库测试方法见 [testing.md](testing.md)。
