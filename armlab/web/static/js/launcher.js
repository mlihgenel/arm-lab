"use strict";
// The device list of `armlab open`. Only ids from the list go to the launcher; every text is
// set with textContent.
(() => {
  const PROOF = "armlab.launcher.proof";
  const TIMEOUT_MS = 300000; // longer than the slowest start: the launcher answers first and says why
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
  const ABOUT = {
    setup: "Four steps: ports, cameras, calibration, save.",
    demo: "Simulated arms. Try every page without hardware.",
  };
  let list = { choices: [] }; // the last answer: an error never takes the list away
  let opening = "", failed = "";

  function make(tag, className, text) {
    const e = document.createElement(tag);
    e.className = className;
    e.textContent = text || "";
    return e;
  }

  // The words of a button: what it does now, or that it can be tried again.
  function word(id, action) {
    return id === opening ? "Opening\u2026" : id === failed ? "Try again" : action;
  }

  function row(choice, current) {
    const item = make("li", "");
    const text = make("div", "");
    const name = make("div", "launcher-name");
    name.append(make("b", "", choice.label));
    if (current && current.alive && current.id === choice.id) name.append(make("span", "tag ok", "Open now"));
    if (choice.id === list.last) name.append(make("span", "tag", "Last used"));
    text.append(name);
    const about = ABOUT[choice.kind] || (choice.kind === "remote" ? [choice.detail, choice.source].filter(Boolean).join(" \u00b7 ") : "");
    if (about) text.append(make("small", "", about));
    const button = make("button", "btn", word(choice.id, choice.kind === "setup" ? "Set up" : "Open"));
    button.type = "button";
    button.setAttribute("aria-label", `${button.textContent}: ${choice.label}`);
    button.dataset.id = choice.id;
    button.disabled = busy;
    button.addEventListener("click", () => open(choice.id));
    item.append(make("span", `launcher-icon ${choice.kind}`), text, button);
    return item;
  }

  function render(data) {
    list = data;
    const current = data.current;
    for (const name of ["local", "remote", "demo"]) {
      $(`${name}-list`).replaceChildren(...data.choices.filter((c) => (GROUPS[c.kind] || "local") === name).map((c) => row(c, current)));
    }
    // Nothing set up yet: say what to do instead of showing a list with one row.
    const setup = data.choices.find((c) => c.kind === "setup");
    const first = Boolean(setup) && !data.choices.some((c) => c.kind === "local");
    $("first").hidden = !first;
    $("local-box").hidden = first;
    $("title").textContent = first ? "Set up your arms" : "Choose a device";
    if (first) $("start-setup").textContent = word(setup.id, "Start setup");
    $("remote-empty").hidden = data.choices.some((c) => c.kind === "remote");
    const tunnel = current && current.kind === "remote";
    $("current-box").hidden = !tunnel;
    if (tunnel) $("current-label").textContent = current.label + (current.alive ? "" : " (closed)");
    return data;
  }

  const refresh = async () => render(await call("/api/choices"));

  // The panel replaces this page in the same tab. Change device in the panel comes back here.
  async function open(id, auto = false) {
    const choice = list.choices.find((c) => c.id === id);
    if (busy || !choice) return;
    notice("");
    opening = id;
    failed = "";
    setBusy(true);
    render(list);
    $("progress").textContent = `Opening ${choice.kind === "setup" ? "setup" : choice.label}.${choice.kind === "remote" ? " A remote device can take a minute." : " The first time can take a minute."}`;
    try {
      const result = await call("/api/open", { id, auto });
      location.assign(result.url);
      return; // stay busy until the panel has replaced this page
    } catch (e) {
      opening = "";
      failed = id;
      notice(e.message);
      await refresh().catch(() => render(list));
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

  $("start-setup").addEventListener("click", () => open(list.choices.find((c) => c.kind === "setup")?.id));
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
    opening = "";
    $("progress").textContent = "";
    setBusy(false);
    refresh().catch((e) => notice(e.message));
  });

  pair().then(refresh).then((data) => {
    $("title").focus();
    if (data.auto) open(data.auto, true);
  }).catch((e) => notice(e.message));
})();
