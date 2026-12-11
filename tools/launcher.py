#!/usr/bin/env python3
"""Antigravity Dev launcher (stdlib only): readiness check, Desktop restart consent, project setup, and launch."""

import sys
sys.dont_write_bytecode = True

import argparse
import glob
import importlib.util
import json
import os
import re
import shlex
import subprocess
import tempfile
import urllib.parse


def _is_test_mode():
    return os.environ.get("AGYCTL_TEST") == "1"


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
GITHUB_URL_RE = re.compile(
    r"^(?:https?://(?:www\.)?github\.com/[\w.-]+/[\w.-]+(?:\.git)?/?|git@github\.com:[\w.-]+/[\w.-]+(?:\.git)?)$",
    re.I,
)
SAFE_GIT_FLAGS = ["-c", "core.fsmonitor=", "-c", "core.hooksPath=NUL", "-c", "core.pager=cat"]
MANAGEMENT_CMDS = ("doctor", "repair", "update", "uninstall", "dashboard", "where")


def resolve_data_dir(explicit=None):
    for cand in (os.environ.get("AGYCTL_DATA_DIR"), explicit, os.environ.get("CLAUDE_PLUGIN_DATA")):
        if cand and str(cand).strip():
            return os.path.abspath(str(cand).strip())
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, ".antigravity-dev")


def resolve_agyctl_path(data_dir_path=None):
    override = os.environ.get("AGYCTL_BIN", "").strip() if _is_test_mode() else ""
    if override and os.path.isfile(override):
        return os.path.abspath(override)
    here_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py"),
    ]
    cfg = os.environ.get("CLAUDE_CONFIG_DIR", "").strip() or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".claude"
    )
    ip_path = os.path.join(cfg, "plugins", "installed_plugins.json")
    if os.path.isfile(ip_path):
        try:
            with open(ip_path, "r", encoding="utf-8") as fh:
                ip = json.load(fh)
            entries = (ip.get("plugins") or {}).get("antigravity-dev@antigravity-dev") or []
            for ent in entries:
                if isinstance(ent, dict) and ent.get("installPath"):
                    candidates.insert(0, os.path.join(ent["installPath"], "tools", "agyctl.py"))
        except Exception:
            pass
    candidates.append(os.path.join(here_dir, "agyctl.py"))
    if data_dir_path:
        candidates.append(os.path.join(data_dir_path, "bin", "agyctl.py"))
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    raise FileNotFoundError("Could not locate agyctl.py")


def load_agyctl_module(agyctl_path):
    spec = importlib.util.spec_from_file_location("agyctl_mod", agyctl_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def config_path(data_dir_path):
    return os.path.join(data_dir_path, "config.json")


def load_launcher_config(data_dir_path):
    p = config_path(data_dir_path)
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_launcher_config(data_dir_path, cfg):
    os.makedirs(data_dir_path, exist_ok=True)
    p = config_path(data_dir_path)
    fd, tmp = tempfile.mkstemp(prefix=".cfg-", dir=data_dir_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(cfg, indent=2) + "\n")
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _default_input(prompt_text=""):
    try:
        return input(prompt_text)
    except EOFError:
        return ""


def get_or_ask_projects_dir(data_dir_path, input_fn=_default_input, output_fn=print, explicit=None):
    if explicit and explicit.strip():
        chosen = os.path.abspath(os.path.expanduser(explicit.strip()))
        os.makedirs(chosen, exist_ok=True)
        cfg = load_launcher_config(data_dir_path)
        cfg["projects_dir"] = chosen
        save_launcher_config(data_dir_path, cfg)
        return chosen
    cfg = load_launcher_config(data_dir_path)
    existing = cfg.get("projects_dir")
    if isinstance(existing, str) and existing.strip() and os.path.isdir(existing):
        return os.path.abspath(existing)
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    default_dir = os.path.join(home, "Projects")
    ans = (input_fn("Folder for your Antigravity Dev projects [default: {}]: ".format(default_dir)) or "").strip()
    chosen = os.path.abspath(os.path.expanduser(ans)) if ans else default_dir
    os.makedirs(chosen, exist_ok=True)
    cfg["projects_dir"] = chosen
    save_launcher_config(data_dir_path, cfg)
    output_fn("Saved projects folder: {}".format(chosen))
    return chosen


def is_github_url(value):
    return bool(value and GITHUB_URL_RE.match(value.strip()))


def repo_name_from_url(url):
    tail = url.strip().rstrip("/").split("/")[-1]
    if ":" in tail and "/" not in tail:
        tail = tail.split(":")[-1]
    if tail.lower().endswith(".git"):
        tail = tail[:-4]
    if not tail or tail in (".", "..") or any(ch in tail for ch in ("\\", "/", ":")):
        raise ValueError("Invalid repository name in URL: {}".format(url))
    return tail


def resolve_git_bin(ctl_mod):
    return ctl_mod.which_tool("git") or "git"


def resolve_project_target(
    target_args,
    cwd,
    data_dir_path,
    ctl_mod,
    input_fn=_default_input,
    output_fn=print,
    projects_dir_override=None,
    git_runner=None,
):
    if git_runner is None:
        def git_runner(cmd, run_cwd=None):
            return subprocess.run(cmd, cwd=run_cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)

    git_bin = resolve_git_bin(ctl_mod)

    if not target_args:
        proj = os.path.abspath(cwd)
        if not os.path.isdir(proj):
            raise FileNotFoundError("Project folder does not exist: {}".format(proj))
        return proj

    if target_args[0] == "new":
        if len(target_args) < 2 or not target_args[1].strip():
            raise ValueError("Specify a project name: antigravity-dev new <name>")
        raw_name = target_args[1].strip()
        if os.path.isabs(raw_name) or os.sep in raw_name or "/" in raw_name:
            proj = os.path.abspath(os.path.expanduser(raw_name))
        else:
            norm_cwd = os.path.normcase(os.path.abspath(cwd))
            sys_dirs = {
                os.path.normcase(os.path.abspath(data_dir_path)),
                os.path.normcase(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")),
            }
            if norm_cwd in sys_dirs:
                base = get_or_ask_projects_dir(data_dir_path, input_fn=input_fn, output_fn=output_fn, explicit=projects_dir_override)
            else:
                base = os.path.abspath(cwd)
            proj = os.path.join(base, raw_name)
        os.makedirs(proj, exist_ok=True)
        if not os.path.exists(os.path.join(proj, ".git")):
            p = git_runner([git_bin] + SAFE_GIT_FLAGS + ["init"], run_cwd=proj)
            if p.returncode != 0:
                raise RuntimeError("git init failed: {}".format((p.stderr or p.stdout).strip()))
        return os.path.abspath(proj)

    raw_target = target_args[0].strip()
    if is_github_url(raw_target):
        pdir = get_or_ask_projects_dir(data_dir_path, input_fn=input_fn, output_fn=output_fn, explicit=projects_dir_override)
        name = repo_name_from_url(raw_target)
        dest = os.path.join(pdir, name)
        if os.path.isdir(dest):
            if os.path.exists(os.path.join(dest, ".git")):
                output_fn("Using existing cloned repository: {}".format(dest))
                return os.path.abspath(dest)
            raise FileExistsError("Target folder already exists and is not a git repo: {}".format(dest))
        output_fn("Cloning {} into {}...".format(raw_target, dest))
        p = git_runner([git_bin] + SAFE_GIT_FLAGS + ["clone", raw_target, dest], run_cwd=pdir)
        if p.returncode != 0:
            raise RuntimeError("git clone failed: {}".format((p.stderr or p.stdout).strip()))
        return os.path.abspath(dest)

    proj = os.path.abspath(os.path.expanduser(raw_target))
    if not os.path.isdir(proj):
        raise FileNotFoundError("Project folder does not exist: {}".format(proj))
    return proj


def resolve_requirements_arg(req_arg, project_dir, orig_cwd):
    if req_arg and req_arg.strip():
        raw = req_arg.strip()
        for base in (orig_cwd, project_dir):
            cand = raw if os.path.isabs(raw) else os.path.join(base, raw)
            if os.path.isfile(cand):
                abs_cand = os.path.abspath(cand)
                try:
                    rel = os.path.relpath(abs_cand, project_dir)
                    if not rel.startswith("..") and not os.path.isabs(rel):
                        return "@" + rel.replace("\\", "/")
                except ValueError:
                    pass
                return "@" + abs_cand
        return raw

    # Auto-detect REQUIREMENTS.md or docs/requirements*.md in existing project
    try:
        for entry in sorted(os.listdir(project_dir), key=lambda s: s.lower()):
            if entry.lower() == "requirements.md" and os.path.isfile(os.path.join(project_dir, entry)):
                return "@" + entry
    except OSError:
        pass
    docs_dir = os.path.join(project_dir, "docs")
    if os.path.isdir(docs_dir):
        try:
            matches = [
                entry for entry in sorted(os.listdir(docs_dir), key=lambda s: s.lower())
                if entry.lower().startswith("requirements") and entry.lower().endswith(".md")
                and os.path.isfile(os.path.join(docs_dir, entry))
            ]
            if matches:
                return "@docs/" + matches[0]
        except OSError:
            pass
    return None


def build_start_text(project_dir, req_token):
    if req_token:
        return '/antigravity-dev:antigravity-dev "{}" {}'.format(project_dir, req_token)
    return '/antigravity-dev:antigravity-dev "{}"'.format(project_dir)


def build_desktop_deep_link(project_dir, prompt_text):
    query = urllib.parse.urlencode(
        [("folder", project_dir), ("prompt", prompt_text)],
        quote_via=urllib.parse.quote,
    )
    return "claude://code/new?" + query


def _default_open_protocol_url(url):
    if hasattr(os, "startfile"):
        try:
            os.startfile(url)
            return True, ""
        except Exception as exc:
            return False, str(exc)
    return False, "protocol handler launch is only supported on Windows"


def _default_copy_clipboard(text):
    override = os.environ.get("AGYCTL_CLIPBOARD_CMD", "").strip() if _is_test_mode() else ""
    if override:
        env = os.environ.copy()
        env["AGYCTL_CLIP_TEXT"] = text
        cmd_parts = [
            t[1:-1] if len(t) >= 2 and t[0] == '"' and t[-1] == '"' else t
            for t in shlex.split(override, posix=False)
        ]
        p = subprocess.run(cmd_parts, env=env, capture_output=True, text=True, check=False)
        return p.returncode == 0, (p.stderr or p.stdout).strip()
    env = os.environ.copy()
    env["AGY_CLIP_TEXT"] = text
    p = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "Set-Clipboard -Value $env:AGY_CLIP_TEXT"],
        env=env, capture_output=True, text=True, check=False,
    )
    return p.returncode == 0, (p.stderr or p.stdout).strip()


def _plain_problem_summary(doc):
    mapping = {
        "missing:python": "Python 3.12+ is missing",
        "missing:uv": "uv is missing",
        "missing:git": "Git is missing",
        "missing:agy": "Antigravity CLI (agy) is missing",
        "settings_invalid": "Claude settings file has invalid JSON",
        "setup_needed": "Plugin guard or settings need setup/repair",
        "agy_models_failed": "Antigravity CLI sign-in or model check failed",
        "session_env_inactive": "Session environment is not configured yet",
    }
    probs = doc.get("problems") or []
    return ", ".join(mapping.get(p, p) for p in probs) or "unknown setup issue"


def _run_ctl_subproc(agyctl_path, sub_args, data_dir_path):
    cmd = [sys.executable, "-B", agyctl_path] + list(sub_args)
    if data_dir_path and "--data-dir" not in sub_args:
        cmd += ["--data-dir", data_dir_path]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def _check_and_offer_repair(agyctl_path, data_dir_path, yes=False, input_fn=_default_input, output_fn=print):
    p = _run_ctl_subproc(agyctl_path, ["doctor", "--fast", "--json"], data_dir_path)
    try:
        doc = json.loads(p.stdout)
    except Exception:
        doc = {"ok": p.returncode == 0, "problems": []}
    if p.returncode == 0 and doc.get("ok"):
        return True, doc

    summary = _plain_problem_summary(doc)
    output_fn("Setup check found a problem: {}.".format(summary))
    if not yes:
        ans = (input_fn("Would you like to repair the setup now? [Y/n] ") or "").strip()
        if ans and not re.match(r"^y(?:es)?$", ans, re.I):
            output_fn("Repair cancelled. Run 'antigravity-dev repair' when ready.")
            return False, doc

    output_fn("Repairing setup...")
    rep = _run_ctl_subproc(agyctl_path, ["repair", "--yes", "--json"], data_dir_path)
    if rep.returncode != 0:
        output_fn("Repair failed: {}".format((rep.stderr or rep.stdout).strip()[:300]))
        return False, doc

    p2 = _run_ctl_subproc(agyctl_path, ["doctor", "--fast", "--json"], data_dir_path)
    try:
        doc2 = json.loads(p2.stdout)
    except Exception:
        doc2 = {"ok": p2.returncode == 0, "problems": []}
    if p2.returncode != 0 or not doc2.get("ok"):
        output_fn("Setup still has issues after repair: {}.".format(_plain_problem_summary(doc2)))
        return False, doc2
    output_fn("Setup repaired.")
    return True, doc2


def _build_terminal_settings_file(ctl_mod, args_ns, data_dir_path):
    sp = ctl_mod.settings_path(args_ns)
    data, _existed, _err = ctl_mod.load_settings_for_edit(sp)
    cur_env = (data or {}).get("env") or {}
    want, _note = ctl_mod.desired_env(args_ns, cur_env)
    sess_dir = os.path.join(data_dir_path, "sessions")
    os.makedirs(sess_dir, exist_ok=True)
    sess_path = os.path.join(sess_dir, "terminal-{}.json".format(os.getpid()))
    ctl_mod.atomic_write_text(sess_path, json.dumps({"env": want}, indent=2) + "\n")
    return sess_path


def run_launcher(
    argv,
    cwd=None,
    input_fn=_default_input,
    output_fn=print,
    clipboard_fn=None,
    procs_fn=None,
    app_id_fn=None,
    close_fn=None,
    launch_fn=None,
    git_runner=None,
    claude_runner=None,
    open_url_fn=None,
    ctl_runner=None,
):
    orig_cwd = os.path.abspath(cwd or os.getcwd())
    clipboard_fn = clipboard_fn or _default_copy_clipboard

    # Extract --data-dir early so management commands can also resolve agyctl
    data_dir_override = None
    for i, tok in enumerate(argv):
        if tok == "--data-dir" and i + 1 < len(argv):
            data_dir_override = argv[i + 1]
        elif tok.startswith("--data-dir="):
            data_dir_override = tok.split("=", 1)[1]
    data_dir_path = resolve_data_dir(data_dir_override)
    agyctl_path = resolve_agyctl_path(data_dir_path)

    # Management commands pass directly through to agyctl.py
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("--data-dir", "--req", "--projects-dir"):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if tok in MANAGEMENT_CMDS:
            sub_argv = [tok] + argv[:i] + argv[i + 1:]
            if data_dir_override is None and "--data-dir" not in sub_argv:
                sub_argv += ["--data-dir", data_dir_path]
            cmd = [sys.executable, "-B", agyctl_path] + sub_argv
            if ctl_runner is not None:
                return int(ctl_runner(cmd))
            p = subprocess.run(cmd, check=False)
            return p.returncode
        break

    parser = argparse.ArgumentParser(prog="antigravity-dev", add_help=True)
    parser.add_argument("target", nargs="*", help="Folder, GitHub URL, or 'new <name>'")
    parser.add_argument("--req", default=None, help="Requirements text or file path")
    parser.add_argument("--terminal", action="store_true", help="Launch Claude Code in terminal instead of Desktop")
    parser.add_argument(
        "--desktop-link",
        action="store_true",
        help="Experimental: open Claude Desktop via claude://code/new link (still copies command to clipboard)",
    )
    parser.add_argument("--data-dir", default=None, help="Override plugin data directory")
    parser.add_argument("--projects-dir", default=None, help="Override folder for cloned/new projects")
    parser.add_argument("--yes", action="store_true", help="Auto-approve repair prompts")
    parser.add_argument("--dry-run", action="store_true", help="Show actions without launching")
    args = parser.parse_args(argv)

    ctl_mod = load_agyctl_module(agyctl_path)
    args_ns = argparse.Namespace(data_dir=data_dir_path, settings=None, yes_consented=True)

    # 1. Readiness check (doctor; on problems offer repair in plain words)
    ok_ready, _doc = _check_and_offer_repair(
        agyctl_path, data_dir_path, yes=args.yes, input_fn=input_fn, output_fn=output_fn
    )
    if not ok_ready:
        return 1

    # 2. Desktop status & restart consent (Desktop mode)
    if not args.terminal:
        ds_rc = 0
        res, ds_rc = ctl_mod.desktop_restart_flow(
            args_ns,
            procs_fn=procs_fn,
            app_id_fn=app_id_fn,
            close_fn=close_fn,
            launch_fn=launch_fn,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if ds_rc != 0:
            return ds_rc

    # 3. Resolve project folder (cwd, folder, GitHub clone, or new <name>)
    try:
        project_dir = resolve_project_target(
            args.target,
            orig_cwd,
            data_dir_path,
            ctl_mod,
            input_fn=input_fn,
            output_fn=output_fn,
            projects_dir_override=args.projects_dir,
            git_runner=git_runner,
        )
    except Exception as exc:
        output_fn("Error: {}".format(exc))
        return 1

    req_token = resolve_requirements_arg(args.req, project_dir, orig_cwd)
    start_text = build_start_text(project_dir, req_token)

    if args.dry_run:
        output_fn("Project: {}".format(project_dir))
        if args.terminal:
            output_fn("Mode: terminal")
        elif args.desktop_link:
            output_fn("Mode: desktop-link (experimental)")
            output_fn("Deep link: {}".format(build_desktop_deep_link(project_dir, start_text)))
        else:
            output_fn("Mode: desktop")
        output_fn("Start text: {}".format(start_text))
        return 0

    # 4a. Terminal alternative (--settings <file> per O1 E2)
    if args.terminal:
        claude_cmd = ctl_mod.tool_cmd("AGYCTL_CLAUDE", "claude")
        if not claude_cmd:
            output_fn("Error: Claude Code CLI (claude) was not found.")
            return 1
        sess_file = _build_terminal_settings_file(ctl_mod, args_ns, data_dir_path)
        full_cmd = claude_cmd + ["--settings", sess_file, start_text]
        if claude_runner is not None:
            return int(claude_runner(full_cmd, project_dir))
        p = subprocess.run(full_cmd, cwd=project_dir, check=False)
        return p.returncode

    # 4b. Experimental --desktop-link mode (off by default; clipboard remains fallback)
    if args.desktop_link:
        deep_link = build_desktop_deep_link(project_dir, start_text)
        output_fn(
            "Experimental: opening Claude Desktop via claude://code/new link "
            "(start command also copied to clipboard as fallback)."
        )
        clip_ok, clip_err = clipboard_fn(start_text)
        open_protocol = open_url_fn or _default_open_protocol_url
        opened, open_err = open_protocol(deep_link)
        if not opened:
            output_fn("Error: Could not open claude:// link ({}).".format(open_err))
            return 1
        output_fn("If Claude Desktop did not pre-fill a new session, follow these fallback steps:")
        output_fn('  1. Open the Code tab and click "New session".')
        output_fn("  2. Choose folder: {}".format(project_dir))
        if clip_ok:
            output_fn("  3. Paste (Ctrl+V) and press Enter: {}".format(start_text))
        else:
            output_fn("  3. Copy and run this command ({}): {}".format(clip_err or "clipboard unavailable", start_text))
        return 0

    # 4c. Open Claude Desktop via AppUserModelID + clipboard + 3 plain steps
    resolve_app_id = app_id_fn or ctl_mod.get_desktop_app_id
    launch_app = launch_fn or ctl_mod._default_launch_desktop_app
    app_id = resolve_app_id()
    if not app_id:
        output_fn("Error: Claude Desktop was not found. Install it with 'winget install Anthropic.Claude' or re-run the installer.")
        return 1

    clip_ok, clip_err = clipboard_fn(start_text)
    launched, launch_err = launch_app(app_id)
    if not launched:
        output_fn("Error: Could not open Claude Desktop ({}).".format(launch_err))
        return 1

    output_fn("Claude Desktop is opening{}. Follow these 3 steps:".format(
        " (start command copied to clipboard)" if clip_ok else ""
    ))
    output_fn('  1. Open the Code tab and click "New session".')
    output_fn("  2. Choose folder: {}".format(project_dir))
    if clip_ok:
        output_fn("  3. Paste (Ctrl+V) and press Enter: {}".format(start_text))
    else:
        output_fn("  3. Copy and run this command ({}): {}".format(clip_err or "clipboard unavailable", start_text))
    return 0


def main(argv=None):
    return run_launcher(sys.argv[1:] if argv is None else list(argv))


if __name__ == "__main__":
    sys.exit(main())
