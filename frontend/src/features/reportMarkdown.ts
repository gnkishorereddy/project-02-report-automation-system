type Node = { type: string; value?: string; url?: string; children?: Node[] };
export type Heading = { line: number; title: string; level: number };

export function reportIndex(markdown: string) {
  const headings: Heading[] = [];
  const references = new Map<string, string>();
  let referenceSection = false;
  let fence = "";
  const lines = markdown.split("\n");
  for (const [index, line] of lines.entries()) {
    const marker = /^\s*(`{3,}|~{3,})/.exec(line)?.[1][0];
    if (marker && (!fence || marker === fence)) {
      fence = fence ? "" : marker;
      continue;
    }
    if (fence) continue;
    const heading = /^(#{1,4})\s+(.+)/.exec(line);
    if (heading) {
      headings.push({ line: index + 1, title: heading[2], level: heading[1].length });
      if (heading[1].length <= 2) referenceSection = /^(references|bibliography)$/i.test(heading[2].trim());
    }
    if (!referenceSection) continue;
    const source = /^\[(\d+)\].*?\b(https?:\/\/\S+)\s*$/.exec(line);
    if (!source) continue;
    references.set(source[1], source[2]);
    lines[index] = line.trimEnd() + "  ";
  }
  return { headings, references, markdown: lines.join("\n") };
}

export function remarkCitations(references: Map<string, string>) {
  return function citationPlugin() {
    return (tree: Node) => {
      const visit = (node: Node) => {
        if (!node.children || node.type === "link" || node.type === "code" || node.type === "inlineCode") return;
        const children: Node[] = [];
        for (const child of node.children) {
          if (child.type !== "text" || !child.value) {
            visit(child);
            children.push(child);
            continue;
          }
          const text = child.value;
          let offset = 0;
          for (const match of text.matchAll(/\[(\d+)\]/g)) {
            if (match.index > offset) {
              children.push({ type: "text", value: text.slice(offset, match.index) });
            }
            const citation: Node = { type: "text", value: match[0] };
            const id = match[1];
            if (references.has(id)) {
              children.push({ type: "link", url: "#citation-" + id, children: [citation] });
            } else {
              children.push(citation);
            }
            offset = match.index + match[0].length;
          }
          if (offset < text.length) {
            children.push({ type: "text", value: text.slice(offset) });
          }
        }
        node.children = children;
      };
      visit(tree);
    };
  };
}
