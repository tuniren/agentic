# 文档管理接口

管理页 `/documents` 默认展示全库所有格式的文档列表，`/documents?view=stats` 单独展示收录统计。左侧“文档管理”仅包含“文档统计”和“文档列表”两个子菜单；列表使用浏览器页面滚动，不设置内部滚动区，不显示或选择 namespace。旧 `/read` 链接继续可用。接口与 MCP 共用端口，由前端 Nginx 通过 `/api/` 转发。

## 收录概况

`GET /api/documents/stats`

返回 `{total, markdownDocuments, otherDocuments, totalChunks, lastUpdatedAt}`：文档总数、Markdown 数量、其他文档数量、知识片段总数和最近更新时间。空库最后更新时间为 null。统计覆盖整个知识库，不受列表检索词和页码影响；不返回历史分组信息。

## 文档列表

`GET /api/documents?query=&limit=20&offset=0&sort=updatedAt&order=desc`

- `query`：可选，检索标题、来源路径和正文，忽略大小写，最多 1000 个 UTF-16 字符。
- `limit`：每页条数，默认 20，范围 1–100；管理页提供 10 / 20 / 50。
- `offset`：从零开始的偏移。
- `sort`：`updatedAt`（默认）、`title`、`source` 或 `chunks`。
- `format`：`all`（默认）、`markdown` 或 `other`，供 API 客户端按格式筛选。与关键词、分页、排序共同作用；管理界面统一查询 `all`。
- `order`：`desc`（默认）或 `asc`。

返回 `{items, total, limit, offset}`。每项包含 `id, source, title, metadata, chunks, updatedAt` 等摘要字段，不返回全文。所有文件格式都纳入计数和列表，默认按更新时间倒序；同值按 ID 稳定排序。计数与分页来自同一数据库快照。排序字段使用固定白名单，非法值返回 400。`%` 和 `_` 按普通字符检索，不调用 Embedding。

## 查看详情和相对链接

- `GET /api/documents/{documentId}`：按 ID 查找文档摘要，不需要分组。
- `GET /api/documents/resolve?source=docs/next.md&documentId=<currentId>`：优先按当前文档的存储上下文解析相对路径，再全库查找；重名时提示从列表或搜索结果选择。

正文通过 MCP `kb_read_document` 按 documentId 分段读取，仅在打开详情时加载。Markdown 支持阅读/源码切换；其他格式按纯文本展示。URL 保存 document、page、size、query、sort、order、view，详情关闭及统计/列表切换后保留列表状态。旧 URL 的 namespace、format 参数会自动清理。

API 保留可选 namespace 参数兼容旧客户端，管理页面不发送该参数。既有存储字段和 MCP 兼容能力不变。
