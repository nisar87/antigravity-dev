#!/usr/bin/env python3
"""Collect redacted O3 real-testing evidence into a folder, zip, and SHA256SUMS."""

import argparse
import datetime
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MANAGED_ENV_KEYS = (
    "AGY_BIN",
    "AGY_MCP_MODEL",
    "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
    "MCP_TIMEOUT",
    "AGY_MCP_FATAL_PATTERNS",
    "AGY_GUARD_FORCE_JSON",
)
PLUGIN_KEEP_PREFIXES = ("antigravity-dev", "agent-delegation")
SECRET_RES = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"ghp_[0-9A-Za-z]{16,}"),
    re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z ]+ )?PRIVATE KEY-----", re.S),
)

FALLBACK_LOG_TEMPLATE = """# O3 Manual Interaction Log

- **Scenario**:
- **Date (UTC)**:
- **Environment**:

| # | Category (`user` / `sign-in`) | Exact Action Taken | Expected Result | Observed Result | Pass? |
|---|---|---|---|---|---|
| 1 | | | | | |

- **Total `user` interactions**:
- **Total `sign-in` interactions**:
- **Overall verdict**:
"""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def build_redactor(home_dir=None, username=None):
    home = os.path.abspath(home_dir or os.path.expanduser("~"))
    user = username if username is not None else (os.environ.get("USERNAME") or getpass.getuser() or "")
    home_variants = []
    for v in (home, home.replace("\\", "/"), home.replace("\\", "\\\\")):
        if v and v not in home_variants:
            home_variants.append(v)
    home_res = [re.compile(re.escape(v), re.I) for v in sorted(home_variants, key=len, reverse=True)]
    users_path_re = re.compile(r"[A-Za-z]:[/\\]{1,2}Users[/\\]{1,2}[^/\\\"'`\s]+", re.I)
    user_re = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(user) + r"(?![A-Za-z0-9_])", re.I) if len(user) >= 2 else None

    def redact_text(text):
        if not isinstance(text, str):
            return text
        out = text
        for pat in home_res:
            out = pat.sub("<home>", out)
        out = users_path_re.sub("<home>", out)
        if user_re is not None:
            out = user_re.sub("<user>", out)
        for sec in SECRET_RES:
            out = sec.sub("<REDACTED>", out)
        return out

    def redact_obj(obj):
        if isinstance(obj, str):
            return redact_text(obj)
        if isinstance(obj, list):
            return [redact_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {redact_obj(k): redact_obj(v) for k, v in obj.items()}
        return obj

    return redact_text, redact_obj


def _load_json_safe(path):
    if not os.path.isfile(path):
        return None, "missing"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), None
    except Exception as exc:
        return None, str(exc)


def _write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2)
        fh.write("\n")


def _find_agyctl(explicit_path, data_dir):
    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    candidates.append(os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py"))
    candidates.append(os.path.join(data_dir, "tools", "agyctl.py"))
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    return None


def _run_agyctl_json(agyctl_path, subcmd, data_dir, redact_text, redact_obj):
    if not agyctl_path:
        return {"error": "agyctl.py not found"}
    cmd = [sys.executable, "-B", agyctl_path, subcmd, "--json"]
    if subcmd == "doctor":
        cmd.extend(["--data-dir", data_dir])
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        parsed = None
        if p.stdout.strip():
            try:
                parsed = json.loads(p.stdout)
            except Exception:
                parsed = None
        return redact_obj({
            "returncode": p.returncode,
            "data": parsed,
            "stdout": None if parsed is not None else redact_text(p.stdout),
            "stderr": redact_text(p.stderr) if p.stderr else "",
        })
    except Exception as exc:
        return {"error": redact_text(str(exc))}


def _collect_versions(redact_text):
    versions = {}
    for tool in ("claude", "agy", "python", "git", "uv"):
        env_key = "AGYCTL_" + tool.upper()
        exe = os.environ.get(env_key, "").strip() or (sys.executable if tool == "python" else shutil.which(tool))
        if not exe:
            versions[tool] = {"found": False, "version": None}
            continue
        try:
            p = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, check=False)
            out = (p.stdout or p.stderr or "").strip().splitlines()
            versions[tool] = {
                "found": p.returncode == 0,
                "path": redact_text(exe),
                "version": redact_text(out[0]) if out else "",
                "returncode": p.returncode,
            }
        except Exception as exc:
            versions[tool] = {"found": False, "path": redact_text(exe), "error": redact_text(str(exc))}
    return versions


def _filter_plugin_dict(data):
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if any(k.startswith(p) for p in PLUGIN_KEEP_PREFIXES)}


def collect_evidence(out_dir, name="", data_dir=None, claude_config_dir=None, agyctl_path=None):
    home = os.path.abspath(os.path.expanduser("~"))
    redact_text, redact_obj = build_redactor(home_dir=home)

    resolved_data = os.path.abspath(data_dir or os.environ.get("AGYCTL_DATA_DIR") or os.path.join(home, ".antigravity-dev"))
    resolved_claude = os.path.abspath(claude_config_dir or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"))
    resolved_agyctl = _find_agyctl(agyctl_path, resolved_data)

    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", name.strip()) if name else ""
    bundle_name = "evidence-{}-{}".format(label, ts) if label else "evidence-{}".format(ts)
    out_abs = os.path.abspath(out_dir)
    bundle_dir = os.path.join(out_abs, bundle_name)
    os.makedirs(bundle_dir, exist_ok=True)

    # 1. Installer journal
    journal, j_err = _load_json_safe(os.path.join(resolved_data, "install", "journal.json"))
    _write_json(os.path.join(bundle_dir, "journal.json"), redact_obj(journal) if journal is not None else {"error": j_err})

    # 2 & 3. agyctl doctor --json and desktop-status --json
    _write_json(os.path.join(bundle_dir, "doctor.json"), _run_agyctl_json(resolved_agyctl, "doctor", resolved_data, redact_text, redact_obj))
    _write_json(os.path.join(bundle_dir, "desktop-status.json"), _run_agyctl_json(resolved_agyctl, "desktop-status", resolved_data, redact_text, redact_obj))

    # 4. installed_plugins.json (plugin entries only) & known_marketplaces.json (plugin entries only)
    ip, ip_err = _load_json_safe(os.path.join(resolved_claude, "plugins", "installed_plugins.json"))
    if isinstance(ip, dict):
        ip_filtered = {"version": ip.get("version"), "plugins": _filter_plugin_dict(ip.get("plugins"))}
        _write_json(os.path.join(bundle_dir, "installed_plugins.json"), redact_obj(ip_filtered))
    else:
        _write_json(os.path.join(bundle_dir, "installed_plugins.json"), {"error": ip_err})

    km, km_err = _load_json_safe(os.path.join(resolved_claude, "plugins", "known_marketplaces.json"))
    if isinstance(km, dict):
        _write_json(os.path.join(bundle_dir, "known_marketplaces.json"), redact_obj(_filter_plugin_dict(km)))
    else:
        _write_json(os.path.join(bundle_dir, "known_marketplaces.json"), {"error": km_err})

    # 5. settings.json managed keys only (never copy other settings)
    settings, s_err = _load_json_safe(os.path.join(resolved_claude, "settings.json"))
    if isinstance(settings, dict):
        env_obj = settings.get("env") if isinstance(settings.get("env"), dict) else {}
        managed_only = {k: env_obj[k] for k in MANAGED_ENV_KEYS if k in env_obj}
        _write_json(os.path.join(bundle_dir, "settings_managed.json"), redact_obj({"env": managed_only}))
    else:
        _write_json(os.path.join(bundle_dir, "settings_managed.json"), {"error": s_err})

    # 6. Guard state files
    gdir = os.environ.get("AGY_GUARD_STATE_DIR", "").strip() or os.path.join(resolved_data, "guard-runs")
    guard_out = os.path.join(bundle_dir, "guard_states")
    os.makedirs(guard_out, exist_ok=True)
    if os.path.isdir(gdir):
        for fname in sorted(os.listdir(gdir)):
            if fname.lower().endswith(".json"):
                gdata, g_err = _load_json_safe(os.path.join(gdir, fname))
                _write_json(os.path.join(guard_out, fname), redact_obj(gdata) if gdata is not None else {"error": g_err})

    # 7. Launcher config
    lcfg, l_err = _load_json_safe(os.path.join(resolved_data, "config.json"))
    _write_json(os.path.join(bundle_dir, "launcher_config.json"), redact_obj(lcfg) if lcfg is not None else {"error": l_err})

    # 8. Tool versions
    _write_json(os.path.join(bundle_dir, "versions.json"), _collect_versions(redact_text))

    # 9. Manual interaction log template
    tpl_path = os.path.join(REPO_ROOT, "docs", "onboarding", "0.10", "MANUAL-INTERACTION-LOG-TEMPLATE.md")
    if os.path.isfile(tpl_path):
        with open(tpl_path, "r", encoding="utf-8") as fh:
            tpl_text = fh.read()
    else:
        tpl_text = FALLBACK_LOG_TEMPLATE
    with open(os.path.join(bundle_dir, "manual-interaction-log.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(tpl_text)

    # 10. SHA256SUMS inside bundle + zip + SHA256SUMS alongside zip
    bundle_files = []
    for root, _dirs, files in os.walk(bundle_dir):
        for fname in sorted(files):
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, bundle_dir).replace("\\", "/")
            bundle_files.append((rel, fpath))
    bundle_files.sort(key=lambda item: item[0])

    inner_sums = os.path.join(bundle_dir, "SHA256SUMS")
    with open(inner_sums, "w", encoding="utf-8", newline="\n") as fh:
        for rel, fpath in bundle_files:
            fh.write("{}  {}\n".format(sha256_file(fpath), rel))

    zip_path = os.path.join(out_abs, bundle_name + ".zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, fpath in bundle_files + [("SHA256SUMS", inner_sums)]:
            zf.write(fpath, arcname="{}/{}".format(bundle_name, rel))

    outer_sums = os.path.join(out_abs, "SHA256SUMS")
    with open(outer_sums, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("{}  {}\n".format(sha256_file(zip_path), os.path.basename(zip_path)))

    return {"bundle_dir": bundle_dir, "zip_path": zip_path, "sha256sums": outer_sums}


def main():
    parser = argparse.ArgumentParser(description="Collect redacted O3 real-testing evidence.")
    parser.add_argument("--out", default=os.path.join(REPO_ROOT, "sandbox-evidence"))
    parser.add_argument("--name", default="")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--claude-config-dir", default=None)
    parser.add_argument("--agyctl", default=None)
    args = parser.parse_args()
    res = collect_evidence(
        out_dir=args.out,
        name=args.name,
        data_dir=args.data_dir,
        claude_config_dir=args.claude_config_dir,
        agyctl_path=args.agyctl,
    )
    print("bundle_dir={}".format(res["bundle_dir"]))
    print("zip={}".format(res["zip_path"]))
    print("sha256sums={}".format(res["sha256sums"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
