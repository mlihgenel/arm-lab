import { useState } from "react";
import { MAX_EPISODE_BOXES } from "../../state/datasets";

interface Props {
  id: string;
  className?: string;
  total: number;
  value: number;
  onPick: (episode: number) => void;
}

/** One episode, counted from 1: a list, or a number to type when the list would be too long. */
export function EpisodePick({ id, className, total, value, onPick }: Props) {
  const [typed, setTyped] = useState<string | null>(null); // while it is written it may be empty
  const shown = Math.min(value, Math.max(1, total));
  if (total > MAX_EPISODE_BOXES) {
    return (
      <input
        id={id}
        type="number"
        min={1}
        max={total}
        className={className}
        value={typed ?? shown}
        onChange={(e) => {
          setTyped(e.target.value);
          const next = Number(e.target.value);
          if (Number.isSafeInteger(next) && next >= 1) onPick(Math.min(total, next));
        }}
        onBlur={() => setTyped(null)}
      />
    );
  }
  return (
    <select id={id} className={className} value={shown} disabled={total === 0} onChange={(e) => onPick(Number(e.target.value))}>
      {Array.from({ length: total }, (_, idx) => <option key={idx + 1} value={idx + 1}>{idx + 1}</option>)}
    </select>
  );
}
