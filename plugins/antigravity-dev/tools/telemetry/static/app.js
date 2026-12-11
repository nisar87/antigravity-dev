// Main dashboard controller: hash routing, theme toggle, project selector, refresh cooldown (textContent/createElement only).

import { el, clearNode, renderQualityLegend } from "./components.js";
import {
  renderOverviewView,
  renderProjectsView,
  renderProjectDetailView,
  renderLiveView,
  renderTokensView,
  renderModelsView,
  renderEfficiencyView,
  renderQualityView,
  renderQuotaView,
  renderDispatchesView,
  renderReportsView,
  renderIngestErrorsView,
} from "./views.js";

const ROUTES = ["overview", "projects", "project", "live", "tokens", "models", "efficiency", "quality", "quota", "dispatches", "reports", "ingest-errors"];
const THEME_KEY = "agydash_theme";

const state = {
  route: "overview",
  projectDetailId: "",
  selectedProjectId: "",
  showEmptyProjects: false,
  lastQuotaError: "",
  theme: "auto",
  overview: null,
  projects: [],
  refreshCooldownUntil: 0,
  refreshTimerId: null,
  routeCleanups: [],
};

function apiGet(url) {
  return fetch(url, { method: "GET", credentials: "same-origin" }).then((resp) =>
    resp.json().then((data) => {
      if (!resp.ok) {
        const err = new Error((data && data.error) || `HTTP ${resp.status}`);
        err.status = resp.status;
        err.data = data;
        throw err;
      }
      return data;
    })
  );
}

function applyTheme(mode) {
  const valid = mode === "light" || mode === "dark" ? mode : "auto";
  state.theme = valid;
  const root = document.documentElement;
  if (valid === "auto") {
    root.removeAttribute("data-theme");
  } else {
    root.setAttribute("data-theme", valid);
  }
  try {
    localStorage.setItem(THEME_KEY, valid);
  } catch (_err) {
    // Ignore storage errors under strict browser settings.
  }
  const btn = document.getElementById("theme-toggle");
  if (btn) {
    const label = valid === "light" ? "Theme: Light" : valid === "dark" ? "Theme: Dark" : "Theme: Auto";
    btn.textContent = label;
  }
}

function initTheme() {
  let saved = "auto";
  try {
    saved = localStorage.getItem(THEME_KEY) || "auto";
  } catch (_err) {
    saved = "auto";
  }
  applyTheme(saved);
}

function parseHash() {
  const raw = (window.location.hash || "#overview").replace(/^#\/?/, "");
  const parts = raw.split("/");
  const route = ROUTES.includes(parts[0]) ? parts[0] : "overview";
  const detailId = route === "project" && parts[1] ? decodeURIComponent(parts[1]) : "";
  return { route, detailId };
}

function updateNavActive() {
  const links = document.querySelectorAll("#primary-nav .nav-link");
  for (const link of links) {
    const r = link.getAttribute("data-route");
    if (r === state.route) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}

function updateProjectSelector(projects) {
  const sel = document.getElementById("project-select");
  if (!sel) {
    return;
  }
  const prev = state.selectedProjectId;
  clearNode(sel);
  sel.appendChild(el("option", { value: "", text: "All projects (global)" }));
  const visible = (projects || []).filter(
    (p) => state.showEmptyProjects || p.has_data !== false || p.project_id === prev
  );
  for (const p of visible) {
    sel.appendChild(el("option", { value: p.project_id, text: `${p.display_name || p.name || p.project_id}` }));
  }
  sel.value = prev;
  if (sel.value !== prev) {
    state.selectedProjectId = "";
    sel.value = "";
  }
}

function updateRefreshButton() {
  const btn = document.getElementById("refresh-btn");
  if (!btn) {
    return;
  }
  const remMs = state.refreshCooldownUntil - Date.now();
  if (remMs > 0) {
    const secs = Math.ceil(remMs / 1000);
    btn.disabled = true;
    btn.textContent = `Refresh (${secs}s)`;
  } else {
    btn.disabled = false;
    btn.textContent = "Refresh";
    if (state.refreshTimerId) {
      clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
  }
}

function startCooldown(seconds) {
  const s = Math.max(1, Number(seconds) || 1);
  state.refreshCooldownUntil = Date.now() + s * 1000;
  updateRefreshButton();
  if (!state.refreshTimerId) {
    state.refreshTimerId = setInterval(updateRefreshButton, 500);
  }
}

function runRouteCleanups() {
  while (state.routeCleanups.length) {
    const fn = state.routeCleanups.pop();
    try {
      fn();
    } catch (_err) {
      // Ignore cleanup errors.
    }
  }
}

function triggerRefresh(includeQuota) {
  const statusEl = document.getElementById("status-msg");
  if (statusEl) {
    statusEl.textContent = includeQuota ? "Refreshing telemetry & quota..." : "Refreshing...";
  }
  const url = includeQuota ? "/api/refresh?quota=1" : "/api/refresh";
  return apiGet(url)
    .then((res) => {
      const cd = (state.overview && state.overview.refresh_cooldown_s) || 5;
      startCooldown(cd);
      if (res && res.quota_refresh && res.quota_refresh.ok === false) {
        state.lastQuotaError = res.quota_refresh.error || "Quota refresh failed";
      } else if (res && res.quota_refresh && res.quota_refresh.ok === true) {
        state.lastQuotaError = "";
      }
      return loadShellData().then(() => {
        if (state.lastQuotaError && statusEl) {
          statusEl.textContent = `Quota error: ${state.lastQuotaError}`;
        }
      });
    })
    .catch((err) => {
      if (err.status === 429 && err.data && err.data.retry_after_s) {
        startCooldown(err.data.retry_after_s);
      }
      if (includeQuota) {
        state.lastQuotaError = err.message || "Quota refresh failed";
        renderActiveRoute();
      }
      if (statusEl) {
        statusEl.textContent = `Refresh: ${err.message}`;
      }
    });
}

function setShowEmptyProjects(val) {
  state.showEmptyProjects = Boolean(val);
  const cb = document.getElementById("show-empty-projects");
  if (cb) {
    cb.checked = state.showEmptyProjects;
  }
  updateProjectSelector(state.projects);
  renderActiveRoute();
}

function renderActiveRoute() {
  runRouteCleanups();
  updateNavActive();
  const root = document.getElementById("view-root");
  if (!root) {
    return;
  }
  clearNode(root);
  const ctx = {
    overview: state.overview,
    projects: state.projects,
    selectedProjectId: state.selectedProjectId,
    projectId: state.projectDetailId || state.selectedProjectId,
    showEmptyProjects: state.showEmptyProjects,
    setShowEmptyProjects,
    lastQuotaError: state.lastQuotaError,
    refreshQuota: () => triggerRefresh(true),
    apiGet,
    registerCleanup: (fn) => {
      if (typeof fn === "function") {
        state.routeCleanups.push(fn);
      }
    },
  };
  if (state.route === "overview") {
    renderOverviewView(root, ctx);
  } else if (state.route === "projects") {
    renderProjectsView(root, ctx);
  } else if (state.route === "project") {
    renderProjectDetailView(root, ctx);
  } else if (state.route === "live") {
    renderLiveView(root, ctx);
  } else if (state.route === "tokens") {
    renderTokensView(root, ctx);
  } else if (state.route === "models") {
    renderModelsView(root, ctx);
  } else if (state.route === "efficiency") {
    renderEfficiencyView(root, ctx);
  } else if (state.route === "quality") {
    renderQualityView(root, ctx);
  } else if (state.route === "quota") {
    renderQuotaView(root, ctx);
  } else if (state.route === "dispatches") {
    renderDispatchesView(root, ctx);
  } else if (state.route === "reports") {
    renderReportsView(root, ctx);
  } else if (state.route === "ingest-errors") {
    renderIngestErrorsView(root, ctx);
  } else {
    renderOverviewView(root, ctx);
  }
}

function loadShellData() {
  const statusEl = document.getElementById("status-msg");
  const ingestEl = document.getElementById("last-ingest");
  if (statusEl) {
    statusEl.textContent = "Loading...";
  }
  return Promise.all([apiGet("/api/overview"), apiGet("/api/projects")])
    .then(([ov, pr]) => {
      state.overview = ov;
      state.projects = pr.projects || [];
      updateProjectSelector(state.projects);
      if (ingestEl) {
        ingestEl.textContent = `Last ingest: ${ov.last_ingest_utc || "unavailable"}`;
      }
      if (statusEl) {
        statusEl.textContent = "Ready";
      }
      renderActiveRoute();
    })
    .catch((err) => {
      if (statusEl) {
        statusEl.textContent = `Error: ${err.message}`;
      }
    });
}

function bindEvents() {
  const themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const order = ["auto", "light", "dark"];
      const next = order[(order.indexOf(state.theme) + 1) % order.length];
      applyTheme(next);
    });
  }

  const projSel = document.getElementById("project-select");
  if (projSel) {
    projSel.addEventListener("change", () => {
      state.selectedProjectId = projSel.value || "";
      if (state.route === "project" && state.selectedProjectId) {
        window.location.hash = `#project/${encodeURIComponent(state.selectedProjectId)}`;
        return;
      }
      renderActiveRoute();
    });
  }

  const emptyCb = document.getElementById("show-empty-projects");
  if (emptyCb) {
    emptyCb.checked = state.showEmptyProjects;
    emptyCb.addEventListener("change", () => {
      setShowEmptyProjects(emptyCb.checked);
    });
  }

  const refreshBtn = document.getElementById("refresh-btn");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => {
      triggerRefresh(state.route === "quota");
    });
  }

  window.addEventListener("hashchange", () => {
    const parsed = parseHash();
    state.route = parsed.route;
    state.projectDetailId = parsed.detailId;
    renderActiveRoute();
  });
}

function init() {
  initTheme();
  const legendBody = document.getElementById("quality-legend-body");
  if (legendBody) {
    renderQualityLegend(legendBody);
  }
  const parsed = parseHash();
  state.route = parsed.route;
  state.projectDetailId = parsed.detailId;
  bindEvents();
  loadShellData();
}

init();
