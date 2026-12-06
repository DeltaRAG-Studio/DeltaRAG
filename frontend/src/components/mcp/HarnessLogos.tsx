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
  ModelIcon,
  OpenAI,
  Tavily,
  Vllm,
  Windsurf,
} from "@lobehub/icons";
import { Cpu, Globe } from "lucide-react";

function VsCodeLogo({ size = 20, className }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M96.46 19.65 75.86 9.74a6.24 6.24 0 0 0-7.11 1.2L30.2 46.1 13.43 33.37a4.16 4.16 0 0 0-5.32.25l-5.39 4.9a4.17 4.17 0 0 0-.01 6.16L16.34 50 2.71 55.32a4.17 4.17 0 0 0 .01 6.16l5.39 4.9a4.16 4.16 0 0 0 5.32.25L30.2 53.9l38.55 35.16a6.24 6.24 0 0 0 7.11 1.2l20.6-9.91A6.25 6.25 0 0 0 100 74.72V25.28a6.25 6.25 0 0 0-3.54-5.63ZM75 72.73 45.06 50 75 27.27v45.46Z"
        fill="#0065A9"
      />
      <path
        d="M96.46 19.65 75.86 9.74a6.24 6.24 0 0 0-7.11 1.2L2.72 55.32a4.17 4.17 0 0 0 0 6.16l5.39 4.9a4.16 4.16 0 0 0 5.32.25L93.36 20.1a4.15 4.15 0 0 1 3.1-.45Z"
        fill="#007ACC"
      />
      <path
        d="M96.46 80.35 75.86 90.26a6.24 6.24 0 0 1-7.11-1.2L2.72 44.68a4.17 4.17 0 0 1 0-6.16l5.39-4.9a4.16 4.16 0 0 1 5.32-.25L93.36 79.9a4.15 4.15 0 0 0 3.1.45Z"
        fill="#1F9CF0"
      />
      <path
        d="M75.86 90.26a6.24 6.24 0 0 1-7.11-1.2C71.1 91.4 75 89.74 75 86.42V13.58c0-3.32-3.9-4.98-6.25-2.64a6.24 6.24 0 0 1 7.11-1.2l20.6 9.91A6.25 6.25 0 0 1 100 25.28v49.44a6.25 6.25 0 0 1-3.54 5.63l-20.6 9.91Z"
        fill="#1F9CF0"
      />
    </svg>
  );
}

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
      return <VsCodeLogo size={size} className={className} />;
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
