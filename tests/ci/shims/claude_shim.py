#!/usr/bin/env python3
"""Simulated Claude Code CLI shim for CI (records calls, emulates marketplace/plugin CLI)."""

import json
import os
import shutil
import sys
import time


def _log(args):
    log_dir = os.environ.get("AGY_CI_SHIM_LOG_DIR", "").strip()
    if not log_dir:
        return
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "claude.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tool": "claude", "argv": args}) + "\n")


def _load_json(path, default):
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def _cfg_dir():
    cfg = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if cfg:
        return os.path.abspath(cfg)
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, ".claude")


def main():
    args = sys.argv[1:]
    _log(args)

    if args == ["--version"]:
        print("2.1.341 (Claude Code)")
        return 0

    cfg = _cfg_dir()
    plugins_dir = os.path.join(cfg, "plugins")
    km_path = os.path.join(plugins_dir, "known_marketplaces.json")
    ip_path = os.path.join(plugins_dir, "installed_plugins.json")

    if args[:3] == ["plugin", "marketplace", "add"] and len(args) >= 4:
        src = args[3]
        km = _load_json(km_path, {})
        name = "agent-delegation-mcp" if "agent-delegation-mcp" in src else "antigravity-dev"
        mj = os.path.join(src, ".claude-plugin", "marketplace.json")
        if os.path.isfile(mj):
            try:
                name = _load_json(mj, {}).get("name") or name
            except Exception:
                pass
        source_obj = {"source": "directory", "path": src} if os.path.isdir(src) else {"source": "github", "repo": src}
        km[name] = {"source": source_obj, "installLocation": src}
        _save_json(km_path, km)
        print(f"Added marketplace {name}")
        return 0

    if args[:3] == ["plugin", "marketplace", "remove"] and len(args) >= 4:
        name = args[3]
        km = _load_json(km_path, {})
        km.pop(name, None)
        _save_json(km_path, km)
        print(f"Removed marketplace {name}")
        return 0

    if args[:2] == ["plugin", "install"] and len(args) >= 3:
        delay_ms = int(os.environ.get("AGY_CI_SHIM_DELAY_MS", "0") or "0")
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
        pid = args[2]
        ip = _load_json(ip_path, {"version": 2, "plugins": {}})
        plugins = ip.setdefault("plugins", {})
        km = _load_json(km_path, {})
        if pid == "antigravity-dev@antigravity-dev":
            ver = "0.9.0"
            mkt_loc = (km.get("antigravity-dev") or {}).get("installLocation") or ""
            p_src = os.path.join(mkt_loc, "plugins", "antigravity-dev")
            p_json = os.path.join(p_src, ".claude-plugin", "plugin.json")
            if os.path.isfile(p_json):
                try:
                    ver = str(_load_json(p_json, {}).get("version") or ver)
                except Exception:
                    pass
            cache_dir = os.path.join(plugins_dir, "cache", "antigravity-dev", "antigravity-dev", ver)
            if os.path.isdir(p_src):
                if os.path.isdir(cache_dir):
                    shutil.rmtree(cache_dir, ignore_errors=True)
                shutil.copytree(p_src, cache_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                os.makedirs(cache_dir, exist_ok=True)
            plugins[pid] = [{
                "scope": "user",
                "version": ver,
                "installPath": cache_dir,
                "installedAt": "2026-12-12T00:00:00Z",
                "lastUpdated": "2026-12-12T00:00:00Z",
            }]
            if "agent-delegation-mcp" in km and "agent-delegation@agent-delegation-mcp" not in plugins:
                dep_cache = os.path.join(plugins_dir, "cache", "agent-delegation-mcp", "agent-delegation", "1.13.2")
                os.makedirs(dep_cache, exist_ok=True)
                plugins["agent-delegation@agent-delegation-mcp"] = [{
                    "scope": "user",
                    "version": "1.13.2",
                    "installPath": dep_cache,
                    "installedAt": "2026-12-12T00:00:00Z",
                    "auto": True,
                }]
        else:
            mkt_name = pid.split("@", 1)[1] if "@" in pid else "unknown"
            plug_name = pid.split("@", 1)[0]
            dep_cache = os.path.join(plugins_dir, "cache", mkt_name, plug_name, "1.13.2")
            os.makedirs(dep_cache, exist_ok=True)
            plugins[pid] = [{
                "scope": "user",
                "version": "1.13.2",
                "installPath": dep_cache,
                "installedAt": "2026-12-12T00:00:00Z",
            }]
        _save_json(ip_path, ip)
        print(f"Installed {pid}")
        return 0

    if args[:2] == ["plugin", "uninstall"] and len(args) >= 3:
        pid = args[2]
        ip = _load_json(ip_path, {"version": 2, "plugins": {}})
        ip.setdefault("plugins", {}).pop(pid, None)
        _save_json(ip_path, ip)
        print(f"Uninstalled {pid}")
        return 0

    if args[:2] == ["plugin", "list"]:
        ip = _load_json(ip_path, {"version": 2, "plugins": {}})
        for pid in sorted((ip.get("plugins") or {}).keys()):
            print(pid)
        return 0

    print(f"claude shim: unsupported args {args}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
