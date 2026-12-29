# 测试

后端需要 Python 3.12+。在后端目录初始化环境：

```bash
uv sync --extra test
.venv/bin/python -m pytest
.venv/bin/python -m ruff check src tests
.venv/bin/python -m unittest discover -s scripts -p 'test_*.py'
```

默认运行配置、Unicode 分块、Embedding HTTP、MCP 协议和浏览器 API 单元测试。未提供 PostgreSQL 管理连接时，真实数据库用例明确显示 skipped。

使用现有发布配置运行完整数据库集成测试：

```bash
.venv/bin/python scripts/test_backend.py
```

脚本通过 SSH 读取已有发布配置，不打印凭据。测试只在随机命名的 `agentic_python_it_*` 临时数据库中执行迁移、读写、向量查询、事务回滚、并发 CAS、版本冲突和旧 schema 接管，结束时删除临时数据库，不迁移管理 URL 指向的数据库。

也可显式设置 `AGENTIC_TEST_POSTGRES_ADMIN_URL`、`AGENTIC_TEST_POSTGRES_USERNAME`、`AGENTIC_TEST_POSTGRES_PASSWORD` 后运行 pytest。测试账号需要创建数据库与安装 pgvector 的权限。测试向量为固定的三维假数据，无需访问真实模型。

前端在 `../agentic-ui` 运行 `npm test`、`npm run build` 和 `npm run test:e2e`。统一发布脚本执行后端与前端测试、镜像构建、上线 HTTP/MCP/搜索验证和 Playwright。生产上线探针只读。
