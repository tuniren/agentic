# agentic 文档管理

agentic 知识库管理界面，使用 React、TypeScript、Vite 和原生 CSS。入口为 <http://192.168.6.162:30882/documents>。

## 界面

- 左侧菜单树在“文档管理”下仅保留“文档统计”和“文档列表”，支持手动折叠。界面仅面向 PC 浏览器。
- 默认 `/documents` 直接展示文档列表；`/documents?view=stats` 单独展示全库文档数、Markdown 数、其他格式数和知识片段数。
- 右侧直接显示内容，不设顶部栏、面包屑、页面标题或说明。列表仅保留搜索、刷新、表格和分页；统计页仅保留统计数据和刷新操作。
- 列表支持服务端搜索、排序、分页，显示名称、来源路径、格式、片段数和更新时间。使用浏览器页面滚动，不设表格内部滚动区，完整显示桌面表格列。切换统计与列表保留筛选、排序和页码。
- 点击文档按需打开详情抽屉。Markdown 提供阅读和源码视图，其他格式作为纯文本展示。详情支持复制、下载、元数据和文档内链接。
- `/read` 旧阅读链接仍兼容，`/search` 旧入口会转至文档管理。UI 源码不包含知识检索页。

## 开发与检查

```sh
npm install
npm run dev
npm test
npm run build
PLAYWRIGHT_CHANNEL=chrome npm run test:e2e
```

测试包括 5 项完整读取单测及 9 项浏览器测试，覆盖真实只读接口、分页、筛选、历史、统计/列表切换、宽屏布局、页面滚动、菜单折叠和桌面详情。

统一前后端发布：`python ../agentic/scripts/deploy_all.py`。
