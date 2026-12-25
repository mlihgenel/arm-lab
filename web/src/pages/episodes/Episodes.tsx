import { ChevronLeft, ChevronRight, TriangleAlert } from "lucide-react";
import { useEffect } from "react";
import { go } from "../../routes";
import { useEpisodes } from "../../state/episodes";
import { usePanel } from "../../state/panel";
import { loadDatasets, useRecording } from "../../state/recording";
import { text } from "../../text/en";
import { Button, EmptyState } from "../../ui";
import { EpisodeList } from "./EpisodeList";
import css from "./Episodes.module.css";
import { Player } from "./Player";

const words = text.episodes;

/** The episodes of one dataset, to look at. Nothing here changes it. `asked`: from 1, as in the address. */
export default function Episodes({ dataset, asked }: { dataset: string; asked: string }) {
  const { rows, total, fps, cameras, known, failed, again } = useEpisodes(dataset);
  const name = useRecording((recording) => recording.datasets.find((row) => row.dataset_id === dataset)?.name);
  const linked = usePanel((panel) => panel.link === "open");
  useEffect(() => { if (linked) void loadDatasets(); }, [linked]);
  const address = `datasets/${encodeURIComponent(dataset)}`;
  const at = rows.findIndex(({ index }) => String(index + 1) === asked);
  const row = rows[at];
  const choose = (number: number) => go(`${address}/episodes/${number}`);
  const step = (by: number) => { const next = rows[at + by]; if (at >= 0 && next) choose(next.index + 1); };
  const reading = total < 0 || rows.length < total;
  return (
    <div className={css.page}>
      <div className={css.head}>
        <p className={css.path}><a href={`#/${address}`}>{words.datasets}</a><ChevronRight size={14} strokeWidth={1.8} aria-hidden /><span>{name ?? words.dataset}</span></p>
        {row && <>
          <h2>{words.title(row.index + 1)}</h2>
          <span className={css.task}>{row.task}</span>
          <a className={css.remove} href={`#/${address}/delete/${row.index + 1}`}>{words.remove}</a>
          <Button size="s" icon={ChevronLeft} aria-label={words.before} title={`${words.before} (↑)`} disabled={at === 0} onClick={() => step(-1)} />
          <Button size="s" icon={ChevronRight} aria-label={words.after} title={`${words.after} (↓)`} disabled={at === rows.length - 1} onClick={() => step(1)} /></>}
      </div>
      {failed ? <EmptyState title={words.failed} text={failed} action={<Button onClick={again}>{words.again}</Button>} />
        : row ? <div className={css.columns}>
          <EpisodeList rows={rows} chosen={row.index + 1} onChoose={choose} />
          <div className={css.main}>
            {row.problems.length > 0 && <p role="note" className={css.problems}><TriangleAlert size={16} strokeWidth={1.8} aria-hidden />{row.problems.map((problem) => words.long[problem]).join(" ")}</p>}
            {!known && <p className={css.fact}>{words.unknown}</p>}
            <Player key={row.index} dataset={dataset} row={row} fps={fps} cameras={cameras} onStep={step} />
          </div></div>
          : reading ? <p role="status" className={css.fact}>{words.loading}</p>
            : <EmptyState title={words.missing(asked)} text={rows.length ? "" : words.none} action={rows.length ? <Button onClick={() => choose(rows[0]!.index + 1)}>{words.title(rows[0]!.index + 1)}</Button> : undefined} />}
    </div>
  );
}
