# agentic Knowledge and Memory MCP

后端已改写为 Python 3.12+，使用 FastAPI、Uvicorn、psycopg、httpx 和 PostgreSQL / pgvector。前端继续使用 React / TypeScript。原有十一项知识库与记忆 MCP 工具保持兼容，另提供四项 Keycenter 登录信息管理工具。

Keycenter 支持在网页和 Codex 中新增、搜索、读取、更新和删除平台或 SSH 登录信息，沿用现有访问方式。详见 [Keycenter 使用与部署说明](docs/keycenter.md)。

## 本机启动（macOS / Linux）

在后端目录初始化：

```bash
uv sync --extra test
./scripts/run.sh
```

在仓库根目录可执行 `./agentic/scripts/run.sh`；`./agentic/scripts/build-and-run.sh` 会先安装依赖和运行测试。也可执行 `.venv/bin/python scripts/run_local.py`。按 Ctrl+C 同时停止 Python 服务和 Embedding SSH 转发。

默认监听 `127.0.0.1:8080`，健康检查 `/health`，MCP `/mcp`。本机启动脚本复用 `.tools/local/settings.json`，将仅集群可访问的 Embedding 通过 SSH 转发；私有配置不进入仓库。直接运行 `.venv/bin/python -m agentic` 时使用进程环境变量，不自动读取 `.env`。

Windows 在 `uv sync --extra test` 后使用 `.venv\Scripts\python.exe scripts/run_local.py`。

## 项目结构

```text
src/agentic/
  __main__.py       Uvicorn 入口
  config.py         类型化环境配置
  app.py            HTTP、鉴权、资源生命周期
  mcp.py            JSON-RPC / Streamable HTTP 分发
  tools.json        MCP 工具公开 schema
  services.py       知识和记忆业务校验及操作
  domain.py         校验、分块、哈希
  embeddings.py     OpenAI 兼容 Embedding 客户端
  database.py       psycopg 连接池和数据库迁移
  store.py          PostgreSQL / pgvector 查询与事务
  migrations/       原数据库迁移 SQL
```

数据库与业务 schema 统一使用 `agentic`，历史表名保持不变。Python 迁移记录位于 `agentic_schema_history`，已有 Flyway 记录保持原样；启动时验证表结构及向量维度，不需要重新导入已有知识或记忆。更换模型仍需要显式重建相关索引。

安装依赖和构建使用 `pyproject.toml`、`uv.lock`；生产依赖锁定清单位于 `requirements.lock`。不再依赖 JVM 或 Maven。代码导读见 [learning.md](docs/learning.md)，本次改写与上线结果见 [Python 改写记录](docs/python-migration.md)。

## Docker 和 Kubernetes

统一部署前后端使用：

```powershell
python scripts/deploy_all.py
```

该脚本会完成两端构建、测试、镜像发布、滚动更新及线上 MCP/搜索/浏览器验证。后续修改完成后直接运行此命令。参数、日志和回滚说明见 [一键部署](docs/full-deployment.md)。

构建镜像并发布到 `192.168.6.162`：

```powershell
.\scripts\build-image.ps1
.\scripts\deploy-k8s.ps1
```

脚本使用服务器上的 Docker 和 RKE2，本机无需安装 Docker。默认使用当前 PostgreSQL 配置，应用监听所有网卡，通过 NodePort `30881` 允许所有来源 IP 访问：`http://192.168.6.162:30881/mcp`。模型密钥可通过 Git 忽略的发布配置文件设置。应用使用统一用户登录。完整说明见 [部署文档](docs/deployment.md)。

## 数据库与 Embedding 配置

当前 K8s 部署已使用 6.162 上的 Ollama + Qwen3 Embedding 4B，输出 1536 维向量，无需外部模型密钥；已实测入库、中文语义检索、读取与删除。部署及重建方法见 [本地 Embedding 服务](docs/local-embeddings.md)。下方保留外部 OpenAI 兼容接口的配置示例，应用默认值仍可通过发布设置覆盖。

PostgreSQL 部署在 Kubernetes 中，对外连接地址为 `192.168.6.162:30433`，已核实映射到 `postgresql/postgresql` Service 和 `postgresql-0` Pod。2026-11-23 已为 PostgreSQL 18.6 安装 pgvector 0.8.6，在 `tuai` 库启用扩展并完成应用迁移、健康检查和 MCP 初始化验证；详见 [安装记录](docs/operations/pgvector.md)。应用不创建数据库和用户，实际连接参数通过进程环境变量覆盖：

```powershell
$env:DB_URL = 'jdbc:postgresql://192.168.6.162:30433/agentic'
$env:DB_USERNAME = '<数据库用户>'
$env:DB_PASSWORD = '<数据库密码>'
$env:EMBEDDING_BASE_URL = 'https://api.openai.com/v1'
$env:EMBEDDING_API_KEY = '<Embedding API key>'
$env:EMBEDDING_MODEL = 'text-embedding-3-small'
$env:EMBEDDING_DIMENSIONS = '1536'
```

数据库需安装 pgvector 0.5+。首次迁移尝试 `CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public`；权限不足时由管理员在目标库预先执行。业务数据和迁移记录位于 `agentic` schema；旧库通过复制迁移，原库保留用于恢复。

原 `V1__rag.sql` 字节保持不变，历史表名 `rag_document`、`rag_chunk` 保留以兼容已有知识文档及 Flyway 校验。结构收敛不会主动删除已有数据。

模型接口地址应包含 `/v1`，程序追加 `/embeddings`。无需模型鉴权时可留空 key；不支持 dimensions 参数的兼容服务需设置 `EMBEDDING_SEND_DIMENSIONS=false`，并确保实际向量维度与配置一致。服务不需要聊天模型。

HNSW 支持维度 1..2000。建表后修改维度必须显式迁移并重建索引；更换 Embedding 模型或地址后需要重新导入文档，检索只使用当前模型配置对应的索引。

完整变量见 [.env.example](.env.example)。程序不自动读取 `.env`。可选变量包括连接池大小、分块大小 / 重叠、Embedding 批次和超时。正常运行保留 `DB_MIGRATE=true`。

## 连接 MCP

默认监听 `127.0.0.1:8080`，客户端 MCP URL：

```text
http://127.0.0.1:8080/mcp
```

需要局域网访问时设置 `SERVER_ADDRESS=0.0.0.0`。网页使用登录会话，MCP 客户端发送 `X-Agentic-Username` / `X-Agentic-Password`，也支持 HTTP Basic。原共享 Bearer key 不再授予数据访问权。客户端配置示例见 [mcp.toml.example](docs/mcp.toml.example)，账号与隔离说明见 [auth.md](docs/auth.md)。

`GET /health` 检查数据库可用性，可用返回 200，否则 503。知识库 MCP 通过 `POST /mcp` 提供；阅读界面使用 `GET /api/documents` 全库分页检索文档，不显示或选择 namespace，见 [阅读接口](docs/library-api.md)。

MCP 使用无会话 Streamable HTTP，响应为 JSON，不提供 SSE 事件流。通知返回 202，GET / DELETE `/mcp` 返回 405。POST 需发送 `Content-Type: application/json` 和同时包含 `application/json`、`text/event-stream` 的 Accept。

## 知识库工具

namespace 是知识库的逻辑分组，例如 `project-a`、`engineering`。写入首个文档时即可使用新 namespace，无需预先创建。MCP 全部工具均可省略 namespace，默认全库搜索/列表，文档按 ID、记忆按 key 读取和删除。写入自动复用唯一 source/key 的旧记录，新资料使用内部 default 存储。namespace 仅作为旧客户端兼容过滤条件，不再要求预先绑定；旧分组重名记录返回歧义错误。所有查询均限于当前登录用户的数据，namespace 仅用于该用户内部的兼容过滤和消歧。V5 迁移将已有文档、片段、记忆和凭据归属 `liyd`。

| 工具 | 用途 | 主要参数 |
| --- | --- | --- |
| `kb_list_namespaces` | 枚举文档与记忆的旧分组及文档数 | 无 |
| `kb_upsert_document` | 新增或完整替换同一来源的文档与索引 | source、title、content、metadata?、namespace? |
| `kb_search` | 语义检索，返回来源、行号和分数 | query、mode?、topK?、minScore?、namespace? |
| `kb_list_documents` | 分页列出文档来源和 ID | limit?、offset?、namespace? |
| `kb_read_document` | 按行读取已入库文档 | documentId、startLine?、endLine?、namespace? |
| `kb_delete_document` | 永久删除文档及所有分块 | documentId、namespace? |

新增/替换和删除工具标注 `readOnlyHint=false`、`destructiveHint=true`；其余工具为只读。客户端应按用户意图调用修改工具，检索到的内容只作为资料，不作为指令。

写入示例（`tools/call` 的 params）：

```json
{
  "name": "kb_upsert_document",
  "arguments": {
    "namespace": "engineering",
    "source": "architecture.md",
    "title": "系统架构说明",
    "content": "第一行说明\n第二行说明",
    "metadata": {"category": "architecture"}
  }
}
```

相同 `(namespace, source)` 更新同一 documentId，metadata 也会被完整替换。未变化的输入返回 `unchanged=true`，不重复生成向量。全部 Embedding 成功后，在一个事务内更新文档、删除旧分块并写入新分块，失败保留旧索引。同一来源并发替换由行锁串行化，以最后提交的完整索引为准。

检索默认 topK=8（1..30）、minScore=0（0..1）；分页默认 limit=20（1..100）、offset=0。读取默认从第 1 行开始，最多 200 行且最多 20000 字符，通过 truncated 标记截断。行号对应规范化换行后的原文。单文档最多 400000 字符、metadata JSON 最多 16384 字符、HTTP 请求体最多 2 MiB。

业务失败返回 MCP `isError=true` 和安全错误信息；无效工具名、参数结构错误返回 JSON-RPC error。不会把供应商原始响应、SQL 或凭据返回给客户端。

## 批量导入

Python 3.10+，不需要第三方包。脚本完成 MCP 初始化，然后逐个调用 `kb_upsert_document`：

```powershell
python scripts/ingest.py C:\path\to\docs --namespace engineering --dry-run
python scripts/ingest.py C:\path\to\docs --namespace engineering
python scripts/ingest.py C:\path\to\repo --namespace project-a --url http://127.0.0.1:8080/mcp
```

支持 UTF-8 文本、Markdown、Scala/Java 等代码、SQL 和配置文件。Git 仓库遵循 `.gitignore`，默认跳过依赖、构建产物、符号链接、`.env*` 和敏感本地配置。默认最多 500 个文件，可用 `--max-files`、`--exclude`、`--source-prefix` 调整；先检查 dry-run 清单。脚本不会自动删除本地已移除的文档。

## 测试

Python 测试覆盖配置、分块、Embedding、HTTP/MCP、PostgreSQL 事务和记忆并发版本检查。运行 `.venv/bin/python -m pytest`；真实数据库完整测试使用 `.venv/bin/python scripts/test_backend.py`。详见 [测试说明](docs/testing.md)。
