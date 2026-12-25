import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../api/http";
import { go } from "../../routes";
import { formatBytes } from "../../state/datasets";
import { loadHubAccount, previewTransfer, submitJob, useJobs, type TransferPlan } from "../../state/jobs";
import { notify, useSession } from "../../state/panel";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog, Field, Segmented } from "../../ui";
import css from "./SendDataset.module.css";

interface Props {
  row: Dataset;
  onClose: () => void;
}

type Mode = "hub" | "ssh";

export function SendDataset({ row, onClose }: Props) {
  const words = text.datasets.send;
  const { operator } = useSession();
  const targets = useJobs((s) => s.targets);
  const [mode, setMode] = useState<Mode>("hub");
  const [repoId, setRepoId] = useState("");
  const [isPrivate, setIsPrivate] = useState(true);
  const [hubReason, setHubReason] = useState("");
  const [target, setTarget] = useState(() => targets[0]?.name ?? "");
  const [checking, setChecking] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [review, setReview] = useState<{
    kind: "hub_push" | "ssh_send";
    params: Record<string, unknown>;
    plan: TransferPlan;
  } | null>(null);

  const askRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    let cancelled = false;
    void loadHubAccount().then(
      (who) => {
        if (cancelled || !mountedRef.current) return;
        if (who.user) {
          const base = row.name.split("/").pop() ?? row.name;
          setRepoId((prev) => prev || `${who.user}/${base}`);
        } else if (who.reason) {
          setHubReason(who.reason);
        }
      },
      (err) => {
        if (cancelled || !mountedRef.current) return;
        setHubReason((err as Error).message);
      },
    );
    return () => {
      cancelled = true;
      mountedRef.current = false;
    };
  }, [row.dataset_id, row.name]);

  const activeTarget = targets.some((t) => t.name === target) ? target : (targets[0]?.name ?? "");

  function clearReview() {
    askRef.current++;
    setReview(null);
    setError("");
    setChecking(false);
  }

  async function runPreview(kind: "hub_push" | "ssh_send", params: Record<string, unknown>) {
    if (!operator || checking || submitting) return;
    const mine = ++askRef.current;
    setReview(null);
    setError("");
    setChecking(true);
    try {
      const plan = await previewTransfer(kind, row.name, row.dataset_id, params);
      if (!mountedRef.current || askRef.current !== mine) return;
      setReview({ kind, params, plan });
    } catch (err) {
      if (!mountedRef.current || askRef.current !== mine) return;
      setError((err as Error).message);
    } finally {
      if (mountedRef.current && askRef.current === mine) setChecking(false);
    }
  }

  async function approve() {
    if (!operator || !review || checking || submitting) return;
    const { kind, params, plan } = review;
    setSubmitting(true);
    setError("");
    try {
      await submitJob(kind, row.name, row.dataset_id, { ...params, approval: plan.approval });
      if (!mountedRef.current) return;
      notify({ tone: "ok", text: words.started(row.name), source: "transfer" });
      onClose();
      go("activity");
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof ApiError && err.review && kind === "hub_push") {
        setSubmitting(false);
        setReview(null);
        await runPreview(kind, params);
        if (mountedRef.current) setError(words.reviewAgain);
        return;
      }
      setError((err as Error).message);
    } finally {
      if (mountedRef.current) setSubmitting(false);
    }
  }

  const why = !operator ? text.datasets.why.viewOnly : undefined;
  const replaced = new Set(review?.plan.replace ?? []);
  const approveLabel = !review
    ? ""
    : review.plan.remove.length > 0
      ? words.approveDeleteSend
      : review.kind === "hub_push"
        ? words.approveUpload
        : words.approveSend;

  return (
    <Dialog
      title={words.title(row.name)}
      onClose={onClose}
      actions={<Button onClick={onClose}>{text.datasets.detail.cancel}</Button>}
    >
      <div className={css.body}>
        <Segmented<Mode>
          label={words.modeLabel}
          value={mode}
          onChange={(next) => {
            setMode(next);
            clearReview();
          }}
          options={[
            { value: "hub", label: words.hubTab },
            { value: "ssh", label: words.sshTab },
          ]}
        />

        {mode === "hub" ? (
          <div className={css.form}>
            {hubReason && <p className={css.hint}>{hubReason}</p>}
            <Field label={words.repoLabel}>
              <input
                type="text"
                className={`${css.input} ${css.mono}`}
                value={repoId}
                disabled={!operator || checking || submitting}
                placeholder={words.repoPlaceholder}
                autoComplete="off"
                spellCheck={false}
                onChange={(e) => {
                  setRepoId(e.target.value);
                  clearReview();
                }}
              />
            </Field>
            <label className={css.check}>
              <input
                type="checkbox"
                checked={isPrivate}
                disabled={!operator || checking || submitting}
                onChange={(e) => {
                  setIsPrivate(e.target.checked);
                  clearReview();
                }}
              />
              <span>{words.privateLabel}</span>
            </label>
            {!isPrivate && <p className={css.bad}>{words.publicWarning}</p>}
            {!isPrivate && row.imported && <p className={css.bad}>{words.importedPublicWarning}</p>}
            <div className={css.actions}>
              <Button
                variant={review ? "default" : "primary"}
                busy={checking}
                why={why}
                disabled={!repoId.trim().includes("/")}
                onClick={() => void runPreview("hub_push", { repo_id: repoId.trim(), private: isPrivate })}
              >
                {words.reviewUpload}
              </Button>
            </div>
          </div>
        ) : targets.length > 0 ? (
          <div className={css.form}>
            <Field label={words.targetLabel}>
              <select
                className={css.select}
                value={activeTarget}
                disabled={!operator || checking || submitting}
                onChange={(e) => {
                  setTarget(e.target.value);
                  clearReview();
                }}
              >
                {targets.map((t) => (
                  <option key={t.name} value={t.name}>{t.name} ({t.ssh})</option>
                ))}
              </select>
            </Field>
            <div className={css.actions}>
              <Button
                variant={review ? "default" : "primary"}
                busy={checking}
                why={why}
                disabled={!activeTarget}
                onClick={() => void runPreview("ssh_send", { target: activeTarget })}
              >
                {words.reviewSend}
              </Button>
            </div>
          </div>
        ) : (
          <p className={css.hint}>{words.noTargets}</p>
        )}

        {error && <p className={css.bad} role="alert">{error}</p>}

        <div className={css.review} role="region" aria-label={words.reviewTitle}>
          <p className={css.reviewHead}>{words.reviewTitle}</p>
          {!review ? (
            <p className={css.hint} role="status">{checking ? words.reviewChecking : words.reviewEmpty}</p>
          ) : (
            <>
              <p className={css.dest}>{review.plan.destination}</p>
              {review.plan.account && (
                <p className={css.hint}>
                  {words.signedInAs} <strong>{review.plan.account}</strong>
                  {review.plan.visibility && ` · ${words.visibility[review.plan.visibility] ?? review.plan.visibility}`}
                </p>
              )}
              {review.plan.remote_status && (
                <p className={css.hint}>
                  {text.datasets.detail.remoteStates[review.plan.remote_status.state] ?? review.plan.remote_status.state}
                </p>
              )}
              {row.source === "sim" && <p className={css.hint}>{words.simSource}</p>}
              {row.source === "mixed" && <p className={css.hint}>{words.mixedSource}</p>}
              {(review.plan.warnings ?? []).map((w) => (
                <p key={w} className={css.bad}>{w}</p>
              ))}
              <p>
                <strong>{words.transferSize(review.plan.files.length, formatBytes(review.plan.bytes))}</strong>{" "}
                <span className={css.hint}>
                  {words.transferNew(review.plan.files.length - review.plan.replace.length, review.plan.replace.length)}
                </span>
              </p>
              {review.plan.remove.length > 0 ? (
                <div>
                  <p className={css.bad}><strong>{words.transferRemove(review.plan.remove.length)}</strong></p>
                  <ul className={css.fileList}>
                    {review.plan.remove.map((f) => <li key={f} className={css.fileName}>{f}</li>)}
                  </ul>
                </div>
              ) : (
                <p className={css.hint}>{words.nothingRemoved}</p>
              )}
              {(review.plan.changed_same_size?.length ?? 0) > 0 && (
                <div>
                  <p className={css.warn}><strong>{words.sameSize}</strong></p>
                  <ul className={css.fileList}>
                    {review.plan.changed_same_size!.map((f) => <li key={f} className={css.fileName}>{f}</li>)}
                  </ul>
                </div>
              )}
              <ul className={css.fileList}>
                {review.plan.files.map((name) => (
                  <li key={name} className={css.fileRow}>
                    <span className={css.fileName}>{name}</span>
                    <span className={css.fileNote}>{replaced.has(name) ? words.fileReplaced : words.fileNew}</span>
                  </li>
                ))}
              </ul>
              <div className={css.actions}>
                <Button
                  variant={review.plan.remove.length > 0 ? "danger" : "primary"}
                  busy={submitting}
                  why={why}
                  onClick={() => void approve()}
                >
                  {approveLabel}
                </Button>
                <Button variant="quiet" onClick={clearReview}>{text.datasets.detail.cancel}</Button>
              </div>
            </>
          )}
        </div>
      </div>
    </Dialog>
  );
}
