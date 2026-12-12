import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { MarkdownRenderer } from "./MarkdownRenderer";

it("renders inline and display math with KaTeX", () => {
  const html = renderToStaticMarkup(
    <MarkdownRenderer content={["Inline $x^2$", "", "$$", "a+b=c", "$$"].join("\n")} />,
  );

  expect(html).toContain('class="katex"');
  expect(html).toContain('class="katex-display"');
  expect(html).not.toContain("katex-error");
});

const media = [
  "![diagram](https://media.example/a.png)",
  "![reference][cover]",
  "![local](/blobs/ab/cd/local.png)",
  "[watch](//media.example/video.mp4?clip=1)",
  "[listen](https://media.example/audio.mp3)",
  "[read](https://docs.example/guide)",
  "",
  "[cover]: https://media.example/cover.webp",
].join("\n");

it("never embeds message-selected resources on public shares", () => {
  const html = renderToStaticMarkup(<MarkdownRenderer content={media} publicShare />);
  expect(html).not.toMatch(/<(img|audio|video|source|iframe|link)\b/i);
  expect(html).toContain("diagram");
  expect(html).toContain("reference");
  expect(html).toContain('href="https://docs.example/guide"');
  expect(html).toContain('href="https://media.example/audio.mp3"');
  expect(html).toContain('rel="noopener noreferrer"');
});

it("keeps ordinary chat image and media previews", () => {
  const html = renderToStaticMarkup(<MarkdownRenderer content={media} />);
  expect(html).toContain("<img");
  expect(html).toContain("<audio");
  expect(html).toContain("<video");
});

it("shows Mermaid source without instantiating a diagram on public shares", () => {
  const content = ["```mermaid", "graph LR; A-->B", "```"].join("\n");
  const html = renderToStaticMarkup(<MarkdownRenderer content={content} publicShare />);
  expect(html).toContain("<pre");
  expect(html).toContain("graph LR");
});
