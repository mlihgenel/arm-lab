"use strict";
// Start page of `armlab open --web`. Only ids from the list go to the launcher; every text is
// set with textContent.
(() => {
  const PROOF = "armlab.launcher.proof";
  const TIMEOUT_MS = 120000; // starting a remote agent over SSH can take a while
  let tab = "";
  let busy = false;
  const $ = (id) => document.getElementById(id);

  function notice(text) {
    $("notice").textContent = text || "";
    $("notice").hidden = !text;
  }

  async function call(path, body) {
    const options = { method: body === undefined ? "GET" : "POST", headers: { "X-Armlab-Tab": tab },
      signal: AbortSignal.timeout(TIMEOUT_MS) };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    let data = {};
    try { data = await response.json(); } catch (e) { /* empty answer */ }
    if (!response.ok) throw new Error(data.error || `request failed (${response.status})`);
    return data;
  }

  async function pair() {
    const ticket = location.hash.startsWith("#pair=") ? location.hash.slice(6) : null;
    if (ticket !== null) history.replaceState(null, "", location.pathname);
    let proof = "";
    try { proof = sessionStorage.getItem(PROOF) || ""; } catch (e) { /* storage unavailable */ }
    const response = await fetch("/api/session", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Armlab-Browser": proof },
      body: JSON.stringify({ ticket }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || typeof data.tab !== "string") throw new Error(data.error || "pairing failed");
    tab = data.tab;
    try { sessionStorage.setItem(PROOF, data.proof); } catch (e) { /* this page still works */ }
  }

  function setBusy(on) {
    busy = on;
    for (const button of document.querySelectorAll("button")) button.disabled = on;
  }

  function render(data, link) {
    const list = $("choices");
    list.replaceChildren();
    for (const choice of data.choices) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn wide";
      button.textContent = choice.label;
      button.disabled = busy;
      button.addEventListener("click", () => open(choice.id, button));
      item.append(button);
      const extra = [choice.detail, choice.source].filter(Boolean).join(" · ");
      if (extra) {
        const small = document.createElement("small");
        small.className = "hint";
        small.textContent = extra;
        item.append(small);
      }
      list.append(item);
    }
    const current = data.current;
    $("current-box").hidden = !current;
    if (current) {
      $("current-label").textContent = current.label;
      $("current-state").textContent = current.alive ? "" : "· closed";
    }
    $("panel-link-row").hidden = !link;
    if (link) $("panel-link").href = link;
  }

  async function refresh(link) {
    render(await call("/api/choices"), link);
  }

  async function open(id, opener) {
    if (busy) return;
    notice("");
    setBusy(true);
    opener.textContent += " · opening…";
    try {
      const result = await call("/api/open", { id });
      await refresh(result.url);
      $("panel-link").focus();
    } catch (e) {
      notice(e.message);
      await refresh().catch(() => {});
    } finally {
      setBusy(false);
      if (!document.activeElement || document.activeElement === document.body) $("title").focus();
    }
  }

  async function simple(path, done) {
    notice("");
    setBusy(true);
    try {
      await call(path, {});
      if (done) done(); else await refresh();
    } catch (e) { notice(e.message); } finally { setBusy(false); }
  }

  $("reload-btn").addEventListener("click", () => refresh().catch((e) => notice(e.message)));
  $("close-btn").addEventListener("click", () => simple("/api/close"));
  $("exit-btn").addEventListener("click", () => simple("/api/exit", () => {
    document.querySelector("main").replaceChildren(Object.assign(document.createElement("p"),
      { textContent: "The launcher stopped. Agents that were running keep running." }));
  }));

  pair().then(() => refresh()).catch((e) => notice(`${e.message} Start it again with armlab open --web.`));
})();
