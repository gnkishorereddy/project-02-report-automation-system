import { describe, expect, it } from "vitest";
import { remarkCitations, reportIndex } from "./reportMarkdown";

describe("report citations", () => {
  it("indexes actual headings and references, ignoring fenced examples", () => {
    const markdown = "# Transit\n```md\n## Example\n```\n## Findings\nStudy [1]\n## References\n[1] Report — https://transport.gov/report";
    const index = reportIndex(markdown);
    expect(index.headings.map((item) => item.title)).toEqual(["Transit", "Findings", "References"]);
    expect(index.references.get("1")).toBe("https://transport.gov/report");
    expect(index.markdown).toContain("[1] Report — https://transport.gov/report  ");
  });
  it("keeps reference sections through subheadings but skips fenced text", () => {
    const index = reportIndex([
      "## Bibliography",
      "### Sources",
      "[01] First https://a.example",
      "~~~",
      "```",
      "[2] Fenced https://b.example",
      "~~~",
      "[01] Later https://c.example",
      "## Appendix",
      "[3] Outside https://d.example",
    ].join("\n"));
    expect([...index.references]).toEqual([["01", "https://c.example"]]);
    expect(index.headings.map(({ line }) => line)).toEqual([1, 2, 9]);
    expect(index.markdown.split("\n")[2]).toBe("[01] First https://a.example  ");
    expect(index.markdown.split("\n")[5]).toBe("[2] Fenced https://b.example");
  });

  it("keeps adjacent unknown citations and skips links and code nodes", () => {
    const existingLink = { type: "link", url: "/existing", children: [{ type: "text", value: "[1]" }] };
    const code = { type: "code", value: "[1]" };
    const root = {
      type: "root",
      children: [
        { type: "text", value: "[2][1][2] end" },
        existingLink,
        code,
      ],
    };
    remarkCitations(new Map([["1", "https://a.example"]]))()(root);
    expect(root.children).toEqual([
      { type: "text", value: "[2]" },
      { type: "link", url: "#citation-1", children: [{ type: "text", value: "[1]" }] },
      { type: "text", value: "[2]" },
      { type: "text", value: " end" },
      existingLink,
      code,
    ]);
  });

  it("only turns identifiers backed by a report reference into navigation", () => {
    const root = { type: "root", children: [{ type: "text", value: "Study [1] and [2]" }, { type: "inlineCode", value: "[1]" }] };
    remarkCitations(new Map([["1", "https://transport.gov/report"]]))()(root);
    expect(root.children).toContainEqual({ type: "link", url: "#citation-1", children: [{ type: "text", value: "[1]" }] });
    expect(root.children).toContainEqual({ type: "text", value: "[2]" });
    expect(root.children).toContainEqual({ type: "inlineCode", value: "[1]" });
  });
});
