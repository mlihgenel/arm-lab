import {
  blockedWhy,
  compatibilityHint,
  datasetStatus,
  formatDate,
  formatDay,
  formatDuration,
  rowSource,
} from "../../state/datasets";
import type { Dataset } from "../../state/recording";
import { text } from "../../text/en";
import { Button, Segmented, StatusDot } from "../../ui";
import css from "./DatasetTable.module.css";

export type FilterKey = "all" | "hub" | "local" | "attention";
export type SortKey = "newest" | "name" | "episodes" | "duration";

interface Props {
  allRows: Dataset[];
  rows: Dataset[];
  counts: Record<FilterKey, number>;
  query: string;
  onQuery: (value: string) => void;
  filter: FilterKey;
  onFilter: (value: FilterKey) => void;
  sort: SortKey;
  onSort: (value: SortKey) => void;
  activeTask: string;
  onClearFilters: () => void;
  openId: string | null;
  onOpen: (id: string) => void;
  selectedIds: string[];
  onToggleSelect: (id: string) => void;
  updatedAt: string;
  onRefresh: () => void;
}

export function DatasetTable({
  allRows,
  rows,
  counts,
  query,
  onQuery,
  filter,
  onFilter,
  sort,
  onSort,
  activeTask,
  onClearFilters,
  openId,
  onOpen,
  selectedIds,
  onToggleSelect,
  updatedAt,
  onRefresh,
}: Props) {
  const words = text.datasets;
  const firstSelected = selectedIds.length > 0
    ? allRows.find((d) => d.dataset_id === selectedIds[0]) ?? null
    : null;
  const nameCounts = new Map<string, number>();
  for (const row of allRows) nameCounts.set(row.name, (nameCounts.get(row.name) ?? 0) + 1);

  const hasFilter = Boolean(query.trim() || filter !== "all" || activeTask);
  const shownEpisodes = rows.reduce((sum, row) => sum + (row.episodes ?? 0), 0);

  return (
    <div className={css.wrap}>
      <div className={css.tools}>
        <input
          type="search"
          className={css.search}
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder={words.search}
          aria-label={words.search}
          autoComplete="off"
          spellCheck={false}
        />
        <Segmented<FilterKey>
          label={words.filters.label}
          value={filter}
          onChange={onFilter}
          options={[
            { value: "all", label: `${words.filters.all} (${counts.all})` },
            { value: "hub", label: `${words.filters.hub} (${counts.hub})` },
            { value: "local", label: `${words.filters.local} (${counts.local})` },
            { value: "attention", label: `${words.filters.attention} (${counts.attention})` },
          ]}
        />
        <select
          className={css.sort}
          aria-label={words.sort.label}
          value={sort}
          onChange={(e) => onSort(e.target.value as SortKey)}
        >
          <option value="newest">{words.sort.newest}</option>
          <option value="name">{words.sort.name}</option>
          <option value="episodes">{words.sort.episodes}</option>
          <option value="duration">{words.sort.duration}</option>
        </select>
        {hasFilter && (
          <Button size="s" variant="quiet" onClick={onClearFilters}>
            {words.clearFilters}
          </Button>
        )}
      </div>

      {rows.length > 0 ? (
        <div className={css.tableWrap}>
          <table className={css.table}>
            <thead>
              <tr>
                <th scope="col" className={css.checkCell}>
                  <span className="visually-hidden">{words.columns.select}</span>
                </th>
                <th scope="col">{words.columns.name}</th>
                <th scope="col" className={css.num}>{words.columns.episodes}</th>
                <th scope="col" className={`${css.num} ${css.optCol}`}>{words.columns.duration}</th>
                <th scope="col" className={css.optCol}>{words.columns.cameras}</th>
                <th scope="col" className={css.optCol}>{words.columns.date}</th>
                <th scope="col">{words.columns.status}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const status = datasetStatus(row);
                const src = rowSource(row);
                const checked = selectedIds.includes(row.dataset_id);
                const blocked = blockedWhy(row);
                const hint = firstSelected && !checked ? compatibilityHint(firstSelected, row) : null;
                const twin = (nameCounts.get(row.name) ?? 0) > 1;
                const href = `#/datasets/${encodeURIComponent(row.dataset_id)}`;
                return (
                  <tr
                    key={row.dataset_id}
                    className={`${css.row} ${openId === row.dataset_id ? css.active : ""}`}
                    onClick={() => onOpen(row.dataset_id)}
                  >
                    <td className={css.checkCell} onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        className={css.checkbox}
                        checked={checked}
                        disabled={Boolean(blocked) && !checked}
                        title={blocked || undefined}
                        aria-label={words.merge.selectRow(row.name)}
                        onChange={() => onToggleSelect(row.dataset_id)}
                      />
                    </td>
                    <td className={css.nameCell}>
                      <div className={css.nameLine}>
                        <a
                          href={href}
                          className={css.link}
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            onOpen(row.dataset_id);
                          }}
                        >
                          {row.name}
                        </a>
                        <span className={`${css.badge} ${src === "sim" || src === "mixed" ? css.badgeSim : ""}`}>
                          {words.sources[src]}
                        </span>
                      </div>
                      {row.task && <span className={css.task}>{row.task}</span>}
                      {twin && row.path && <span className={css.monoPath}>{row.path}</span>}
                      {hint && <span className={css.compat}>{words.compat[hint]}</span>}
                    </td>
                    <td className={css.num}>{row.episodes ?? words.none}</td>
                    <td className={`${css.num} ${css.optCol}`}>{formatDuration(row.frames, row.fps)}</td>
                    <td className={css.optCol}>{(row.cameras ?? []).join(", ") || words.none}</td>
                    <td className={`${css.nowrap} ${css.optCol}`} title={formatDate(row.created_at)}>
                      {formatDay(row.created_at)}
                    </td>
                    <td className={css.nowrap}>
                      <StatusDot tone={status.tone} label={status.label} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className={css.empty} role="status">
          <p>{words.noMatch}</p>
          <Button size="s" onClick={onClearFilters}>{words.clearFilters}</Button>
        </div>
      )}

      <div className={css.foot}>
        <span>{words.totals(rows.length, allRows.length, shownEpisodes)}</span>
        <span>
          {updatedAt && `${words.updatedAt(updatedAt)} `}
          <Button size="s" variant="quiet" onClick={onRefresh}>{words.refresh}</Button>
        </span>
      </div>
    </div>
  );
}
