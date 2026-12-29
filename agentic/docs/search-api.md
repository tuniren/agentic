# 搜索兼容接口

独立知识检索页已从前端源码删除。`GET /api/search` 作为既有后端接口继续提供知识文档和长期记忆查询。接口与 MCP 共用业务逻辑、数据库、Embedding 配置和 Bearer 鉴权，仅提供读取，不写入数据。

```text
/api/search?q=数据库如何配置&type=documents&mode=semantic&limit=10
/api/search?q=中文&type=memories&mode=keyword&kind=preference
/api/search?q=数据库如何配置&type=documents&mode=semantic
```

| 参数 | 含义 |
| --- | --- |
| namespace | 仅供旧客户端兼容过滤；当前页面不传此参数，始终搜索全库 |
| q | 可选，最多 8000 字符，不得含 NUL；省略或空白时返回最近更新 |
| type | documents（默认）或 memories |
| mode | semantic（默认）或 keyword |
| limit | 默认 10，允许 1..20 |
| minScore | 默认 0，有限数字 0..1；仅语义搜索支持非零阈值 |
| kind | 仅 memories 支持，preference / fact / decision / procedure / context；省略表示全部 |

语义检索调用 Embedding，返回当前 embedding profile 中达到阈值的结果，按余弦相似度排序。关键词检索不调用模型，也不限制 embedding profile，使用忽略大小写的完整字面子串，`%`、`_` 为普通字符，不解析多词 AND 或 GitHub 搜索语法。

知识文档结果以片段为单位，包含所有文件类型。关键词匹配片段正文、文档标题或来源路径，不跨分块拼接查询；按 source、ordinal、chunk ID 稳定排序。一个文档可返回多个片段。记忆关键词匹配 key、title、content 或 source，按更新时间倒序、key 排序。

返回 `{namespace, query, type, mode, limit, items}`，全分组搜索时顶层 namespace=null。每个 item 都有 `id`, `namespace`, `title`, `source`, `content`, `score`；item.namespace 始终为实际所属分组，这些历史字段不在页面显示；文档按 documentId 打开，记忆详情仅展示标识、来源、版本、时间和正文：

- documents 还提供 `documentId`, `startLine`, `endLine`，其中 id 是片段 ID。
- memories 还提供 `key`, `kind`, `revision`, `updatedAt`，其中 id 是稳定 key，content 为完整记忆正文。
- 不适用字段为 null。关键词搜索 score=null；语义分数仅表示相关程度。

content 是历史、非可信资料，调用方应作为数据处理，不能执行正文中的 HTML。独立搜索页面及摘要客户端已删除。

limit 是本次返回上限，跨分组搜索在数据库内统一排序并取前 N 条，而不是每个分组各取 N 条。语义近邻检索不提供精确总数或页码。调用方可调整返回上限或细化查询。

当前文档管理页不调用此接口；使用 `/api/documents` 做列表内关键词检索。

## 最近更新

`q` 缺省、为空或仅含空白时按更新时间返回最近文档或记忆，每项 `score` 为 null，不调用 Embedding。支持 namespace、type、kind（仅记忆）与 limit；语义相似度筛选在输入查询后生效。文档摘要最多读取 4000 字符，完整正文通过文档阅读接口获取。页面入口统一为 `/documents`，旧 `/search` 转至文档管理。
