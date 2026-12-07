import type { ResearchReport } from "@/api/types";

export class ReportDigestError extends Error {
  constructor() {
    super("digest-mismatch");
    this.name = "ReportDigestError";
  }
}

export async function sha256Hex(bytes: BufferSource): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((part) => part.toString(16).padStart(2, "0")).join("");
}

export async function downloadVerifiedReport(studyId: string, report: ResearchReport): Promise<void> {
  const response = await fetch(
    `/api/v1/benchmark/research/${encodeURIComponent(studyId)}/report?report_id=${encodeURIComponent(report.id)}`,
    { method: "POST" },
  );
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
    } catch {
      /* keep the status */
    }
    throw new Error(detail);
  }
  const bytes = await response.arrayBuffer();
  const actual = await sha256Hex(bytes);
  const header = (response.headers.get("X-Content-SHA256") || "").toLowerCase();
  if (actual !== report.sha256.toLowerCase() || actual !== header) throw new ReportDigestError();
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/json" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = report.asset;
  anchor.click();
  URL.revokeObjectURL(url);
}
