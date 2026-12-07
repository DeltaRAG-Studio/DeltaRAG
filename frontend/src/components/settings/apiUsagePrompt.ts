import { isZhLocale, type Locale } from "@/i18n";

interface ApiPromptExample {
  scope: string;
  method: string;
  path: string;
  curl: string;
}

const callRules = {
  zh: [
    "你正在为用户调用 DeltaRAG HTTP API。使用下列真实路径、请求体和作用域，按用户的目标选择所需的最少权限。",
    "把工作区 API Key 放在运行环境的 DELTARAG_API_KEY 中，用 Authorization: Bearer 发送。示例只含环境变量占位符。不要把密钥写入聊天回复、代码或日志，也不要把它发给其他服务。",
    "HTTP MCP 使用同一个工作区 Key，以 Authorization: Bearer 连接 MCP 服务。stdio 通过 DELTARAG_API_KEY 环境变量传递。使用真实知识库名称，密钥的工作区和工具权限同时生效。",
    "先调用 GET /api/v1/tools 检查工具及 allowed 字段。参数与响应契约以实例的 OpenAPI 为准。JSON 用 application/json，文件上传用 multipart/form-data，由客户端生成 boundary。查询字符串参数应 URL 编码。",
    "搜索请求传 collection 或 collections，并提供 query 或 image_base64。top_k 范围为 1–50，lineage_ids 用于限定文档。历史检索传 ISO 8601 格式的 at_time（有效时间）；as_known_at 可限定当时已知的版本。",
    "检索响应读取 results 和 retrieval_health。优先引用命中的 document、version、section、page。degraded_empty 或 not_ready 表示降级或未就绪，不能据此断言知识库没有相关内容。",
    "401 检查认证，403 检查密钥作用域和知识库归属，404 检查路径或资源，422 检查参数。解析响应中的 detail。执行写入、归档或清除前确认用户已授权，重复提交前核对上一次是否成功。",
    "如果使用者在另一台机器上，请先确认下面的实例地址可从其运行环境访问，再发起调用。",
  ],
  en: [
    "You are calling the DeltaRAG HTTP API for the user. Use the actual routes, bodies, and scopes below and choose the least privilege needed for the task.",
    "Store the workspace key in the DELTARAG_API_KEY environment variable and send it as Authorization: Bearer. The examples use a placeholder. Keep the key out of replies, source code, logs, and requests to other services.",
    "For HTTP MCP, send the same workspace key as Authorization: Bearer to the MCP server. For stdio, set DELTARAG_API_KEY in the server environment. Use explicit knowledge base names within the key’s workspace and tool scopes.",
    "Start with GET /api/v1/tools and check each tool's allowed flag. Use the instance's OpenAPI schema for parameter and response contracts. Use application/json for JSON and multipart/form-data with a client-generated boundary for files. URL-encode query parameters.",
    "For search, pass collection or collections and provide query or image_base64. top_k is 1–50, and lineage_ids limits document scope. For historical retrieval, pass ISO 8601 at_time for effective time and optionally as_known_at for the transaction-time view.",
    "Read results and retrieval_health from search responses. Cite document, version, section, and page where available. A degraded_empty or not_ready response signals degradation or an unfinished index, so it cannot establish that the knowledge base has no related content.",
    "For 401 check authentication, for 403 check key scope and workspace ownership, for 404 check the route or resource, and for 422 check request validation. Read the response detail. Confirm user authorization before writes, archives, or purges, and check whether the last request succeeded before retrying a mutation.",
    "If running on a different machine, verify that the instance address below is reachable from that environment before calling it.",
  ],
} satisfies Record<"zh" | "en", string[]>;

export function buildApiUsagePrompt(locale: Locale, origin: string, examples: ApiPromptExample[]) {
  const bucket = isZhLocale(locale) ? "zh" : "en";
  const intro = bucket === "zh"
    ? ["# DeltaRAG API 调用说明", "实例地址", "接口规范", "调用示例（请按任务替换示例参数）"]
    : ["# DeltaRAG API calling guide", "Base URL", "OpenAPI schema", "Examples (substitute task-specific values)"];
  const [heading, baseLabel, schemaLabel, examplesLabel] = intro;
  return [
    heading,
    ...callRules[bucket],
    baseLabel + " " + origin + "\n" + schemaLabel + " " + origin + "/openapi.json",
    "## " + examplesLabel,
    ...examples.map(({ method, path, scope, curl }) => [
      "### " + method + " " + path + (scope ? " (" + scope + ")" : ""),
      "```bash",
      curl,
      "```",
    ].join("\n")),
  ].join("\n\n");
}
