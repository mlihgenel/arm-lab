"use strict";
// Training on Hugging Face Jobs: the runs of the Training page and the form of a new one.

const TRAINING_URL = "/api/training";
const TRAINING_POLL_MS = 30000;
const TRAINING_ACTIVE_POLL_MS = 5000;
const TRAINING_ACTIVE = ["submitting", "submission_unknown", "scheduling", "running"];
const TRAIN_KINDS = ["dataset", "resume", "finetune"]; // what a new training starts from

// How far a training is, for its bar: `fraction` is null when nobody knows, `base` is where a
// continued one began. level "none": no bar at all, "off": it stopped there.
function trainingProgress(run) {
  const { state, step, steps, output_state } = run;
  const known = step > 0 && steps > 0;
  // the model is still being saved after the last step: full only when it is done
  const percent = known ? Math.min(99, Math.floor((100 * step) / steps)) : null;
  const base = run.base_step > 0 && steps > 0 ? run.base_step / steps : 0;
  const at = (fraction, text, level = "") => ({ fraction, base, text, level });
  if (state === "submission_unknown") return at(null, T.trainUnknown, "none");
  if (state === "submitting" || state === "scheduling") return at(null, T.trainPhases[state]);
  if (state === "running") {
    if (!known) return at(null, T.trainPhases.preparing);
    return at(percent / 100, T.trainStep(step, steps, percent), run.loss_broken ? "bad" : run.late ? "warn" : "");
  }
  if (state === "done") {
    if (output_state === "missing") return at(1, T.trainNoModel, "bad");
    return at(1, output_state === "verified" ? T.trainPhases.ready : T.trainPhases.pending);
  }
  if (state === "failed" || state === "cancelled") {
    return known ? at(percent / 100, T.trainStep(step, steps, percent), "off") : at(0, T.trainStates[state], "off");
  }
  return at(null, String(state), "none");
}

const trainingMixin = {
    async postTraining(path, body) {
      return panelFetch(`${TRAINING_URL}/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
    },
    // The Training page has its own addresses. What was reviewed never comes from one, and is
    // dropped by every change of the address.
    routeTraining(item, changed) {
      const { view, kind, id } = trainingView(item);
      const model = view === "model" || (kind && kind !== "dataset") ? id : null;
      this.trainView = view;
      this.runId = view === "run" ? id : null;
      this.trainFrom = kind ? { kind, id } : null;
      if (model !== this.modelId || this.modelInfo?.error) {
        this.modelId = model;
        this.loadModel();
      }
      this.trainReview = null;
      this.trainCancelAsk = null;
      this.trainLog = null;
      if (this.trainForm?.id !== this.trainOwner()) this.trainForm = null;
      this.trainFormError = "";
      this.trainFormAsked = "";
      this.openTrainForm();
      if (!changed && this.runId) this.loadCharts();
    },
    // The title of a view that took the place of another: a keyboard user goes on from there.
    focusTitle(el) {
      if (this.viewMoved) this.$nextTick(() => this.focusIfLost(el, { preventScroll: true }));
    },
    // The new training of the address: a form and its review belong to it alone.
    trainOwner() { return this.trainFrom ? `${this.trainFrom.kind}:${this.trainFrom.id}` : undefined; },
    // What it starts from: {name, href, loading, problem}. No review without it.
    trainSource() {
      if (!this.trainFrom) return null;
      const { kind, id } = this.trainFrom;
      if (kind === "dataset") {
        const row = this.datasetRows().find((d) => d.id === id);
        if (!row) return { name: "", href: "", loading: !this.datasetsLoaded && !this.datasetsError, problem: T.trainNoDataset };
        return { name: row.name, href: `#/datasets/id:${id}`, loading: false, problem: row.revision ? "" : T.trainNeedsUpload };
      }
      const m = this.selectedModel();
      if (!m) return { name: "", href: "", loading: !this.trainingLoaded && !this.trainingError, problem: this.trainingLoaded ? T.trainGone : T.trainingError };
      const problem = this.modelLacks(m, kind);
      return { name: m.name, href: m.href, loading: problem === T.modelChecking, problem };
    },
    // Asks for the prices once per address; `again` after they could not be read.
    async openTrainForm(again = false) {
      const id = this.trainOwner();
      if (!id || this.trainForm || (this.trainFormAsked === id && !again)) return;
      const { kind, id: from } = this.trainFrom;
      if (kind !== "dataset" && this.trainSource().problem) return; // loadModel() comes back here
      this.trainFormAsked = id;
      this.trainFormError = "";
      try {
        const r = await panelFetch(`${TRAINING_URL}/hardware`);
        if (!r.ok) throw new Error(await refusalReason(r));
        const { hardware, max_job_usd, defaults } = await r.json();
        const m = this.selectedModel(), done = this.modelNow(m)?.checkpoint_step || 0;
        if (this.trainOwner() !== id || this.trainForm || (kind !== "dataset" && !m)) return;
        const more = kind === "dataset" ? { dataset_id: from }
          : kind === "finetune" ? { parent: from, dataset_id: "" }
            : { parent: from, done, batch_size: m.batch,
              steps: Math.min(500000, m.total > done ? m.total : done + defaults.steps) };
        this.trainForm = { id, kind, hardware, max_job_usd, ...defaults, ...more };
      } catch (e) {
        if (this.trainOwner() === id) this.trainFormError = T.trainUnavailable(e.message);
      }
    },
    trainingRequest(form) {
      const options = {
        steps: Number(form.steps),
        batch_size: Number(form.batch_size),
        flavor: form.flavor,
        minutes: Number(form.minutes),
      };
      const from = form.parent ? { parent: form.parent } : {};
      if (form.kind === "resume") { // with the data and the batch size it had
        delete options.batch_size;
        return { ...from, options };
      }
      const name = this.datasetRows().find((d) => d.id === form.dataset_id)?.name;
      return { dataset: name, dataset_id: form.dataset_id, ...from, options };
    },
    // What was reviewed no longer matches the form.
    trainingEdited() {
      this.trainReview = null;
      this.trainFormError = "";
    },
    async reviewTraining() {
      const form = this.trainForm;
      if (!this.operator || this.trainBusy || !form || form.id !== this.trainOwner() || this.trainSource().problem) return;
      this.trainReview = null;
      this.trainBusy = true;
      this.trainFormError = "";
      const request = this.trainingRequest(form);
      try {
        const r = await this.postTraining("preview", request);
        if (!r.ok) throw new Error(await refusalReason(r));
        const { plan } = await r.json();
        if (this.operator && this.trainOwner() === form.id && this.trainForm === form) this.trainReview = { id: form.id, request, plan };
      } catch (e) {
        if (this.trainForm === form) this.trainFormError = T.jobRefused(e.message);
      } finally {
        this.trainBusy = false;
      }
    },
    async approveTraining() {
      const review = this.trainReview;
      const id = review?.id;
      if (!this.operator || this.trainBusy || !review || id !== this.trainOwner()) return;
      this.trainReview = null;
      this.trainBusy = true;
      let again = false;
      const tell = (text) => { // paid: also when the page was left meanwhile
        if (this.trainOwner() === id) this.trainFormError = text;
        else this.showToast(text);
      };
      try {
        const r = await this.postTraining("start", { ...review.request, approval: review.plan.approval });
        if (r.ok) {
          const { run } = await r.json();
          const here = this.trainOwner() === id;
          this.trainForm = null;
          this.training = [run, ...this.training.filter((t) => t.id !== run.id)];
          if (here) location.hash = `#/training/run/${run.id}`;
          if (this.trainingShown()) this.loadTraining();
          return;
        }
        const { why, review: changed } = await refusal(r);
        again = changed;
        tell(r.status === 500 ? why : T.jobRefused(why)); // 500: it may be running
      } catch (e) {
        // the request may have arrived: the list tells, a second start would cost again
        tell(T.trainNoAnswer);
      } finally {
        this.trainBusy = false;
      }
      if (again) {
        await this.reviewTraining();
        if (this.trainReview) this.trainFormError = T.trainReviewAgain;
      }
    },
    // What is reviewed before a paid training starts.
    trainingFacts(plan) {
      const at = plan.parent_revision ? ` (${plan.parent_revision.slice(0, 7)})` : "";
      return [
        [T.trainAccount, plan.account],
        plan.parent_model ? [T.trainOrigins[plan.start](plan.base_step), plan.parent_model + at, true] : null,
        [T.trainData, `${plan.dataset} (${plan.revision.slice(0, 7)}), ${T.trainDataSize(plan)}`, true],
        [T.trainRecipe, T.trainRecipeText(plan)],
        [T.trainMachine, plan.hardware],
        [T.trainModel, plan.output, true],
      ].filter(Boolean).map(([label, value, mono]) => ({ label, value, mono: Boolean(mono) }));
    },
    trainingShown() { return ["training", "activity"].includes(this.page); },
    async loadTraining() {
      clearTimeout(this.trainTimer);
      const mine = ++this.trainLoop;
      const take = async (r) => {
        if (!r.ok) throw new Error(String(r.status));
        const { runs, look, unknown } = await r.json();
        if (mine !== this.trainLoop) return false;
        const known = this.selectedModel();
        this.training = runs || [];
        if (!known && this.selectedModel()) this.loadModel(); // of a link opened before it was found
        if (this.selectedRun()) this.trainingLoaded = true; // the open one is here: no need to wait
        this.trainUnknown = unknown || 0;
        const asked = this.training.find((run) => run.id === this.trainCancelAsk);
        if (asked && !TRAINING_ACTIVE.includes(asked.state)) this.trainCancelAsk = null; // it ended meanwhile
        return Boolean(look); // for those that other computers started
      };
      try {
        const look = await take(await panelFetch(TRAINING_URL));
        const open = look || this.training.some((r) => r.open);
        if (mine === this.trainLoop && this.page === "training" && this.operator && open) await take(await this.postTraining("refresh"));
        if (mine !== this.trainLoop) return;
        this.trainingError = false;
        this.trainingLoaded = true;
        await this.loadCharts();
      } catch (e) {
        if (mine === this.trainLoop) this.trainingError = true;
      }
      if (mine !== this.trainLoop) return;
      clearTimeout(this.trainTimer);
      if (this.trainingShown()) {
        const open = this.training.filter((r) => r.open);
        // Hugging Face limits the account, not one training: after any failed check, ask less often
        const fast = this.page === "training" && open.length > 0 && !open.some((r) => r.check_error);
        this.trainTimer = setTimeout(() => this.loadTraining(), fast ? TRAINING_ACTIVE_POLL_MS : TRAINING_POLL_MS);
      }
    },
    // What /metrics has of the open training, when there is more than what is already here. Every
    // chart is drawn from this one answer.
    async loadCharts() {
      const mine = ++this.trainChartLoop;
      const r = this.training.find((run) => run.id === this.runId);
      if (!r?.loss_step) return;
      const news = [r.loss_step, r.read_to, r.history_open].join(); // an older hole may be filled too
      if (this.trainCharts[r.id]?.news === news) return;
      try {
        const answer = await panelFetch(`${TRAINING_URL}/${encodeURIComponent(r.id)}/metrics`);
        if (!answer.ok) throw new Error(String(answer.status));
        const { points, spacing, first, steps, bad } = await answer.json();
        if (mine !== this.trainChartLoop) return;
        if (!points.length) throw new Error("printed, but it could not be kept");
        this.trainCharts[r.id] = { news, points, spacing, first, last: steps, bad };
        delete this.trainChartErrors[r.id];
      } catch (e) {
        if (mine === this.trainChartLoop) this.trainChartErrors[r.id] = true;
      }
    },
    // Loss, L1 and the learning rate, each with its own axis. A rate that never changes is a line of text.
    runCharts(id) {
      const chart = this.trainCharts[id];
      if (!chart) return [];
      const { points, spacing, first, last, bad } = chart;
      const same = { spacing, first, last };
      return [
        { name: "loss", scale: "log", points, bad, ...same },
        { name: "l1", scale: "log", points: metricPoints(points, "l1"), bad: 0, ...same },
        { name: "lr", scale: "linear", points: metricPoints(points, "lr"), bad: 0, ...same },
      ].filter((c) => lossDrawable(c.points, first, last).length &&
        !(c.name === "lr" && c.points.every((p) => p.loss === c.points[0].loss)));
    },
    chartNotes(id) {
      const chart = this.trainCharts[id];
      if (!chart) return [];
      const rates = metricPoints(chart.points, "lr").map((p) => p.loss);
      return [
        metricPoints(chart.points, "l1").length ? "" : T.notPrinted(T.chartTitles.l1),
        !rates.length ? T.notPrinted(T.chartTitles.lr) : rates.every((v) => v === rates[0]) ? T.lrConstant(rates[0]) : "",
      ].filter(Boolean);
    },
    trainingNote(r, active) {
      const running = r.state === "running";
      return [
        r.parent_model ? T.modelOrigins[r.start](r.base_step) : "",
        Number.isFinite(r.elapsed_s) ? T.trainElapsed(roughTime(r.elapsed_s), active) : "",
        running && Number.isFinite(r.left_s) ? T.trainLeft(roughTime(r.left_s)) : "",
        r.imported ? T.trainElsewhere : r.cost ? T.trainSpent(r.cost, r.max_usd) : T.trainCost(r.max_usd),
        Number.isFinite(r.loss) ? T.trainLoss(r.loss) : "",
        active && r.checked_at ? T.trainChecked(recentTime(r.checked_at)) : "",
      ].filter(Boolean).join(" \u00b7 ");
    },
    activeTrainings() { return this.training.filter((r) => TRAINING_ACTIVE.includes(r.state)).length; },
    trainingRows() {
      return this.training.map((r) => {
        const active = TRAINING_ACTIVE.includes(r.state);
        const missing = r.state === "done" && r.output_state === "missing";
        const bad = r.state === "failed" || r.state === "submission_unknown" || missing || Boolean(r.loss_broken);
        return {
          id: r.id,
          href: `#/training/run/${r.id}`,
          dataset: r.dataset,
          state: T.trainStates[r.state] || r.state,
          bad,
          tone: bad ? "bad" : r.late ? "warn" : r.state === "running" ? "busy" : r.output_state === "verified" ? "ok" : "",
          active,
          canCancel: active && !["submitting", "submission_unknown"].includes(r.state),
          late: Boolean(r.late),
          progress: trainingProgress(r),
          note: this.trainingNote(r, active),
          noLoss: r.loss_step ? "" : active ? T.lossNone : T.lossNever,
          problem: [r.loss_broken ? T.trainBroken(r.loss_step) : "", r.late ? T.trainLate(r.minutes) : "",
            r.id === this.runId && this.trainChartErrors[r.id] ? T.lossFailed : "", r.message || "",
            r.check_error ? T.trainCheckFailed(r.check_error) : ""].filter(Boolean).join(" \u00b7 "),
          saved: r.checkpoint_step && ["failed", "cancelled"].includes(r.state) ? T.trainSaved(r.checkpoint_step) : "",
          url: r.url || "",
          model: r.output_state === "verified" ? r.output : "",
          modelUrl: r.output_url,
          modelPage: this.isModel(r) ? `#/training/model/${r.id}` : "",
          date: shortDate(r.created_at),
          facts: this.runFacts(r),
        };
      });
    },
    selectedRun() { return this.runId ? this.trainingRows().find((r) => r.id === this.runId) || null : null; },
    runFacts(r) {
      return [
        [T.trainData, r.dataset_repo, true],
        [T.revisionLabel, (r.revision || "").slice(0, 7), true],
        [T.modelOrigin, r.parent_model ? `${T.modelOrigins[r.start](r.base_step)}: ${r.parent_model}` : T.modelScratch],
        [T.trainSteps, r.steps, true],
        [T.trainBatch, r.batch_size, true],
        [T.trainGpu, r.flavor, true],
        [T.trainMinutes, r.minutes, true],
        [T.trainOutput, r.output, true],
        [T.trainAccount, r.account],
        [T.trainStarted, shortDate(r.created_at), true],
      ].map(([label, value, mono]) => ({ label, value: String(value || T.none), mono: Boolean(mono) }));
    },
    async toggleTrainingLog(id) {
      delete this.trainErrors[id];
      if (this.trainLog?.id === id) {
        this.trainLog = null;
        return;
      }
      this.trainLog = { id, text: "" };
      try {
        const r = await panelFetch(`${TRAINING_URL}/${encodeURIComponent(id)}/log`);
        if (!r.ok) throw new Error(await refusalReason(r));
        const text = (await r.json()).log || T.jobNoOutput;
        if (this.trainLog?.id === id) this.trainLog = { id, text };
      } catch (e) {
        if (this.trainLog?.id === id) this.trainErrors[id] = T.jobLogFailed(e.message);
      }
    },
    lostControl() {
      this.trainReview = null;
      this.trainCancelAsk = null;
    },
    askCancelTraining(id) { this.trainCancelAsk = id; },
    async cancelTraining(id) {
      this.trainCancelAsk = null;
      delete this.trainErrors[id];
      try {
        const r = await this.postTraining(`${encodeURIComponent(id)}/cancel`);
        if (!r.ok) this.trainErrors[id] = T.jobCancelRefused(await refusalReason(r));
      } catch (e) {
        this.trainErrors[id] = T.jobCancelRefused(T.netError);
      }
      await this.loadTraining();
    },
};
