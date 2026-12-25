import { Camera as Lens, Search, Trash2 } from "lucide-react";
import { addCamera, findCameras, preview, removeCamera, setCamera } from "../../state/setup";
import { cameraChip, cameraFacts, canPreview, lerobotSaid, mismatch, sizesDiffer, type Camera } from "../../state/setupRules";
import { text } from "../../text/en";
import { Button, Field, NumberField, StatusDot } from "../../ui";
import type { Part } from "./Ports";
import css from "./Setup.module.css";

const words = text.setup;
export function Cameras({ setup, off }: Part) {
  const { cameras, finding, findDone, findErrors, cameraHint, most } = setup;
  return <>
    <header className={css.head}><h2>{words.camerasTitle}</h2><p>{words.camerasHelp}</p></header>
    <div className={css.row}>
      <Button variant={cameras.length ? "default" : "primary"} icon={Search} busy={finding} disabled={off || cameras.some(({ busy }) => busy)} onClick={() => void findCameras()}>{finding ? words.searching : findDone ? words.findAgain : words.findCameras}</Button>
      <Button variant="quiet" disabled={off || finding || cameras.length >= most} onClick={addCamera}>{words.advanced}</Button>
    </div>
    <p className={css.hint}>{words.cameraPermission}</p>
    {cameraHint && <p className={css.hint}>{cameraHint}</p>}
    {findDone && !finding && !cameras.length && <p role="status">{words.noneFound}</p>}
    {findErrors.length > 0 && <ul className={css.errors}>{findErrors.map((error) => <li key={error}>{error}</li>)}</ul>}
    {sizesDiffer(setup) && <p className={css.note}>{words.sizesDiffer}</p>}
    <div className={css.cameras}>{cameras.map((camera, index) => <One key={camera.key} camera={camera} first={index === 0} setup={setup} off={off || finding} />)}</div>
    <datalist id="setup-cameras">{setup.known.map((path) => <option key={path} value={path} />)}</datalist>
  </>;
}

function One({ camera, first, off }: Part & { camera: Camera; first: boolean }) {
  const { key, auto, name, path, label, image, error, busy, width, height, fps } = camera, chip = cameraChip(camera), odd = mismatch(camera), locked = off || busy;
  return (
    <section className={css.card} aria-label={words.cameraNamed(name)}>
      <div className={css.picture}>{image ? <img src={image} alt={words.cameraNamed(name)} /> : <Lens size={28} strokeWidth={1.4} aria-hidden />}</div>
      <header><StatusDot tone={chip.tone} label={chip.text} />{first && <span className={css.hint}>{words.primary}</span>}</header>
      <Field label={words.cameraName}><input type="text" value={name} disabled={locked} spellCheck={false} onChange={({ target }) => setCamera(key, { name: target.value })} /></Field>
      {auto ? <p className={css.hint}>{label && <>{label}<br /></>}<code className={css.path}>{path}</code></p> : <>
        <Field label={words.cameraPath}><input type="text" list="setup-cameras" value={path} disabled={locked} spellCheck={false} onChange={({ target }) => setCamera(key, { path: target.value })} /></Field>
        <div className={css.mode}>
          <NumberField label={words.width} value={width} min={1} max={7680} whole disabled={locked} onChange={(value) => setCamera(key, { width: value ?? 0 })} />
          <NumberField label={words.height} value={height} min={1} max={4320} whole disabled={locked} onChange={(value) => setCamera(key, { height: value ?? 0 })} />
          <NumberField label={words.cameraFps} value={fps} min={1} max={240} disabled={locked} onChange={(value) => setCamera(key, { fps: value ?? 0 })} />
        </div>
      </>}
      <p>{cameraFacts(camera)}</p>
      <p className={camera.lerobot?.ok === false ? css.bad : css.hint}>{lerobotSaid(camera)}</p>
      {odd && <p className={css.warn}>{odd}</p>}
      {error && <p role="alert" className={css.bad}>{error}</p>}
      <div className={css.row}>
        {!auto && <Button size="s" busy={busy} disabled={locked || !canPreview(camera)} onClick={() => void preview(key)}>{busy ? words.previewing : words.preview}</Button>}
        <Button size="s" variant="quiet" icon={Trash2} disabled={locked} aria-label={words.removeNamed(name)} onClick={() => removeCamera(key)}>{words.removeCamera}</Button>
      </div>
    </section>
  );
}
