import type { Page } from "../routes";
import { StageLayout } from "../shell/StageLayout";
import { text } from "../text/en";
import { EmptyState } from "../ui";
import css from "./NotYet.module.css";

/** Stands where a page will be. */
export function NotYet({ page, stage }: { page: Page; stage: boolean }) {
  const empty = <EmptyState title={text.empty.title(text.pages[page])} text={text.empty.text} />;
  return stage ? <StageLayout><div className={css.stage}>{empty}</div></StageLayout> : <div className={css.page}>{empty}</div>;
}
