import { useEffect } from "react";
import { usePanel, useStatus } from "../../state/panel";
import { changedIn, loadSettings, SECTIONS, useReadSettings, useSettings, type Section } from "../../state/settings";
import { text } from "../../text/en";
import { Button } from "../../ui";
import { Assistant } from "./Assistant";
import { Accounts } from "./Accounts";
import { Picture, Recording, Storage } from "./DeviceSections";
import { Computers, Device, Safety } from "./Facts";
import { General } from "./General";
import css from "./Settings.module.css";
import { TrainingLimit } from "./TrainingLimit";

const words = text.settings;
type Name = keyof typeof words.sections;
const NAMES = Object.keys(words.sections) as Name[];
/** The names of the current panel, which its links and bookmarks still have. */
const MOVED: Record<string, Name> = { hub: "accounts", targets: "computers" };
const PARTS = { storage: Storage, recording: Recording, picture: Picture, training: TrainingLimit, computers: Computers, device: Device, safety: Safety };

/** `#/settings/<section>`. What was changed and not saved stays while other pages are open. */
export function Settings({ open = "" }: { open?: string }) {
  useReadSettings();
  const { data, failed, draft, limit } = useSettings();
  const link = usePanel((panel) => panel.link);
  const operator = useStatus((status) => status.operator, false);
  const control = operator && link === "open";
  const name = MOVED[open] ?? NAMES.find((one) => one === open) ?? "general";
  const changed = (one: Name) => (one in SECTIONS ? changedIn(draft, one as Section).length > 0 : one === "training" && limit !== null);
  const Part = name === "general" || name === "accounts" || name === "assistant" ? null : PARTS[name];
  useEffect(() => { document.querySelector(`.${css.nav} [aria-current]`)?.scrollIntoView?.({ block: "nearest" }); }, [name]);
  return (
    <div className={css.page}>
      <nav className={css.nav} aria-label={words.nav}>
        {NAMES.map((one) => <a key={one} href={`#/settings/${one}`} aria-current={one === name ? "page" : undefined}>{words.sections[one]}{changed(one) && <span className={css.unsaved}>{words.unsaved}</span>}</a>)}
      </nav>
      <div className={css.body}>
        {name === "general" ? <General /> :
          name === "assistant" ? <Assistant key={String(control)} operator={control} /> :
          name === "accounts" ? <Accounts operator={control} /> : <>
          {failed && <p role="alert" className={css.bad}>{words.failed} <Button size="s" onClick={() => void loadSettings()}>{words.tryAgain}</Button></p>}
          {data && Part ? <Part data={data} operator={control} /> : !failed && <p role="status" className={css.hint}>{words.loading}</p>}
        </>}
      </div>
    </div>
  );
}
