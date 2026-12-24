import { Pause, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { takePictures } from "../../api/take";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Record.module.css";

const words = text.record.review;
const REST_MS = 700; // on the last picture, before it plays again

/** Plays the take that waits, in a loop. The decision never waits for this. */
export function Review({ token, number }: { token: string; number: number }) {
  const [take, setTake] = useState<{ times: number[]; urls: string[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [at, setAt] = useState(0);
  const [paused, pause] = useState(false);
  useEffect(() => {
    const gone = new AbortController();
    let urls: string[] = [];
    takePictures(token, gone.signal).then(({ times, frames }) => {
      if (gone.signal.aborted) return;
      urls = frames.map((frame) => URL.createObjectURL(frame));
      setTake({ times, urls });
    }, () => { if (!gone.signal.aborted) setFailed(true); });
    return () => { gone.abort(); urls.forEach((url) => URL.revokeObjectURL(url)); };
  }, [token]);
  useEffect(() => {
    if (!take || take.urls.length < 2 || paused) return;
    const last = at === take.urls.length - 1;
    const wait = last ? REST_MS : (take.times[at + 1]! - take.times[at]!) * 1000;
    const timer = setTimeout(() => setAt(last ? 0 : at + 1), Math.max(0, wait));
    return () => clearTimeout(timer);
  }, [take, at, paused]);

  if (failed || !take || !take.urls.length) return <p role="status" className={css.fact}>{failed ? words.failed : take ? words.off : words.reading}</p>;
  return (
    <figure className={css.review}>
      <img src={take.urls[at]} alt={words.picture(number)} />
      <figcaption>
        <Button size="s" variant="quiet" icon={paused ? Play : Pause} aria-label={paused ? words.play : words.pause} title={paused ? words.play : words.pause} onClick={() => pause(!paused)} />
        <span>{text.record.time(take.times[at]!, take.times.at(-1)!)}</span>
      </figcaption>
    </figure>
  );
}
