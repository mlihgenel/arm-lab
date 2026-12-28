import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { clearMarks, useLastTest } from "../state/lastTest";
import { text } from "../text/en";
import { Button } from "../ui";
import { loadRenderer } from "./loadRenderer";
import css from "./Stage.module.css";
import type { StageRenderer } from "./three/renderer";

const words = text.views.test;

/** Draws the last test on the table of the 3D view, and says what the marks are. */
export function LastTest() {
  const test = useLastTest();
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  useEffect(() => {
    let wanted = true;
    void loadRenderer().then((made) => { if (wanted) setRenderer(made); });
    return () => { wanted = false; };
  }, []);
  useEffect(() => { renderer?.setTries(test?.marks ?? []); }, [renderer, test]);
  useEffect(() => () => renderer?.setTries([]), [renderer]);
  if (!test || !renderer) return null;
  const worked = test.marks.filter((mark) => mark.worked).length, title = words.title(test.marks.length);
  return (
    <div role="group" aria-label={title} className={css.test}>
      <strong>{title}</strong>
      <span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden><circle cx="6" cy="6" r="5" fill="#1f9d63" /></svg>{words.worked(worked)}</span>
      <span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden><path d="M2 2l8 8m0-8l-8 8" stroke="#d6401a" strokeWidth="2.5" strokeLinecap="round" /></svg>{words.missed(test.marks.length - worked)}</span>
      <Button size="s" variant="quiet" icon={X} aria-label={words.clear} title={words.clear} onClick={() => clearMarks(test.id)} />
    </div>
  );
}
