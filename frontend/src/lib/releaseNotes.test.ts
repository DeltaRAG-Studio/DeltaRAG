import { expect, test } from "vitest";
import { parseReleaseBody } from "./releaseNotes";

const body = `## What's Changed

* **Model pool** by @cary in https://github.com/x/y/pull/1
* Fixed [the quick switcher](https://example.com) and \`inline code\`

<!-- hidden comment -->
Full Changelog: https://github.com/x/y/compare/v0.2.1...v0.2.2`;

test("parses headings, bullets, and strips markdown decoration", () => {
  expect(parseReleaseBody(body)).toEqual([
    { kind: "heading", text: "What's Changed" },
    { kind: "item", text: "Model pool by @cary in https://github.com/x/y/pull/1" },
    { kind: "item", text: "Fixed the quick switcher and inline code" },
  ]);
});

test("returns nothing for an empty or note-less body", () => {
  expect(parseReleaseBody("")).toEqual([]);
  expect(parseReleaseBody("<!-- only a comment -->")).toEqual([]);
});

test("caps the number of rendered blocks", () => {
  const long = Array.from({ length: 80 }, (_, index) => `- item ${index}`).join("\n");
  expect(parseReleaseBody(long, 10)).toHaveLength(10);
});
