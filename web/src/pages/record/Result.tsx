import { useStatus } from "../../state/panel";
import { addTo, appendable, startNew, useRecording } from "../../state/recording";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Record.module.css";

const words = text.record;

/** What the recording that just ended left behind. */
export function Result() {
  const result = useRecording((recording) => recording.result);
  const datasets = useRecording((recording) => recording.datasets);
  const sim = useStatus((status) => status.sim, false);
  const mock = useStatus((status) => status.mock, false);
  if (!result) return null;
  const row = datasets.find(({ name, root_kind }) => name === result.name && root_kind === "write");
  const more = appendable(datasets, { sim, mock }).find(({ name }) => name === result.name);
  return (
    <section aria-label={words.recorded} className={css.result}>
      <h2>{words.recorded}</h2>
      <p role="status"><strong>{result.name}</strong>{row?.episodes != null ? <span>{words.inDataset(row.episodes)}</span> : !row && result.checked && <span>{words.nothing}</span>}</p>
      <div className={css.buttons}>
        {row && <a href={`/#/datasets/id:${encodeURIComponent(row.dataset_id)}`}>{words.look}</a>}
        {more && <Button size="s" onClick={() => addTo(more)}>{words.more}</Button>}
        <Button size="s" onClick={startNew}>{words.another}</Button>
      </div>
    </section>
  );
}
