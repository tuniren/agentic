# 一键部署前后端

后端项目和前端项目默认并列放置：

```text
agentic/
  AGENTS.md
  agentic/          # Python 后端
  agentic-ui/       # React 前端
```

在后端目录执行一条命令：

```powershell
python scripts/deploy_all.py
```

也可在前端目录执行：

```powershell
python ../agentic/scripts/deploy_all.py
```

项目约定：完成代码修改和验证后直接执行此脚本发布，不再额外询问部署确认；用户当次明确要求不部署时除外。该约定记录在两个项目上级的 `AGENTS.md`。

## 默认流程

1. 检查目标集群当前前后端镜像，记录发布前状态。
2. 在随机临时数据库执行后端集成测试，然后 pytest / ruff 验证，构建 Python wheel、远端 Docker 镜像，推送内网仓库并预加载到 RKE2。
3. 前端 `npm ci`、单元测试、TypeScript 与 Vite 构建，构建 Nginx 镜像并推送、预加载。
4. 两个构建都成功后，使用本次固定的镜像记录依次发布后端和前端，等待滚动更新。
5. 校验集群内两个镜像 digest 都与本次发布一致。
6. 验证数据库健康、匿名请求被拒绝、登录身份、首页、`/documents` 与 `/keycenter` 的 HTML/JS 与本地构建一致、MCP 十五个工具（十一项知识/记忆及四项 Keycenter）、无 namespace 必填的 schema、当前用户的全库列表/读取/双模式检索、全库收录统计、Keycenter 元数据查询，以及兼容接口和全库的真实文档关键词/语义检索、记忆关键词检索及结果所属分组。
7. 对实际线上地址执行完整 Playwright 浏览器测试，包括独立统计页与列表页、菜单切换、页面滚动和 PC 宽屏布局。

部署探针不写入生产文档、记忆或真实凭据，Keycenter 没有操作记录功能。浏览器用例同时覆盖真实文档读取和拦截的固定测试数据，包括 Keycenter 增删改查；真实语义搜索由 HTTP 部署探针单独检查。

页面：<http://192.168.6.162:30882>；管理页：<http://192.168.6.162:30882/documents>；MCP：<http://192.168.6.162:30881/mcp>。

2026-11-24 已首次通过该脚本完成前后端部署。Pod 两个容器就绪、无重启；健康检查 UP，MCP 暴露十个工具，真实语义/关键词搜索与记忆查询通过，线上 12 项浏览器测试全部通过。另从实际页面完成关键词搜索、切换语义搜索并打开文档全文，未发生页面错误。发布记录位于 `.tools/releases/20261124-003511-4552/deployment.json`。

## 环境和配置

需要 Python 3.12+、OpenSSH、Node.js 22.12+ 及 npm。先在后端执行 `uv sync --extra test` 并使用 `.venv` Python；前端可复用 `.tools/node-path.txt` 中的 Node。当前工作站默认选择已安装的 Chrome 运行浏览器测试；也可通过 `PLAYWRIGHT_CHANNEL` 指定浏览器。

默认 SSH 目标为 `root@192.168.6.162`，需要已配置无交互 SSH。目标机沿用现有 Docker、RKE2、内网镜像仓库和已缓存的 Python/Nginx 基础镜像，本机无需 Docker。

后端沿用 `deploy/settings.local.json` 和现有配置规则，不在一键脚本中重复保存数据库密码或模型密钥。敏感配置由既有后端发布助手通过 SSH 标准输入传输。前端继续在同一 Pod 中通过 Nginx 代理后端；两个独立字段管理器分别管理容器。

## 常用参数

```powershell
# 仅查看流程，不构建、不访问集群、不部署
python scripts/deploy_all.py --dry-run

# node_modules 已按当前 lockfile 安装时，跳过 npm ci
python scripts/deploy_all.py --skip-install

# 非默认前端位置或私有发布配置
python scripts/deploy_all.py --ui-dir C:/source/tuniren/agentic/agentic-ui --settings-file deploy/settings.local.json

# 将现有数据库完整复制为 agentic，切换连接并保留原库
python scripts/deploy_all.py --copy-database agentic

# 可选：指定历史数据分组用于只读验证
python scripts/deploy_all.py --namespace tuai
```

其他参数：`--host`、`--public-host`、`--backend-port`（默认 30881）、`--ui-port`（默认 30882）。两个 NodePort 必须不同，且在 30000..32767 内。`--skip-browser-tests` 仅跳过最后的浏览器用例，HTTP、MCP 和真实搜索验证仍执行。

Windows 上若本项目 Vite 开发服务正在使用原生模块，应先停止开发服务再运行默认 `npm ci`；依赖未变时也可使用 `--skip-install`。

## 日志和回滚

每次执行生成后端 `.tools/releases/<时间戳>-<进程号>/`，包含逐步骤日志、固定的前后端镜像记录和 `deployment.json`。记录只包含镜像、发布路径、验证结果及状态，不包含私有配置或凭据。全部验证通过后更新 `.tools/deployment-latest.json`；失败时脚本返回非零，保留已完成阶段的信息，不把部分发布报告为成功。

后端构建和测试日志位于本次发布目录。底层发布助手会在远端各自的 `before-deploy-*` 目录备份资源。回滚镜像时使用部署记录中的 `beforeImages`，按 [后端发布文档](deployment.md) 和前端发布文档恢复对应容器。

Python 迁移由后端启动时执行，保留已有 Flyway 历史并校验旧表结构和向量维度。镜像回滚不自动删除业务表或迁移记录。

## 应用改名

从旧应用迁移的资源备份、端口接管与自动恢复规则见 [改名说明](rename.md)。旧知识分组保持原值；当前数据库与 schema 统一为 `agentic`，原数据库保留用于恢复。Python 脚本测试会在构建前运行。

统一登录后，发布探针默认以 `liyd` 读取迁移后的数据；全新空库可用环境变量 `AGENTIC_USERNAME=admin`。探针密码可通过 `AGENTIC_PASSWORD` 配置，默认使用初始账号密码。
