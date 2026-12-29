# agentic 工作约定

此目录包含后端 `agentic` 和前端 `agentic-ui`。

用户已授权：完成本项目的代码修改和验证后，直接使用统一脚本部署前后端，不重复询问是否部署，也不只停在本地构建。若用户当次明确要求不部署，以当次要求为准。

从后端目录运行：

```powershell
python scripts/deploy_all.py
```

从前端目录运行：

```powershell
python ../agentic/scripts/deploy_all.py
```

脚本统一执行前后端构建、测试、镜像发布、Kubernetes 更新及上线验证。发布失败时检查对应步骤日志并修复后继续，未通过上线验证不能宣称部署完成。复用现有私有发布配置，不输出密码、token 或完整 Secret。

## 知识库 MCP

与本项目任务相关时，主动使用可用的 agentic/tuai MCP 检索知识和远程记忆，并按需读取原文、核对当前源码。全部工具可省略 namespace，默认全库使用；不要求用户预先绑定或选择分组。namespace 仅兼容旧数据过滤和重名消歧，后续标签功能另行设计。写入、修改和删除仍需在用户授权范围内。
