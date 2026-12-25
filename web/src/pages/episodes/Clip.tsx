import { RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import { episodeClip } from "../../api/episodes";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Episodes.module.css";
import type { Timeline } from "./timeline";

const words = text.episodes;

/** What one camera recorded. The arm and the charts play without it until it is there. */
export function Clip({ dataset, index, camera, timeline }: { dataset: string; index: number; camera: string; timeline: Timeline }) {
  const [clip, setClip] = useState<{ url: string } | { failed: string } | null>(null);
  const [tries, setTries] = useState(0);
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  useEffect(() => {
    const gone = new AbortController();
    let url = "";
    episodeClip(dataset, index, camera, gone.signal).then((made) => {
      if (gone.signal.aborted) return;
      url = URL.createObjectURL(made);
      setClip({ url });
    }, (error: Error) => { if (!gone.signal.aborted) setClip({ failed: error.message }); });
    return () => { gone.abort(); if (url) URL.revokeObjectURL(url); };
  }, [dataset, index, camera, tries]);
  useEffect(() => (video ? timeline.follow(video) : undefined), [timeline, video]);
  const again = () => { setClip(null); setTries(tries + 1); };
  return (
    <div className={css.tile} data-clip>
      {clip && "url" in clip
        ? <video src={clip.url} muted playsInline preload="auto" aria-label={camera} onLoadedMetadata={(event) => setVideo(event.currentTarget)}
            onError={() => { setVideo(null); setClip({ failed: words.unplayable }); }} />
        : <div role="status" className={css.waiting}>{clip ? <><span>{clip.failed}</span><Button size="s" icon={RotateCw} onClick={again}>{words.again}</Button></> : words.preparing}</div>}
      <span className={css.name}>{camera}</span>
    </div>
  );
}
