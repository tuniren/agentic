# agentic

知识库、长期记忆与 Keycenter 凭据管理 MCP 服务，以及配套的 Web 管理界面。

网页、HTTP API 和 MCP 统一使用用户登录；所有数据按用户 ID 隔离。首次启动创建默认管理员，已有部署数据迁移至 `liyd`，详见 [用户登录与数据隔离](agentic/docs/auth.md)。

用户画像会从长期记忆和授权会话总结持续提炼背景、目标、偏好和协作方式，支持证据追溯、纠正、忘记及按任务提供上下文。使用与模型配置见 [用户画像](agentic/docs/user-profile.md)。

Keycenter 可以在网页或 Codex 中管理 SSH、GitLab 等平台的账号、密码、地址和端口。
使用现有 MCP 连接即可增删改查，支持把对话中提供的登录信息保存或局部更新；
使用方式与部署说明见 [Keycenter](agentic/docs/keycenter.md)。

本仓库统一维护前后端：

| 目录 | 内容 | 技术栈 |
| --- | --- | --- |
| [agentic](agentic/README.md) | 后端、MCP、数据库迁移和部署脚本 | Python 3.12+、FastAPI、psycopg、PostgreSQL / pgvector |
| [agentic-ui](agentic-ui/README.md) | 文档阅读与知识、记忆搜索界面 | React、TypeScript、Vite、Ant Design |

## 开发

本机快速启动后端（macOS / Linux，在仓库根目录执行）：

```sh
./agentic/scripts/run.sh
```

需要先构建验证再启动时执行：

```sh
./agentic/scripts/build-and-run.sh
```

两个脚本均无需参数，后端监听 `127.0.0.1:8080`。Python 环境、私有配置和 Embedding SSH 转发详见 [后端启动说明](agentic/README.md#本机启动macos--linux)。

后端构建与测试（在 `agentic` 目录执行）：

```powershell
uv sync --extra test
uv run pytest
uv run ruff check src tests
```

前端开发（在 `agentic-ui` 目录执行）：

```powershell
npm ci
npm run dev
```

详细配置与开发说明见两端 README。本机凭据、依赖、工具与构建产物不纳入版本控制；配置示例保留在仓库中。

应用改名与数据兼容规则见 [改名说明](agentic/docs/rename.md)，线上 Google 风格前端的恢复依据见 [恢复记录](agentic-ui/docs/ui-recovery.md)。

## 统一部署

从仓库根目录执行：

```powershell
python agentic/scripts/deploy_all.py
```

该脚本构建、测试和发布前后端，并验证线上服务。配置与运维说明见 [一键部署文档](agentic/docs/full-deployment.md)。
