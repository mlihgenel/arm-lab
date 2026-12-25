import { Boxes, CircleDot, Cpu, Database, Gamepad2, House, ListChecks, Play, Settings, Stethoscope, type LucideIcon } from "lucide-react";
import { useEffect, useRef } from "react";
import { PAGES, type Page } from "../routes";
import { deviceOf, useConfig } from "../state/config";
import { activeJobCount, useJobs } from "../state/jobs";
import { text } from "../text/en";
import { Logo } from "./Logo";
import css from "./Rail.module.css";

const ICONS: Record<(typeof PAGES)[number], LucideIcon> = {
  home: House, operate: Gamepad2, record: CircleDot, run: Play, datasets: Database, training: Cpu,
  scenes: Boxes, activity: ListChecks, diagnostics: Stethoscope, settings: Settings,
};

export function Rail({ page }: { page: Page }) {
  const config = useConfig();
  const device = deviceOf(config);
  const here = useRef<HTMLAnchorElement>(null);
  // On a phone the menu is wider than the screen.
  useEffect(() => { here.current?.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }, [page]);
  const activeJobs = useJobs((state) => activeJobCount(state.jobs));
  return (
    <nav aria-label={text.nav} className={css.rail}>
      <div className={css.brand}><Logo />{config?.name && <span className={css.device} title={device}>{config.name}</span>}</div>
      {PAGES.map((name) => {
        const Icon = ICONS[name];
        const count = name === "activity" ? activeJobs : 0;
        return (
          <a key={name} ref={name === page ? here : undefined} href={`#/${name}`} aria-current={name === page ? "page" : undefined} className={name === "activity" ? css.lower : undefined}>
            <span className={css.iconWrap}>
              <Icon size={18} strokeWidth={1.8} aria-hidden />
              {count > 0 && <span className={css.badge} aria-label={text.activity.badge(count)}>{count}</span>}
            </span>
            {text.pages[name]}
          </a>
        );
      })}
    </nav>
  );
}
