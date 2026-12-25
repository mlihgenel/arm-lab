import { CircleDot, Copy, Cpu, Eye, Play, RefreshCw, Scissors, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { go } from "../../routes";
import {
  blockedWhy,
  canContinueDataset,
  canSendDataset,
  checkDatasetHub,
  datasetChecks,
  datasetStatus,
  deleteDataset,
  editWhy,
  formatDate,
  formatDuration,
  loadReplay,
  MAX_EPISODE_BOXES,
  removeWhy,
  replayWhy,
  rowSource,
  useDatasets,
} from "../../state/datasets";
import { notify, useSession, useStatus } from "../../state/panel";
import { addTo, type Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Dialog, StatusDot } from "../../ui";
import css from "./DatasetDetail.module.css";
import { DeleteEpisodes } from "./DeleteEpisodes";
import { FirstEpisode } from "./FirstEpisode";
import { SendDataset } from "./SendDataset";

interface Props {
  row: Dataset;
  /** The episode to delete, as the address of the viewer's link names it. */
  remove?: string;
  onDeleted: () => void;
}

export function DatasetDetail({ row, remove, onDeleted }: Props) {
  const words = text.datasets.detail;
  const { operator } = useSession();
  const sim = useStatus((s) => s.sim, false);
  const mock = useStatus((s) => s.mock, false);
  const armState = useStatus((s) => s.state, "DISCONNECTED");
  const hubPending = useDatasets((s) => Boolean(s.hubPending[row.dataset_id]));
  const hubError = useDatasets((s) => s.hubErrors[row.dataset_id] ?? "");

  const [copyState, setCopyState] = useState<"" | "ok" | "fail">("");
  const [replayEpisode, setReplayEpisode] = useState(1);
  const [replayBusy, setReplayBusy] = useState(false);
  const [sendOpen, setSendOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  const [trashing, setTrashing] = useState(false);
  const [trashError, setTrashError] = useState("");

  const status = datasetStatus(row);
  const src = rowSource(row);
  const checks = datasetChecks(row);
  const blocked = blockedWhy(row);
  const episodesCount = typeof row.episodes === "number" ? row.episodes : 0;

  const episodesWhy = row.recording_status === "in_progress"
    ? text.datasets.why.openSession
    : episodesCount === 0
      ? text.datasets.why.noEpisodes
      : src === "mock" ? text.datasets.why.mock : undefined;
  const trainWhy = blocked || (!row.hub_revision ? text.datasets.why.uploadFirst : !operator ? text.datasets.why.viewOnly : "");
  const uploadWhy = !canSendDataset(row) ? (blocked || text.datasets.why.notOwn) : !operator ? text.datasets.why.viewOnly : "";
  const deleteEpWhy = editWhy(row, operator);
  const trashWhy = removeWhy(row, operator);
  const playWhy = replayWhy(row, operator, sim || mock, armState);

  const repoName = (row.hub ?? "").split("/datasets/")[1] ?? row.hub ?? "";
  const hubCheckText = row.hub_state
    ? `${words.remoteStates[row.hub_state.state] ?? row.hub_state.state}${row.hub_state.state !== "hub_verified" && row.hub_state.detail ? ` (${row.hub_state.detail})` : ""} · ${row.hub_state.checked_at.replace("T", " ")}`
    : text.datasets.none;
  const hubCheckBad = Boolean(row.hub_state && ["hub_differs", "unreachable", "no_login"].includes(row.hub_state.state));

  async function copyRevision() {
    if (!row.hub_revision) return;
    try {
      await navigator.clipboard.writeText(row.hub_revision);
      setCopyState("ok");
      setTimeout(() => setCopyState(""), 2000);
    } catch {
      setCopyState("fail");
    }
  }

  async function runReplay() {
    if (playWhy || replayBusy) return;
    setReplayBusy(true);
    try {
      const idx = Math.max(0, Math.min(episodesCount - 1, replayEpisode - 1));
      await loadReplay(row, idx);
      go("operate");
    } catch (err) {
      notify({ text: text.datasets.replay.refused((err as Error).message), source: "replay" });
    } finally {
      setReplayBusy(false);
    }
  }

  async function confirmTrash() {
    if (trashWhy || trashing) return;
    setTrashing(true);
    setTrashError("");
    try {
      await deleteDataset(row);
      setTrashOpen(false);
      onDeleted();
    } catch (err) {
      setTrashError(words.deleteFailed((err as Error).message));
      setTrashOpen(false);
    } finally {
      setTrashing(false);
    }
  }

  const replayNote = row.source === "sim"
    ? text.datasets.replay.simNote
    : row.merged?.by_source?.sim
      ? text.datasets.replay.mixedNote
      : text.datasets.replay.realNote;
  const mergedParts = row.merged?.by_source
    ? Object.entries(row.merged.by_source).map(([k, v]) => `${v} ${text.datasets.sources[k] ?? k}`).join(", ")
    : "";
  const mergedNames = (row.merged?.sources ?? [])
    .map((s) => `${s.name ?? text.datasets.none} (${s.episodes})`)
    .join(", ");
  const importOrigin = row.imported
    ? row.imported.source === "hub"
      ? `${words.hubTitle}: ${row.imported.repo_id ?? text.datasets.none}${row.imported.revision ? ` (${row.imported.revision.slice(0, 7)})` : ""}`
      : words.addedFolder
    : "";

  return (
    <article className={css.panel} aria-label={row.name}>
      <header className={css.head}>
        <div className={css.titleRow}>
          <h2>{row.name}</h2>
          <span className={css.badge}>{text.datasets.sources[src]}</span>
          <StatusDot tone={status.tone} label={status.label} />
        </div>
        {row.task && <p className={css.task}>{row.task}</p>}
      </header>

      {!episodesWhy && row.cameras?.[0] && <FirstEpisode row={row} camera={row.cameras[0]} />}

      <div className={css.stats}>
        <div className={css.stat}><strong>{row.episodes ?? text.datasets.none}</strong><span>{words.episodes}</span></div>
        <div className={css.stat}><strong>{formatDuration(row.frames, row.fps)}</strong><span>{words.length}</span></div>
        <div className={css.stat}><strong>{row.frames?.toLocaleString("en-US") ?? text.datasets.none}</strong><span>{words.frames}</span></div>
        <div className={css.stat}><strong>{row.fps ?? text.datasets.none}</strong><span>{words.fps}</span></div>
        <div className={css.stat}><strong>{(row.cameras ?? []).join(", ") || text.datasets.none}</strong><span>{words.cameras}</span></div>
      </div>

      <div className={css.actions}>
        <Button
          variant="primary"
          icon={Eye}
          why={episodesWhy}
          onClick={() => go(`datasets/${encodeURIComponent(row.dataset_id)}/episodes/1`)}
        >
          {words.lookEpisodes}
        </Button>
        {canContinueDataset(row) && (
          <Button
            icon={CircleDot}
            why={!operator ? text.datasets.why.viewOnly : undefined}
            onClick={() => {
              addTo(row);
              go("record");
            }}
          >
            {words.recordMore}
          </Button>
        )}
        <Button
          icon={Cpu}
          why={trainWhy || undefined}
          tucked={Boolean(trainWhy)}
          onClick={() => go(`training/new/dataset/${encodeURIComponent(row.dataset_id)}`)}
        >
          {words.train}
        </Button>
        <Button
          icon={Upload}
          why={uploadWhy || undefined}
          onClick={() => setSendOpen(true)}
        >
          {words.upload}
        </Button>
        <Button
          icon={Scissors}
          why={deleteEpWhy || undefined}
          onClick={() => setEditOpen(true)}
        >
          {words.deleteEpisodes}
        </Button>
      </div>

      {row.hub_revision && row.revision_status === "local_changes" && (
        <p className={css.warn}>{words.localChangesNote}</p>
      )}

      <section className={css.section}>
        <h3>{words.checksTitle}</h3>
        <ul className={css.checks}>
          {checks.map((item) => (
            <li key={item.key} className={css.checkRow}>
              <StatusDot tone={item.tone} label={item.label} />
              {item.hint && <p className={css.hint}>{item.hint}</p>}
            </li>
          ))}
        </ul>
      </section>

      <section className={css.section}>
        <h3>{words.hubTitle}</h3>
        {row.hub || row.hub_revision ? (
          <dl className={css.facts}>
            {row.hub && (
              <div>
                <dt>{words.repository}</dt>
                <dd>
                  <a href={row.hub} target="_blank" rel="noopener noreferrer" className={`${css.link} ${css.mono}`}>
                    {repoName}
                  </a>
                </dd>
              </div>
            )}
            {row.hub_revision && (
              <div>
                <dt>{words.revision}</dt>
                <dd className={css.revRow}>
                  <code className={css.mono}>
                    {copyState === "fail" ? row.hub_revision : row.hub_revision.slice(0, 7)}
                  </code>
                  <Button size="s" variant="quiet" icon={Copy} onClick={() => void copyRevision()}>
                    {copyState === "ok" ? words.copied : copyState === "fail" ? words.copyFailed : words.copy}
                  </Button>
                </dd>
              </div>
            )}
            <div>
              <dt>{words.thisCopy}</dt>
              <dd>{words.revisionStates[row.revision_status ?? "unverified"] ?? words.revisionStates.unverified}</dd>
            </div>
            <div>
              <dt>{words.hubChecked}</dt>
              <dd className={hubCheckBad ? css.bad : undefined}>{hubCheckText}</dd>
            </div>
          </dl>
        ) : (
          <p className={css.hint}>{words.notOnHub}</p>
        )}
        {hubError && <p className={css.bad} role="alert">{hubError}</p>}
        {row.hub && canSendDataset(row) && (
          <div className={css.actions}>
            <Button
              size="s"
              icon={RefreshCw}
              busy={hubPending}
              why={!operator ? text.datasets.why.viewOnly : undefined}
              onClick={() => void checkDatasetHub(row)}
            >
              {hubPending ? words.checkingHub : words.checkHub}
            </Button>
          </div>
        )}
      </section>

      <section className={css.section}>
        <h3>{words.replayTitle}</h3>
        <div className={css.replayRow}>
          <label htmlFor="replay-ep-select">{text.datasets.replay.episode}</label>
          {episodesCount > MAX_EPISODE_BOXES ? (
            <input
              id="replay-ep-select"
              type="number"
              min={1}
              max={episodesCount}
              className={css.select}
              value={Math.min(replayEpisode, Math.max(1, episodesCount))}
              onChange={(e) => {
                const next = Number(e.target.value);
                if (Number.isSafeInteger(next) && next >= 1) setReplayEpisode(Math.min(episodesCount, next));
              }}
            />
          ) : (
            <select
              id="replay-ep-select"
              className={css.select}
              value={Math.min(replayEpisode, Math.max(1, episodesCount))}
              disabled={episodesCount === 0}
              onChange={(e) => setReplayEpisode(Number(e.target.value))}
            >
              {Array.from({ length: episodesCount }, (_, idx) => (
                <option key={idx + 1} value={idx + 1}>{idx + 1}</option>
              ))}
            </select>
          )}
          <Button
            size="s"
            icon={Play}
            busy={replayBusy}
            why={playWhy || undefined}
            onClick={() => void runReplay()}
          >
            {text.datasets.replay.button}
          </Button>
        </div>
        <p className={css.hint}>{replayNote}</p>
      </section>

      <section className={css.section}>
        <h3>{words.detailsTitle}</h3>
        <dl className={css.facts}>
          <div><dt>{words.recorded}</dt><dd>{formatDate(row.created_at)}</dd></div>
          <div><dt>{words.root}</dt><dd>{words.rootKinds[row.root_kind ?? ""] ?? row.root_kind ?? text.datasets.none}</dd></div>
          {row.source === "sim" && (
            <div><dt>{words.origin}</dt><dd>{row.sim_scene ? words.simArmScene(row.sim_scene) : words.simArm}</dd></div>
          )}
          {mergedParts && <div><dt>{words.origin}</dt><dd>{mergedParts}</dd></div>}
          {row.successes && (
            <div>
              <dt>{words.simResult}</dt>
              <dd>{words.simSuccesses(row.successes.in_bin, row.successes.known, row.merged?.by_source?.sim ?? episodesCount)}</dd>
            </div>
          )}
          {mergedNames && <div className={css.wide}><dt>{words.mergedFrom}</dt><dd>{mergedNames}</dd></div>}
          {importOrigin && <div className={css.wide}><dt>{words.addedFrom}</dt><dd>{importOrigin}</dd></div>}
          {row.path && <div className={css.wide}><dt>{words.folder}</dt><dd className={css.mono}>{row.path}</dd></div>}
        </dl>
      </section>

      <section className={css.danger}>
        <h3>{words.dangerTitle}</h3>
        <p className={css.hint}>{words.trashNote} <code>armlab dataset restore</code>.</p>
        <div className={css.actions}>
          <Button
            variant="danger"
            icon={Trash2}
            why={trashWhy || undefined}
            onClick={() => setTrashOpen(true)}
          >
            {words.moveTrash}
          </Button>
        </div>
        {trashError && <p className={css.bad} role="alert">{trashError}</p>}
      </section>

      {sendOpen && <SendDataset key={row.dataset_id} row={row} onClose={() => setSendOpen(false)} />}
      {(editOpen || remove !== undefined) && (
        <DeleteEpisodes
          key={`${row.dataset_id}:${remove ?? "manual"}`}
          row={row}
          first={remove}
          onClose={() => {
            setEditOpen(false);
            if (remove !== undefined) go(`datasets/${encodeURIComponent(row.dataset_id)}`);
          }}
        />
      )}
      {trashOpen && (
        <Dialog
          title={words.trashConfirmTitle(row.name)}
          onClose={() => setTrashOpen(false)}
          actions={
            <>
              <Button onClick={() => setTrashOpen(false)}>{words.cancel}</Button>
              <Button variant="danger" busy={trashing} why={trashWhy || undefined} onClick={() => void confirmTrash()}>
                {words.trashConfirmButton}
              </Button>
            </>
          }
        >
          <p>{words.trashConfirmBody(row.name)}</p>
        </Dialog>
      )}
    </article>
  );
}
