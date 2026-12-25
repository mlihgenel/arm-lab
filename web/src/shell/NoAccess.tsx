import { usePanel } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./NoAccess.module.css";

/** Instead of the panel while this tab cannot talk to the agent. It has no emergency stop,
 * because one that cannot work would be worse than none, and says so. */
export function NoAccess() {
  const access = usePanel((panel) => panel.access);
  if (access === "opening") return <main className={css.page}><p role="status">{text.access.opening}</p></main>;
  const refused = access === "refused";
  return (
    <main className={css.page}>
      <h1>{refused ? text.access.refusedTitle : text.access.unreachableTitle}</h1>
      <p>{refused ? text.access.refused : text.access.unreachable}</p>
      {refused ? <><code>{text.access.command}</code><p>{text.access.remote}</p></>
        : <Button variant="primary" onClick={() => location.reload()}>{text.banner.reload}</Button>}
      <p className={css.stop}>{text.access.noStop}</p>
    </main>
  );
}
