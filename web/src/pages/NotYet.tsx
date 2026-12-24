import type { Page } from "../routes";
import { text } from "../text/en";
import { EmptyState } from "../ui";
import css from "./NotYet.module.css";

/** Stands where a page will be. */
export function NotYet({ page }: { page: Page }) {
  return <div className={css.page}><EmptyState title={text.empty.title(text.pages[page])} text={text.empty.text} /></div>;
}
