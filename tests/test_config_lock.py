r"""SIMULATED (no agy, no Claude): opt-in config lock with real NTFS ACLs on ONE fixed fixture,
%USERPROFILE%\.antigravity-dev\test\locked-fixture, reused across runs. The fixture cannot be removed
without elevation; it is a documented leftover (cleanup command: see docs/SECURITY.md)."""

import json
import os
import subprocess
import unittest

import helpers as H
import agyctl


ELEVATED_SKIP_REASON = "ACL deny not enforceable for elevated administrator"


class SimulatedConfigLockTests(unittest.TestCase):
    """SIMULATED: lock-config / check-lock / unlock-config --dry-run / audit-pack lock alert."""

    @classmethod
    def setUpClass(cls):
        if agyctl.is_elevated_admin():
            raise unittest.SkipTest(ELEVATED_SKIP_REASON)
        cls.data = H.new_dir("lock-data")
        cls.env = H.ctl_env(cls.data, extra={"AGYCTL_PROCS_JSON": "[]"})
        f = H.LOCK_FIXTURE
        os.makedirs(os.path.join(f, ".claude"), exist_ok=True)
        for rel, body in ((os.path.join(".claude", "settings.json"), '{"permissions": {}}\n'),
                          ("CLAUDE.md", "# supervisor rules\n")):
            if not os.path.exists(os.path.join(f, rel)):
                with open(os.path.join(f, rel), "w") as fh:
                    fh.write(body)
        if not os.path.isfile(os.path.join(f, ".agent-runs", "antigravity-dev", "state.json")):
            H.run_ctl_inproc(["init-project", f], cls.env)
        rc, d, so, se = H.run_ctl_inproc(["check-lock", f], cls.env)
        if rc == 0:
            assert d["locked"], so
        else:
            rc, d, so, se = H.run_ctl_inproc(["lock-config", f], cls.env)
            assert rc == 0, so + se

    @classmethod
    def tearDownClass(cls):
        H.rmtree(cls.data)

    def test_locked_state_reported(self):
        rc, d, so, _ = H.run_ctl_inproc(["check-lock", H.LOCK_FIXTURE], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["locked"])
        self.assertEqual(len(d["items"]), 3)

    def test_same_user_cannot_write_create_or_reacl(self):
        s = os.path.join(H.LOCK_FIXTURE, ".claude", "settings.json")
        with self.assertRaises(PermissionError):
            open(s, "a").close()
        with self.assertRaises(PermissionError):
            open(os.path.join(H.LOCK_FIXTURE, ".claude", "new.json"), "x").close()
        with self.assertRaises(PermissionError):
            open(os.path.join(H.LOCK_FIXTURE, "CLAUDE.md"), "a").close()
        for target in (s, os.path.join(H.LOCK_FIXTURE, ".claude")):
            r = subprocess.run(["icacls", target, "/reset"], capture_output=True, text=True, check=False)
            self.assertNotEqual(r.returncode, 0, "same user must not be able to re-ACL " + target)
            r = subprocess.run(["icacls", target, "/setowner", os.environ["USERNAME"]], capture_output=True,
                               text=True, check=False)
            self.assertNotEqual(r.returncode, 0)

    def test_probe_reports_parent_level_gaps(self):
        rc, d, so, _ = H.run_ctl_inproc(["check-lock", "--probe", H.LOCK_FIXTURE], self.env)
        probe = d["probe"]
        self.assertTrue(probe["write .claude/settings.json"].startswith("BLOCKED"))
        self.assertTrue(probe["re-ACL CLAUDE.md (icacls /remove:d)"].startswith("BLOCKED"))
        # Known, documented gaps (parent folder grants delete-child): reported, not hidden.
        self.assertIn(probe["rename .claude via parent"].split()[0], ("POSSIBLE", "BLOCKED"))
        self.assertIn(probe["delete CLAUDE.md"].split()[0], ("POSSIBLE", "BLOCKED"))
        with open(os.path.join(self.data, "lock-probe-latest.json"), "w") as fh:
            json.dump(probe, fh, indent=2)
        # The probe recreated CLAUDE.md without the lock if deletion was possible: audit-pack must flag it.
        if probe["delete CLAUDE.md"] == "POSSIBLE":
            rc, d, so, _ = H.run_ctl_inproc(["audit-pack", H.LOCK_FIXTURE, "--since", "HEAD"], self.env)
            self.assertIn("CONFIG_LOCK_BROKEN", d["alerts"], so)
            rc, d, so, se = H.run_ctl_inproc(["lock-config", H.LOCK_FIXTURE], self.env)
            self.assertEqual(rc, 0, so + se)

    def test_unlock_dry_run_lists_elevated_reset(self):
        rc, d, so, _ = H.run_ctl_inproc(["unlock-config", "--dry-run", H.LOCK_FIXTURE], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(all("/reset" in c for c in d["elevated_commands"]))
        self.assertEqual(len(d["elevated_commands"]), 3)


class ElevatedAdminConfigLockTests(unittest.TestCase):
    """SIMULATED: lock-config, check-lock, and doctor report honestly when elevated admin."""

    def setUp(self):
        self.data = H.new_dir("elev-lock-data")
        self.settings = os.path.join(self.data, "cfg", "settings.json")
        os.makedirs(os.path.dirname(self.settings), exist_ok=True)
        H.write_installed_plugins(os.path.dirname(self.settings))
        self.env = H.ctl_env(self.data, self.settings, extra={
            "AGYCTL_PROCS_JSON": "[]",
            "AGYCTL_CSC": "",
            "AGYCTL_TEST_ELEVATED": "1",
        })
        self.proj = H.make_project(with_config=True)

    def tearDown(self):
        H.rmtree(self.proj)
        H.rmtree(self.data)

    def test_elevated_admin_honest_reporting_and_doctor_warning(self):
        rc, lc, so, _ = H.run_ctl_inproc(["lock-config", "--dry-run", self.proj], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(lc["elevated_admin"])
        self.assertFalse(lc["effective_protection"])
        self.assertIn("elevated administrator", lc["warning"])

        rc, cl, so, _ = H.run_ctl_inproc(["check-lock", self.proj], self.env)
        self.assertEqual(rc, 1, so)
        self.assertTrue(cl["elevated_admin"])
        self.assertFalse(cl["effective_protection"])
        self.assertIn("elevated administrator", cl["warning"])

        rc, _, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        rc, doc, so, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["checks"]["elevated_admin"])
        self.assertTrue(any("elevated_admin" in w for w in doc["warnings"]))

        rc_txt, _, so_txt, _ = H.run_ctl_inproc(["doctor", "--fast"], self.env)
        self.assertEqual(rc_txt, 0, so_txt)
        self.assertIn("Warning:", so_txt)
        self.assertIn("elevated administrator", so_txt)


if __name__ == "__main__":
    unittest.main()
