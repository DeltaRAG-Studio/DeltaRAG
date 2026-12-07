import type { IngestJobStatusView } from "@/api/types";

export async function waitForIngestCommit(
  job: IngestJobStatusView,
  refresh: () => Promise<IngestJobStatusView>,
  wait = () => new Promise<void>((resolve) => setTimeout(resolve, 2000)),
): Promise<IngestJobStatusView> {
  for (let attempt = 0; attempt < 60; attempt += 1) {
    if (job.status !== "QUEUED" && job.status !== "PARSING") break;
    await wait();
    job = await refresh();
  }
  return job;
}
