import {
  Bailian,
  Claude,
  ClaudeCode,
  Cline,
  Codex,
  DeepSeek,
  Exa,
  Firecrawl,
  Grok,
  Jina,
  MCP,
  Microsoft,
  ModelIcon,
  OpenAI,
  Tavily,
  Vllm,
  Windsurf,
} from "@lobehub/icons";
import { Cpu, Globe } from "lucide-react";

/**
 * Official brand logos powered by @lobehub/icons for MCP clients / harnesses,
 * model providers, web search providers, and LLM/embedding/reranker models.
 */
export function HarnessLogo({
  id,
  className = "h-5 w-5",
  size = 20,
}: {
  id: string;
  className?: string;
  size?: number;
}) {
  switch (id) {
    case "cursor":
    case "grok_build":
    case "grok":
      return <Grok size={size} className={className} aria-hidden="true" />;
    case "claude_desktop":
      return <Claude.Color size={size} className={className} aria-hidden="true" />;
    case "claude_code":
      return <ClaudeCode.Color size={size} className={className} aria-hidden="true" />;
    case "vscode":
      return <Microsoft.Color size={size} className={className} aria-hidden="true" />;
    case "windsurf":
      return <Windsurf size={size} className={className} aria-hidden="true" />;
    case "codex":
      return <Codex.Color size={size} className={className} aria-hidden="true" />;
    case "cline":
      return <Cline size={size} className={className} aria-hidden="true" />;
    default:
      return <MCP size={size} className={className} aria-hidden="true" />;
  }
}

export function ProviderBrandIcon({
  provider,
  size = 16,
  className,
}: {
  provider: string;
  size?: number;
  className?: string;
}) {
  switch (provider) {
    case "dashscope":
    case "bailian":
      return <Bailian.Color size={size} className={className} aria-hidden="true" />;
    case "vllm":
      return <Vllm.Color size={size} className={className} aria-hidden="true" />;
    case "openai_compat":
    case "openai":
      return <OpenAI size={size} className={className} aria-hidden="true" />;
    case "tavily":
      return <Tavily.Color size={size} className={className} aria-hidden="true" />;
    case "exa_free":
    case "exa":
      return <Exa.Color size={size} className={className} aria-hidden="true" />;
    case "deepseek":
      return <DeepSeek.Color size={size} className={className} aria-hidden="true" />;
    case "firecrawl":
      return <Firecrawl.Color size={size} className={className} aria-hidden="true" />;
    case "jina":
      return <Jina size={size} className={className} aria-hidden="true" />;
    case "builtin":
      return <MCP size={size} className={className} aria-hidden="true" />;
    case "none":
      return <Globe style={{ width: size, height: size }} className={className} aria-hidden="true" />;
    default:
      return <Cpu style={{ width: size, height: size }} className={className} aria-hidden="true" />;
  }
}

export function AiModelIcon({
  model,
  size = 15,
  className,
}: {
  model?: string;
  size?: number;
  className?: string;
}) {
  const clean = (model || "").trim();
  if (!clean || clean.toLowerCase() === "disabled") {
    return (
      <Cpu
        style={{ width: size, height: size }}
        className={className ?? "shrink-0 text-fg-muted"}
        aria-hidden="true"
      />
    );
  }
  return (
    <ModelIcon
      model={clean}
      size={size}
      type="color"
      className={className ? `shrink-0 ${className}` : "shrink-0"}
    />
  );
}
