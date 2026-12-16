import { Cloud, Layers, Server, Sparkles } from "lucide-react";
import type {
  EngineDefaultsView,
  ParserSettingsView,
  SystemSettingsResponse,
  PurposeModels,
  WebFetchSettingsUpdate,
} from "@/api/types";
import type { MessageKey } from "@/i18n";

export const DEFAULT_RERANK_CANDIDATES = 8;

export type PresetId = "dashscope" | "dashscope_intl" | "vllm" | "openai_compat" | "mock";
export type RoleKey = "embedding" | "reranker" | "llm";
export type TestRoleKey = RoleKey | "web_search" | "web_fetch";

export interface ModelProfileDraft {
  id: string;
  label: string;
  role: RoleKey;
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  dimensions: number;
  supports_vision: boolean;
  supports_thinking: boolean;
  context_window: number | null;
  batch_size: number;
  top_n_candidates: number;
  timeout_seconds: number;
  source: string;
}

export interface RoleDraft {
  provider: string;
  model: string;
  default_model: string;
  extra_models: string[];
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  dimensions: number;
  supports_vision: boolean;
  batch_size: number;
  top_n_candidates: number;
  timeout_seconds: number;
}

export interface WebSearchDraft {
  provider: "none" | "tavily" | "exa" | "exa_free" | "deepseek";
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  max_results: number;
  search_depth: "basic" | "advanced";
  timeout_seconds: number;
}

export type WebFetchDraft = Required<WebFetchSettingsUpdate>;

export interface SettingsDraft {
  embedding: RoleDraft;
  reranker: RoleDraft;
  llm: RoleDraft;
  purposes: PurposeModels;
  web_search: WebSearchDraft;
  web_fetch: WebFetchDraft;
  parser: ParserSettingsView;
  engine: EngineDefaultsView;
  model_profiles: ModelProfileDraft[];
  deleted_profile_ids: string[];
}

export interface PresetDef {
  id: PresetId;
  titleKey: MessageKey;
  subKey: MessageKey;
  badgeKey: MessageKey;
  icon: typeof Cloud;
  sharedKeyDefault: boolean;
  embedding: Partial<RoleDraft>;
  reranker: Partial<RoleDraft>;
  llm: Partial<RoleDraft>;
}

export const SELECT_CLS =
  "flex h-9 sm:h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-base sm:text-[13px] text-fg focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:opacity-50";

export const FALLBACK_MODELS: Record<RoleKey, string[]> = {
  embedding: [
    "qwen3-vl-embedding",
    "text-embedding-v4",
    "text-embedding-v3",
    "Qwen/Qwen3-VL-Embedding-2B",
    "Qwen/Qwen3-Embedding-8B",
    "BAAI/bge-m3",
    "text-embedding-3-large",
    "text-embedding-3-small",
  ],
  reranker: [
    "qwen3-vl-rerank",
    "gte-rerank-v2",
    "Qwen/Qwen3-VL-Reranker-2B",
    "Qwen/Qwen3-Reranker-4B",
    "BAAI/bge-reranker-v2-m3",
  ],
  llm: [
    "qwen3.5-plus",
    "qwen3.5-flash",
    "qwen3.8-max",
    "qwen3-max",
    "deepseek-flash",
    "deepseek-v4-pro",
    "deepseek-chat",
    "deepseek-reasoner",
    "deepseek-v3.2",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "claude-sonnet-4-6",
    "claude-opus-4-6",
    "gemini-3.8-flash",
  ],
};

export const PRESETS: PresetDef[] = [
  {
    id: "dashscope",
    titleKey: "settings.presetDashscopeTitle",
    subKey: "settings.presetDashscopeSub",
    badgeKey: "settings.presetDashscopeBadge",
    icon: Cloud,
    sharedKeyDefault: true,
    embedding: {
      provider: "dashscope",
      model: "qwen3-vl-embedding",
      base_url: "https://dashscope.aliyuncs.com/api/v1",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "dashscope",
      model: "qwen3-vl-rerank",
      base_url: "https://dashscope.aliyuncs.com/api/v1",
      supports_vision: true,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    },
    llm: {
      provider: "openai_compat",
      model: "qwen3.5-plus",
      default_model: "qwen3.5-flash",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    },
  },
  {
    id: "dashscope_intl",
    titleKey: "settings.presetDashscopeIntlTitle",
    subKey: "settings.presetDashscopeIntlSub",
    badgeKey: "settings.presetDashscopeIntlBadge",
    icon: Cloud,
    sharedKeyDefault: true,
    embedding: {
      provider: "dashscope",
      model: "qwen3-vl-embedding",
      base_url: "https://dashscope-intl.aliyuncs.com/api/v1",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "dashscope",
      model: "qwen3-vl-rerank",
      base_url: "https://dashscope-intl.aliyuncs.com/api/v1",
      supports_vision: true,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    },
    llm: {
      provider: "openai_compat",
      model: "qwen3.5-plus",
      default_model: "qwen3.5-flash",
      base_url: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    },
  },
  {
    id: "vllm",
    titleKey: "settings.presetVllmTitle",
    subKey: "settings.presetVllmSub",
    badgeKey: "settings.presetVllmBadge",
    icon: Server,
    sharedKeyDefault: false,
    embedding: {
      provider: "vllm",
      model: "Qwen/Qwen3-VL-Embedding-2B",
      base_url: "http://127.0.0.1:8001/v1",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "vllm",
      model: "Qwen/Qwen3-VL-Reranker-2B",
      base_url: "http://127.0.0.1:8002/v1",
      supports_vision: true,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    },
    llm: {
      provider: "vllm",
      model: "Qwen/Qwen2.5-7B-Instruct",
      default_model: "Qwen/Qwen2.5-7B-Instruct",
      base_url: "http://127.0.0.1:8003/v1",
    },
  },
  {
    id: "openai_compat",
    titleKey: "settings.presetOpenaiTitle",
    subKey: "settings.presetOpenaiSub",
    badgeKey: "settings.presetOpenaiBadge",
    icon: Layers,
    sharedKeyDefault: true,
    embedding: {
      provider: "openai_compat",
      model: "text-embedding-v4",
      base_url: "https://api.siliconflow.cn/v1",
      dimensions: 1024,
      supports_vision: false,
      batch_size: 16,
    },
    reranker: {
      provider: "openai_compat",
      model: "Qwen/Qwen3-Reranker-4B",
      base_url: "https://api.siliconflow.cn/v1",
      supports_vision: false,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    },
    llm: {
      provider: "openai_compat",
      model: "deepseek-ai/DeepSeek-V3.2",
      default_model: "Qwen/Qwen3.8-27B",
      base_url: "https://api.siliconflow.cn/v1",
    },
  },
  {
    id: "mock",
    titleKey: "settings.presetMockTitle",
    subKey: "settings.presetMockSub",
    badgeKey: "settings.presetMockBadge",
    icon: Sparkles,
    sharedKeyDefault: false,
    embedding: {
      provider: "mock",
      model: "mock-qwen3-vl-embedding",
      base_url: "local://mock",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "mock",
      model: "mock-qwen3-vl-rerank",
      base_url: "local://mock",
      supports_vision: true,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    },
    llm: {
      provider: "none",
      model: "disabled",
      default_model: "",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    },
  },
];

export function buildDraftFromServer(s: SystemSettingsResponse): SettingsDraft {
  return {
    embedding: {
      provider: s.embedding.provider,
      model: s.embedding.model,
      default_model: "",
      extra_models: [],
      base_url: s.embedding.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: s.embedding.dimensions ?? 1024,
      supports_vision: s.embedding.supports_vision,
      batch_size: s.embedding.batch_size ?? 8,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
      timeout_seconds: s.embedding.timeout_seconds,
    },
    reranker: {
      provider: s.reranker.provider,
      model: s.reranker.model,
      default_model: "",
      extra_models: [],
      base_url: s.reranker.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: 1024,
      supports_vision: s.reranker.supports_vision,
      batch_size: 8,
      top_n_candidates: s.reranker.top_n_candidates ?? DEFAULT_RERANK_CANDIDATES,
      timeout_seconds: s.reranker.timeout_seconds,
    },
    llm: {
      provider: s.llm.provider,
      model: s.llm.model,
      default_model: s.llm.default_model ?? "",
      extra_models: Array.isArray(s.llm.extra_models) ? [...s.llm.extra_models] : [],
      base_url: s.llm.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: 1024,
      supports_vision: false,
      batch_size: 8,
      top_n_candidates: DEFAULT_RERANK_CANDIDATES,
      timeout_seconds: s.llm.timeout_seconds,
    },
    web_search: {
      provider: s.web_search?.provider ?? "exa_free",
      base_url: s.web_search?.base_url ?? "https://mcp.exa.ai/mcp",
      api_key: "",
      clear_api_key: false,
      max_results: s.web_search?.max_results ?? 5,
      search_depth: s.web_search?.search_depth ?? "basic",
      timeout_seconds: s.web_search?.timeout_seconds ?? 20,
    },
    purposes: s.llm.purposes ?? {},
    web_fetch: {
      provider: s.web_fetch?.provider ?? "builtin",
      fallback_to_builtin: s.web_fetch?.fallback_to_builtin ?? true,
      timeout_seconds: s.web_fetch?.timeout_seconds ?? 20,
      api_key: "",
      clear_api_key: false,
    },
    parser: {
      ...s.parser,
      mineru_api_key: "",
      clear_mineru_api_key: false,
    },
    engine: { ...s.engine },
    model_profiles: (s.model_profiles ?? []).map((p) => ({
      id: p.id,
      label: p.label,
      role: p.role,
      provider: p.provider,
      model: p.model,
      base_url: p.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: p.dimensions,
      supports_vision: p.supports_vision,
      supports_thinking: p.supports_thinking,
      context_window: p.context_window,
      batch_size: p.batch_size,
      top_n_candidates: p.top_n_candidates,
      timeout_seconds: p.timeout_seconds,
      source: p.source,
    })),
    deleted_profile_ids: [],
  };
}
