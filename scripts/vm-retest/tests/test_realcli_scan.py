# Run: python3 -m unittest discover -s scripts/vm-retest/tests
# The real-CLI round's leak search (guest/realcli_scan.py). Keys here are made at run time, never written in this file.
import pathlib, sys, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "guest"))
import realcli_scan as S


class Scan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = pathlib.Path(self.tmp.name)
        self.key = S.make_canary("claude")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data):
        p = self.root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data); return p

    def test_plain_utf16_and_json_escaped_copies_are_leaks(self):
        self.put("logs/a.log", b"x " + self.key.encode() + b" y")
        self.put("logs/b.log", ("z" + self.key).encode("utf-16-le"))
        self.put("c.json", ('{"k":"' + self.key.replace("/", "\\/") + '"}').encode())
        self.put("clean.txt", b"nothing here")
        leaks, secure = S.scan_tree([self.root], self.key)
        self.assertEqual(sorted(pathlib.Path(p).name for p in leaks), ["a.log", "b.log", "c.json"])
        self.assertEqual(secure, [])

    def test_secure_store_is_reported_apart(self):
        self.put(".navide/cli-profiles/__secrets__/cli-api-key-0a1b2c3d", self.key.encode())
        self.put(".navide-panes/api-key/codex/pane1/auth.json", self.key.encode())
        self.put(".navide/cli-profiles/claude/0a1b2c3d/settings.json", self.key.encode())
        leaks, secure = S.scan_tree([self.root], self.key)
        self.assertEqual(len(secure), 2)
        self.assertEqual([pathlib.Path(p).name for p in leaks], ["settings.json"])

    def test_cache_folders_and_symlinks_are_skipped(self):
        self.put("node_modules/x/k.txt", self.key.encode())
        real = self.put("real.txt", b"clean")
        (self.root / "link.txt").symlink_to(real)
        self.assertEqual(S.scan_tree([self.root], self.key), ([], []))

    def test_missing_root_is_fine(self):
        self.assertEqual(S.scan_tree([self.root / "nope"], self.key), ([], []))

    def test_argv_and_env_hits(self):
        lines = ["python3 realcli.py add claude vm", "curl -H x-api-key:" + self.key, ""]
        self.assertEqual(S.argv_hits(lines, self.key), [1])
        self.assertEqual(S.env_hits(["A=1", "K=" + self.key, None], self.key), [1])

    def test_redact(self):
        self.assertEqual(S.redact("a " + self.key + " b", self.key), "a <key> b")
        self.assertEqual(S.redact("a", None), "a")

    def test_canary_shapes(self):
        self.assertTrue(S.make_canary("claude").startswith("sk-ant-api03-navidecanary"))
        self.assertTrue(S.make_canary("codex").startswith("sk-proj-navidecanary"))
        self.assertNotEqual(S.make_canary("claude"), S.make_canary("claude"))

    def test_secret_store_gone(self):
        pid = "0a1b2c3d"
        self.assertEqual(S.secret_store_gone(self.root, pid, "linux"), (True, []))
        self.put(f".navide/cli-profiles/__secrets__@1234abcd/cli-api-key-{pid}", b"x")
        gone, hits = S.secret_store_gone(self.root, pid, "linux")
        self.assertFalse(gone); self.assertEqual(len(hits), 1)


class Reach(unittest.TestCase):
    def test_refused_fake_key_passes(self):
        self.assertEqual(S.reach_verdict("API Error: 401 {\"type\":\"error\",\"error\":{\"type\":\"authentication_error\"")[0], "PASS")
        self.assertEqual(S.reach_verdict("Invalid API key · Fix external API key")[0], "PASS")

    def test_sign_in_screen_or_key_prompt_fails(self):
        self.assertEqual(S.reach_verdict("Select login method:\n1. Claude account")[0], "FAIL")
        st, d = S.reach_verdict("Detected a custom API key in your environment ... 401")
        self.assertEqual(st, "FAIL"); self.assertTrue(d["env_key_prompt"])

    def test_nothing_in_log_fails(self):
        self.assertEqual(S.reach_verdict("> Reply with the word ok.")[0], "FAIL")


class Precedence(unittest.TestCase):
    def setUp(self):
        self.k, self.d = S.digest(S.make_canary("claude")), S.digest(S.make_canary("claude"))

    def rows(self, *hs, field="x_api_key"):
        return [{"path": "/v1/messages", field: h} for h in hs]

    def test_env_key_reaching_the_api_is_a_bug(self):
        self.assertEqual(S.precedence_verdict("key", self.rows(self.d), self.k, self.d, False), ("FAIL", "env-wins"))
        self.assertEqual(S.precedence_verdict("key", self.rows(self.k, self.d), self.k, self.d, False), ("FAIL", "env-wins"))
        self.assertEqual(S.precedence_verdict("token", self.rows(self.d, field="bearer"), self.k, self.d, False), ("FAIL", "env-wins"))

    def test_account_key_wins(self):
        self.assertEqual(S.precedence_verdict("key", self.rows(self.k), self.k, self.d, False), ("PASS", "helper-wins"))
        self.assertEqual(S.precedence_verdict("token", self.rows(self.k), self.k, self.d, False), ("PASS", "helper-wins"))

    def test_key_prompt_without_request_fails(self):
        self.assertEqual(S.precedence_verdict("key", [], self.k, self.d, True), ("FAIL", "env-key-prompt"))

    def test_no_request_is_not_a_pass(self):
        self.assertEqual(S.precedence_verdict("key", [], self.k, self.d, False), ("INFO", "no-request"))
        self.assertEqual(S.precedence_verdict("key", self.rows(None), self.k, self.d, False), ("INFO", "unknown-credential"))

    def test_url_case(self):
        self.assertEqual(S.precedence_verdict("url", self.rows(self.k), self.k, self.d, False), ("INFO", "base-url-followed"))
        self.assertEqual(S.precedence_verdict("url", [], self.k, self.d, False), ("INFO", "no-request"))


if __name__ == "__main__":
    unittest.main()
