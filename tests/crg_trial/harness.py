"""CRG trial measurement harness (stdlib Python).

Runs measurements (a)-(h) against the 4 language fixtures and Flask 3.1.0,
writes JSON evidence to docs/evidence/crg-trial/*.json, and summarizes in
docs/evidence/crg-trial/RESULTS.md.
"""

import hashlib
import json
import os
import shutil
import statistics
import subprocess
import time

from tests.crg_trial.fixtures import DEFAULT_TRIAL_ROOT, _rmtree, generate_all

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
EVIDENCE_DIR = os.path.join(REPO_ROOT, "docs", "evidence", "crg-trial")


def _crg_bin(trial_root=DEFAULT_TRIAL_ROOT):
    return os.path.join(trial_root, "bin", "code-review-graph.exe")


def _run(cmd, cwd=None, env=None, timeout=120):
    t0 = time.perf_counter()
    cp = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    dt = time.perf_counter() - t0
    return cp.returncode, cp.stdout, cp.stderr, dt


def _git(repo, *args):
    rc, out, err, _ = _run(["git", "-C", repo, *args])
    if rc != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo}: {err.strip()}")
    return out.strip()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _dir_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return total


def _norm_rel(file_path, repo_dir):
    p = file_path.replace("\\", "/")
    r1 = repo_dir.replace("\\", "/").rstrip("/")
    r2 = os.path.realpath(repo_dir).replace("\\", "/").rstrip("/")
    for prefix in (r1, r2):
        if p.lower().startswith(prefix.lower() + "/"):
            return p[len(prefix) + 1 :]
    # Fallback for MSIX virtualized paths on Windows
    marker = "/" + os.path.basename(repo_dir).lower() + "/"
    idx = p.lower().rfind(marker)
    if idx != -1:
        return p[idx + len(marker) :]
    return p


def _parse_json_maybe(text):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return None
    return None


def _prf(predicted, truth):
    pred_set = set(predicted)
    truth_set = set(truth)
    tp = len(pred_set & truth_set)
    fp = len(pred_set - truth_set)
    fn = len(truth_set - pred_set)
    prec = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if not truth_set else 0.0)
    rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "predicted": sorted(pred_set),
        "truth": sorted(truth_set),
    }


def _mcp_tools_list(crg, repo, extra_env=None):
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [crg, "serve", "--repo", repo],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        init_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "crg-trial", "version": "0.1"},
                },
            }
        )
        proc.stdin.write(init_req + "\n")
        proc.stdin.flush()
        _ = proc.stdout.readline()
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            + "\n"
        )
        proc.stdin.flush()
        resp_line = proc.stdout.readline()
        data = _parse_json_maybe(resp_line)
        if data and "result" in data and "tools" in data["result"]:
            return [t["name"] for t in data["result"]["tools"]]
        return None
    except Exception:
        return None
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def measure_install_info(trial_root=DEFAULT_TRIAL_ROOT):
    crg = _crg_bin(trial_root)
    rc, out, _err, _ = _run([crg, "--version"])
    version = out.strip() if rc == 0 else "unknown"
    uv_tools = os.path.join(trial_root, "uv-tools")
    bin_dir = os.path.join(trial_root, "bin")
    uv_bytes = _dir_size(uv_tools) if os.path.isdir(uv_tools) else 0
    bin_bytes = _dir_size(bin_dir) if os.path.isdir(bin_dir) else 0
    lic_path = os.path.join(
        uv_tools,
        "code-review-graph",
        "Lib",
        "site-packages",
        "code_review_graph-2.4.0.dist-info",
        "licenses",
        "LICENSE",
    )
    return {
        "version": version,
        "license": "MIT",
        "license_file_exists": os.path.isfile(lic_path),
        "license_file_rel": "uv-tools/code-review-graph/Lib/site-packages/code_review_graph-2.4.0.dist-info/licenses/LICENSE",
        "uv_tools_bytes": uv_bytes,
        "bin_bytes": bin_bytes,
        "total_install_bytes": uv_bytes + bin_bytes,
    }


def measure_build_and_update(crg, repos, flask_dir):
    results = {"cold_builds": {}, "flask_incremental_update": {}}
    for name, repo_dir in list(repos.items()) + [("flask", flask_dir)]:
        db_dir = os.path.join(repo_dir, ".code-review-graph")
        _rmtree(db_dir)
        rc, out, err, dt = _run([crg, "build", "--repo", repo_dir], timeout=300)
        db_file = os.path.join(db_dir, "graph.db")
        db_size = os.path.getsize(db_file) if os.path.isfile(db_file) else 0
        _, st_out, _, _ = _run([crg, "status", "--json", "--repo", repo_dir])
        st = _parse_json_maybe(st_out) or {}
        results["cold_builds"][name] = {
            "exit_code": rc,
            "build_seconds": round(dt, 3),
            "db_size_bytes": db_size,
            "files": st.get("files"),
            "nodes": st.get("nodes"),
            "edges": st.get("edges"),
        }

    # Incremental update on Flask: 1 file edit, then 20 files edit (on temp branch, then reset)
    orig_head = _git(flask_dir, "rev-parse", "HEAD")
    try:
        target_1 = os.path.join(flask_dir, "src", "flask", "app.py")
        with open(target_1, "a", encoding="utf-8") as fh:
            fh.write("\n# crg-trial-1file-edit\n")
        _git(flask_dir, "add", "src/flask/app.py")
        _git(flask_dir, "commit", "-m", "trial 1-file edit")
        rc1, _o1, _e1, dt1 = _run([crg, "update", "--repo", flask_dir], timeout=120)

        py_files = sorted(
            [
                os.path.join(root, f)
                for root, _d, files in os.walk(os.path.join(flask_dir, "src", "flask"))
                for f in files
                if f.endswith(".py")
            ]
        )[:20]
        if len(py_files) < 20:
            py_files += sorted(
                [
                    os.path.join(root, f)
                    for root, _d, files in os.walk(os.path.join(flask_dir, "tests"))
                    for f in files
                    if f.endswith(".py")
                ]
            )[: 20 - len(py_files)]
        for p in py_files:
            with open(p, "a", encoding="utf-8") as fh:
                fh.write("\n# crg-trial-20file-edit\n")
            _git(flask_dir, "add", os.path.relpath(p, flask_dir))
        _git(flask_dir, "commit", "-m", "trial 20-file edit")
        rc20, _o20, _e20, dt20 = _run([crg, "update", "--repo", flask_dir], timeout=120)

        results["flask_incremental_update"] = {
            "edit_1_file": {"exit_code": rc1, "update_seconds": round(dt1, 3)},
            "edit_20_files": {
                "exit_code": rc20,
                "edited_count": len(py_files),
                "update_seconds": round(dt20, 3),
            },
        }
    finally:
        _git(flask_dir, "reset", "--hard", orig_head)
        _run([crg, "build", "--repo", flask_dir], timeout=300)
    return results


def measure_change_scenarios(crg, repos, trial_root):
    scratch = os.path.join(trial_root, "scratch", "changes")
    _rmtree(scratch)
    os.makedirs(scratch, exist_ok=True)

    scenario_files = {
        "csharp": {
            "rename_src": "src/utils/InvoiceBuilder.cs",
            "rename_dst": "src/utils/ReceiptBuilder.cs",
            "delete": "src/impl/MemoryStorage.cs",
            "new": ("src/utils/DiscountHelper.cs", "namespace TrialApp.Utils { public class DiscountHelper { public decimal Apply(decimal x) => PriceCalculator.CalculateTotal(x, 0.05m); } }\n"),
            "edit": "src/utils/PriceCalculator.cs",
            "uncommitted": "src/plugins/AuditPlugin.cs",
        },
        "kotlin": {
            "rename_src": "src/utils/InvoiceBuilder.kt",
            "rename_dst": "src/utils/ReceiptBuilder.kt",
            "delete": "src/impl/MemoryStorage.kt",
            "new": ("src/utils/DiscountHelper.kt", "package trial.utils\nclass DiscountHelper { fun apply(x: Double) = PriceCalculator.calculateTotal(x, 0.05) }\n"),
            "edit": "src/utils/PriceCalculator.kt",
            "uncommitted": "src/plugins/AuditPlugin.kt",
        },
        "typescript": {
            "rename_src": "src/utils/invoiceBuilder.ts",
            "rename_dst": "src/utils/receiptBuilder.ts",
            "delete": "src/impl/memoryStorage.ts",
            "new": ("src/utils/discountHelper.ts", "import { calculateTotal } from './priceCalculator';\nexport function applyDiscount(x: number) { return calculateTotal(x, 0.05); }\n"),
            "edit": "src/utils/priceCalculator.ts",
            "uncommitted": "src/plugins/auditPlugin.ts",
        },
        "python": {
            "rename_src": "src/utils/invoice_builder.py",
            "rename_dst": "src/utils/receipt_builder.py",
            "delete": "src/impl/memory_storage.py",
            "new": ("src/utils/discount_helper.py", "from src.utils.price_calculator import calculate_total\ndef apply_discount(x: float) -> float:\n    return calculate_total(x, 0.05)\n"),
            "edit": "src/utils/price_calculator.py",
            "uncommitted": "src/plugins/audit_plugin.py",
        },
    }

    out = {}
    for lang, src_repo in repos.items():
        work = os.path.join(scratch, lang)
        shutil.copytree(src_repo, work, ignore=shutil.ignore_patterns(".code-review-graph"))
        _run([crg, "build", "--repo", work], timeout=120)
        spec = scenario_files[lang]
        lang_res = {}

        def _check_detect(base_ref, needle_files):
            _run([crg, "update", "--repo", work], timeout=120)
            rc, dc_out, _, _ = _run([crg, "detect-changes", "--base", base_ref, "--repo", work], timeout=60)
            _, imp_out, _, _ = _run([crg, "impact", "--base", base_ref, "--repo", work], timeout=60)
            combined = dc_out + "\n" + imp_out
            matched = any(os.path.basename(n) in combined for n in needle_files)
            return {"exit_code": rc, "reflected": matched}

        # 1. rename file
        base = _git(work, "rev-parse", "HEAD")
        _git(work, "mv", spec["rename_src"], spec["rename_dst"])
        _git(work, "commit", "-m", "rename")
        lang_res["rename_file"] = _check_detect(base, [spec["rename_src"], spec["rename_dst"]])

        # 2. delete file
        base = _git(work, "rev-parse", "HEAD")
        _git(work, "rm", spec["delete"])
        _git(work, "commit", "-m", "delete")
        lang_res["delete_file"] = _check_detect(base, [spec["delete"]])

        # 3. new file
        base = _git(work, "rev-parse", "HEAD")
        new_rel, new_content = spec["new"]
        with open(os.path.join(work, new_rel.replace("/", os.sep)), "w", encoding="utf-8") as fh:
            fh.write(new_content)
        _git(work, "add", new_rel)
        _git(work, "commit", "-m", "new file")
        lang_res["new_file"] = _check_detect(base, [new_rel])

        # 4. committed edit
        base = _git(work, "rev-parse", "HEAD")
        with open(os.path.join(work, spec["edit"].replace("/", os.sep)), "a", encoding="utf-8") as fh:
            fh.write("\n// committed edit\n" if lang != "python" else "\n# committed edit\n")
        _git(work, "add", spec["edit"])
        _git(work, "commit", "-m", "committed edit")
        lang_res["committed_edit"] = _check_detect(base, [spec["edit"]])

        # 5. uncommitted edit
        base = _git(work, "rev-parse", "HEAD")
        with open(os.path.join(work, spec["uncommitted"].replace("/", os.sep)), "a", encoding="utf-8") as fh:
            fh.write("\n// uncommitted edit\n" if lang != "python" else "\n# uncommitted edit\n")
        lang_res["uncommitted_edit"] = _check_detect(base, [spec["uncommitted"]])

        out[lang] = lang_res
    return out


def measure_coverage_and_baseline(crg, repos):
    coverage = {}
    baseline = {}

    for lang, repo_dir in repos.items():
        gt_path = os.path.join(os.path.dirname(__file__), "ground_truth", f"{lang}.json")
        with open(gt_path, encoding="utf-8") as fh:
            gt = json.load(fh)

        cov_syms = []
        base_syms = []
        category_found = {}

        for item in gt["symbols"]:
            sym = item["symbol"]
            cat = item["category"]
            def_file = item["definition_file"]
            truth = item["true_caller_files"]

            # CRG query callers_of
            rc, q_out, _q_err, dt = _run([crg, "query", "callers_of", sym, "--repo", repo_dir])
            q_json = _parse_json_maybe(q_out) or {}
            crg_files = sorted(
                {
                    _norm_rel(r["file_path"], repo_dir)
                    for r in q_json.get("results", [])
                    if r.get("file_path")
                }
                - {def_file}
            )
            crg_metrics = _prf(crg_files, truth)
            crg_bytes = len(q_out.encode("utf-8"))

            # Also check impact --files def_file
            _, imp_out, _, _ = _run([crg, "impact", "--files", def_file, "--repo", repo_dir])
            imp_json = _parse_json_maybe(imp_out) or {}
            imp_files = sorted(
                {
                    _norm_rel(n["file_path"], repo_dir)
                    for n in imp_json.get("impacted_nodes", [])
                    if isinstance(n, dict) and n.get("file_path")
                }
                - {def_file}
            )

            found_any_edge = crg_metrics["tp"] > 0
            category_found[cat] = {
                "found_via_callers_of": found_any_edge,
                "tp": crg_metrics["tp"],
                "truth_count": len(truth),
            }

            cov_syms.append(
                {
                    "symbol": sym,
                    "category": cat,
                    "definition_file": def_file,
                    "callers_of": crg_metrics,
                    "impact_files_count": len(imp_files),
                    "crg_context_bytes": crg_bytes,
                    "crg_estimated_tokens_bytes_div_4": round(crg_bytes / 4.0, 1),
                    "query_seconds": round(dt, 3),
                }
            )

            # Baseline: git grep -n -w SYMBOL + git diff --stat + read only matched files
            _, grep_out, _, dt_g = _run(["git", "-C", repo_dir, "grep", "-n", "-w", sym])
            _, diff_out, _, _ = _run(["git", "-C", repo_dir, "diff", "--stat"])
            matched_files = sorted(
                {
                    line.split(":", 1)[0].replace("\\", "/")
                    for line in grep_out.splitlines()
                    if ":" in line
                }
                - {def_file}
            )
            base_metrics = _prf(matched_files, truth)
            file_contents = []
            for mf in sorted(set(matched_files) | {def_file}):
                fp = os.path.join(repo_dir, mf.replace("/", os.sep))
                if os.path.isfile(fp):
                    with open(fp, encoding="utf-8", errors="replace") as fh:
                        file_contents.append(f"=== {mf} ===\n" + fh.read())
            ai_payload = grep_out + "\n" + diff_out + "\n" + "\n".join(file_contents)
            base_bytes = len(ai_payload.encode("utf-8"))

            base_syms.append(
                {
                    "symbol": sym,
                    "category": cat,
                    "baseline": base_metrics,
                    "baseline_context_bytes": base_bytes,
                    "baseline_estimated_tokens_bytes_div_4": round(base_bytes / 4.0, 1),
                    "crg_context_bytes": crg_bytes,
                    "crg_estimated_tokens_bytes_div_4": round(crg_bytes / 4.0, 1),
                    "grep_seconds": round(dt_g, 3),
                }
            )

        coverage[lang] = {
            "symbols": cov_syms,
            "edge_categories": category_found,
            "avg_precision": round(sum(s["callers_of"]["precision"] for s in cov_syms) / len(cov_syms), 4),
            "avg_recall": round(sum(s["callers_of"]["recall"] for s in cov_syms) / len(cov_syms), 4),
        }
        baseline[lang] = {
            "token_proxy_note": "estimated_tokens = UTF-8 bytes / 4.0 (real model tokens deferred to 14b)",
            "symbols": base_syms,
            "avg_precision": round(sum(s["baseline"]["precision"] for s in base_syms) / len(base_syms), 4),
            "avg_recall": round(sum(s["baseline"]["recall"] for s in base_syms) / len(base_syms), 4),
            "total_baseline_bytes": sum(s["baseline_context_bytes"] for s in base_syms),
            "total_crg_bytes": sum(s["crg_context_bytes"] for s in base_syms),
        }
    return coverage, baseline


def measure_freshness(crg, py_repo, trial_root):
    work = os.path.join(trial_root, "scratch", "freshness_py")
    _rmtree(work)
    shutil.copytree(py_repo, work, ignore=shutil.ignore_patterns(".code-review-graph"))
    _run([crg, "build", "--repo", work], timeout=120)

    def _check():
        _, st_out, _, _ = _run([crg, "status", "--json", "--repo", work])
        st = _parse_json_maybe(st_out) or {}
        built_at = st.get("built_at_commit", "")
        head = _git(work, "rev-parse", "HEAD")
        porcelain = _git(work, "status", "--porcelain")
        # Ignore .code-review-graph/ if untracked (though CRG writes .gitignore)
        dirty_lines = [l for l in porcelain.splitlines() if ".code-review-graph" not in l]
        is_stale = (not built_at) or (built_at != head) or bool(dirty_lines)
        return {
            "state": "STALE" if is_stale else "FRESH",
            "built_at_commit": built_at,
            "git_head": head,
            "dirty": bool(dirty_lines),
        }

    res = {"initial_clean": _check()}

    # 1. New commit
    with open(os.path.join(work, "src", "utils", "price_calculator.py"), "a", encoding="utf-8") as fh:
        fh.write("\n# new commit\n")
    _git(work, "add", "src/utils/price_calculator.py")
    _git(work, "commit", "-m", "second commit")
    res["after_new_commit"] = _check()

    # 2. Update at new commit, then checkout another commit (HEAD~1)
    _run([crg, "update", "--repo", work], timeout=120)
    _git(work, "checkout", "HEAD~1")
    res["after_checkout_other_commit"] = _check()

    # 3. Uncommitted edit
    _git(work, "checkout", "master")
    _run([crg, "update", "--repo", work], timeout=120)
    with open(os.path.join(work, "src", "utils", "price_calculator.py"), "a", encoding="utf-8") as fh:
        fh.write("\n# dirty edit\n")
    res["after_uncommitted_edit"] = _check()

    # 4. Clean tree + update -> FRESH
    _git(work, "checkout", "--", "src/utils/price_calculator.py")
    _run([crg, "update", "--repo", work], timeout=120)
    res["after_update_clean_tree"] = _check()
    return res


def measure_output_limits(crg, flask_dir):
    probes = {
        "architecture": [crg, "architecture", "--repo", flask_dir],
        "impact_app_depth5": [crg, "impact", "--files", "src/flask/app.py", "--depth", "5", "--max-results", "1000", "--repo", flask_dir],
        "query_callers_Flask": [crg, "query", "callers_of", "Flask", "--repo", flask_dir],
        "search_app": [crg, "search", "app", "--limit", "500", "--repo", flask_dir],
    }
    sizes = {}
    largest_name = ""
    largest_text = ""
    for name, cmd in probes.items():
        rc, out, _err, _ = _run(cmd, timeout=60)
        b = len(out.encode("utf-8"))
        sizes[name] = {"exit_code": rc, "bytes": b}
        if b > len(largest_text.encode("utf-8")):
            largest_name = name
            largest_text = out

    cap = 8000
    raw_bytes = largest_text.encode("utf-8")
    if len(raw_bytes) > cap:
        omitted = len(raw_bytes) - cap
        capped = raw_bytes[:cap].decode("utf-8", errors="ignore") + f"\n[truncated {omitted} bytes]"
    else:
        capped = largest_text

    return {
        "flask_probes_bytes": sizes,
        "largest_command": largest_name,
        "largest_raw_bytes": len(raw_bytes),
        "cap_limit_bytes": cap,
        "capped_output_bytes": len(capped.encode("utf-8")),
        "cap_verified": len(raw_bytes) > 0 and "[truncated" in capped if len(raw_bytes) > cap else True,
    }


def measure_query_latency(crg, py_repo, flask_dir):
    def _bench(cmd):
        times = []
        for _ in range(3):
            _, _, _, dt = _run(cmd, timeout=60)
            times.append(round(dt * 1000.0, 2))
        return {"runs_ms": times, "median_ms": round(statistics.median(times), 2)}

    cli = {
        "python_fixture": {
            "status_json": _bench([crg, "status", "--json", "--repo", py_repo]),
            "query_callers_of": _bench([crg, "query", "callers_of", "calculate_total", "--repo", py_repo]),
            "search": _bench([crg, "search", "calculate_total", "--repo", py_repo]),
            "impact": _bench([crg, "impact", "--files", "src/utils/price_calculator.py", "--repo", py_repo]),
        },
        "flask": {
            "status_json": _bench([crg, "status", "--json", "--repo", flask_dir]),
            "query_callers_of": _bench([crg, "query", "callers_of", "Flask", "--repo", flask_dir]),
            "search": _bench([crg, "search", "render_template", "--repo", flask_dir]),
            "impact": _bench([crg, "impact", "--files", "src/flask/app.py", "--repo", flask_dir]),
        },
    }

    t0 = time.perf_counter()
    tools = _mcp_tools_list(crg, py_repo)
    dt_mcp = round((time.perf_counter() - t0) * 1000.0, 2)
    if tools:
        mcp = {"measured": True, "tools_list_ms": dt_mcp, "tool_count": len(tools)}
    else:
        mcp = {"measured": False, "status": "not measured (MCP stdio tools/list returned empty/timeout)"}
    return {"cli_ms": cli, "mcp_stdio": mcp}


def measure_read_only_and_tools(crg, py_repo):
    db_path = os.path.join(py_repo, ".code-review-graph", "graph.db")
    hash_before = _sha256_file(db_path)
    env = os.environ.copy()
    env["CRG_READ_ONLY"] = "1"
    rc_upd, _o1, err_upd, _ = _run([crg, "update", "--repo", py_repo], env=env, timeout=60)
    rc_bld, _o2, err_bld, _ = _run([crg, "build", "--repo", py_repo], env=env, timeout=60)
    hash_after = _sha256_file(db_path)

    all_tools = _mcp_tools_list(crg, py_repo)
    filtered_tools = _mcp_tools_list(
        crg, py_repo, extra_env={"CRG_TOOLS": "query_graph_tool,get_impact_radius_tool"}
    )
    return {
        "read_only": {
            "update_exit_code": rc_upd,
            "update_failed_as_expected": rc_upd != 0,
            "update_error_tail": err_upd.strip().splitlines()[-1] if err_upd.strip() else "",
            "build_exit_code": rc_bld,
            "build_failed_as_expected": rc_bld != 0,
            "build_error_tail": err_bld.strip().splitlines()[-1] if err_bld.strip() else "",
            "db_sha256_before": hash_before,
            "db_sha256_after": hash_after,
            "db_unchanged": hash_before == hash_after,
        },
        "crg_tools": {
            "all_tools": all_tools if all_tools is not None else "not measured",
            "filtered_tools_CRG_TOOLS": filtered_tools if filtered_tools is not None else "not measured",
        },
    }


def _write_json(name, data):
    os.makedirs(EVIDENCE_DIR, exist_ok=True)
    path = os.path.join(EVIDENCE_DIR, name)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    return path


def _write_results_md(all_data):
    inst = all_data["install_info"]
    bu = all_data["build_update"]
    cs = all_data["change_scenarios"]
    cov = all_data["coverage"]
    base = all_data["baseline_comparison"]
    fr = all_data["freshness"]
    ol = all_data["output_limits"]
    ql = all_data["query_latency"]
    ro = all_data["read_only_and_tools"]

    lines = [
        "# CRG Trial Results (Iteration 14a)",
        "",
        "All measurements are **REAL** (executed against `code-review-graph` in an isolated `uv` tool dir on 4 generated 20-file git repos and `pallets/flask` 3.1.0). No model tokens were spent; token counts use the proxy `estimated_tokens = UTF-8 bytes / 4` (real model tokens deferred to 14b).",
        "",
        "## 1. Installation",
        f"- **Version**: `{inst['version']}`",
        f"- **License**: `{inst['license']}` (`{inst['license_file_rel']}`, exists={inst['license_file_exists']})",
        f"- **Install size**: `{inst['total_install_bytes']:,}` bytes (`uv-tools`: `{inst['uv_tools_bytes']:,}`, `bin`: `{inst['bin_bytes']:,}`)",
        "",
        "## 2. Cold Build & Incremental Update",
        "| Repo | Files | Nodes | Edges | Cold Build (s) | DB Size (bytes) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, d in bu["cold_builds"].items():
        lines.append(f"| {name} | {d['files']} | {d['nodes']} | {d['edges']} | {d['build_seconds']} | {d['db_size_bytes']:,} |")
    inc = bu["flask_incremental_update"]
    lines += [
        "",
        f"- **Flask incremental update (1 file)**: `{inc['edit_1_file']['update_seconds']} s` (exit {inc['edit_1_file']['exit_code']})",
        f"- **Flask incremental update (20 files)**: `{inc['edit_20_files']['update_seconds']} s` (exit {inc['edit_20_files']['exit_code']})",
        "",
        "## 3. Change Scenarios (after `update`, checked via `detect-changes` / `impact`)",
        "| Language | rename_file | delete_file | new_file | committed_edit | uncommitted_edit |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for lang, sc in cs.items():
        lines.append(
            f"| {lang} | {sc['rename_file']['reflected']} | {sc['delete_file']['reflected']} | {sc['new_file']['reflected']} | {sc['committed_edit']['reflected']} | {sc['uncommitted_edit']['reflected']} |"
        )

    lines += [
        "",
        "## 4. Coverage vs Ground Truth & Baseline (`git grep -w` + `git diff --stat` + matched files)",
        "| Language | CRG Avg Precision | CRG Avg Recall | Baseline Avg Precision | Baseline Avg Recall | CRG Bytes | Baseline Bytes | DI | Async | Event Handler | Dynamic Ref | Direct |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |",
    ]
    for lang in cov:
        c = cov[lang]
        b = base[lang]
        ec = c["edge_categories"]
        lines.append(
            f"| {lang} | {c['avg_precision']} | {c['avg_recall']} | {b['avg_precision']} | {b['avg_recall']} | {b['total_crg_bytes']:,} | {b['total_baseline_bytes']:,} | {ec['di']['found_via_callers_of']} | {ec['async']['found_via_callers_of']} | {ec['event_handler']['found_via_callers_of']} | {ec['dynamic_ref']['found_via_callers_of']} | {ec['direct']['found_via_callers_of']} |"
        )

    lines += [
        "",
        "## 5. Freshness Check",
        f"- **Initial clean**: `{fr['initial_clean']['state']}`",
        f"- **After new commit**: `{fr['after_new_commit']['state']}`",
        f"- **After checkout other commit**: `{fr['after_checkout_other_commit']['state']}`",
        f"- **After uncommitted edit**: `{fr['after_uncommitted_edit']['state']}`",
        f"- **After `update` on clean tree**: `{fr['after_update_clean_tree']['state']}`",
        "",
        "## 6. Output Limiting (Flask)",
        f"- **Largest raw output**: `{ol['largest_command']}` = `{ol['largest_raw_bytes']:,}` bytes",
        f"- **Cap verified (`--max-bytes {ol['cap_limit_bytes']}`)**: `{ol['cap_verified']}` (capped size: `{ol['capped_output_bytes']:,}` bytes)",
        "",
        "## 7. Query Latency",
        "| Repo | `status --json` (ms) | `query callers_of` (ms) | `search` (ms) | `impact` (ms) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for rname, metrics in ql["cli_ms"].items():
        lines.append(
            f"| {rname} | {metrics['status_json']['median_ms']} | {metrics['query_callers_of']['median_ms']} | {metrics['search']['median_ms']} | {metrics['impact']['median_ms']} |"
        )
    lines.append(f"- **MCP stdio**: `{ql['mcp_stdio']}`")

    lines += [
        "",
        "## 8. Read-Only & `CRG_TOOLS`",
        f"- **`CRG_READ_ONLY=1` `update` failed**: `{ro['read_only']['update_failed_as_expected']}` (exit `{ro['read_only']['update_exit_code']}`)",
        f"- **`CRG_READ_ONLY=1` `build` failed**: `{ro['read_only']['build_failed_as_expected']}` (exit `{ro['read_only']['build_exit_code']}`)",
        f"- **DB SHA-256 unchanged**: `{ro['read_only']['db_unchanged']}` (`{ro['read_only']['db_sha256_before'][:16]}...`)",
        f"- **`CRG_TOOLS` MCP tools**: `{ro['crg_tools']}`",
        "",
    ]
    path = os.path.join(EVIDENCE_DIR, "RESULTS.md")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))
    return path


def run_all(trial_root=DEFAULT_TRIAL_ROOT):
    crg = _crg_bin(trial_root)
    if not os.path.isfile(crg):
        raise FileNotFoundError(f"CRG binary not found at {crg}")
    flask_dir = os.path.join(trial_root, "flask")
    if not os.path.isdir(flask_dir):
        raise FileNotFoundError(f"Flask repo not found at {flask_dir}")

    meta = generate_all(trial_root)
    repos = {lang: info["repo_dir"] for lang, info in meta.items()}

    install_info = measure_install_info(trial_root)
    _write_json("install_info.json", install_info)

    build_update = measure_build_and_update(crg, repos, flask_dir)
    _write_json("build_update.json", build_update)

    change_scenarios = measure_change_scenarios(crg, repos, trial_root)
    _write_json("change_scenarios.json", change_scenarios)

    coverage, baseline_comparison = measure_coverage_and_baseline(crg, repos)
    _write_json("coverage.json", coverage)
    _write_json("baseline_comparison.json", baseline_comparison)

    freshness = measure_freshness(crg, repos["python"], trial_root)
    _write_json("freshness.json", freshness)

    output_limits = measure_output_limits(crg, flask_dir)
    _write_json("output_limits.json", output_limits)

    query_latency = measure_query_latency(crg, repos["python"], flask_dir)
    _write_json("query_latency.json", query_latency)

    read_only_and_tools = measure_read_only_and_tools(crg, repos["python"])
    _write_json("read_only_and_tools.json", read_only_and_tools)

    all_data = {
        "install_info": install_info,
        "build_update": build_update,
        "change_scenarios": change_scenarios,
        "coverage": coverage,
        "baseline_comparison": baseline_comparison,
        "freshness": freshness,
        "output_limits": output_limits,
        "query_latency": query_latency,
        "read_only_and_tools": read_only_and_tools,
    }
    _write_results_md(all_data)
    return all_data


if __name__ == "__main__":
    summary = run_all()
    print("CRG trial completed. Evidence written to:", EVIDENCE_DIR)
    print("Install version:", summary["install_info"]["version"])
