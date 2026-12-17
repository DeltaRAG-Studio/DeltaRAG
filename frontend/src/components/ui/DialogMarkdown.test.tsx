import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { DialogMarkdown, looksLikeMarkdown } from "./DialogMarkdown";

it("leaves an ordinary sentence as text", () => {
  expect(looksLikeMarkdown("Delete this document.")).toBe(false);
  const html = renderToStaticMarkup(<DialogMarkdown text="Delete this document." />);
  expect(html).toBe("<span>Delete this document.</span>");
});

it("renders markdown that would otherwise show as characters", () => {
  const html = renderToStaticMarkup(
    <DialogMarkdown text={"Use `deltarag login`.\n\n- one\n- two"} />,
  );
  expect(html).toContain("<code>");
  expect(html).toContain("deltarag login");
  expect(html).toContain("<li>");
  expect(html).not.toContain("`deltarag");
});
