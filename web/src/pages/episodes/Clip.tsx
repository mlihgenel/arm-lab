import { RotateCw } from "lucide-react";
import { useEffect, useState, type CSSProperties } from "react";
import { useClip } from "../../state/episodes";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Episodes.module.css";
import type { Timeline } from "./timeline";

const words = text.episodes;

/** What one camera recorded. The arm and the charts play without it until it is there. */
export function Clip({ dataset, index, camera, timeline }: { dataset: string; index: number; camera: string; timeline: Timeline }) {
  const { clip, fail, again } = useClip(dataset, index, camera);
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  useEffect(() => (video ? timeline.follow(video) : undefined), [timeline, video]);
  return (
    <div className={css.tile} data-clip style={video?.videoWidth ? { "--ratio": video.videoWidth / video.videoHeight } as CSSProperties : undefined}>
      {clip && "url" in clip
        ? <video src={clip.url} muted playsInline preload="auto" aria-label={camera} onLoadedMetadata={(event) => setVideo(event.currentTarget)}
            onError={() => { setVideo(null); fail(words.unplayable); }} />
        : <div role="status" className={css.waiting}>{clip ? <><span>{clip.failed}</span><Button size="s" icon={RotateCw} onClick={again}>{words.again}</Button></> : words.preparing}</div>}
      <span className={css.name}>{camera}</span>
    </div>
  );
}
