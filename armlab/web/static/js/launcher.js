"use strict";
// The device list of `armlab open`. Only ids from the list go to the launcher; every text is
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

  const GROUPS = { local: "local", setup: "local", remote: "remote", demo: "demo" };

  function render(data) {
    for (const name of ["local", "remote", "demo"]) $(`${name}-list`).replaceChildren();
    const current = data.current;
    for (const choice of data.choices) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn wide";
      const isOpen = current && current.alive && current.id === choice.id;
      button.textContent = isOpen ? `${choice.label} · open now` : choice.label;
      button.dataset.id = choice.id;
      button.disabled = busy;
      button.addEventListener("click", () => open(choice.id, button));
      item.append(button);
      const extra = choice.kind === "remote" ? [choice.detail, choice.source].filter(Boolean).join(" · ") : "";
      if (extra) {
        const small = document.createElement("small");
        small.className = "hint";
        small.textContent = extra;
        item.append(small);
      }
      $(`${GROUPS[choice.kind] || "local"}-list`).append(item);
    }
    $("remote-empty").hidden = data.choices.some((c) => c.kind === "remote");
    const tunnel = current && current.kind === "remote";
    $("current-box").hidden = !tunnel;
    if (tunnel) $("current-label").textContent = current.label + (current.alive ? "" : " (closed)");
    return data;
  }

  const refresh = async () => render(await call("/api/choices"));

  // The panel replaces this page in the same tab. Change device in the panel comes back here.
  async function open(id, opener, auto = false) {
    if (busy) return;
    notice("");
    setBusy(true);
    const label = opener.textContent;
    opener.textContent = `${label} · opening…`;
    $("progress").textContent = `${label}: opening. A remote device can take a minute.`;
    try {
      const result = await call("/api/open", { id, auto });
      location.assign(result.url);
      return; // stay busy until the panel has replaced this page
    } catch (e) {
      notice(e.message);
      opener.textContent = label;
      await refresh().catch(() => {});
    }
    $("progress").textContent = "";
    setBusy(false);
    $("title").focus();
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
    $("dialog").replaceChildren(Object.assign(document.createElement("p"),
      { textContent: "The launcher stopped. Agents that were running keep running." }));
  }));

  // A new link opened in this tab changes only the fragment, which does not load the page again.
  addEventListener("hashchange", () => { if (location.hash.startsWith("#pair=")) location.reload(); });

  // Back from the panel can restore this page as it was left: busy, with a used link.
  addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    $("progress").textContent = "";
    setBusy(false);
    refresh().catch((e) => notice(e.message));
  });

  pair().then(refresh).then((data) => {
    $("title").focus();
    if (!data.auto) return;
    const button = [...document.querySelectorAll("#dialog li button")].find((b) => b.dataset.id === data.auto);
    if (button) open(data.auto, button, true);
  }).catch((e) => notice(e.message));
})();
