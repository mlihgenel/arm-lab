import { LoaderCircle } from "lucide-react";
import { useEffect, useLayoutEffect, useRef } from "react";
import { ask, cardsOf, experimentOf, sendsHere, shownTurns, useChat } from "../state/chat";
import { useLastTest } from "../state/lastTest";
import { useModels } from "../state/models";
import { control, useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./Chat.module.css";
import { PausedExperiment } from "./Experiment";
import { toAboutPayload, type ScreenAbout } from "./screenAbout";
import { Turn } from "./Turn";

const words = text.chat;
const NEAR_PX = 60; // of the end: then it stays at the end

function Setup({ missing }: { missing: "not_installed" | "no_key" }) {
  return (
    <div className={css.state}>
      <strong>{words.setup[missing].title}</strong><p className={css.quiet}>{words.setup[missing].text}</p>
      <code className={css.command}>{words.setup.command}</code>
      {missing === "not_installed" && <a href="#/settings/assistant">{words.setup.app}</a>}
    </div>
  );
}
function Viewer() {
  const { link, operator } = useSession();
  if (operator || link !== "open") return null;
  return <div className={css.state}><strong>{words.viewer.title}</strong><p className={css.quiet}>{words.viewer.text}</p><Button size="s" onClick={() => void control("take")}>{words.viewer.take}</Button></div>;
}
function Empty({ screen }: { screen?: ScreenAbout }) {
  const { operator } = useSession();
  const scene = useStatus((status) => (status.sim ? status.sim_scene : null), null);
  const hasModels = useModels((models) => (models.rows?.length ?? 0) > 0);
  const dismissed = useChat((chat) => Boolean(screen && chat.aboutDismissed === screen.key));
  const missed = useLastTest()?.marks.some(({ worked }) => !worked);
  const { examples: say } = words;
  const lead = screen?.page === "datasets" && screen.id ? [say.readyToTrain]
    : screen?.page === "scenes" && screen.id ? [say.changeScene]
    : screen?.page === "run" && (hasModels || screen.id) ? [say.pickModel]
    : screen?.page === "training" && screen.id ? [say.thisTraining]
    : [];
  const rest = [...(scene ? [scene === "cube" ? say.cube : say.scene, say.test] : []), missed ? say.missed : say.training, say.next];
  const examples = [...new Set([...lead, ...rest])];
  const about = screen && !dismissed ? toAboutPayload(screen) : undefined;
  return (
    <div className={css.empty}><p className={css.hello}>{words.hello}</p>
      {examples.map((example) => <button key={example} type="button" className={css.example} disabled={!operator} onClick={() => void ask(example, about)}>{example}</button>)}</div>
  );
}

/** The open chat. What the person types goes into `Composer`, which stays under both tabs. */
export function Assistant({ screen }: { screen?: ScreenAbout } = {}) {
  const state = useChat();
  const { now, lost, chat, kept, sending } = state;
  const turns = shownTurns(state), cards = Object.values(cardsOf(state));
  const goes = now?.turn?.chat === chat && chat !== null;
  const experiment = turns.map((turn) => experimentOf(turn.text)?.id).findLast(Boolean);
  const log = useRef<HTMLDivElement>(null), atEnd = useRef(true);
  useEffect(() => { atEnd.current = true; }, [chat]);
  // What is new is followed, but nobody who reads further up is moved.
  useLayoutEffect(() => { const box = log.current; if (box && atEnd.current) box.scrollTop = box.scrollHeight; });
  if (!now) return <div className={css.log} role="log" aria-label={words.log}><p className={css.quiet} role="status">{lost ? words.lost : words.reading}</p></div>;
  return (
    <div ref={log} className={css.log} role="log" aria-label={words.log} aria-busy={goes} tabIndex={0}
      onScroll={({ currentTarget: box }) => { atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_PX; }}>
      {lost && <p className={css.quiet} role="status">{words.lost}</p>}
      {chat !== null && !kept && !turns.length && <p className={css.quiet} role="status">{words.reading}</p>}
      {turns.map((turn, i) => <Turn key={turn.id} turn={turn} chat={chat!} last={i === turns.length - 1} asks={Boolean(goes && now.turn?.question && now.turn.id === turn.id)} cards={cards.filter((card) => card.turn === turn.id)} />)}
      {experiment && !goes && <PausedExperiment key={experiment} id={experiment} />}
      {now.setup !== "ready" ? <Setup missing={now.setup} /> : sendsHere(state) && !now.turn ? <><div className={css.mine}><span className="visually-hidden">{words.you}: </span>{sending}</div>
        <p className={css.thinks}><LoaderCircle size={16} strokeWidth={2} aria-hidden />{words.thinking}</p></> : chat === null && <Empty screen={screen} />}
      <Viewer />
    </div>
  );
}
