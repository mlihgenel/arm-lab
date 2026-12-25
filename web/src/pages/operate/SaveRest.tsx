import { useEffect, useState } from "react";
import { command, useRefusal } from "../../state/arm";
import { useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";

const words = text.operate;
/** Asks before the pose is kept. Closes when saving is no longer possible. */
export function SaveRest({ onClose }: { onClose: () => void }) {
  const refused = useRefusal("rest_save");
  useEffect(() => { if (refused) onClose(); }, [refused, onClose]);
  return (
    <Dialog title={words.saveTitle} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="primary" onClick={() => { onClose(); void command("rest_save"); }}>{words.saveYes}</Button></>}>
      {words.saveText}
    </Dialog>
  );
}

/** Only where the pose can be saved now. */
export function SaveRestButton() {
  const [saving, setSaving] = useState(false);
  const refused = useRefusal("rest_save");
  const sim = useStatus((status) => status.sim, false);
  if (sim || refused) return null;
  return <div><Button size="s" onClick={() => setSaving(true)}>{words.saveRest}</Button>{saving && <SaveRest onClose={() => setSaving(false)} />}</div>;
}
