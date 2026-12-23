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

    def test_a_turn_that_ended_in_login_expired_is_not_back(self):
        self.assertEqual(V.pane(ob(login_errors=1))[0], V.FAIL)
        self.assertEqual(V.pane(ob(login_errors=0))[0], V.PASS)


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


class Hung(unittest.TestCase):
    OK = dict(rule="hung", stuck_s=1205, reopen_s=1330, reopens=1, back_s=1350, old_alive=False, same_session=True, history_ok=True, stuck_at_end=False)

    def test_reopened_on_its_own_conversation_passes(self):
        self.assertEqual(V.pane(ob(**self.OK))[0], V.PASS)

    def test_anything_else_fails(self):
        for bad in (dict(stuck_s=None), dict(reopen_s=None), dict(reopen_s=900), dict(stuck_s=900), dict(reopens=2), dict(old_alive=True), dict(same_session=False),
                    dict(account_ok=False), dict(account_ok=None), dict(back_s=None), dict(back_s=1801), dict(history_ok=False), dict(stuck_at_end=True), dict(alive=False)):
            self.assertEqual(V.pane(ob(**{**self.OK, **bad}))[0], V.FAIL, bad)


class Kept(unittest.TestCase):
    OK = dict(rule="kept", reopened=False, stuck_s=None, watched_s=1600, problem=None, back_s=None)

    def test_left_alone_passes(self):
        self.assertEqual(V.pane(ob(**self.OK))[0], V.PASS)

    def test_anything_else_fails(self):
        for bad in (dict(reopened=True), dict(stuck_s=1210), dict(watched_s=600), dict(watched_s=None), dict(problem="menu gone"), dict(account_ok=False), dict(state="exited")):
            self.assertEqual(V.pane(ob(**{**self.OK, **bad}))[0], V.FAIL, bad)


class HeldUp(unittest.TestCase):
    def test_guard_proven_and_back_to_normal_passes(self):
        self.assertIsNone(V.held_up(1330, 1205, 1640, True, False))
        self.assertEqual(V.pane(ob(**{**Kept.OK, "stuck_s": 1205, "mark_ok": True}))[0], V.PASS)

    def test_reopened_fails_whatever_the_mark(self):
        self.assertEqual(V.pane(ob(**{**Kept.OK, "reopened": True, "mark_ok": True}))[0], V.FAIL)

    def test_unproven_or_not_back_is_a_problem(self):
        for a in ((None, 1205, 1640, True, False), (1330, None, 1640, True, False), (1330, 1205, None, False, False),
                  (1330, 1205, 1400, True, False), (1330, 1205, 1640, False, False), (1330, 1205, 1640, True, True)):
            self.assertTrue(V.held_up(*a), a)


class ExitCode(unittest.TestCase):
    def rows(self, **st):
        return [{"scenario": k, "status": st.get(k, V.PASS)} for k in V.ALL]

    def test_all_passed(self):
        self.assertEqual(V.exit_code(V.complete(self.rows(), V.ALL)), 0)

    def test_failed_or_skipped_is_not_zero(self):
        for s in (V.FAIL, V.SKIP):
            self.assertEqual(V.exit_code(V.complete(self.rows(S4=s), V.ALL)), 1)

    def test_missing_is_listed_and_not_zero(self):
        rows = V.complete(self.rows()[:-1], V.ALL)
        self.assertEqual((rows[-1]["scenario"], rows[-1]["status"]), ("S9", V.MISSING))
        self.assertEqual(V.exit_code(rows), 1)

    def test_no_results_is_not_zero(self):
        self.assertEqual(V.exit_code([]), 1)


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


class Helped(unittest.TestCase):
    def rows(self, probe, back):
        return [{"pane": "d1", "back_s": 289.7, "first_probe_s": probe}, {"pane": "d3", "back_s": back, "first_probe_s": probe}]

    def test_moved_only_after_the_drill_wrote_to_another_pane(self):
        self.assertEqual(V.helped(self.rows(285.1, 294.7), ["d3"]), ["d3"])

    def test_never_moved(self):
        self.assertEqual(V.helped(self.rows(285.1, None), ["d3"]), ["d3"])

    def test_moved_before_the_probe(self):
        self.assertEqual(V.helped(self.rows(285.1, 58.0), ["d3"]), [])

    def test_no_probe_was_needed(self):
        self.assertEqual(V.helped(self.rows(None, 58.0), ["d3"]), [])


if __name__ == "__main__":
    unittest.main()
