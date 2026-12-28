import type { ReactNode } from "react";
import css from "./Chat.module.css";

const MARKS = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\[([^[\]\n]{1,200})\]\(([^()\s]{1,300})\)/g;
const INSIDE = /^\/?#\/[\w/%.~-]*$/; // only pages of this panel

function inline(line: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let from = 0;
  for (const found of line.matchAll(MARKS)) {
    const [all, bold, code, label, to] = found;
    if (found.index > from) parts.push(line.slice(from, found.index));
    from = found.index + all.length;
    if (bold !== undefined) parts.push(<strong key={from}>{bold}</strong>);
    else if (code !== undefined) parts.push(<code key={from}>{code}</code>);
    else if (INSIDE.test(to!)) parts.push(<a key={from} href={to!.replace(/^\//, "")}>{label}</a>);
    else parts.push(all); // the person sees where it would have led
  }
  if (from < line.length) parts.push(line.slice(from));
  return parts;
}
const lines = (rows: string[]) => rows.flatMap((row, i) => (i ? [<br key={`br${i}`} />, ...inline(row)] : inline(row)));
const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

const ITEM = /^\s*(?:[-*•]|(\d{1,4})[.)])\s+(.+)$/;
const kindOf = (row: string) => (row.startsWith("```") ? "code" : /^#{1,6}\s/.test(row) ? "head" : /^\s*\|.*\|\s*$/.test(row) ? "table" : ITEM.exec(row)?.[1] ? "ol" : ITEM.test(row) ? "ul" : row.trim() ? "p" : "");

/** What the model writes: the few signs it uses, and everything else as it stands. No HTML is made from it. */
export function Words({ text }: { text: string }) {
  const rows = text.split("\n"), blocks: ReactNode[] = [];
  for (let i = 0; i < rows.length;) {
    const kind = kindOf(rows[i]!), key = i;
    if (!kind) { i++; continue; }
    if (kind === "head") { blocks.push(<p key={key}><strong>{rows[i++]!.replace(/^#+\s+/, "").replaceAll("**", "")}</strong></p>); continue; }
    const from = kind === "code" ? ++i : i;
    if (kind === "code") while (i < rows.length && !rows[i]!.startsWith("```")) i++;
    else while (i < rows.length && kindOf(rows[i]!) === kind) i++;
    const own = rows.slice(from, i);
    if (kind === "code") { i++; blocks.push(<pre key={key}>{own.join("\n")}</pre>); continue; }
    if (kind === "p") { blocks.push(<p key={key}>{lines(own)}</p>); continue; }
    if (kind === "table") {
      const [head, ...body] = own.filter((row) => !/^[\s|:-]+$/.test(row)).map(cells);
      if (head) blocks.push(<div key={key} className={css.table}><table><thead><tr>{head.map((cell, n) => <th key={n}>{inline(cell)}</th>)}</tr></thead>
        <tbody>{body.map((row, n) => <tr key={n}>{row.map((cell, m) => <td key={m}>{inline(cell)}</td>)}</tr>)}</tbody></table></div>);
      continue;
    }
    const items = own.map((row, n) => <li key={n}>{inline(ITEM.exec(row)![2]!)}</li>);
    const first = Number(ITEM.exec(own[0]!)![1]);
    blocks.push(kind === "ul" ? <ul key={key}>{items}</ul> : <ol key={key} start={first === 1 ? undefined : first}>{items}</ol>);
  }
  return <div className={css.words}>{blocks}</div>;
}
