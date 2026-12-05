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
