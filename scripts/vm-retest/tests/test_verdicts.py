# Run: python3 -m unittest discover -s scripts/vm-retest/tests
# Cases come from the 0.2.51 dry-run and post-release rows the old rules judged FAIL although the product worked,
# next to the real 0.2.51 failures that must stay FAIL.
import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "guest"))
import verdicts as V


class WhatsNew(unittest.TestCase):
    def test_fresh_install_without_modal_is_skip(self):
        self.assertEqual(V.whats_new("", "fresh", "0.2.51")[0], V.SKIP)

    def test_fresh_install_with_modal_fails(self):
        self.assertEqual(V.whats_new("What’s New · v0.2.51", "fresh", "0.2.51")[0], V.FAIL)

    def test_update_path(self):
        self.assertEqual(V.whats_new("What’s New · v0.2.51\nNavide Bot Commanders", "update", "0.2.51")[0], V.PASS)
        self.assertEqual(V.whats_new("", "update", "0.2.51")[0], V.FAIL)
        self.assertEqual(V.whats_new("What’s New · v0.2.50", "update", "0.2.51")[0], V.FAIL)


class AccountsPage(unittest.TestCase):
    def test_tour_overlay_is_skip(self):
        tour = V.tour_step("wm\nSTEP 3 OF 6\nType a sentence here and press Enter,")
        self.assertEqual(tour, "STEP 3 OF 6")
        self.assertEqual(V.accounts_page(0, tour)[0], V.SKIP)

    def test_cards_pass_and_empty_fails(self):
        self.assertEqual(V.accounts_page(15, None)[0], V.PASS)
        self.assertEqual(V.accounts_page(0, None)[0], V.FAIL)


class PaneSwitch(unittest.TestCase):
    OK = {"ok": True, "status": "switched-pane", "request_id": "2", "profile_id": "__default__"}

    def test_noop_switch_is_skip(self):  # rc4: m1 already on VM-B after the upgrade
        r = {"ok": True, "status": "switched-pane", "request_id": "1", "profile_id": "da40ecb2"}
        self.assertEqual(V.pane_switch(r, "da40ecb2", "da40ecb2", "da40ecb2", True, True, True, False)[0], V.SKIP)

    def test_real_switch_passes_without_scrollback_marker(self):
        self.assertEqual(V.pane_switch(self.OK, "da40ecb2", "__default__", "__default__", True, True, True, False)[0], V.PASS)

    def test_refusal_fails(self):  # R3-2: Default refused with needs-user
        r = {"ok": False, "status": "needs-user", "profile_id": "__default__", "error": "has not signed in"}
        self.assertEqual(V.pane_switch(r, "f4d8ef4e", "__default__", "f4d8ef4e", True, False, True, False)[0], V.FAIL)

    def test_wrong_account_or_no_resume_fails(self):
        self.assertEqual(V.pane_switch(self.OK, "da40ecb2", "__default__", "da40ecb2", True, True, True, False)[0], V.FAIL)
        self.assertEqual(V.pane_switch(self.OK, "da40ecb2", "__default__", "__default__", True, True, False, False)[0], V.FAIL)
        self.assertEqual(V.pane_switch(self.OK, "da40ecb2", "__default__", "__default__", True, None, None, True)[0], V.PASS)


class FromField(unittest.TestCase):
    NOOP = {"id": 1, "from_profile_id": "da40ecb2", "to_profile_id": "da40ecb2", "status": "switched-pane"}
    REAL = {"id": 2, "from_profile_id": "da40ecb2", "to_profile_id": "__default__", "status": "switched-pane"}

    def test_noop_row_is_not_a_failure(self):
        self.assertEqual(V.from_field([self.REAL, self.NOOP], {"1": "da40ecb2", "2": "da40ecb2"})[0], V.PASS)

    def test_only_noop_rows_is_skip(self):
        self.assertEqual(V.from_field([self.NOOP], {"1": "da40ecb2"})[0], V.SKIP)

    def test_from_equal_to_on_a_real_switch_still_fails(self):  # 0.2.51 finding 4: Default -> VM-B recorded from=VM-B
        row = {"id": 1, "from_profile_id": "9a2cf290", "to_profile_id": "9a2cf290", "status": "switched-pane"}
        self.assertEqual(V.from_field([row], {"1": "__default__"})[0], V.FAIL)
        self.assertEqual(V.from_field([row], {})[0], V.FAIL)

    def test_from_not_the_account_left_fails(self):
        row = {"id": 3, "from_profile_id": "9a2cf290", "to_profile_id": "__default__", "status": "switched-pane"}
        self.assertEqual(V.from_field([row], {"3": "c801593d"})[0], V.FAIL)

    def test_no_completed_switch_fails(self):
        self.assertEqual(V.from_field([{"id": 2, "status": "needs-user"}], {})[0], V.FAIL)


class Commander(unittest.TestCase):
    def test_follow_judged_by_detail_not_commander_list(self):
        self.assertEqual(V.commander_follow("74c3a461", "wm / cmdr79dd", "cmdr79dd", False)[0], V.PASS)

    def test_follow_failures(self):
        self.assertEqual(V.commander_follow(None, "wm / cmdr2d1f", "cmdr2d1f", None)[0], V.FAIL)
        self.assertEqual(V.commander_follow("3cc77e95", "沒有分格", "cmdr2d1f", False)[0], V.FAIL)
        self.assertEqual(V.commander_follow("3cc77e95", "wm / cmdr2d1f", "cmdr2d1f", True)[0], V.FAIL)

    def test_reused_commander_is_skip(self):
        self.assertEqual(V.commander_created(True, None, "wm / cmdr2d1f", "cmdr2d1f")[0], V.SKIP)
        self.assertEqual(V.commander_created(False, None, "wm / cmdr2d1f", "cmdr2d1f")[0], V.FAIL)


class Others(unittest.TestCase):
    def test_migration_wait(self):
        self.assertFalse(V.migration_wait([], False))
        self.assertTrue(V.migration_wait(["... claude login migration: __default__ promoted (removed slot, kept -)"], False))

    def test_failover(self):
        self.assertEqual(V.failover({"profile_id": "x"}, "")[0], V.PASS)
        self.assertEqual(V.failover(None, '{"reason": "credential-override"}')[0], V.SKIP)
        self.assertEqual(V.failover(None, "")[0], V.FAIL)

    def test_delete_owner(self):
        self.assertEqual(V.delete_owner("HOME_LOGIN_IN_USE: 2 running claude pane(s)", False, "9a2cf290", "vm-b@example.invalid", "vm-a@example.invalid")[0], V.SKIP)
        self.assertEqual(V.delete_owner("", True, "__default__", "vm-a@example.invalid", "vm-a@example.invalid")[0], V.PASS)
        self.assertEqual(V.delete_owner("", True, "9a2cf290", "vm-b@example.invalid", "vm-a@example.invalid")[0], V.FAIL)

    def test_interrupt_needs_a_running_turn(self):
        self.assertEqual(V.interrupt(False, False, False), ((V.SKIP, V.interrupt(False, False, False)[0][1]),) * 2)
        self.assertEqual([v[0] for v in V.interrupt(True, True, False)], [V.PASS, V.FAIL])


if __name__ == "__main__":
    unittest.main()
