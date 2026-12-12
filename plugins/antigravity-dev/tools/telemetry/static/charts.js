// Accessible inline SVG chart components with data table toggles (textContent/createElementNS only).

import { el, svgEl, fmtNum, fmtPct, fmtAgeInfo, staleWarningBadge, qualityBadge, buildTable } from "./components.js";

let _chartUid = 0;
function nextChartId(prefix) {
  _chartUid += 1;
  return `${prefix}-${_chartUid}`;
}

function createTableToggle(title, headers, rows) {
  const tableContainer = el("div", { hidden: true });
  tableContainer.appendChild(buildTable(headers, rows, "No chart data available."));
  const btn = el("button", {
    type: "button",
    className: "btn-ghost",
    "aria-expanded": "false",
    text: "Show data table",
  });
  btn.addEventListener("click", () => {
    const expanded = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", expanded ? "false" : "true");
    btn.textContent = expanded ? "Show data table" : "Hide data table";
    tableContainer.hidden = expanded;
  });
  return { btn, tableContainer };
}

export function renderBarChart({ title, desc, yLabel, xLabel, categories, series, unitFormatter }) {
  const fmt = unitFormatter || fmtNum;
  const uid = nextChartId("bar-chart");
  const titleId = `${uid}-title`;
  const descId = `${uid}-desc`;

  const headers = [xLabel || "Category", ...series.map((s) => s.label), "Quality"];
  const tableRows = categories.map((cat, idx) => [
    cat.fullLabel || cat.label,
    ...series.map((s) => fmt(s.values[idx])),
    qualityBadge(cat.quality || series[0]?.quality || "unavailable"),
  ]);
  const { btn, tableContainer } = createTableToggle(title, headers, tableRows);

  const box = el("section", { className: "card chart-box" });
  const header = el("div", { className: "chart-header" }, [
    el("h3", { className: "card-title", text: title }),
    btn,
  ]);
  box.appendChild(header);

  if (!categories.length || !series.length) {
    box.appendChild(el("div", { className: "empty-state", text: "No data recorded yet." }));
    return box;
  }

  const maxRawLen = categories.reduce((mx, c) => Math.max(mx, String(c.label || "").length), 0);
  const rotateLabels = categories.length > 3 || maxRawLen > 10;
  const padL = rotateLabels ? Math.max(82, Math.min(138, 30 + maxRawLen * 3.8)) : 74;
  const padR = 28;
  const padT = 20;
  const padB = rotateLabels ? Math.max(96, Math.min(132, 34 + maxRawLen * 3.2)) : 56;
  const W = Math.max(820, padL + padR + categories.length * (rotateLabels ? 110 : 80));
  const H = rotateLabels ? 240 + padB - 48 : 260;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let maxVal = 0;
  for (const s of series) {
    for (const v of s.values) {
      if (v !== null && v !== undefined && Number(v) > maxVal) {
        maxVal = Number(v);
      }
    }
  }
  if (maxVal <= 0) {
    maxVal = 1;
  }

  const svg = svgEl("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-labelledby": `${titleId} ${descId}`,
  });
  svg.appendChild(svgEl("title", { id: titleId }, title));
  svg.appendChild(svgEl("desc", { id: descId }, desc || title));

  // Horizontal grid lines + Y ticks
  const ticks = 4;
  for (let i = 0; i <= ticks; i++) {
    const frac = i / ticks;
    const y = padT + plotH - frac * plotH;
    const val = maxVal * frac;
    svg.appendChild(svgEl("line", {
      x1: padL, y1: y, x2: W - padR, y2: y,
      stroke: "var(--chart-grid)", "stroke-width": 1,
    }));
    svg.appendChild(svgEl("text", {
      x: padL - 8, y: y + 4,
      "text-anchor": "end", fill: "var(--chart-axis)", "font-size": 11,
    }, fmt(Math.round(val))));
  }

  // Axes
  svg.appendChild(svgEl("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH, stroke: "var(--chart-axis)", "stroke-width": 1.2 }));
  svg.appendChild(svgEl("line", { x1: padL, y1: padT + plotH, x2: W - padR, y2: padT + plotH, stroke: "var(--chart-axis)", "stroke-width": 1.2 }));

  // Axis labels
  if (yLabel) {
    svg.appendChild(svgEl("text", {
      x: 14, y: padT + plotH / 2,
      transform: `rotate(-90 14 ${padT + plotH / 2})`,
      "text-anchor": "middle", fill: "var(--chart-axis)", "font-size": 11, "font-weight": 600,
    }, yLabel));
  }
  if (xLabel) {
    svg.appendChild(svgEl("text", {
      x: padL + plotW / 2, y: H - 6,
      "text-anchor": "middle", fill: "var(--chart-axis)", "font-size": 11, "font-weight": 600,
    }, xLabel));
  }

  const groupW = plotW / categories.length;
  const barGap = 4;
  const innerW = Math.max(8, groupW * 0.72);
  const barW = Math.max(4, (innerW - barGap * (series.length - 1)) / series.length);

  categories.forEach((cat, cIdx) => {
    const fullName = cat.fullLabel || cat.label || "";
    const gx = padL + cIdx * groupW + (groupW - innerW) / 2;
    series.forEach((s, sIdx) => {
      const rawVal = s.values[cIdx];
      const v = rawVal !== null && rawVal !== undefined ? Math.max(0, Number(rawVal)) : 0;
      const barH = (v / maxVal) * plotH;
      const x = gx + sIdx * (barW + barGap);
      const y = padT + plotH - barH;
      const rect = svgEl("rect", {
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(0, barH).toFixed(1),
        rx: 2,
        fill: s.color || `var(--chart-${(sIdx % 6) + 1})`,
      });
      rect.appendChild(svgEl("title", {}, `${fullName} — ${s.label}: ${fmt(rawVal)}`));
      svg.appendChild(rect);
    });
    const rawLbl = String(cat.label || "");
    const maxChars = rotateLabels ? 44 : 20;
    const labelTxt = rawLbl.length > maxChars ? rawLbl.slice(0, maxChars - 1) + "…" : rawLbl;
    const tx = padL + cIdx * groupW + groupW / 2;
    const ty = padT + plotH + 14;
    const textAttrs = rotateLabels
      ? {
          x: tx.toFixed(1),
          y: ty.toFixed(1),
          transform: `rotate(-30 ${tx.toFixed(1)} ${ty.toFixed(1)})`,
          "text-anchor": "end",
          fill: "var(--chart-axis)",
          "font-size": 11,
        }
      : {
          x: tx.toFixed(1),
          y: (padT + plotH + 16).toFixed(1),
          "text-anchor": "middle",
          fill: "var(--chart-axis)",
          "font-size": 11,
        };
    const labelNode = svgEl("text", textAttrs, labelTxt);
    labelNode.appendChild(svgEl("title", {}, fullName));
    svg.appendChild(labelNode);
  });

  const legend = el("div", { className: "chart-legend" });
  series.forEach((s, idx) => {
    const sw = svgEl("svg", { width: 12, height: 12, viewBox: "0 0 12 12", "aria-hidden": "true" });
    sw.appendChild(svgEl("rect", { x: 1, y: 1, width: 10, height: 10, rx: 2, fill: s.color || `var(--chart-${(idx % 6) + 1})` }));
    legend.appendChild(el("span", { className: "legend-item" }, [sw, s.label]));
  });

  box.appendChild(el("div", { className: "chart-scroll" }, [svg]));
  box.appendChild(legend);
  box.appendChild(tableContainer);
  return box;
}

export function renderGaugeCard({ label, fraction, resetUtc, blocked, capturedUtc, nowMs, quality, scopeNote }) {
  const uid = nextChartId("gauge");
  const pctNum = fraction !== null && fraction !== undefined ? Math.max(0, Math.min(1, Number(fraction))) : null;
  const pctLabel = pctNum !== null ? fmtPct(pctNum) : "unavailable";
  const ageInfo = fmtAgeInfo(capturedUtc, nowMs);
  const capturedDisplay = capturedUtc ? `${capturedUtc} (${ageInfo.text})` : "unavailable";
  const resetDisplay = resetUtc || "unavailable";

  const headers = ["Metric", "Value", "Reset UTC", "Captured UTC", "Age", "Quality"];
  const rows = [[label, pctLabel, resetDisplay, capturedUtc || "unavailable", ageInfo.text, qualityBadge(quality)]];
  const { btn, tableContainer } = createTableToggle(label, headers, rows);

  const headerBadges = [qualityBadge(quality)];
  if (ageInfo.isStale) {
    headerBadges.unshift(staleWarningBadge(ageInfo));
  }

  const card = el("article", { className: "card" });
  card.appendChild(
    el("div", { className: "card-header" }, [
      el("h3", { className: "card-title", text: label }),
      el("div", { className: "badge-group" }, headerBadges),
    ])
  );

  // Semicircular SVG arc gauge
  const W = 220;
  const H = 128;
  const cx = 110;
  const cy = 104;
  const r = 78;
  const circ = Math.PI * r;
  const dashLen = pctNum !== null ? pctNum * circ : 0;
  const strokeColor = blocked ? "var(--status-danger-bd)" : "var(--chart-1)";

  const svg = svgEl("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-labelledby": `${uid}-t ${uid}-d`,
  });
  svg.appendChild(svgEl("title", { id: `${uid}-t` }, `${label}: ${pctLabel}`));
  svg.appendChild(svgEl("desc", { id: `${uid}-d` }, `${scopeNote || "Subscription quota gauge"}. Remaining: ${pctLabel}. Reset: ${resetUtc || "unknown"}.`));

  const arcPath = `M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`;
  svg.appendChild(svgEl("path", {
    d: arcPath, fill: "none", stroke: "var(--chart-track)", "stroke-width": 14, "stroke-linecap": "round",
  }));
  if (pctNum !== null) {
    svg.appendChild(svgEl("path", {
      d: arcPath, fill: "none", stroke: strokeColor, "stroke-width": 14, "stroke-linecap": "round",
      "stroke-dasharray": `${dashLen.toFixed(1)} ${circ.toFixed(1)}`,
    }));
  }
  svg.appendChild(svgEl("text", {
    x: cx, y: cy - 18, "text-anchor": "middle", fill: "var(--text)", "font-size": 22, "font-weight": 700,
  }, pctLabel));
  svg.appendChild(svgEl("text", {
    x: cx, y: cy + 4, "text-anchor": "middle", fill: "var(--chart-axis)", "font-size": 11,
  }, blocked ? "BLOCKED" : "remaining"));

  card.appendChild(svg);
  card.appendChild(
    el("div", { className: "muted" }, [
      el("div", { text: `Reset: ${resetDisplay}` }),
      el("div", { text: `Captured: ${capturedDisplay}` }),
    ])
  );
  card.appendChild(el("div", { className: "card-header" }, [btn]));
  card.appendChild(tableContainer);
  return card;
}

export function renderLineChart({ title, desc, xLabel, yLabel, points, series }) {
  const uid = nextChartId("line-chart");
  const titleId = `${uid}-title`;
  const descId = `${uid}-desc`;

  const headers = [xLabel || "Time", ...series.map((s) => s.label), "Quality"];
  const tableRows = points.map((pt) => [
    pt.label,
    ...series.map((s) => (pt[s.key] !== null && pt[s.key] !== undefined ? fmtPct(pt[s.key]) : "unavailable")),
    qualityBadge(pt.quality || "reported"),
  ]);
  const { btn, tableContainer } = createTableToggle(title, headers, tableRows);

  const box = el("section", { className: "card chart-box" });
  box.appendChild(
    el("div", { className: "chart-header" }, [
      el("h3", { className: "card-title", text: title }),
      btn,
    ])
  );

  if (!points.length) {
    box.appendChild(el("div", { className: "empty-state", text: "No quota history snapshots recorded yet." }));
    return box;
  }

  const W = 680;
  const H = 260;
  const padL = 62;
  const padR = 24;
  const padT = 20;
  const padB = 54;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const svg = svgEl("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-labelledby": `${titleId} ${descId}`,
  });
  svg.appendChild(svgEl("title", { id: titleId }, title));
  svg.appendChild(svgEl("desc", { id: descId }, desc || title));

  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const y = padT + plotH - frac * plotH;
    svg.appendChild(svgEl("line", { x1: padL, y1: y, x2: W - padR, y2: y, stroke: "var(--chart-grid)", "stroke-width": 1 }));
    svg.appendChild(svgEl("text", { x: padL - 8, y: y + 4, "text-anchor": "end", fill: "var(--chart-axis)", "font-size": 11 }, `${Math.round(frac * 100)}%`));
  }

  svg.appendChild(svgEl("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH, stroke: "var(--chart-axis)", "stroke-width": 1.2 }));
  svg.appendChild(svgEl("line", { x1: padL, y1: padT + plotH, x2: W - padR, y2: padT + plotH, stroke: "var(--chart-axis)", "stroke-width": 1.2 }));

  if (yLabel) {
    svg.appendChild(svgEl("text", {
      x: 14, y: padT + plotH / 2,
      transform: `rotate(-90 14 ${padT + plotH / 2})`,
      "text-anchor": "middle", fill: "var(--chart-axis)", "font-size": 11, "font-weight": 600,
    }, yLabel));
  }
  if (xLabel) {
    svg.appendChild(svgEl("text", {
      x: padL + plotW / 2, y: H - 6,
      "text-anchor": "middle", fill: "var(--chart-axis)", "font-size": 11, "font-weight": 600,
    }, xLabel));
  }

  const xFor = (idx) => (points.length === 1 ? padL + plotW / 2 : padL + (idx / (points.length - 1)) * plotW);
  const yFor = (frac) => padT + plotH - Math.max(0, Math.min(1, Number(frac))) * plotH;

  series.forEach((s, sIdx) => {
    const color = s.color || `var(--chart-${(sIdx % 6) + 1})`;
    const coords = [];
    points.forEach((pt, idx) => {
      const val = pt[s.key];
      if (val !== null && val !== undefined && !Number.isNaN(Number(val))) {
        coords.push({ x: xFor(idx), y: yFor(val), val, label: pt.label });
      }
    });
    if (coords.length >= 2) {
      const d = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ");
      svg.appendChild(svgEl("path", {
        d, fill: "none", stroke: color, "stroke-width": 2.4,
        "stroke-dasharray": s.dash || "",
      }));
    }
    coords.forEach((c) => {
      const marker = s.shape === "square"
        ? svgEl("rect", { x: (c.x - 3.5).toFixed(1), y: (c.y - 3.5).toFixed(1), width: 7, height: 7, fill: color })
        : svgEl("circle", { cx: c.x.toFixed(1), cy: c.y.toFixed(1), r: 3.8, fill: color });
      marker.appendChild(svgEl("title", {}, `${c.label} — ${s.label}: ${fmtPct(c.val)}`));
      svg.appendChild(marker);
    });
  });

  // X tick labels (first, middle, last)
  const labelIdxs = points.length <= 3 ? points.map((_, i) => i) : [0, Math.floor((points.length - 1) / 2), points.length - 1];
  const seen = new Set();
  for (const idx of labelIdxs) {
    if (seen.has(idx)) {
      continue;
    }
    seen.add(idx);
    const shortTs = String(points[idx].label || "").replace("T", " ").replace("Z", "").slice(0, 16);
    svg.appendChild(svgEl("text", {
      x: xFor(idx).toFixed(1),
      y: padT + plotH + 16,
      "text-anchor": "middle",
      fill: "var(--chart-axis)",
      "font-size": 10,
    }, shortTs));
  }

  const legend = el("div", { className: "chart-legend" });
  series.forEach((s, idx) => {
    const sw = svgEl("svg", { width: 18, height: 12, viewBox: "0 0 18 12", "aria-hidden": "true" });
    const color = s.color || `var(--chart-${(idx % 6) + 1})`;
    sw.appendChild(svgEl("line", { x1: 1, y1: 6, x2: 17, y2: 6, stroke: color, "stroke-width": 2.5, "stroke-dasharray": s.dash || "" }));
    legend.appendChild(el("span", { className: "legend-item" }, [sw, s.label]));
  });

  box.appendChild(svg);
  box.appendChild(legend);
  box.appendChild(tableContainer);
  return box;
}
