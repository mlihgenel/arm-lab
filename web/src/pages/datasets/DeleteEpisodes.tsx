import { useState } from "react";
import { episodesText, MAX_EPISODE_BOXES, parseEpisodes, parseEpisodesChecked } from "../../state/datasets";
import { submitJob } from "../../state/jobs";
import { notify, useSession } from "../../state/panel";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog, Field } from "../../ui";
import css from "./DeleteEpisodes.module.css";

interface Props {
  row: Dataset;
  first?: string;
  onClose: () => void;
}

function initialChoice(first: string, total: number): string {
  if (!/^\d+$/.test(first)) return "";
  const num = Number(first);
  if (!Number.isSafeInteger(num) || num < 1 || (total > 0 && num > total)) return "";
  return String(num);
}

export function DeleteEpisodes({ row, first = "", onClose }: Props) {
  const words = text.datasets.editEpisodes;
  const { operator } = useSession();
  const total = typeof row.episodes === "number" ? row.episodes : 0;
  const [input, setInput] = useState(() => initialChoice(first, total));
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState("");

  const trimmed = input.trim();
  const checked = trimmed
    ? parseEpisodesChecked(trimmed, total > 0 ? total : undefined)
    : { episodes: [] as number[], error: "" as const };
  const parsed = checked.episodes;
  const chosen = new Set(parsed ?? []);
  const parseError = checked.error === "bad"
    ? words.bad
    : checked.error === "range"
      ? words.range(total)
      : total > 0 && chosen.size >= total
        ? words.all
        : "";
  const count = chosen.size;
  const statusText = total > 0 && count > 0 && !parseError ? words.chosen(count, total - count) : "";
  const marks = new Map(
    (row.timing_episodes ?? []).map((e) => [
      e.index,
      `Episode ${e.index + 1}: ${e.missing ? `${e.missing} missing frames` : "timing problem"}`,
    ]),
  );

  function toggle(num: number) {
    const current = new Set(parseEpisodes(input, total > 0 ? total : undefined) ?? []);
    if (!current.delete(num - 1)) current.add(num - 1);
    setInput(episodesText([...current].sort((a, b) => a - b)));
    setConfirming(false);
    setSubmitError("");
  }

  async function confirmDelete() {
    if (!operator || !parsed || !parsed.length || parseError || busy) return;
    setBusy(true);
    setSubmitError("");
    try {
      await submitJob("delete_episodes", row.name, row.dataset_id, { episodes: parsed });
      notify({ tone: "ok", text: words.started(row.name), source: "delete-episodes" });
      onClose();
    } catch (error) {
      setSubmitError((error as Error).message);
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  const why = !operator ? text.datasets.why.viewOnly : undefined;

  return (
    <Dialog
      title={words.title(row.name)}
      onClose={onClose}
      actions={
        confirming ? (
          <>
            <Button onClick={() => setConfirming(false)}>{text.datasets.detail.cancel}</Button>
            <Button variant="danger" busy={busy} why={why} onClick={() => void confirmDelete()}>
              {words.confirmButton(count)}
            </Button>
          </>
        ) : (
          <>
            {input && (
              <Button variant="quiet" onClick={() => { setInput(""); setSubmitError(""); }}>
                {words.clear}
              </Button>
            )}
            <Button onClick={onClose}>{text.datasets.detail.cancel}</Button>
            <Button
              variant="danger"
              why={why}
              disabled={!count || Boolean(parseError)}
              onClick={() => setConfirming(true)}
            >
              {words.reviewButton(count)}
            </Button>
          </>
        )
      }
    >
      <div className={css.body}>
        <p className={css.note}>{words.note}</p>

        {total > 0 && total <= MAX_EPISODE_BOXES ? (
          <div className={css.boxes} role="group" aria-label={text.datasets.columns.episodes}>
            {Array.from({ length: total }, (_, idx) => {
              const n = idx + 1;
              const mark = marks.get(idx);
              return (
                <button
                  key={n}
                  type="button"
                  className={`${css.box} ${mark ? css.marked : ""}`}
                  aria-pressed={chosen.has(idx)}
                  title={mark}
                  disabled={!operator || busy}
                  onClick={() => toggle(n)}
                >
                  {n}
                </button>
              );
            })}
          </div>
        ) : total > MAX_EPISODE_BOXES ? (
          <p className={css.note}>{words.manyEpisodes(total)}</p>
        ) : null}

        {(row.timing_episodes?.length ?? 0) > 0 && (
          <div>
            <p className={css.note}>{words.timingMarks}</p>
            <ul className={css.marks}>
              {row.timing_episodes!.map((e) => (
                <li key={e.index}>{marks.get(e.index)}</li>
              ))}
            </ul>
          </div>
        )}

        <Field label={words.inputLabel} hint={words.inputHint} error={parseError || undefined}>
          <input
            type="text"
            className={css.input}
            value={input}
            disabled={!operator || busy}
            placeholder={words.inputPlaceholder}
            autoComplete="off"
            spellCheck={false}
            onChange={(e) => {
              setInput(e.target.value);
              setConfirming(false);
              setSubmitError("");
            }}
          />
        </Field>

        {statusText && <p className={css.status} role="status">{statusText}</p>}
        {row.hub_revision && <p className={css.note}>{words.uploadAgain}</p>}
        {submitError && <p className={css.error} role="alert">{submitError}</p>}

        {confirming && (
          <div className={css.confirmBox} role="region" aria-label={words.confirmTitle(count, row.name)}>
            <p className={css.confirmTitle}>{words.confirmTitle(count, row.name)}</p>
            <p className={css.note}>{words.confirmNote}</p>
          </div>
        )}
      </div>
    </Dialog>
  );
}
