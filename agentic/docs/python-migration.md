# Python 改写与上线验证（2026-12-29）

后端从 Scala 改写为 Python 3.12+，版本为 0.2.0。使用 FastAPI / Uvicorn、psycopg 异步连接池、httpx 和 PostgreSQL / pgvector。

已删除 Scala 生产源码、Scala 测试、pom.xml、Maven 包装脚本与本地 target。Python 源码位于 `src/agentic/`，依赖声明及锁定位于 `pyproject.toml`、`uv.lock`、`requirements.lock`。本机运行、镜像构建和统一发布脚本均使用 Python。

十一项 MCP 工具的名称、参数、返回字段、无会话 HTTP 协议、可选 namespace、记忆 CAS revision、鉴权和请求大小限制保持兼容。阅读和搜索 API 继续供现有 React / TypeScript 前端使用。

原 V1/V2 SQL 字节保留在 Python 包的 `migrations/` 中；当前使用 `agentic` 数据库和 schema，旧 schema 在事务中改名，表、索引、全局记忆 revision 序列及 Flyway 历史保留。新迁移记录 `agentic.agentic_schema_history` 接管已有结构并记录文件校验值。Embedding profile 和 UTF-16 分块窗口算法保持兼容，现有向量无需重建。

本次验证：

- 38 项后端测试通过，包含真实 PostgreSQL 临时数据库、并发更新、事务回滚、旧 schema 接管，以及官方 MCP Python 客户端通过真实 TCP 调用全部 11 个工具。
- 15 项部署、导入和同步脚本测试通过，ruff 静态检查通过。
- 前端 9 项单元测试、TypeScript / Vite 构建通过。
- 统一脚本完成前后端镜像发布、Kubernetes 更新和上线验证，13 项 Playwright 测试通过。
- 上线后健康检查 UP，MCP 版本 0.2.0；文档关键词/语义检索、记忆关键词检索、全库列表/读取及实际阅读页面通过。
- 发布前后文档计数均为 133，分组计数均为 7；线上现有记忆为 15 条。迁移 V1/V2 均标记 adopted=true，全部临时测试数据库已清理。
- 运行容器为 Python 3.12.16，PID 1 为 `python -m agentic`；上线时 Pod 2/2 Running，重启计数 0。
- 本机启动脚本、Embedding SSH 转发、数据库健康和既有数据的真实语义搜索通过验证，临时服务已停止。

生产写入用例全部在临时数据库执行；生产上线探针只读。公开服务地址：

- 页面：http://192.168.6.162:30882
- MCP：http://192.168.6.162:30881/mcp

成功发布记录：`.tools/releases/20261229-112934-7019/deployment.json`，最新记录：`.tools/deployment-latest.json`。后端镜像 digest 为 `sha256:ecc26dd2c054eaaa09276886a75f09843f2a8e6a39568ae5cdc63cf1c729c93f`。

服务器已有官方 Python 3.12 运行时通过内网镜像代理缓存；构建脚本验证架构与解释器版本后按不可变 digest 使用。该镜像包含独立 Python 运行时，不依赖其他业务应用镜像。

开发及测试命令见 [README](../README.md) 和 [testing.md](testing.md)。
