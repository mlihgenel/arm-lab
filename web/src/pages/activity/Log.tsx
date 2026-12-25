import { useLayoutEffect, useRef } from "react";
import { text } from "../../text/en";
import css from "./Activity.module.css";

/** The newest line is at the end: it stays in sight, unless somebody scrolled up to read. */
export function Log({ children }: { children: string }) {
  const box = useRef<HTMLPreElement>(null);
  const atEnd = useRef(true);
  useLayoutEffect(() => {
    if (box.current && atEnd.current) box.current.scrollTop = box.current.scrollHeight;
  }, [children]);
  return (
    <pre ref={box} className={css.log} tabIndex={0} aria-label={text.activity.logTitle}
      onScroll={({ currentTarget: at }) => { atEnd.current = at.scrollHeight - at.scrollTop - at.clientHeight < 24; }}>
      {children}
    </pre>
  );
}
