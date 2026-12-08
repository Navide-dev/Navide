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


if __name__ == "__main__":
    unittest.main()
