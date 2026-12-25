import { goTo, setSetup } from "../../state/setup";
import { camerasToSave, summary } from "../../state/setupRules";
import { text } from "../../text/en";
import { Button, Field, Panel, Segmented, StatusDot } from "../../ui";
import type { Part } from "./Ports";
import css from "./Setup.module.css";

const words = text.setup;
export function Save({ setup, off }: Part) {
  const { devices, rerun, name, updateName, exit, saving } = setup, locked = off || saving;
  const update = setup.mode === "update" && (rerun || devices.length > 0);
  return <>
    <header className={css.head}><h2>{words.saveTitle}</h2><p>{words.saveHelp}</p></header>
    <Panel title={rerun ? updateName : words.device}>
      {devices.length > 0 && !rerun && <div className={css.start}><Segmented label={words.saveTitle} value={setup.mode} disabled={locked} options={[{ value: "update", label: words.modeUpdate }, { value: "new", label: words.modeNew }]} onChange={(mode) => setSetup({ mode })} /></div>}
      {update && !rerun && <Field label={words.updateWhich}><select value={updateName} disabled={locked} onChange={({ target }) => setSetup({ updateName: target.value })}>
        {devices.map((device) => <option key={device.name} value={device.name}>{[device.name, device.same_arms && words.sameArms, device.ids?.join(" / ")].filter(Boolean).join(" · ")}</option>)}</select></Field>}
      {update ? <p className={css.hint}>{words.updateHelp} {!camerasToSave(setup).length && words.noCameraKeep}</p>
        : <Field label={words.deviceName}><input type="text" value={name} maxLength={64} disabled={locked} spellCheck={false} onChange={({ target }) => setSetup({ name: target.value })} /></Field>}
    </Panel>
    <Panel title={words.summary}>
      <ul className={css.list}>{summary(setup).map(({ key, step, image, title, detail, extra, chip, tone }) => (
        <li key={key}>{image && <img src={image} alt="" className={css.thumb} />}
          <span>{title}<small><code className={css.path}>{detail}</code></small><small>{extra}</small></span><StatusDot tone={tone} label={chip} />
          <Button size="s" variant="quiet" disabled={exit !== "" || saving} aria-label={words.changeOf(title)} onClick={() => void goTo(step)}>{words.change}</Button></li>))}</ul>
      <p className={css.hint}>{words.changeLater}</p>
    </Panel>
  </>;
}
