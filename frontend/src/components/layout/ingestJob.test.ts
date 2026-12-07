import { expect, it, vi } from "vitest";
import { waitForIngestCommit } from "./ingestJob";
import type { IngestJobStatusView } from "@/api/types";

const queued: IngestJobStatusView = {
  job_id: "job-1", status: "QUEUED", lineage_id: null, version: null, error_message: "",
};

it("polls an accepted upload until the document is visible or the job fails", async () => {
  const committed = { ...queued, status: "COMMITTED", lineage_id: "doc-1", version: 2 } as const;
  const refresh = vi.fn()
    .mockResolvedValueOnce({ ...queued, status: "PARSING" })
    .mockResolvedValueOnce(committed);
  const wait = vi.fn(async () => {});
  expect(await waitForIngestCommit(queued, refresh, wait)).toEqual(committed);
  expect(refresh).toHaveBeenCalledTimes(2);

  const failed = { ...queued, status: "FAILED", error_message: "Invalid document" } as const;
  const refreshFailed = vi.fn().mockResolvedValue(failed);
  expect(await waitForIngestCommit(queued, refreshFailed, wait)).toEqual(failed);
  expect(refreshFailed).toHaveBeenCalledTimes(1);
});
