# 文档管理接口

全部 API 和 MCP 必须登录，列表、统计、检索和按 ID 读取均只覆盖当前用户的数据。浏览器使用 HttpOnly 会话，其他客户端发送账号密码请求头或 HTTP Basic；详见 [auth.md](auth.md)。

管理页 `/documents` 默认展示全库所有格式的文档列表，`/documents?view=stats` 单独展示收录统计。左侧“文档管理”仅包含“文档统计”和“文档列表”两个子菜单；列表使用浏览器页面滚动，不设置内部滚动区，不显示或选择 namespace。旧 `/read` 链接继续可用。接口与 MCP 共用端口，由前端 Nginx 通过 `/api/` 转发。

## 收录概况

`GET /api/documents/stats`

返回 `{total, markdownDocuments, otherDocuments, totalChunks, lastUpdatedAt}`：文档总数、Markdown 数量、其他文档数量、知识片段总数和最近更新时间。空库最后更新时间为 null。统计覆盖整个知识库，不受列表检索词和页码影响；不返回历史分组信息。

## 文档列表

`GET /api/documents?query=&limit=20&offset=0&sort=updatedAt&order=desc`

- `query`：可选，最多 1000 个 UTF-16 字符。默认按语义检索，不要求标题、路径或正文包含原词。
- `mode`：默认 `semantic`，有搜索词时调用当前 Embedding 模型；`keyword` 保留字面检索供 API 客户端使用，忽略大小写。
- `limit`：每页条数，默认 20，范围 1–100；管理页提供 10 / 20 / 50。
- `offset`：从零开始的偏移。
- `sort`：`relevance`、`updatedAt`、`title`、`source` 或 `chunks`。语义搜索默认按相关度倒序，空搜索及关键词模式默认按更新时间；可显式指定其他排序。
- `format`：`all`（默认）、`markdown` 或 `other`，供 API 客户端按格式筛选。与关键词、分页、排序共同作用；管理界面统一查询 `all`。
- `order`：`desc`（默认）或 `asc`。

返回 `{items, total, limit, offset}`。每项包含 `id, source, title, metadata, chunks, updatedAt` 等摘要字段，不返回全文。语义结果按每篇文档的最高片段相似度计算 `score`，只搜索当前用户、当前 Embedding profile 的数据；同一文档只出现一次，计数和分页按文档计算。所有文件格式都可参与检索，同值按 ID 稳定排序；计数与分页来自同一数据库快照。空搜索不调用 Embedding。关键词模式中 `%` 和 `_` 按普通字符处理。模型失败时返回 503，不静默退回字面搜索。

## 查看详情和相对链接

- `GET /api/documents/{documentId}`：按 ID 查找文档摘要，不需要分组。
- `GET /api/documents/resolve?source=docs/next.md&documentId=<currentId>`：优先按当前文档的存储上下文解析相对路径，再全库查找；重名时提示从列表或搜索结果选择。

正文通过 MCP `kb_read_document` 按 documentId 分段读取，仅在打开详情时加载。Markdown 支持阅读/源码切换；其他格式按纯文本展示。URL 保存 document、page、size、query、sort、order、view，详情关闭及统计/列表切换后保留列表状态。旧 URL 的 namespace、format 参数会自动清理。

API 保留可选 namespace 参数兼容旧客户端，管理页面不发送该参数。既有存储字段和 MCP 兼容能力不变。
