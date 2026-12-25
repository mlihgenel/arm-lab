// A training as the agent tells it, for tests.
import type { Run } from "../state/training";

export const run = (over: Partial<Run> = {}): Run => ({
  id: "r1", dataset: "pencil", account: "alice", flavor: "t4-small", minutes: 300, max_usd: "2.00", state: "running", message: null,
  url: "https://huggingface.co/jobs/alice/1", step: 400, steps: 1000, revision: "d".repeat(40), output: "alice/pencil-act-r1",
  output_url: "https://huggingface.co/alice/pencil-act-r1", output_state: "pending", output_revision: null, created_at: "2026-12-20T10:00:00+00:00",
  checked_at: "2026-12-20T11:00:00+00:00", check_error: null, finished_at: null, open: true, loss: 0.5, loss_step: 400, loss_broken: false,
  elapsed_s: 3600, left_s: 1800, late: false, cost: "0.41", read_to: 400, history_open: true, start: "scratch", parent_model: null, base_step: 0,
  checkpoint_step: null, batch_size: 8, dataset_repo: "alice/pencil", imported: false, ...over,
});
