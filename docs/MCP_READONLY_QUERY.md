# 外部 MCP 客户端只读查询

DeltaRAG Studio 的 `/mcp` 使用 Streamable HTTP。服务或 Agent 可以用工作区 API Key
检索知识库，无需登录会话。Key 的授权上限由创建者当前账户类型、工作区角色及资源策略共同决定。

## 创建只读密钥

在 Studio 切换到目标工作区，打开「设置 → API 访问」（`/settings/api`），选择「新建密钥」：

| 工具 | 最小作用域 | 查询的内容 |
| --- | --- | --- |
| `list_collections` | `docs:read` | 当前工作区内该密钥可读的知识库及其文档/分片计数 |
| `list_files` | `docs:read` | 指定知识库的文档列表（`external_id`、`lineage_id`、当前版本） |
| `search_latest` | `search:read` | 当前生效的文本与视觉区域 |
| `routed_search` | `search:read` | 混合检索及文档章节定位 |
| `time_travel_search` | `time_travel:read` | `at_time` 指定的业务有效时间；可选 `as_known_at` 指定事务视角 |

需要两类查询时勾选这两个作用域；只查现行内容时只勾选 `search:read`。不勾选
`ingest:write`、`docs:delete` 或 `docs:purge`。明文只显示一次，保存到客户端的密钥管理器。
调用时附上 `Authorization: Bearer <WORKSPACE_API_KEY>`，并显式指定该工作区内的
`collection`（或 `collections` 列表）。远程接入使用受信任的 HTTPS 地址。

## 先发现，再检索

外部客户端通常不需要预先知道知识库名称：`list_collections` 只返回该密钥所属工作区、
且调用者有权读取的知识库，跨工作区或未获授权的库不会出现：

```json
{ "total": 1, "collections": [ { "name": "default", "document_count": 292, "active_chunks": 67099 } ] }
```

再把其中的 `name` 交给 `list_files`，即可拿到 `browse_doc_tree`、`compare_versions`
和检索工具 `lineage_ids` 过滤器都接受的标识：

```json
{ "collection": "default", "total": 292, "returned": 100, "offset": 0,
  "files": [ { "external_id": "policies/retention.md", "lineage_id": "lin_...", "current_version": 3 } ] }
```

`list_files` 按修订时间倒序返回，`total` 是完整条数，`limit`（默认 100，上限 1000）与
`offset` 用于分页；`include_deleted=true` 会同时列出已归档文档。两个工具都只读，
在在线演示模式下同样可用。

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
- **工具返回 `isError`**：`content` 文本形如 `code: message`，例如
  `not_found: Collection 'kb' not found. Call list_collections …`。前面的 `code` 用来决定下一步，
  后面的句子说明原因，可直接据此换名称或换 Key。取值：

  | `code` | 含义与下一步 |
  | :--- | :--- |
  | `not_found` | 知识库或文档不存在，先调 `list_collections` / `list_files` 解析名称 |
  | `invalid_argument` | 参数、时间戳或知识库选择器被拒绝，按提示改正后重试 |
  | `unauthorized` | 缺 Key、Key 无效或已吊销，换 Key |
  | `forbidden` | Key 缺少该项作用域，或对 HTTP 客户端传了服务端本地路径 |
  | `budget_exhausted` | 查询预算或速率上限用尽，稍后重试 |
  | `search_busy` | 并发检索被拒，稍后重试 |
  | `request_rejected` | 其他授权阶段拒绝，读消息判断 |

  客户端能列出工具，并不代表有权调用每个工具；未授权的写入、归档和永久删除不会执行。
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

## Codex CLI 带图查询

Codex 的 `--image` 把图片附到提示中，不等于给已配置的 MCP 工具填入 `attachments`。
如果要让工具实际用图搜索，可用本地 stdio 转发脚本。启动时由操作者指定一张本地图、
目标知识库和可信的 Studio MCP 地址；模型只传查询文字及历史时间。脚本读取选定文件，
调用已有的 Streamable HTTP 工具，不会把 Base64 放入模型的工具参数，也不向知识库入库。

在仓库执行 `uv sync --locked` 安装依赖，从密钥管理器把具备 `search:read` 和
`time_travel:read` 的工作区 Key 注入环境变量 `DELTARAG_API_KEY`。把示例中的绝对路径和
URL 换成自己的值；两处图片路径选用同一张图。下面只为本次执行配置 MCP，不修改 Codex 的持久配置。

```bash
codex exec --ephemeral --sandbox read-only --image /absolute/path/chart.png \
  -c 'mcp_servers.deltarag_image.command="/absolute/path/DeltaRAG/.venv/bin/python"' \
  -c 'mcp_servers.deltarag_image.args=["/absolute/path/DeltaRAG/scripts/codex_mcp_image.py","--url","https://studio.example.test/mcp","--collection","default","--image","/absolute/path/chart.png"]' \
  -c 'mcp_servers.deltarag_image.env_vars=["DELTARAG_API_KEY"]' \
  -c 'mcp_servers.deltarag_image.tools.search_latest.approval_mode="approve"' \
  -c 'mcp_servers.deltarag_image.tools.time_travel_search.approval_mode="approve"' \
  -- '用 deltarag_image 先按图查询现行，再查询 2020-06-01T00:00:00Z 的历史。报告引用版本和页码。'
```

只想把图交给 DeltaRAG 而不附入模型提示时，省略最外层的 `--image`，保留脚本参数中的选图。
转发只支持单图（至多 6 MiB），只暴露 `search_latest` 和 `time_travel_search`；选择其他图片时
重新运行。查询 Key 仍是只读，回查证据页可使用具备该知识库阅读权限的 Studio 会话。

维护者验证：`uv run pytest -q tests/test_mcp_multimodal_http.py tests/test_codex_mcp_image.py`。
企业栈 CI 同时运行 SQLite 和真实 PostgreSQL。若要另测真实 Codex 客户端，设置
`DELTARAG_TEST_CODEX_BIN` 为已登录的 Codex 二进制路径，再加 `-s -k real_codex_cli`；
独立测试服务只处理合成图和两版测试 PDF，输出收到的图片哈希以及成功回查的版本和页码。

## Studio 接入外部 MCP

如外部服务测试显示 0 个工具，先查看连接详情。若详情包含 `DNS returned proxy Fake-IP`，为运行
Studio 的进程设置 `DELTARAG_WEB_FETCH_DOH_URL`，例如 `https://1.1.1.1/dns-query`。Compose 部署可在
部署目录的 `.env` 中设置。重新启动 Studio 后，回到该连接器执行一次「测试连接」以刷新工具列表。
仅当本地 DNS 返回代理合成地址时，Studio 才用配置的解析器重新解析域名，再验证实际地址。
