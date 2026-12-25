import { GitMerge, RefreshCw, X } from "lucide-react";
import { useState } from "react";
import {
  checkMergeNow,
  clearMergeSelection,
  DATASET_NAME_RE,
  setMergeSource,
  startMerge,
  useDatasets,
  type MergePlan,
} from "../../state/datasets";
import { notify, useSession } from "../../state/panel";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog, Field } from "../../ui";
import css from "./MergeDock.module.css";

interface Props {
  datasets: Dataset[];
  primary?: boolean;
}

function mergeSummaryLine(plan: MergePlan): string {
  if (plan.blockers.length > 0) return text.datasets.merge.no(plan.blockers[0]!);
  if (plan.problems.length > 0 && !plan.ok) return text.datasets.merge.no(plan.problems[0]!);
  if (plan.summary) return text.datasets.merge.yes(plan.episodes, plan.summary);
  const sim = plan.by_source.sim ?? 0;
  const total = plan.episodes || 0;
  const detail = sim > 0 && total > 0 ? `${Math.round((sim / total) * 100)}% simulated` : "";
  return text.datasets.merge.yes(plan.episodes, detail);
}

export function MergeDock({ datasets, primary = true }: Props) {
  const words = text.datasets.merge;
  const { operator } = useSession();
  const {
    selectedIds,
    mergeSources,
    mergeAsked,
    mergePlan,
    mergePlanIds,
    mergeChecking,
    mergeError,
  } = useDatasets();
  const [confirmFor, setConfirmFor] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");

  if (selectedIds.length < 2) return null;

  const chosenRows = selectedIds
    .map((id) => datasets.find((d) => d.dataset_id === id))
    .filter((d): d is Dataset => Boolean(d));
  const selectionKey = selectedIds.join(",");
  const planMatches =
    Boolean(mergePlan)
    && mergePlanIds.length === selectedIds.length
    && mergePlanIds.every((id, idx) => id === selectedIds[idx])
    && chosenRows.length === selectedIds.length;
  const activePlan = planMatches ? mergePlan : null;
  const unanswered = mergeAsked.some((id) => !mergeSources[id]);

  const mergeWhy = !operator
    ? text.datasets.why.viewOnly
    : mergeChecking
      ? words.checking
      : !activePlan
        ? words.unchecked
        : activePlan.blockers.length > 0
          ? words.blocked
          : unanswered
            ? words.answerSources
            : !activePlan.ok
              ? (activePlan.problems[0] ?? words.blocked)
              : "";

  const trimmed = name.trim();
  const nameError = !trimmed
    ? ""
    : !DATASET_NAME_RE.test(trimmed)
      ? words.nameBad
      : datasets.some((d) => d.name === trimmed && d.root_kind === "write")
        ? words.nameTaken
        : "";
  const confirmWhy = mergeWhy || nameError || (!trimmed ? words.needName : "");
  const confirmOpen = confirmFor === selectionKey && Boolean(activePlan);

  async function submit() {
    if (confirmWhy || submitting) return;
    setSubmitting(true);
    setSubmitError("");
    try {
      await startMerge(trimmed);
      setConfirmFor(null);
      setName("");
      notify({ tone: "ok", text: words.started(trimmed), source: "merge" });
    } catch (error) {
      setSubmitError((error as Error).message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className={css.dock} aria-label={words.dialogTitle}>
      <div className={css.bar}>
        <div className={css.summary}>
          <span className={css.count}>{words.selected(selectedIds.length)}</span>
          {mergeChecking && <p className={css.verdictMuted} role="status">{words.checking}</p>}
          {!mergeChecking && mergeError && <p className={css.verdictBad} role="alert">{mergeError}</p>}
          {!mergeChecking && activePlan && (
            <p
              className={activePlan.blockers.length > 0 || !activePlan.ok ? css.verdictBad : css.verdictOk}
              role="status"
            >
              {mergeSummaryLine(activePlan)}
            </p>
          )}
        </div>
        <div className={css.actions}>
          <Button
            size="s"
            icon={RefreshCw}
            busy={mergeChecking}
            why={!operator ? text.datasets.why.viewOnly : undefined}
            onClick={() => void checkMergeNow()}
          >
            {activePlan || mergeError ? words.checkAgain : words.checkButton}
          </Button>
          <Button
            size="s"
            variant={primary ? "primary" : "default"}
            icon={GitMerge}
            why={mergeWhy || undefined}
            tucked={Boolean(mergeWhy)}
            onClick={() => {
              setSubmitError("");
              setConfirmFor(selectionKey);
            }}
          >
            {words.mergeButton}
          </Button>
          <Button size="s" variant="quiet" icon={X} onClick={clearMergeSelection}>
            {words.clear}
          </Button>
        </div>
      </div>

      {mergeAsked.length > 0 && (
        <div className={css.questions}>
          {mergeAsked.map((id) => {
            const row = datasets.find((d) => d.dataset_id === id);
            if (!row) return null;
            return (
              <div key={id} className={css.question} role="radiogroup" aria-label={words.where(row.name)}>
                <span>{words.where(row.name)}</span>
                {(["real", "sim"] as const).map((src) => (
                  <label key={src} className={css.radio}>
                    <input
                      type="radio"
                      name={`merge-src-${id}`}
                      checked={mergeSources[id] === src}
                      disabled={!operator || submitting}
                      onChange={() => setMergeSource(id, src)}
                    />
                    <span>{words.arms[src]}</span>
                  </label>
                ))}
              </div>
            );
          })}
        </div>
      )}

      {activePlan && (activePlan.blockers.length > 0 || activePlan.problems.length > 0 || activePlan.warnings.length > 0) && (
        <ul className={css.findings}>
          {activePlan.blockers.map((item) => (
            <li key={`b-${item}`} className={css.blocker}>{item}</li>
          ))}
          {activePlan.problems.map((item) => (
            <li key={`p-${item}`} className={css.blocker}>{item}</li>
          ))}
          {activePlan.warnings.map((item) => (
            <li key={`w-${item}`} className={css.warning}>{item}</li>
          ))}
        </ul>
      )}

      {confirmOpen && activePlan && (
        <Dialog
          title={words.dialogTitle}
          onClose={() => setConfirmFor(null)}
          actions={
            <>
              <Button onClick={() => setConfirmFor(null)}>{text.datasets.detail.cancel}</Button>
              <Button
                variant="primary"
                busy={submitting}
                why={confirmWhy || undefined}
                onClick={() => void submit()}
              >
                {submitting ? words.starting : words.confirmButton}
              </Button>
            </>
          }
        >
          <div className={css.dialogBody}>
            <p>{words.dialogNote}</p>
            <p className={css.verdictOk}>{mergeSummaryLine(activePlan)}</p>
            <div>
              <strong>{words.sourcesTitle}</strong>
              <ul className={css.sourceList}>
                {chosenRows.map((row) => (
                  <li key={row.dataset_id}>{row.name} ({row.episodes ?? 0})</li>
                ))}
              </ul>
            </div>
            {activePlan.warnings.length > 0 && (
              <ul className={css.findings}>
                {activePlan.warnings.map((w) => (
                  <li key={w} className={css.warning}>{w}</li>
                ))}
              </ul>
            )}
            <Field label={words.nameLabel} hint={words.nameHint} error={nameError || undefined}>
              <input
                type="text"
                className={css.input}
                maxLength={64}
                value={name}
                autoComplete="off"
                spellCheck={false}
                onChange={(e) => {
                  setName(e.target.value);
                  setSubmitError("");
                }}
              />
            </Field>
            {submitError && <p className={css.error} role="alert">{submitError}</p>}
          </div>
        </Dialog>
      )}
    </section>
  );
}
