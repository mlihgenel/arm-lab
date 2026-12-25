import { ArrowUp } from "lucide-react";
import type { ImportFolderEntry, ImportFolderListing } from "../../state/jobs";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./AddDataset.module.css";

interface Props {
  listing: ImportFolderListing | null;
  loading: boolean;
  error: string;
  selectedPath: string;
  operator: boolean;
  onBrowse: (dir: string) => void;
  onPick: (entry: ImportFolderEntry) => void;
}

export function FolderBrowser({ listing, loading, error, selectedPath, operator, onBrowse, onPick }: Props) {
  const words = text.datasets.add;
  return (
    <div className={css.browser} aria-label={words.foldersLabel}>
      {(listing?.shortcuts?.length ?? 0) > 0 && (
        <div className={css.shortcuts}>
          {listing!.shortcuts.map((s) => (
            <Button
              key={s.path}
              size="s"
              variant="quiet"
              disabled={!operator || loading}
              onClick={() => onBrowse(s.path)}
            >
              {s.name}
            </Button>
          ))}
        </div>
      )}
      <div className={css.pathBar}>
        <Button
          size="s"
          icon={ArrowUp}
          aria-label={words.up}
          disabled={!operator || loading || !listing?.parent}
          onClick={() => listing?.parent && onBrowse(listing.parent)}
        />
        <span>{listing?.path ?? text.datasets.none}</span>
      </div>
      {error && <p className={css.bad} role="alert">{error}</p>}
      {loading && <p className={css.hint}>{text.datasets.loading}</p>}
      {!loading && listing && listing.folders.length === 0 && (
        <p className={css.hint}>{words.noFolders}</p>
      )}
      {(listing?.folders.length ?? 0) > 0 && (
        <ul className={css.folderList}>
          {listing!.folders.map((entry) => (
            <li key={entry.path}>
              <button
                type="button"
                className={css.folderBtn}
                aria-pressed={selectedPath === entry.path}
                disabled={!operator}
                onClick={() => onPick(entry)}
              >
                <span>{entry.name}</span>
                {entry.dataset && <span className={css.dsTag}>{words.datasetTag}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {listing?.truncated && <p className={css.hint}>{words.truncated}</p>}
    </div>
  );
}
