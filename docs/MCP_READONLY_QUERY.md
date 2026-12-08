# 外部 MCP 客户端只读查询

DeltaRAG Studio 的 `/mcp` 使用 Streamable HTTP。服务或 Agent 可以用工作区 API Key
检索知识库，无需登录会话。Key 的授权上限由创建者当前账户类型、工作区角色及资源策略共同决定。

## 创建只读密钥

在 Studio 切换到目标工作区，打开「设置 → API 访问」（`/settings/api`），选择「新建密钥」：

| 工具 | 最小作用域 | 查询的内容 |
| --- | --- | --- |
| `search_latest` | `search:read` | 当前生效的文本与视觉区域 |
| `routed_search` | `search:read` | 混合检索及文档章节定位 |
| `time_travel_search` | `time_travel:read` | `at_time` 指定的业务有效时间；可选 `as_known_at` 指定事务视角 |

需要两类查询时勾选这两个作用域；只查现行内容时只勾选 `search:read`。不勾选
`ingest:write`、`docs:delete` 或 `docs:purge`。明文只显示一次，保存到客户端的密钥管理器。
调用时附上 `Authorization: Bearer <WORKSPACE_API_KEY>`，并显式指定该工作区内的
`collection`（或 `collections` 列表）。远程接入使用受信任的 HTTPS 地址。

Codex CLI 可复制 Studio「设置 → MCP」里的安装命令。命令使用当前 Studio 地址及
`--bearer-token-env-var DELTARAG_API_KEY`。在启动 Codex 的环境中设置该变量，
配置后开启新会话以重新连接并发现工具。若从 Docker 部署接入，使用实际发布的 Studio 端口。

## 用官方 Python SDK 查询

示例可用仓库锁定的 MCP SDK 2.3.0 运行。设置 `DELTARAG_MCP_URL`（包含 `/mcp`）、
`DELTARAG_API_KEY`、`DELTARAG_COLLECTION` 和 `DELTARAG_QUERY`。如需查询历史内容，
额外设置 `DELTARAG_AT_TIME` 为带时区的 ISO 8601 时间，并为 Key 授予 `time_travel:read`。

```python
import asyncio
import json
import os

import httpx2
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client


async def main():
    arguments = {
        "collection": os.environ["DELTARAG_COLLECTION"],
        "query": os.environ["DELTARAG_QUERY"],
    }
    tool = "search_latest"
    if at_time := os.environ.get("DELTARAG_AT_TIME"):
        tool = "time_travel_search"
        arguments["at_time"] = at_time

    headers = {"Authorization": f"Bearer {os.environ['DELTARAG_API_KEY']}"}
    async with (
        httpx2.AsyncClient(headers=headers) as http,
        streamable_http_client(os.environ["DELTARAG_MCP_URL"], http_client=http) as (read, write),
        ClientSession(read, write, read_timeout_seconds=30) as session,
    ):
        await session.initialize()
        result = await session.call_tool(tool, arguments)
        if not isinstance(result, types.CallToolResult) or result.is_error:
            raise RuntimeError(f"{tool} did not complete; check scopes and workspace.")
        (content,) = result.content
        if not isinstance(content, types.TextContent):
            raise RuntimeError(f"{tool} did not return a text result.")
        for hit in json.loads(content.text)["results"]:
            print(hit["collection"], hit["doc_title"], hit["lineage_id"], hit["version"], hit["page_num"])


asyncio.run(main())
```

显示引用时保留知识库、`lineage_id`、版本与页码；`doc_title` 适合做展示标题。
没有页码的切片可能返回 `null`，此时可以只显示文档和版本。

- **HTTP 401**：检查 Bearer Key 是否缺失、无效或已吊销。吊销后，已初始化的客户端也必须换 Key。
- **工具返回 `isError`**：检查工具作用域、工作区策略和目标知识库。客户端能列出工具，并不代表
  有权调用每个工具；未授权的写入、归档和永久删除不会执行。
- 此路径覆盖文本和附件检索。上传的字节只用于本次查询，服务端本地路径不对 HTTP 客户端开放。

## Streamable HTTP 多模态查询

在 `search_latest`、`time_travel_search` 或 `routed_search` 的工具参数中传入 `attachments`。
每项需要 `filename` 与标准 Base64 编码的 `data_base64`，无需预先上传到知识库。在前面的 SDK 示例中可这样附加一张图片：

```python
from base64 import b64encode
from pathlib import Path

file = Path("chart.png")
arguments["attachments"] = [{"filename": file.name, "data_base64": b64encode(file.read_bytes()).decode()}]
arguments["query"] = "找出使用相同图表的文档"
```

一次最多 4 个附件，解码后共 6 MiB。支持 PNG、JPEG、WebP、GIF、BMP、PDF、DOCX、Markdown、CSV 和纯文本。
图片和文档中的视觉区域共享 3 张查询图像的上限，`routed_search` 每次接收 1 张。纯图查询可将 `query` 设为空字符串。
视觉召回要求目标知识库的嵌入模型支持图像。检查 `retrieval_health` 判断视觉能力或索引状态是否影响了结果。

在 Studio 聊天输入框中可选取、粘贴或拖入文件。模型调用内置 `search_latest` 时，服务端直接传入本轮附件。
可用 `use_attached_image` 和 `use_attached_files` 分别控制视觉及文档文本输入。

## Studio 接入外部 MCP

如外部服务测试显示 0 个工具，先查看连接详情。若详情包含 `DNS returned proxy Fake-IP`，为运行
Studio 的进程设置 `DELTARAG_WEB_FETCH_DOH_URL`，例如 `https://1.1.1.1/dns-query`。Compose 部署可在
部署目录的 `.env` 中设置。重新启动 Studio 后，回到该连接器执行一次「测试连接」以刷新工具列表。
仅当本地 DNS 返回代理合成地址时，Studio 才用配置的解析器重新解析域名，再验证实际地址。
