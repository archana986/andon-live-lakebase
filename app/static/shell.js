/* Shared page shell for Andon Live: header, status bar, clock, environment pill, projector mode.
   Both pages load this first. It also exposes small helpers on window.Andon (icons, escaping, plant time).
   Colors live in style.css tokens, never here. */
(function () {
  "use strict";

  const ICONS = "/static/icons.svg";
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (name, extra) => `<svg class="icon${extra ? " " + extra : ""}" aria-hidden="true"><use href="${ICONS}#i-${name}"/></svg>`;

  const REASON_ICON = { "MECH-JAM": "chain", "MAT-WRONG": "swap", "SAFE-STOP": "shield", "CHANGEOVER": "swap" };
  const CATEGORY_ICON = { Mechanical: "bot", Material: "pkg", Quality: "search", Operator: "user", Other: "dots" };
  const reasonIcon = (code, category) => REASON_ICON[code] || CATEGORY_ICON[category] || "dots";

  // "001_init" shows as 001 (the full name is the tooltip); "17.12 (4d8000a)" shows as 17.12.
  const shortVersion = v => (String(v ?? "").match(/^\d+/) || [v])[0];
  const shortPostgres = v => String(v ?? "").split(" ")[0];
  const envLabel = branch => branch === "dev" ? "Dev" : `Dev \u00b7 ${branch}`;

  const state = { status: null, okAt: null, ok: null, timezone: "America/Chicago" };

  function plantTime(value, seconds) {
    if (!value) return "";
    const opts = { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: state.timezone };
    if (seconds) opts.second = "2-digit";
    return new Intl.DateTimeFormat("en-GB", opts).format(new Date(value));
  }

  function targetMinutes() { return (state.status && state.status.target_minutes) || 15; }

  // A feature that was migrated recently wears a NEW badge for a while (default 24 h after the latest schema change).
  function newBadge() {
    const s = state.status;
    if (!s || s.schema_age_minutes == null || s.schema_age_minutes >= s.new_badge_minutes) return "";
    return '<span class="new">NEW</span>';
  }

  const page = document.body.dataset.page || "";
  const header = `
    <header class="top">
      <div class="brand">
        <div class="beacon">${icon("beacon")}</div>
        <div><b>Andon Live</b><span id="plant">Plant 1</span></div>
      </div>
      <nav class="nav" aria-label="Pages">
        <a href="/" ${page === "operator" ? 'class="on" aria-current="page"' : ""}>Operator</a>
        <a href="/board" ${page === "board" ? 'class="on" aria-current="page"' : ""}>Board</a>
        <a href="/branches" ${page === "branches" ? 'class="on" aria-current="page"' : ""}>Branches</a>
      </nav>
      <div class="spacer"></div>
      <span class="live off" id="live" role="status"><span class="dot"></span><span id="fresh">Connecting</span></span>
      <span class="clock" id="clock" aria-label="Plant time">--:--</span>
      <button class="tool" id="projector" type="button" aria-pressed="false">${icon("monitor")}Projector</button>
      <span id="env" class="env prod">${icon("shield")}<span id="envText">Production</span></span>
    </header>`;
  const footer = `
    <footer class="statusbar">
      <span>Lakebase branch <b id="sbBranch">...</b></span>
      <span>Schema <span class="schema" id="schema">...</span></span>
      <span>Postgres <b id="sbPg">...</b></span>
      <span>Signed in with <b id="sbAuth">OAuth</b> &middot; no stored passwords</span>
      <span class="right" id="sbRight"></span>
    </footer>`;
  document.body.insertAdjacentHTML("afterbegin", header);
  document.body.insertAdjacentHTML("beforeend", footer);

  const $ = id => document.getElementById(id);

  function applyStatus(s) {
    const prevVersion = state.status && state.status.schema_version;
    state.status = s;
    state.timezone = s.timezone || state.timezone;
    const prod = s.branch === "production";
    document.body.classList.toggle("nonprod", !prod);
    document.body.dataset.watermark = prod ? "" : envLabel(s.branch).toUpperCase();
    $("env").className = "env " + (prod ? "prod" : "dev");
    $("env").innerHTML = icon(prod ? "shield" : "code") + `<span id="envText">${prod ? "Production" : esc(envLabel(s.branch))}</span>`;
    $("plant").textContent = `${s.plant} \u00b7 Shift ${s.shift}`;
    $("sbBranch").textContent = s.branch;
    $("sbPg").textContent = shortPostgres(s.postgres_version) || "unknown";
    $("sbPg").title = s.postgres_version || "";
    $("sbAuth").textContent = s.auth || "OAuth";
    const chip = $("schema");
    chip.textContent = s.schema_version ? shortVersion(s.schema_version) : "unknown";
    chip.title = s.schema_version ? `Latest row in andon.schema_migrations: ${s.schema_version}` : "andon.schema_migrations is not readable yet";
    if (prevVersion && s.schema_version && prevVersion !== s.schema_version) {
      chip.classList.remove("bump");
      void chip.offsetWidth; // restart the animation
      chip.classList.add("bump");
    }
    document.dispatchEvent(new CustomEvent("andon:status", { detail: s }));
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/api/status");
      if (!res.ok) throw new Error(res.status);
      applyStatus(await res.json());
    } catch (e) {
      if (!state.status) { // fall back to the branch alone so the page still says where it is running
        try {
          const info = await (await fetch("/api/info")).json();
          applyStatus({ branch: info.branch, plant: "Plant 1", shift: "?", timezone: state.timezone, auth: "OAuth" });
        } catch (_) { /* the page shows Offline through markFresh */ }
      }
    }
  }

  function markFresh(ok) {
    state.ok = ok;
    if (ok) state.okAt = Date.now();
    paintFresh();
  }
  function paintFresh() {
    const live = $("live");
    live.classList.toggle("off", state.ok !== true);
    if (state.ok === true) {
      if (page === "board") {
        const secs = Math.max(0, Math.round((Date.now() - state.okAt) / 1000));
        $("fresh").textContent = `Live \u00b7 updated ${secs}s ago`;
      } else {
        $("fresh").textContent = "Live";
      }
    } else {
      $("fresh").textContent = state.ok === false ? "Offline \u00b7 retrying" : "Connecting";
    }
  }

  function tick() {
    $("clock").textContent = plantTime(Date.now());
    paintFresh();
  }

  function setProjector(on) {
    document.body.classList.toggle("projector", on);
    $("projector").setAttribute("aria-pressed", String(on));
    try { localStorage.setItem("andon.projector", on ? "1" : "0"); } catch (_) { /* private mode: fine */ }
  }
  $("projector").addEventListener("click", () => setProjector(!document.body.classList.contains("projector")));
  try { setProjector(localStorage.getItem("andon.projector") === "1"); } catch (_) { /* ignore */ }

  const ready = refreshStatus();
  setInterval(refreshStatus, 10000);
  setInterval(tick, 1000);
  tick();

  window.Andon = { esc, icon, reasonIcon, plantTime, targetMinutes, newBadge, markFresh, ready, state, setRight: text => { $("sbRight").innerHTML = text; } };
})();
