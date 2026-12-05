import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { DiffEvent } from "@/api/types";
import { ChunkDiffCard } from "./ChunkDiffCard";

it("renders the old and new policy values as distinct diff spans", () => {
  const event: DiffEvent = {
    action: "inserted",
    modality: "text",
    chunk_id: "policy-v2",
    anchor_id: "policy",
    section_path: "Returns",
    page_num: 3,
    prev_page_num: 3,
    exact_hash: "1234567890",
    perceptual_hash: null,
    text_preview: "Return within 45 days",
    prev_text_preview: "Return within 30 days",
    blob_uri: null,
    prev_blob_uri: null,
    bbox: null,
    anchor_match_score: null,
    phash_distance: null,
  };

  const html = renderToStaticMarkup(
    <ChunkDiffCard event={event} selected={false} onSelect={() => {}} />,
  );

  expect(html).toContain("Returns");
  expect(html).toMatch(/<span class="[^"]*line-through[^"]*">30<\/span>/);
  expect(html).toMatch(/<span class="[^"]*bg-delta-reused[^"]*">45<\/span>/);
});
