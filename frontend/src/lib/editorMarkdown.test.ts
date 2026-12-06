import { expect, test } from "vitest";
import { markdownToHtml, tiptapToMarkdown } from "./editorMarkdown";

test("markdown becomes editor blocks with headings and lists", () => {
  const html = markdownToHtml("# Title\n\nIntro **bold** and `code`.\n\n## Steps\n\n- one\n- two\n\n1. first\n2. second");
  expect(html).toContain("<h1>Title</h1>");
  expect(html).toContain("<strong>bold</strong>");
  expect(html).toContain("<code>code</code>");
  expect(html).toContain("<h2>Steps</h2>");
  expect(html).toContain("<ul><li>one</li><li>two</li></ul>");
  expect(html).toContain("<ol><li>first</li><li>second</li></ol>");
});

test("editor JSON serializes back to markdown", () => {
  const doc = {
    type: "doc",
    content: [
      { type: "heading", attrs: { level: 1 }, content: [{ type: "text", text: "Title" }] },
      {
        type: "paragraph",
        content: [
          { type: "text", text: "Plain " },
          { type: "text", text: "bold", marks: [{ type: "bold" }] },
          { type: "text", text: " link", marks: [{ type: "link", attrs: { href: "https://x.test" } }] },
        ],
      },
      {
        type: "bulletList",
        content: [
          { type: "listItem", content: [{ type: "paragraph", content: [{ type: "text", text: "one" }] }] },
          { type: "listItem", content: [{ type: "paragraph", content: [{ type: "text", text: "two" }] }] },
        ],
      },
    ],
  };
  expect(tiptapToMarkdown(doc)).toBe("# Title\n\nPlain **bold** [link](https://x.test)\n\n- one\n- two");
});

test("empty or missing documents serialize to an empty string", () => {
  expect(tiptapToMarkdown(null)).toBe("");
  expect(markdownToHtml("   ")).toBe("");
});
