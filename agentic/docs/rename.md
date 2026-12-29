# agentic 改名与兼容

程序目录为后端 `agentic/`、前端 `agentic-ui/`；Python 包为 `agentic`，入口为 `python -m agentic`。MCP 身份为 `agentic-knowledge-base`。镜像仓库前缀、Kubernetes 应用资源、发布目录和客户端示例均使用 `agentic`。

鉴权变量为 `AGENTIC_API_KEY`，开发代理变量为 `AGENTIC_MCP_TARGET`。旧的 `SELFAWARE_API_KEY` / `SELFAWARE_MCP_TARGET` 和 `TUAI_API_KEY` / `TUAI_MCP_TARGET` 继续作为兼容回退，新变量优先；旧私有发布文件的 API key 会转换为新变量，避免改名意外取消鉴权。MCP 安装器可将同地址的旧连接名改为新名称，保留鉴权和请求头。

## 当前数据库命名与历史数据

当前 PostgreSQL 数据库和业务 schema 均为 `agentic`。统一发布通过 `--copy-database agentic` 停止应用写入，将旧库完整复制到新库并切换连接；原 `tuai` 库保留用于恢复。迁移在同一事务中把旧 schema 改为 `agentic`，保留表、序列、向量与迁移记录。若现有部署 `DB_MIGRATE=false`，切换时需显式执行迁移，随后继续保持原开关。已有文档的 namespace / source / 正文不做文本替换；现有 `/var/lib/tuai/ollama/models` 模型目录继续挂载，避免丢失模型。V1 / V2 SQL 迁移逐字保留，避免 Flyway 校验失败或生成空数据库。文档中的历史镜像、备份路径继续使用当时的名称。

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

## 2026-12-29 数据库与 schema 改名上线

已从生产 `tuai` 库完整复制到 `agentic` 库，业务 schema 改为 `agentic`；生产 ConfigMap 与本地开发/发布配置均连接新库，原库继续保留。所有历史表逐行摘要和序列状态一致，包括 133 篇文档、568 个片段、15 条记忆、15 条 Keycenter 记录。

此发布使用独立目录 `.tools/db-rename-release/`，仅包含数据库命名变更，未发布工作区中已有的统一登录与用户隔离改动。两台 Codex 的 MCP 连接名已从 `tuai` 改为 `agentic`，保持原连接参数。

61 项后端测试、15 项发布脚本测试、5 项前端单元测试和 11 项线上浏览器测试通过；健康检查、MCP 十五个工具、文档读取及真实关键词/语义检索通过。发布记录：`.tools/db-rename-release/agentic/.tools/releases/20261229-172100-34133/deployment.json`。

## 2026-12-29 统一登录后续发布

统一登录和 V5 用户隔离现已完成上线，取代上述“未发布工作区登录改动”的阶段状态。现有数据归属 `liyd`，本机与 100.11 Codex 使用 `liyd` 请求头连接；数据库继续使用 `agentic`。完整验证结果见 [用户登录说明](auth.md#2026-12-29-上线结果)。
