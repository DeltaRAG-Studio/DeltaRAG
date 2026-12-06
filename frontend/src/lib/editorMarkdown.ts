export interface TipTapNode {
  type?: string;
  text?: string;
  content?: TipTapNode[];
  attrs?: Record<string, unknown>;
  marks?: Array<{ type: string; attrs?: Record<string, unknown> }>;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function inlineToHtml(raw: string): string {
  let text = escapeHtml(raw);
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>");
  text = text.replace(/~~([^~]+)~~/g, "<s>$1</s>");
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2">$1</a>');
  return text;
}

/** Best-effort Markdown → HTML for the editor's initial document. */
export function markdownToHtml(markdown: string): string {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const blocks: string[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let code: string[] | null = null;
  let paragraph: string[] = [];

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const text = paragraph.join(" ").trim();
    paragraph = [];
    if (text) blocks.push(`<p>${inlineToHtml(text)}</p>`);
  };
  const flushList = () => {
    if (!list) return;
    const tag = list.ordered ? "ol" : "ul";
    blocks.push(`<${tag}>${list.items.map((item) => `<li>${inlineToHtml(item)}</li>`).join("")}</${tag}>`);
    list = null;
  };
  const flushCode = () => {
    if (!code) return;
    blocks.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
    code = null;
  };

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (line.trim().startsWith("```")) {
      if (code) flushCode();
      else {
        flushParagraph();
        flushList();
        code = [];
      }
      continue;
    }
    if (code) {
      code.push(rawLine);
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    const image = line.match(/^!\[([^\]]*)\]\((\/blobs\/[a-f0-9]{2}\/[a-f0-9]{2}\/[a-f0-9]{64}\.png)\)$/);
    if (image) {
      flushParagraph();
      flushList();
      blocks.push(`<img src="${image[2]}" alt="${escapeHtml(image[1])}">`);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      flushList();
      const level = heading[1].length;
      blocks.push(`<h${level}>${inlineToHtml(heading[2])}</h${level}>`);
      continue;
    }
    if (/^([-*_])\1{2,}$/.test(line.trim())) {
      flushParagraph();
      flushList();
      blocks.push("<hr>");
      continue;
    }
    const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (ordered) {
      flushParagraph();
      if (!list || !list.ordered) {
        flushList();
        list = { ordered: true, items: [] };
      }
      list.items.push(ordered[1]);
      continue;
    }
    const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
    if (bullet) {
      flushParagraph();
      if (!list || list.ordered) {
        flushList();
        list = { ordered: false, items: [] };
      }
      list.items.push(bullet[1]);
      continue;
    }
    if (line.startsWith(">")) {
      flushParagraph();
      flushList();
      blocks.push(`<blockquote><p>${inlineToHtml(line.replace(/^>\s?/, ""))}</p></blockquote>`);
      continue;
    }
    paragraph.push(line);
  }
  flushParagraph();
  flushList();
  flushCode();
  return blocks.join("\n");
}

function inlineToMarkdown(nodes: TipTapNode[] | undefined, parentMarks: string[] = []): string {
  if (!nodes?.length) return "";
  return nodes
    .map((node) => {
      if (node.type === "hardBreak") return "\n";
      if (node.type !== "text" || !node.text) return "";
      const marks = new Set([...parentMarks, ...(node.marks ?? []).map((mark) => mark.type)]);
      let value = node.text;
      if (marks.has("code")) value = `\`${value}\``;
      if (marks.has("bold")) value = `**${value}**`;
      if (marks.has("italic")) value = `*${value}*`;
      if (marks.has("strike")) value = `~~${value}~~`;
      let linkHref: string | undefined;
      for (const mark of node.marks ?? []) {
        if (mark.type === "link") linkHref = String(mark.attrs?.href ?? "");
      }
      if (linkHref) {
        // Keep surrounding spaces outside the link so the Markdown stays valid.
        const leading = value.match(/^\s*/)?.[0] ?? "";
        const trailing = value.match(/\s*$/)?.[0] ?? "";
        const core = value.trim();
        value = core ? `${leading}[${core}](${linkHref})${trailing}` : value;
      }
      return value;
    })
    .join("");
}

/** Serialize the editor document back to Markdown for ingestion. */
export function tiptapToMarkdown(doc: TipTapNode | null | undefined): string {
  if (!doc?.content?.length) return "";
  const lines: string[] = [];

  const renderNode = (node: TipTapNode, depth = 0): void => {
    switch (node.type) {
      case "heading": {
        const level = Math.min(6, Math.max(1, Number(node.attrs?.level ?? 1)));
        lines.push(`${"#".repeat(level)} ${inlineToMarkdown(node.content)}`, "");
        break;
      }
      case "paragraph": {
        const text = inlineToMarkdown(node.content);
        if (text.trim()) lines.push(text, "");
        break;
      }
      case "blockquote": {
        const inner: string[] = [];
        for (const child of node.content ?? []) {
          const text =
            child.type === "paragraph"
              ? inlineToMarkdown(child.content)
              : (child.content ?? []).map((item) => inlineToMarkdown(item.content)).join("");
          if (text.trim()) inner.push(text.trim());
        }
        if (inner.length) lines.push(...inner.map((item) => `> ${item}`), "");
        break;
      }
      case "codeBlock": {
        const code = (node.content ?? []).map((child) => child.text ?? "").join("");
        lines.push("```", code, "```", "");
        break;
      }
      case "bulletList":
      case "orderedList": {
        const ordered = node.type === "orderedList";
        let index = 1;
        for (const item of node.content ?? []) {
          const text = (item.content ?? [])
            .map((child) => (child.type === "paragraph" ? inlineToMarkdown(child.content) : ""))
            .filter(Boolean)
            .join(" ");
          if (text.trim()) {
            lines.push(`${ordered ? `${index}.` : "-"} ${text.trim()}`, ...[]);
            index += 1;
          }
        }
        lines.push("");
        break;
      }
      case "image": {
        const src = String(node.attrs?.src ?? "");
        const alt = String(node.attrs?.alt ?? "").replace(/[\[\]\r\n]/g, " ");
        lines.push(`![${alt}](${src})`, "");
        break;
      }
      case "horizontalRule":
        lines.push("---", "");
        break;
      default:
        for (const child of node.content ?? []) renderNode(child, depth + 1);
    }
  };

  for (const node of doc.content) renderNode(node);
  return lines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}
