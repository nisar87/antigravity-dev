// All 8 dashboard views rendered strictly via textContent/createElement/createElementNS.

import {
  el,
  clearNode,
  qualityBadge,
  statusBadge,
  metricWithQuality,
  fmtNum,
  fmtPct,
  fmtDuration,
  fmtElapsedSince,
  fmtAgeInfo,
  capturedWithAge,
  buildTable,
} from "./components.js";
import { renderBarChart, renderGaugeCard, renderLineChart } from "./charts.js";

function viewHeading(title, subtitle, rightNode) {
  return el("div", { className: "view-header" }, [
    el("div", {}, [
      el("h2", { className: "view-title", text: title }),
      subtitle ? el("p", { className: "view-subtitle", text: subtitle }) : null,
    ]),
    rightNode || null,
  ]);
}

function kpiTile(label, valueText, quality, note, badgeExtra) {
  return el("article", { className: "card kpi-card" }, [
    el("div", { className: "kpi-label" }, [
      el("span", { text: label }),
      qualityBadge(quality),
    ]),
    el("div", { className: "kpi-value", text: valueText }),
    badgeExtra ? el("div", { className: "badge-group" }, [badgeExtra]) : null,
    note ? el("div", { className: "kpi-note", text: note }) : null,
  ]);
}

function guardedBadge(guardedVal) {
  if (guardedVal === 1) {
    return statusBadge("guarded", "ok", "check", "Executed via agy-guard.exe");
  }
  if (guardedVal === 0) {
    return statusBadge("UNGUARDED", "danger", "shield-x", "Security alert: wrapper argv0 was not agy-guard.exe");
  }
  return statusBadge("unknown", "neutral", "dash", "Guard wrapper argv0 not recorded");
}

function authStatusBadge(status) {
  const s = status || "unverified";
  if (s === "exited") {
    return statusBadge(s, "ok", "check", "Authoritative guard exit observed");
  }
  if (s === "running") {
    return statusBadge(s, "info", "info", "Currently running under guard");
  }
  if (s === "timed_out" || s === "unguarded") {
    return statusBadge(s, "danger", "shield-x", "Timed out or unguarded execution");
  }
  if (s === "unverified") {
    return statusBadge(s, "warn", "warn", "No authoritative guard record; wrapper only");
  }
  return statusBadge(s, "neutral", "info", "Authoritative dispatch status");
}

function flagBadges(d) {
  const list = [];
  if (d.security_flag) {
    list.push(statusBadge("security", "danger", "shield-x", d.security_reason || "Security flag raised"));
  }
  if (d.disagreement_flag) {
    list.push(statusBadge("disagreement", "warn", "warn", d.disagreement_reason || "Wrapper disagreed with guard"));
  }
  if (list.length === 0) {
    list.push(statusBadge("none", "ok", "check", "No security or disagreement flags"));
  }
  return el("span", { className: "badge-group" }, list);
}

function testRoleBadge(role) {
  const r = role || "supervisor_intermediate";
  if (r === "final_verified") {
    return statusBadge("final_verified", "ok", "check", "Supervisor run bound to final verification");
  }
  if (r === "developer_reported") {
    return statusBadge("developer_reported", "neutral", "info", "Developer-reported test result from iteration report");
  }
  return statusBadge("supervisor_intermediate", "warn", "info", "Intermediate supervisor run (not bound to final verification)");
}

// 1. OVERVIEW VIEW
export function renderOverviewView(root, { overview, selectedProjectId, showEmptyProjects, lastQuotaError, refreshQuota }) {
  const rootStack = el("div", { className: "view-stack" });
  root.appendChild(rootStack);
  root = rootStack;
  const g = (overview && overview.global) || {};
  const projects = (overview && overview.projects) || [];
  const activeProj = selectedProjectId ? projects.find((p) => p.project_id === selectedProjectId) : null;
  const scope = activeProj || g;
  const c = scope.claude || {};
  const a = scope.agy || {};
  const d = scope.dispatches || {};
  const quota = g.quota || {};
  const nowMs = overview && overview.server_utc ? Date.parse(overview.server_utc) : Date.now();

  const subtitle = activeProj
    ? `Project scope: ${activeProj.display_name || activeProj.name} (${activeProj.redacted_path || activeProj.project_id})`
    : `Global summary across ${projects.length} project(s)`;

  root.appendChild(
    viewHeading("Overview", subtitle, qualityBadge(activeProj ? activeProj.quality : (c.quality || d.quality || "unavailable")))
  );

  const claudeOutNote = `Thinking: ${fmtNum(c.thinking_tokens)} (part of output, never added)`;
  const agyTokNote = `Thinking separate: ${fmtNum(a.thinking_tokens)} (never added)`;
  const utilNote = Number(d.utility_calls || 0) > 0
    ? `Unguarded: ${fmtNum(d.unguarded)} · Utility calls excluded: ${fmtNum(d.utility_calls)}`
    : `Unguarded: ${fmtNum(d.unguarded)}`;

  const grid = el("div", { className: "kpi-grid" }, [
    kpiTile("Claude Output Tokens", fmtNum(c.output_tokens), c.quality || "unavailable", claudeOutNote),
    kpiTile("Claude Cache Read", fmtNum(c.cache_read_tokens), c.quality || "unavailable", `Cache write: ${fmtNum(c.cache_write_tokens)}`),
    kpiTile("Claude Responses", fmtNum(c.responses), c.quality || "unavailable", `Tool calls: ${fmtNum(c.tool_use_count)}`),
    kpiTile("agy Tokens (Computed)", fmtNum(a.computed_total_tokens), a.quality || "unavailable", agyTokNote),
    kpiTile("Dispatches", fmtNum(d.total), d.quality || "unavailable", utilNote),
    kpiTile(
      "Security Flags",
      fmtNum(d.security_flags),
      d.quality || "unavailable",
      "Dispatches failing guard verification",
      Number(d.security_flags || 0) > 0
        ? statusBadge("attention", "danger", "shield-x")
        : statusBadge("clear", "ok", "check")
    ),
    kpiTile(
      "Disagreements",
      fmtNum(d.disagreements),
      d.quality || "unavailable",
      "Wrapper vs guard state/exit mismatches",
      Number(d.disagreements || 0) > 0
        ? statusBadge("mismatch", "warn", "warn")
        : statusBadge("aligned", "ok", "check")
    ),
    kpiTile(
      "Ingest Errors",
      fmtNum(g.ingest_errors_count || 0),
      "measured",
      "Malformed files recorded on ingest",
      Number(g.ingest_errors_count || 0) > 0
        ? statusBadge("errors", "warn", "warn")
        : statusBadge("clean", "ok", "check")
    ),
  ]);
  root.appendChild(grid);

  // Separate charts for Output tokens vs Cache Read tokens (prevents 13.5M cache reads from flattening output bars)
  const chartProjects = activeProj
    ? [activeProj]
    : projects.filter((p) => showEmptyProjects || p.has_data !== false);
  if (chartProjects.length > 0) {
    const cats = chartProjects.map((p) => {
      const disp = p.display_name || p.name || p.project_id;
      return {
        label: disp,
        fullLabel: disp,
        quality: p.claude && p.claude.responses > 0 ? "measured" : (p.agy && p.agy.runs_with_usage > 0 ? "reported" : "unavailable"),
      };
    });
    const chartGrid = el("div", { className: "two-col-grid" }, [
      renderBarChart({
        title: "Output Tokens by Project (Claude vs Antigravity)",
        desc: "Grouped bar chart comparing Claude output tokens and Antigravity output tokens per project on a linear output scale.",
        xLabel: "Project",
        yLabel: "Output Tokens",
        categories: cats,
        series: [
          {
            label: "Claude Output (measured)",
            values: chartProjects.map((p) => (p.claude ? p.claude.output_tokens : 0)),
            quality: "measured",
          },
          {
            label: "agy Output (reported)",
            values: chartProjects.map((p) => (p.agy ? p.agy.output_tokens : 0)),
            quality: "reported",
          },
        ],
      }),
      renderBarChart({
        title: "Cache Read Tokens by Project (Claude vs Antigravity)",
        desc: "Grouped bar chart comparing Claude cache read tokens and Antigravity cache read tokens per project on a separate cache scale.",
        xLabel: "Project",
        yLabel: "Cache Read Tokens",
        categories: cats,
        series: [
          {
            label: "Claude Cache Read (measured)",
            values: chartProjects.map((p) => (p.claude ? p.claude.cache_read_tokens : 0)),
            quality: "measured",
          },
          {
            label: "agy Cache Read (reported)",
            values: chartProjects.map((p) => (p.agy ? p.agy.cache_read_tokens : 0)),
            quality: "reported",
          },
        ],
      }),
    ]);
    root.appendChild(chartGrid);
  }

  // Account-wide quota summary card (strictly separated from project tokens)
  const refreshQuotaBtn = el("button", { type: "button", className: "btn-ghost", text: "Refresh Quota" });
  if (refreshQuota) {
    refreshQuotaBtn.addEventListener("click", () => {
      refreshQuota();
    });
  }
  const fmtPctPoints = (val) => {
    if (val === null || val === undefined) return "unavailable";
    return `${(Number(val) * 100).toFixed(2)}%`;
  };
  const fmtQcDelta = (consumed, replenished, status) => {
    if (status === "replenished_during_dispatch") {
      return replenished !== null && replenished !== undefined
        ? `replenished_during_dispatch (0.00% consumed, +${(replenished * 100).toFixed(2)}%)`
        : "replenished_during_dispatch (0.00% consumed)";
    }
    if (status === "replenished") {
      return replenished !== null && replenished !== undefined
        ? `replenished (+${(replenished * 100).toFixed(2)}%)`
        : "replenished";
    }
    if (status === "outside_dispatch") {
      return "outside_dispatch (not dispatch consumption)";
    }
    if (status === "unchanged") {
      return "0.00% (unchanged)";
    }
    if (consumed !== null && consumed !== undefined) {
      return `${(consumed * 100).toFixed(2)}%`;
    }
    return "unavailable";
  };

  const quotaCard = el("section", { className: "card" }, [
    el("div", { className: "card-header" }, [
      el("h3", { className: "card-title", text: "Subscription Quota (Account-Wide)" }),
      el("div", { className: "badge-group" }, [
        qualityBadge(quota.quality || "unavailable"),
        refreshQuotaBtn,
        el("a", { className: "nav-link", href: "#quota", text: "Open Quota view" }),
      ]),
    ]),
    el("p", {
      className: "muted",
      text: "Account-wide subscription pool headroom (may include other usage). Never attributed to or duplicated across individual projects.",
    }),
  ]);
  if (lastQuotaError) {
    quotaCard.appendChild(el("div", { className: "banner banner-danger", text: `Quota refresh failed: ${lastQuotaError}` }));
  }
  const latest = quota.latest || [];
  if (latest.length === 0) {
    quotaCard.appendChild(el("div", { className: "empty-state", text: "No quota snapshots recorded yet." }));
  } else {
    quotaCard.appendChild(
      buildTable(
        ["Pool", "Weekly Remaining", "5h Remaining", "Captured / Age", "Weekly Reset UTC", "5h Reset UTC", "Status", "Quality"],
        latest.map((q) => [
          q.pool,
          metricWithQuality(fmtPct(q.weekly_remaining), q.weekly_remaining !== null && q.weekly_remaining !== undefined ? q.quality : "unavailable"),
          metricWithQuality(fmtPct(q.h5_remaining), q.h5_remaining !== null && q.h5_remaining !== undefined ? q.quality : "unavailable"),
          capturedWithAge(q.captured_utc, nowMs, true),
          q.weekly_reset_utc || q.reset_utc || "unavailable",
          q.h5_reset_utc || q.reset_utc || "unavailable",
          q.blocked ? statusBadge("blocked", "danger", "shield-x") : statusBadge("available", "ok", "check"),
          qualityBadge(q.quality),
        ])
      )
    );
  }
  const ovConsTotals = quota.consumption_totals || [];
  if (ovConsTotals.length > 0) {
    quotaCard.appendChild(el("h4", { className: "card-title", text: "Period Quota Consumption (Account-Wide — may include other usage)" }));
    quotaCard.appendChild(
      buildTable(
        ["Pool", "Weekly Consumed", "Weekly Replenished", "Weekly net change", "5h Consumed", "5h Replenished", "5h net change", "Flagged"],
        ovConsTotals.map((tot) => [
          tot.pool,
          fmtPctPoints(tot.weekly_consumed_total),
          fmtPctPoints(tot.weekly_replenished_total),
          fmtPctPoints(tot.weekly_net_change),
          fmtPctPoints(tot.h5_consumed_total),
          fmtPctPoints(tot.h5_replenished_total),
          fmtPctPoints(tot.h5_net_change),
          tot.flagged ? statusBadge(`flagged (${tot.replenished_during_dispatch_count})`, "warn", "warn") : statusBadge("none", "ok", "check"),
        ])
      )
    );
  }
  root.appendChild(quotaCard);
}

// 2. PROJECTS VIEW
export function renderProjectsView(root, { projects, selectedProjectId, showEmptyProjects, setShowEmptyProjects }) {
  const baseList = selectedProjectId ? projects.filter((p) => p.project_id === selectedProjectId) : projects;
  const emptyCount = baseList.filter((p) => p.has_data === false).length;
  const list = selectedProjectId || showEmptyProjects
    ? baseList
    : baseList.filter((p) => p.has_data !== false);

  const toggleCb = el("input", { type: "checkbox", id: "projects-show-empty" });
  toggleCb.checked = Boolean(showEmptyProjects);
  if (setShowEmptyProjects) {
    toggleCb.addEventListener("change", () => setShowEmptyProjects(toggleCb.checked));
  }
  const rightCtrl = el("div", { className: "badge-group" }, [
    el("label", { className: "checkbox-control", for: "projects-show-empty" }, [
      toggleCb,
      el("span", { text: `Show empty projects (${emptyCount})` }),
    ]),
    qualityBadge(list.some((p) => p.quality === "measured") ? "measured" : (list.length ? "declared" : "unavailable")),
  ]);

  const subText = selectedProjectId
    ? "Filtered to selected project"
    : (showEmptyProjects
      ? `Registered & discovered projects (${list.length})`
      : `Showing ${list.length} active project(s)${emptyCount ? ` (${emptyCount} empty hidden)` : ""}`);

  root.appendChild(viewHeading("Projects", subText, rightCtrl));

  const card = el("section", { className: "card" });
  if (!list.length) {
    card.appendChild(el("div", { className: "empty-state", text: emptyCount ? "All registered projects are empty. Enable 'Show empty projects' to view them." : "No data recorded yet." }));
    root.appendChild(card);
    return;
  }

  card.appendChild(
    buildTable(
      ["Project", "Language", "Path", "Claude Resp", "Claude Output", "agy Total", "Dispatches", "Flags", "Last Used", "Quality"],
      list.map((p) => {
        const c = p.claude || {};
        const a = p.agy || {};
        const d = p.dispatches || {};
        const dispName = p.display_name || p.name || p.project_id;
        const link = el("a", {
          href: `#project/${encodeURIComponent(p.project_id)}`,
          text: dispName,
          title: p.redacted_path || dispName,
        });
        const flags = [];
        if (Number(d.security_flags || 0) > 0) {
          flags.push(statusBadge(`${d.security_flags} security`, "danger", "shield-x"));
        }
        if (Number(d.disagreements || 0) > 0) {
          flags.push(statusBadge(`${d.disagreements} disagree`, "warn", "warn"));
        }
        if (!flags.length) {
          flags.push(statusBadge("none", "ok", "check"));
        }
        return [
          link,
          p.primary_language ? p.primary_language : qualityBadge("unavailable"),
          el("span", { className: "mono", text: p.redacted_path || "-" }),
          metricWithQuality(fmtNum(c.responses), c.quality || "unavailable"),
          metricWithQuality(fmtNum(c.output_tokens), c.quality || "unavailable"),
          metricWithQuality(fmtNum(a.computed_total_tokens), a.quality || "unavailable"),
          metricWithQuality(fmtNum(d.total), d.quality || "unavailable"),
          el("span", { className: "badge-group" }, flags),
          p.last_used_utc || "unavailable",
          qualityBadge(p.quality),
        ];
      })
    )
  );
  root.appendChild(card);
}

// 3. PROJECT DETAIL VIEW
export function renderProjectDetailView(root, { projectId, projects, showEmptyProjects, apiGet }) {
  const targetId = projectId || "";
  if (!targetId) {
    root.appendChild(viewHeading("Project Detail", "Select a project to inspect its timeline, sessions, dispatches, tests, and findings."));
    const card = el("section", { className: "card" });
    const visibleProjs = (projects || []).filter((p) => showEmptyProjects || p.has_data !== false);
    if (!visibleProjs.length) {
      card.appendChild(el("div", { className: "empty-state", text: "No active projects recorded yet." }));
    } else {
      card.appendChild(el("p", { text: "Choose a project:" }));
      const list = el("div", { className: "badge-group" });
      for (const p of visibleProjs) {
        list.appendChild(
          el("a", {
            className: "nav-link",
            href: `#project/${encodeURIComponent(p.project_id)}`,
            text: `${p.display_name || p.name || p.project_id} (${p.dispatches ? p.dispatches.total : 0} dispatches)`,
          })
        );
      }
      card.appendChild(list);
    }
    root.appendChild(card);
    return;
  }

  const holder = el("div", {}, [el("div", { className: "card", text: "Loading project details..." })]);
  root.appendChild(holder);

  apiGet(`/api/project/${encodeURIComponent(targetId)}`)
    .then((res) => {
      clearNode(holder);
      const p = res.project || {};
      const c = p.claude || {};
      const a = p.agy || {};
      const d = p.dispatches || {};
      const sessions = p.sessions || [];
      const dispatches = (p.dispatches_list || []).filter((dp) => (dp.dispatch_kind || "dispatch") === "dispatch");
      const testRuns = p.test_runs || [];
      const findings = p.findings || [];
      const interventions = p.interventions || [];

      holder.className = "view-stack";
      holder.appendChild(
        viewHeading(
          `Project: ${p.display_name || p.name || targetId}`,
          `${p.redacted_path || ""} · Language: ${p.primary_language || "unavailable"} · Last used: ${p.last_used_utc || "unavailable"}`,
          qualityBadge(p.quality || "unavailable")
        )
      );

      holder.appendChild(
        el("div", { className: "kpi-grid" }, [
          kpiTile("Sessions", fmtNum(sessions.length), sessions.length ? "measured" : "unavailable"),
          kpiTile("Dispatches", fmtNum(dispatches.length), d.quality || "unavailable"),
          kpiTile("Test Runs", fmtNum(testRuns.length), testRuns.length ? testRuns[0].quality : "unavailable"),
          kpiTile("Findings", fmtNum(findings.length), findings.length ? findings[0].quality : "unavailable"),
          kpiTile("Claude Output", fmtNum(c.output_tokens), c.quality || "unavailable", `Thinking: ${fmtNum(c.thinking_tokens)} (part of output)`),
          kpiTile("agy Computed Total", fmtNum(a.computed_total_tokens), a.quality || "unavailable", `Thinking separate: ${fmtNum(a.thinking_tokens)}`),
        ])
      );

      const fvRun = p.final_verified_test_run || testRuns.find((t) => t.role === "final_verified") || null;
      const otherTestRuns = testRuns.filter((t) => t.role !== "final_verified");
      const fvCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Final Verified Test Result" }),
          fvRun ? testRoleBadge("final_verified") : statusBadge("not recorded", "warn", "warn"),
        ]),
      ]);
      if (fvRun) {
        const hasCnt = fvRun.passed !== null && fvRun.passed !== undefined && fvRun.failed !== null && fvRun.failed !== undefined;
        fvCard.appendChild(
          buildTable(
            ["Run ID", "Command", "Passed / Failed / Skipped", "Duration", "Exit", "Recorded UTC", "Verification", "Quality"],
            [[
              el("span", { className: "mono", text: fvRun.test_run_id }),
              fvRun.command || "-",
              hasCnt ? `${fmtNum(fvRun.passed)} / ${fmtNum(fvRun.failed)} / ${fmtNum(fvRun.skipped ?? 0)}` : fmtTestRunOutcome(fvRun.passed, fvRun.failed, false, fvRun.exit_code),
              fmtDuration(fvRun.duration_s),
              fvRun.exit_code ?? "-",
              fvRun.recorded_utc || "unavailable",
              fvRun.verified_ref || "-",
              qualityBadge(fvRun.quality),
            ]]
          )
        );
      } else {
        fvCard.appendChild(el("div", { className: "empty-state", text: p.final_verified_message || "No final verified test result recorded" }));
      }
      holder.appendChild(fvCard);

      // Build unified timeline
      const timeline = [];
      for (const s of sessions) {
        timeline.push({
          ts: s.started_utc || "",
          kind: "session",
          title: `Session ${s.session_id}`,
          detail: `Claude ${s.claude_version || "-"} · Plugin ${s.plugin_version || "-"} · Ended: ${s.ended_utc || "active/unknown"}`,
          quality: s.quality || "measured",
          status: statusBadge("session", "info", "info"),
        });
      }
      for (const dp of dispatches) {
        timeline.push({
          ts: dp.guard_started_utc || dp.wrapper_started_utc || "",
          kind: "dispatch",
          title: `Dispatch ${dp.run_id || dp.dispatch_id} (${dp.actual_model || dp.requested_model || "unknown"})`,
          detail: `Status: ${dp.authoritative_status || "unverified"} · Duration: ${fmtDuration(dp.guard_duration_s)} · Reason: ${dp.selection_reason || "-"}`,
          quality: dp.quality || "unavailable",
          status: dp.security_flag ? statusBadge("security", "danger", "shield-x") : authStatusBadge(dp.authoritative_status),
        });
      }
      for (const tr of testRuns) {
        const hasCounts = tr.passed !== null && tr.passed !== undefined && tr.failed !== null && tr.failed !== undefined;
        const trSummary = hasCounts
          ? `passed=${tr.passed} failed=${tr.failed} errors=${tr.errors ?? 0} skipped=${tr.skipped ?? 0} exit=${tr.exit_code ?? "-"}`
          : fmtTestRunOutcome(tr.passed, tr.failed, false, tr.exit_code);
        const trFailed = hasCounts ? Boolean(tr.failed || tr.errors) : (tr.exit_code !== null && tr.exit_code !== undefined && tr.exit_code !== 0);
        timeline.push({
          ts: tr.recorded_utc || "",
          kind: "test",
          title: `Test Run ${tr.test_run_id} [${tr.role || "supervisor_intermediate"}] (${tr.execution_kind || "exec"})`,
          detail: `${tr.command || "-"} · ${trSummary}`,
          quality: tr.quality || "unavailable",
          status: trFailed ? statusBadge("failed", "danger", "shield-x") : (hasCounts || tr.exit_code === 0 ? statusBadge("passed", "ok", "check") : statusBadge("unavailable", "warn", "info")),
        });
      }
      for (const fn of findings) {
        timeline.push({
          ts: "",
          kind: "finding",
          title: `Finding ${fn.finding_id} [${fn.severity || "-"}]`,
          detail: `${fn.category || "-"} · status=${fn.status || "-"} · file=${fn.file_ref || "-"}`,
          quality: fn.quality || "unavailable",
          status: fn.status === "open" ? statusBadge("open", "warn", "warn") : statusBadge(fn.status || "closed", "ok", "check"),
        });
      }
      for (const iv of interventions) {
        timeline.push({
          ts: iv.timestamp_utc || "",
          kind: "intervention",
          title: `Intervention: ${iv.kind || "-"} (${iv.actor || "-"})`,
          detail: iv.reason || "-",
          quality: iv.quality || "declared",
          status: statusBadge("intervention", "warn", "warn"),
        });
      }

      timeline.sort((x, y) => String(y.ts || "").localeCompare(String(x.ts || "")));

      const tlCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Project Timeline" }),
          el("span", { className: "muted", text: `${timeline.length} event(s)` }),
        ]),
      ]);
      if (!timeline.length) {
        tlCard.appendChild(el("div", { className: "empty-state", text: "No data recorded yet." }));
      } else {
        const ul = el("ul", { className: "timeline" });
        for (const item of timeline) {
          ul.appendChild(
            el("li", { className: "timeline-item" }, [
              el("div", { className: "timeline-meta" }, [
                item.status,
                qualityBadge(item.quality),
                el("span", { className: "mono", text: item.ts || "timestamp unavailable" }),
              ]),
              el("strong", { text: item.title }),
              el("div", { className: "muted", text: item.detail }),
            ])
          );
        }
        tlCard.appendChild(ul);
      }
      holder.appendChild(tlCard);

      // Detailed tables for Sessions, Dispatches, Test Runs, Findings
      const twoCol = el("div", { className: "two-col-grid" });

      const sessCard = el("section", { className: "card" }, [
        el("h3", { className: "card-title", text: "Sessions" }),
        buildTable(
          ["Session ID", "Started UTC", "Ended UTC", "Claude Ver", "Quality"],
          sessions.map((s) => [
            el("span", { className: "mono", text: s.session_id }),
            s.started_utc || "unavailable",
            s.ended_utc || "active/unavailable",
            s.claude_version || "unavailable",
            qualityBadge(s.quality),
          ]),
          "No data recorded yet."
        ),
      ]);

      const testCard = el("section", { className: "card" }, [
        el("h3", { className: "card-title", text: `Intermediate & Developer-Reported Test Runs (${otherTestRuns.length})` }),
        buildTable(
          ["Run", "Role", "Pass/Fail/Err", "Duration", "Exit", "Recorded UTC", "Quality"],
          otherTestRuns.map((t) => {
            const hasC = t.passed !== null && t.passed !== undefined && t.failed !== null && t.failed !== undefined;
            return [
              el("span", { className: "mono", text: t.test_run_id }),
              testRoleBadge(t.role),
              hasC ? `${t.passed}/${t.failed}/${t.errors ?? 0}` : fmtTestRunOutcome(t.passed, t.failed, false, t.exit_code),
              fmtDuration(t.duration_s),
              t.exit_code ?? "-",
              t.recorded_utc || "unavailable",
              qualityBadge(t.quality),
            ];
          }),
          "No intermediate or developer-reported test runs recorded."
        ),
      ]);

      const findCard = el("section", { className: "card" }, [
        el("h3", { className: "card-title", text: "Findings" }),
        buildTable(
          ["Finding", "Severity", "Category", "Status", "File", "Quality"],
          findings.map((f) => [
            el("span", { className: "mono", text: f.finding_id }),
            f.severity || "-",
            f.category || "-",
            f.status || "-",
            f.file_ref || "-",
            qualityBadge(f.quality),
          ]),
          "No data recorded yet."
        ),
      ]);

      const dispCard = el("section", { className: "card" }, [
        el("h3", { className: "card-title", text: "Dispatches" }),
        buildTable(
          ["Run ID", "Model", "Guarded", "Auth Status", "Duration", "Quality"],
          dispatches.map((dp) => [
            el("span", { className: "mono", text: dp.run_id || dp.dispatch_id }),
            dp.actual_model || dp.requested_model || "-",
            guardedBadge(dp.guarded),
            authStatusBadge(dp.authoritative_status),
            metricWithQuality(fmtDuration(dp.guard_duration_s), dp.guard_ended_quality || dp.guard_quality || "unavailable"),
            qualityBadge(dp.quality),
          ]),
          "No data recorded yet."
        ),
      ]);

      twoCol.appendChild(sessCard);
      twoCol.appendChild(dispCard);
      twoCol.appendChild(testCard);
      twoCol.appendChild(findCard);
      holder.appendChild(twoCol);
    })
    .catch((err) => {
      clearNode(holder);
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load project: ${err.message}` }));
    });
}

// 4. LIVE VIEW
export function renderLiveView(root, { selectedProjectId, apiGet, registerCleanup }) {
  const subtitle = selectedProjectId
    ? "Active guard dispatches, blocked pools, and operational alerts (project filtered)"
    : "Active guard dispatches, blocked pools, and operational alerts (all projects)";
  root.appendChild(viewHeading("Live", subtitle));

  const holder = el("div", { className: "view-stack" });
  root.appendChild(holder);

  const qs = selectedProjectId ? `?project=${encodeURIComponent(selectedProjectId)}` : "";
  let timerId = null;

  apiGet(`/api/live${qs}`)
    .then((data) => {
      const running = data.running_dispatches || [];
      const blocked = data.blocked_pools || [];
      const pending = data.pending_approvals || [];
      const openFindings = data.open_findings || [];
      const ingestErrs = data.ingest_errors || [];
      const flagged = data.flagged_dispatches || [];

      const elapsedNodes = [];
      const baseServerMs = Date.parse(data.server_utc || "") || Date.now();
      const loadedAtMs = Date.now();

      const runCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: `Running Dispatches (${running.length})` }),
          qualityBadge(running.length ? (running.some((r) => r.guard_quality === "measured") ? "measured" : "reported") : "unavailable"),
        ]),
      ]);

      if (!running.length) {
        runCard.appendChild(el("div", { className: "empty-state", text: "No running dispatches right now." }));
      } else {
        const rows = running.map((r) => {
          const startIso = r.guard_started_utc || r.wrapper_started_utc;
          const elapsedSpan = el("span", { className: "num", text: fmtElapsedSince(startIso, baseServerMs) });
          elapsedNodes.push({ span: elapsedSpan, startIso });
          const elapsedCell = el("span", { className: "metric-cell" }, [
            elapsedSpan,
            qualityBadge(r.guard_started_utc ? "measured" : "reported", `Started: ${startIso || "unknown"}`),
          ]);
          const cmpText = `wrapper: ${r.wrapper_state || "-"} vs guard: ${r.guard_state || "absent"}`;
          return [
            el("span", { className: "mono", text: r.run_id || r.dispatch_id }),
            r.project_display_name || r.project_name || r.project_id || "-",
            r.requested_model || r.actual_model || "unavailable",
            elapsedCell,
            el("div", {}, [
              authStatusBadge(r.authoritative_status),
              el("div", { className: "muted", text: cmpText }),
            ]),
            guardedBadge(r.guarded),
            flagBadges(r),
          ];
        });
        const tableWrap = buildTable(
          ["Run ID", "Project", "Requested Model", "Elapsed (from guard start)", "Wrapper vs Guard Status", "Guarded", "Flags"],
          rows
        );
        runCard.appendChild(tableWrap);

        timerId = setInterval(() => {
          const nowRef = baseServerMs + (Date.now() - loadedAtMs);
          for (const item of elapsedNodes) {
            item.span.textContent = fmtElapsedSince(item.startIso, nowRef);
          }
        }, 1000);
        if (registerCleanup) {
          registerCleanup(() => {
            if (timerId) {
              clearInterval(timerId);
              timerId = null;
            }
          });
        }
      }
      holder.appendChild(runCard);

      const alertGrid = el("div", { className: "two-col-grid" });

      const blockedCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Blocked Quota Pools (Account-Wide)" }),
          qualityBadge(blocked.length ? blocked[0].quality : "reported"),
        ]),
        blocked.length
          ? buildTable(
              ["Pool", "Weekly", "5h", "Reset UTC"],
              blocked.map((b) => [b.pool, fmtPct(b.weekly_remaining), fmtPct(b.h5_remaining), b.reset_utc || "unavailable"])
            )
          : el("div", { className: "empty-state", text: "No quota pools currently blocked." }),
      ]);

      const approvalsCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Pending Approvals & Open Findings" }),
          qualityBadge(pending.length || openFindings.length ? "declared" : "unavailable"),
        ]),
        pending.length || openFindings.length
          ? buildTable(
              ["Type", "Actor / Severity", "Summary", "Timestamp / File"],
              [
                ...pending.map((p) => ["Intervention: " + (p.kind || "-"), p.actor || "-", p.reason || "-", p.timestamp_utc || "-"]),
                ...openFindings.map((f) => ["Open Finding", f.severity || "-", f.category || "-", f.file_ref || "-"]),
              ]
            )
          : el("div", { className: "empty-state", text: "No pending approvals or open findings." }),
      ]);

      const errCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Recent Ingest Errors" }),
          qualityBadge(ingestErrs.length ? "measured" : "unavailable"),
        ]),
        ingestErrs.length
          ? buildTable(
              ["File", "Error", "Reason", "Recorded UTC"],
              ingestErrs.map((e) => [e.file_name || e.redacted_path, e.error_kind || "-", e.reason || "-", e.recorded_utc || "-"])
            )
          : el("div", { className: "empty-state", text: "No ingest errors recorded." }),
      ]);

      const flaggedCard = el("section", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Recent Security / Disagreement / Non-Zero Exit Dispatches" }),
          qualityBadge(flagged.length ? flagged[0].quality : "unavailable"),
        ]),
        flagged.length
          ? buildTable(
              ["Run ID", "Status", "Exit", "Flags", "Started UTC"],
              flagged.map((f) => [
                el("span", { className: "mono", text: f.run_id || f.dispatch_id }),
                authStatusBadge(f.authoritative_status),
                f.guard_exit_code ?? "-",
                flagBadges(f),
                f.guard_started_utc || "-",
              ])
            )
          : el("div", { className: "empty-state", text: "No flagged dispatches recorded." }),
      ]);

      alertGrid.appendChild(blockedCard);
      alertGrid.appendChild(approvalsCard);
      alertGrid.appendChild(errCard);
      alertGrid.appendChild(flaggedCard);
      holder.appendChild(alertGrid);
    })
    .catch((err) => {
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load live state: ${err.message}` }));
    });
}

// 5. TOKENS VIEW
export function renderTokensView(root, { selectedProjectId, showEmptyProjects, apiGet }) {
  let activeGroup = "project";

  const groupSel = el("select", { id: "tokens-group-select", "aria-label": "Group tokens by" }, [
    el("option", { value: "project", text: "project" }),
    el("option", { value: "model", text: "model" }),
    el("option", { value: "iteration", text: "iteration" }),
    el("option", { value: "phase", text: "phase" }),
  ]);

  root.appendChild(
    viewHeading(
      "Tokens",
      "Claude (measured) vs Antigravity (reported) kept separate. Thinking is shown as part of output (never added).",
      el("div", { className: "control-group" }, [
        el("label", { className: "control-label", for: "tokens-group-select", text: "Group by" }),
        groupSel,
      ])
    )
  );

  root.appendChild(
    el("div", { className: "banner banner-info" }, [
      el("span", { text: "Accounting rule: Thinking tokens are part of output and are NEVER added onto output_tokens. Missing metrics are marked unavailable." }),
    ])
  );

  const bodyHolder = el("div", { className: "view-stack" });
  root.appendChild(bodyHolder);

  function fmtTokCell(val, quality, note) {
    if (val === null || val === undefined) {
      return qualityBadge("unavailable", note);
    }
    return metricWithQuality(fmtNum(val), quality || "unavailable", note);
  }

  function loadGroup(grp) {
    clearNode(bodyHolder);
    bodyHolder.appendChild(el("div", { className: "card", text: "Loading token analytics..." }));
    const projParam = selectedProjectId ? `&project=${encodeURIComponent(selectedProjectId)}` : "";
    apiGet(`/api/tokens?group=${encodeURIComponent(grp)}${projParam}`)
      .then((data) => {
        clearNode(bodyHolder);
        let items = data.items || [];
        if (grp === "project" && !showEmptyProjects && !selectedProjectId) {
          const nonEmptyKeys = new Set();
          for (const it of items) {
            if (Number(it.responses || 0) > 0 || Number(it.runs || 0) > 0) {
              nonEmptyKeys.add(it.group_key);
            }
          }
          items = items.filter((it) => nonEmptyKeys.has(it.group_key));
        }
        if (!items.length) {
          bodyHolder.appendChild(el("div", { className: "empty-state", text: "No data recorded yet." }));
          return;
        }

        const claudeItems = items.filter((it) => it.source === "claude");
        const agyItems = items.filter((it) => it.source === "agy");
        const activityItems = items.filter((it) => it.source === "activities");

        if (claudeItems.length) {
          bodyHolder.appendChild(
            el("section", { className: "card" }, [
              el("div", { className: "card-header" }, [
                el("h3", { className: "card-title", text: `Claude Tokens by ${grp}` }),
                qualityBadge("measured"),
              ]),
              buildTable(
                ["Group", "Responses", "Input", "Output (incl. thinking)", "Thinking (part of output, never added)", "Cache Read", "Cache Write (5m / 1h)", "Quality"],
                claudeItems.map((it) => {
                  const cwNote = it.cache_write_5m_tokens !== undefined
                    ? `5m=${fmtNum(it.cache_write_5m_tokens)}, 1h=${fmtNum(it.cache_write_1h_tokens)}`
                    : "";
                  return [
                    it.group_label || "-",
                    it.responses !== undefined ? fmtNum(it.responses) : qualityBadge("unavailable"),
                    fmtTokCell(it.input_tokens, it.input_tokens !== null ? it.quality : "unavailable"),
                    fmtTokCell(it.output_tokens, it.output_tokens !== null ? it.quality : "unavailable"),
                    fmtTokCell(it.thinking_tokens, it.thinking_tokens !== null ? it.quality : "unavailable", "Part of output (never added)"),
                    fmtTokCell(it.cache_read_tokens, it.cache_read_tokens !== null ? it.quality : "unavailable"),
                    fmtTokCell(it.cache_write_tokens, it.cache_write_quality || "unavailable", cwNote),
                    qualityBadge(it.quality),
                  ];
                })
              ),
            ])
          );
        }

        if (agyItems.length) {
          bodyHolder.appendChild(
            el("section", { className: "card" }, [
              el("div", { className: "card-header" }, [
                el("h3", { className: "card-title", text: `Antigravity (agy) Tokens by ${grp}` }),
                qualityBadge("reported"),
              ]),
              buildTable(
                ["Group", "Runs", "Input", "Output (incl. thinking)", "Thinking (part of output, never added)", "Cache Read", "Cache Write", "Quality"],
                agyItems.map((it) => [
                  it.group_label || "-",
                  it.runs !== undefined ? fmtNum(it.runs) : (it.dispatches !== undefined ? fmtNum(it.dispatches) : qualityBadge("unavailable")),
                  fmtTokCell(it.input_tokens, it.quality),
                  fmtTokCell(it.output_tokens, it.quality),
                  fmtTokCell(it.thinking_tokens, it.quality, "Part of output (never added)"),
                  fmtTokCell(it.cache_read_tokens, it.quality),
                  qualityBadge("unavailable", "Antigravity JSON output does not report cache write tokens"),
                  qualityBadge(it.quality),
                ])
              ),
            ])
          );
        }

        if (activityItems.length) {
          bodyHolder.appendChild(
            el("section", { className: "card" }, [
              el("div", { className: "card-header" }, [
                el("h3", { className: "card-title", text: "Phase Token Breakdown (Activities)" }),
                qualityBadge(data.quality),
              ]),
              buildTable(
                ["Phase", "Activities", "Claude Supervision Tokens", "Antigravity Dev Tokens", "Cache Write", "Quality"],
                activityItems.map((it) => [
                  it.group_label || "-",
                  fmtNum(it.count),
                  fmtTokCell(it.supervision_tokens, it.supervision_tokens_quality || "unavailable"),
                  fmtTokCell(it.dev_tokens, it.dev_tokens_quality || "unavailable"),
                  qualityBadge("unavailable"),
                  qualityBadge(it.quality),
                ])
              ),
            ])
          );
        }

        const groupLabels = [];
        const byLabel = new Map();
        for (const it of items) {
          const lbl = it.group_label || it.group_key || "unknown";
          if (!byLabel.has(lbl)) {
            byLabel.set(lbl, { label: lbl, claudeOut: 0, agyOut: 0, claudeThink: 0, agyThink: 0, quality: it.quality });
            groupLabels.push(lbl);
          }
          const rec = byLabel.get(lbl);
          if (it.source === "claude") {
            rec.claudeOut = Number(it.output_tokens || 0);
            rec.claudeThink = Number(it.thinking_tokens || 0);
            if (it.quality === "measured") {
              rec.quality = "measured";
            }
          } else if (it.source === "agy") {
            rec.agyOut = Number(it.output_tokens || 0);
            rec.agyThink = Number(it.thinking_tokens || 0);
          } else if (it.source === "activities") {
            rec.claudeOut = Number(it.supervision_tokens || 0);
            rec.agyOut = Number(it.dev_tokens || 0);
          }
        }

        if (groupLabels.length > 0) {
          const cats = groupLabels.map((l) => byLabel.get(l));
          bodyHolder.appendChild(
            renderBarChart({
              title: `Output & Thinking Tokens by ${grp} (Thinking shown separately, never added)`,
              desc: "Grouped bars comparing Claude output, Antigravity output, and separate thinking tokens without adding thinking onto output.",
              xLabel: grp,
              yLabel: "Tokens",
              categories: cats.map((c) => ({ label: c.label, quality: c.quality })),
              series: [
                { label: "Claude Output", values: cats.map((c) => c.claudeOut), quality: "measured" },
                { label: "agy Output", values: cats.map((c) => c.agyOut), quality: "reported" },
                { label: "Claude Thinking (part of output)", values: cats.map((c) => c.claudeThink), quality: "measured" },
                { label: "agy Thinking (part of output)", values: cats.map((c) => c.agyThink), quality: "reported" },
              ],
            })
          );
        }
      })
      .catch((err) => {
        clearNode(bodyHolder);
        bodyHolder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load tokens: ${err.message}` }));
      });
  }

  groupSel.addEventListener("change", () => {
    activeGroup = groupSel.value || "project";
    loadGroup(activeGroup);
  });

  loadGroup(activeGroup);
}

// 6. QUOTA VIEW
export function renderQuotaView(root, { apiGet, lastQuotaError, refreshQuota }) {
  const refreshBtn = el("button", { type: "button", className: "btn-primary", text: "Refresh Quota" });
  if (refreshQuota) {
    refreshBtn.addEventListener("click", () => refreshQuota());
  }
  root.appendChild(
    viewHeading(
      "Subscription Quota (Account-Wide)",
      "Account-wide subscription quota pools and snapshot history. Kept strictly separate from per-project token statistics.",
      refreshBtn
    )
  );

  root.appendChild(
    el("div", { className: "banner banner-info" }, [
      el("span", { text: "Scope notice: Subscription quota (account-wide — may include other usage) is global to the account and never scoped or attributed per project." }),
    ])
  );

  if (lastQuotaError) {
    root.appendChild(
      el("div", { className: "banner banner-danger", text: `Quota refresh failed: ${lastQuotaError}` })
    );
  }

  const holder = el("div", { className: "view-stack" });
  root.appendChild(holder);

  apiGet("/api/quota")
    .then((data) => {
      const latest = data.latest || [];
      const snapshots = (data.snapshots || []).slice().reverse();
      const nowMs = data.server_utc ? Date.parse(data.server_utc) : Date.now();

      if (!latest.length && !snapshots.length) {
        holder.appendChild(el("div", { className: "empty-state", text: "No quota snapshots recorded yet." }));
        return;
      }

      const sortedLatest = latest.slice().sort((a, b) => {
        const ag = /gemini/i.test(a.pool) ? 0 : 1;
        const bg = /gemini/i.test(b.pool) ? 0 : 1;
        return ag - bg || String(a.pool).localeCompare(String(b.pool));
      });

      const gaugeGrid = el("div", { className: "gauge-grid" });
      for (const q of sortedLatest) {
        gaugeGrid.appendChild(
          renderGaugeCard({
            label: `${q.pool} — Weekly`,
            fraction: q.weekly_remaining,
            resetUtc: q.weekly_reset_utc || q.reset_utc,
            blocked: q.blocked,
            capturedUtc: q.captured_utc,
            nowMs,
            quality: q.weekly_remaining !== null && q.weekly_remaining !== undefined ? q.quality : "unavailable",
            scopeNote: "Subscription quota (account-wide)",
          })
        );
        gaugeGrid.appendChild(
          renderGaugeCard({
            label: `${q.pool} — 5-Hour`,
            fraction: q.h5_remaining,
            resetUtc: q.h5_reset_utc || q.reset_utc,
            blocked: q.blocked,
            capturedUtc: q.captured_utc,
            nowMs,
            quality: q.h5_remaining !== null && q.h5_remaining !== undefined ? q.quality : "unavailable",
            scopeNote: "Subscription quota (account-wide)",
          })
        );
      }
      holder.appendChild(gaugeGrid);

      const geminiSnaps = snapshots.filter((s) => /gemini/i.test(s.pool));
      const chartSnaps = geminiSnaps.length ? geminiSnaps : snapshots;
      const chartPoolName = geminiSnaps.length ? geminiSnaps[0].pool : (chartSnaps[0] ? chartSnaps[0].pool : "Pool");

      holder.appendChild(
        renderLineChart({
          title: `Subscription Quota History (Account-Wide) — ${chartPoolName}`,
          desc: "Line chart showing weekly remaining percentage and 5-hour remaining percentage across recorded snapshots.",
          xLabel: "Captured UTC",
          yLabel: "Remaining (%)",
          points: chartSnaps.map((s) => ({
            label: s.captured_utc,
            weekly: s.weekly_remaining,
            h5: s.h5_remaining,
            quality: s.quality,
          })),
          series: [
            { key: "weekly", label: "Weekly Remaining (%)", shape: "circle" },
            { key: "h5", label: "5-Hour Remaining (%)", shape: "square", dash: "6 3" },
          ],
        })
      );

      const consTotals = data.consumption_totals || [];
      const consRows = data.consumption || [];
      const fmtPctPts = (val) => (val === null || val === undefined ? "unavailable" : `${(Number(val) * 100).toFixed(2)}%`);
      const fmtQDelta = (consumed, replenished, status) => {
        if (status === "replenished_during_dispatch") {
          return replenished !== null && replenished !== undefined
            ? `replenished_during_dispatch (0.00% consumed, +${(replenished * 100).toFixed(2)}%)`
            : "replenished_during_dispatch (0.00% consumed)";
        }
        if (status === "replenished") {
          return replenished !== null && replenished !== undefined
            ? `replenished (+${(replenished * 100).toFixed(2)}%)`
            : "replenished";
        }
        if (status === "outside_dispatch") return "outside_dispatch (not dispatch consumption)";
        if (status === "unchanged") return "0.00% (unchanged)";
        return consumed !== null && consumed !== undefined ? `${(consumed * 100).toFixed(2)}%` : "unavailable";
      };

      if (consTotals.length > 0) {
        holder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: "Quota Consumption Totals (Account-Wide — may include other usage)" }),
              qualityBadge(data.quality || "unavailable"),
            ]),
            el("p", {
              className: "muted",
              text: "Canonical consumption = sum of max(0, before - after) per dispatch. Replenished is reported separately and never subtracted. First-to-last difference is labelled net change.",
            }),
            buildTable(
              ["Pool", "Weekly Consumed", "5h Consumed", "Weekly Replenished", "5h Replenished", "Weekly net change", "5h net change", "Flagged", "Quality"],
              consTotals.map((tot) => [
                tot.pool,
                fmtPctPts(tot.weekly_consumed_total),
                fmtPctPts(tot.h5_consumed_total),
                fmtPctPts(tot.weekly_replenished_total),
                fmtPctPts(tot.h5_replenished_total),
                fmtPctPts(tot.weekly_net_change),
                fmtPctPts(tot.h5_net_change),
                tot.flagged
                  ? statusBadge(`replenished_during_dispatch (${tot.replenished_during_dispatch_count})`, "warn", "warn")
                  : statusBadge("none", "ok", "check"),
                qualityBadge(tot.quality),
              ])
            ),
            consRows.length
              ? buildTable(
                  ["Pool", "Kind", "From UTC", "To UTC", "Weekly Delta", "5h Delta", "Flag", "Attribution", "Quality"],
                  consRows.map((q) => [
                    q.pool,
                    q.transition_kind || "standalone",
                    el("span", { className: "mono", text: q.from_utc }),
                    el("span", { className: "mono", text: q.to_utc }),
                    fmtQDelta(q.weekly_consumed, q.weekly_replenished, q.weekly_status),
                    fmtQDelta(q.h5_consumed, q.h5_replenished, q.h5_status),
                    q.flagged ? statusBadge(q.flag_reason || "replenished_during_dispatch", "warn", "warn") : "-",
                    q.attributable_dispatch_id || q.attribution_status || "unattributable",
                    qualityBadge(q.quality),
                  ])
                )
              : null,
          ].filter(Boolean))
        );
      }

      holder.appendChild(
        el("section", { className: "card" }, [
          el("div", { className: "card-header" }, [
            el("h3", { className: "card-title", text: `Quota Snapshot History (${data.snapshots_total || snapshots.length})` }),
            qualityBadge(data.quality || "unavailable"),
          ]),
          buildTable(
            ["Captured / Age", "Pool", "Weekly Remaining", "5h Remaining", "Blocked", "Weekly Reset UTC", "5h Reset UTC", "Attribution", "Quality"],
            (data.snapshots || []).map((s, idx) => [
              capturedWithAge(s.captured_utc, nowMs, idx === 0),
              s.pool,
              metricWithQuality(fmtPct(s.weekly_remaining), s.weekly_remaining !== null && s.weekly_remaining !== undefined ? s.quality : "unavailable"),
              metricWithQuality(fmtPct(s.h5_remaining), s.h5_remaining !== null && s.h5_remaining !== undefined ? s.quality : "unavailable"),
              s.blocked ? statusBadge("blocked", "danger", "shield-x") : statusBadge("ok", "ok", "check"),
              s.weekly_reset_utc || s.reset_utc || "unavailable",
              s.h5_reset_utc || s.reset_utc || "unavailable",
              s.attribution_status || "unattributable",
              qualityBadge(s.quality),
            ])
          ),
        ])
      );
    })
    .catch((err) => {
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load quota: ${err.message}` }));
    });
}

// 7. DISPATCHES VIEW (sortable + filterable)
export function renderDispatchesView(root, { selectedProjectId, apiGet }) {
  root.appendChild(
    viewHeading(
      "Dispatches",
      selectedProjectId ? "Filtered to selected project; guard values win over advisory wrapper records." : "All dispatches; guard values win over advisory wrapper records."
    )
  );

  const filterState = {
    kind: "dispatch",
    guarded: "all",
    status: "all",
    flag: "all",
    search: "",
    sortKey: "started",
    sortDir: "desc",
  };

  const kindSel = el("select", { id: "disp-filter-kind" }, [
    el("option", { value: "dispatch", text: "Dispatches only" }),
    el("option", { value: "utility", text: "Utility calls" }),
    el("option", { value: "all", text: "All records" }),
  ]);
  const guardedSel = el("select", { id: "disp-filter-guarded" }, [
    el("option", { value: "all", text: "All" }),
    el("option", { value: "guarded", text: "Guarded only" }),
    el("option", { value: "unguarded", text: "Unguarded only" }),
    el("option", { value: "unknown", text: "Unknown" }),
  ]);
  const statusSel = el("select", { id: "disp-filter-status" }, [el("option", { value: "all", text: "All statuses" })]);
  const flagSel = el("select", { id: "disp-filter-flag" }, [
    el("option", { value: "all", text: "All" }),
    el("option", { value: "any", text: "Any flag" }),
    el("option", { value: "security", text: "Security flag" }),
    el("option", { value: "disagreement", text: "Disagreement flag" }),
  ]);
  const searchInp = el("input", { id: "disp-filter-search", type: "search", placeholder: "Run ID, model, project, args..." });

  const filterBar = el("div", { className: "filter-bar" }, [
    el("div", { className: "filter-field" }, [el("label", { for: "disp-filter-kind", text: "Kind" }), kindSel]),
    el("div", { className: "filter-field" }, [el("label", { for: "disp-filter-guarded", text: "Guarded" }), guardedSel]),
    el("div", { className: "filter-field" }, [el("label", { for: "disp-filter-status", text: "Auth Status" }), statusSel]),
    el("div", { className: "filter-field" }, [el("label", { for: "disp-filter-flag", text: "Flags" }), flagSel]),
    el("div", { className: "filter-field" }, [el("label", { for: "disp-filter-search", text: "Search" }), searchInp]),
  ]);

  const card = el("section", { className: "card" }, [filterBar]);
  const tableHolder = el("div", {});
  card.appendChild(tableHolder);
  root.appendChild(card);

  let allDispatches = [];

  function sortValue(d, key) {
    if (key === "run_id") return String(d.run_id || d.dispatch_id || "");
    if (key === "project") return String(d.project_display_name || d.project_name || d.project_id || "");
    if (key === "model") return String(d.actual_model || d.requested_model || "");
    if (key === "guarded") return d.guarded === 1 ? 2 : (d.guarded === 0 ? 0 : 1);
    if (key === "status") return String(d.authoritative_status || "");
    if (key === "exit") return d.guard_exit_code !== null && d.guard_exit_code !== undefined ? Number(d.guard_exit_code) : 999999;
    if (key === "duration") return d.guard_duration_s !== null && d.guard_duration_s !== undefined ? Number(d.guard_duration_s) : -1;
    if (key === "flags") return (d.security_flag ? 2 : 0) + (d.disagreement_flag ? 1 : 0);
    return String(d.guard_started_utc || d.wrapper_started_utc || "");
  }

  function renderTable() {
    clearNode(tableHolder);
    const q = filterState.search.trim().toLowerCase();
    const filtered = allDispatches.filter((d) => {
      const dkind = d.dispatch_kind || "dispatch";
      if (filterState.kind !== "all" && dkind !== filterState.kind) return false;
      if (filterState.guarded === "guarded" && d.guarded !== 1) return false;
      if (filterState.guarded === "unguarded" && d.guarded !== 0) return false;
      if (filterState.guarded === "unknown" && d.guarded !== null && d.guarded !== undefined) return false;
      if (filterState.status !== "all" && (d.authoritative_status || "unverified") !== filterState.status) return false;
      if (filterState.flag === "security" && !d.security_flag) return false;
      if (filterState.flag === "disagreement" && !d.disagreement_flag) return false;
      if (filterState.flag === "any" && !d.security_flag && !d.disagreement_flag) return false;
      if (q) {
        const hay = `${d.run_id || ""} ${d.project_display_name || d.project_name || ""} ${d.actual_model || ""} ${d.requested_model || ""} ${d.selection_reason || ""} ${d.args_preview || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      const va = sortValue(a, filterState.sortKey);
      const vb = sortValue(b, filterState.sortKey);
      let cmp = 0;
      if (typeof va === "number" && typeof vb === "number") {
        cmp = va - vb;
      } else {
        cmp = String(va).localeCompare(String(vb));
      }
      return filterState.sortDir === "asc" ? cmp : -cmp;
    });

    if (!filtered.length) {
      tableHolder.appendChild(el("div", { className: "empty-state", text: "No matching dispatches recorded." }));
      return;
    }

    const cols = [
      { key: "run_id", label: "Run ID" },
      { key: "project", label: "Project" },
      { key: "model", label: "Model" },
      { key: "guarded", label: "Guarded" },
      { key: "status", label: "Auth Status" },
      { key: "exit", label: "Guard Exit" },
      { key: "duration", label: "Duration" },
      { key: "flags", label: "Flags" },
      { key: null, label: "Details" },
    ];

    const theadTr = el("tr");
    for (const col of cols) {
      if (!col.key) {
        theadTr.appendChild(el("th", { scope: "col", text: col.label }));
        continue;
      }
      const isSorted = filterState.sortKey === col.key;
      const arrow = isSorted ? (filterState.sortDir === "asc" ? " ▲" : " ▼") : "";
      const btn = el("button", {
        type: "button",
        className: "sort-btn",
        text: `${col.label}${arrow}`,
      });
      btn.addEventListener("click", () => {
        if (filterState.sortKey === col.key) {
          filterState.sortDir = filterState.sortDir === "asc" ? "desc" : "asc";
        } else {
          filterState.sortKey = col.key;
          filterState.sortDir = "asc";
        }
        renderTable();
      });
      const th = el("th", {
        scope: "col",
        "aria-sort": isSorted ? (filterState.sortDir === "asc" ? "ascending" : "descending") : "none",
      }, btn);
      theadTr.appendChild(th);
    }

    const tbody = el("tbody");
    for (const d of filtered) {
      const durVal = d.guard_duration_s !== null && d.guard_duration_s !== undefined
        ? fmtDuration(d.guard_duration_s)
        : (d.wrapper_duration_s !== null && d.wrapper_duration_s !== undefined ? fmtDuration(d.wrapper_duration_s) : "unavailable");
      const durQual = d.guard_duration_s !== null && d.guard_duration_s !== undefined
        ? (d.guard_ended_quality || d.guard_quality || "measured")
        : (d.wrapper_duration_s !== null && d.wrapper_duration_s !== undefined ? "reported" : "unavailable");

      const detailRow = el("tr", { className: "row-details", hidden: true });
      const detailCell = el("td", { colspan: cols.length });
      const dec = d.selection_decision;
      const decSummary = dec
        ? `${dec.decision_id} (${dec.policy_version || "-"}) · ${dec.complexity || "-"} failures=${dec.failures ?? 0} cat=${dec.category || "-"} start=${dec.start_index ?? "-"}${dec.learned_from ? ` learned=${dec.learned_from}` : ""} · [${(dec.candidates || []).map((c) => `${c.model}: ${c.status} (${c.reason || "-"})`).join("; ")}]`
        : (d.selection_decision_note || "No selection decision recorded (manual choice)");
      detailCell.appendChild(
        el("div", { className: "muted" }, [
          el("div", { text: `Kind: ${d.dispatch_kind || "dispatch"} | Args: ${d.args_preview || "unavailable"}` }),
          el("div", { text: `Selection reason: ${d.selection_reason || "unavailable"} | Risk: ${d.risk_class || "unavailable"}` }),
          el("div", { text: `Selection decision: ${decSummary}` }),
          el("div", { text: `Guard: state=${d.guard_state || "-"} started=${d.guard_started_utc || "-"} ended=${d.guard_ended_utc || "-"} [${d.guard_ended_quality || "-"}]` }),
          el("div", { text: `Wrapper: argv0=${d.wrapper_argv0 || "-"} state=${d.wrapper_state || "-"} exit=${d.wrapper_exit_code ?? "-"} verdict=${d.wrapper_verdict || "-"}` }),
          d.security_reason ? el("div", { text: `Security reason: ${d.security_reason}` }) : null,
          d.disagreement_reason ? el("div", { text: `Disagreement reason: ${d.disagreement_reason}` }) : null,
        ])
      );
      detailRow.appendChild(detailCell);

      const toggleBtn = el("button", { type: "button", className: "btn-ghost", "aria-expanded": "false", text: "Inspect" });
      toggleBtn.addEventListener("click", () => {
        const open = !detailRow.hidden;
        detailRow.hidden = open;
        toggleBtn.setAttribute("aria-expanded", open ? "false" : "true");
        toggleBtn.textContent = open ? "Inspect" : "Hide";
      });

      const runCell = el("span", { className: "badge-group" }, [
        el("span", { className: "mono", text: d.run_id || d.dispatch_id }),
        d.dispatch_kind === "utility" ? statusBadge("utility", "info", "info", "Utility/quota CLI call") : null,
      ]);

      const tr = el("tr", {}, [
        el("td", {}, runCell),
        el("td", {}, d.project_display_name || d.project_name || d.project_id || "unavailable"),
        el("td", {}, d.actual_model || d.requested_model || "unavailable"),
        el("td", {}, guardedBadge(d.guarded)),
        el("td", {}, authStatusBadge(d.authoritative_status)),
        el("td", {}, d.guard_exit_code !== null && d.guard_exit_code !== undefined
          ? metricWithQuality(String(d.guard_exit_code), d.guard_quality || "measured")
          : qualityBadge("unavailable")),
        el("td", {}, metricWithQuality(durVal, durQual)),
        el("td", {}, flagBadges(d)),
        el("td", {}, toggleBtn),
      ]);
      tbody.appendChild(tr);
      tbody.appendChild(detailRow);
    }

    tableHolder.appendChild(el("div", { className: "table-wrap" }, el("table", {}, [el("thead", {}, theadTr), tbody])));
  }

  const qs = selectedProjectId ? `?project=${encodeURIComponent(selectedProjectId)}` : "";
  apiGet(`/api/dispatches${qs}`)
    .then((data) => {
      allDispatches = data.dispatches || [];
      const statuses = Array.from(new Set(allDispatches.map((d) => d.authoritative_status || "unverified"))).sort();
      for (const s of statuses) {
        statusSel.appendChild(el("option", { value: s, text: s }));
      }
      renderTable();
    })
    .catch((err) => {
      tableHolder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load dispatches: ${err.message}` }));
    });

  kindSel.addEventListener("change", () => {
    filterState.kind = kindSel.value;
    renderTable();
  });
  guardedSel.addEventListener("change", () => {
    filterState.guarded = guardedSel.value;
    renderTable();
  });
  statusSel.addEventListener("change", () => {
    filterState.status = statusSel.value;
    renderTable();
  });
  flagSel.addEventListener("change", () => {
    filterState.flag = flagSel.value;
    renderTable();
  });
  searchInp.addEventListener("input", () => {
    filterState.search = searchInp.value;
    renderTable();
  });
}

// 8. REPORTS VIEW (deterministic period/project reports & evidence ZIP via GET-only API)
export function renderReportsView(root, { projects, selectedProjectId, showEmptyProjects, apiGet }) {
  root.appendChild(
    viewHeading(
      "Reports & Evidence Export",
      "Deterministic, zero-AI rollups (UTC period boundaries) with Markdown, self-contained HTML, CSV, JSON, and hashed evidence ZIP downloads."
    )
  );

  const periodSel = el("select", { id: "rep-period-select", "aria-label": "Report period" }, [
    el("option", { value: "all", text: "All time" }),
    el("option", { value: "day", text: "Day (UTC)" }),
    el("option", { value: "week", text: "Week (UTC)" }),
    el("option", { value: "month", text: "Month (UTC)" }),
  ]);

  const projSel = el("select", { id: "rep-project-select", "aria-label": "Report project scope" }, [
    el("option", { value: "all", text: "All projects (global)" }),
  ]);
  const visibleProjs = (projects || []).filter(
    (p) => showEmptyProjects || p.has_data !== false || p.project_id === selectedProjectId
  );
  for (const p of visibleProjs) {
    projSel.appendChild(el("option", { value: p.project_id, text: p.display_name || p.name || p.project_id }));
  }
  if (selectedProjectId && visibleProjs.some((p) => p.project_id === selectedProjectId)) {
    projSel.value = selectedProjectId;
  }

  const genBtn = el("button", { type: "button", className: "btn-primary", id: "rep-generate-btn", text: "Generate Report" });

  const controlsCard = el("section", { className: "card" }, [
    el("div", { className: "filter-bar" }, [
      el("div", { className: "filter-field" }, [el("label", { for: "rep-period-select", text: "Period (UTC)" }), periodSel]),
      el("div", { className: "filter-field" }, [el("label", { for: "rep-project-select", text: "Project" }), projSel]),
      el("div", { className: "filter-field" }, [genBtn]),
    ]),
  ]);
  root.appendChild(controlsCard);

  const outHolder = el("div", { className: "view-stack" });
  root.appendChild(outHolder);

  function loadReport() {
    clearNode(outHolder);
    outHolder.appendChild(el("div", { className: "card", text: "Generating deterministic report artifacts..." }));
    const period = periodSel.value || "all";
    const proj = projSel.value || "all";
    apiGet(`/api/reports?period=${encodeURIComponent(period)}&project=${encodeURIComponent(proj)}`)
      .then((res) => {
        clearNode(outHolder);
        const rep = res.report || {};
        const downloads = res.downloads || [];
        const t = rep.totals || {};
        const c = t.claude || {};
        const a = t.agy || {};
        const d = t.dispatches || {};
        const qc = t.quota_consumption || [];

        const dlCard = el("section", { className: "card" }, [
          el("div", { className: "card-header" }, [
            el("h3", { className: "card-title", text: `Generated Downloads (${downloads.length})` }),
            el("span", {
              className: "muted",
              text: `Period: ${rep.period} (${rep.period_start_utc || "unbounded"} to ${rep.period_end_utc || "unbounded"})`,
            }),
          ]),
        ]);
        if (res.evidence_error) {
          dlCard.appendChild(el("div", { className: "banner banner-warn", text: `Evidence ZIP unavailable: ${res.evidence_error}` }));
        }
        const dlList = el("div", { className: "badge-group" });
        for (const item of downloads) {
          dlList.appendChild(
            el("a", {
              className: "nav-link",
              href: item.url,
              download: item.filename,
              text: `${item.label} (${fmtNum(item.size_bytes)} B)`,
            })
          );
        }
        dlCard.appendChild(dlList);
        outHolder.appendChild(dlCard);

        // Totals preview
        outHolder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: "Totals Summary" }),
              qualityBadge(c.quality || d.quality || "unavailable"),
            ]),
            buildTable(
              ["Source", "Metric", "Value", "Quality"],
              [
                ["Claude", "Responses", fmtNum(c.responses), qualityBadge(c.quality)],
                ["Claude", "Input / Output (incl. thinking) / Thinking", `${fmtNum(c.input_tokens)} / ${fmtNum(c.output_tokens)} / ${fmtNum(c.thinking_tokens)}`, qualityBadge(c.quality)],
                ["Claude", "Cache Read / Cache Write", `${fmtNum(c.cache_read_tokens)} / ${fmtNum(c.cache_write_tokens)}`, qualityBadge(c.quality)],
                ["agy", "Runs with usage", fmtNum(a.runs_with_usage), qualityBadge(a.quality)],
                ["agy", "Input / Output / Thinking (separate)", `${fmtNum(a.input_tokens)} / ${fmtNum(a.output_tokens)} / ${fmtNum(a.thinking_tokens)}`, qualityBadge(a.quality)],
                ["agy", "Cache Read / Cache Write", `${fmtNum(a.cache_read_tokens)} / unavailable`, qualityBadge(a.quality)],
                ["Dispatches", `Total (utility excluded: ${fmtNum(d.utility_calls)})`, fmtNum(d.total), qualityBadge(d.quality)],
                ["Dispatches", "Guarded / Unguarded / Disagreements", `${fmtNum(d.guarded)} / ${fmtNum(d.unguarded)} / ${fmtNum(d.disagreements)}`, qualityBadge(d.quality)],
              ]
            ),
          ])
        );

        // Quota consumption preview
        const fmtQcDelta = (consumed, replenished, status) => {
          if (status === "replenished_during_dispatch") {
            return replenished !== null && replenished !== undefined
              ? `replenished_during_dispatch (0.00% consumed, +${(replenished * 100).toFixed(2)}%)`
              : "replenished_during_dispatch (0.00% consumed)";
          }
          if (status === "replenished") {
            return replenished !== null && replenished !== undefined
              ? `replenished (+${(replenished * 100).toFixed(2)}%)`
              : "replenished";
          }
          if (status === "outside_dispatch") {
            return "outside_dispatch (not dispatch consumption)";
          }
          if (status === "unchanged") {
            return "0.00% (unchanged)";
          }
          if (consumed !== null && consumed !== undefined) {
            return `${(consumed * 100).toFixed(2)}%`;
          }
          return "unavailable";
        };
        const fmtQcPct = (v) => (v === null || v === undefined ? "unavailable" : `${(Number(v) * 100).toFixed(2)}%`);
        const qct = t.quota_consumption_totals || [];
        outHolder.appendChild(
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: "Quota Consumption Between Snapshots (Account-Wide — may include other usage)" }),
            buildTable(
              ["Pool", "Kind", "From UTC", "To UTC", "Weekly Delta", "5h Delta", "Flag", "Attribution", "Dispatch", "Quality"],
              qc.map((q) => [
                q.pool,
                q.transition_kind || "standalone",
                el("span", { className: "mono", text: q.from_utc }),
                el("span", { className: "mono", text: q.to_utc }),
                fmtQcDelta(q.weekly_consumed, q.weekly_replenished, q.weekly_status),
                fmtQcDelta(q.h5_consumed, q.h5_replenished, q.h5_status),
                q.flagged ? statusBadge(q.flag_reason || "replenished_during_dispatch", "warn", "warn") : "-",
                q.attribution_status,
                q.attributable_dispatch_id || "unattributable",
                qualityBadge(q.quality),
              ]),
              "No quota snapshot transitions in this period."
            ),
            qct.length
              ? el("div", { style: "margin-top:10px" }, [
                  el("h4", { className: "card-title", text: "Consumption Totals (Account-Wide — may include other usage; Replenished Never Subtracted)" }),
                  buildTable(
                    ["Pool", "Weekly Consumed", "5h Consumed", "Weekly Replenished", "5h Replenished", "Weekly net change", "5h net change", "Consumed Pairs", "Replenished", "Flagged", "Quality"],
                    qct.map((tot) => [
                      tot.pool,
                      fmtQcPct(tot.weekly_consumed_total),
                      fmtQcPct(tot.h5_consumed_total),
                      fmtQcPct(tot.weekly_replenished_total),
                      fmtQcPct(tot.h5_replenished_total),
                      fmtQcPct(tot.weekly_net_change),
                      fmtQcPct(tot.h5_net_change),
                      fmtNum(tot.consumed_transitions),
                      fmtNum(tot.replenished_transitions),
                      tot.flagged ? statusBadge(`flagged (${tot.replenished_during_dispatch_count})`, "warn", "warn") : "0",
                      qualityBadge(tot.quality),
                    ])
                  ),
                ])
              : null,
          ].filter(Boolean))
        );

        // Per-model + Daily trend preview
        outHolder.appendChild(
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: "Per-Model Summary" }),
            buildTable(
              ["Source", "Model", "Usage Count", "Dispatches", "Output", "Thinking", "Cache Read", "Quality"],
              (rep.per_model || []).map((m) => [
                m.source,
                m.model,
                fmtNum(m.count),
                m.dispatches !== null && m.dispatches !== undefined ? fmtNum(m.dispatches) : "-",
                fmtNum(m.output_tokens),
                fmtNum(m.thinking_tokens),
                fmtNum(m.cache_read_tokens),
                qualityBadge(m.quality),
              ]),
              "No model data in this period."
            ),
          ])
        );

        outHolder.appendChild(
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: "Daily Trend (UTC)" }),
            buildTable(
              ["Date (UTC)", "Claude Resp", "Claude Out", "agy Runs", "agy Out", "Dispatches", "Disagreements", "Quality"],
              (rep.daily_trend || []).map((day) => [
                el("span", { className: "mono", text: day.date_utc }),
                fmtNum(day.claude_responses),
                fmtNum(day.claude_output_tokens),
                fmtNum(day.agy_runs),
                fmtNum(day.agy_output_tokens),
                fmtNum(day.dispatches_total),
                fmtNum(day.disagreements),
                qualityBadge(day.quality),
              ]),
              "No daily activity in this period."
            ),
          ])
        );

        const trRes = rep.test_results || {};
        const trPerProj = trRes.per_project || [];
        const trOther = (trRes.supervisor_intermediate || []).concat(trRes.developer_reported || []);
        outHolder.appendChild(
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: "Test Results: Final Verified vs Intermediate / Developer" }),
            buildTable(
              ["Project", "Role", "Passed / Failed / Skipped", "Exit", "Recorded UTC", "Verification", "Quality"],
              trPerProj.map((tp) => {
                const fv = tp.final_verified;
                if (!fv) {
                  return [tp.project_name, statusBadge("none", "warn", "warn"), "No final verified test result recorded", "-", "-", "-", qualityBadge("unavailable")];
                }
                const hasC = fv.passed !== null && fv.passed !== undefined && fv.failed !== null && fv.failed !== undefined;
                return [
                  tp.project_name,
                  testRoleBadge("final_verified"),
                  hasC ? `${fmtNum(fv.passed)} / ${fmtNum(fv.failed)} / ${fmtNum(fv.skipped ?? 0)}` : "counts unavailable",
                  fv.exit_code ?? "-",
                  fv.recorded_utc || "unavailable",
                  fv.verified_ref || "-",
                  qualityBadge(fv.quality),
                ];
              }),
              "No final verified test result recorded"
            ),
            trOther.length
              ? el("div", { style: "margin-top:10px" }, [
                  el("h4", { className: "card-title", text: "Intermediate & Developer-Reported Test Runs (Separate)" }),
                  buildTable(
                    ["Project", "Run ID", "Role", "Command", "Passed / Failed / Skipped", "Exit", "Recorded UTC", "Quality"],
                    trOther.map((tr) => {
                      const hasC = tr.passed !== null && tr.passed !== undefined && tr.failed !== null && tr.failed !== undefined;
                      return [
                        tr.project_name,
                        el("span", { className: "mono", text: tr.test_run_id }),
                        testRoleBadge(tr.role),
                        tr.command || "-",
                        hasC ? `${fmtNum(tr.passed)} / ${fmtNum(tr.failed)} / ${fmtNum(tr.skipped ?? 0)}` : "counts unavailable",
                        tr.exit_code ?? "-",
                        tr.recorded_utc || "unavailable",
                        qualityBadge(tr.quality),
                      ];
                    })
                  ),
                ])
              : null,
          ].filter(Boolean))
        );
      })
      .catch((err) => {
        clearNode(outHolder);
        outHolder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to generate report: ${err.message}` }));
      });
  }

  genBtn.addEventListener("click", loadReport);
  periodSel.addEventListener("change", loadReport);
  projSel.addEventListener("change", loadReport);
  loadReport();
}

// 9. INGEST ERRORS VIEW
export function renderIngestErrorsView(root, { apiGet }) {
  root.appendChild(viewHeading("Ingest Errors", "Malformed or unreadable telemetry files captured during ingest."));
  const card = el("section", { className: "card" }, [el("div", { text: "Loading ingest errors..." })]);
  root.appendChild(card);

  apiGet("/api/ingest-errors")
    .then((data) => {
      clearNode(card);
      const errs = data.errors || [];
      card.appendChild(
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: `Recorded Errors (${errs.length})` }),
          qualityBadge(errs.length ? "measured" : "unavailable"),
        ])
      );
      card.appendChild(
        buildTable(
          ["File", "Redacted Path", "Source Kind", "Error Kind", "Reason", "Recorded UTC", "Quality"],
          errs.map((e) => [
            el("span", { className: "mono", text: e.file_name || "-" }),
            el("span", { className: "mono", text: e.redacted_path || "-" }),
            e.source_kind || "-",
            e.error_kind || "-",
            e.reason || "-",
            e.recorded_utc || "-",
            qualityBadge(e.quality || "measured"),
          ]),
          "No ingest errors recorded."
        )
      );
    })
    .catch((err) => {
      clearNode(card);
      card.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load ingest errors: ${err.message}` }));
    });
}

// 10. MODELS ANALYTICS VIEW
export function renderModelsView(root, { selectedProjectId, apiGet }) {
  const rootStack = el("div", { className: "view-stack" });
  root.appendChild(rootStack);
  root = rootStack;

  const dimSelect = el("select", { "aria-label": "Comparison dimension" }, [
    el("option", { value: "model", text: "By Model" }),
    el("option", { value: "language", text: "By Language" }),
    el("option", { value: "category", text: "By Category" }),
    el("option", { value: "project", text: "By Project" }),
    el("option", { value: "plugin_version", text: "By Plugin Version" }),
  ]);

  root.appendChild(
    viewHeading(
      "Model Analytics & Adaptive Policy",
      "Quality-gate-first comparisons within size bands (S/M/L), full-cycle cost, and suggestions-only policy advice.",
      el("div", { className: "control-group" }, [
        el("span", { className: "control-label", text: "Slice" }),
        dimSelect,
      ])
    )
  );

  const holder = el("div", { className: "view-stack" }, [
    el("section", { className: "card", text: "Loading model analytics..." }),
  ]);
  root.appendChild(holder);

  const qStr = selectedProjectId ? `?project=${encodeURIComponent(selectedProjectId)}` : "";
  apiGet(`/api/models${qStr}`)
    .then((data) => {
      const policy = data.policy || {};
      const comparisons = data.comparisons || {};
      const tasks = data.full_cycle_tasks || [];
      const advice = data.advice || [];
      const decisions = data.model_decisions || [];

      function drawDim() {
        clearNode(holder);
        const dim = dimSelect.value || "model";
        const rows = comparisons[dim] || [];

        holder.appendChild(
          el("div", { className: "banner banner-info" }, [
            el("strong", { text: `Policy v${policy.policy_version || "-"}` }),
            el("span", {
              text: ` · ${policy.approval_status || (policy.approved_utc ? `Approved: ${policy.approved_utc}` : "proposed policy - not approved by the user")} · Min sample size n=${data.min_sample_size || 3} ('insufficient data' below) · Downgrade requires >= ${policy.min_verified_successes_for_downgrade || 5} verified clean successes · Suggestions only (no auto-config changes).`,
            }),
          ])
        );

        if (rows.length > 0) {
          const cats = rows.map((r) => ({
            label: `${r.dimension_value} (${r.size_band})`,
            fullLabel: `${r.dimension_value} [${r.model}, size=${r.size_band}, n=${r.sample_size}]`,
            quality: r.quality || "unavailable",
          }));
          holder.appendChild(
            renderBarChart({
              title: `Full-Cycle Token Cost by ${dim} (within size bands)`,
              desc: "Average agy developer tokens vs Claude supervision tokens per activity slice.",
              xLabel: `${dim} (size band)`,
              yLabel: "Avg Tokens",
              categories: cats,
              series: [
                { label: "Avg agy Dev Tokens", values: rows.map((r) => r.avg_dev_tokens || 0), quality: "reported" },
                { label: "Avg Claude Supervision Tokens", values: rows.map((r) => r.avg_supervision_tokens || 0), quality: "measured" },
              ],
            })
          );
        }

        holder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: `Model Comparison Matrix (${dim}, Quality Gate Ranked First)` }),
              qualityBadge(rows.length ? rows[0].quality : "unavailable"),
            ]),
            buildTable(
              ["Slice", "Model", "Size", "n", "Sample Status", "Gate Pass %", "Avg Dev Tok", "Avg Sup Tok", "Avg Total Tok", "Avg Corr", "Avg Wall", "Quality"],
              rows.map((r) => [
                r.dimension_value,
                r.model,
                r.size_band,
                fmtNum(r.sample_size),
                r.insufficient_data
                  ? statusBadge("insufficient data", "warn", "warn", `n=${r.sample_size} < 3`)
                  : statusBadge("sufficient", "ok", "check"),
                `${(Number(r.quality_gate_pass_rate || 0) * 100).toFixed(0)}%`,
                fmtNum(r.avg_dev_tokens),
                fmtNum(r.avg_supervision_tokens),
                fmtNum(r.avg_total_tokens),
                r.avg_correction_iterations !== null ? String(r.avg_correction_iterations) : "unavailable",
                fmtDuration(r.avg_wall_clock_s),
                qualityBadge(r.quality),
              ]),
              "No activity slices recorded yet."
            ),
          ])
        );

        holder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: `Adaptive Selection Advice (Suggestions Only, ${advice.length})` }),
              statusBadge("suggestions only", "info", "info", "Never modifies configuration automatically"),
            ]),
            buildTable(
              ["Category", "Risk", "Size", "n", "Verified Clean", "Policy Model", "Suggested Model", "Action", "Reasons", "Quality"],
              advice.map((a) => [
                a.task_category,
                a.risk_class,
                a.size_band,
                a.insufficient_data ? `${a.sample_size} (insufficient data)` : fmtNum(a.sample_size),
                fmtNum(a.verified_clean_successes),
                el("span", { className: "mono", text: a.current_policy_model }),
                el("span", { className: "mono", text: a.recommended_model }),
                statusBadge(
                  a.action,
                  a.action === "escalate" ? "danger" : a.action === "downgrade_candidate" ? "ok" : "neutral",
                  a.action === "escalate" ? "warn" : "info"
                ),
                (a.reasons || []).join("; ") || "-",
                qualityBadge(a.quality || "unavailable"),
              ]),
              "No adaptive selection advice slices available."
            ),
          ])
        );

        holder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: `Full-Cycle Task Breakdown (${tasks.length})` }),
              qualityBadge(tasks.length ? tasks[0].quality : "unavailable"),
            ]),
            buildTable(
              ["Quality Gate", "Project", "Model", "Decision", "Lang / Cat", "Risk (Comp/Decl)", "Size", "Dev Tok", "Sup Tok", "Tests P/F", "Corr / Intv", "Wall", "Quality"],
              tasks.map((t) => [
                t.quality_gate_passed
                  ? statusBadge("PASS", "ok", "check", "Verified & clean quality gate")
                  : statusBadge("FAIL", "danger", "shield-x", (t.quality_gate_reasons || []).join(", ")),
                t.project_name || "-",
                t.model || "unknown",
                t.selection_decision
                  ? el("span", { className: "mono", text: `${t.selection_decision.decision_id} (${t.selection_decision.policy_version || "-"})` })
                  : (t.selection_decision_note || "No selection decision recorded (manual choice)"),
                `${t.language} / ${t.category}`,
                `${t.computed_risk} / ${t.declared_risk}`,
                t.size_band,
                fmtNum(t.dev_tokens),
                fmtNum(t.supervision_tokens),
                t.test_pass !== null ? `${t.test_pass}/${t.test_fail || 0}` : "unavailable",
                `${t.correction_iterations} / ${t.intervention_count}`,
                fmtDuration(t.wall_clock_s),
                qualityBadge(t.quality),
              ]),
              "No task activity records yet."
            ),
          ])
        );

        holder.appendChild(
          el("section", { className: "card" }, [
            el("div", { className: "card-header" }, [
              el("h3", { className: "card-title", text: `Model Selection Decisions (${decisions.length})` }),
              qualityBadge(decisions.length ? "measured" : "unavailable"),
            ]),
            buildTable(
              ["UTC", "Decision ID", "Policy", "Inputs", "Selected", "Candidates", "Quota Snapshot"],
              decisions.map((dec) => [
                dec.utc || "-",
                el("span", { className: "mono", text: dec.decision_id }),
                el("span", { className: "mono", text: dec.policy_version || "-" }),
                `${dec.complexity || "-"} / fail=${dec.failures ?? 0} / ${dec.category || "-"} / start=${dec.start_index ?? "-"}${dec.learned_from ? ` / learned=${dec.learned_from}` : ""}`,
                dec.selected_model ? `${dec.selected_model} (${dec.selected_pool || "-"})` : (dec.outcome || "blocked"),
                (dec.candidates || []).map((c) => `${c.model}:${c.status}(${c.reason || "-"})`).join("; ") || "-",
                Object.entries(dec.quota_snapshot || {}).map(([p, s]) => `${p}:${s.status}(w=${s.weekly_remaining ?? "-"},5h=${s.h5_remaining ?? "-"})`).join("; ") || "-",
              ]),
              "No selection decision recorded (manual choice)"
            ),
          ])
        );
      }

      dimSelect.addEventListener("change", drawDim);
      drawDim();
    })
    .catch((err) => {
      clearNode(holder);
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load model analytics: ${err.message}` }));
    });
}

// 11. EFFICIENCY INTELLIGENCE VIEW
export function renderEfficiencyView(root, { selectedProjectId, apiGet }) {
  const rootStack = el("div", { className: "view-stack" });
  root.appendChild(rootStack);
  root = rootStack;

  root.appendChild(
    viewHeading(
      "Efficiency Intelligence",
      "Deterministic efficiency findings with documented thresholds and evidence links (zero AI calls)."
    )
  );
  const holder = el("div", { className: "view-stack" }, [
    el("section", { className: "card", text: "Evaluating efficiency rules..." }),
  ]);
  root.appendChild(holder);

  const qStr = selectedProjectId ? `?project=${encodeURIComponent(selectedProjectId)}` : "";
  apiGet(`/api/efficiency${qStr}`)
    .then((data) => {
      clearNode(holder);
      const findings = data.findings || [];
      const catalog = data.rules_catalog || [];
      const bySev = data.by_severity || {};

      holder.appendChild(
        el("div", { className: "kpi-grid" }, [
          kpiTile("Total Findings", fmtNum(findings.length), findings.length ? "measured" : "unavailable", "Deterministic rule matches"),
          kpiTile("High Severity", fmtNum(bySev.high || 0), "measured", "Unguarded / guard disagreements / >=3 corrections"),
          kpiTile("Medium Severity", fmtNum(bySev.medium || 0), "measured", "Polling / high cache / repeated cmds / >1 correction"),
          kpiTile("Low Severity", fmtNum(bySev.low || 0), "measured", "Utility ratio / intra-session idle gaps"),
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("div", { className: "card-header" }, [
            el("h3", { className: "card-title", text: `Efficiency Findings (${findings.length})` }),
            qualityBadge(data.quality || "unavailable"),
          ]),
          buildTable(
            ["Severity", "Rule", "Project", "Finding", "Observed", "Threshold", "Evidence", "Quality"],
            findings.map((f) => [
              statusBadge(
                f.severity,
                f.severity === "high" ? "danger" : f.severity === "medium" ? "warn" : "info",
                f.severity === "high" ? "shield-x" : "warn"
              ),
              el("span", { className: "mono", text: f.rule_id }),
              f.project_name || "global",
              f.summary,
              String(f.observed_value),
              f.threshold,
              el("span", { className: "badge-group" }, [
                el("a", { className: "nav-link", href: f.evidence_route || "#overview", text: f.evidence_route || "#overview" }),
                ...(f.evidence_refs || []).map((ref) => el("span", { className: "meta-pill mono", text: ref })),
              ]),
              qualityBadge(f.quality || "measured"),
            ]),
            "No efficiency findings triggered."
          ),
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: `Documented Rules & Thresholds (${catalog.length})` }),
          buildTable(
            ["Rule ID", "Rule Name", "Default Severity", "Threshold", "Description"],
            catalog.map((r) => [
              el("span", { className: "mono", text: r.rule_id }),
              r.name,
              r.default_severity,
              r.threshold,
              r.description,
            ])
          ),
        ])
      );
    })
    .catch((err) => {
      clearNode(holder);
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load efficiency findings: ${err.message}` }));
    });
}

// 12. QUALITY VIEW
function fmtTestRunOutcome(passed, failed, countsAvailable, exitCode) {
  if (countsAvailable && passed !== null && passed !== undefined && failed !== null && failed !== undefined) {
    return `${fmtNum(passed)} / ${fmtNum(failed)}`;
  }
  if (exitCode === 0) {
    return "run passed - test counts unavailable";
  }
  if (exitCode !== null && exitCode !== undefined) {
    return `run failed (exit ${exitCode}) - test counts unavailable`;
  }
  return "test counts unavailable";
}

export function renderQualityView(root, { selectedProjectId, apiGet }) {
  const rootStack = el("div", { className: "view-stack" });
  root.appendChild(rootStack);
  root = rootStack;

  root.appendChild(
    viewHeading(
      "Quality & Verification",
      "Baseline vs final tests, new vs pre-existing failures, findings, corrections, interventions, and verification status."
    )
  );
  const holder = el("div", { className: "view-stack" }, [
    el("section", { className: "card", text: "Loading quality telemetry..." }),
  ]);
  root.appendChild(holder);

  const qStr = selectedProjectId ? `?project=${encodeURIComponent(selectedProjectId)}` : "";
  apiGet(`/api/quality${qStr}`)
    .then((data) => {
      clearNode(holder);
      const bvf = data.baseline_vs_final || [];
      const allRuns = data.test_runs || [];
      const finalRuns = allRuns.filter((t) => t.role === "final_verified");
      const interAndDevRuns = allRuns.filter((t) => t.role !== "final_verified");
      const tfSum = data.test_failures_summary || {};
      const tFails = data.test_failures || [];
      const finds = data.findings || [];
      const corrs = data.corrections || [];
      const intvs = data.interventions || [];
      const vers = data.verifications || [];

      holder.appendChild(
        el("div", { className: "kpi-grid" }, [
          kpiTile("Final Verified Runs", fmtNum(finalRuns.length), finalRuns.length ? finalRuns[0].quality : "unavailable", finalRuns.length ? "Bound to final verification" : "No final verified test result recorded"),
          kpiTile("New Failures", fmtNum(tfSum.new || 0), "measured", "Test failures introduced in iteration"),
          kpiTile("Pre-existing Failures", fmtNum(tfSum["pre-existing"] || 0), "measured", "Failed in earlier iterations too"),
          kpiTile("Environmental Failures", fmtNum(tfSum.environmental || 0), "measured", "Timeout / OS / permission errors"),
          kpiTile("Open Findings", fmtNum(finds.filter((f) => f.status === "open").length), finds.length ? finds[0].quality : "unavailable", `Total recorded: ${finds.length}`),
          kpiTile("Corrections", fmtNum(corrs.reduce((acc, c) => acc + Number(c.correction_count || 0), 0)), corrs.length ? corrs[0].quality : "unavailable", `${corrs.length} iteration(s) needed corrections`),
          kpiTile("Interventions", fmtNum(intvs.length), intvs.length ? intvs[0].quality : "unavailable", "Manual kills, restarts, or incidents"),
        ])
      );

      const bvfCols = ["Project", "Final Verified Test Result", "Role", "Baseline Pass/Fail", "Delta Pass", "Delta Fail", "Intermediate / Dev Runs", "Quality", "Assemblies"];
      let bvfBody;
      if (!bvf.length) {
        bvfBody = el("p", { className: "muted", text: "No final verified test result recorded" });
      } else {
        const tbody = el("tbody");
        for (const r of bvf) {
          const parts = (r.has_final_verified ? r.final_parts : r.latest_parts) || [];
          let toggleCell = "-";
          let detailRow = null;
          if (parts.length > 0) {
            detailRow = el("tr", { className: "row-details", hidden: true });
            const detailTd = el("td", { colspan: bvfCols.length });
            detailTd.appendChild(
              buildTable(
                ["Assembly", "Passed", "Failed", "Skipped", "Total", "Quality"],
                parts.map((pt) => [
                  el("span", { className: "mono", text: pt.assembly || "-" }),
                  pt.passed !== null && pt.passed !== undefined ? fmtNum(pt.passed) : "-",
                  pt.failed !== null && pt.failed !== undefined ? fmtNum(pt.failed) : "-",
                  pt.skipped !== null && pt.skipped !== undefined ? fmtNum(pt.skipped) : "-",
                  pt.total !== null && pt.total !== undefined ? fmtNum(pt.total) : "-",
                  qualityBadge(pt.quality || "unavailable"),
                ]),
                "No assembly parts."
              )
            );
            detailRow.appendChild(detailTd);
            const toggleBtn = el("button", {
              type: "button",
              className: "btn-ghost",
              "aria-expanded": "false",
              text: `Parts (${parts.length})`,
            });
            toggleBtn.addEventListener("click", () => {
              const open = !detailRow.hidden;
              detailRow.hidden = open;
              toggleBtn.setAttribute("aria-expanded", open ? "false" : "true");
              toggleBtn.textContent = open ? `Parts (${parts.length})` : "Hide";
            });
            toggleCell = toggleBtn;
          }
          tbody.appendChild(
            el("tr", {}, [
              el("td", {}, r.project_name),
              el(
                "td",
                {},
                r.has_final_verified
                  ? fmtTestRunOutcome(r.final_passed, r.final_failed, r.final_counts_available, r.final_exit_code)
                  : "No final verified test result recorded"
              ),
              el("td", {}, r.has_final_verified ? testRoleBadge("final_verified") : statusBadge("not recorded", "warn", "warn")),
              el(
                "td",
                {},
                r.has_baseline_final
                  ? fmtTestRunOutcome(r.baseline_passed, r.baseline_failed, r.baseline_counts_available, r.baseline_exit_code)
                  : "not recorded"
              ),
              el("td", {}, r.delta_passed !== null && r.delta_passed !== undefined ? String(r.delta_passed) : "-"),
              el("td", {}, r.delta_failed !== null && r.delta_failed !== undefined ? String(r.delta_failed) : "-"),
              el("td", {}, `${fmtNum(r.intermediate_runs_count || 0)} inter / ${fmtNum(r.developer_reported_count || 0)} dev`),
              el("td", {}, qualityBadge(r.has_final_verified ? (r.final_quality || r.quality) : "unavailable")),
              el("td", {}, toggleCell),
            ])
          );
          if (detailRow) {
            tbody.appendChild(detailRow);
          }
        }
        bvfBody = el("div", { className: "table-wrap" }, [
          el("table", { className: "data-table" }, [
            el("thead", {}, [el("tr", {}, bvfCols.map((c) => el("th", { text: c })))]),
            tbody,
          ]),
        ]);
      }

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: "Final Verified Test Results (vs Baseline)" }),
          bvfBody,
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: `Intermediate & Developer-Reported Test Runs (${interAndDevRuns.length})` }),
          buildTable(
            ["Project", "Run ID", "Role", "Command", "Outcome (Pass / Fail)", "Exit", "Recorded UTC", "Quality"],
            interAndDevRuns.map((tr) => [
              tr.project_name,
              el("span", { className: "mono", text: tr.test_run_id }),
              testRoleBadge(tr.role),
              tr.command || "-",
              fmtTestRunOutcome(tr.passed, tr.failed, tr.counts_available, tr.exit_code),
              tr.exit_code ?? "-",
              tr.recorded_utc || "unavailable",
              qualityBadge(tr.quality),
            ]),
            "No intermediate or developer-reported test runs recorded."
          ),
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: `Failing Tests (${tFails.length})` }),
          buildTable(
            ["Project", "Test Name", "Classification", "Summary", "Quality"],
            tFails.map((f) => [
              f.project_name,
              el("span", { className: "mono", text: f.test_name }),
              statusBadge(
                f.classification,
                f.classification === "new" ? "danger" : f.classification === "pre-existing" ? "warn" : "info",
                "warn"
              ),
              f.summary || "-",
              qualityBadge(f.quality),
            ]),
            "No test failures recorded."
          ),
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: `Findings (${finds.length})` }),
          buildTable(
            ["Project", "Code", "Severity", "Category", "Origin", "Status", "Reopens", "Summary", "Quality"],
            finds.map((f) => [
              f.project_name,
              el("span", { className: "mono", text: f.finding_code || f.finding_id }),
              f.severity,
              f.category,
              f.origin,
              statusBadge(f.status, f.status === "open" ? "danger" : "ok", f.status === "open" ? "warn" : "check"),
              fmtNum(f.reopen_count),
              f.summary || "-",
              qualityBadge(f.quality),
            ]),
            "No findings recorded."
          ),
        ])
      );

      holder.appendChild(
        el("div", { className: "two-col-grid" }, [
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: `Corrections (${corrs.length})` }),
            buildTable(
              ["Project", "Iteration", "Corrections", "Outcome", "Quality"],
              corrs.map((c) => [c.project_name, String(c.iter_num), fmtNum(c.correction_count), c.outcome, qualityBadge(c.quality)]),
              "No correction iterations recorded."
            ),
          ]),
          el("section", { className: "card" }, [
            el("h3", { className: "card-title", text: `Interventions (${intvs.length})` }),
            buildTable(
              ["Project", "Kind", "Actor", "Reason", "Timestamp", "Quality"],
              intvs.map((iv) => [iv.project_name, iv.kind, iv.actor, iv.reason || "-", iv.timestamp_utc || "-", qualityBadge(iv.quality)]),
              "No interventions recorded."
            ),
          ]),
        ])
      );

      holder.appendChild(
        el("section", { className: "card" }, [
          el("h3", { className: "card-title", text: `Verification Status (${vers.length})` }),
          buildTable(
            ["Project", "Requirement", "Title", "Status", "Verified by Claude", "Quality"],
            vers.map((v) => [
              v.project_name,
              el("span", { className: "mono", text: v.external_ref || v.task_id }),
              v.title || "-",
              v.status || "OPEN",
              v.verified ? statusBadge("VERIFIED", "ok", "check") : statusBadge("unverified", "warn", "warn"),
              qualityBadge(v.quality),
            ]),
            "No requirement verification rows recorded."
          ),
        ])
      );
    })
    .catch((err) => {
      clearNode(holder);
      holder.appendChild(el("div", { className: "banner banner-danger", text: `Failed to load quality view: ${err.message}` }));
    });
}
