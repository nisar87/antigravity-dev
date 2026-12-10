import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import unittest


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN_ROOT = os.path.join(REPO_ROOT, "plugins", "antigravity-dev")
GUARD_EXE = os.path.join(PLUGIN_ROOT, "tools", "agy-guard.exe")
BUILD_CMD = os.path.join(PLUGIN_ROOT, "guard", "build.cmd")
FAKE_AGY = os.path.join(REPO_ROOT, "tests", "fake_agy.py")
TEST_STATE_ROOT = os.path.join(
    os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".antigravity-dev", "test", "agy-guard-test"
)
TEST_STATE_DIR = os.path.join(TEST_STATE_ROOT, "runs")

SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_TIMEOUT = 0x00000102

kernel32 = ctypes.windll.kernel32
kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
kernel32.WaitForSingleObject.restype = ctypes.c_uint32
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_int


def is_pid_alive(pid):
    if not pid or pid <= 0:
        return False
    handle = kernel32.OpenProcess(
        SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid)
    )
    if not handle:
        return False
    try:
        res = kernel32.WaitForSingleObject(handle, 0)
        return res == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def kill_pid_tree(pid):
    if not is_pid_alive(pid):
        return
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


class TestAgyGuard(unittest.TestCase):
    """SIMULATED: agy-guard.exe driving tests/fake_agy.py (no real agy)."""
    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(GUARD_EXE):
            res = subprocess.run(["cmd", "/c", BUILD_CMD], check=False)
            if res.returncode != 0 or not os.path.isfile(GUARD_EXE):
                raise RuntimeError("Failed to build agy-guard.exe")
        os.makedirs(TEST_STATE_DIR, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        if os.path.isdir(TEST_STATE_ROOT):
            shutil.rmtree(TEST_STATE_ROOT, ignore_errors=True)

    def setUp(self):
        self.procs = []
        self.pids_to_cleanup = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                kill_pid_tree(p.pid)
                try:
                    p.wait(timeout=5)
                except Exception:
                    pass
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        for pid in self.pids_to_cleanup:
            kill_pid_tree(pid)

    def make_env(self, extra=None):
        env = os.environ.copy()
        env["AGY_GUARD_REAL_AGY"] = sys.executable
        env["AGY_GUARD_STATE_DIR"] = TEST_STATE_DIR
        env.pop("AGY_GUARD_ENV_ALLOW", None)
        env.pop("AGY_GUARD_ENV_MODE", None)
        env.pop("AGY_GUARD_MAX_SECONDS", None)
        env.pop("AGY_GUARD_INTEGRITY", None)
        if extra:
            env.update(extra)
        return env

    def test_t1_arg_passthrough(self):
        tricky_args = [
            "hello world",
            'embedded "double quotes" here',
            "line1\nline2",
            "C:\\trailing\\backslash\\",
            'spaces and "quotes" and backslash\\',
        ]
        res = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "echo"] + tricky_args,
            env=self.make_env(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertGreaterEqual(len(lines), 2, res.stdout)
        received_args = json.loads(lines[0])
        self.assertEqual(received_args, ["echo"] + tricky_args)

    def test_t2_env_scrub_and_allow(self):
        res = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "echo"],
            env=self.make_env({"FAKE_SECRET_TOKEN": "x"}),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        env_names = json.loads(res.stdout.splitlines()[1])
        self.assertIn("AGY_GUARD_ACTIVE", env_names)
        self.assertNotIn("FAKE_SECRET_TOKEN", env_names)

        res_allowed = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "echo"],
            env=self.make_env(
                {"FAKE_SECRET_TOKEN": "x", "AGY_GUARD_ENV_ALLOW": "FAKE_*"}
            ),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res_allowed.returncode, 0, res_allowed.stderr)
        env_names_allowed = json.loads(res_allowed.stdout.splitlines()[1])
        self.assertIn("FAKE_SECRET_TOKEN", env_names_allowed)
        self.assertIn("AGY_GUARD_ACTIVE", env_names_allowed)

    def test_t3_exit_code_passthrough(self):
        res = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "exit", "7"],
            env=self.make_env(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 7)

    def test_t4_kill_guard_kills_descendants(self):
        p = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "120"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p)

        line = p.stdout.readline()
        self.assertTrue(line, "fake child did not output pid JSON")
        info = json.loads(line)
        child_pid = info["child_pid"]
        grandchild_pid = info["grandchild_pid"]
        self.pids_to_cleanup.extend([child_pid, grandchild_pid])

        self.assertTrue(is_pid_alive(child_pid))
        self.assertTrue(is_pid_alive(grandchild_pid))

        kill_res = subprocess.run(
            ["taskkill", "/PID", str(p.pid), "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(kill_res.returncode, 0, kill_res.stderr)
        p.wait(timeout=5)

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if not is_pid_alive(child_pid) and not is_pid_alive(grandchild_pid):
                break
            time.sleep(0.1)

        self.assertFalse(is_pid_alive(child_pid), "child_pid survived guard kill")
        self.assertFalse(
            is_pid_alive(grandchild_pid), "grandchild_pid survived guard kill"
        )

    def test_t5_wall_clock_limit(self):
        start = time.monotonic()
        p = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "60"],
            env=self.make_env({"AGY_GUARD_MAX_SECONDS": "3"}),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p)

        line = p.stdout.readline()
        self.assertTrue(line, "fake child did not output pid JSON")
        info = json.loads(line)
        child_pid = info["child_pid"]
        grandchild_pid = info["grandchild_pid"]
        self.pids_to_cleanup.extend([child_pid, grandchild_pid])

        rc = p.wait(timeout=15)
        elapsed = time.monotonic() - start
        stderr_out = p.stderr.read()

        self.assertEqual(rc, 124)
        self.assertLess(elapsed, 15.0)
        self.assertIn("wall-clock limit reached, process tree terminated", stderr_out)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not is_pid_alive(child_pid) and not is_pid_alive(grandchild_pid):
                break
            time.sleep(0.1)

        self.assertFalse(is_pid_alive(child_pid), "child_pid survived timeout")
        self.assertFalse(
            is_pid_alive(grandchild_pid), "grandchild_pid survived timeout"
        )

    def test_t6_single_run_lock(self):
        p1 = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "30", "--print"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p1)

        line = p1.stdout.readline()
        self.assertTrue(line, "first --print guard did not start child")
        info = json.loads(line)
        self.pids_to_cleanup.extend([info["child_pid"], info["grandchild_pid"]])

        start = time.monotonic()
        p2 = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "sleep", "30", "--print"],
            env=self.make_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        elapsed = time.monotonic() - start
        self.assertEqual(p2.returncode, 75, p2.stderr)
        self.assertLess(elapsed, 5.0)
        self.assertIn("another agy dispatch is already running", p2.stderr)

        # Calls without --print are never locked and run concurrently.
        p3 = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "2"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        p4 = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "2"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.extend([p3, p4])
        self.assertEqual(p3.wait(timeout=15), 0)
        self.assertEqual(p4.wait(timeout=15), 0)

    def test_t7_state_file_lifecycle(self):
        p = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "3"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p)

        line = p.stdout.readline()
        self.assertTrue(line)
        info = json.loads(line)
        self.pids_to_cleanup.extend([info["child_pid"], info["grandchild_pid"]])

        state_path = os.path.join(TEST_STATE_DIR, f"{p.pid}.json")
        self.assertTrue(os.path.isfile(state_path), "state file missing while running")
        with open(state_path, "r", encoding="utf-8") as fh:
            running_state = json.load(fh)
        self.assertEqual(running_state["guard_pid"], p.pid)
        self.assertIn(
            running_state["child_pid"],
            (info["child_pid"], info.get("parent_pid")),
        )
        self.assertTrue(is_pid_alive(running_state["child_pid"]))
        self.assertEqual(running_state["state"], "running")
        self.assertEqual(running_state["integrity"], "default")
        self.assertIn("fake_agy.py", running_state["args_preview"])
        self.assertTrue(running_state["started_utc"].endswith("Z"))

        rc = p.wait(timeout=15)
        self.assertEqual(rc, 0)

        with open(state_path, "r", encoding="utf-8") as fh:
            exited_state = json.load(fh)
        self.assertEqual(exited_state["state"], "exited")
        self.assertEqual(exited_state["exit_code"], 0)

    def test_t8_low_integrity_optional(self):
        res = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "echo", "low-integrity-check"],
            env=self.make_env({"AGY_GUARD_INTEGRITY": "low"}),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        received = json.loads(res.stdout.splitlines()[0])
        self.assertEqual(received, ["echo", "low-integrity-check"])

    def test_t9_abandoned_mutex_and_env_inherit(self):
        res_inherit = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "echo"],
            env=self.make_env(
                {"FAKE_SECRET_TOKEN": "x", "AGY_GUARD_ENV_MODE": "inherit"}
            ),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res_inherit.returncode, 0, res_inherit.stderr)
        env_names = json.loads(res_inherit.stdout.splitlines()[1])
        self.assertIn("FAKE_SECRET_TOKEN", env_names)

        p1 = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", "30", "--print"],
            env=self.make_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p1)
        line = p1.stdout.readline()
        self.assertTrue(line)
        info = json.loads(line)
        self.pids_to_cleanup.extend([info["child_pid"], info["grandchild_pid"]])

        subprocess.run(
            ["taskkill", "/PID", str(p1.pid), "/F"],
            capture_output=True,
            check=False,
        )
        p1.wait(timeout=5)

        p2 = subprocess.run(
            [GUARD_EXE, FAKE_AGY, "exit", "0", "--print"],
            env=self.make_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(p2.returncode, 0, p2.stderr)

    def test_default_state_dir_uses_userprofile(self):
        fake_profile = os.path.join(TEST_STATE_ROOT, "fake-profile-" + str(os.getpid()))
        os.makedirs(fake_profile, exist_ok=True)
        try:
            env = self.make_env()
            env.pop("AGY_GUARD_STATE_DIR", None)
            env["USERPROFILE"] = fake_profile
            res = subprocess.run(
                [GUARD_EXE, FAKE_AGY, "exit", "0"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            expected_dir = os.path.join(fake_profile, ".antigravity-dev", "guard-runs")
            files = [f for f in os.listdir(expected_dir) if f.endswith(".json")]
            self.assertTrue(files, f"expected state file in {expected_dir}")
        finally:
            shutil.rmtree(fake_profile, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
