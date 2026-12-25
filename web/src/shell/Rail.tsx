import { Boxes, CircleDot, Cpu, Database, Gamepad2, House, ListChecks, Play, Settings, Stethoscope, type LucideIcon } from "lucide-react";
import { PAGES, type Page } from "../routes";
import { activeJobCount, useJobs } from "../state/jobs";
import { text } from "../text/en";
import css from "./Rail.module.css";

const ICONS: Record<(typeof PAGES)[number], LucideIcon> = {
  home: House, operate: Gamepad2, record: CircleDot, run: Play, datasets: Database, training: Cpu,
  scenes: Boxes, activity: ListChecks, diagnostics: Stethoscope, settings: Settings,
};

export function Rail({ page }: { page: Page }) {
  const activeJobs = useJobs((state) => activeJobCount(state.jobs));
  return (
    <nav aria-label={text.nav} className={css.rail}>
      <span className={css.brand}>{text.title}</span>
      {PAGES.map((name) => {
        const Icon = ICONS[name];
        const count = name === "activity" ? activeJobs : 0;
        return (
          <a key={name} href={`#/${name}`} aria-current={name === page ? "page" : undefined} className={name === "activity" ? css.lower : undefined}>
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
