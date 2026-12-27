import { Plus } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { go } from "../../routes";
import {
  clearTrackedMergeJob,
  datasetNeedsAttention,
  loadSummary,
  refreshDatasetsAndSummary,
  setListOpen,
  toggleMergeSelection,
  useDatasets,
} from "../../state/datasets";
import { every } from "../../state/every";
import { JOB_ACTIVE, loadJobs, loadTargets, useJobs } from "../../state/jobs";
import { useTellsItself, wasTold } from "../../state/jobNews";
import { useDeviceReady, notify, usePanel, useSession, useStatus } from "../../state/panel";
import { loadDatasets, useRecording, type Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, EmptyState } from "../../ui";
import { AddDataset } from "./AddDataset";
import { DatasetDetail } from "./DatasetDetail";
import { DatasetTable, type FilterKey, type SortKey } from "./DatasetTable";
import css from "./Datasets.module.css";
import { MergeDock } from "./MergeDock";
import { Summary } from "./Summary";

interface Props {
  open?: string;
  remove?: string;
}

const HEX_DATASET_ID = /^(?:link-)?[0-9a-f]{64}$/i;
const SUMMARY_PENDING_MS = 1000;
const SUMMARY_REFRESH_MS = 60_000;
const JOBS_POLL_MS = 2000;

function resolveSelection(datasets: Dataset[], open: string | undefined, exactIdOnly: boolean): Dataset | null {
  if (!open || open === "add" || open === "merge") return null;
  if (open.startsWith("id:")) {
    const id = open.slice(3);
    return datasets.find((d) => d.dataset_id === id) ?? null;
  }
  const byId = datasets.find((d) => d.dataset_id === open) ?? null;
  if (byId || exactIdOnly || HEX_DATASET_ID.test(open)) return byId;
  return datasets.find((d) => d.name === open && d.root_kind === "write")
    ?? datasets.find((d) => d.name === open)
    ?? null;
}

function durationOf(row: Dataset): number {
  return row.frames && row.fps && row.fps > 0 ? row.frames / row.fps : 0;
}

export default function Datasets({ open, remove }: Props) {
  const words = text.datasets;
  const link = usePanel((p) => p.link), ready = useDeviceReady();
  const generation = useStatus((s) => s.generation, null);
  const { operator } = useSession();

  const datasets = useRecording((r) => r.datasets);
  const loaded = useRecording((r) => r.datasetsLoaded);
  const loadError = useRecording((r) => r.datasetsError);
  const updatedAt = useRecording((r) => r.datasetsAt);

  const summary = useDatasets((d) => d.summary);
  const selectedIds = useDatasets((d) => d.selectedIds);
  const mergeJobId = useDatasets((d) => d.mergeJobId);
  useTellsItself(mergeJobId, "done");
  useEffect(() => { setListOpen(true); return () => setListOpen(false); }, []);
  const mergeJobName = useDatasets((d) => d.mergeJobName);
  const jobs = useJobs((j) => j.jobs);
  const jobsLoaded = useJobs((j) => j.jobsLoaded);

  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<FilterKey>("all");
  const [sort, setSort] = useState<SortKey>("newest");
  const [activeTask, setActiveTask] = useState("");
  const [addModalOpen, setAddModalOpen] = useState(false);

  const showAdd = addModalOpen || open === "add";

  const seenFinishedRef = useRef<Set<string> | null>(null);

  useEffect(() => {
    if (!ready) return;
    void Promise.all([loadDatasets(), loadSummary(), loadTargets(), loadJobs()]);
  }, [ready, generation]);

  const pendingSizes = summary?.pending ?? 0;
  useEffect(() => {
    if (!ready) return;
    const wait = pendingSizes > 0 ? SUMMARY_PENDING_MS : SUMMARY_REFRESH_MS;
    // Sizes are only in the summary. Later the table is read with it, so both show the same datasets.
    return every(wait, pendingSizes > 0 ? loadSummary : refreshDatasetsAndSummary);
  }, [ready, pendingSizes]);

  const trackedMergeJob = mergeJobId ? jobs.find((j) => j.id === mergeJobId) ?? null : null;
  const hasActiveJobs = jobs.some((j) => (JOB_ACTIVE as readonly string[]).includes(j.state))
    || Boolean(mergeJobId && (!trackedMergeJob || (JOB_ACTIVE as readonly string[]).includes(trackedMergeJob.state)));

  useEffect(() => {
    if (link !== "open" || !hasActiveJobs) return;
    return every(JOBS_POLL_MS, loadJobs);
  }, [link, hasActiveJobs]);

  useEffect(() => {
    const finished = jobs.filter((j) => !(JOB_ACTIVE as readonly string[]).includes(j.state));
    if (!jobsLoaded) return;
    if (seenFinishedRef.current === null) {
      seenFinishedRef.current = new Set(finished.map((j) => j.id));
    } else {
      const newlyFinished = finished.filter((j) => !seenFinishedRef.current!.has(j.id));
      for (const job of newlyFinished) seenFinishedRef.current.add(job.id);
      if (newlyFinished.length > 0 && !newlyFinished.every((j) => j.id === mergeJobId)) {
        void refreshDatasetsAndSummary();
      }
    }
    if (!mergeJobId || !trackedMergeJob) return;
    if (trackedMergeJob.state === "done") {
      const createdName = mergeJobName, late = wasTold(mergeJobId);
      clearTrackedMergeJob();
      void refreshDatasetsAndSummary().then(() => {
        if (late) return; // it ended while another page was open
        const created = useRecording.getState().datasets.find((d) => d.name === createdName && d.root_kind === "write");
        notify({ tone: "ok", text: words.merge.done(createdName), source: "merge" });
        if (created) go(`datasets/${encodeURIComponent(created.dataset_id)}`);
      });
    } else if (!(JOB_ACTIVE as readonly string[]).includes(trackedMergeJob.state)) {
      clearTrackedMergeJob();
    }
  }, [jobs, jobsLoaded, mergeJobId, mergeJobName, trackedMergeJob, words.merge]);

  const counts = useMemo<Record<FilterKey, number>>(() => {
    let hub = 0;
    let local = 0;
    let attention = 0;
    for (const row of datasets) {
      if (row.recording_status === "in_progress") continue;
      if (datasetNeedsAttention(row)) attention++;
      else if (row.hub_revision) hub++;
      else local++;
    }
    return { all: datasets.length, hub, local, attention };
  }, [datasets]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const list = datasets.filter((row) => {
      if (activeTask && (row.task ?? "").trim() !== activeTask) return false;
      if (filter === "attention" && !datasetNeedsAttention(row)) return false;
      if (filter === "hub" && (datasetNeedsAttention(row) || row.recording_status === "in_progress" || !row.hub_revision)) {
        return false;
      }
      if (filter === "local" && (datasetNeedsAttention(row) || row.recording_status === "in_progress" || Boolean(row.hub_revision))) {
        return false;
      }
      if (needle) {
        const hay = `${row.name}\n${row.task ?? ""}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
    if (sort === "newest") return list;
    return [...list].sort((a, b) => {
      if (sort === "name") return a.name.localeCompare(b.name);
      if (sort === "episodes") return (b.episodes ?? 0) - (a.episodes ?? 0);
      return durationOf(b) - durationOf(a);
    });
  }, [datasets, activeTask, filter, query, sort]);

  const selected = resolveSelection(datasets, open, remove !== undefined);
  const addWhy = !operator ? words.why.viewOnly : undefined;

  function closeAdd() {
    setAddModalOpen(false);
    if (open === "add") go("datasets");
  }

  return (
    <div className={css.page}>
      <div className={css.head}>
        <div className={css.actions}>
          <Button variant={selected || selectedIds.length >= 2 ? "default" : "primary"} icon={Plus} why={addWhy} onClick={() => setAddModalOpen(true)}>
            {words.addDataset}
          </Button>
        </div>
      </div>

      {loadError && (
        <div className={css.errorBar} role="status">
          <span>{words.loadError}{datasets.length > 0 ? ` ${words.oldListNote}` : ""}</span>
          <Button size="s" onClick={() => void refreshDatasetsAndSummary()}>{words.tryAgain}</Button>
        </div>
      )}

      {loaded && datasets.length === 0 ? (
        <EmptyState
          title={words.emptyTitle}
          text={words.emptyText}
          action={
            <div className={css.actions}>
              <Button variant="primary" onClick={() => go("record")}>{words.recordFirst}</Button>
              <Button why={addWhy} onClick={() => setAddModalOpen(true)}>{words.addDataset}</Button>
            </div>
          }
        />
      ) : (
        <>
          {summary && (
            <Summary
              summary={summary}
              attentionActive={filter === "attention"}
              onToggleAttention={() => setFilter((f) => (f === "attention" ? "all" : "attention"))}
              activeTask={activeTask}
              onToggleTask={setActiveTask}
            />
          )}

          <div className={css.grid}>
            <div className={css.listCol}>
              <DatasetTable
                allRows={datasets}
                rows={filtered}
                counts={counts}
                query={query}
                onQuery={setQuery}
                filter={filter}
                onFilter={setFilter}
                sort={sort}
                onSort={setSort}
                activeTask={activeTask}
                onClearFilters={() => {
                  setQuery("");
                  setFilter("all");
                  setActiveTask("");
                }}
                openId={selected?.dataset_id ?? null}
                onOpen={(id) => go(`datasets/${encodeURIComponent(id)}`)}
                selectedIds={selectedIds}
                onToggleSelect={toggleMergeSelection}
                updatedAt={updatedAt}
                onRefresh={() => void refreshDatasetsAndSummary()}
              />
              <MergeDock datasets={datasets} primary={!selected} />
            </div>

            {selected ? (
              <DatasetDetail
                key={selected.dataset_id}
                row={selected}
                remove={remove}
                onDeleted={() => go("datasets")}
              />
            ) : (
              <div className={css.placeholder}>{words.selectPrompt}</div>
            )}
          </div>
        </>
      )}

      {showAdd && (
        <AddDataset
          datasets={datasets}
          onClose={closeAdd}
          onOpened={(id) => go(`datasets/${encodeURIComponent(id)}`)}
        />
      )}
    </div>
  );
}
