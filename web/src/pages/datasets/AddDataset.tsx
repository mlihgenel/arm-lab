import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../../api/http";
import { DATASET_NAME_RE, refreshDatasetsAndSummary } from "../../state/datasets";
import {
  cancelJob,
  JOB_ACTIVE,
  listImportFolders,
  loadJobs,
  previewImport,
  startImport,
  useJobs,
  type ImportFolderEntry,
  type ImportFolderListing,
  type ImportPlan,
  type ImportSourceRequest,
} from "../../state/jobs";
import { tellsItself, useTellsItself } from "../../state/jobNews";
import { useSession } from "../../state/panel";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog, Field, Segmented } from "../../ui";
import css from "./AddDataset.module.css";
import { AddDatasetCheck, AddDatasetCopy } from "./AddDatasetSteps";
import { FolderBrowser } from "./FolderBrowser";

interface Props {
  datasets: Dataset[];
  onClose: () => void;
  onOpened: (id: string) => void;
}

type Step = "choose" | "check" | "copy";
type Source = "folder" | "hub";

export function AddDataset({ datasets, onClose, onOpened }: Props) {
  const words = text.datasets.add;
  const { operator } = useSession();
  const jobs = useJobs((s) => s.jobs);

  const [step, setStep] = useState<Step>("choose");
  const [source, setSource] = useState<Source>("folder");
  const [listing, setListing] = useState<ImportFolderListing | null>(null);
  const [folderLoading, setFolderLoading] = useState(false);
  const [folderError, setFolderError] = useState("");
  const [pathInput, setPathInput] = useState("");
  const [repo, setRepo] = useState("");
  const [revision, setRevision] = useState("");
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<ImportPlan | null>(null);
  const [reviewed, setReviewed] = useState<ImportSourceRequest | null>(null);
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  useTellsItself(jobId, "all");
  const [jobName, setJobName] = useState("");
  const [cancelling, setCancelling] = useState(false);

  const folderAsk = useRef(0);
  const previewAsk = useRef(0);
  const mounted = useRef(true);
  const refreshedFor = useRef<string | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (!operator) return;
    let cancelled = false;
    const mine = ++folderAsk.current;
    void listImportFolders().then(
      (data) => {
        if (!cancelled && mounted.current && folderAsk.current === mine) {
          setListing(data);
          setFolderError("");
        }
      },
      (err) => {
        if (!cancelled && mounted.current && folderAsk.current === mine) {
          setFolderError((err as Error).message);
        }
      },
    );
    return () => { cancelled = true; };
  }, [operator]);

  const browse = useCallback(async (dir?: string) => {
    const mine = ++folderAsk.current;
    setFolderLoading(true);
    setFolderError("");
    try {
      const data = await listImportFolders(dir);
      if (!mounted.current || folderAsk.current !== mine) return;
      setListing(data);
    } catch (err) {
      if (!mounted.current || folderAsk.current !== mine) return;
      setFolderError((err as Error).message);
    } finally {
      if (mounted.current && folderAsk.current === mine) setFolderLoading(false);
    }
  }, []);

  const currentJob = jobId ? jobs.find((j) => j.id === jobId) ?? null : null;
  const active = Boolean(jobId && (!currentJob || (JOB_ACTIVE as readonly string[]).includes(currentJob.state)));

  useEffect(() => {
    if (step !== "copy" || !jobId || !active) return;
    const timer = setInterval(() => {
      if (!document.hidden) void loadJobs();
    }, 2000);
    return () => clearInterval(timer);
  }, [step, jobId, active]);

  useEffect(() => {
    if (currentJob?.state === "done" && refreshedFor.current !== currentJob.id) {
      refreshedFor.current = currentJob.id;
      void refreshDatasetsAndSummary();
    }
  }, [currentJob]);

  function resetPreview() {
    previewAsk.current++;
    setChecking(false);
    setPlan(null);
    setReviewed(null);
    setError("");
  }

  function pickFolder(entry: ImportFolderEntry) {
    resetPreview();
    setPathInput(entry.path);
    if (!entry.dataset) void browse(entry.path);
  }

  function buildRequest(): ImportSourceRequest | null {
    if (source === "folder") {
      const trimmed = pathInput.trim();
      return trimmed ? { source: "folder", path: trimmed } : null;
    }
    const repo_id = repo.trim();
    if (!repo_id) return null;
    const rev = revision.trim();
    return rev ? { source: "hub", repo_id, revision: rev } : { source: "hub", repo_id };
  }

  async function runPreview() {
    const req = buildRequest();
    if (!operator || !req || checking) return;
    const mine = ++previewAsk.current;
    setChecking(true);
    setError("");
    setPlan(null);
    setReviewed(null);
    try {
      const nextPlan = await previewImport(req);
      if (!mounted.current || previewAsk.current !== mine) return;
      setPlan(nextPlan);
      setReviewed(req);
      setName(nextPlan.name || "");
      setStep("check");
    } catch (err) {
      if (!mounted.current || previewAsk.current !== mine) return;
      setError((err as Error).message);
    } finally {
      if (mounted.current && previewAsk.current === mine) setChecking(false);
    }
  }

  const trimmedName = name.trim();
  const nameError = !DATASET_NAME_RE.test(trimmedName)
    ? text.datasets.merge.nameBad
    : datasets.some((d) => d.name === trimmedName && d.root_kind === "write")
      ? text.datasets.merge.nameTaken
      : "";
  const startWhy = !operator
    ? text.datasets.why.viewOnly
    : !plan || !reviewed
      ? words.checkButton
      : (plan.problems?.length ?? 0) > 0
        ? plan.problems![0]!
        : nameError;

  async function runStart() {
    if (startWhy || submitting || !plan || !reviewed) return;
    setSubmitting(true);
    setError("");
    try {
      const id = await startImport({ ...reviewed, name: trimmedName, approval: plan.approval });
      if (!mounted.current) return;
      tellsItself.set(id, "all"); // before the first list with it can come
      setJobId(id);
      setJobName(trimmedName);
      refreshedFor.current = null;
      setStep("copy");
    } catch (err) {
      if (!mounted.current) return;
      if (err instanceof ApiError && err.review) {
        setPlan(null);
        setReviewed(null);
        setStep("choose");
        setError(words.reviewAgain);
      } else {
        setError((err as Error).message);
      }
    } finally {
      if (mounted.current) setSubmitting(false);
    }
  }

  async function runCancel() {
    if (!jobId || !operator || cancelling) return;
    setCancelling(true);
    setError("");
    try {
      await cancelJob(jobId);
    } catch (err) {
      if (mounted.current) setError((err as Error).message);
    } finally {
      if (mounted.current) setCancelling(false);
    }
  }

  function tryAgain() {
    setJobId(null);
    setJobName("");
    setStep("choose");
    resetPreview();
  }

  const checkWhy = !operator
    ? text.datasets.why.viewOnly
    : !buildRequest()
      ? (source === "folder" ? words.needFolder : words.needRepo)
      : "";
  const stepIndex = step === "choose" ? 0 : step === "check" ? 1 : 2;
  const importedDataset = jobName
    ? datasets.find((d) => d.name === jobName && d.root_kind === "write") ?? null
    : null;

  return (
    <Dialog
      title={words.title}
      onClose={onClose}
      actions={
        step === "choose" ? (
          <>
            <Button onClick={onClose}>{text.datasets.detail.cancel}</Button>
            <Button variant="primary" busy={checking} why={checkWhy || undefined} onClick={() => void runPreview()}>
              {checking ? words.checking : words.checkButton}
            </Button>
          </>
        ) : step === "check" ? (
          <>
            <Button onClick={() => { resetPreview(); setStep("choose"); }}>{words.back}</Button>
            <Button variant="primary" busy={submitting} why={startWhy || undefined} onClick={() => void runStart()}>
              {submitting ? words.starting : words.startButton}
            </Button>
          </>
        ) : (
          <Button onClick={onClose}>{text.ui.close}</Button>
        )
      }
    >
      <div className={css.body}>
        <ol className={css.steps}>
          {words.steps.map((label, idx) => (
            <li
              key={label}
              className={`${css.step} ${idx === stepIndex ? css.current : idx < stepIndex ? css.done : ""}`}
              aria-current={idx === stepIndex ? "step" : undefined}
            >
              <span>{idx + 1}.</span>
              <span>{label}</span>
            </li>
          ))}
        </ol>

        {error && <p className={css.bad} role="alert">{error}</p>}

        {step === "choose" && (
          <>
            <Segmented<Source>
              label={words.sourceLabel}
              value={source}
              disabled={!operator}
              onChange={(next) => {
                setSource(next);
                resetPreview();
                if (next === "folder" && !listing && operator) void browse();
              }}
              options={[
                { value: "folder", label: words.folderSource },
                { value: "hub", label: words.hubSource },
              ]}
            />
            <p className={css.hint}>{source === "folder" ? words.folderNote : words.hubNote}</p>

            {source === "folder" ? (
              <>
                <FolderBrowser
                  listing={listing}
                  loading={folderLoading}
                  error={folderError}
                  selectedPath={pathInput}
                  operator={operator}
                  onBrowse={(dir) => void browse(dir)}
                  onPick={pickFolder}
                />
                <Field label={words.pathLabel}>
                  <input
                    type="text"
                    className={css.input}
                    value={pathInput}
                    disabled={!operator}
                    placeholder={words.pathPlaceholder}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(e) => { setPathInput(e.target.value); resetPreview(); }}
                  />
                </Field>
              </>
            ) : (
              <>
                <Field label={words.repoLabel}>
                  <input
                    type="text"
                    className={css.input}
                    value={repo}
                    disabled={!operator}
                    placeholder={words.repoPlaceholder}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(e) => { setRepo(e.target.value); resetPreview(); }}
                  />
                </Field>
                <Field label={words.revLabel}>
                  <input
                    type="text"
                    className={css.input}
                    value={revision}
                    disabled={!operator}
                    placeholder={words.revPlaceholder}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(e) => { setRevision(e.target.value); resetPreview(); }}
                  />
                </Field>
              </>
            )}
          </>
        )}

        {step === "check" && plan && (
          <AddDatasetCheck
            plan={plan}
            name={name}
            nameError={nameError}
            disabled={!operator || submitting}
            onName={(v) => { setName(v); setError(""); }}
          />
        )}

        {step === "copy" && (
          <AddDatasetCopy
            active={active}
            currentJob={currentJob}
            jobName={jobName}
            importedDataset={importedDataset}
            operator={operator}
            cancelling={cancelling}
            onClose={onClose}
            onOpened={onOpened}
            onCancel={() => void runCancel()}
            onRetry={tryAgain}
          />
        )}
      </div>
    </Dialog>
  );
}
