import { useEffect, useRef, useState } from "react";
import { listImportFolders, type ImportFolderListing } from "../../state/jobs";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";
import { FolderBrowser } from "../datasets/FolderBrowser";

const words = text.settings;
/** Folders of the computer of the arm. The open one is chosen. */
export function FolderPicker({ from, operator, onPick, onClose }: { from: string; operator: boolean; onPick: (path: string) => void; onClose: () => void }) {
  const [listing, setListing] = useState<ImportFolderListing | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const newest = useRef(0);
  const ask = async (path?: string, why = "") => {
    const mine = ++newest.current;
    try {
      const found = await listImportFolders(path);
      if (mine === newest.current) { setListing(found); setError(why); }
    } catch (problem) {
      if (mine !== newest.current) return;
      setError((problem as Error).message);
      if (path && path === from && !listing) return ask(undefined, (problem as Error).message); // the folder in use is gone, as with a disk that was taken out
    }
    if (mine === newest.current) setLoading(false);
  };
  const browse = (path: string) => { setLoading(true); void ask(path); };
  useEffect(() => {
    const asked = newest;
    void ask(from || undefined);
    return () => { asked.current++; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when it opens
  }, []);
  return (
    <Dialog title={words.chooseTitle} onClose={onClose} actions={<><Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="primary" disabled={!operator || loading || !listing} onClick={() => onPick(listing!.path)}>{words.useFolder}</Button></>}>
      <FolderBrowser listing={listing} loading={loading} error={error} selectedPath="" operator={operator} onBrowse={browse} onPick={({ path }) => browse(path)} />
    </Dialog>
  );
}
