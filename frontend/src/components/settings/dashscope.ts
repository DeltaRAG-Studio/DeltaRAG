import type { RoleKey } from "./types";

export type DashScopeRegion = "cn" | "intl";

export const DASHSCOPE_CN_HOST = "dashscope.aliyuncs.com";
export const DASHSCOPE_INTL_HOST = "dashscope-intl.aliyuncs.com";

export const DASHSCOPE_CN_NATIVE_URL = "https://dashscope.aliyuncs.com/api/v1";
export const DASHSCOPE_CN_COMPAT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1";
export const DASHSCOPE_INTL_NATIVE_URL = "https://dashscope-intl.aliyuncs.com/api/v1";
export const DASHSCOPE_INTL_COMPAT_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1";

export function detectDashScopeRegion(baseUrl: string): DashScopeRegion {
  return baseUrl.toLowerCase().includes(DASHSCOPE_INTL_HOST) ? "intl" : "cn";
}

export function isDashScopeUrl(baseUrl: string): boolean {
  const lower = baseUrl.toLowerCase();
  return lower.includes(DASHSCOPE_CN_HOST) || lower.includes(DASHSCOPE_INTL_HOST);
}

export function isDashScopeEndpoint(provider: string, baseUrl: string): boolean {
  return provider === "dashscope" || isDashScopeUrl(baseUrl);
}

export function dashscopeBaseUrl(role: RoleKey, region: DashScopeRegion): string {
  if (role === "llm") {
    return region === "intl" ? DASHSCOPE_INTL_COMPAT_URL : DASHSCOPE_CN_COMPAT_URL;
  }
  return region === "intl" ? DASHSCOPE_INTL_NATIVE_URL : DASHSCOPE_CN_NATIVE_URL;
}
