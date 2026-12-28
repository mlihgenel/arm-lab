import { render } from "@testing-library/react";
import { expect, test } from "vitest";
import { Words } from "./Words";

const html = (text: string) => render(<Words text={text} />).container.innerHTML.replace(/ class="[^"]*"/g, "");

test("paragraphs, lists, headings, bold words and code", () => {
  expect(html("The arm **missed** 3 cubes.\nAll `far` ones.\n\n- 22 cm\n- 24 cm\n\n1. Record\n2. Train")).toBe(
    "<div><p>The arm <strong>missed</strong> 3 cubes.<br>All <code>far</code> ones.</p><ul><li>22 cm</li><li>24 cm</li></ul><ol><li>Record</li><li>Train</li></ol></div>");
  expect(html("## Result\nIt works.")).toBe("<div><p><strong>Result</strong></p><p>It works.</p></div>");
  expect(html("Two ways:\n- one\n- two")).toBe("<div><p>Two ways:</p><ul><li>one</li><li>two</li></ul></div>");
});
test("a numbered list that was cut by other text goes on counting", () => {
  expect(html("2. Second")).toBe('<div><ol start="2"><li>Second</li></ol></div>');
});
test("a table and a block of code keep their lines", () => {
  expect(html("```\na  b\n**c**\n```")).toBe("<div><pre>a  b\n**c**</pre></div>");
  expect(html("| Model | Worked |\n|---|---|\n| A | **3** of 5 |")).toBe(
    "<div><div><table><thead><tr><th>Model</th><th>Worked</th></tr></thead><tbody><tr><td>A</td><td><strong>3</strong> of 5</td></tr></tbody></table></div></div>");
});
test("only links into the panel can be pressed", () => {
  expect(html("See [the job](/#/activity/ab12) or [here](#/run).")).toBe('<div><p>See <a href="#/activity/ab12">the job</a> or <a href="#/run">here</a>.</p></div>');
  for (const bad of ["https://evil.example/x", "javascript:alert(1)", "//evil.example", "/api/estop", "/#/a\"b"]) {
    expect(html(`[click](${bad})`)).not.toContain("<a");
    expect(render(<Words text={`[click](${bad})`} />).container.textContent).toContain(bad); // it is not hidden either
  }
});
test("what looks like HTML stays text, and an unfinished sign breaks nothing", () => {
  expect(html("<script>x</script><img src=x onerror=y>")).toBe("<div><p>&lt;script&gt;x&lt;/script&gt;&lt;img src=x onerror=y&gt;</p></div>");
  expect(html("It is **not fin")).toBe("<div><p>It is **not fin</p></div>");
  expect(html("`half")).toBe("<div><p>`half</p></div>");
  expect(html("```\nhalf")).toBe("<div><pre>half</pre></div>");
  expect(html("2 * 3 * 4 and a_b_c")).toBe("<div><p>2 * 3 * 4 and a_b_c</p></div>");
});
test("a very long line of signs is drawn at once", () => {
  const from = performance.now();
  html("**".repeat(20_000) + "[".repeat(20_000) + "`".repeat(20_001));
  expect(performance.now() - from).toBeLessThan(1500);
});
