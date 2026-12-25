import { useState } from "react";
import { doctorOf, loadDoctor, useDoctor } from "../../state/doctor";
import { useEvents } from "../../state/events";
import { useMeasure } from "../../state/measure";
import { cameraProblem } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Panel, Segmented, StatusDot } from "../../ui";
import type { Part } from "./Arms";
import css from "./Diagnostics.module.css";
import { Facts, show, Trend } from "./Trend";

const words = text.diagnostics;
const ms = (value: number | null | undefined) => (typeof value === "number" && value >= 1000 ? show(value / 1000, " s") : show(value, " ms"));

export function Cameras({ status, config }: Part) {
  const cameras = Object.entries(status.cameras);
  const said = words.cameras;
  const known = [...new Set([...Object.keys(config?.cameras ?? {}), ...cameras.map(([name]) => name)])];
  if (!known.length) return <Panel title={words.tabs.cameras}><p className={css.hint}>{said.none}</p></Panel>;
  return <>
    <div className={css.halves}>{known.map((name) => {
      const camera = status.cameras[name], set = config?.cameras?.[name], problem = cameraProblem(status, name);
      return (
        <Panel key={name} title={name}>
          <StatusDot tone={problem ? "stop" : !camera ? "off" : camera.ready ? "ok" : "warn"} label={problem || (camera?.ready ? said.ready : said.notReady)} />
          <Trend name={`age.${name}`} title={said.age} value={camera?.age_ms} unit=" ms" least={50} />
          <Facts rows={[[said.source, String(set?.path ?? camera?.source ?? words.none)], [said.size, set ? `${set.width} × ${set.height}${set.fps ? `, ${text.camera.fps(set.fps)}` : ""}` : words.none],
            [said.preview, camera?.preview_fps ? text.camera.fps(camera.preview_fps) : said.off]]} />
        </Panel>);
    })}</div>
    <Panel title={said.facts}><Facts rows={[[said.waits, ms(status.metrics?.camera_wait_max_ms)], [said.reused, show(status.metrics?.camera_dup_frames)], [said.drops, show(status.metrics?.camera_drops)]]} /></Panel>
  </>;
}

export function Loop({ status, config }: Part) {
  const said = words.loop, goal = config?.loop?.teleop_hz, now = status.metrics ?? {};
  return (
    <Panel title={words.tabs.loop}>
      <div className={css.halves}>
        <Trend name="hz" title={said.rate} value={status.hz} unit=" Hz" digits={1} least={5} note={goal ? said.target(goal) : undefined} />
        <Trend name="tick_p99_ms" title={said.tick} value={now.tick_p99_ms} unit=" ms" digits={1} least={5} />
        <Trend name="tick_jitter_p99_ms" title={said.jitter} value={now.tick_jitter_p99_ms} unit=" ms" digits={1} least={5} />
      </div>
      <h3>{said.facts}</h3>
      <Facts rows={[[said.late, ms(now.max_tick_late_ms)], [said.estop, ms(now.estop_latency_ms)], [said.odd, show(now.suspicious_readings)], [said.jump, show(now.connect_jump_raw)]]} />
    </Panel>
  );
}

export function Computer({ status, config }: Part) {
  const said = words.computer, host = status.host ?? {};
  return <>
    <Panel title={words.tabs.computer}>
      <div className={css.halves}>
        <Trend name="cpu_agent_pct" title={said.cpu} value={host.cpu_agent_pct} unit=" %" least={20} />
        <Trend name="cpu_total_pct" title={said.total} value={host.cpu_total_pct} unit=" %" least={20} note={host.cpu_total_pct == null ? said.linux : undefined} />
        {host.temp_c != null && <Trend name="temp_c" title={said.heat} value={host.temp_c} unit=" °C" least={5} />}
      </div>
      <Facts rows={[[said.name, config?.host ?? words.none], [said.disk, show(host.disk_free_gb, " GB")], [said.cores, show(host.cpu_cores)],
        [said.versions, Object.entries(status.versions ?? {}).filter(([, version]) => version).map(([name, version]) => `${name} ${version!.slice(0, 12)}`).join(" · ") || words.none]]} />
    </Panel>
    <Checks generation={status.generation} />
  </>;
}
function Checks({ generation }: { generation: number }) {
  const doctor = useDoctor(), report = doctorOf(doctor, generation), said = words.checks;
  const now = useMeasure((measure) => measure.now);
  return (
    <Panel title={said.title} actions={!doctor.missing && <Button size="s" busy={doctor.busy} onClick={() => void loadDoctor(true)}>{doctor.busy ? said.running : said.run}</Button>}>
      <p className={css.hint}>{doctor.missing ? said.missing : said.hint}</p>
      {doctor.error && <p role="alert" className={css.bad}>{doctor.error}</p>}
      {!report && !doctor.busy && !doctor.error && !doctor.missing && <p>{said.never}</p>}
      {report && doctor.at !== null && <p className={css.hint}>{said.when(Math.max(0, now - doctor.at) / 60_000)}</p>}
      {report && <p>{report.failed || report.warnings ? words.doctor(report.failed, report.warnings).replace(/^[^:]+: (.)/, (_, first: string) => first.toUpperCase()) : said.fine}</p>}
      {report && <ul className={css.checks}>{report.checks.map(({ id, status, name, detail, fix }) => (
        <li key={id}><StatusDot tone={status === "ok" ? "ok" : status === "warn" ? "warn" : "stop"} label={`${name}: ${said.states[status] ?? status}`} />
          <p className={css.hint}>{detail}</p>{status !== "ok" && fix && <p>{fix}</p>}</li>))}</ul>}
    </Panel>
  );
}

export function Connection({ status, link }: Part) {
  const said = words.link;
  const trip = useMeasure((measure) => measure.trip);
  return (
    <Panel title={words.tabs.connection}>
      <StatusDot tone={link === "open" ? "ok" : "stop"} label={link === "open" ? text.states.IDLE! : text.link.lost} />
      <Trend name="round_trip" title={said.trip} value={link === "open" ? trip : null} unit=" ms" digits={1} least={20} note={said.hint} />
      <Facts rows={[[said.clients, show(status.clients)]]} />
    </Panel>
  );
}

export function Log() {
  const events = useEvents((store) => store.events), said = words.log;
  const [which, setWhich] = useState<"all" | "errors">("all");
  const shown = which === "all" ? events : events.filter(({ error }) => error);
  return (
    <Panel title={words.tabs.log} actions={<Segmented label={said.which} value={which} onChange={setWhich} options={[{ value: "all", label: said.all }, { value: "errors", label: said.errors }]} />}>
      <p className={css.hint}>{said.hint}</p>
      {shown.length > 0 ? <ol className={css.log}>{shown.map(({ id, at, text: what, error, count }) => (
        <li key={id} data-error={error || undefined}><time className={css.mono} dateTime={at.toISOString()}>{at.toTimeString().slice(0, 8)}</time><span>{what}{count > 1 && ` ${said.times(count)}`}</span></li>))}</ol>
        : <p>{which === "all" ? said.none : said.noErrors}</p>}
    </Panel>
  );
}
