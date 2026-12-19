# Run: python3 -m unittest discover -s scripts/vm-retest/tests
import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "guest"))
import drill_verdicts as V


def ob(**k):
    return {"pane": "d1", "alive": True, "state": "idle", "account_ok": True, "back_s": 30.0, **k}


class Pane(unittest.TestCase):
    def test_back_in_time_passes(self):
        self.assertEqual(V.pane(ob())[0], V.PASS)

    def test_too_slow_fails(self):
        self.assertEqual(V.pane(ob(back_s=301))[0], V.FAIL)

    def test_never_back_fails(self):
        self.assertEqual(V.pane(ob(back_s=None))[0], V.FAIL)

    def test_dead_fails_even_with_a_request(self):
        self.assertEqual(V.pane(ob(state="dead"))[0], V.FAIL)
        self.assertEqual(V.pane(ob(alive=False))[0], V.FAIL)

    def test_wrong_account_fails(self):
        self.assertEqual(V.pane(ob(account_ok=False, account="a", want_account="b"))[0], V.FAIL)

    def test_account_not_checked_is_fine(self):
        self.assertEqual(V.pane(ob(account_ok=None))[0], V.PASS)

    def test_missing_record_fails(self):
        self.assertEqual(V.pane(ob(missing=True))[0], V.FAIL)


class Scenario(unittest.TestCase):
    def judged(self, *obs):
        return [{**o, "status": V.pane(o)[0]} for o in obs]

    def test_all_back(self):
        st, why, slow = V.scenario(self.judged(ob(back_s=12), ob(pane="d2", back_s=80.25)))
        self.assertEqual((st, slow), (V.PASS, 80.2))

    def test_one_pane_out_fails_the_scenario(self):
        st, why, _ = V.scenario(self.judged(ob(), ob(pane="d2", back_s=None)))
        self.assertEqual(st, V.FAIL)
        self.assertIn("d2", why)

    def test_precondition_is_skip(self):
        self.assertEqual(V.scenario([], "no second account")[0], V.SKIP)

    def test_no_panes_is_skip(self):
        self.assertEqual(V.scenario([])[0], V.SKIP)


class FirstRun(unittest.TestCase):
    STEPS = [{"name": "install", "s": 40}, {"name": "first launch", "s": 20}, {"name": "Gatekeeper prompt", "s": None, "manual": True}]

    def test_manual_steps_are_not_timed(self):
        st, why, total = V.first_run(self.STEPS, True)
        self.assertEqual((st, total), (V.PASS, 60))
        self.assertIn("1 步", why)

    def test_over_limit_fails(self):
        self.assertEqual(V.first_run([{"name": "wizard", "s": 400}], True)[0], V.FAIL)

    def test_unusable_pane_fails(self):
        self.assertEqual(V.first_run(self.STEPS, False)[0], V.FAIL)


class Excerpt(unittest.TestCase):
    def test_credentials_are_cut(self):
        fake = "fake-at-" + "0123abcd"; tok = "abc" + "123"
        out = V.excerpt([f"failover d1 token={tok} {fake}", "noise"], pane_hint="d1")
        self.assertEqual(len(out), 1)
        self.assertNotIn(tok, out[0])
        self.assertNotIn(fake, out[0])

    def test_pane_lines_kept_over_other_failures(self):
        lines = ["d1 respawn failed"] + [f"other error {i}" for i in range(10)]
        out = V.excerpt(lines, n=3, pane_hint="d1")
        self.assertIn("d1 respawn failed", out)
        self.assertEqual(len(out), 3)


if __name__ == "__main__":
    unittest.main()
