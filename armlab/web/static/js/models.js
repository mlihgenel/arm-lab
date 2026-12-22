"use strict";
// The Models page: what the trainings left behind, and a new training that starts from it.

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
          parentHref: parent ? `#/models/${parent.id}` : "",
          imported: Boolean(r.imported),
          date: shortDate(r.created_at),
        };
      });
    },
    selectedModel() {
      return this.modelId ? this.modelRows().find((m) => m.id === this.modelId) || null : null;
    },
    openModel(id, opener = null) {
      if (opener && this.modelId !== id) this.drawerOpener = opener;
      location.hash = `#/models/${id}`;
    },
    closeModel() { location.hash = "#/models"; },
    // What Hugging Face holds of it now: the list may be older.
    async loadModel() {
      const id = this.modelId, mine = ++this.modelLoads;
      this.modelInfo = null;
      if (!id) return;
      let info;
      try {
        const r = await panelFetch(`${TRAINING_URL}/${encodeURIComponent(id)}/model`);
        info = r.ok ? (await r.json()).model : { error: await refusalReason(r) };
      } catch (e) {
        info = { error: T.netError };
      }
      if (mine === this.modelLoads) this.modelInfo = { ...info, id };
    },
    modelNow(m) { return m && this.modelInfo?.id === m.id && !this.modelInfo.error ? this.modelInfo : null; },
    canResume(m) { return Boolean(this.modelNow(m)?.checkpoint_step); },
    canFinetune(m) { return Boolean(m?.finished && this.modelNow(m)?.finished); },
    modelProblem(m) {
      if (this.modelInfo?.id !== m.id) return "";
      if (this.modelInfo.error) return T.modelUnavailable(this.modelInfo.error);
      return this.modelInfo.checkpoint_step ? "" : T.modelNoCheckpoint;
    },
    trainableDatasets() { return this.datasetRows().filter((d) => d.revision); },
    async prepareModelTraining(m, kind) {
      const done = this.modelNow(m)?.checkpoint_step || 0;
      await this.openTrainForm(`model:${m.id}`, (defaults) => (kind === "resume"
        ? { kind, parent: m.id, done, batch_size: m.batch,
          steps: Math.min(500000, m.total > done ? m.total : done + defaults.steps) }
        : { kind, parent: m.id, dataset_id: "" }));
    },
};
