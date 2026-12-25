import { useState } from "react";
import { resetEvents, useEvents } from "../../state/events";
import { text } from "../../text/en";
import { Button, EmptyState, Segmented, StatusDot } from "../../ui";
import css from "./Activity.module.css";

const words = text.activity.history;

export function HistoryView() {
  const events = useEvents((state) => state.events);
  const [which, setWhich] = useState<"all" | "problems">("all");
  const shown = which === "all" ? events : events.filter((entry) => entry.error);

  return (
    <section className={css.panel}>
      <div className={css.line}>
        <p className={css.hint}>{words.note}</p>
        <span className={css.end}>
          <span className={css.actions}>
            <Segmented
              label={words.filter}
              value={which}
              onChange={setWhich}
              options={[
                { value: "all", label: words.all },
                { value: "problems", label: words.problems },
              ]}
            />
            {events.length > 0 && (
              <Button size="s" variant="quiet" onClick={resetEvents}>
                {words.clear}
              </Button>
            )}
          </span>
        </span>
      </div>
      {shown.length === 0 ? (
        <EmptyState
          title={which === "all" ? words.emptyTitle : words.noProblems}
          text={which === "all" ? words.empty : ""}
        />
      ) : (
        <div className={css.scroll}>
          <table className={css.table}>
            <thead>
              <tr>
                <th>{words.columns.time}</th>
                <th>{words.columns.event}</th>
                <th>{words.columns.result}</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((entry) => (
                <tr key={entry.id}>
                  <td className={css.mono}>
                    <time dateTime={entry.at.toISOString()}>{entry.at.toTimeString().slice(0, 8)}</time>
                  </td>
                  <td>
                    {entry.text}
                    {entry.count > 1 && ` ${words.times(entry.count)}`}
                  </td>
                  <td>
                    <StatusDot
                      tone={entry.error ? "stop" : "ok"}
                      label={entry.error ? words.problem : words.ok}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
