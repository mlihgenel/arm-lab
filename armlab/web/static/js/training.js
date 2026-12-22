"use strict";
// Training on Hugging Face Jobs: the form in the dataset drawer and the list on the Jobs page.

const TRAINING_URL = "/api/training";
const TRAINING_POLL_MS = 30000;
const TRAINING_ACTIVE = ["submitting", "submission_unknown", "scheduling", "running"];

const trainingMixin = {
    async postTraining(path, body) {
      return panelFetch(`${TRAINING_URL}/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
    },
    async prepareTraining({ name, id }) {
      if (this.trainBusy) return;
      this.trainReview = null;
      this.trainForm = null;
      this.setDatasetError(id, "train", "");
      this.trainBusy = true;
      try {
        const r = await panelFetch(`${TRAINING_URL}/hardware`);
        if (!r.ok) throw new Error(await refusalReason(r));
        const { hardware, max_job_usd, defaults } = await r.json();
        if (this.selectedDataset()?.id === id) this.trainForm = { name, id, hardware, max_job_usd, ...defaults };
      } catch (e) {
        this.setDatasetError(id, "train", T.trainUnavailable(e.message));
      } finally {
        this.trainBusy = false;
      }
    },
    trainingRequest(form) {
      return {
        dataset: form.name,
        dataset_id: form.id,
        options: {
          steps: Number(form.steps),
          batch_size: Number(form.batch_size),
          flavor: form.flavor,
          minutes: Number(form.minutes),
        },
      };
    },
    // What was reviewed no longer matches the form.
    trainingEdited() {
      this.trainReview = null;
      if (this.trainForm) this.setDatasetError(this.trainForm.id, "train", "");
    },
    async reviewTraining() {
      const form = this.trainForm;
      if (this.trainBusy || !form || form.id !== this.selectedDataset()?.id) return;
      this.trainReview = null;
      this.trainBusy = true;
      this.setDatasetError(form.id, "train", "");
      const request = this.trainingRequest(form);
      try {
        const r = await this.postTraining("preview", request);
        if (!r.ok) throw new Error(await refusalReason(r));
        const { plan } = await r.json();
        if (this.operator && this.selectedDataset()?.id === form.id && this.trainForm === form) this.trainReview = { request, plan };
      } catch (e) {
        this.setDatasetError(form.id, "train", T.jobRefused(e.message));
      } finally {
        this.trainBusy = false;
      }
    },
    async approveTraining() {
      const review = this.trainReview;
      const id = review?.request.dataset_id;
      if (!this.operator || this.trainBusy || !review || id !== this.selectedDataset()?.id) return;
      this.trainReview = null;
      this.trainBusy = true;
      let again = false;
      try {
        const r = await this.postTraining("start", { ...review.request, approval: review.plan.approval });
        if (r.ok) {
          this.trainForm = null;
          if (this.selectedDataset()?.id === id) location.hash = "#/jobs";
          return;
        }
        const { why, review: changed } = await refusal(r);
        again = changed;
        this.setDatasetError(id, "train", r.status === 500 ? why : T.jobRefused(why)); // 500: it may be running
      } catch (e) {
        // the request may have arrived: the list tells, a second start would cost again
        this.setDatasetError(id, "train", T.trainNoAnswer);
      } finally {
        this.trainBusy = false;
      }
      if (again) {
        await this.reviewTraining();
        if (this.trainReview) this.setDatasetError(id, "train", T.trainReviewAgain);
      }
    },
    async loadTraining() {
      clearTimeout(this.trainTimer);
      const mine = ++this.trainLoop;
      const take = async (r) => {
        if (!r.ok) throw new Error(String(r.status));
        const { runs } = await r.json();
        if (mine !== this.trainLoop) return;
        this.training = runs || [];
        const asked = this.training.find((run) => run.id === this.trainCancelAsk);
        if (asked && !TRAINING_ACTIVE.includes(asked.state)) this.trainCancelAsk = null; // it ended meanwhile
      };
      try {
        await take(await panelFetch(TRAINING_URL));
        const open = this.training.some((r) => r.open);
        if (mine === this.trainLoop && this.page === "jobs" && this.operator && open) await take(await this.postTraining("refresh"));
        if (mine !== this.trainLoop) return;
        this.trainingError = false;
        await this.loadCharts();
      } catch (e) {
        if (mine === this.trainLoop) this.trainingError = true;
      }
      if (mine !== this.trainLoop) return;
      clearTimeout(this.trainTimer);
      if (this.page === "jobs") this.trainTimer = setTimeout(() => this.loadTraining(), TRAINING_POLL_MS);
    },
    chartOpen(r) { return Boolean(this.trainChartOpen[r.id]); },
    async toggleTrainingChart(id) {
      const run = this.training.find((r) => r.id === id);
      if (!run) return;
      this.trainChartOpen[id] = !this.chartOpen(run);
      await this.loadCharts();
    },
    // The losses of the shown charts, where there are newer ones than those already here.
    async loadCharts() {
      const mine = ++this.trainChartLoop;
      for (const r of this.training) {
        if (r.state === "running") this.trainChartOpen[r.id] ??= true;
        const news = [r.loss_step, r.read_to, r.history_open].join(); // an older hole may be filled too
        if (!this.chartOpen(r) || !r.loss_step || this.trainCharts[r.id]?.news === news) continue;
        try {
          const answer = await panelFetch(`${TRAINING_URL}/${encodeURIComponent(r.id)}/metrics`);
          if (!answer.ok) throw new Error(String(answer.status));
          const { points, spacing, first, steps, bad } = await answer.json();
          if (mine !== this.trainChartLoop) return;
          if (!points.length) throw new Error("printed, but it could not be kept");
          this.trainCharts[r.id] = { news, points, spacing, first, last: steps, bad };
          delete this.trainChartErrors[r.id];
        } catch (e) {
          if (mine !== this.trainChartLoop) return;
          this.trainChartErrors[r.id] = true;
        }
      }
    },
    trainingChart(r) {
      const chart = this.chartOpen(r) ? this.trainCharts[r.id] : null;
      if (!chart || !lossDrawable(chart.points, chart.first, chart.last).length) return null;
      const { points, spacing, first, last, bad } = chart;
      return { id: r.id, points, spacing, first, last, bad };
    },
    trainingNote(r, active) {
      const running = r.state === "running";
      return [
        r.step ? T.trainStep(r.step, r.steps) : "",
        Number.isFinite(r.elapsed_s) ? T.trainElapsed(roughTime(r.elapsed_s), active) : "",
        running && Number.isFinite(r.left_s) ? T.trainLeft(roughTime(r.left_s)) : "",
        r.cost ? T.trainSpent(r.cost, r.max_usd) : T.trainCost(r.max_usd),
        r.checked_at ? T.trainChecked(r.checked_at.replace("T", " ")) : "",
      ].filter(Boolean).join(" \u00b7 ");
    },
    trainingRows() {
      return this.training.map((r) => {
        const active = TRAINING_ACTIVE.includes(r.state);
        const waiting = r.state === "done" && r.output_state === "pending";
        const missing = r.state === "done" && r.output_state === "missing";
        return {
          id: r.id,
          dataset: r.dataset,
          state: T.trainStates[r.state] || r.state,
          bad: r.state === "failed" || r.state === "submission_unknown" || missing || Boolean(r.loss_broken),
          active,
          canCancel: active && !["submitting", "submission_unknown"].includes(r.state),
          late: Boolean(r.late),
          note: this.trainingNote(r, active),
          chart: this.trainingChart(r),
          chartOpen: this.chartOpen(r),
          noLoss: this.chartOpen(r) && !r.loss_step ? (active ? T.lossNone : T.lossNever) : "",
          problem: [r.loss_broken ? T.trainBroken(r.loss_step) : "", r.late ? T.trainLate(r.minutes) : "",
            this.chartOpen(r) && this.trainChartErrors[r.id] ? T.lossFailed : "",
            r.state === "submission_unknown" ? T.trainUnknown : "", r.message || "",
            r.check_error ? T.trainCheckFailed(r.check_error) : "", missing ? T.trainNoModel : "",
            waiting ? T.trainModelPending : ""].filter(Boolean).join(" · "),
          url: r.url || "",
          model: r.output_state === "verified" ? r.output : "",
          modelUrl: r.output_url,
          date: shortDate(r.created_at),
        };
      });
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
