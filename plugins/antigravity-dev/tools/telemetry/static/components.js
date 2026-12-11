// Shared DOM, badge, formatting, and SVG icon helpers (textContent/createElement only).

export const SVG_NS = "http://www.w3.org/2000/svg";

export const QUALITY_INFO = {
  measured: {
    label: "measured",
    desc: "Direct authoritative measurement (deduplicated Claude JSONL or agy-guard.exe process state).",
    shape: "check",
  },
  reported: {
    label: "reported",
    desc: "Self-reported by tool output (agy JSON usage, quota snapshot, or advisory wrapper record).",
    shape: "info",
  },
  imported: {
    label: "imported",
    desc: "Best-effort import from historical Markdown workflow artifacts.",
    shape: "book",
  },
  declared: {
    label: "declared",
    desc: "Declared metadata from project configuration or task specification.",
    shape: "tag",
  },
  estimated: {
    label: "estimated",
    desc: "Derived estimate when exact end timestamp was absent (e.g. guard file mtime).",
    shape: "diamond",
  },
  unavailable: {
    label: "unavailable",
    desc: "Not recorded or not exposed by the underlying telemetry source.",
    shape: "dash",
  },
};

export function svgEl(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) {
        node.setAttribute(k, String(v));
      }
    }
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

export function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) {
        continue;
      }
      if (k === "className") {
        node.className = String(v);
      } else if (k === "text") {
        node.textContent = String(v);
      } else if (k === "hidden") {
        node.hidden = Boolean(v);
      } else if (k === "disabled") {
        node.disabled = Boolean(v);
      } else if (k.startsWith("data-")) {
        node.setAttribute(k, String(v));
      } else {
        node.setAttribute(k, String(v));
      }
    }
  }
  if (children !== undefined && children !== null) {
    const list = Array.isArray(children) ? children : [children];
    for (const child of list) {
      if (child === undefined || child === null || child === false) {
        continue;
      }
      if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
  }
  return node;
}

export function clearNode(node) {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
  return node;
}

export function iconSvg(shape) {
  const svg = svgEl("svg", {
    class: "badge-icon",
    viewBox: "0 0 16 16",
    "aria-hidden": "true",
    focusable: "false",
  });
  if (shape === "check") {
    svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 6.5, fill: "none", stroke: "currentColor", "stroke-width": 1.6 }));
    svg.appendChild(svgEl("path", { d: "M5 8.2 L7.1 10.3 L11.2 5.8", fill: "none", stroke: "currentColor", "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round" }));
  } else if (shape === "warn") {
    svg.appendChild(svgEl("polygon", { points: "8,1.5 14.8,13.5 1.2,13.5", fill: "none", stroke: "currentColor", "stroke-width": 1.5, "stroke-linejoin": "round" }));
    svg.appendChild(svgEl("line", { x1: 8, y1: 5.5, x2: 8, y2: 9.5, stroke: "currentColor", "stroke-width": 1.6, "stroke-linecap": "round" }));
    svg.appendChild(svgEl("circle", { cx: 8, cy: 11.7, r: 0.9, fill: "currentColor" }));
  } else if (shape === "danger" || shape === "shield-x") {
    svg.appendChild(svgEl("polygon", { points: "5,1.5 11,1.5 14.5,5 14.5,11 11,14.5 5,14.5 1.5,11 1.5,5", fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
    svg.appendChild(svgEl("path", { d: "M5.5 5.5 L10.5 10.5 M10.5 5.5 L5.5 10.5", stroke: "currentColor", "stroke-width": 1.6, "stroke-linecap": "round" }));
  } else if (shape === "diamond") {
    svg.appendChild(svgEl("polygon", { points: "8,1.5 14.5,8 8,14.5 1.5,8", fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
    svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 1.5, fill: "currentColor" }));
  } else if (shape === "info") {
    svg.appendChild(svgEl("rect", { x: 2, y: 2, width: 12, height: 12, rx: 2.5, fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
    svg.appendChild(svgEl("line", { x1: 8, y1: 7, x2: 8, y2: 11.2, stroke: "currentColor", "stroke-width": 1.6, "stroke-linecap": "round" }));
    svg.appendChild(svgEl("circle", { cx: 8, cy: 4.8, r: 0.9, fill: "currentColor" }));
  } else if (shape === "book") {
    svg.appendChild(svgEl("polygon", { points: "8,2 14,5.5 14,11.5 8,14.5 2,11.5 2,5.5", fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
  } else if (shape === "tag") {
    svg.appendChild(svgEl("polygon", { points: "2,4 9,4 14,8 9,12 2,12", fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
  } else {
    svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 6, fill: "none", stroke: "currentColor", "stroke-width": 1.4, "stroke-dasharray": "2.5 2" }));
    svg.appendChild(svgEl("line", { x1: 5, y1: 8, x2: 11, y2: 8, stroke: "currentColor", "stroke-width": 1.5, "stroke-linecap": "round" }));
  }
  return svg;
}

export function qualityBadge(quality, extraTitle) {
  const q = QUALITY_INFO[quality] ? quality : "unavailable";
  const info = QUALITY_INFO[q];
  const titleText = extraTitle ? `${info.label}: ${info.desc} (${extraTitle})` : `${info.label}: ${info.desc}`;
  return el(
    "span",
    {
      className: "badge",
      "data-quality": q,
      title: titleText,
    },
    [iconSvg(info.shape), el("span", { text: info.label })]
  );
}

export function statusBadge(label, statusKind, shape, titleText) {
  return el(
    "span",
    {
      className: "badge",
      "data-status": statusKind || "neutral",
      title: titleText || label,
    },
    [iconSvg(shape || "info"), el("span", { text: label })]
  );
}

export function metricWithQuality(valueText, quality, extraTitle) {
  return el("span", { className: "metric-cell" }, [
    el("span", { className: "num", text: valueText }),
    qualityBadge(quality, extraTitle),
  ]);
}

export function fmtNum(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) {
    return "unavailable";
  }
  return Number(val).toLocaleString("en-US");
}

export function fmtPct(frac) {
  if (frac === null || frac === undefined || Number.isNaN(Number(frac))) {
    return "unavailable";
  }
  return `${(Number(frac) * 100).toFixed(1)}%`;
}

export function fmtDuration(sec) {
  if (sec === null || sec === undefined || Number.isNaN(Number(sec))) {
    return "unavailable";
  }
  const s = Number(sec);
  if (s < 60) {
    return `${s.toFixed(1)}s`;
  }
  const mins = Math.floor(s / 60);
  const rem = Math.round(s % 60);
  if (mins < 60) {
    return `${mins}m ${rem}s`;
  }
  const hrs = Math.floor(mins / 60);
  const remM = mins % 60;
  return `${hrs}h ${remM}m`;
}

export function fmtElapsedSince(isoUtc, nowMs) {
  if (!isoUtc) {
    return "unavailable";
  }
  const startMs = Date.parse(isoUtc);
  if (Number.isNaN(startMs)) {
    return "unavailable";
  }
  const ref = nowMs !== undefined ? nowMs : Date.now();
  const diffS = Math.max(0, Math.floor((ref - startMs) / 1000));
  return fmtDuration(diffS);
}

export function fmtAgeInfo(isoUtc, nowMs) {
  if (!isoUtc) {
    return { text: "unavailable", ageSeconds: null, isStale: false };
  }
  const tsMs = Date.parse(isoUtc);
  if (Number.isNaN(tsMs)) {
    return { text: "unavailable", ageSeconds: null, isStale: false };
  }
  const ref = nowMs !== undefined && !Number.isNaN(nowMs) ? nowMs : Date.now();
  const diffS = Math.max(0, Math.floor((ref - tsMs) / 1000));
  let text = "just now";
  if (diffS >= 86400) {
    text = `${Math.floor(diffS / 86400)} d ago`;
  } else if (diffS >= 3600) {
    text = `${Math.floor(diffS / 3600)} h ago`;
  } else if (diffS >= 60) {
    text = `${Math.floor(diffS / 60)} m ago`;
  } else if (diffS > 0) {
    text = `${diffS} s ago`;
  }
  return {
    text,
    ageSeconds: diffS,
    isStale: diffS > 3600,
  };
}

export function staleWarningBadge(ageInfo) {
  const ageTxt = ageInfo && ageInfo.text ? ageInfo.text : ">1 h ago";
  return statusBadge("stale (>1h)", "warn", "warn", `Quota snapshot captured ${ageTxt}; older than 1 hour`);
}

export function capturedWithAge(isoUtc, nowMs, showStaleBadge) {
  if (!isoUtc) {
    return qualityBadge("unavailable", "Capture timestamp absent");
  }
  const info = fmtAgeInfo(isoUtc, nowMs);
  const children = [
    el("span", { className: "mono", text: `${isoUtc} (${info.text})` }),
  ];
  if (showStaleBadge !== false && info.isStale) {
    children.push(staleWarningBadge(info));
  }
  return el("span", { className: "badge-group" }, children);
}

export function renderQualityLegend(container) {
  clearNode(container);
  for (const [key, info] of Object.entries(QUALITY_INFO)) {
    container.appendChild(
      el("div", { className: "legend-entry" }, [
        el("div", {}, [qualityBadge(key)]),
        el("span", { className: "muted", text: info.desc }),
      ])
    );
  }
}

export function buildTable(headers, rows, emptyMsg) {
  const wrap = el("div", { className: "table-wrap" });
  if (!rows || rows.length === 0) {
    return el("div", { className: "empty-state", text: emptyMsg || "No data recorded yet." });
  }
  const theadRow = el("tr");
  for (const h of headers) {
    theadRow.appendChild(el("th", { scope: "col" }, h));
  }
  const tbody = el("tbody");
  for (const r of rows) {
    const tr = el("tr");
    for (const cell of r) {
      tr.appendChild(el("td", {}, cell));
    }
    tbody.appendChild(tr);
  }
  wrap.appendChild(el("table", {}, [el("thead", {}, theadRow), tbody]));
  return wrap;
}
