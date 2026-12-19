type Node = { type: string; value?: string; url?: string; children?: Node[] };
export type Heading = { line: number; title: string; level: number };

export function reportIndex(markdown: string) {
  const headings: Heading[] = [];
  const references = new Map<string, string>();
  let referenceSection = false;
  let fence = "";
  const lines = markdown.split("\n");
  lines.forEach((line, index) => {
    const marker = /^\s*(`{3,}|~{3,})/.exec(line)?.[1];
    if (marker && (!fence || marker[0] === fence[0])) { fence = fence ? "" : marker; return; }
    if (fence) return;
    const heading = /^(#{1,4})\s+(.+)/.exec(line);
    if (heading) {
      headings.push({ line: index + 1, title: heading[2], level: heading[1].length });
      if (heading[1].length <= 2) referenceSection = /^(references|bibliography)$/i.test(heading[2].trim());
    }
    if (referenceSection) {
      const source = /^\[(\d+)\].*?\b(https?:\/\/\S+)\s*$/.exec(line);
      if (source) {
        references.set(source[1], source[2]);
        lines[index] = line.trimEnd() + "  ";
      }
    }
  });
  return { headings, references, markdown: lines.join("\n") };
}

export function remarkCitations(references: Map<string, string>) {
  return function citationPlugin() {
    return (tree: Node) => {
      const visit = (node: Node) => {
        if (!node.children || node.type === "link" || node.type === "code" || node.type === "inlineCode") return;
        node.children = node.children.flatMap((child) => {
          if (child.type !== "text" || !child.value) { visit(child); return [child]; }
          return child.value.split(/(\[\d+\])/).filter(Boolean).map((part) => {
            const id = /^\[(\d+)\]$/.exec(part)?.[1];
            return id && references.has(id) ? { type: "link", url: "#citation-" + id, children: [{ type: "text", value: part }] } : { type: "text", value: part };
          });
        });
      };
      visit(tree);
    };
  };
}
