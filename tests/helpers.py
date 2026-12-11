"""Shared helpers for the antigravity-dev test suites. Stdlib only.

All throwaway state lives under %USERPROFILE%\\.antigravity-dev\\test\\ .
"""

import atexit
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import uuid

_TOOLS_DIR = os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), "plugins", "antigravity-dev", "tools")
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import agyctl  # noqa: E402


def slow(obj):
    """Mark a test class or method as slow (skipped in --fast, included in --full)."""
    obj._slow = True
    return obj

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN_ROOT = os.path.join(REPO_ROOT, "plugins", "antigravity-dev")
AGYCTL = os.path.join(PLUGIN_ROOT, "tools", "agyctl.py")
GUARD = os.path.join(PLUGIN_ROOT, "tools", "agy-guard.exe")
MOCK = os.path.join(REPO_ROOT, "tests", "mock_agy.py")
FAKE_TOOL = os.path.join(REPO_ROOT, "tests", "fake_tool.py")
SHIM_CLAUDE = os.path.join(REPO_ROOT, "tests", "ci", "shims", "claude_shim.py")
TEST_ROOT = os.path.join(
    os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".antigravity-dev", "test"
)
RUN_ROOT = os.path.join(TEST_ROOT, "run-{}".format(uuid.uuid4().hex[:8]))
TEST_LOCK_NAMESPACE = "test-" + os.path.basename(RUN_ROOT)
LOCK_FIXTURE = os.path.join(TEST_ROOT, "locked-fixture")


def _on_rm_error(fn, path, _exc_info):
    try:
        os.chmod(path, stat.S_IWRITE)
        fn(path)
    except OSError:
        pass


def new_dir(prefix):
    os.makedirs(RUN_ROOT, exist_ok=True)
    d = os.path.join(RUN_ROOT, "{}-{}".format(prefix, uuid.uuid4().hex[:8]))
    os.makedirs(d)
    return d


def rmtree(path):
    if not path or not os.path.exists(path):
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_on_rm_error)
        else:
            shutil.rmtree(path, onerror=_on_rm_error)
    except OSError:
        pass


atexit.register(rmtree, RUN_ROOT)


_ISOLATED_ENV_PREFIXES = ("AGY_", "AGYCTL_", "AGYINST_", "MCP_", "CLAUDE", "AGENT_MCP_")


def scrub_host_env(env=None):
    """Remove host AGY_*, AGYCTL_*, AGYINST_*, MCP_*, AGENT_MCP_*, CLAUDE* / CLAUDECODE vars."""
    target = os.environ if env is None else env
    for k in list(target.keys()):
        if k == "CLAUDECODE" or k.startswith(_ISOLATED_ENV_PREFIXES):
            target.pop(k, None)
    return target


scrub_host_env(os.environ)


def _clean_base_env():
    return scrub_host_env(os.environ.copy())


def clean_env(extra=None):
    """Return a clean copy of the process environment with isolated prefixes scrubbed."""
    env = _clean_base_env()
    if extra:
        env.update(extra)
    return env


def write_installed_plugins(cfg_dir, include_antigravity_dev=True):
    """Write a minimal installed_plugins.json fixture with agent-delegation (and optionally antigravity-dev)."""
    plugins_dir = os.path.join(cfg_dir, "plugins")
    os.makedirs(plugins_dir, exist_ok=True)
    plugins = {
        "agent-delegation@agent-delegation-mcp": [
            {
                "scope": "user",
                "version": "1.13.2",
                "installedAt": "2026-12-11T00:00:00Z",
                "auto": True,
            }
        ]
    }
    if include_antigravity_dev:
        plugin_ver = "0.9.0"
        pj_path = os.path.join(PLUGIN_ROOT, ".claude-plugin", "plugin.json")
        if os.path.isfile(pj_path):
            try:
                with open(pj_path, "r", encoding="utf-8") as pfh:
                    plugin_ver = str(json.load(pfh).get("version") or plugin_ver)
            except (OSError, ValueError):
                pass
        plugins["antigravity-dev@antigravity-dev"] = [
            {
                "scope": "user",
                "version": plugin_ver,
                "installPath": PLUGIN_ROOT,
                "installedAt": "2026-12-11T00:00:00Z",
            }
        ]
    ip_path = os.path.join(plugins_dir, "installed_plugins.json")
    with open(ip_path, "w", encoding="utf-8") as fh:
        json.dump({"version": 2, "plugins": plugins}, fh, indent=2)
    return ip_path


def ctl_env(data_dir, settings=None, extra=None):
    env = _clean_base_env()
    env["AGYCTL_TEST"] = "1"
    env["AGYCTL_DATA_DIR"] = data_dir
    env["AGYCTL_SETTINGS"] = settings or os.path.join(data_dir, "settings.json")
    env["CLAUDE_CONFIG_DIR"] = os.path.dirname(env["AGYCTL_SETTINGS"])
    env["AGYCTL_PYTHON"] = sys.executable
    env["AGYCTL_GIT"] = shutil.which("git") or FAKE_TOOL
    env["AGYCTL_UV"] = FAKE_TOOL
    env["AGYCTL_AGY"] = MOCK
    env["AGYCTL_CLAUDE"] = SHIM_CLAUDE
    env["AGYCTL_NO_REGISTRY_PATH"] = "1"
    env["AGYCTL_RUNS_DIR"] = os.path.join(data_dir, "runs")
    env["AGYCTL_USAGE_RETRY_DELAYS"] = "0,0"
    env["AGYCTL_FAKE_REG_JSON"] = json.dumps({"hkcu": {}, "hklm": {}})
    env.setdefault("AGY_GUARD_LOCK_NAMESPACE", TEST_LOCK_NAMESPACE)
    if extra:
        env.update(extra)
    return env


def run_ctl(args, env, timeout=180, cwd=None):
    p = subprocess.run([sys.executable, "-B", AGYCTL] + list(args), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)
    data = None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        pass
    return p.returncode, data, p.stdout, p.stderr


def run_ctl_inproc(args, env, timeout=None, cwd=None):
    """Run agyctl.main(args) in-process with isolated env, cwd, and stdio."""
    old_env = os.environ.copy()
    old_cwd = os.getcwd()
    old_stdin, old_stdout, old_stderr = sys.stdin, sys.stdout, sys.stderr
    old_argv = sys.argv
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        os.environ.clear()
        os.environ.update(env)
        if cwd:
            os.chdir(cwd)
        sys.stdin = io.StringIO("")
        sys.stdout = out_buf
        sys.stderr = err_buf
        sys.argv = [AGYCTL] + list(args)
        try:
            rc = agyctl.main(list(args))
            if rc is None:
                rc = 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else (1 if exc.code else 0)
    finally:
        sys.stdin = old_stdin
        sys.stdout = old_stdout
        sys.stderr = old_stderr
        sys.argv = old_argv
        try:
            os.chdir(old_cwd)
        except OSError:
            pass
        os.environ.clear()
        os.environ.update(old_env)
    so = out_buf.getvalue()
    se = err_buf.getvalue()
    data = None
    try:
        data = json.loads(so)
    except ValueError:
        pass
    return rc, data, so, se


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd] + list(args), env=_clean_base_env(), capture_output=True, text=True, check=False)


def make_project(scenario=None, with_tests=True, with_config=False):
    d = new_dir("proj")
    git(d, "init", "-q")
    git(d, "config", "user.name", "test")
    git(d, "config", "user.email", "test@localhost")
    with open(os.path.join(d, ".gitignore"), "w") as fh:
        fh.write(".mock-agy/\n.agent-runs/\n__pycache__/\n")
    with open(os.path.join(d, "calc.py"), "w") as fh:
        fh.write("def add(a, b):\n    raise NotImplementedError\n")
    if with_tests:
        with open(os.path.join(d, "test_calc.py"), "w") as fh:
            fh.write("import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n"
                     "    def test_add(self):\n        self.assertEqual(calc.add(2, 3), 5)\n\n\n"
                     "if __name__ == '__main__':\n    unittest.main()\n")
    if with_config:
        os.makedirs(os.path.join(d, ".claude"))
        with open(os.path.join(d, ".claude", "settings.json"), "w") as fh:
            fh.write('{"permissions": {}}\n')
        with open(os.path.join(d, "CLAUDE.md"), "w") as fh:
            fh.write("# supervisor rules\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "baseline")
    if scenario is not None:
        set_scenario(d, scenario)
    return d


def set_scenario(d, scenario):
    os.makedirs(os.path.join(d, ".mock-agy"), exist_ok=True)
    with open(os.path.join(d, ".mock-agy", "scenario.json"), "w") as fh:
        json.dump(scenario, fh)


def guard_env(data_dir, extra=None):
    env = _clean_base_env()
    env["AGY_GUARD_REAL_AGY"] = sys.executable
    env["AGY_GUARD_TARGET_PREFIX"] = '"{}"'.format(MOCK)
    env["AGY_GUARD_STATE_DIR"] = os.path.join(data_dir, "guard-runs")
    env.setdefault("AGY_GUARD_LOCK_NAMESPACE", TEST_LOCK_NAMESPACE)
    if extra:
        env.update(extra)
    return env


def dispatch_argv(model, prompt):
    """Same argv shape agent-delegation 1.13.2 uses (agy_mcp_server.py dispatch_agy)."""
    return [GUARD, "--dangerously-skip-permissions", "--new-project", "--disable-slash-commands",
            "--print-timeout", "0s", "--model", model, "--print", prompt]


def start_dispatch(project, data_dir, run_id, model="gemini-4-hydrogen-high", prompt="do it", extra_env=None):
    """Start the guard like the MCP server would and write an agent-delegation style run record."""
    runs = os.path.join(data_dir, "runs")
    os.makedirs(runs, exist_ok=True)
    out_p = os.path.join(runs, run_id + ".out")
    err_p = os.path.join(runs, run_id + ".err")
    with open(out_p, "wb") as o, open(err_p, "wb") as e:
        p = subprocess.Popen(dispatch_argv(model, prompt), cwd=project, env=guard_env(data_dir, extra_env),
                             stdout=o, stderr=e, stdin=subprocess.DEVNULL)
    rec = {"schema": 1, "run_id": run_id, "cli": "agy", "pid": p.pid, "cwd": project, "model": model,
           "started_at": time.time(), "stdout_path": out_p, "stderr_path": err_p, "state": "running",
           "exit_code": None, "ended_at": None}
    write_record(runs, rec)
    return p, rec


def finish_record(data_dir, rec, rc):
    rec.update({"state": "finished", "exit_code": rc, "ended_at": time.time()})
    write_record(os.path.join(data_dir, "runs"), rec)


def write_record(runs, rec):
    with open(os.path.join(runs, rec["run_id"] + ".json"), "w", encoding="utf-8") as fh:
        json.dump(rec, fh)


def tasklist_alive(pid):
    """Process existence as seen by tasklist (the brief requires tasklist-based assertions)."""
    p = subprocess.run(["tasklist", "/FI", "PID eq {}".format(pid), "/FO", "CSV", "/NH"], env=_clean_base_env(),
                       capture_output=True, text=True, check=False)
    return '"{}"'.format(pid) in p.stdout


def wait_dead(pids, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(tasklist_alive(p) for p in pids):
            return True
        time.sleep(0.15)
    return not any(tasklist_alive(p) for p in pids)


def read_mock_log(project):
    p = os.path.join(project, ".mock-agy", "log.jsonl")
    if not os.path.isfile(p):
        return []
    entries = []
    try:
        with open(p, encoding="utf-8") as fh:
            for l in fh:
                s = l.strip()
                if not s:
                    continue
                try:
                    entries.append(json.loads(s))
                except ValueError:
                    pass
    except OSError:
        return []
    return entries


def wait_for_child(project, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for e in read_mock_log(project):
            if "grandchild_pid" in e:
                return e
        time.sleep(0.05)
    return None


def kill_tree(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], env=_clean_base_env(), capture_output=True, check=False)
