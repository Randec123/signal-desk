/* Signal Desk — paper-trade viewer for Options Signal Scout and Stock Signal Scout. */
(() => {
  const TABS = [
    { id: "overview", label: "Overview" },
    { id: "options", label: "Options" },
    { id: "stocks", label: "Stocks" },
    { id: "mag7", label: "Mag 7" },
    { id: "pillars", label: "5 Pillars", short: "Pillars" },
    { id: "lowfloat", label: "Low Float", short: "Float" },
    { id: "carryover", label: "Carry-Over", short: "Carry" },
    { id: "results", label: "Results", short: "Results" },
    { id: "flow", label: "Options Flow", short: "Opt Flow" },
    { id: "checklist", label: "Checklist", short: "Checklist" },
  ];
  const SNAPSHOT_MS = 5 * 60 * 1000;

  const CANDLE_UP = "#26c6da";
  const CANDLE_DOWN = "#e8eef5";

  const state = {
    data: null,
    charts: {},
    tab: "overview",
    selectedId: null,
    filters: {
      options: emptyFilters(),
      stocks: emptyFilters(),
    },
    sort: {
      options: { key: "alert_time_et", dir: "desc" },
      stocks: { key: "alert_time_et", dir: "desc" },
      lowfloat: { key: "changePct", dir: "desc" },
      resBot: { key: "n", dir: "desc" },
      resSetup: { key: "n", dir: "desc" },
      resAlerts: { key: "alertTimeET", dir: "desc" },
    },
    mag7: null,
    mag7Err: null,
    fivePillars: null,
    fivePillarsErr: null,
    lowFloat: null,
    lowFloatErr: null,
    outcomes: null,
    outcomesErr: null,
    outcomesLoadedAt: 0,
    checklist: null,
    checklistErr: null,
    checklistUi: { filter: "all", query: "" },
    carryOverFilter: { pillars: "all", lowfloat: "all", carryover: "all" },
    results: { bot: "", setupBot: "", ticker: "", showAll: false },
  };

  function emptyFilters() {
    return { ticker: "", status: "", side: "", rating: "", firstHit: "", from: "", to: "" };
  }

  const workspace = () => document.getElementById("workspace");
  const statusBar = () => document.getElementById("status-bar");
  const drawer = () => document.getElementById("drawer");

  function $(sel, root = document) {
    return root.querySelector(sel);
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isBlank(value) {
    return value === null || value === undefined || value === "";
  }

  function dash(value) {
    return isBlank(value) ? "—" : String(value);
  }

  // Missing values: null, undefined, or blank strings are "no value" (Number(null) is 0, which is wrong here).
  function toNum(value) {
    if (value === null || value === undefined) return NaN;
    if (typeof value === "string" && value.trim() === "") return NaN;
    if (typeof value === "boolean") return NaN;
    const n = Number(value);
    return Number.isFinite(n) ? n : NaN;
  }

  // A chart price level: must be a real positive number. Missing, blank, or 0 means "no level".
  function toPrice(value) {
    const n = toNum(value);
    return n > 0 ? n : NaN;
  }

  function formatNumber(value, digits = 2) {
    if (!Number.isFinite(toNum(value))) return "—";
    return toNum(value).toLocaleString("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function formatUsd(value) {
    if (!Number.isFinite(toNum(value))) return "—";
    const n = toNum(value);
    const sign = n < 0 ? "-" : n > 0 ? "+" : "";
    return `${sign}$${formatNumber(Math.abs(n), 2)}`;
  }

  function formatSigned(value, digits = 2, suffix = "") {
    if (!Number.isFinite(toNum(value))) return "—";
    const n = toNum(value);
    const sign = n < 0 ? "-" : n > 0 ? "+" : "";
    return `${sign}${formatNumber(Math.abs(n), digits)}${suffix}`;
  }

  function formatPct(value) {
    if (!Number.isFinite(toNum(value))) return "—";
    return formatSigned(value, 2, "%");
  }

  function formatWinRate(rate, winners, closed) {
    if (!Number.isFinite(toNum(rate)) || !closed) return "—";
    return `${formatNumber(toNum(rate) * 100, 1)}% (${winners}/${closed})`;
  }

  function pnlClass(value) {
    if (!Number.isFinite(toNum(value))) return "";
    if (toNum(value) > 0) return "up";
    if (toNum(value) < 0) return "down";
    return "";
  }

  function statusChip(status) {
    const raw = dash(status);
    const key = String(status || "").toLowerCase();
    const cls = key === "open" ? "open"
      : key === "partial" ? "partial"
      : key === "closed" ? "closed"
      : key === "missed entry" ? "missed"
      : "";
    return `<span class="chip ${cls}">${escapeHtml(raw)}</span>`;
  }

  function firstHitChip(hit) {
    if (isBlank(hit)) return "";
    const cls = String(hit).toLowerCase() === "stop" ? "stop" : "hit";
    return `<span class="chip ${cls}">${escapeHtml(hit)}</span>`;
  }

  function sideClass(side) {
    const s = String(side || "").toUpperCase();
    if (s === "CALL" || s === "LONG") return "side-call";
    if (s === "PUT" || s === "SHORT") return "side-put";
    return "";
  }

  function etStamp(value) {
    if (isBlank(value)) return "—";
    const text = String(value);
    return /ET\b/.test(text) ? text : `${text} ET`;
  }

  function alertDate(alert) {
    const text = String(alert?.alert_time_et || alert?.date_et || "");
    const m = text.match(/^(\d{4}-\d{2}-\d{2})/);
    return m ? m[1] : "";
  }

  function parseHash() {
    const raw = (location.hash || "#overview").replace(/^#/, "");
    const [tab, id] = raw.split("/");
    if (tab === "chains") {
      // Chain Volume moved to WickHound Terminal.
      location.replace("https://randec123.github.io/smart-money-terminal/#chains");
      return;
    }
    if (TABS.some((t) => t.id === tab)) {
      state.tab = tab;
      state.selectedId = id || null;
    } else {
      state.tab = "overview";
      state.selectedId = null;
    }
  }

  function setHash(tab, id) {
    const next = id ? `#${tab}/${id}` : `#${tab}`;
    if (location.hash !== next) history.replaceState(null, "", next);
    state.tab = tab;
    state.selectedId = id || null;
  }

  function botOf(alertId) {
    if (String(alertId).startsWith("OSS-")) return "options";
    if (String(alertId).startsWith("SSS-")) return "stocks";
    return null;
  }

  function findAlert(alertId) {
    const data = state.data;
    if (!data || !alertId) return null;
    const hit = data.options.alerts.find((a) => a.alert_id === alertId)
      || data.stocks.alerts.find((a) => a.alert_id === alertId);
    return hit || null;
  }

  async function loadData() {
    const stamp = Date.now();
    const deskRes = await fetch(`data/desk.json?t=${stamp}`, { cache: "no-store" });
    if (!deskRes.ok) throw new Error(`Could not load desk data (${deskRes.status})`);
    state.data = await deskRes.json();
    try {
      const chartRes = await fetch(`data/charts.json?t=${stamp}`, { cache: "no-store" });
      if (chartRes.ok) {
        const payload = await chartRes.json();
        state.charts = payload.charts || {};
      } else {
        state.charts = {};
      }
    } catch (err) {
      state.charts = {};
    }
  }

  async function fetchJson(path) {
    const res = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`Could not load ${path} (${res.status})`);
    return res.json();
  }

  async function loadOutcomes(force) {
    if (!force && state.outcomes && Date.now() - state.outcomesLoadedAt < 60 * 1000) return;
    try {
      const data = await fetchJson("data/outcomes.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.alerts) || !data.stats) {
        throw new Error("Invalid outcomes.json");
      }
      state.outcomes = data;
      state.outcomesErr = null;
      state.outcomesLoadedAt = Date.now();
    } catch (err) {
      state.outcomesErr = err.message || String(err);
    }
  }

  async function loadSnapshots() {
    await loadOptionsFlow();
    await loadChecklist();
    if (!state.outcomes || state.tab === "results") await loadOutcomes(true);
    try {
      const data = await fetchJson("data/mag7.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.names) || data.names.length < 1) {
        throw new Error("Invalid mag7.json");
      }
      state.mag7 = data;
      state.mag7Err = null;
    } catch (err) {
      state.mag7Err = err.message || String(err);
    }
    try {
      const data = await fetchJson("data/five-pillars.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.meets5) || !Array.isArray(data.nearMiss)) {
        throw new Error("Invalid five-pillars.json");
      }
      state.fivePillars = data;
      state.fivePillarsErr = null;
    } catch (err) {
      state.fivePillarsErr = err.message || String(err);
    }
    try {
      const data = await fetchJson("data/low-float-momo.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.hits)) {
        throw new Error("Invalid low-float-momo.json");
      }
      state.lowFloat = data;
      state.lowFloatErr = null;
    } catch (err) {
      state.lowFloatErr = err.message || String(err);
    }
  }

  function startSnapshotPoll() {
    setInterval(() => {
      if (document.hidden) return;
      loadSnapshots().then(() => {
        if (state.tab === "mag7" || state.tab === "pillars" || state.tab === "lowfloat" || state.tab === "carryover" || state.tab === "results" || state.tab === "flow" || state.tab === "checklist") render();
        else {
          renderNav();
          renderStatus();
        }
      });
    }, SNAPSHOT_MS);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      loadSnapshots().then(() => {
        if (state.tab === "mag7" || state.tab === "pillars" || state.tab === "lowfloat" || state.tab === "carryover" || state.tab === "results" || state.tab === "flow" || state.tab === "checklist") render();
        else {
          renderNav();
          renderStatus();
        }
      });
    });
  }

  function renderNav() {
    const ossN = state.data?.options?.summary?.alerts ?? 0;
    const sssN = state.data?.stocks?.summary?.alerts ?? 0;
    const magN = state.mag7?.names?.length;
    const fpN = state.fivePillars?.meets5?.length;
    const lfN = state.lowFloat?.hits?.length;
    const counts = {
      overview: ossN + sssN,
      options: ossN,
      stocks: sssN,
      mag7: magN == null ? "—" : magN,
      pillars: fpN == null ? "—" : fpN,
      lowfloat: lfN == null ? "—" : lfN,
      results: state.outcomes ? state.outcomes.alerts.length : "—",
      flow: state.optionsFlow ? (state.optionsFlow.totals?.unusualCount ?? "—") : "—",
      checklist: state.checklist ? ((state.checklist.counts || {}).go ?? 0) : "—",
      carryover: carryOverData() ? (carryOverData().carryOver || []).length : "—",
    };
    const side = document.getElementById("side-nav");
    const mobile = document.getElementById("mobile-tabs");
    const buttons = TABS.map((tab) => {
      const active = state.tab === tab.id ? "active" : "";
      return `<button type="button" class="nav-btn ${active}" data-tab="${tab.id}">
        ${escapeHtml(tab.label)}<span class="count">${counts[tab.id]}</span>
      </button>`;
    }).join("");
    const mobileBtns = TABS.map((tab) => {
      const active = state.tab === tab.id ? "active" : "";
      const label = tab.short || tab.label;
      return `<button type="button" class="${active}" data-tab="${tab.id}">${escapeHtml(label)}</button>`;
    }).join("");
    side.innerHTML = buttons;
    mobile.innerHTML = mobileBtns;
    [...side.querySelectorAll("[data-tab]"), ...mobile.querySelectorAll("[data-tab]")].forEach((btn) => {
      btn.addEventListener("click", () => {
        setHash(btn.getAttribute("data-tab"));
        render();
      });
    });
  }

  function renderStatus() {
    const d = state.data;
    if (!d) {
      statusBar().innerHTML = `<span class="err">No data loaded.</span>`;
      return;
    }
    statusBar().innerHTML = `
      <span class="pill snap">PAPER TRADES</span>
      <span class="pill">Options ${d.options.summary.alerts}</span>
      <span class="pill">Stocks ${d.stocks.summary.alerts}</span>
      <span class="pill snap">Mag 7 ${state.mag7 ? "snapshot" : (state.mag7Err ? "error" : "…")}</span>
      <span class="pill snap">5 Pillars ${state.fivePillars ? (state.fivePillars.meets5 || []).length : (state.fivePillarsErr ? "error" : "…")}</span>
      <span class="pill snap">Low Float ${state.lowFloat ? (state.lowFloat.hits || []).length : (state.lowFloatErr ? "error" : "…")}</span>
      <span class="pill snap">Results ${state.outcomes ? state.outcomes.alerts.length + " alerts" : (state.outcomesErr ? "error" : "…")}</span>
      <span class="status-asof">As of ${escapeHtml(d.asOfET)}</span>
    `;
  }

  function uniqueValues(alerts, key) {
    return [...new Set(alerts.map((a) => a[key]).filter((v) => !isBlank(v)).map(String))].sort();
  }

  function applyFilters(alerts, filters) {
    return alerts.filter((a) => {
      if (filters.ticker && String(a.ticker) !== filters.ticker) return false;
      if (filters.status && String(a.status) !== filters.status) return false;
      if (filters.side && String(a.side) !== filters.side) return false;
      if (filters.rating && String(a.rating) !== filters.rating) return false;
      if (filters.session && String(a.session) !== filters.session) return false;
      if (filters.catalyst && String(a.catalyst_tag) !== filters.catalyst) return false;
      if (filters.firstHit === "__none__" && !isBlank(a.first_hit)) return false;
      if (filters.firstHit && filters.firstHit !== "__none__" && String(a.first_hit) !== filters.firstHit) return false;
      const day = alertDate(a);
      if (filters.from && day && day < filters.from) return false;
      if (filters.to && day && day > filters.to) return false;
      return true;
    });
  }

  function valueAt(row, key) {
    if (!row || !key) return undefined;
    if (!String(key).includes(".")) return row[key];
    return String(key).split(".").reduce((cur, part) => (cur == null ? cur : cur[part]), row);
  }

  function compareValues(a, b, key, dir) {
    const av = valueAt(a, key);
    const bv = valueAt(b, key);
    const aBlank = isBlank(av);
    const bBlank = isBlank(bv);
    if (aBlank && bBlank) return 0;
    if (aBlank) return 1;
    if (bBlank) return -1;
    let cmp = 0;
    if (typeof av === "number" && typeof bv === "number") cmp = av - bv;
    else cmp = String(av).localeCompare(String(bv), "en", { numeric: true, sensitivity: "base" });
    return dir === "asc" ? cmp : -cmp;
  }

  function sortAlerts(alerts, sort) {
    const copy = alerts.slice();
    copy.sort((a, b) => compareValues(a, b, sort.key, sort.dir));
    return copy;
  }

  function optionSelect(id, label, value, options, includeBlank = "All") {
    const opts = [`<option value="">${escapeHtml(includeBlank)}</option>`]
      .concat(options.map((o) => {
        const val = typeof o === "object" ? o.value : o;
        const lab = typeof o === "object" ? o.label : o;
        return `<option value="${escapeHtml(val)}" ${String(value) === String(val) ? "selected" : ""}>${escapeHtml(lab)}</option>`;
      }));
    return `<div class="filter">
      <label for="${id}">${escapeHtml(label)}</label>
      <select id="${id}">${opts.join("")}</select>
    </div>`;
  }

  function dateInput(id, label, value) {
    return `<div class="filter">
      <label for="${id}">${escapeHtml(label)}</label>
      <input type="date" id="${id}" value="${escapeHtml(value || "")}" />
    </div>`;
  }

  function renderFilters(kind, alerts) {
    const f = state.filters[kind];
    const firstHits = uniqueValues(alerts, "first_hit");
    const firstOpts = firstHits.map((v) => ({ value: v, label: v }));
    firstOpts.push({ value: "__none__", label: "None yet" });
    return `<div class="filters" data-filters="${kind}">
      ${optionSelect(`${kind}-ticker`, "Ticker", f.ticker, uniqueValues(alerts, "ticker"))}
      ${optionSelect(`${kind}-status`, "Status", f.status, uniqueValues(alerts, "status"))}
      ${optionSelect(`${kind}-side`, "Direction", f.side, uniqueValues(alerts, "side"))}
      ${optionSelect(`${kind}-rating`, "Rating", f.rating, uniqueValues(alerts, "rating"))}
      ${optionSelect(`${kind}-first`, "First hit", f.firstHit, firstOpts)}
      ${dateInput(`${kind}-from`, "From", f.from)}
      ${dateInput(`${kind}-to`, "To", f.to)}
      <div class="filter"><label>&nbsp;</label><button type="button" class="btn" data-clear-filters="${kind}">Clear</button></div>
    </div>`;
  }

  function bindFilters(kind) {
    const box = $(`[data-filters="${kind}"]`);
    if (!box) return;
    const f = state.filters[kind];
    const map = [
      [`#${kind}-ticker`, "ticker"],
      [`#${kind}-status`, "status"],
      [`#${kind}-side`, "side"],
      [`#${kind}-rating`, "rating"],
      [`#${kind}-first`, "firstHit"],
      [`#${kind}-session`, "session"],
      [`#${kind}-catalyst`, "catalyst"],
      [`#${kind}-from`, "from"],
      [`#${kind}-to`, "to"],
    ];
    map.forEach(([sel, key]) => {
      const el = $(sel, box);
      if (!el) return;
      el.addEventListener("change", () => {
        f[key] = el.value;
        render();
      });
    });
    const clear = $(`[data-clear-filters="${kind}"]`, box);
    if (clear) {
      clear.addEventListener("click", () => {
        state.filters[kind] = emptyFilters();
        render();
      });
    }
  }

  function th(label, key, sort, extraClass = "") {
    const active = sort.key === key;
    const cls = `sortable ${extraClass} ${active ? "sorted" : ""} ${active && sort.dir === "asc" ? "asc" : ""}`.trim();
    return `<th class="${cls}" data-sort="${escapeHtml(key)}">${escapeHtml(label)}</th>`;
  }

  function bindSort(kind) {
    workspace().querySelectorAll("th[data-sort]").forEach((thEl) => {
      thEl.addEventListener("click", () => {
        const key = thEl.getAttribute("data-sort");
        const current = state.sort[kind];
        if (current.key === key) current.dir = current.dir === "asc" ? "desc" : "asc";
        else {
          current.key = key;
          current.dir = key === "alert_time_et" ? "desc" : "desc";
        }
        render();
      });
    });
  }

  function bindAlertClicks() {
    workspace().querySelectorAll("[data-alert-id]").forEach((el) => {
      el.addEventListener("click", () => openAlert(el.getAttribute("data-alert-id")));
    });
  }

  function openAlert(alertId) {
    const bot = botOf(alertId) || state.tab;
    const tab = bot === "options" || bot === "stocks" ? bot : state.tab;
    setHash(tab, alertId);
    render();
    renderDrawer(alertId);
  }

  function closeDrawer() {
    const tab = state.tab === "overview" ? "overview" : (botOf(state.selectedId) || state.tab);
    setHash(tab === "overview" ? "overview" : tab);
    drawer().hidden = true;
    drawer().innerHTML = "";
    workspace().querySelectorAll("tr.selected").forEach((r) => r.classList.remove("selected"));
  }

  function renderDrawer(alertId) {
    const alert = findAlert(alertId);
    const root = drawer();
    if (!alert) {
      root.hidden = true;
      root.innerHTML = "";
      return;
    }
    const kind = botOf(alert.alert_id);
    const title = `${alert.alert_id} · ${dash(alert.ticker)} ${dash(alert.side)}`;
    const levels = kind === "options" ? optionLevels(alert) : stockLevels(alert);
    const exits = exitBlocks(alert, kind);
    const fields = kind === "options" ? optionFields(alert) : stockFields(alert);
    root.hidden = false;
    root.innerHTML = `<div class="drawer-card" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="drawer-top">
        <div>
          <h2>${escapeHtml(title)}</h2>
          <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px;align-items:center">
            ${statusChip(alert.status)}
            ${firstHitChip(alert.first_hit)}
            <span class="chip">${escapeHtml(dash(alert.rating))}</span>
            <span class="pill snap">PAPER</span>
          </div>
        </div>
        <button type="button" class="drawer-close" data-close-drawer aria-label="Close">×</button>
      </div>
      <div class="section-label">Setup</div>
      <p style="margin:0 0 12px;font-size:13px;color:var(--text)">${escapeHtml(dash(alert.setup_type))}</p>
      ${kind === "stocks" ? alertChartImage(alert) : ""}
      <div class="section-label">Price</div>
      ${renderPriceChart(alert, kind)}
      <div class="section-label">Levels</div>
      <div class="levels">${levels}</div>
      <div class="section-label">Details</div>
      <dl class="kv">${fields}</dl>
      ${exits}
      ${isBlank(alert.notes) ? "" : `<div class="section-label">Notes</div><div class="notes">${escapeHtml(alert.notes)}</div>`}
    </div>`;
        $("[data-close-drawer]", root).addEventListener("click", closeDrawer);
    root.addEventListener("click", (event) => {
      if (event.target === root) closeDrawer();
    });
    bindAlertChartImage(root);
  }

  function alertChartSrc(alert) {
    const path = alert && alert.alert_chart;
    if (isBlank(path) || !/^data\/alert-charts\/[A-Za-z0-9_.\-]+\.png$/.test(String(path))) return null;
    return String(path);
  }

  function alertChartImage(alert) {
    const src = alertChartSrc(alert);
    if (!src) return "";
    const label = `${dash(alert.ticker)} ${dash(alert.side)} chart at alert, ${etStamp(alert.alert_time_et)}`;
    return `<div class="section-label">Chart at alert</div>
      <figure class="alert-shot">
        <a class="alert-shot-link" href="${escapeHtml(src)}" target="_blank" rel="noopener" data-alert-shot="${escapeHtml(src)}" aria-label="Open full size: ${escapeHtml(label)}">
          <img src="${escapeHtml(src)}" alt="${escapeHtml(label)}" loading="lazy" decoding="async" width="1400" height="800">
          <span class="alert-shot-zoom" aria-hidden="true">Tap to enlarge</span>
        </a>
        <figcaption>Hourly candles and 8/20/50 EMAs up to the alert time, as sent with the alert. No later price action.</figcaption>
      </figure>`;
  }

  function bindAlertChartImage(root) {
    root.querySelectorAll("[data-alert-shot]").forEach((link) => {
      const img = link.querySelector("img");
      if (img) {
        img.addEventListener("error", () => {
          const fig = link.closest(".alert-shot");
          if (fig) fig.innerHTML = `<div class="chart-empty">Chart image could not be loaded.</div>`;
        });
      }
      link.addEventListener("click", (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button === 1) return;
        event.preventDefault();
        openLightbox(link.getAttribute("data-alert-shot"), img ? img.alt : "Chart at alert");
      });
    });
  }

  function lightbox() {
    let el = document.getElementById("lightbox");
    if (!el) {
      el = document.createElement("div");
      el.id = "lightbox";
      el.className = "lightbox";
      el.hidden = true;
      el.setAttribute("role", "dialog");
      el.setAttribute("aria-modal", "true");
      document.body.appendChild(el);
      el.addEventListener("click", (event) => {
        if (event.target.closest("a.lightbox-open")) return;
        closeLightbox();
      });
    }
    return el;
  }

  function openLightbox(src, alt) {
    const el = lightbox();
    el.setAttribute("aria-label", alt || "Chart at alert");
    el.innerHTML = `<button type="button" class="lightbox-close" aria-label="Close">×</button>
      <div class="lightbox-scroll"><img src="${escapeHtml(src)}" alt="${escapeHtml(alt || "")}"></div>
      <a class="lightbox-open" href="${escapeHtml(src)}" target="_blank" rel="noopener">Open image in new tab</a>`;
    el.hidden = false;
    document.body.classList.add("lightbox-on");
  }

  function closeLightbox() {
    const el = document.getElementById("lightbox");
    if (!el || el.hidden) return false;
    el.hidden = true;
    el.innerHTML = "";
    document.body.classList.remove("lightbox-on");
    return true;
  }

  function bindDrawerClose(root) {
    const btn = $("[data-close-drawer]", root);
    if (btn) btn.addEventListener("click", closeDrawer);
    root.addEventListener("click", (event) => {
      if (event.target === root) closeDrawer();
    });
  }

  function kv(label, value, cls = "") {
    if (value === undefined) return "";
    const display = isBlank(value) && value !== 0 ? "—" : value;
    return `<dt>${escapeHtml(label)}</dt><dd class="${cls}">${typeof display === "string" && display.includes("<") ? display : escapeHtml(String(display))}</dd>`;
  }

  function optionFields(a) {
    return [
      kv("Alert time", etStamp(a.alert_time_et)),
      kv("Contract", a.contract_desc),
      kv("OCC symbol", a.contract_occ, "mono"),
      kv("Expiry", a.expiry),
      kv("Time-exit date", a.time_exit_date),
      kv("Contracts", a.contracts),
      kv("Entry zone", zoneText(a.entry_zone_lo, a.entry_zone_hi)),
      kv("Underlying at alert", formatNumber(a.underlying_at_alert, 2)),
      kv("Entry fill", formatNumber(a.entry_fill, 2)),
      kv("Entry source", a.entry_source),
      kv("Stop rule", a.stop_rule),
      kv("Stop level", formatNumber(a.stop_level, 2)),
      kv("Exit rule", a.exit_rule),
      kv("Paper P&L ($)", `<span class="${pnlClass(a.pnl_usd)}">${formatUsd(a.pnl_usd)}</span>`),
      kv("Paper P&L (%)", `<span class="${pnlClass(a.pnl_pct)}">${formatPct(a.pnl_pct)}</span>`),
      kv("Underlying R", `<span class="${pnlClass(a.r_underlying)}">${formatSigned(a.r_underlying, 2, "R")}</span>`),
      kv("Option MFE / MAE", `${formatSigned(a.mfe_opt, 2)} / ${formatSigned(a.mae_opt, 2)}`),
      kv("Underlying MFE / MAE", `${formatSigned(a.mfe_und, 2)} / ${formatSigned(a.mae_und, 2)}`),
      kv("Alt rule", a.alt_rule),
      isBlank(a.alt_pnl_usd) && isBlank(a.alt_pnl_pct) && isBlank(a.alt_r_underlying)
        ? ""
        : kv("Alt P&L / R", `<span class="${pnlClass(a.alt_pnl_usd)}">${formatUsd(a.alt_pnl_usd)}</span> · <span class="${pnlClass(a.alt_pnl_pct)}">${formatPct(a.alt_pnl_pct)}</span> · <span class="${pnlClass(a.alt_r_underlying)}">${formatSigned(a.alt_r_underlying, 2, "R")}</span>`),
    ].join("");
  }

  function stockFields(a) {
    return [
      kv("Alert time", etStamp(a.alert_time_et)),
      kv("Price at alert", formatNumber(a.price_at_alert, 2)),
      kv("Entry zone", zoneText(a.entry_zone_lo, a.entry_zone_hi)),
      kv("Entry time", etStamp(a.entry_time)),
      kv("Entry price", formatNumber(a.entry_px, 2)),
      kv("Stop", formatNumber(a.stop, 2)),
      kv("Exit rule", a.exit_rule),
      kv("Paper P&L ($/share)", `<span class="${pnlClass(a.pnl_per_share)}">${formatSigned(a.pnl_per_share, 4)}</span>`),
      kv("R result", `<span class="${pnlClass(a.r_result)}">${formatSigned(a.r_result, 3, "R")}</span>`),
      kv("MFE / MAE", `${formatSigned(a.mfe, 4)} / ${formatSigned(a.mae, 4)}`),
    ].join("");
  }

  function zoneText(lo, hi) {
    if (isBlank(lo) && isBlank(hi)) return "—";
    return `${formatNumber(lo, 2)} – ${formatNumber(hi, 2)}`;
  }

  function optionLevels(a) {
    const rows = [
      { name: "Stop", px: a.stop_level },
      { name: "Zone lo", px: a.entry_zone_lo },
      { name: "Zone hi", px: a.entry_zone_hi },
      { name: "Underlying", px: a.underlying_at_alert },
      { name: "TP1", px: a.tp1 },
      { name: "TP2", px: a.tp2 },
      { name: "TP3", px: a.tp3 },
    ].filter((r) => Number.isFinite(toPrice(r.px)));
    return levelRows(rows, a.exit_rule);
  }

  function stockLevels(a) {
    const rows = [
      { name: "Stop", px: a.stop },
      { name: "Zone lo", px: a.entry_zone_lo },
      { name: "Zone hi", px: a.entry_zone_hi },
      { name: "Alert px", px: a.price_at_alert },
      { name: "Entry", px: a.entry_px },
      { name: "TP1", px: a.tp1 },
      { name: "TP2", px: a.tp2 },
      { name: "TP3", px: a.tp3 },
    ].filter((r) => Number.isFinite(toPrice(r.px)));
    return levelRows(rows, a.exit_rule);
  }

  function levelRows(rows, exitRule) {
    if (!rows.length) return `<div class="empty">No levels in the log.</div>`;
    const prices = rows.map((r) => Number(r.px));
    const min = Math.min(...prices);
    const max = Math.max(...prices);
    const span = max - min || 1;
    return rows.map((r) => {
      const px = Number(r.px);
      const width = Math.max(6, ((px - min) / span) * 100);
      const note = r.name === "TP3" && String(exitRule || "").includes("75/25")
        ? `<span class="chip">ignored under 75/25</span>`
        : "";
      return `<div class="level">
        <div class="name">${escapeHtml(r.name)}</div>
        <div class="level-bar"><span style="width:${width}%;background:var(--accent)"></span></div>
        <div class="px">${formatNumber(px, 2)} ${note}</div>
      </div>`;
    }).join("");
  }

  function exitBlocks(alert, kind) {
    const slots = kind === "options"
      ? [
          ["Exit 1", alert.exit1_time, alert.exit1_px, alert.exit1_reason],
          ["Exit 2", alert.exit2_time, alert.exit2_px, alert.exit2_reason],
          ["Exit 3", alert.exit3_time, alert.exit3_px, alert.exit3_reason],
        ]
      : [
          ["Exit 1", alert.exit1_time, alert.exit1_px, alert.exit1_reason],
          ["Exit 2", alert.exit2_time, alert.exit2_px, alert.exit2_reason],
        ];
    const items = slots.filter(([, time, px, reason]) => !isBlank(time) || !isBlank(px) || !isBlank(reason));
    if (!items.length) return "";
    return `<div class="section-label">Outcome / exits</div>
      <div class="exit-list">${items.map(([label, time, px, reason]) => `
        <div class="exit-item">
          <div><strong>${escapeHtml(label)}</strong> · ${formatNumber(px, 4)}</div>
          <div class="when">${escapeHtml(etStamp(time))}</div>
          <div style="margin-top:4px">${escapeHtml(dash(reason))}</div>
        </div>`).join("")}</div>`;
  }

  function summaryCards(summary, kind) {
    const closedPnl = kind === "options" ? formatUsd(summary.closedPnlUsd) : formatSigned(summary.closedPnlPerShare, 4);
    const markPnl = kind === "options" ? formatUsd(summary.markPnlUsd) : formatSigned(summary.markPnlPerShare, 4);
    const closedCls = pnlClass(kind === "options" ? summary.closedPnlUsd : summary.closedPnlPerShare);
    const markCls = pnlClass(kind === "options" ? summary.markPnlUsd : summary.markPnlPerShare);
    const pnlClosedLabel = kind === "options" ? "Closed paper P&L" : "Closed P&L ($/share)";
    const pnlMarkLabel = kind === "options" ? "Mark-to-market P&L" : "Mark-to-market ($/share)";
    return `
      <div class="score-grid">
        <div class="score-card"><div class="k">Alerts</div><div class="v">${summary.alerts}</div><div class="d">Open ${summary.open} · Partial ${summary.partial} · Closed ${summary.closed} · Missed ${summary.missedEntry}</div></div>
        <div class="score-card"><div class="k">Win rate (closed)</div><div class="v">${escapeHtml(formatWinRate(summary.winRate, summary.winners, summary.closedWithPnl))}</div><div class="d">Open, partial, and missed entries are left out.</div></div>
        <div class="score-card"><div class="k">${pnlClosedLabel}</div><div class="v ${closedCls}">${closedPnl}</div><div class="d">${escapeHtml(summary.pnlUnit)}</div></div>
        <div class="score-card"><div class="k">${pnlMarkLabel}</div><div class="v ${markCls}">${markPnl}</div><div class="d">Includes open and partial marks. Closed-only is on the left.${kind === "stocks" && summary.markR != null ? ` Mark R: ${formatSigned(summary.markR, 3, "R")}.` : ""}</div></div>
      </div>`;
  }

  function tickerTable(rows, kind) {
    if (!rows.length) return `<div class="empty">No tickers in the log.</div>`;
    const pnlHead = kind === "options" ? "Mark P&L $" : "Mark $/share";
    const closedHead = kind === "options" ? "Closed P&L $" : "Closed $/share";
    const body = rows.map((r) => `<tr>
      <td>${escapeHtml(r.ticker)}</td>
      <td class="num">${r.alerts}</td>
      <td class="num">${r.open}</td>
      <td class="num">${r.partial}</td>
      <td class="num">${r.closed}</td>
      <td class="num">${r.missedEntry}</td>
      <td class="num">${escapeHtml(formatWinRate(r.winRate, r.winners, r.closedWithPnl))}</td>
      <td class="num ${pnlClass(r.closedPnl)}">${kind === "options" ? formatUsd(r.closedPnl) : formatSigned(r.closedPnl, 4)}</td>
      <td class="num ${pnlClass(r.markPnl)}">${kind === "options" ? formatUsd(r.markPnl) : formatSigned(r.markPnl, 4)}</td>
      <td class="num ${pnlClass(r.markR)}">${formatSigned(r.markR, 3, "R")}</td>
    </tr>`).join("");
    return `<div class="table-wrap"><table class="data">
      <thead><tr>
        <th>Ticker</th><th class="num">Alerts</th><th class="num">Open</th><th class="num">Partial</th>
        <th class="num">Closed</th><th class="num">Missed</th><th class="num">Win rate</th>
        <th class="num">${closedHead}</th><th class="num">${pnlHead}</th><th class="num">Mark R</th>
      </tr></thead>
      <tbody>${body}</tbody>
    </table></div>`;
  }

  function renderEquity(series, opts = {}) {
    const { money = false, color = CANDLE_UP, height = 220 } = opts;
    if (!series || !series.length) {
      return `<div class="chart-empty">No filled paper trades to plot yet.</div>`;
    }
    const w = 640;
    const h = height;
    const pad = { l: 58, r: 16, t: 16, b: 36 };
    const ys = series.map((p) => p.cumulative);
    let min = Math.min(0, ...ys);
    let max = Math.max(0, ...ys);
    if (min === max) {
      min -= 1;
      max += 1;
    }
    const xRange = Math.max(series.length - 1, 1);
    const x = (i) => pad.l + (i / xRange) * (w - pad.l - pad.r);
    const y = (v) => pad.t + (1 - (v - min) / (max - min)) * (h - pad.t - pad.b);
    const points = series.map((p, i) => `${x(i).toFixed(1)},${y(p.cumulative).toFixed(1)}`).join(" ");
    const zero = y(0);
    const area = `${x(0).toFixed(1)},${zero.toFixed(1)} ${points} ${x(series.length - 1).toFixed(1)},${zero.toFixed(1)}`;
    const last = series[series.length - 1];
    const ticks = 4;
    const grid = [];
    for (let i = 0; i <= ticks; i++) {
      const v = min + ((max - min) * i) / ticks;
      const yy = y(v);
      const label = money ? formatUsd(v) : formatNumber(v, 2);
      grid.push(`<line x1="${pad.l}" x2="${w - pad.r}" y1="${yy.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="var(--border)" />
        <text x="${pad.l - 8}" y="${yy + 3}" text-anchor="end" fill="var(--text-mute)" font-size="10" font-family="var(--mono)">${escapeHtml(label)}</text>`);
    }
    const labels = series.map((p, i) => {
      const show = i === 0 || i === series.length - 1 || series.length <= 6;
      if (!show) return "";
      return `<text x="${x(i).toFixed(1)}" y="${h - 10}" text-anchor="middle" fill="var(--text-mute)" font-size="9" font-family="var(--mono)">${escapeHtml(String(p.timeET).slice(5, 16))}</text>`;
    }).join("");
    const dots = series.map((p, i) =>
      `<circle cx="${x(i).toFixed(1)}" cy="${y(p.cumulative).toFixed(1)}" r="3.2" fill="${p.kind === "mark" ? "var(--amber)" : color}" />`
    ).join("");
    return `<div class="chart-wrap" style="position:relative">
      <svg class="chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Cumulative paper P&amp;L">
        ${grid.join("")}
        <line x1="${pad.l}" x2="${w - pad.r}" y1="${zero.toFixed(1)}" y2="${zero.toFixed(1)}" stroke="var(--border-strong)" stroke-dasharray="3 3" />
        <polygon points="${area}" fill="${color}" opacity="0.12" />
        <polyline points="${points}" fill="none" stroke="${color}" stroke-width="2" />
        ${dots}
        ${labels}
        <text x="${w - pad.r}" y="${Math.max(14, y(last.cumulative) - 8)}" text-anchor="end" fill="${Number(last.cumulative) >= 0 ? CANDLE_UP : CANDLE_DOWN}" font-size="11" font-family="var(--mono)">${escapeHtml(money ? formatUsd(last.cumulative) : formatSigned(last.cumulative, 3))}</text>
      </svg>
    </div>`;
  }


  function parseChartTime(value) {
    if (isBlank(value)) return null;
    const text = String(value).trim();
    const m = text.match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?/);
    if (!m) return null;
    return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
  }

  function tickerCharts(ticker) {
    if (!ticker) return null;
    return state.charts[String(ticker).toUpperCase()] || null;
  }

  function sliceBars(bars, start, end) {
    if (!bars || !bars.length) return [];
    return bars.filter((bar) => {
      const dt = parseChartTime(bar.t);
      if (!dt) return false;
      if (start && dt < start) return false;
      if (end && dt > end) return false;
      return true;
    });
  }

  function downsampleBars(bars, maxBars) {
    if (!bars || bars.length <= maxBars) return bars || [];
    const out = [];
    const step = bars.length / maxBars;
    for (let i = 0; i < maxBars; i++) {
      const from = Math.floor(i * step);
      const to = Math.max(from + 1, Math.floor((i + 1) * step));
      const group = bars.slice(from, to);
      if (!group.length) continue;
      const first = group[0];
      const last = group[group.length - 1];
      let h = -Infinity;
      let l = Infinity;
      let v = 0;
      group.forEach((b) => {
        if (Number.isFinite(b.h)) h = Math.max(h, b.h);
        if (Number.isFinite(b.l)) l = Math.min(l, b.l);
        if (Number.isFinite(b.v)) v += b.v;
      });
      out.push({
        t: last.t,
        o: first.o,
        h: Number.isFinite(h) ? h : last.h,
        l: Number.isFinite(l) ? l : last.l,
        c: last.c,
        v,
      });
    }
    return out;
  }

  function barsForAlert(alert, kind) {
    const pack = tickerCharts(alert.ticker);
    if (!pack) return { bars: [], interval: null };
    const startRaw = alert.alert_time_et;
    const start = parseChartTime(startRaw);
    const padMs = 36 * 60 * 60 * 1000;
    const from = start ? new Date(start.getTime() - padMs) : null;
    let end = null;
    const lastExit = [alert.exit3_time, alert.exit2_time, alert.exit1_time].find((v) => !isBlank(v));
    if (lastExit) {
      const exitDt = parseChartTime(lastExit);
      if (exitDt) end = new Date(exitDt.getTime() + padMs);
    }
    const intra = sliceBars(pack.intraday || [], from, end);
    if (intra.length >= 8) return { bars: downsampleBars(intra, 180), interval: "15m" };
    const daily = sliceBars(pack.daily || [], from ? new Date(from.getTime() - 2 * 86400000) : null, end);
    if (daily.length) return { bars: daily, interval: "1d" };
    if ((pack.daily || []).length) return { bars: pack.daily, interval: "1d" };
    return { bars: pack.intraday || [], interval: pack.intraday?.length ? "15m" : null };
  }

  function renderSparkline(bars, w = 132, h = 36) {
    const pts = (bars || []).filter((b) => Number.isFinite(toPrice(b.c)));
    if (pts.length < 2) return `<div class="spark empty">No chart</div>`;
    const ys = pts.map((b) => Number(b.c));
    let min = Math.min(...ys);
    let max = Math.max(...ys);
    if (min === max) {
      min -= 1;
      max += 1;
    }
    const x = (i) => (i / (pts.length - 1)) * (w - 4) + 2;
    const y = (v) => 2 + (1 - (v - min) / (max - min)) * (h - 4);
    const d = pts.map((b, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(Number(b.c)).toFixed(1)}`).join(" ");
    const up = ys[ys.length - 1] >= ys[0];
    const color = up ? CANDLE_UP : CANDLE_DOWN;
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" /></svg>`;
  }

  function renderWinLoss(summary, opts = {}) {
    const winners = Number(summary?.winners || 0);
    const losers = Number(summary?.losers != null ? summary.losers : Math.max(0, (summary?.closedWithPnl || 0) - winners));
    const closed = winners + losers;
    const open = Number(summary?.open || 0);
    const partial = Number(summary?.partial || 0);
    const missed = Number(summary?.missedEntry || 0);
    const title = opts.title || "Win / loss";
    const note = opts.note || "Closed paper trades only. A win is P&amp;L greater than zero.";
    if (!closed && !open && !partial && !missed) {
      return `<div class="chart-empty">No trades to break down yet.</div>`;
    }
    const winPct = closed ? (winners / closed) * 100 : 0;
    const lossPct = closed ? (losers / closed) * 100 : 0;
    const parts = [];
    if (closed) {
      parts.push(`<div class="wl-bar"><div class="wl-win" style="width:${winPct}%"></div><div class="wl-loss" style="width:${lossPct}%"></div></div>`);
    } else {
      parts.push(`<div class="wl-bar muted"></div>`);
    }
    return `<div class="winloss">
      <div class="wl-head"><strong>${escapeHtml(title)}</strong><span>${closed ? `${formatWinRate(closed ? winners / closed : null, winners, closed)}` : "—"}</span></div>
      ${parts.join("")}
      <div class="chart-legend">
        <span><i class="swatch candle-up"></i> Wins ${winners}</span>
        <span><i class="swatch candle-down"></i> Losses ${losers}</span>
        ${open || partial || missed ? `<span class="dim">Open ${open} · Partial ${partial} · Missed ${missed}</span>` : ""}
      </div>
      <div class="panel-note" style="border:0;padding:6px 0 0">${note}</div>
    </div>`;
  }

  function renderPriceChart(alert, kind) {
    const { bars, interval } = barsForAlert(alert, kind);
    if (!bars.length) {
      return `<div class="chart-empty">Price history was not available when this page was built.</div>`;
    }
    const w = 640;
    const h = 250;
    const pad = { l: 50, r: 62, t: 16, b: 28 };
    const xs = bars.map((_, i) => i);
    const highs = bars.map((b) => toPrice(b.h ?? b.c)).filter(Number.isFinite);
    const lows = bars.map((b) => toPrice(b.l ?? b.c)).filter(Number.isFinite);
    const levels = priceLevels(alert, kind);
    const levelVals = levels.map((lv) => lv.px).filter(Number.isFinite);
    let min = Math.min(...lows, ...levelVals);
    let max = Math.max(...highs, ...levelVals);
    if (!Number.isFinite(min) || !Number.isFinite(max)) return `<div class="chart-empty">Price history was not available when this page was built.</div>`;
    if (min === max) {
      min -= 1;
      max += 1;
    }
    const padAmt = (max - min) * 0.08;
    min -= padAmt;
    max += padAmt;
    const innerW = w - pad.l - pad.r;
    const innerH = h - pad.t - pad.b;
    const slot = innerW / Math.max(bars.length, 1);
    const x = (i) => pad.l + (i + 0.5) * slot;
    const y = (v) => pad.t + (1 - (v - min) / (max - min)) * innerH;
    const bodyW = Math.max(1.2, Math.min(7, slot * 0.7));
    const candles = bars.map((b, i) => {
      const o = toPrice(b.o ?? b.c);
      const c = toPrice(b.c ?? b.o);
      const hi = toPrice(b.h ?? Math.max(o, c));
      const lo = toPrice(b.l ?? Math.min(o, c));
      if (![o, c, hi, lo].every(Number.isFinite)) return "";
      const up = c >= o;
      const color = up ? CANDLE_UP : CANDLE_DOWN;
      const top = y(Math.max(o, c));
      const bot = y(Math.min(o, c));
      const bodyH = Math.max(1, bot - top);
      const cx = x(i);
      return `<line x1="${cx.toFixed(1)}" x2="${cx.toFixed(1)}" y1="${y(hi).toFixed(1)}" y2="${y(lo).toFixed(1)}" stroke="${color}" stroke-width="1" />
        <rect x="${(cx - bodyW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${bodyW.toFixed(1)}" height="${bodyH.toFixed(1)}" fill="${color}" />`;
    }).join("");
    const ticks = 4;
    const grid = [];
    for (let i = 0; i <= ticks; i++) {
      const v = min + ((max - min) * i) / ticks;
      const yy = y(v);
      grid.push(`<line x1="${pad.l}" x2="${w - pad.r}" y1="${yy.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="var(--border)" />
        <text x="${pad.l - 6}" y="${yy + 3}" text-anchor="end" fill="var(--text-mute)" font-size="10" font-family="var(--mono)">${escapeHtml(formatNumber(v, 2))}</text>`);
    }
    const levelLines = levels.map((lv) => {
      const yy = y(lv.px);
      const dash = lv.dash ? `stroke-dasharray="${lv.dash}"` : "";
      return `<line x1="${pad.l}" x2="${w - pad.r}" y1="${yy.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="${lv.color}" stroke-width="1.1" ${dash} />
        <text x="${w - pad.r + 4}" y="${yy + 3}" fill="${lv.color}" font-size="9" font-family="var(--mono)">${escapeHtml(lv.name)} ${formatNumber(lv.px, 2)}</text>`;
    }).join("");
    const alertRaw = alert.alert_time_et;
    const alertDt = parseChartTime(alertRaw);
    let alertMark = "";
    if (alertDt) {
      let idx = 0;
      let best = Infinity;
      bars.forEach((b, i) => {
        const dt = parseChartTime(b.t);
        if (!dt) return;
        const diff = Math.abs(dt - alertDt);
        if (diff < best) {
          best = diff;
          idx = i;
        }
      });
      const cx = x(idx);
      alertMark = `<line x1="${cx.toFixed(1)}" x2="${cx.toFixed(1)}" y1="${pad.t}" y2="${h - pad.b}" stroke="var(--accent)" stroke-width="1" stroke-dasharray="3 3" />
        <text x="${cx.toFixed(1)}" y="${pad.t + 10}" text-anchor="middle" fill="var(--accent)" font-size="9">Alert</text>`;
    }
    const firstT = String(bars[0].t || "").slice(5, 16);
    const lastT = String(bars[bars.length - 1].t || "").slice(5, 16);
    const lastC = bars[bars.length - 1].c;
    return `<div class="chart-wrap price-chart">
      <svg class="chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Price chart">
        ${grid.join("")}
        ${alertMark}
        ${levelLines}
        ${candles}
        <text x="${pad.l}" y="${h - 8}" fill="var(--text-mute)" font-size="9" font-family="var(--mono)">${escapeHtml(firstT)}</text>
        <text x="${w - pad.r}" y="${h - 8}" text-anchor="end" fill="var(--text-mute)" font-size="9" font-family="var(--mono)">${escapeHtml(lastT)}</text>
        ${Number.isFinite(toPrice(lastC)) ? `<text x="${w - pad.r}" y="${Math.max(14, y(toPrice(lastC)) - 8)}" text-anchor="end" fill="${toPrice(lastC) >= toNum(bars[0].c) ? CANDLE_UP : CANDLE_DOWN}" font-size="11" font-family="var(--mono)">${escapeHtml(formatNumber(lastC, 2))}</text>` : ""}
      </svg>
      <div class="chart-legend">
        <span><i class="swatch candle-up"></i> Up</span>
        <span><i class="swatch candle-down"></i> Down</span>
        <span class="dim">${interval === "15m" ? "15-minute bars (includes pre/post when available)" : "Daily bars"} from Yahoo Finance, stored at build time</span>
      </div>
    </div>`;
  }

  function priceLevels(alert, kind) {
    if (kind === "options") {
      return [
        { name: "Stop", px: toPrice(alert.stop_level), color: CANDLE_DOWN, dash: "4 3" },
        { name: "Zone lo", px: toPrice(alert.entry_zone_lo), color: "var(--amber)", dash: "2 2" },
        { name: "Zone hi", px: toPrice(alert.entry_zone_hi), color: "var(--amber)", dash: "2 2" },
        { name: "Alert", px: toPrice(alert.underlying_at_alert), color: "var(--accent)" },
        { name: "TP1", px: toPrice(alert.tp1), color: CANDLE_UP },
        { name: "TP2", px: toPrice(alert.tp2), color: CANDLE_UP, dash: "4 2" },
        { name: "TP3", px: toPrice(alert.tp3), color: CANDLE_UP, dash: "1 3" },
      ].filter((r) => Number.isFinite(r.px));
    }
    const rows = [
      { name: "Stop", px: toPrice(alert.stop), color: CANDLE_DOWN, dash: "4 3" },
      { name: "Zone lo", px: toPrice(alert.entry_zone_lo), color: "var(--amber)", dash: "2 2" },
      { name: "Zone hi", px: toPrice(alert.entry_zone_hi), color: "var(--amber)", dash: "2 2" },
      { name: "Alert", px: toPrice(alert.price_at_alert), color: "var(--accent)" },
      { name: "Entry", px: toPrice(alert.entry_px), color: "var(--amber)" },
      { name: "TP1", px: toPrice(alert.tp1), color: CANDLE_UP },
      { name: "TP2", px: toPrice(alert.tp2), color: CANDLE_UP, dash: "4 2" },
      { name: "TP3", px: toPrice(alert.tp3), color: CANDLE_UP, dash: "1 3" },
    ];
    if (Number.isFinite(toPrice(alert.exit1_px))) rows.push({ name: "Exit 1", px: toPrice(alert.exit1_px), color: CANDLE_DOWN, dash: "2 2" });
    if (Number.isFinite(toPrice(alert.exit2_px))) rows.push({ name: "Exit 2", px: toPrice(alert.exit2_px), color: CANDLE_DOWN, dash: "2 2" });
    return rows.filter((r) => Number.isFinite(r.px));
  }

  function todayRows(list, kind) {
    if (!list.length) return `<div class="empty">No alerts dated ${escapeHtml(state.data.todayET)} ET.</div>`;
    return `<div class="today-list">${list.map((a) => {
      const pnl = kind === "options" ? a.pnl_usd : a.pnl_per_share;
      const pnlText = kind === "options" ? formatUsd(a.pnl_usd) : (isBlank(a.pnl_per_share) ? "—" : `${formatSigned(a.pnl_per_share, 4)} /sh`);
      return `<div class="alert-row" data-alert-id="${escapeHtml(a.alert_id)}">
        <div class="id">${escapeHtml(a.alert_id)}</div>
        <div>
          <div class="name-row"><span class="sym">${escapeHtml(dash(a.ticker))}</span> <span class="${sideClass(a.side)}">${escapeHtml(dash(a.side))}</span> ${statusChip(a.status)} ${firstHitChip(a.first_hit)}</div>
          <div class="sub">${escapeHtml(etStamp(a.alert_time_et))} · ${escapeHtml(dash(a.rating))} · ${escapeHtml(dash(a.setup_type))}</div>
        </div>
        <div class="right"><div class="mono ${pnlClass(pnl)}">${pnlText}</div></div>
      </div>`;
    }).join("")}</div>`;
  }

  function renderOverview() {
    const d = state.data;
    const oss = d.options.summary;
    const sss = d.stocks.summary;
    workspace().innerHTML = `
      <div class="stack">
        <div>
          <h1 class="page-head">Overview</h1>
          <p class="page-lead">${escapeHtml(d.disclaimer)} Totals use the paper logs as of ${escapeHtml(d.asOfET)}. Win rate counts only closed trades with a P&amp;L.</p>
        </div>
        <div class="overview-grid">
          <section class="panel">
            <div class="panel-head"><h2>Options by ticker</h2></div>
            ${tickerTable(oss.tickers, "options")}
          </section>
          <section class="panel">
            <div class="panel-head"><h2>Stocks by ticker</h2></div>
            ${tickerTable(sss.tickers, "stocks")}
          </section>
        </div>
        <div class="overview-grid">
          <section class="panel">
            <div class="panel-head"><h2>Options Signal Scout</h2><span class="panel-updated">${oss.alerts} alerts</span></div>
            ${summaryCards(oss, "options")}
            <div class="panel-note">Equity is cumulative paper P&amp;L in dollars. Closed trades are plotted at their last exit; open and partial trades are marked at the as-of time (amber dots). Chart up is teal, down is white.</div>
            ${renderEquity(oss.equity, { money: true, color: CANDLE_UP })}
            ${renderWinLoss(oss)}
          </section>
          <section class="panel">
            <div class="panel-head"><h2>Stock Signal Scout</h2><span class="panel-updated">${sss.alerts} alerts</span></div>
            ${summaryCards(sss, "stocks")}
            <div class="panel-note">This log reports dollars per share and R, not an account-dollar total. The curve below is cumulative R on filled paper trades. Amber dots are open or partial marks at the as-of time.</div>
            ${renderEquity(sss.equityR, { money: false, color: CANDLE_UP })}
            <div class="chart-legend"><span><i class="swatch candle-up"></i> Cumulative R</span></div>
            ${renderWinLoss(sss)}
          </section>
        </div>
        <section class="panel">
          <div class="panel-head"><h2>Today’s alerts</h2><span class="panel-updated">${escapeHtml(d.todayET)} ET</span></div>
          <div class="panel-note">Options: ${d.today.options.length} · Stocks: ${d.today.stocks.length}</div>
          <div class="overview-grid today-grid">
            <div>
              <div class="panel-head"><h2>Options</h2></div>
              ${todayRows(d.today.options, "options")}
            </div>
            <div>
              <div class="panel-head"><h2>Stocks</h2></div>
              ${todayRows(d.today.stocks, "stocks")}
            </div>
          </div>
        </section>
      </div>`;
    bindAlertClicks();
  }

  function optionsTable(rows, sort) {
    const body = rows.map((a) => `<tr data-alert-id="${escapeHtml(a.alert_id)}" class="${state.selectedId === a.alert_id ? "selected" : ""}">
      <td>${escapeHtml(dash(a.ticker))}</td>
      <td class="${sideClass(a.side)}">${escapeHtml(dash(a.side))}</td>
      <td>${escapeHtml(dash(a.rating))}</td>
      <td>${escapeHtml(dash(a.contract_desc))}</td>
      <td>${statusChip(a.status)}</td>
      <td>${firstHitChip(a.first_hit) || "—"}</td>
      <td class="num ${pnlClass(a.pnl_usd)}">${formatUsd(a.pnl_usd)}</td>
      <td class="num ${pnlClass(a.pnl_pct)}">${formatPct(a.pnl_pct)}</td>
      <td class="num ${pnlClass(a.r_underlying)}">${formatSigned(a.r_underlying, 2, "R")}</td>
      <td>${escapeHtml(dash(a.exit_rule))}</td>
      <td class="mono">${escapeHtml(etStamp(a.alert_time_et))}</td>
      <td class="mono">${escapeHtml(a.alert_id)}</td>
    </tr>`).join("");
    return `<div class="table-wrap"><table class="data">
      <thead><tr>
        ${th("Ticker", "ticker", sort)}
        ${th("Dir", "side", sort)}
        ${th("Rating", "rating", sort)}
        ${th("Contract", "contract_desc", sort)}
        ${th("Status", "status", sort)}
        ${th("First hit", "first_hit", sort)}
        ${th("P&L $", "pnl_usd", sort, "num")}
        ${th("P&L %", "pnl_pct", sort, "num")}
        ${th("R", "r_underlying", sort, "num")}
        ${th("Exit rule", "exit_rule", sort)}
        ${th("Alert time", "alert_time_et", sort)}
        ${th("ID", "alert_id", sort)}
      </tr></thead>
      <tbody>${body || `<tr><td colspan="12" class="empty">No alerts match these filters.</td></tr>`}</tbody>
    </table></div>`;
  }

  function stocksTable(rows, sort) {
    const body = rows.map((a) => `<tr data-alert-id="${escapeHtml(a.alert_id)}" class="${state.selectedId === a.alert_id ? "selected" : ""}">
      <td>${escapeHtml(dash(a.ticker))}</td>
      <td class="${sideClass(a.side)}">${escapeHtml(dash(a.side))}</td>
      <td>${escapeHtml(dash(a.rating))}</td>
      <td>${statusChip(a.status)}</td>
      <td>${firstHitChip(a.first_hit) || "—"}</td>
      <td class="num">${formatNumber(a.entry_px, 2)}</td>
      <td class="num ${pnlClass(a.pnl_per_share)}">${isBlank(a.pnl_per_share) ? "—" : formatSigned(a.pnl_per_share, 4)}</td>
      <td class="num ${pnlClass(a.r_result)}">${isBlank(a.r_result) ? "—" : formatSigned(a.r_result, 3, "R")}</td>
      <td>${escapeHtml(dash(a.exit_rule))}</td>
      <td class="mono">${escapeHtml(etStamp(a.alert_time_et))}</td>
      <td class="mono">${escapeHtml(a.alert_id)}</td>
    </tr>`).join("");
    return `<div class="table-wrap"><table class="data">
      <thead><tr>
        ${th("Ticker", "ticker", sort)}
        ${th("Dir", "side", sort)}
        ${th("Rating", "rating", sort)}
        ${th("Status", "status", sort)}
        ${th("First hit", "first_hit", sort)}
        ${th("Entry", "entry_px", sort, "num")}
        ${th("P&L $/sh", "pnl_per_share", sort, "num")}
        ${th("R", "r_result", sort, "num")}
        ${th("Exit rule", "exit_rule", sort)}
        ${th("Alert time", "alert_time_et", sort)}
        ${th("ID", "alert_id", sort)}
      </tr></thead>
      <tbody>${body || `<tr><td colspan="11" class="empty">No alerts match these filters.</td></tr>`}</tbody>
    </table></div>`;
  }

  function filteredTickerRows(alerts, kind) {
    const groups = new Map();
    alerts.forEach((a) => {
      const t = a.ticker || "—";
      if (!groups.has(t)) groups.set(t, []);
      groups.get(t).push(a);
    });
    const pnlKey = kind === "options" ? "pnl_usd" : "pnl_per_share";
    const rKey = kind === "options" ? "r_underlying" : "r_result";
    return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([ticker, group]) => {
      const closed = group.filter((a) => a.status === "closed");
      const filled = group.filter((a) => a.status === "open" || a.status === "partial" || a.status === "closed");
      const withPnl = closed.filter((a) => typeof a[pnlKey] === "number");
      const winners = withPnl.filter((a) => a[pnlKey] > 0);
      const sum = (list, key) => {
        const vals = list.filter((a) => typeof a[key] === "number").map((a) => a[key]);
        return vals.length ? vals.reduce((x, y) => x + y, 0) : null;
      };
      return {
        ticker,
        alerts: group.length,
        open: group.filter((a) => a.status === "open").length,
        partial: group.filter((a) => a.status === "partial").length,
        closed: closed.length,
        missedEntry: group.filter((a) => a.status === "missed entry").length,
        closedPnl: sum(closed, pnlKey),
        markPnl: sum(filled, pnlKey),
        markR: sum(filled, rKey),
        winRate: withPnl.length ? winners.length / withPnl.length : null,
        winners: winners.length,
        closedWithPnl: withPnl.length,
      };
    });
  }

  function renderBot(kind) {
    const pack = kind === "options" ? state.data.options : state.data.stocks;
    const title = pack.summary.bot;
    const filtered = applyFilters(pack.alerts, state.filters[kind]);
    const sorted = sortAlerts(filtered, state.sort[kind]);
    const table = kind === "options" ? optionsTable(sorted, state.sort[kind]) : stocksTable(sorted, state.sort[kind]);
    const equity = kind === "options"
      ? renderEquity(pack.summary.equity, { money: true, color: CANDLE_UP })
      : renderEquity(pack.summary.equityR, { money: false, color: CANDLE_UP });
    const perShare = kind === "stocks"
      ? renderEquity(pack.summary.equity, { money: true, color: CANDLE_UP, height: 180 })
      : "";
    const equityNote = kind === "options"
      ? "Cumulative paper P&L in dollars. Closed trades plot at the last exit; open and partial marks plot at the as-of time (amber). Up is teal, down is white."
      : "Cumulative R on filled paper trades. The second curve is cumulative dollars per share (the log has no share count). Open and partial marks plot at the as-of time (amber).";
    workspace().innerHTML = `
      <div class="stack">
        <div>
          <h1 class="page-head">${escapeHtml(title)}</h1>
          <p class="page-lead">Paper trades only. ${escapeHtml(pack.summary.winRateNote)} Showing ${sorted.length} of ${pack.alerts.length} alerts. Open an alert to see its price chart with entry, stop, and targets.</p>
        </div>
        <section class="panel">
          <div class="panel-head"><h2>By ticker</h2><span class="panel-updated">Matches current filters</span></div>
          ${tickerTable(filteredTickerRows(filtered, kind), kind)}
        </section>
        <section class="panel">
          <div class="panel-head"><h2>Totals</h2><span class="panel-updated">As of ${escapeHtml(state.data.asOfET)}</span></div>
          ${summaryCards(pack.summary, kind)}
        </section>
        <div class="overview-grid">
          <section class="panel">
            <div class="panel-head"><h2>Equity curve</h2></div>
            <div class="panel-note">${equityNote}</div>
            ${equity}
            ${kind === "stocks" ? `<div class="panel-note">Cumulative dollars per share</div>${perShare}` : ""}
          </section>
          <section class="panel">
            <div class="panel-head"><h2>Win / loss</h2></div>
            ${renderWinLoss(pack.summary)}
          </section>
        </div>
        <section class="panel">
          <div class="panel-head"><h2>Alerts</h2><span class="panel-updated">${sorted.length} shown</span></div>
          ${renderFilters(kind, pack.alerts)}
          ${table}
        </section>
      </div>`;
    bindFilters(kind);
    bindSort(kind);
    bindAlertClicks();
  }


  function formatCount(n) {
    if (n == null || !Number.isFinite(toNum(n))) return "—";
    const v = toNum(n);
    const abs = Math.abs(v);
    if (abs >= 1e9) return (v / 1e9).toFixed(abs >= 1e10 ? 1 : 2).replace(/\.0$/, "") + "B";
    if (abs >= 1e6) return (v / 1e6).toFixed(abs >= 1e7 ? 1 : 2).replace(/\.0$/, "") + "M";
    if (abs >= 1e3) return (v / 1e3).toFixed(abs >= 1e4 ? 1 : 2).replace(/\.0$/, "") + "K";
    return Math.round(v).toLocaleString("en-US");
  }

  function formatFloatM(n) {
    if (n == null || !Number.isFinite(toNum(n))) return "—";
    const v = toNum(n);
    if (v >= 10) return v.toFixed(1).replace(/\.0$/, "") + "M";
    if (v >= 1) return v.toFixed(2).replace(/0$/, "").replace(/\.0$/, "") + "M";
    if (v >= 0.01) return v.toFixed(2) + "M";
    return v.toFixed(3) + "M";
  }

  function formatRvol(n) {
    if (n == null || !Number.isFinite(toNum(n))) return "—";
    const v = toNum(n);
    if (v >= 100) return v.toFixed(0) + "x";
    if (v >= 10) return v.toFixed(1).replace(/\.0$/, "") + "x";
    return v.toFixed(2).replace(/0$/, "").replace(/\.0$/, "") + "x";
  }

  function formatStockPx(n) {
    if (n == null || !Number.isFinite(toNum(n))) return "—";
    const v = toNum(n);
    if (v >= 1) return "$" + v.toFixed(2);
    if (v >= 0.1) return "$" + v.toFixed(3);
    return "$" + v.toFixed(4);
  }

  function formatMagPx(n, futures) {
    if (n == null || !Number.isFinite(toNum(n))) return "—";
    const v = toNum(n);
    if (futures || Math.abs(v) >= 1000) {
      return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    return formatStockPx(v);
  }

  function m7ChgClass(n) {
    if (n == null || !Number.isFinite(toNum(n)) || toNum(n) === 0) return "m7-flat";
    return toNum(n) > 0 ? "m7-up" : "m7-down";
  }

  function m7SessionLabel(s) {
    if (s === "premarket") return "Premarket";
    if (s === "after-hours") return "After-hours";
    if (s === "regular") return "Regular";
    if (s === "futures") return "Futures";
    if (s === "overnight") return "After-hours";
    return s || "";
  }

  function newsBlock(n, extraNote) {
    if (!n || !n.headline) return `<span class="mute">—</span>`;
    const headline = n.url
      ? `<a href="${escapeHtml(n.url)}" target="_blank" rel="noopener noreferrer" class="fp-headline">${escapeHtml(n.headline)}</a>`
      : `<span class="fp-headline">${escapeHtml(n.headline)}</span>`;
    const meta = [];
    if (n.source) meta.push(n.source);
    if (n.timeET) meta.push(n.timeET);
    const metaHtml = meta.length ? `<div class="fp-news-meta mute">${escapeHtml(meta.join(" · "))}</div>` : "";
    const note = extraNote ? `<div class="fp-news-meta mute">${escapeHtml(extraNote)}</div>` : "";
    return `<div class="fp-news">${headline}${metaHtml}${note}</div>`;
  }

  function m7LevelsCell(row) {
    const lv = row && row.levels;
    if (!lv) return `<span class="mute">—</span>`;
    const parts = [];
    const pd = [];
    if (lv.priorHigh != null) pd.push("H " + formatMagPx(lv.priorHigh));
    if (lv.priorLow != null) pd.push("L " + formatMagPx(lv.priorLow));
    if (lv.priorClose != null) pd.push("C " + formatMagPx(lv.priorClose));
    if (pd.length) parts.push(`<div>Pd ${escapeHtml(pd.join("  "))}</div>`);
    if (lv.extHigh != null && lv.extLow != null) {
      const lab = lv.extLabel === "premarket" ? "PM" : (lv.extLabel === "after-hours" ? "AH" : (lv.extLabel || "Ext"));
      parts.push(`<div>${escapeHtml(lab)} ${escapeHtml(formatMagPx(lv.extLow))}–${escapeHtml(formatMagPx(lv.extHigh))}</div>`);
    }
    const piv = (lv.pivots || []).filter((item) => item && item.level != null);
    if (piv.length) {
      parts.push(`<div class="mute">${escapeHtml(piv.map((item) => (item.name || "P") + " " + formatMagPx(item.level)).join("  ·  "))}</div>`);
    }
    if (!parts.length) return `<span class="mute">—</span>`;
    return `<div class="m7-levels">${parts.join("")}</div>`;
  }


  const WEBULL_KNOWN_EXCHANGE = {
    TSLA: "NasdaqGS",
    AAPL: "NasdaqGS",
    MSFT: "NasdaqGS",
    AMZN: "NasdaqGS",
    GOOGL: "NasdaqGS",
    GOOG: "NasdaqGS",
    META: "NasdaqGS",
    NVDA: "NasdaqGS",
    QQQ: "NasdaqGM",
    SPY: "NYSEArca",
    // Options Flow universe (Webull "Options" watchlist exchanges)
    CRWV: "NasdaqGS", AMD: "NasdaqGS", NFLX: "NasdaqGS", MSTR: "NasdaqGS", ARM: "NasdaqGS",
    UNH: "NYSE", PLTR: "NasdaqGS", COIN: "NasdaqGS", ORCL: "NYSE", MU: "NasdaqGS",
    MRVL: "NasdaqGS", DELL: "NYSE", HOOD: "NasdaqGS", INTC: "NasdaqGS", IWM: "NYSEArca",
    LMT: "NYSE", LULU: "NasdaqGS", IREN: "NasdaqGS", ALAB: "NasdaqGS", QCOM: "NasdaqGS",
    CRM: "NYSE", CRCL: "NYSE", RKLB: "NasdaqGS", DDOG: "NasdaqGS", IBM: "NYSE",
    HUBS: "NYSE", FTNT: "NasdaqGS", SKHY: "NasdaqGS", SPCX: "NasdaqGS", NET: "NYSE",
    OKTA: "NasdaqGS", ZS: "NasdaqGS", PANW: "NasdaqGS", SAIL: "NasdaqGS", NOW: "NYSE",
    CRWD: "NasdaqGS", GLW: "NYSE", SMCI: "NasdaqGS", NBIS: "NasdaqGS", BE: "NYSE",
    AVGO: "NasdaqGS", SNDK: "NasdaqGS",
  };

  function webullExchangeSlug(exchange) {
    if (!exchange) return null;
    const key = String(exchange).trim().toLowerCase().replace(/[^a-z0-9]/g, "");
    const map = {
      nms: "nasdaq",
      ngm: "nasdaq",
      ncm: "nasdaq",
      nas: "nasdaq",
      nasdaq: "nasdaq",
      nasdaqgs: "nasdaq",
      nasdaqgm: "nasdaq",
      nasdaqcm: "nasdaq",
      nasdaqglobalselect: "nasdaq",
      nasdaqglobalmarket: "nasdaq",
      nasdaqcapitalmarket: "nasdaq",
      nyq: "nyse",
      nys: "nyse",
      nyse: "nyse",
      pcx: "nysearca",
      nya: "nysearca",
      arca: "nysearca",
      nysearca: "nysearca",
      ase: "amex",
      amx: "amex",
      amex: "amex",
      nyseamerican: "amex",
      nyseamex: "amex",
      nysemkt: "amex",
      bts: "bats",
      bats: "bats",
      bzx: "bats",
      cboe: "bats",
      cboeus: "bats",
      cboebzx: "bats",
      cboebats: "bats",
      pnk: "otcmkts",
      oqb: "otcmkts",
      oqx: "otcmkts",
      obb: "otcmkts",
      otc: "otcmkts",
      otcmkts: "otcmkts",
      otcmarkets: "otcmkts",
      otcmarketsotcpk: "otcmkts",
      otcmarketsotcqb: "otcmkts",
      otcmarketsotcqx: "otcmkts",
      otcpk: "otcmkts",
      otcqb: "otcmkts",
      otcqx: "otcmkts",
      otherotc: "otcmkts",
    };
    return map[key] || null;
  }

  function webullQuoteUrl(symbol, exchange) {
    const ticker = String(symbol || "").trim();
    if (!ticker) return "https://www.webull.com/quote";
    if (ticker.includes("=") || ticker.startsWith("^")) {
      return "https://www.webull.com/quote?search=" + encodeURIComponent(ticker);
    }
    const slug = ticker.replace(/\./g, "-").toLowerCase();
    const exch = webullExchangeSlug(exchange) || webullExchangeSlug(WEBULL_KNOWN_EXCHANGE[ticker.toUpperCase()]);
    if (exch && slug) return "https://www.webull.com/quote/" + exch + "-" + encodeURIComponent(slug);
    return "https://www.webull.com/quote?search=" + encodeURIComponent(ticker);
  }

  function rowQuoteExchange(row) {
    const sym = String((row && (row.symbol || row.ticker)) || "").toUpperCase();
    if (row && row.exchange) return row.exchange;
    const pack = sym && state.charts ? state.charts[sym] : null;
    if (pack && pack.exchange) return pack.exchange;
    return WEBULL_KNOWN_EXCHANGE[sym] || null;
  }

  function tickerQuoteLink(symbol, exchange, label) {
    const text = label || symbol || "";
    const href = webullQuoteUrl(symbol, exchange);
    if (!href) return escapeHtml(text);
    return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" class="fp-sym" title="Open ${escapeHtml(String(symbol || text))} on Webull">${escapeHtml(text)}</a>`;
  }

  function m7Row(row, i) {
    const pxLab = (row.priceLabel && row.priceLabel !== "regular")
      ? `<div class="m7-px-lab mute">${escapeHtml(m7SessionLabel(row.priceLabel) + (row.priceAsOfET ? " · " + row.priceAsOfET : ""))}</div>`
      : (row.priceAsOfET ? `<div class="m7-px-lab mute">${escapeHtml(row.priceAsOfET)}</div>` : "");
    const rvolCls = "num m7-rvol" + (row.rvolHighlight ? " m7-rvol-hot" : "");
    const rvolTitle = row.rvol == null
      ? "No usable Webull or cached same-window volume"
      : ((row.rvolSource === "webull" ? "Webull same-window RVOL" : "Cached same-window RVOL") + (row.rvolLabel ? " (" + row.rvolLabel + ")" : ""));
    return `<tr class="m7-row${i === 0 ? " m7-strong" : ""}">
      <td class="num m7-rank">${i + 1}</td>
      <td class="m7-ticker">
        ${tickerQuoteLink(row.symbol, rowQuoteExchange(row))}
        <div class="fp-name mute">${escapeHtml(row.name || "")}</div>
      </td>
      <td class="num m7-px"><div class="mono">${escapeHtml(formatMagPx(row.price))}</div>${pxLab}</td>
      <td class="num ${m7ChgClass(row.changePct)}">${escapeHtml(formatPct(row.changePct))}</td>
      <td class="${rvolCls}" title="${escapeHtml(rvolTitle)}">${escapeHtml(row.rvol == null ? "—" : formatRvol(row.rvol))}</td>
      <td class="fp-news-td">${newsBlock(row.news)}</td>
      <td class="m7-lv-td">${m7LevelsCell(row)}</td>
    </tr>`;
  }

  function m7ContextCard(row) {
    const sym = row.displaySymbol || row.symbol;
    const ext = (row.priceLabel && row.priceLabel !== "regular")
      ? `<div class="m7-px-lab mute">${escapeHtml(m7SessionLabel(row.priceLabel))}</div>`
      : "";
    return `<div class="m7-ctx-card">
      <div class="m7-ctx-sym mute">${escapeHtml(sym)}</div>
      <div class="m7-ctx-px mono">${escapeHtml(formatMagPx(row.price, row.symbol === "NQ=F"))}</div>
      <div class="m7-ctx-chg ${m7ChgClass(row.changePct)}">${escapeHtml(formatPct(row.changePct))}</div>
      <div class="m7-ctx-rvol${row.rvolHighlight ? " m7-rvol-hot" : " mute"}">RVOL ${escapeHtml(row.rvol == null ? "—" : formatRvol(row.rvol))}</div>
      ${ext}
    </div>`;
  }

  function renderMag7() {
    const data = state.mag7;
    const asOf = data && data.asOfET ? data.asOfET : null;
    const err = state.mag7Err;
    const stampBits = [];
    if (asOf) stampBits.push("SNAPSHOT as of " + asOf);
    else stampBits.push("SNAPSHOT");
    if (data && data.windowLabel) stampBits.push(data.windowLabel);
    if (err) stampBits.push("error: " + err);
    const headTitle = data && data.strongest && data.weakest
      ? `Scoreboard  ·  ${data.strongest} strongest, ${data.weakest} weakest`
      : "Scoreboard";
    let note = "Teal-cyan is up, white is down. Key levels are prior-day high / low / close, the premarket or after-hours range, and the nearest floor pivots.";
    const rvol = data && data.rvol;
    if (rvol) {
      note += " RVOL: " + (rvol.source || "—");
      if (rvol.window) note += " (" + rvol.window + ")";
      if (rvol.asOfET) note += ", as of " + rvol.asOfET;
      note += ".";
    }
    let body;
    if (!data && err) {
      body = `<div class="empty">Could not load the Mag 7 snapshot${asOf ? " (last as of " + escapeHtml(asOf) + ")" : ""}. ${escapeHtml(err)}</div>`;
    } else if (!data || !(data.names || []).length) {
      body = `<div class="empty">No Mag 7 prints in this snapshot${asOf ? " as of " + escapeHtml(asOf) : ""}.</div>`;
    } else {
      const ctx = (data.context || []).length
        ? `<div class="m7-context">${data.context.map((row) => m7ContextCard(row)).join("")}</div>`
        : "";
      body = `${ctx}<div class="fp-table-wrap"><table class="data m7-table static-rows">
        <thead><tr>
          <th class="num">#</th><th>Name</th><th class="num">Last</th><th class="num">Change</th>
          <th class="num">RVOL</th><th>News</th><th>Levels</th>
        </tr></thead>
        <tbody>${data.names.map((row, i) => m7Row(row, i)).join("")}</tbody>
      </table></div>`;
    }
    const disclaimer = data && data.disclaimer
      ? `<p class="page-lead fp-disclaimer">${escapeHtml(data.disclaimer)}</p>`
      : "";
    workspace().innerHTML = `<div class="stack" style="max-width:1280px">
      <div>
        <h1 class="page-head">Mag 7</h1>
        <p class="page-lead">Magnificent 7 scoreboard from the Before the Bell brief: AAPL, MSFT, GOOGL, AMZN, META, NVDA and TSLA, ranked strongest to weakest, with SPY, QQQ and Nasdaq 100 futures for context. Last price uses premarket or after-hours prints when those sessions are open (or the last extended print after the close), percent is versus the prior regular close, and RVOL is the same clock window versus the prior 10 sessions. RVOL of 1.5× or more is highlighted. This is a snapshot, not a live feed.</p>
      </div>
      <section class="panel">
        <div class="panel-head">
          <h2>${escapeHtml(headTitle)}</h2>
          <span class="pill snap">Snapshot</span>
          <span class="panel-updated">${escapeHtml(stampBits.join(" · "))}</span>
        </div>
        <div class="panel-note">${escapeHtml(note)}</div>
        <div class="panel-body">${body}</div>
      </section>
      ${disclaimer}
    </div>`;
  }

  function pillarLabels() {
    return [
      { id: "demand", short: "Demand" },
      { id: "rvol", short: "RVOL" },
      { id: "news", short: "News" },
      { id: "price", short: "Price" },
      { id: "float", short: "Float" },
    ];
  }

  function pillarChips(row) {
    const pillars = row.pillars || {};
    return `<span class="fp-chips">${pillarLabels().map((item) => {
      const ok = !!pillars[item.id];
      return `<span class="chip ${ok ? "gate-ok" : "gate-bad"}" title="${escapeHtml(item.short + (ok ? " passed" : " missed"))}">${escapeHtml(item.short)}</span>`;
    }).join("")}</span>`;
  }

  function stageChip(row) {
    const stage = row && row.stage ? row.stage : {};
    const short = stage.shortLabel || stage.label;
    if (!short) return `<span class="mute">—</span>`;
    const n = stage.dayCount;
    let cls = "move-unknown";
    if (n === 1) cls = "move-day1";
    else if (n === 2 || n === 3) cls = "move-day23";
    else if (n >= 4) cls = "move-day4";
    const bits = [stage.label || short, stage.basis].filter(Boolean);
    return `<span class="chip ${cls}" title="${escapeHtml(bits.join(" — "))}">${escapeHtml(short)}</span>`;
  }

  function reverseSplitChip(row) {
    const rs = row && row.reverseSplit ? row.reverseSplit : {};
    const short = rs.shortLabel || rs.label;
    if (!short) return `<span class="mute">—</span>`;
    let cls = "rs-unknown";
    if (rs.recent === true) cls = "rs-yes";
    else if (rs.recent === false) cls = "rs-no";
    const bits = [rs.label || short, rs.basis].filter(Boolean);
    return `<span class="chip ${cls}" title="${escapeHtml(bits.join(" — "))}">${escapeHtml(short)}</span>`;
  }

  function sma200Chip(row) {
    const sma = row && row.sma200 ? row.sma200 : {};
    const short = sma.shortLabel || sma.label;
    if (!short) return `<span class="mute">—</span>`;
    let cls = "sma-na";
    const rel = sma.relation || (sma.available && sma.above === true ? "above" : sma.available && sma.above === false ? "below" : "");
    if (sma.available && rel === "above") cls = "sma-above";
    else if (sma.available && rel === "below") cls = "sma-below";
    else if (sma.available && rel === "at") cls = "sma-at";
    const bits = [sma.label || short, sma.basis].filter(Boolean);
    return `<span class="chip ${cls}" title="${escapeHtml(bits.join(" — "))}">${escapeHtml(short)}</span>`;
  }

  function resistanceChip(row) {
    const res = row && row.resistance ? row.resistance : {};
    const short = res.shortLabel || res.label;
    if (!short) return `<span class="mute">—</span>`;
    let cls = "res-unknown";
    if (res.kind === "at-highs") cls = "res-highs";
    else if (res.available && (res.kind === "swing-high" || res.kind === "52-week-high")) cls = "res-level";
    const bits = [res.label || short, res.basis].filter(Boolean);
    return `<span class="chip ${cls}" title="${escapeHtml(bits.join(" — "))}">${escapeHtml(short)}</span>`;
  }

  // ---------------------------------------------------------------- Strong-close & Day 2-3 continuation helpers
  function fmtShortDate(isoDate) {
    if (!isoDate) return "—";
    const parts = String(isoDate).split("-");
    if (parts.length !== 3) return isoDate;
    const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
    const m = parseInt(parts[1], 10);
    const d = parseInt(parts[2], 10);
    return (months[m - 1] || parts[1]) + " " + d;
  }

  function contStrongCloseBadge(cont) {
    if (!cont) return "";
    const loc = Math.round(Number(cont.rangeLocPct || 0));
    const rngTitle = "Range location " + loc + "% (" + formatStockPx(cont.dayLow) + "–" + formatStockPx(cont.dayHigh) + ")";
    if (cont.strongClose) {
      return `<span class="chip sc-strong" title="${escapeHtml(rngTitle)}">${escapeHtml(cont.strongCloseLabel || "Strong close")} · ${loc}%</span>`;
    }
    const cls = loc < 35 ? "sc-range sc-faded" : "sc-range mute";
    return `<span class="${cls}" title="${escapeHtml(rngTitle)}">${loc}% of range</span>`;
  }

  function contRatingChip(cont) {
    if (!cont) return "";
    const r = String(cont.rating || "WATCH").toUpperCase();
    const cls = r === "GOOD" ? "sc-good" : (r === "WEAK" ? "sc-weak" : "sc-watch");
    const dayTxt = cont.dayCount >= 4 ? "Day " + cont.dayCount : "Day " + (cont.dayCount || 1);
    return `<span class="chip ${cls}" title="Day 2/3 continuation rating">${escapeHtml(dayTxt)} · ${escapeHtml(r)}</span>`;
  }

  function contCell(row) {
    const cont = row && row.continuation;
    if (!cont) return `<span class="mute">—</span>`;
    const reasons = (cont.reasons || []).slice(0, 3).join(" · ");
    return `<div class="sc-wrap">
      <div class="sc-top">${contStrongCloseBadge(cont)} ${contRatingChip(cont)}</div>
      ${reasons ? `<div class="sc-reasons">${escapeHtml(reasons)}</div>` : ""}
    </div>`;
  }

  function contSourceBadges(sources) {
    const list = Array.isArray(sources) ? sources : [];
    return list.map((s) => {
      if (s === "lowfloat") return `<span class="chip sc-src-lf">Low Float</span>`;
      if (s === "pillars") return `<span class="chip sc-src-fp">5 Pillars</span>`;
      return `<span class="chip">${escapeHtml(s)}</span>`;
    }).join(" ");
  }

  function carryStatusOf(x) {
    return (x && x.carryStatus) || "strong";
  }

  function carryStatusBadge(x) {
    const st = carryStatusOf(x);
    if (st === "strong") return "";
    const label = x.carryLabel || "";
    if (st === "reclaim-watch") {
      return `<span class="chip co-reclaim" title="Pulled back below the Day-1 low but not collapsed; watching for a reclaim of the Day-1 low (${formatStockPx((x.continuation || {}).surgeLow)})">Reclaim watch · ${escapeHtml(label)}</span>`;
    }
    if (st === "pullback-watch") {
      return `<span class="chip co-pullback" title="Rated WEAK after the surge but still above the Day-1 low and not collapsed">Pullback watch · ${escapeHtml(label)}</span>`;
    }
    if (st === "reclaimed") {
      return `<span class="chip co-reclaimed" title="${escapeHtml(label)}">Reclaimed D1 low</span>`;
    }
    return "";
  }

  function carryOverData() {
    const lf = state.lowFloat;
    const fp = state.fivePillars;
    const lfOk = lf && Array.isArray(lf.carryOver);
    const fpOk = fp && Array.isArray(fp.carryOver);
    if (lfOk && fpOk) {
      const a = String(lf.continuationAsOfET || "");
      const b = String(fp.continuationAsOfET || "");
      // Both files carry the same list; prefer the more recently enriched copy when they differ.
      return (lf.carryOver.length === fp.carryOver.length || a === b) ? lf : fp;
    }
    return lfOk ? lf : (fpOk ? fp : (lf || fp || null));
  }

  function renderCarryOverTab() {
    const data = carryOverData();
    const err = !data ? (state.lowFloatErr || state.fivePillarsErr || "") : "";
    workspace().innerHTML = `<div class="stack" style="max-width:1240px">
      <div>
        <h1 class="page-head">Carry-Over Watch List</h1>
        <p class="page-lead">Runners flagged by the Low Float and 5 Pillars scans this week and last week. "Still strong" names are holding up after their surge. Names that pulled back on Day 2 or later stay on as Day 3+ reclaim or pullback candidates unless they fully collapsed, so a Day 3 surge like JUNS on Dec 22 is easier to spot. The same list also appears at the bottom of the Low Float and 5 Pillars tabs. Informational only; no orders are placed.</p>
      </div>
      ${data ? renderCarryOverSection(data, "carryover") : `<section class="panel"><div class="panel-body"><div class="empty">Carry-over data is not loaded yet${err ? ": " + escapeHtml(err) : "."}</div></div></section>`}
    </div>`;
    bindCarryOverFilters("carryover");
  }

  function renderCarryOverSection(data, tabKey) {
    const all = (data && Array.isArray(data.carryOver)) ? data.carryOver : [];
    const meta = (data && data.carryOverMeta) || {};
    const filter = (state.carryOverFilter && state.carryOverFilter[tabKey]) || "all";
    const dedicated = tabKey === "carryover";
    const srcKey = tabKey === "lowfloat" ? "lowfloat" : "pillars";
    const srcLabel = tabKey === "lowfloat" ? "Low Float" : "5 Pillars";

    const goodCount = all.filter((x) => x.continuation && x.continuation.rating === "GOOD").length;
    const scCount = all.filter((x) => x.continuation && x.continuation.strongClose).length;
    const thisWkCount = all.filter((x) => x.weekBucket === "this-week").length;
    const lastWkCount = all.filter((x) => x.weekBucket === "last-week").length;
    const srcCount = all.filter((x) => (x.sources || []).includes(srcKey)).length;
    const lfCount = all.filter((x) => (x.sources || []).includes("lowfloat")).length;
    const fpCount = all.filter((x) => (x.sources || []).includes("pillars")).length;
    const reclaimCount = all.filter((x) => ["reclaim-watch", "pullback-watch", "reclaimed"].includes(carryStatusOf(x))).length;
    const strongCount = all.filter((x) => x.continuation && x.continuation.stillStrong).length;

    const filtered = all.filter((x) => {
      if (filter === "good") return x.continuation && x.continuation.rating === "GOOD";
      if (filter === "strong") return x.continuation && x.continuation.strongClose;
      if (filter === "this-week") return x.weekBucket === "this-week";
      if (filter === "last-week") return x.weekBucket === "last-week";
      if (filter === "scan") return (x.sources || []).includes(srcKey);
      if (filter === "src-lowfloat") return (x.sources || []).includes("lowfloat");
      if (filter === "src-pillars") return (x.sources || []).includes("pillars");
      if (filter === "reclaim") return ["reclaim-watch", "pullback-watch", "reclaimed"].includes(carryStatusOf(x));
      return true;
    });

    const isIntraday = all.some((x) => x.continuation && x.continuation.barPhase === "intraday");
    const scFilterLabel = isIntraday ? "Near Highs" : "Strong Close";

    const pills = [
      ["all", "All (" + all.length + ")"],
      ["good", "GOOD (" + goodCount + ")"],
      ["reclaim", "Reclaim Watch (" + reclaimCount + ")"],
      ["strong", scFilterLabel + " (" + scCount + ")"],
      ...(dedicated
        ? [["src-lowfloat", "Low Float (" + lfCount + ")"], ["src-pillars", "5 Pillars (" + fpCount + ")"]]
        : [["scan", srcLabel + " (" + srcCount + ")"]]),
      ["this-week", "This Week (" + thisWkCount + ")"],
      ["last-week", "Last Week (" + lastWkCount + ")"],
    ].map(([id, label]) =>
      `<button type="button" class="co-pill${filter === id ? " active" : ""}" data-co-tab="${tabKey}" data-co-filter="${id}">${escapeHtml(label)}</button>`
    ).join("");

    const winLabel = (meta.windowStart && meta.windowEnd)
      ? fmtShortDate(meta.windowStart) + " – " + fmtShortDate(meta.windowEnd)
      : "This week & last week";
    const stampBits = [
      strongCount + " still strong" + (meta.totalTracked ? " of " + meta.totalTracked + " tracked" : ""),
      winLabel,
    ];
    if (meta.asOfET) stampBits.push("bars as of " + meta.asOfET);

    let body;
    if (!all.length) {
      body = `<div class="empty">No runners from this week or last week currently meet the "still strong" carry-over criteria.</div>`;
    } else if (!filtered.length) {
      body = `<div class="empty">No carry-over names match this filter. Try "All".</div>`;
    } else {
      const desktopRows = filtered.map((x) => {
        const c = x.continuation || {};
        const st = carryStatusOf(x);
        const rowCls = [c.strongClose ? "sc-strong-row" : "", st === "reclaim-watch" || st === "pullback-watch" ? "co-watch-row" : ""].filter(Boolean).join(" ");
        const wkTag = x.weekBucket === "this-week" ? "This wk" : "Last wk";
        const reasons = (c.reasons || []).slice(0, 3).join(" · ");
        const stBadge = carryStatusBadge(x);
        return `<tr class="${rowCls}">
          <td class="fp-ticker">
            ${tickerQuoteLink(x.ticker, x.exchange)}
            <div class="fp-name mute">${escapeHtml(x.name || "")}</div>
            <div class="sc-src-row">${contSourceBadges(x.sources)}</div>
            ${stBadge ? `<div class="sc-src-row">${stBadge}</div>` : ""}
          </td>
          <td class="sc-date">
            <div>${escapeHtml(fmtShortDate(x.firstFlaggedDate))}</div>
            <div class="mute" style="font-size:11px">${wkTag}</div>
          </td>
          <td class="num">${escapeHtml(formatStockPx(x.price))}</td>
          <td class="num ${pnlClass(x.dayChangePct)}">${escapeHtml(formatPct(x.dayChangePct))}</td>
          <td class="num ${pnlClass(c.vsPreSurgePct)}" title="Change vs pre-surge close (${formatStockPx(c.preSurgeClose)})">${escapeHtml(formatPct(c.vsPreSurgePct))}</td>
          <td class="num mute" title="Distance from multi-day run high (${formatStockPx(c.runHigh)})">${escapeHtml(formatPct(c.fromRunHighPct))}</td>
          <td class="sc-hold"><span class="chip">${escapeHtml(c.holdingStatus || "—")}</span></td>
          <td class="sc-cell">
            <div class="sc-wrap">
              <div class="sc-top">${contStrongCloseBadge(c)} ${contRatingChip(c)}</div>
              ${reasons ? `<div class="sc-reasons">${escapeHtml(reasons)}</div>` : ""}
            </div>
          </td>
        </tr>`;
      }).join("");

      const mobileCards = filtered.map((x) => {
        const c = x.continuation || {};
        const stM = carryStatusOf(x);
        const cardCls = (c.strongClose ? " sc-strong-card" : "") + (stM === "reclaim-watch" || stM === "pullback-watch" ? " co-watch-card" : "");
        const stBadgeM = carryStatusBadge(x);
        const wkTag = x.weekBucket === "this-week" ? "This wk" : "Last wk";
        const reasons = (c.reasons || []).slice(0, 3).join(" · ");
        return `<article class="lf-card co-card${cardCls}">
          <div class="lf-card-top">
            <div>
              ${tickerQuoteLink(x.ticker, x.exchange)}
              <div class="fp-name mute">${escapeHtml(x.name || "")}</div>
            </div>
            <div class="lf-card-flags">
              ${contRatingChip(c)}
              <div class="mute lf-flagged">${escapeHtml(fmtShortDate(x.firstFlaggedDate))} · ${wkTag}</div>
            </div>
          </div>
          <div class="lf-card-px">
            <span class="mono">${escapeHtml(formatStockPx(x.price))}</span>
            <span class="${pnlClass(x.dayChangePct)}">${escapeHtml(formatPct(x.dayChangePct))} today</span>
            <span class="co-sub-pct ${pnlClass(c.vsPreSurgePct)}">${escapeHtml(formatPct(c.vsPreSurgePct))} run</span>
          </div>
          <div class="fp-chips">
            ${stBadgeM}
            ${contStrongCloseBadge(c)}
            <span class="chip">${escapeHtml(c.holdingStatus || "—")}</span>
            ${contSourceBadges(x.sources)}
          </div>
          ${reasons ? `<div class="sc-reasons" style="margin-top:6px">${escapeHtml(reasons)}</div>` : ""}
        </article>`;
      }).join("");

      body = `<div class="co-filters">${pills}</div>
        <div class="fp-table-wrap co-desktop"><table class="data fp-table static-rows">
          <thead><tr>
            <th>Ticker</th><th>Flagged</th><th class="num">Price</th><th class="num">Today</th>
            <th class="num">Vs Pre-Surge</th><th class="num">Off Peak</th><th>Structure</th><th>Close / Day 2–3</th>
          </tr></thead>
          <tbody>${desktopRows}</tbody>
        </table></div>
        <div class="lf-cards co-mobile">${mobileCards}</div>`;
    }

    const note = "Carry-over runners from this week and last week that are still holding strong: above Day-1 surge low, still at least +15% above pre-surge close, within 35% of the run high, not rated WEAK, and either above Day-1 midpoint, in the upper half of today's range, or green today. Runners that pulled back on Day 2 or later stay on instead of dropping off, unless they fully collapsed (closed at or below the pre-surge close, or down 65%+ from the run high): \"Reclaim watch\" = below the Day-1 low, a possible Day 3+ reclaim; \"Pullback watch\" = rated WEAK but still above the Day-1 low; \"Reclaimed D1 low\" = got back above the Day-1 low after breaking it. Use the Reclaim Watch filter to see them. Strong close / Near highs = top 25% of the day's range (≥ 75%) and up ≥ +3%.";
    return `<section class="panel">
      <div class="panel-head">
        <h2>Carry-Over Watch List — This Week &amp; Last Week</h2>
        <span class="pill snap">${strongCount} still strong</span>
        ${reclaimCount ? `<span class="pill co-reclaim-pill">${reclaimCount} reclaim / pullback watch</span>` : ""}
        <span class="panel-updated">${escapeHtml(stampBits.join(" · "))}</span>
      </div>
      <div class="panel-note">${escapeHtml(note)}</div>
      <div class="panel-body">${body}</div>
    </section>`;
  }

  function bindCarryOverFilters(tabKey) {
    workspace().querySelectorAll(`button[data-co-tab="${tabKey}"]`).forEach((btn) => {
      btn.addEventListener("click", () => {
        state.carryOverFilter[tabKey] = btn.getAttribute("data-co-filter") || "all";
        render();
      });
    });
  }

  function fpNewsCell(row) {
    const extra = (row.pillars && row.pillars.news === false && row.news && row.news.headline)
      ? "Older than the prior close — not counted"
      : "";
    return newsBlock(row.news, extra);
  }

  function fpRow(row, near) {
    const pref = row.smallAccountPrice
      ? ` <span class="chip" title="Inside the $1.50–$6 small-account preference from the video, not a hard gate.">small-acct pref</span>`
      : "";
    const rvolTitle = row.rvolSource === "yahoo-50d"
      ? "Volume vs 50-day average (Yahoo Finance daily bars)"
      : (row.rvolSource === "finviz-avg" ? "Volume vs Finviz average volume (typically ~3 months); 50-day bars were unavailable" : "");
    const miss = (row.failed || []).map((id) => {
      const hit = pillarLabels().find((item) => item.id === id);
      return hit ? hit.short : id;
    }).join(", ");
    const last = near ? escapeHtml(miss || "—") : pillarChips(row);
    const scRow = row.continuation && row.continuation.strongClose ? " sc-strong-row" : "";
    return `<tr class="${(near ? "fp-near" : "fp-hit") + scRow}">
      <td class="fp-ticker">
        ${tickerQuoteLink(row.ticker, rowQuoteExchange(row))}
        <div class="fp-name mute">${escapeHtml(row.name || "")}</div>${pref}
      </td>
      <td class="fp-stage">${stageChip(row)}</td>
      <td class="sc-cell">${contCell(row)}</td>
      <td class="fp-rs">${reverseSplitChip(row)}</td>
      <td class="num">${escapeHtml(formatStockPx(row.price))}</td>
      <td class="fp-sma">${sma200Chip(row)}</td>
      <td class="fp-res">${resistanceChip(row)}</td>
      <td class="num ${pnlClass(row.changePct)}">${escapeHtml(formatPct(row.changePct))}</td>
      <td class="num" title="${escapeHtml(rvolTitle)}">${escapeHtml(formatRvol(row.rvol))}</td>
      <td class="num">${escapeHtml(formatFloatM(row.floatMillion))}</td>
      <td class="num">${escapeHtml(formatCount(row.volume))}</td>
      <td class="fp-news-td">${fpNewsCell(row)}</td>
      <td class="fp-miss">${last}</td>
    </tr>`;
  }

  function fpTable(rows, near) {
    if (!rows.length) return "";
    return `<div class="fp-table-wrap"><table class="data fp-table static-rows">
      <thead><tr>
        <th>Ticker</th><th>Stage</th><th>Close / Day 2–3</th><th>R/S</th><th class="num">Price</th><th>200 SMA</th><th>Resistance</th><th class="num">Change</th><th class="num">RVOL</th>
        <th class="num">Float</th><th class="num">Volume</th><th>News</th><th>${near ? "Missed" : "Pillars"}</th>
      </tr></thead>
      <tbody>${rows.map((row) => fpRow(row, near)).join("")}</tbody>
    </table></div>`;
  }

  function renderFivePillars() {
    const data = state.fivePillars;
    const asOf = data && data.asOfET ? data.asOfET : null;
    const err = state.fivePillarsErr;
    const stampBits = [];
    if (asOf) stampBits.push("SNAPSHOT as of " + asOf);
    else stampBits.push("SNAPSHOT");
    if (data && data.session) stampBits.push(data.session);
    if (err) stampBits.push("error: " + err);
    const note = data && data.gates
      ? "Demand > 10% (video 6:08) · RVOL ≥ 5× 50-day avg (6:14, 50-day at 3:49) · News since the prior close (6:14) · Price $2–$20 (6:25) · Float under 20M shares (6:30). The $1.50–$6 small-account band is a preference, not a hard gate. Stage: Day 1 if the prior regular session was not up more than 10% and did not gap up more than 10%; Day 2/3 after one or two consecutive prior big-up days; Day 4+ if longer. R/S flags a reverse split in the past 12 months (ratio and date of the most recent one). 200 SMA is the daily 200-day average of completed regular-session closes, with the percent distance above or below the last price (n/a if fewer than 200 bars). Resistance is the nearest prior daily swing high (5-bar pivot) above the last price over the past year, or the 52-week high if none of those stand above price; At highs / none above means the last price is at or above all of those levels."
      : "Thresholds follow the five pillars spoken in the video.";
    const meets = (data && data.meets5) || [];
    let meetBody;
    if (!data && err) {
      meetBody = `<div class="empty">Could not load the 5 Pillars snapshot${asOf ? " (last as of " + escapeHtml(asOf) + ")" : ""}. ${escapeHtml(err)}</div>`;
    } else if (!meets.length) {
      meetBody = `<div class="empty">No US stocks met all five pillars as of ${escapeHtml(asOf || "the last snapshot")}. Near misses, if any, are listed below.</div>`;
    } else {
      meetBody = fpTable(meets, false);
    }
    const near = (data && data.nearMiss) || [];
    const nearBody = near.length
      ? fpTable(near, true)
      : `<div class="empty">No 4-out-of-5 names in this snapshot${asOf ? " as of " + escapeHtml(asOf) : ""}.</div>`;
    const disclaimer = data && data.disclaimer
      ? `<p class="page-lead fp-disclaimer">${escapeHtml(data.disclaimer)}</p>`
      : "";
    workspace().innerHTML = `<div class="stack" style="max-width:1240px">
      <div>
        <h1 class="page-head">5 Pillars</h1>
        <p class="page-lead">US-listed stocks that meet Ross Cameron's five pillars of stock selection from <a href="https://www.youtube.com/watch?v=su9N4hqxffM" target="_blank" rel="noopener noreferrer">this video</a>: up more than 10% on the day, relative volume at least 5× the 50-day average, a news catalyst since the prior regular close, a price between $2 and $20, and a float under 20 million shares. Each name is labeled as a Day 1 move, a Day 2 or Day 3 continuation, or Day 4+ extended, based on whether prior regular sessions closed up more than 10% or gapped up more than 10%. A reverse-split badge flags whether the stock had a reverse split in the past 12 months, with the ratio and date of the most recent one. The daily 200 SMA shows the 200-day average of completed regular-session closes and how far the last price sits above or below it (n/a if the name has fewer than 200 daily bars). Closest daily resistance is the nearest prior daily swing high (a 5-bar pivot) above the last price over the past year, falling back to the 52-week high, or At highs / none above when price is already at or above those levels. When a name has news, the headline, source, and time (ET) are shown. This is a snapshot, not a live scan.</p>
      </div>
      <section class="panel">
        <div class="panel-head">
          <h2>Meet all 5</h2>
          <span class="pill snap">Snapshot</span>
          <span class="panel-updated">${escapeHtml(stampBits.join(" · "))}</span>
        </div>
        <div class="panel-note">${escapeHtml(note)}</div>
        <div class="panel-body">${meetBody}</div>
      </section>
      <section class="panel">
        <div class="panel-head">
          <h2>Near miss — 4 of 5</h2>
          <span class="panel-updated">${near.length ? escapeHtml(String(near.length) + (near.length === 1 ? " name" : " names")) : ""}</span>
        </div>
        <div class="panel-note">In the video, several trades were still taken at 4 out of 5, usually when the missing pillar was news. The missed pillar is marked on each row.</div>
        <div class="panel-body">${nearBody}</div>
      </section>
      ${renderCarryOverSection(data, "pillars")}
      ${disclaimer}
    </div>`;
    bindCarryOverFilters("pillars");
  }


  function alertTypeChip(row) {
    const typ = String((row && row.alertType) || "");
    if (!typ) return `<span class="mute">—</span>`;
    let cls = "lf-type-new";
    if (typ === "NEW LEG") cls = "lf-type-leg";
    else if (typ === "NEWS NOW") cls = "lf-type-news";
    return `<span class="chip ${cls}">${escapeHtml(typ)}</span>`;
  }

  function lfNewsCell(row) {
    const news = row && row.news;
    if (!news || !news.headline) return `<span class="mute">NO NEWS</span>`;
    const extra = row.newsFresh === false ? "Older than the prior close — not a required gate" : "";
    return newsBlock(news, extra);
  }

  function lfRow(row) {
    const scCls = row.continuation && row.continuation.strongClose ? " sc-strong-row" : "";
    const faded = (row.stillPassing === false ? " lf-faded" : " fp-hit") + scCls;
    const note = row.floatNote === "shs out"
      ? ` <span class="chip" title="Finviz had no float; this is Yahoo shares outstanding, an upper bound on float.">shs out</span>`
      : "";
    const flagged = row.firstFlaggedET || "—";
    return `<tr class="${faded.trim()}">
      <td class="fp-ticker">
        ${tickerQuoteLink(row.ticker, rowQuoteExchange(row))}
        <div class="fp-name mute">${escapeHtml(row.name || "")}</div>${note}
      </td>
      <td class="lf-flagged mute">${escapeHtml(flagged)}</td>
      <td class="lf-type">${alertTypeChip(row)}</td>
      <td class="fp-stage">${stageChip(row)}</td>
      <td class="sc-cell">${contCell(row)}</td>
      <td class="fp-rs">${reverseSplitChip(row)}</td>
      <td class="num">${escapeHtml(formatStockPx(row.price))}</td>
      <td class="fp-sma">${sma200Chip(row)}</td>
      <td class="fp-res">${resistanceChip(row)}</td>
      <td class="num ${pnlClass(row.changePct)}">${escapeHtml(formatPct(row.changePct))}</td>
      <td class="num">${escapeHtml(formatRvol(row.rvol))}</td>
      <td class="num">${escapeHtml(formatFloatM(row.floatMillion))}</td>
      <td class="num">${escapeHtml(formatCount(row.volume))}</td>
      <td class="fp-news-td">${lfNewsCell(row)}</td>
    </tr>`;
  }

  function lfCard(row) {
    const note = row.floatNote === "shs out"
      ? ` <span class="chip" title="Finviz had no float; this is Yahoo shares outstanding, an upper bound on float.">shs out</span>`
      : "";
    const scCard = row.continuation && row.continuation.strongClose ? " sc-strong-card" : "";
    return `<article class="lf-card${(row.stillPassing === false ? " lf-faded" : "") + scCard}">
      <div class="lf-card-top">
        <div>
          ${tickerQuoteLink(row.ticker, rowQuoteExchange(row))}
          <div class="fp-name mute">${escapeHtml(row.name || "")}</div>${note}
        </div>
        <div class="lf-card-flags">
          ${alertTypeChip(row)}
          <div class="mute lf-flagged">${escapeHtml(row.firstFlaggedET || "—")}</div>
        </div>
      </div>
      <div class="lf-card-px">
        <span class="mono">${escapeHtml(formatStockPx(row.price))}</span>
        <span class="${pnlClass(row.changePct)}">${escapeHtml(formatPct(row.changePct))}</span>
      </div>
      <div class="lf-card-meta mute">Float ${escapeHtml(formatFloatM(row.floatMillion))} · RVOL ${escapeHtml(formatRvol(row.rvol))} · Vol ${escapeHtml(formatCount(row.volume))}</div>
      <div class="fp-chips">
        ${stageChip(row)}
        ${reverseSplitChip(row)}
        ${sma200Chip(row)}
        ${resistanceChip(row)}
      </div>
      ${row.continuation ? `<div class="lf-card-cont">${contCell(row)}</div>` : ""}
      <div class="lf-card-news">${lfNewsCell(row)}</div>
    </article>`;
  }

  function renderLowFloat() {
    const data = state.lowFloat;
    const asOf = data && data.asOfET ? data.asOfET : null;
    const err = state.lowFloatErr;
    const stampBits = [];
    if (data && data.testData && data.testDataNote) stampBits.push(data.testDataNote);
    else if (asOf) stampBits.push("SNAPSHOT as of " + asOf);
    else stampBits.push("SNAPSHOT");
    if (data && data.sessionLabel) stampBits.push(data.sessionLabel);
    if (err) stampBits.push("error: " + err);
    const sort = state.sort.lowfloat;
    const hits = sortAlerts((data && data.hits) || [], sort);
    let body;
    if (!data && err) {
      body = `<div class="empty">Could not load the Low Float snapshot${asOf ? " (last as of " + escapeHtml(asOf) + ")" : ""}. ${escapeHtml(err)}</div>`;
    } else if (!hits.length) {
      body = `<div class="empty">No low-float momentum hits as of ${escapeHtml(asOf || "the last snapshot")}. The scanner runs weekdays 7–11 AM ET and stays quiet when nothing qualifies.</div>`;
    } else {
      const table = `<div class="fp-table-wrap lf-desktop"><table class="data fp-table static-rows">
        <thead><tr>
          ${th("Ticker", "ticker", sort)}
          ${th("First flagged", "firstFlaggedISO", sort)}
          ${th("Type", "alertType", sort)}
          ${th("Stage", "stage.shortLabel", sort)}
          ${th("Close / Day 2–3", "continuation.rangeLocPct", sort)}
          ${th("R/S", "reverseSplit.shortLabel", sort)}
          ${th("Price", "price", sort, "num")}
          ${th("200 SMA", "sma200.shortLabel", sort)}
          ${th("Resistance", "resistance.shortLabel", sort)}
          ${th("Change", "changePct", sort, "num")}
          ${th("RVOL", "rvol", sort, "num")}
          ${th("Float", "floatMillion", sort, "num")}
          ${th("Volume", "volume", sort, "num")}
          ${th("News", "news.headline", sort)}
        </tr></thead>
        <tbody>${hits.map((row) => lfRow(row)).join("")}</tbody>
      </table></div>`;
      const cards = `<div class="lf-cards lf-mobile">${hits.map((row) => lfCard(row)).join("")}</div>`;
      body = table + cards;
    }
    const gates = data && data.gates
      ? `Price $1–$25 · Float under 20M · Up 10% or more vs the prior regular close · RVOL ≥ 5× the 50-day average (premarket volume included). News is not required. A ticker alerts once per day, again on a new leg (price at least +10% above the last alerted price), and once more as NEWS NOW if a fresh headline appears after a no-news first alert.`
      : "Price $1–$25, float under 20M, up 10% or more, RVOL at least 5×. News is not required.";
    const disclaimer = data && data.disclaimer
      ? `<p class="page-lead fp-disclaimer">${escapeHtml(data.disclaimer)}</p>`
      : "";
    const testBanner = data && data.testData && data.testDataNote
      ? `<div class="callout warn lf-test-banner">${escapeHtml(data.testDataNote)}. This is not a 7–11 AM ET regular session scan.</div>`
      : "";
    const headingCount = hits.length
      ? `Today's hits  ·  ${hits.length} name${hits.length === 1 ? "" : "s"}`
      : "Today's hits";
    workspace().innerHTML = `<div class="stack" style="max-width:1240px">
      <div>
        <h1 class="page-head">Low Float</h1>
        <p class="page-lead">A faster, stricter low-float momentum scanner than 5 Pillars: stocks between $1 and $25 with a float under 20 million shares, up 10% or more on the day, and relative volume of at least 5× the 50-day average. News is shown when there is a headline since the prior regular close, but it is not a required gate. Each name is labeled as a Day 1 move or a continuation, with any reverse split in the past 12 months, the daily 200 SMA, and the closest daily resistance. Ticker symbols open the Webull quote page. This is a snapshot of today's hits. During the weekday 7–11 AM ET window the scanner refreshes about every 5 minutes; treat hits as a watch list, not entries.</p>
      </div>
      ${testBanner}
      <section class="panel">
        <div class="panel-head">
          <h2>${escapeHtml(headingCount)}</h2>
          <span class="pill snap">${data && data.testData ? "Test data" : "Snapshot"}</span>
          <span class="panel-updated">${escapeHtml(stampBits.join(" · "))}</span>
        </div>
        <div class="panel-note">${escapeHtml(gates)}</div>
        <div class="panel-body">${body}</div>
      </section>
      ${renderCarryOverSection(data, "lowfloat")}
      ${disclaimer}
    </div>`;
    if (hits.length) bindSort("lowfloat");
    bindCarryOverFilters("lowfloat");
  }

  // ---------------------------------------------------------------- Results tab
  const RES_HZ = [["eod", "EOD"], ["d1", "+1 day"], ["d3", "+3 days"], ["d5", "+5 days"]];
  const RES_LEVEL_LABEL = {
    target: "Target first", stop: "Stop first", neither: "Neither", ambiguous: "Ambiguous",
    pending: "Pending", unknown: "Unknown", na: "—",
  };
  const RES_LEVEL_CLASS = { target: "hit", stop: "stop", pending: "partial", ambiguous: "missed", neither: "closed" };

  function resSmallChip(n, threshold) {
    return n < threshold ? ` <span class="chip partial" title="Fewer than ${threshold} alerts: treat as anecdotal">small sample</span>` : "";
  }

  function resHzCell(h, threshold) {
    if (!h || !h.n) return `<span class="mute">—</span>`;
    const dim = h.n < threshold ? " res-dim" : "";
    return `<div class="res-cell${dim}" title="${h.wins} of ${h.n} alerts had a positive return. Median ${formatPct(h.median)}.">
      <div class="res-main">${formatNumber(h.winRate * 100, 0)}%<span class="res-n"> n=${h.n}</span></div>
      <div class="res-sub ${pnlClass(h.avg)}">${formatPct(h.avg)} avg</div></div>`;
  }

  function resLevelCell(lv) {
    if (!lv || !lv.withLevels) return `<span class="mute" title="This bot does not publish a stop and a target.">no stop/target</span>`;
    const rate = lv.targetBeforeStopRate;
    const dim = lv.decided < SMALL_N ? " res-dim" : "";
    return `<div class="res-cell${dim}" title="Target first ${lv.target}, stop first ${lv.stop}, neither by +5 sessions ${lv.neither}, ambiguous ${lv.ambiguous}, still pending ${lv.pending}. Rate = target first / (target first + stop first).">
      <div class="res-main">${rate == null ? "—" : formatNumber(rate * 100, 0) + "%"}<span class="res-n"> ${lv.target}/${lv.decided}</span></div>
      <div class="res-sub">${lv.neither ? lv.neither + " neither · " : ""}${lv.pending ? lv.pending + " pending" : (lv.ambiguous ? lv.ambiguous + " ambiguous" : "decided")}</div></div>`;
  }

  const SMALL_N = 30;

  function resStatRow(g, first) {
    const thr = SMALL_N;
    const hz = g.horizons || {};
    return `<tr class="static-row">
      ${first}
      <td class="num">${g.n}${g.smallSample ? ` <span class="chip partial" title="Fewer than ${thr} alerts: treat as anecdotal">small sample</span>` : ""}
        <div class="res-sub mute">${g.nEvaluated} measured${g.nUnknown ? " · " + g.nUnknown + " unknown" : ""}</div></td>
      ${RES_HZ.map(([k]) => `<td class="num">${resHzCell(hz[k], thr)}</td>`).join("")}
      <td class="num">${resLevelCell(g.levels)}</td>
      <td class="num ${pnlClass(g.avgMfePct)}" title="Average over finished alerts (n=${g.nExcursion})">${g.nExcursion ? formatPct(g.avgMfePct) : "—"}</td>
      <td class="num ${pnlClass(g.avgMaePct)}" title="Average over finished alerts (n=${g.nExcursion})">${g.nExcursion ? formatPct(g.avgMaePct) : "—"}</td>
    </tr>`;
  }

  function resSortThs(table, defs) {
    const sort = state.sort[table];
    return defs.map(([label, key, cls]) => {
      const active = sort.key === key;
      const c = `sortable ${cls || ""} ${active ? "sorted" : ""} ${active && sort.dir === "asc" ? "asc" : ""}`.trim();
      return `<th class="${c}" data-res-table="${table}" data-sort="${escapeHtml(key)}">${escapeHtml(label)}</th>`;
    }).join("");
  }

  function resStatValue(g, key) {
    if (key === "n") return g.n;
    if (key === "name") return g.name;
    if (key === "setup") return g.setup;
    if (key === "tbs") return g.levels ? g.levels.targetBeforeStopRate : null;
    if (key === "mfe") return g.nExcursion ? g.avgMfePct : null;
    if (key === "mae") return g.nExcursion ? g.avgMaePct : null;
    const m = String(key).match(/^(eod|d1|d3|d5)$/);
    if (m) {
      const h = g.horizons && g.horizons[key];
      return h && h.n ? h.winRate : null;
    }
    return null;
  }

  function resBindSort() {
    workspace().querySelectorAll("th[data-res-table]").forEach((el) => {
      el.addEventListener("click", () => {
        const kind = el.getAttribute("data-res-table");
        const key = el.getAttribute("data-sort");
        const cur = state.sort[kind];
        if (cur.key === key) cur.dir = cur.dir === "asc" ? "desc" : "asc";
        else { cur.key = key; cur.dir = (key === "name" || key === "setup" || key === "ticker") ? "asc" : "desc"; }
        render();
      });
    });
  }

  function resSorted(rows, kind) {
    const sort = state.sort[kind];
    const copy = rows.slice();
    copy.sort((a, b) => {
      const av = resStatValue(a, sort.key);
      const bv = resStatValue(b, sort.key);
      const aB = isBlank(av), bB = isBlank(bv);
      if (aB && bB) return 0;
      if (aB) return 1;
      if (bB) return -1;
      const cmp = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv), "en", { numeric: true });
      return sort.dir === "asc" ? cmp : -cmp;
    });
    return copy;
  }

  function resAlertValue(a, key) {
    const e = a.eval || {};
    if (key === "alertTimeET") return a.alertTimeET;
    if (key === "ticker") return a.ticker;
    if (key === "sourceName") return a.sourceName;
    if (key === "direction") return a.direction;
    if (key === "entry") return a.entry;
    if (key === "stop") return a.stop;
    if (key === "setupType") return a.setupType;
    if (key === "mfe") return e.mfePct;
    if (key === "mae") return e.maePct;
    if (key === "level") return e.levelOutcome && e.levelOutcome !== "na" ? e.levelOutcome : null;
    if (key === "status") return e.status;
    if (["eod", "d1", "d3", "d5"].includes(key)) return e.returns ? e.returns[key] : null;
    return null;
  }

  function resRetCell(v) {
    if (v === null || v === undefined) return `<td class="num mute">—</td>`;
    return `<td class="num ${pnlClass(v)}">${formatPct(v)}</td>`;
  }

  function resAlertRow(a) {
    const e = a.eval || {};
    const r = e.returns || {};
    const lvl = e.levelOutcome && e.levelOutcome !== "na"
      ? `<span class="chip ${RES_LEVEL_CLASS[e.levelOutcome] || ""}" title="${escapeHtml(e.levelNote || "")}">${escapeHtml(RES_LEVEL_LABEL[e.levelOutcome] || e.levelOutcome)}</span>`
      : `<span class="mute">—</span>`;
    const statusCls = e.status === "final" ? "closed" : e.status === "partial" ? "partial" : e.status === "unknown" ? "stop" : "missed";
    const when = String(a.alertTimeET || "").replace("T", " ").slice(0, 16);
    const stopTgt = [a.stop != null ? "S " + formatNumber(a.stop, 2) : "", a.target != null ? "T " + formatNumber(a.target, 2) : ""].filter(Boolean).join(" · ");
    return `<tr class="static-row">
      <td class="mono">${escapeHtml(when)}</td>
      <td>${tickerQuoteLink(a.ticker, rowQuoteExchange(a))}</td>
      <td>${escapeHtml(a.sourceName)}</td>
      <td><span class="${sideClass(a.direction)}" title="${escapeHtml(a.directionBasis || "")}">${escapeHtml(String(a.direction).toUpperCase())}${/assumed/.test(a.directionBasis || "") ? "*" : ""}</span></td>
      <td class="num">${a.entry != null ? formatNumber(a.entry, a.entry < 1 ? 4 : 2) : (e.entry != null ? formatNumber(e.entry, e.entry < 1 ? 4 : 2) : "—")}</td>
      <td class="res-lvls">${escapeHtml(stopTgt) || `<span class="mute">—</span>`}</td>
      <td class="res-setup" title="${escapeHtml(a.setupType || "")}">${escapeHtml(a.setupType || "—")}</td>
      ${resRetCell(r.eod)}${resRetCell(r.d1)}${resRetCell(r.d3)}${resRetCell(r.d5)}
      ${resRetCell(e.mfePct)}${resRetCell(e.maePct)}
      <td>${lvl}</td>
      <td><span class="chip ${statusCls}" title="${escapeHtml(e.reason || "")}">${escapeHtml(e.status || "pending")}</span></td>
    </tr>`;
  }

  function renderResults() {
    const out = state.outcomes;
    if (!out) {
      workspace().innerHTML = `<div class="stack" style="max-width:1240px"><div><h1 class="page-head">Results</h1>
        <div class="callout warn">${state.outcomesErr ? "Could not load the outcomes file: " + escapeHtml(state.outcomesErr) : "Loading outcomes…"}</div></div></div>`;
      return;
    }
    const st = out.stats;
    const names = out.sources || {};
    const view = state.results;
    const botOptions = Object.keys(st.bySource).map((id) => `<option value="${id}">${escapeHtml(names[id] || id)}</option>`).join("");

    // headline cards
    const cards = Object.entries(st.bySource).map(([id, g]) => {
      const eod = g.horizons.eod;
      const d5 = g.horizons.d5;
      return `<div class="score-card">
        <div class="k">${escapeHtml(names[id] || id)}</div>
        <div class="v">${eod && eod.n ? formatNumber(eod.winRate * 100, 0) + "% win · EOD" : "—"}</div>
        <div class="d">${g.n} alerts${g.smallSample ? ` <span class="chip partial">small sample</span>` : ""}<br>
          EOD avg ${eod && eod.n ? formatPct(eod.avg) : "—"} (n=${eod ? eod.n : 0}) · +5d avg ${d5 && d5.n ? formatPct(d5.avg) : "pending"} (n=${d5 ? d5.n : 0})</div>
      </div>`;
    }).join("");

    // by bot
    const botRows = resSorted(Object.entries(st.bySource).map(([id, g]) => ({ ...g, id, name: names[id] || id })), "resBot");
    const botTable = `<div class="table-wrap"><table class="data res-table"><thead><tr>
      ${resSortThs("resBot", [["Bot", "name"], ["Alerts", "n", "num"], ["EOD win · avg", "eod", "num"], ["+1 day", "d1", "num"], ["+3 days", "d3", "num"], ["+5 days", "d5", "num"], ["Target before stop", "tbs", "num"], ["Avg MFE", "mfe", "num"], ["Avg MAE", "mae", "num"]])}
    </tr></thead><tbody>${botRows.map((g) => resStatRow(g, `<td><strong>${escapeHtml(g.name)}</strong></td>`)).join("")}</tbody></table></div>`;

    // by setup
    const setupAll = st.bySetup.map((g) => ({ ...g, name: g.sourceName }));
    const setupFiltered = setupAll.filter((g) => !view.setupBot || g.source === view.setupBot);
    const setupRows = resSorted(setupFiltered, "resSetup");
    const setupTable = `<div class="table-wrap"><table class="data res-table"><thead><tr>
      ${resSortThs("resSetup", [["Setup type", "setup"], ["Alerts", "n", "num"], ["EOD win · avg", "eod", "num"], ["+1 day", "d1", "num"], ["+3 days", "d3", "num"], ["+5 days", "d5", "num"], ["Target before stop", "tbs", "num"], ["Avg MFE", "mfe", "num"], ["Avg MAE", "mae", "num"]])}
    </tr></thead><tbody>${setupRows.map((g) => resStatRow(g, `<td><div>${escapeHtml(g.setup)}</div><div class="res-sub mute">${escapeHtml(g.sourceName)}</div></td>`)).join("") || `<tr><td colspan="9" class="empty">No setups for this filter.</td></tr>`}</tbody></table></div>`;

    // recent alerts
    let alerts = out.alerts.filter((a) => (!view.bot || a.source === view.bot)
      && (!view.ticker || a.ticker.includes(view.ticker.toUpperCase())));
    const sortA = state.sort.resAlerts;
    alerts = alerts.slice().sort((a, b) => {
      const av = resAlertValue(a, sortA.key), bv = resAlertValue(b, sortA.key);
      const aB = isBlank(av), bB = isBlank(bv);
      if (aB && bB) return 0;
      if (aB) return 1;
      if (bB) return -1;
      const cmp = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv), "en", { numeric: true });
      return sortA.dir === "asc" ? cmp : -cmp;
    });
    const LIMIT = 150;
    const shown = view.showAll ? alerts : alerts.slice(0, LIMIT);
    const alertThs = resSortThs("resAlerts", [["Alert time (ET)", "alertTimeET"], ["Ticker", "ticker"], ["Bot", "sourceName"], ["Dir", "direction"], ["Entry", "entry", "num"], ["Stop / target", "stop"], ["Setup", "setupType"], ["EOD", "eod", "num"], ["+1d", "d1", "num"], ["+3d", "d3", "num"], ["+5d", "d5", "num"], ["MFE", "mfe", "num"], ["MAE", "mae", "num"], ["Stop vs target", "level"], ["Status", "status"]]);
    const alertTable = `<div class="table-wrap res-alerts-wrap"><table class="data res-table"><thead><tr>${alertThs}</tr></thead>
      <tbody>${shown.map(resAlertRow).join("") || `<tr><td colspan="15" class="empty">No alerts match.</td></tr>`}</tbody></table></div>
      ${alerts.length > LIMIT ? `<div class="res-more"><button type="button" class="btn sm" id="res-toggle-all">${view.showAll ? "Show newest " + LIMIT : "Show all " + alerts.length}</button></div>` : ""}`;

    const m = out.method || {};
    const methodHtml = Object.values(m).map((t) => `<li>${escapeHtml(t)}</li>`).join("");
    const all = st.all;
    workspace().innerHTML = `<div class="stack" style="max-width:1320px">
      <div>
        <h1 class="page-head">Results</h1>
        <p class="page-lead">A running scorecard for every alert the bots have sent. Each alert is logged once, then measured from its alert price with free, delayed Yahoo Finance data: how far it moved for and against the alert (max favorable / adverse excursion), whether the first target or the stop came first, and the return at the end of the day and after 1, 3 and 5 trading days, with direction taken into account. Results are historical and informational only. Nothing here predicts future performance.</p>
      </div>
      <div class="callout warn"><strong>Not financial advice. For educational purposes only.</strong> ${all.n} alerts logged · ${all.nFinal} fully measured · ${all.nEvaluated - all.nFinal} still in their 5-day window · ${all.nPending} waiting for price data · ${all.nUnknown} unknown. Groups under ${SMALL_N} alerts are flagged <em>small sample</em> and should not be read as a track record. Pending and unknown results are shown as such, never filled in.</div>
      <div class="score-grid">${cards}</div>
      <section class="panel">
        <div class="panel-head"><h2>By source bot</h2><span class="panel-updated">As of ${escapeHtml(out.asOfET || "")}</span></div>
        <div class="panel-note">Win rate = share of alerts with a positive return at that horizon (n shown beside each rate; faded when n is under ${SMALL_N}). Avg is the average return. Target before stop = first target hit before the stop, among alerts that hit either; only Options and Stock Signal Scout publish both levels. MFE / MAE are averages over finished alerts only.</div>
        <div class="panel-body">${botTable}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>By setup type</h2>
          <label class="res-filter">Bot <select id="res-setup-bot"><option value="">All bots</option>${botOptions}</select></label>
          <span class="panel-updated">${setupFiltered.length} setups</span></div>
        <div class="panel-note">An alert with several setups counts once in each of them, so the rows overlap. Options and Stock Signal Scout setups come from the alert's setup text, 5 Pillars from pillars met, Low Float Momo from alert type, and Low Float News from the news catalyst, session and stage.</div>
        <div class="panel-body">${setupTable}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>Recent alerts and outcomes</h2>
          <label class="res-filter">Bot <select id="res-bot"><option value="">All bots</option>${botOptions}</select></label>
          <label class="res-filter">Ticker <input id="res-ticker" type="search" placeholder="e.g. TSLA" value="${escapeHtml(view.ticker)}" /></label>
          <span class="panel-updated">${alerts.length} alerts</span></div>
        <div class="panel-note">Click a column to sort. Ticker symbols open the Webull quote page. Returns are direction-adjusted from the alert price. * Direction assumed long: that bot does not publish a direction. Options alerts are measured on the underlying stock, not the option price. A dash means not yet known.</div>
        <div class="panel-body">${alertTable}</div>
      </section>
      <details class="panel res-method"><summary>How results are measured</summary><ul>${methodHtml}</ul>
        <p class="mute res-src">Source: ${escapeHtml("Yahoo Finance chart data (free, delayed), fetched hourly. Raw log: ")}<a href="data/outcomes.json">data/outcomes.json</a></p></details>
    </div>`;
    workspace().querySelector("#res-setup-bot").value = view.setupBot;
    workspace().querySelector("#res-bot").value = view.bot;
    workspace().querySelector("#res-setup-bot").addEventListener("change", (ev) => { view.setupBot = ev.target.value; render(); });
    workspace().querySelector("#res-bot").addEventListener("change", (ev) => { view.bot = ev.target.value; render(); });
    const tk = workspace().querySelector("#res-ticker");
    tk.addEventListener("change", (ev) => { view.ticker = ev.target.value.trim(); render(); });
    const toggle = workspace().querySelector("#res-toggle-all");
    if (toggle) toggle.addEventListener("click", () => { view.showAll = !view.showAll; render(); });
    resBindSort();
  }


  /* ---------------- Checklist tab (#checklist) ----------------
     Day-trade pre-trade checklist from data/checklist.json (tools/build-checklist.py). */
  const CL_EDGES = [
    { key: "vwap", label: "VWAP", short: "VWAP" },
    { key: "level", label: "Key level", short: "Level" },
    { key: "sweep", label: "Liquidity sweep", short: "Sweep" },
    { key: "rs", label: "RS vs SPY", short: "RS" },
    { key: "volume", label: "Volume / flow", short: "Vol" },
    { key: "time", label: "Time of day", short: "Time" },
  ];

  async function loadChecklist() {
    try {
      const data = await fetchJson("data/checklist.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.rows)) {
        throw new Error("Invalid checklist.json");
      }
      state.checklist = data;
      state.checklistErr = null;
    } catch (err) {
      state.checklistErr = err.message || String(err);
    }
  }

  function clVerdictChip(v) {
    const label = v === "go" ? "GO" : v === "wait" ? "WAIT" : "NO-GO";
    return '<span class="chip cl-verdict cl-' + escapeHtml(v || "no-go") + '">' + label + "</span>";
  }

  function clLeanLabel(r) {
    if (r.lean === "long") return '<span class="cl-lean cl-long">Long</span>';
    if (r.lean === "short") return '<span class="cl-lean cl-short">Short (puts)</span>';
    return '<span class="cl-lean mute">No trade</span>';
  }

  function clEdgeStatus(e, lean) {
    if (!e || e.status === "na") return { cls: "cl-na", txt: "N/A" };
    if (e.status === "pass") {
      if (e.side && lean && lean !== "none" && e.side !== lean) return { cls: "cl-opp", txt: "Pass " + e.side };
      return { cls: "cl-pass", txt: e.side ? "Pass " + e.side : "Pass" };
    }
    return { cls: "cl-fail", txt: "Fail" };
  }

  function clEdgeLine(def, e, lean) {
    const st = clEdgeStatus(e, lean);
    return '<div class="cl-edge">'
      + '<span class="cl-edge-name">' + escapeHtml(def.label) + "</span>"
      + '<span class="cl-st ' + st.cls + '">' + escapeHtml(st.txt) + "</span>"
      + '<span class="cl-edge-val">' + escapeHtml((e && e.value) || "—")
      + (e && e.detail && def.key !== "time" ? '<span class="cl-edge-detail mute"> · ' + escapeHtml(e.detail) + "</span>" : "")
      + "</span></div>";
  }

  function clStop(r) {
    if (!r.invalidation || r.invalidation.price == null) return "—";
    const d = toNum(r.invalidation.distancePct);
    return escapeHtml(formatStockPx(r.invalidation.price)) + ' <span class="mute">(' + escapeHtml(r.invalidation.basis || "")
      + (Number.isFinite(d) ? ", " + (d > 0 ? "+" : "") + d.toFixed(2) + "%" : "") + ")</span>";
  }

  function clEdgeCell(e, lean) {
    const st = clEdgeStatus(e, lean);
    return '<td class="cl-cell"><span class="cl-st ' + st.cls + '">' + escapeHtml(st.txt) + '</span><div class="cl-cell-val">' + escapeHtml((e && e.value) || "—") + "</div></td>";
  }

  function clTable(rows) {
    const body = rows.map((r) => "<tr>"
      + "<td>" + tickerQuoteLink(r.ticker, r.exchange) + "</td>"
      + '<td class="num">' + escapeHtml(formatStockPx(r.price)) + '<div class="' + pnlClass(r.changePct) + ' cl-chg">' + escapeHtml(formatPct(r.changePct)) + "</div></td>"
      + "<td>" + clVerdictChip(r.verdict) + "</td>"
      + "<td>" + clLeanLabel(r) + "</td>"
      + '<td class="num"><strong>' + r.score + "</strong>/" + (r.scoreMax || 5) + "</td>"
      + CL_EDGES.filter((def) => def.key !== "time").map((def) => clEdgeCell((r.edges || {})[def.key], r.lean)).join("")
      + '<td class="num cl-stop">' + clStop(r) + "</td>"
      + "</tr>").join("");
    return '<div class="fp-table-wrap cl-desktop"><table class="data static-rows cl-table"><thead><tr>'
      + '<th>Ticker</th><th class="num">Last</th><th>Verdict</th><th>Lean</th><th class="num">Score</th>'
      + CL_EDGES.filter((d) => d.key !== "time").map((d) => "<th>" + escapeHtml(d.label) + "</th>").join("")
      + '<th class="num">Invalidation (stop)</th></tr></thead><tbody>' + body + "</tbody></table></div>";
  }

  function clCard(r, open) {
    const e = r.edges || {};
    return '<details class="lf-card cl-card cl-card-' + escapeHtml(r.verdict) + '"' + (open ? " open" : "") + ">"
      + '<summary><div class="cl-sum-top"><span class="cl-sum-tk">' + tickerQuoteLink(r.ticker, r.exchange) + "</span>"
      + clVerdictChip(r.verdict) + "</div>"
      + '<div class="cl-sum-mid"><span class="mono">' + escapeHtml(formatStockPx(r.price)) + '</span> <span class="' + pnlClass(r.changePct) + '">' + escapeHtml(formatPct(r.changePct)) + "</span>"
      + "<span>" + clLeanLabel(r) + '</span><span class="cl-score">Score <strong>' + r.score + "</strong>/" + (r.scoreMax || 5) + "</span></div>"
      + '<div class="cl-sum-chips">' + CL_EDGES.map((def) => {
        const st = clEdgeStatus(e[def.key], r.lean);
        return '<span class="cl-st cl-mini ' + st.cls + '">' + escapeHtml(def.short) + "</span>";
      }).join("") + "</div></summary>"
      + '<div class="cl-edges">' + CL_EDGES.map((def) => clEdgeLine(def, e[def.key], r.lean)).join("") + "</div>"
      + '<div class="cl-foot">'
      + "<div><span class=\"mute\">Invalidation (suggested stop):</span> " + clStop(r) + "</div>"
      + (r.expression ? "<div><span class=\"mute\">If trading it:</span> " + escapeHtml(r.expression) + "</div>" : "")
      + ((r.reasons || []).length ? '<div class="mute">' + escapeHtml(r.reasons.join(" ")) + "</div>" : "")
      + (r.agreeing && r.agreeing.length ? '<div class="mute">Agreeing: ' + escapeHtml(r.agreeing.join(", ")) + "</div>" : "")
      + "</div></details>";
  }

  function clLookup(sym) {
    const d = state.checklist;
    sym = String(sym || "").trim().toUpperCase();
    if (!sym) return "";
    const hit = d && (d.rows || []).find((r) => r.ticker === sym);
    if (hit) return '<div class="cl-lookup">' + clCard(hit, true) + "</div>";
    return '<div class="callout warn cl-lookup">' + escapeHtml(sym) + " isn't on the Options watchlist, so it isn't scored in this snapshot. "
      + "WickHound Signals is a static site and can't pull live prices from your browser. You can open "
      + tickerQuoteLink(sym, null, sym + " on Webull") + " to check it by eye.</div>";
  }

  function renderChecklist() {
    const d = state.checklist;
    const err = state.checklistErr;
    const ws = workspace();
    const head = '<div><h1 class="page-head">Checklist <span class="pill snap">SNAPSHOT</span></h1>'
      + '<p class="page-lead">Pre-trade checklist for day trades: every ticker on your Webull "Options" watchlist scored on six smart-money edges. Each edge shows pass, fail, or N/A with the measured value. GO needs at least 3 technical setups agreeing (VWAP, key level, sweep, RS vs SPY) with VWAP confirming; 2 agreeing is WAIT; fewer than 2 is NO-GO. Short leans are framed as puts or put debit spreads (defined risk only). Informational and paper only; no orders are placed.</p></div>';
    if (!d) {
      ws.innerHTML = '<div class="stack" style="max-width:1500px">' + head + '<div class="empty">' + (err ? "Could not load the checklist: " + escapeHtml(err) : "Loading checklist…") + "</div></div>";
      if (!err) loadChecklist().then(() => { if (state.tab === "checklist") render(); });
      return;
    }
    const f = state.checklistUi;
    const c = d.counts || {};
    const tod = d.timeOfDay || {};
    const spy = d.spy;
    const card = (k, v, cls, dd) => '<div class="score-card"><div class="k">' + k + '</div><div class="v ' + cls + '">' + v + '</div><div class="d">' + dd + "</div></div>";
    const cards = '<div class="score-grid">'
      + card("As of", escapeHtml(d.asOfET || "—"), "", escapeHtml(d.sessionLabel || "") + (err ? " · refresh failed: " + escapeHtml(err) : ""))
      + card("Time of day", escapeHtml(tod.value || "—"), tod.status === "pass" ? "cl-good" : tod.status === "fail" ? "cl-warn" : "", escapeHtml(tod.detail || ""))
      + card("SPY", spy && spy.price != null ? escapeHtml(formatStockPx(spy.price)) : "—", spy ? pnlClass(spy.chg) : "", spy && spy.chg != null ? escapeHtml(formatPct(spy.chg)) + " vs prior close" : "")
      + card("Verdicts", '<span class="cl-good">' + (c.go || 0) + ' GO</span> · <span class="cl-warn">' + (c.wait || 0) + ' WAIT</span> · ' + (c["no-go"] || 0) + " NO-GO", "", (d.rows || []).length + " tickers scored")
      + "</div>";
    const btn = (k, lbl) => '<button type="button" class="btn sm' + (f.filter === k ? " primary" : "") + '" data-cl-filter="' + k + '">' + lbl + "</button>";
    const tools = '<div class="of-tools cl-tools">' + btn("all", "All") + btn("go", "GO") + btn("wait", "WAIT") + btn("no-go", "NO-GO") + btn("long", "Long") + btn("short", "Short")
      + '<form class="cl-search" data-cl-form><input type="text" inputmode="text" autocapitalize="characters" autocomplete="off" placeholder="Find ticker" value="' + escapeHtml(f.query) + '" data-cl-input aria-label="Find a ticker" /><button type="submit" class="btn sm">Check</button>'
      + (f.query ? '<button type="button" class="btn sm" data-cl-clear="1">Clear</button>' : "") + "</form></div>";
    let rows = (d.rows || []).slice();
    if (f.filter === "go" || f.filter === "wait" || f.filter === "no-go") rows = rows.filter((r) => r.verdict === f.filter);
    if (f.filter === "long" || f.filter === "short") rows = rows.filter((r) => r.lean === f.filter);
    const lookup = f.query ? clLookup(f.query) : "";
    const list = rows.length
      ? clTable(rows) + '<div class="lf-cards lf-mobile cl-cards">' + rows.map((r) => clCard(r, false)).join("") + "</div>"
      : '<div class="empty">No tickers match this filter.</div>';
    const rules = d.rules || {};
    const method = '<details class="res-method"><summary>How the score and verdict work</summary><ul>'
      + ["vwap", "level", "sweep", "rs", "volume", "time", "score", "verdict", "invalidation"].filter((k) => rules[k]).map((k) => "<li>" + escapeHtml(rules[k]) + "</li>").join("")
      + "<li>Short leans: use puts or put debit spreads only (defined risk). Never sell naked options.</li>"
      + "<li>Set the stop before entering. If you can't name the level that proves the trade wrong, skip it.</li>"
      + "</ul><p class=\"res-src mute\">" + escapeHtml(d.source || "") + (d.optionsFlowAsOfET ? " Options flow as of " + escapeHtml(d.optionsFlowAsOfET) + "." : "") + "</p></details>";
    const errs = (d.errors || []).length ? '<p class="panel-note">No data this run for: ' + escapeHtml(d.errors.map((e) => e.ticker).join(", ")) + "</p>" : "";
    ws.innerHTML = '<div class="stack" style="max-width:1500px">' + head + cards
      + '<section class="panel"><div class="panel-head"><h2>Pre-trade checklist · ' + rows.length + " ticker" + (rows.length === 1 ? "" : "s") + '</h2><span class="pill snap">Snapshot</span>'
      + '<span class="panel-updated">SNAPSHOT as of ' + escapeHtml(d.asOfET || "—") + "</span></div>"
      + tools + lookup
      + '<div class="panel-note">Time of day: ' + escapeHtml(tod.value || "—") + ' (' + escapeHtml(tod.detail || "") + '). Sorted GO, then WAIT, then NO-GO. Score = edges agreeing with the lean, out of 5 (time of day is context). On a phone, tap a ticker to see each edge. Tickers open on Webull.</div>'
      + '<div class="panel-body">' + list + "</div>" + method + "</section>" + errs
      + '<p class="page-lead fp-disclaimer">' + escapeHtml(d.disclaimer || "") + "</p></div>";
    ws.querySelectorAll("[data-cl-filter]").forEach((b) => b.addEventListener("click", () => { f.filter = b.getAttribute("data-cl-filter"); renderChecklist(); }));
    const form = ws.querySelector("[data-cl-form]");
    if (form) form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const inp = ws.querySelector("[data-cl-input]");
      f.query = inp ? inp.value.trim().toUpperCase() : "";
      renderChecklist();
    });
    const clr = ws.querySelector("[data-cl-clear]");
    if (clr) clr.addEventListener("click", () => { f.query = ""; renderChecklist(); });
  }

  /* ---------------- Options Flow tab (#flow) ----------------
     Unusual Whales-style snapshot from data/options-flow.json, built by
     tools/build_options_flow.py from free Yahoo Finance options chains for the
     Mag 7 plus Randec's Webull "Options" watchlist. Tickers link to Webull. */
  state.optionsFlow = null;
  state.optionsFlowErr = null;
  state.sort.oflowTickers = { key: "totalVolume", dir: "desc" };
  state.sort.oflowUnusual = { key: "premium", dir: "desc" };
  state.oflow = { type: "all", ticker: "" };

  async function loadOptionsFlow() {
    try {
      const data = await fetchJson("data/options-flow.json");
      if (!data || typeof data !== "object" || !Array.isArray(data.tickers) || !Array.isArray(data.unusual)) {
        throw new Error("Invalid options-flow.json");
      }
      state.optionsFlow = data;
      state.optionsFlowErr = null;
    } catch (err) {
      state.optionsFlowErr = err.message || String(err);
    }
  }

  function ofInt(v) {
    return Number.isFinite(toNum(v)) ? Math.round(toNum(v)).toLocaleString("en-US") : "—";
  }
  function ofMoney(v) {
    const n = toNum(v);
    if (!Number.isFinite(n)) return "—";
    if (Math.abs(n) >= 1e9) return "$" + (n / 1e9).toFixed(2) + "B";
    if (Math.abs(n) >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
    if (Math.abs(n) >= 1e3) return "$" + (n / 1e3).toFixed(0) + "K";
    return "$" + n.toFixed(0);
  }
  function ofRatio(v, d = 2) {
    return Number.isFinite(toNum(v)) ? toNum(v).toFixed(d) : "—";
  }
  function ofPx(v) {
    return Number.isFinite(toNum(v)) ? "$" + toNum(v).toFixed(2) : "—";
  }
  function ofExpiry(s) {
    const m = String(s || "").match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return escapeHtml(s || "—");
    return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }
  function ofSort(rows, sort) {
    const dir = sort.dir === "asc" ? 1 : -1;
    return rows.slice().sort((a, b) => {
      const x = a[sort.key], y = b[sort.key];
      if (typeof x === "string" || typeof y === "string") return dir * String(x ?? "").localeCompare(String(y ?? ""));
      const xn = Number.isFinite(toNum(x)) ? toNum(x) : -Infinity;
      const yn = Number.isFinite(toNum(y)) ? toNum(y) : -Infinity;
      return dir * (xn - yn);
    });
  }
  function ofTh(cols, sort, table) {
    return cols.map((c) => {
      const active = sort.key === c.key;
      const cls = ["sortable", c.num ? "num" : "", active ? "sorted" : "", active && sort.dir === "asc" ? "asc" : ""].filter(Boolean).join(" ");
      return '<th class="' + cls + '" data-of-table="' + table + '" data-sort="' + escapeHtml(c.key) + '"' + (c.title ? ' title="' + escapeHtml(c.title) + '"' : "") + ">" + escapeHtml(c.label) + "</th>";
    }).join("");
  }

  function ofTickerTable(d) {
    const cols = [
      { key: "ticker", label: "Ticker" },
      { key: "price", label: "Price", num: true },
      { key: "callVolume", label: "Call vol", num: true },
      { key: "putVolume", label: "Put vol", num: true },
      { key: "callVolumeVsAvg", label: "Call vol vs avg", num: true, title: "Today's call volume divided by the average of previous stored trading days" },
      { key: "pcVolumeRatio", label: "P/C vol", num: true, title: "Put volume / call volume" },
      { key: "callOI", label: "Call OI", num: true },
      { key: "putOI", label: "Put OI", num: true },
      { key: "pcOIRatio", label: "P/C OI", num: true },
      { key: "volumeOIRatio", label: "Vol/OI", num: true },
      { key: "avgIV", label: "Avg IV", num: true },
      { key: "callPremium", label: "Call premium", num: true },
      { key: "putPremium", label: "Put premium", num: true },
      { key: "totalVolume", label: "Total vol", num: true },
    ];
    const mag7 = new Set(["AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "TSLA"]);
    const rows = ofSort((d.tickers || []).filter((r) => !r.error), state.sort.oflowTickers);
    const body = rows.map((r) => {
      const vs = toNum(r.callVolumeVsAvg);
      const pc = toNum(r.pcVolumeRatio);
      const pcCls = Number.isFinite(pc) ? (pc > 1 ? "side-put" : "side-call") : "";
      const vsTitle = r.baselineDays ? r.baselineDays + " prior day(s), avg " + ofInt(r.callVolumeAvg) : "baseline builds from the next trading day";
      const sel = state.oflow.ticker === r.ticker ? " of-sel" : "";
      return '<tr class="of-row' + sel + '" data-of-ticker="' + escapeHtml(r.ticker) + '" title="Click to filter unusual contracts to ' + escapeHtml(r.ticker) + '">'
        + "<td>" + tickerQuoteLink(r.ticker, r.exchange) + (mag7.has(r.ticker) ? ' <span class="chip of-mag">Mag 7</span>' : "") + "</td>"
        + '<td class="num">' + ofPx(r.price) + "</td>"
        + '<td class="num side-call">' + ofInt(r.callVolume) + "</td>"
        + '<td class="num side-put">' + ofInt(r.putVolume) + "</td>"
        + '<td class="num' + (Number.isFinite(vs) && vs >= 1.5 ? " of-hot" : "") + '" title="' + escapeHtml(vsTitle) + '">' + (Number.isFinite(vs) ? vs.toFixed(2) + "x" : "—") + "</td>"
        + '<td class="num ' + pcCls + '">' + ofRatio(r.pcVolumeRatio) + "</td>"
        + '<td class="num">' + ofInt(r.callOI) + "</td>"
        + '<td class="num">' + ofInt(r.putOI) + "</td>"
        + '<td class="num">' + ofRatio(r.pcOIRatio) + "</td>"
        + '<td class="num">' + ofRatio(r.volumeOIRatio) + "</td>"
        + '<td class="num">' + (Number.isFinite(toNum(r.avgIV)) ? Math.round(toNum(r.avgIV) * 100) + "%" : "—") + "</td>"
        + '<td class="num">' + ofMoney(r.callPremium) + "</td>"
        + '<td class="num">' + ofMoney(r.putPremium) + "</td>"
        + '<td class="num">' + ofInt(r.totalVolume) + "</td>"
        + "</tr>";
    }).join("");
    return '<div class="fp-table-wrap"><table class="data static-rows of-table"><thead><tr>' + ofTh(cols, state.sort.oflowTickers, "tickers") + "</tr></thead><tbody>" + body + "</tbody></table></div>";
  }

  function ofUnusualTable(d) {
    const cols = [
      { key: "ticker", label: "Ticker" },
      { key: "type", label: "C/P" },
      { key: "strike", label: "Strike", num: true },
      { key: "expiry", label: "Expiry" },
      { key: "otmPct", label: "OTM %", num: true, title: "Positive = out of the money, negative = in the money" },
      { key: "volume", label: "Volume", num: true },
      { key: "openInterest", label: "OI", num: true },
      { key: "volOI", label: "Vol/OI", num: true },
      { key: "last", label: "Last", num: true },
      { key: "bid", label: "Bid", num: true },
      { key: "ask", label: "Ask", num: true },
      { key: "premium", label: "Est. premium", num: true },
      { key: "nearer", label: "Side" },
      { key: "iv", label: "IV", num: true },
    ];
    const f = state.oflow;
    let list = (d.unusual || []).filter((c) => (f.type === "all" || c.type === f.type) && (!f.ticker || c.ticker === f.ticker));
    list = ofSort(list, state.sort.oflowUnusual).slice(0, 75);
    const body = list.map((c) => {
      const isCall = c.type === "call";
      const sideCls = c.nearer === "ask" ? (isCall ? "side-call" : "side-put") : c.nearer === "bid" ? (isCall ? "side-put" : "side-call") : "";
      const otm = toNum(c.otmPct);
      const otmTxt = !Number.isFinite(otm) ? "—" : (otm >= 0 ? otm.toFixed(1) + "%" : otm.toFixed(1) + "% (ITM)");
      const voi = Number.isFinite(toNum(c.volOI)) ? toNum(c.volOI).toFixed(1) + "x" : (c.openInterest === 0 ? "new" : "—");
      return "<tr>"
        + "<td>" + tickerQuoteLink(c.ticker, c.exchange) + "</td>"
        + '<td><span class="chip ' + (isCall ? "of-call" : "of-put") + '">' + (isCall ? "CALL" : "PUT") + "</span></td>"
        + '<td class="num">' + escapeHtml(dash(c.strike)) + "</td>"
        + "<td>" + ofExpiry(c.expiry) + "</td>"
        + '<td class="num">' + otmTxt + "</td>"
        + '<td class="num">' + ofInt(c.volume) + "</td>"
        + '<td class="num">' + ofInt(c.openInterest) + "</td>"
        + '<td class="num">' + voi + "</td>"
        + '<td class="num">' + ofPx(c.last) + "</td>"
        + '<td class="num">' + ofPx(c.bid) + "</td>"
        + '<td class="num">' + ofPx(c.ask) + "</td>"
        + '<td class="num">' + ofMoney(c.premium) + "</td>"
        + '<td class="' + sideCls + '">' + escapeHtml(c.read || "unknown") + "</td>"
        + '<td class="num">' + (Number.isFinite(toNum(c.iv)) ? Math.round(toNum(c.iv) * 100) + "%" : "—") + "</td>"
        + "</tr>";
    }).join("") || '<tr><td colspan="' + cols.length + '" class="empty">No unusual contracts match this filter.</td></tr>';
    return '<div class="fp-table-wrap"><table class="data static-rows of-table"><thead><tr>' + ofTh(cols, state.sort.oflowUnusual, "unusual") + "</tr></thead><tbody>" + body + "</tbody></table></div>";
  }

  function renderOptionsFlow() {
    const d = state.optionsFlow;
    const err = state.optionsFlowErr;
    const ws = workspace();
    const head = '<div><h1 class="page-head">Options Flow <span class="pill snap">SNAPSHOT</span></h1>'
      + '<p class="page-lead">Unusual Whales-style options activity for the Mag 7 plus your Webull "Options" watchlist: call and put volume, open interest, put/call ratios, and unusual contracts where volume is bigger than open interest. Free Yahoo Finance chain data; a snapshot, not a live tape. Tickers open on Webull.</p></div>';
    if (!d) {
      ws.innerHTML = '<div class="stack" style="max-width:1400px">' + head + '<div class="empty">' + (err ? "Could not load options flow: " + escapeHtml(err) : "Loading options flow…") + "</div></div>";
      if (!err) loadOptionsFlow().then(() => { if (state.tab === "flow") render(); });
      return;
    }
    const t = d.totals || {};
    const okN = (d.tickers || []).filter((r) => !r.error).length;
    const card = (k, v, cls, dd) => '<div class="score-card"><div class="k">' + k + '</div><div class="v ' + cls + '">' + v + '</div><div class="d">' + dd + "</div></div>";
    const cards = '<div class="score-grid">'
      + card("Last updated", escapeHtml(d.asOfET || "—"), "", err ? "refresh failed: " + escapeHtml(err) : "built from Yahoo Finance chains")
      + card("Call volume", ofInt(t.callVolume), "side-call", okN + " tickers")
      + card("Put volume", ofInt(t.putVolume), "side-put", "P/C volume " + ofRatio(t.pcVolumeRatio))
      + card("Unusual contracts", ofInt(t.unusualCount), "", "volume &gt; OI and volume ≥ 500")
      + "</div>";
    const stamp = "Updated " + escapeHtml(d.asOfET || "—");
    const tickersPanel = '<section class="panel"><div class="panel-head"><h2>By ticker</h2><span class="panel-updated">' + stamp + "</span></div>"
      + '<div class="panel-note">Click a column to sort, click a row to filter the unusual list below. "Call vol vs avg" compares today\'s call volume with the average of previous stored trading days' + (d.baselineDaysAvailable ? " (" + d.baselineDaysAvailable + " so far)" : " (no prior days yet; it fills in from the next trading day)") + ". Volume counts only contracts that traded today.</div>"
      + ofTickerTable(d) + "</section>";
    const f = state.oflow;
    const typeBtn = (k, lbl) => '<button type="button" class="btn sm' + (f.type === k ? " primary" : "") + '" data-of-type="' + k + '">' + lbl + "</button>";
    const unusualPanel = '<section class="panel"><div class="panel-head"><h2>Top unusual contracts</h2><span class="panel-updated">' + stamp + "</span></div>"
      + '<div class="of-tools">' + typeBtn("all", "All") + typeBtn("call", "Calls") + typeBtn("put", "Puts") + (f.ticker ? '<button type="button" class="btn sm" data-of-clear="1">Ticker: ' + escapeHtml(f.ticker) + " ✕</button>" : "") + "</div>"
      + '<div class="panel-note">Unusual = contract volume above its open interest, with at least 500 contracts. Est. premium = volume × mid price × 100. Side: last trade near the ask means buyers were aggressive (bullish for calls, bearish for puts); near the bid means sellers were aggressive. Based on the last trade only, so treat it as a hint.</div>'
      + ofUnusualTable(d) + "</section>";
    const errs = (d.errors || []).length ? '<p class="panel-note">No data this run for: ' + escapeHtml(d.errors.map((e) => e.ticker).join(", ")) + "</p>" : "";
    const limits = '<p class="page-lead fp-disclaimer">Limits: Yahoo quotes can be delayed about 15 minutes; open interest updates once a day (overnight); chains cover the nearest 4 expirations within 45 days. Not financial advice.</p>';
    const scrollTop = ws.scrollTop;
    ws.innerHTML = '<div class="stack" style="max-width:1400px">' + head + cards + tickersPanel + unusualPanel + errs + limits + "</div>";
    ws.scrollTop = scrollTop;

    ws.querySelectorAll("th[data-of-table]").forEach((el) => {
      el.addEventListener("click", () => {
        const sort = el.getAttribute("data-of-table") === "tickers" ? state.sort.oflowTickers : state.sort.oflowUnusual;
        const key = el.getAttribute("data-sort");
        if (sort.key === key) sort.dir = sort.dir === "asc" ? "desc" : "asc";
        else { sort.key = key; sort.dir = ["ticker", "type", "expiry"].includes(key) ? "asc" : "desc"; }
        renderOptionsFlow();
      });
    });
    ws.querySelectorAll("tr[data-of-ticker]").forEach((tr) => {
      tr.addEventListener("click", (ev) => {
        if (ev.target.closest("a")) return;
        const tk = tr.getAttribute("data-of-ticker");
        f.ticker = f.ticker === tk ? "" : tk;
        renderOptionsFlow();
      });
    });
    ws.querySelectorAll("[data-of-type]").forEach((b) => b.addEventListener("click", () => { f.type = b.getAttribute("data-of-type"); renderOptionsFlow(); }));
    ws.querySelectorAll("[data-of-clear]").forEach((b) => b.addEventListener("click", () => { f.ticker = ""; renderOptionsFlow(); }));
  }

  function render() {
    parseHash();
    renderNav();
    renderStatus();
    if (!state.data) {
      workspace().innerHTML = `<div class="err">Could not load data/desk.json.</div>`;
      return;
    }
    if (state.tab === "overview") renderOverview();
    else if (state.tab === "options") renderBot("options");
    else if (state.tab === "stocks") renderBot("stocks");
    else if (state.tab === "mag7") renderMag7();
    else if (state.tab === "pillars") renderFivePillars();
    else if (state.tab === "lowfloat") renderLowFloat();
    else if (state.tab === "carryover") renderCarryOverTab();
    else if (state.tab === "results") renderResults();
    else if (state.tab === "flow") renderOptionsFlow();
    else if (state.tab === "checklist") renderChecklist();
    else renderOverview();
    if (state.selectedId) renderDrawer(state.selectedId);
    else {
      drawer().hidden = true;
      drawer().innerHTML = "";
    }
  }

  function toast(message) {
    const el = document.getElementById("toast");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, 3200);
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (closeLightbox()) return;
    if (!drawer().hidden) closeDrawer();
  });

  window.addEventListener("hashchange", () => render());

  loadData()
    .then(async () => {
      await loadSnapshots();
      render();
      startSnapshotPoll();
    })
    .catch((err) => {
      statusBar().innerHTML = `<span class="err">${escapeHtml(err.message)}</span>`;
      workspace().innerHTML = `<div class="callout warn">${escapeHtml(err.message)}</div>`;
      toast(err.message);
    });
})();
