"use strict";
// The models of the Training page: what the trainings left behind, to start a new one from.

const modelsMixin = {
    // A finished model, or a training that was cut off and can go on from its checkpoint.
    isModel(r) {
      return r.output_state === "verified" || Boolean(r.checkpoint_step && !TRAINING_ACTIVE.includes(r.state));
    },
    modelRows() {
      return this.training.filter((r) => this.isModel(r)).map((r) => {
        const finished = r.output_state === "verified";
        const parent = r.parent_model ? this.training.find((t) => t.output === r.parent_model && this.isModel(t)) : null;
        return {
          id: r.id,
          href: `#/training/model/${r.id}`,
          run: `#/training/run/${r.id}`,
          name: r.output,
          url: r.output_url,
          finished,
          state: finished ? T.modelFinished : T.modelCut(r.checkpoint_step),
          steps: String(finished ? r.steps : r.checkpoint_step),
          total: r.steps,
          batch: r.batch_size,
          loss: Number.isFinite(r.loss) ? String(r.loss) : T.none,
          data: r.dataset_repo,
          dataRevision: r.revision,
          revision: r.output_revision || "",
          origin: r.parent_model ? T.modelOrigins[r.start](r.base_step) : T.modelScratch,
          parent: r.parent_model || "",
          parentHref: parent ? `#/training/model/${parent.id}` : "",
          imported: Boolean(r.imported),
          date: shortDate(r.created_at),
        };
      });
    },
    selectedModel() {
      return this.modelId ? this.modelRows().find((m) => m.id === this.modelId) || null : null;
    },
    // What Hugging Face holds of it now: the list may be older.
    async loadModel() {
      const id = this.modelId, mine = ++this.modelLoads;
      this.modelInfo = null;
      if (!id) return;
      this.loadRun(); // how its tries on the arm went
      let info;
      try {
        const r = await panelFetch(`${TRAINING_URL}/${encodeURIComponent(id)}/model`);
        info = r.ok ? (await r.json()).model : { error: await refusalReason(r) };
      } catch (e) {
        info = { error: T.netError };
      }
      if (mine !== this.modelLoads) return;
      this.modelInfo = { ...info, id };
      this.openTrainForm(); // one that goes on from it was waiting
    },
    modelNow(m) { return m && this.modelInfo?.id === m.id && !this.modelInfo.error ? this.modelInfo : null; },
    canResume(m) { return Boolean(this.modelNow(m)?.checkpoint_step); },
    canFinetune(m) { return Boolean(m?.finished && this.modelNow(m)?.finished); },
    // Why a training cannot start from it now; "" when it can.
    modelWhy(m, kind) {
      if (!this.operator) return T.viewOnlyWhy;
      return this.modelLacks(m, kind);
    },
    modelLacks(m, kind) {
      if (kind === "resume" ? this.canResume(m) : this.canFinetune(m)) return "";
      if (this.modelInfo?.id !== m.id) return T.modelChecking;
      if (this.modelInfo.error) return T.modelUnavailable(this.modelInfo.error);
      return kind === "resume" ? T.modelNoCheckpoint : T.modelNotFinished;
    },
    trainableDatasets() { return this.datasetRows().filter((d) => d.revision); },
};
