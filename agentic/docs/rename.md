# agentic 改名与兼容

程序目录为后端 `agentic/`、前端 `agentic-ui/`；Python 包为 `agentic`，入口为 `python -m agentic`。MCP 身份为 `agentic-knowledge-base`。镜像仓库前缀、Kubernetes 应用资源、发布目录和客户端示例均使用 `agentic`。

鉴权变量为 `AGENTIC_API_KEY`，开发代理变量为 `AGENTIC_MCP_TARGET`。旧的 `SELFAWARE_API_KEY` / `SELFAWARE_MCP_TARGET` 和 `TUAI_API_KEY` / `TUAI_MCP_TARGET` 继续作为兼容回退，新变量优先；旧私有发布文件的 API key 会转换为新变量，避免改名意外取消鉴权。MCP 安装器可将同地址的旧连接名改为新名称，保留鉴权和请求头。

## 保留的数据标识

PostgreSQL 数据库、`tuai` schema、Flyway 历史、已入库文档的 namespace / source / 正文，以及 `/var/lib/tuai/ollama/models` 持久化模型目录保持原值。这些名字标识已存在的数据，不能随程序名称替换。V1 / V2 SQL 迁移逐字保留，避免 Flyway 校验失败或生成空数据库。文档中的历史镜像、备份路径继续使用当时的名称。

旧向量的 embedding profile 包含提供者 URL。迁移将旧 URL 保存为 `EMBEDDING_PROFILE_BASE_URL`，保持 profile 的计算结果；实际 HTTP 请求使用新 `EMBEDDING_BASE_URL`。模型名称和维度继续参与 profile 计算，不能把此设置用于替换不同模型。

## 统一部署迁移

运行 `python scripts/deploy_all.py`。脚本读取现有 ConfigMap / Secret 中当前 AppConfig 识别的字段，叠加环境变量和本地私有覆盖项，不输出凭据。其他应用的字段保留在原资源中。临时私有配置权限为 0600，结束时删除。

检测到旧应用仍持有公开 NodePort 时，脚本先完成两端构建和测试，再在 `/root/agentic/renames/<发布号>/legacy.json` 备份旧应用资源。在新 namespace 创建沿用原模型镜像和存储的 Embedding 服务，随后以 ClusterIP 准备新后端和前端。就绪后接管原有 30881 / 30882 端口；HTTP、真实检索和浏览器验收成功后停用旧应用进程。旧资源和持久化数据保留以便恢复。

迁移失败会恢复旧应用的副本数和公开服务端口，并停止准备中的新应用。单独发布脚本的 `--stage` 仅用于统一入口的迁移阶段，不等于完成上线。

前端线上恢复依据见 [UI 恢复记录](../../agentic-ui/docs/ui-recovery.md)。

## 2026-12-14 历史上线验收（tuai → selfaware）

以下记录属于上一轮 `selfaware` 发布，不代表本次 `agentic` 已上线。统一脚本于 17:51（Asia/Shanghai）完成发布，记录为 `.tools/releases/20261214-174937-18918/deployment.json`。新 namespace 内应用 Pod 为 2/2 Ready，Embedding 为 1/1 Ready；旧应用进程已停止，备份资源与数据保留。

29 项后端单元测试、2 项 PostgreSQL 集成测试、13 项 Python 脚本测试、9 项前端单元测试和 13 项线上浏览器测试通过。公开地址的数据库健康、十个 MCP 工具、前端静态资源一致性、最近更新和真实语义/关键词检索通过，原有向量无需重新生成。

页面：<http://192.168.6.162:30882>；阅读页：<http://192.168.6.162:30882/read>；MCP：<http://192.168.6.162:30881/mcp>。

## 2026-12-15 agentic 改名验收

GitHub 仓库为 `tuniren/agentic`，本地仓库根目录为 `/Users/liyd/source/tuniren/agentic`；前后端分别位于 `agentic/` 和 `agentic-ui/`。

统一脚本完成 `selfaware → agentic` 上线迁移，记录为 `.tools/releases/20261215-123203-8527/deployment.json`。29 项后端单元测试、15 项 Python 脚本测试、9 项前端单元测试和 13 项线上浏览器测试通过；另行运行的 2 项 PostgreSQL 集成测试通过，使用独立临时数据库并自动清理。

健康检查、十个 MCP 工具、线上静态资源一致性及真实关键词/语义检索通过；浏览器验证页面标题和品牌为 `agentic`。旧应用进程停止，原数据库、迁移、文档、记忆、embedding profile 和持久化模型保留；原有公开地址与端口继续使用。macOS 上部署脚本自动复用已安装的 Chrome。
