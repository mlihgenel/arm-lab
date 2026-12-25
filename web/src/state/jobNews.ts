import { useEffect } from "react";
import { parseRoute } from "../routes";
import { text } from "../text/en";
import { isJobActive, useJobs } from "./jobs";
import { notify } from "./panel";

/** Jobs whose page tells the end itself: always, or only when all went well. */
export const tellsItself = new Map<string, "all" | "done">();

/** Ends that were told as a message: a page that comes later does not tell them again. */
const told = new Set<string>();
export const wasTold = (id: string) => told.has(id);

/** While this is on the page, it tells how the job ends. */
export const useTellsItself = (id: string | null, which: "all" | "done") => useEffect(() => {
  if (!id) return;
  tellsItself.set(id, which);
  return () => { tellsItself.delete(id); };
}, [id, which]);

/** A message for each job that ends while another page than Activity is open. */
export function watchFinishedJobs(): () => void {
  let seen: Set<string> | null = null;
  return useJobs.subscribe(({ jobs, jobsLoaded }) => {
    if (!jobsLoaded) return;
    const ended = jobs.filter((job) => !isJobActive(job));
    const news = seen ? ended.filter(({ id }) => !seen!.has(id)) : [];
    seen = new Set([...(seen ?? []), ...ended.map(({ id }) => id)]);
    if (parseRoute(location.hash).page === "activity") { for (const { id } of news) told.add(id); return; } // seen there
    for (const { id, kind, state, dataset } of news) {
      const own = tellsItself.get(id);
      if (own === "all" || own === state) continue;
      told.add(id);
      const { kinds, ends, ended: say } = text.activity;
      notify({ tone: state === "done" ? "ok" : "stop", text: say(kinds[kind] ?? kind, ends[state] ?? state, dataset), source: `job ${id}` });
    }
  });
}
export const useWatchFinishedJobs = () => useEffect(watchFinishedJobs, []);
