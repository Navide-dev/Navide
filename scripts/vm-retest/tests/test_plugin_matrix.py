# Run: python3 -m unittest discover -s scripts/vm-retest/tests
import importlib.util, json, pathlib, tempfile, unittest

spec = importlib.util.spec_from_file_location("plugin_matrix", pathlib.Path(__file__).resolve().parents[1] / "host" / "plugin-matrix.py")
M = importlib.util.module_from_spec(spec); spec.loader.exec_module(M)


def row(platform, cap, item, status, probe="probe-x"):
    return {"platform": platform, "cap": cap, "probe": probe, "item": item, "status": status, "reason": ""}


class Matrix(unittest.TestCase):
    def write(self, rows):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
        f.write("\n".join(json.dumps(r) for r in rows) + "\n"); f.close()
        return f.name

    def test_worst_status_wins(self):
        rows = [row("linux", "C2", "a", "PASS"), row("linux", "C2", "b", "MANUAL"), row("linux", "C2", "c", "FAIL")]
        caps, plats, table = M.matrix(rows)
        self.assertEqual(table["C2"]["linux"]["status"], "FAIL")
        self.assertEqual(table["C2"]["linux"]["counts"], {"FAIL": 1, "MANUAL": 1, "PASS": 1})

    def test_pending_outranks_manual_and_pass(self):
        caps, plats, table = M.matrix([row("windows", "G6", "a", "PASS"), row("windows", "G6", "b", "PENDING"), row("windows", "G6", "c", "MANUAL")])
        self.assertEqual(table["G6"]["windows"]["status"], "PENDING")

    def test_rerun_replaces_the_earlier_line(self):
        p = self.write([row("macos", "C7", "pause", "FAIL"), row("macos", "C7", "pause", "PASS")])
        rows = M.load([p])
        self.assertEqual([r["status"] for r in rows], ["PASS"])

    def test_platform_and_capability_order(self):
        rows = [row("windows", "C2", "a", "PASS"), row("macos", "C1", "a", "PASS"), row("linux", "zz", "a", "SKIP")]
        caps, plats, _ = M.matrix(rows)
        self.assertEqual(plats, ["macos", "linux", "windows"])
        self.assertEqual(caps, ["C1", "C2", "zz"])

    def test_markdown_lists_every_non_pass_item_and_empty_cells(self):
        md = M.markdown([row("linux", "C2", "declared fetch", "PASS"), row("windows", "C3", "adapter", "MANUAL")])
        self.assertIn("| C2 | PASS (PASS 1) | — |", md)
        self.assertIn("| MANUAL | windows | C3 | probe-x | adapter |", md)
        self.assertNotIn("declared fetch", md)

    def test_exit_code_fails_only_on_fail(self):
        self.assertEqual(M.main([self.write([row("linux", "C2", "a", "PENDING")])]), 0)
        self.assertEqual(M.main([self.write([row("linux", "C2", "a", "FAIL")])]), 1)


if __name__ == "__main__":
    unittest.main()
