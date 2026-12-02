"""scripts/make-demo-history.py：各情境的假資料有哪些服務（normal 給截圖基準、three 給 README 截圖）。"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make-demo-history.py"


class MakeDemoHistoryTests(unittest.TestCase):
    def make(self, scenario: str) -> Path:
        folder = Path(tempfile.mkdtemp(prefix="aum-demo-history-"))
        self.addCleanup(shutil.rmtree, folder, True)
        env = {**os.environ, "AUM_RENDER_NOW": "2026-10-21T04:00:00Z", "TZ": "Asia/Taipei"}
        subprocess.run([sys.executable, str(SCRIPT), str(folder), scenario], check=True, env=env,
                       capture_output=True, text=True)
        return folder

    def services(self, folder: Path) -> tuple[set, set, set, set]:
        usage = set(json.loads((folder / "usage.json").read_text())["providers"])
        status = set(json.loads((folder / "service-status.json").read_text())["providers"])
        with sqlite3.connect(folder / "history.sqlite3") as conn:
            tokens = {r[0] for r in conn.execute("SELECT DISTINCT provider FROM daily_tokens")}
            quota = {r[0] for r in conn.execute("SELECT DISTINCT provider FROM quota_samples")}
        return usage, status, tokens, quota

    def test_normal_has_claude_and_codex_only(self):
        for found in self.services(self.make("normal")):
            self.assertEqual(found, {"claude", "codex"})

    def test_three_adds_gemini_everywhere(self):
        folder = self.make("three")
        for found in self.services(folder):
            self.assertEqual(found, {"claude", "codex", "gemini"})
        with sqlite3.connect(folder / "history.sqlite3") as conn:
            keys = {r[0] for r in conn.execute("SELECT key FROM records")}
        self.assertIn("best_day_tokens:gemini", keys)
        self.assertIn("longest_streak_days:gemini", keys)


if __name__ == "__main__":
    unittest.main()
