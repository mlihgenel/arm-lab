import { useClip } from "../../state/episodes";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import css from "./DatasetDetail.module.css";

const words = text.episodes;

/** The first episode, small and without sound: enough to know the dataset by. */
export function FirstEpisode({ row, camera }: { row: Dataset; camera: string }) {
  const { clip, fail } = useClip(row.dataset_id, 0, camera);
  if (clip && "failed" in clip) return <p className={css.preview}>{clip.failed}</p>;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <a className={css.preview} href={`#/datasets/${encodeURIComponent(row.dataset_id)}/episodes/1`} aria-label={words.watch}>
      {clip ? <video src={clip.url} muted playsInline loop autoPlay={!still} onError={() => fail(words.unplayable)} /> : words.preparing}
    </a>
  );
}
