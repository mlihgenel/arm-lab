import { go } from "../../routes";
import { formatBytes, formatDuration } from "../../state/datasets";
import type { ImportPlan, JobRow } from "../../state/jobs";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Field, Progress, StatusDot } from "../../ui";
import css from "./AddDataset.module.css";

interface CheckProps {
  plan: ImportPlan;
  name: string;
  nameError: string;
  disabled: boolean;
  onName: (value: string) => void;
}

export function AddDatasetCheck({ plan, name, nameError, disabled, onName }: CheckProps) {
  const words = text.datasets.add;
  const cameras = (plan.cameras ?? [])
    .map((c) => (c.width && c.height ? `${c.name} ${c.width}×${c.height}` : c.name))
    .join(", ") || text.datasets.none;

  return (
    <>
      <dl className={css.facts}>
        <div><dt>{text.datasets.detail.episodes}</dt><dd>{plan.episodes}</dd></div>
        <div><dt>{text.datasets.detail.length}</dt><dd>{formatDuration(plan.frames, plan.fps)}</dd></div>
        <div><dt>{text.datasets.detail.fps}</dt><dd>{plan.fps}</dd></div>
        <div>
          <dt>{words.size}</dt>
          <dd>{formatBytes(plan.bytes)} ({plan.skipped ? words.filesSkipped(plan.files, plan.skipped) : plan.files})</dd>
        </div>
        <div><dt>{text.datasets.detail.cameras}</dt><dd>{cameras}</dd></div>
        {plan.license && <div><dt>{words.license}</dt><dd>{plan.license}</dd></div>}
      </dl>

      <ul className={css.checks}>
        <li className={css.ok}>{words.v3Ok}</li>
        {(plan.problems?.length ?? 0) > 0
          ? plan.problems!.map((p) => <li key={p} className={css.bad}>{p}</li>)
          : <li className={css.ok}>{words.spaceOk} ({words.spaceFree(formatBytes(plan.free_bytes))})</li>}
        {(plan.warnings ?? []).map((w) => <li key={w} className={css.warn}>{w}</li>)}
        {(plan.training_problems ?? []).map((t) => <li key={t} className={css.warn}>{words.cannotTrain(t)}</li>)}
      </ul>

      <Field
        label={words.nameLabel}
        hint={plan.name_free ? words.nameFree : words.nameSuggested}
        error={nameError || undefined}
      >
        <input
          type="text"
          className={css.input}
          maxLength={64}
          value={name}
          disabled={disabled}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => onName(e.target.value)}
        />
      </Field>
    </>
  );
}

interface CopyProps {
  active: boolean;
  currentJob: JobRow | null;
  jobName: string;
  importedDataset: Dataset | null;
  operator: boolean;
  cancelling: boolean;
  onClose: () => void;
  onOpened: (id: string) => void;
  onCancel: () => void;
  onRetry: () => void;
}

export function AddDatasetCopy({
  active,
  currentJob,
  jobName,
  importedDataset,
  operator,
  cancelling,
  onClose,
  onOpened,
  onCancel,
  onRetry,
}: CopyProps) {
  const words = text.datasets.add;
  const fraction = currentJob?.state === "running" && typeof currentJob.progress === "number"
    ? Math.min(0.99, Math.max(0, currentJob.progress))
    : null;

  if (active) {
    return (
      <>
        <StatusDot tone="warn" label={currentJob?.phase || words.copyingNote} />
        <Progress value={fraction} label={jobName || words.title} />
        <p className={css.hint}>{words.leaveNote}</p>
        <div className={css.actions}>
          <Button onClick={() => { onClose(); go("activity"); }}>{words.openActivity}</Button>
          <Button
            variant="danger"
            busy={cancelling}
            why={!operator ? text.datasets.why.viewOnly : undefined}
            onClick={onCancel}
          >
            {words.cancelJob}
          </Button>
        </div>
      </>
    );
  }
  if (currentJob?.state === "done") {
    return (
      <>
        <StatusDot tone="ok" label={`${words.addedTag}: ${jobName}`} />
        <div className={css.actions}>
          {importedDataset && (
            <Button variant="primary" onClick={() => { onOpened(importedDataset.dataset_id); onClose(); }}>
              {words.openDataset}
            </Button>
          )}
          <Button onClick={onRetry}>{words.addAnother}</Button>
        </div>
      </>
    );
  }
  return (
    <>
      <StatusDot tone="stop" label={currentJob?.state ?? "failed"} />
      <p className={css.bad}>{currentJob?.message || words.failedFallback}</p>
      {currentJob?.state === "lost" && <p className={css.hint}>{words.dataSafe}</p>}
      <div className={css.actions}>
        <Button variant="primary" onClick={onRetry}>{text.datasets.tryAgain}</Button>
      </div>
    </>
  );
}
