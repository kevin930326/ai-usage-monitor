"""Token 統計（ADR-0009）的測試：只用這裡編的假紀錄。"""
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager, redirect_stderr
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from usage_collector import history, system, token_stats

TAIPEI = timezone(timedelta(hours=8))

T0 = 1_790_000_000  # 2026-09-21 13:33:20 UTC
HOUR = 3600
DAY = 86400
SESSION = "11111111-2222-4333-8444-555555555555"
OTHER = "66666666-7777-4888-8999-aaaaaaaaaaaa"
ROLLOUT = "abcdefab-cdef-4abc-8def-abcdefabcdef"

# 每一種行都放進去的假內容：不能出現在資料庫、日誌或輸出
SECRETS = ("SECRET-PROMPT-TEXT", "fake.person@example.com", "secret-project-folder", "secret-branch",
           "SECRET-AGENT-MESSAGE", "SECRET-TOOL-OUTPUT", "/Users/fake")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def claude_assistant(msg_id, ts, inp=0, cw=0, cr=0, out=0, model="claude-opus-5-5", sidechain=False,
                     request_id="req_1", compact=False):
    line = {
        "parentUuid": "x", "isSidechain": sidechain, "type": "assistant", "timestamp": iso(ts),
        "cwd": "/Users/fake/secret-project-folder", "gitBranch": "secret-branch", "requestId": request_id,
        "message": {"id": msg_id, "type": "message", "role": "assistant", "model": model,
                    "content": [{"type": "text", "text": "SECRET-PROMPT-TEXT reply"}],
                    "usage": {"input_tokens": inp, "cache_creation_input_tokens": cw,
                              "cache_read_input_tokens": cr, "output_tokens": out, "service_tier": "standard"}},
    }
    if msg_id is None:
        del line["message"]["id"]
    return json.dumps(line, separators=(",", ":") if compact else (", ", ": "))


def claude_user(ts, tool_result=False, meta=False, sidechain=False, compact_summary=False, origin=None,
                turn_origin=None):
    content = ([{"type": "tool_result", "tool_use_id": "t", "content": "SECRET-TOOL-OUTPUT"}]
               if tool_result else "SECRET-PROMPT-TEXT please")
    line = {
        "type": "user", "timestamp": iso(ts), "isMeta": meta, "isSidechain": sidechain,
        "cwd": "/Users/fake/secret-project-folder", "gitBranch": "secret-branch",
        "attachment": {"userEmail": "fake.person@example.com", "gitStatus": "M secret.txt"},
        "message": {"role": "user", "content": content},
    }
    if compact_summary:
        line |= {"isCompactSummary": True, "isVisibleInTranscriptOnly": True}
    if origin is not None:
        line["origin"] = {"kind": origin}
    if turn_origin is not None:
        line["turnOrigin"] = turn_origin
    return json.dumps(line)


def codex_turn(model="gpt-6.1-sol"):
    return json.dumps({"timestamp": iso(T0), "type": "turn_context",
                       "payload": {"model": model, "cwd": "/Users/fake/secret-project-folder",
                                   "workspace_roots": ["/Users/fake"]}})


def codex_usage(inp, cached=0, cw=0, out=0, reasoning=0):
    return {"input_tokens": inp, "cached_input_tokens": cached, "cache_write_input_tokens": cw,
            "output_tokens": out, "reasoning_output_tokens": reasoning, "total_tokens": inp + out}


def codex_record(rid, ts, **usage):
    return json.dumps({"timestamp": iso(ts), "type": "token_usage_record", "ordinal": 1,
                       "payload": {"response_id": rid, "turn_id": "turn", "usage": codex_usage(**usage)}})


def codex_count(ts, **usage):
    info = None if not usage else {"total_token_usage": codex_usage(**usage), "last_token_usage": codex_usage(0)}
    return json.dumps({"timestamp": iso(ts), "type": "event_msg",
                       "payload": {"type": "token_count", "info": info,
                                   "rate_limits": {"primary": {"used_percent": 1}}}})


def codex_task(turn, started, completed, duration_ms=None):
    payload = {"type": "task_complete", "turn_id": turn, "started_at": started, "completed_at": completed,
               "last_agent_message": "SECRET-AGENT-MESSAGE"}
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    return json.dumps({"timestamp": iso(completed), "type": "event_msg", "payload": payload})


def codex_noise():
    return json.dumps({"timestamp": iso(T0), "type": "response_item",
                       "payload": {"type": "message", "content": "SECRET-PROMPT-TEXT"}})


class TokenStatsTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.path = root / "data" / "history.sqlite3"
        self.claude = root / "claude"
        self.codex = root / "codex"
        self.project = self.claude / "projects" / "-Users-fake-secret-project-folder"
        self.project.mkdir(parents=True)
        self.sessions = self.codex / "sessions" / "2026" / "09" / "21"
        self.sessions.mkdir(parents=True)
        self.stderr = io.StringIO()
        # 日期以掃描當下的本機時區計算：固定成台北時間（UTC+8、沒有日光節約）。
        # Windows 沒有 time.tzset，改 patch system.local_datetime；macOS 另外設 TZ，其他用到本機時間的地方也一致
        self._local = mock.patch.object(system, "local_datetime",
                                        lambda ts: datetime.fromtimestamp(ts, TAIPEI).replace(tzinfo=None))
        self._local.start()
        self._tz = os.environ.get("TZ")
        if hasattr(time, "tzset"):
            os.environ["TZ"] = "Asia/Taipei"
            time.tzset()

    def tearDown(self):
        self._local.stop()
        if hasattr(time, "tzset"):
            if self._tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = self._tz
            time.tzset()
        self.dir.cleanup()

    @property
    def dirs(self):
        return {"claude": self.claude, "codex": self.codex}

    def claude_file(self, name=SESSION):
        return self.project / f"{name}.jsonl"

    def codex_file(self, rid=ROLLOUT):
        return self.sessions / f"rollout-2026-09-21T21-33-20-{rid}.jsonl"

    def write(self, path: Path, *lines: str, newline=True, mode="a"):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode) as fh:
            fh.write("\n".join(lines) + ("\n" if newline else ""))

    def scan(self, budget=None, path=None, now=T0 + DAY):
        with redirect_stderr(self.stderr):
            return token_stats.run(path or self.path, self.dirs, now=now, budget=budget)

    def scan_before_seen_window(self):
        """以加入去重時間窗（ADR-0014）之前的行為掃描：不設略過界、不刪去重列（模擬當時的資料庫）。"""
        with mock.patch.object(token_stats, "_advance_seen_window", lambda *a: None):
            self.scan()

    @contextmanager
    def db(self, path=None):
        conn = sqlite3.connect(path or self.path)
        try:
            yield conn
        finally:
            conn.close()

    def totals(self, provider=None, path=None):
        """各欄位的總和（input、cache_write、cache_read、output、reasoning、tasks、seconds）。"""
        where = "WHERE provider = ?" if provider else ""
        with self.db(path) as c:
            row = c.execute(
                "SELECT SUM(input_tokens), SUM(cache_write_tokens), SUM(cache_read_tokens), SUM(output_tokens),"
                f" SUM(reasoning_tokens), SUM(task_count), SUM(task_seconds) FROM daily_tokens {where}",
                (provider,) if provider else ()).fetchone()
        return tuple(v or 0 for v in row)

    def table(self, name, path=None):
        with self.db(path) as c:
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({name})") if r[1] not in ("updated_at", "device_id")]
            return sorted(c.execute(f"SELECT {', '.join(cols)} FROM {name}").fetchall(), key=repr)

    def records(self, path=None):
        with self.db(path) as c:
            return {k: (v, d) for k, v, d in c.execute("SELECT key, value, day FROM records")}

    def fresh(self, *files: tuple[Path, str]) -> Path:
        """把最終的檔案內容放進另一組資料夾一次讀完，回傳那份資料庫（比較「分次讀」與「一次讀完」）。"""
        other = Path(self.dir.name) / f"fresh{len(list(Path(self.dir.name).glob('fresh*')))}"
        for src, kind in files:
            rel = src.relative_to(self.claude if kind == "claude" else self.codex)
            dest = other / kind / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        db = other / "history.sqlite3"
        with redirect_stderr(io.StringIO()):
            token_stats.run(db, {"claude": other / "claude", "codex": other / "codex"}, now=T0 + DAY)
        return db


class SchemaTest(TokenStatsTestCase):
    def test_migrates_v1_to_latest_and_keeps_data(self):
        with mock.patch.object(history, "SCHEMA_VERSION", 1), mock.patch.object(history, "MIGRATIONS", [history._v1]):
            conn = history.connect(self.path)
            conn.execute("INSERT INTO collector_runs (ts, ok) VALUES (?, 1)", (T0,))
            device = history.meta(conn, "device_id")
            conn.close()
        conn = history.connect(self.path)
        self.assertEqual(history.schema_version(conn), 3)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"daily_tokens", "hourly_tokens", "records", "scan_state", "seen_ids", "file_tokens",
                         "seen_tasks", "quota_samples", "collector_runs", "meta", "upload_state", "devices"} <= tables)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM collector_runs").fetchone()[0], 1)
        self.assertEqual(history.meta(conn, "device_id"), device)
        conn.close()

    def test_migrates_v2_to_v3_and_keeps_tokens(self):
        """第二層（schema 3）只加 upload_state 與 devices，既有的 Token 資料不動。"""
        with mock.patch.object(history, "SCHEMA_VERSION", 2), \
                mock.patch.object(history, "MIGRATIONS", [history._v1, history._v2]):
            conn = history.connect(self.path)
            conn.execute("INSERT INTO daily_tokens (device_id, day, provider, model, input_tokens, updated_at)"
                         " VALUES ('d', '2026-10-01', 'claude', 'claude-opus-5-5', 5, 0)")
            conn.close()
        conn = history.connect(self.path)
        self.assertEqual(history.schema_version(conn), 3)
        self.assertEqual(conn.execute("SELECT SUM(input_tokens) FROM daily_tokens").fetchone()[0], 5)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM upload_state").fetchone()[0], 0)
        conn.close()

    def test_upgrade_backfills_cached_records_from_daily_data(self):
        """還沒有 record_days_cached 的檔案（之前的收集器）：以 record_days 加每日資料的 cache_read 算出初始值，只做一次。"""
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("d1", T0 + 10, inp=100, cr=10_000, out=0),
                   claude_user(T0 + DAY), claude_assistant("d2", T0 + DAY + 5, inp=300, cr=5, out=0))
        self.write(self.codex_file(), codex_record("r1", T0, inp=50, cached=20, out=0))
        self.scan()
        expected = self.records()
        days = self.table("record_days_cached")
        self.simulate_before_cached_records()
        history.connect(self.path).close()
        self.assertEqual(self.table("record_days_cached"), days)
        self.assertEqual(self.records(), expected)
        self.assertEqual(self.records()["best_day_tokens_cached"], (10_150, "2026-09-21"))
        self.assertEqual(self.records()["total_tokens_cached:codex"], (50, None))
        # 已經有這張表：之後連線不再重算（不會重複加上 cache_read）
        history.connect(self.path).close()
        self.assertEqual(self.records(), expected)

    def simulate_before_cached_records(self):
        """模擬升級前的檔案：拿掉含快取的表與紀錄"""
        with self.db() as c:
            c.execute("DROP TABLE record_days_cached")
            c.execute("DELETE FROM records WHERE key LIKE '%_cached%'")
            c.commit()

    def test_upgrade_counts_cache_reads_of_expired_days(self):
        """每日資料已超過保留期間：初始值仍包含那些日子的快取讀取（來自 seen_ids／file_tokens），與沒有升級過的一樣。"""
        self.write(self.claude_file(), claude_user(T0 - 400 * DAY),
                   claude_assistant("old", T0 - 400 * DAY + 5, inp=100, cr=900, out=0),
                   claude_assistant("new", T0, inp=50, cr=50, out=0))
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 400 * DAY, inp=1000, cached=600, out=0))
        self.scan_before_seen_window()
        expected = self.records()
        self.assertEqual(expected["total_tokens_cached"][0], 1000 + 100 + 1000)
        self.simulate_before_cached_records()
        history.connect(self.path).close()
        self.assertEqual(self.records(), expected)

    def test_upgrade_then_rewriting_an_expired_codex_file_stays_consistent(self):
        """升級後改寫只剩扣除帳本（file_tokens）的舊 Codex 檔：先扣再加不會誤扣其他日子（審查 C-01）。"""
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 400 * DAY, inp=1000, cached=900, out=0))
        self.write(self.claude_file(), claude_assistant("new", T0, inp=50, cr=50, out=0))
        self.scan_before_seen_window()
        self.simulate_before_cached_records()
        history.connect(self.path).close()
        self.assertEqual(self.records()["total_tokens_cached"][0], 1000 + 100)
        # 同樣的數量改寫（mtime 變了、內容較短 → 重算）
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 400 * DAY, inp=1000, cached=900, out=0), mode="w")
        os.utime(self.codex_file(), (T0 + DAY, T0 + DAY))
        self.scan()
        self.scan()
        records = self.records()
        self.assertEqual(records["total_tokens_cached"][0], 1100)
        self.assertEqual(records["total_tokens_cached:codex"][0], 1000)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT SUM(tokens) FROM record_days_cached").fetchone()[0], 1100)

    def test_upgrade_skips_claude_days_cleared_from_history(self):
        """「清除歷史」（不重新掃描）後 record_days 已空、seen_ids 還在：那些日子的快取讀取不算進初始值。"""
        self.write(self.claude_file(), claude_assistant("old", T0, inp=100, cr=900, out=0))
        self.scan()
        with self.db() as c:
            for table in ("daily_tokens", "hourly_tokens", "records", "record_days", "record_days_cached"):
                c.execute(f"DELETE FROM {table}")
            c.commit()
        self.write(self.claude_file(), claude_assistant("new", T0 + DAY, inp=10, cr=20, out=0))
        self.scan()
        self.simulate_before_cached_records()
        history.connect(self.path).close()
        self.assertEqual(self.records()["total_tokens_cached"][0], 30)

    def test_failed_v2_migration_keeps_v1(self):
        with mock.patch.object(history, "SCHEMA_VERSION", 1), mock.patch.object(history, "MIGRATIONS", [history._v1]):
            history.connect(self.path).close()

        def broken(conn):
            history._v2(conn)
            raise RuntimeError("boom")
        with mock.patch.object(history, "MIGRATIONS", [history._v1, broken]), self.assertRaises(RuntimeError):
            history.connect(self.path)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "1")
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertNotIn("daily_tokens", tables)


class EnumerationTest(TokenStatsTestCase):
    def test_only_listed_files(self):
        allowed = {
            self.claude_file(): f"claude:{SESSION}",
            self.project / f"{OTHER}.orphaned-1700000000.jsonl": f"claude:{OTHER}.orphaned-1700000000",
            self.project / f"{SESSION}.superseded-abc_123.jsonl": f"claude:{SESSION}.superseded-abc_123",
            self.project / SESSION / "subagents" / "agent-a1b2c3.jsonl": "claude:agent-a1b2c3",
            self.codex_file(): f"codex:{ROLLOUT}",
            self.codex / "archived_sessions" / f"rollout-2026-01-01T00-00-00-{OTHER}.jsonl": f"codex:{OTHER}",
            # Codex 壓縮過的舊紀錄（ADR-0009 第 3 節）
            self.sessions / f"rollout-2026-09-21T00-00-00-{SESSION}.jsonl.zst": f"codex:{SESSION}",
        }
        for p in allowed:
            self.write(p, "{}")
        outside = Path(self.dir.name) / "outside"
        outside.mkdir()
        (outside / f"{OTHER}.jsonl").write_text("{}\n")
        not_allowed = [
            self.project / SESSION / "tool-results" / "x.jsonl",
            self.project / SESSION / "other" / "y.jsonl",
            self.project / "notes.txt",
            self.claude / "history.jsonl",
            self.claude / ".credentials.json",
            self.claude / "settings.json",
            self.claude / "projects" / "top-level.jsonl",
            self.codex / "auth.json",
            self.codex / "history.jsonl",
            self.codex / "state.sqlite",
            self.codex / "sessions" / "2026" / "09" / f"rollout-x-{OTHER}.jsonl",
            self.codex / "sessions" / "abcd" / "09" / "21" / f"rollout-x-{OTHER}.jsonl",
            self.sessions / f"other-{OTHER}.jsonl",
            # 檔名不是固定格式（可能含專案或帳號名稱）：不列舉、不寫進資料庫
            self.project / "customer-secret-project.jsonl",
            self.project / f"{SESSION}.secret-project.jsonl",
            self.project / f"{SESSION}.orphaned-secret project.jsonl",
            self.project / SESSION / "subagents" / "agent-secret-project.jsonl",
            self.project / SESSION / "subagents" / "helper.jsonl",
            self.sessions / "rollout-customer-secret-project.jsonl",
            self.codex / "archived_sessions" / "rollout-2026-01-01.jsonl",
            self.codex / "archived_sessions" / "sub" / f"rollout-x-{OTHER}.jsonl",
            self.codex / "archived_sessions" / f"rollout-x-{ROLLOUT.replace('a', 'b')}.jsonl.gz",
            self.codex / "archived_sessions" / f"rollout-x-{ROLLOUT.replace('a', 'c')}.zst",
            self.project / f"{OTHER}.jsonl.zst",  # Claude 沒有壓縮的紀錄
        ]
        for p in not_allowed:
            self.write(p, "{}")
        # 符號連結：檔案與資料夾都不跟隨
        os.symlink(outside / f"{OTHER}.jsonl", self.project / "linked.jsonl")
        os.symlink(outside, self.claude / "projects" / "linked-project")
        os.symlink(outside, self.project / SESSION / "linked-sub")
        os.symlink(outside, self.codex / "sessions" / "2026" / "10")
        with mock.patch.object(token_stats, "zstd_backend", lambda: "stdlib"):
            files = token_stats.list_files(self.dirs)
        self.assertEqual({f.key for f in files}, set(allowed.values()))
        self.assertEqual({f.path for f in files}, {str(p) for p in allowed})

    def test_log_dirs_config_then_env_then_default(self):
        config = Path(self.dir.name) / "config.json"
        config.write_text(json.dumps({"claude_config_dir": "/c1", "codex_home": ["bad"]}))
        dirs = token_stats.log_dirs(config, {"CLAUDE_CONFIG_DIR": "/c2", "CODEX_HOME": "/x2"})
        self.assertEqual(dirs, {"claude": Path("/c1"), "codex": Path("/x2")})
        dirs = token_stats.log_dirs(Path(self.dir.name) / "missing.json", {})
        self.assertEqual(dirs, {"claude": Path.home() / ".claude", "codex": Path.home() / ".codex"})

    def test_missing_dirs_finish_first_scan(self):
        shutil.rmtree(self.claude)
        shutil.rmtree(self.codex)
        result = self.scan()
        self.assertTrue(result.done)
        with self.db() as c:
            meta = dict(c.execute("SELECT key, value FROM meta"))
        self.assertEqual((meta["first_scan_done"], meta["first_scan_progress"]), ("1", "100"))


class PrivacyTest(TokenStatsTestCase):
    def test_no_content_paths_or_names_leak(self):
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("msg_1", T0 + 5, inp=10, out=5),
                   claude_user(T0 + 6, tool_result=True), claude_user(T0 + 7, meta=True),
                   '{"type": "user", "broken SECRET-PROMPT-TEXT')
        self.write(self.codex_file(), codex_turn(), codex_noise(), codex_record("resp_1", T0, inp=10, out=2),
                   codex_count(T0, inp=10, out=2), codex_task("turn_1", T0, T0 + 9, 9000))
        with mock.patch.object(token_stats, "_count_task", side_effect=ValueError("SECRET-PROMPT-TEXT /Users/fake")):
            self.scan()
        self.scan()
        with self.db() as c:
            dump = "\n".join(c.iterdump())
        output = self.stderr.getvalue()
        for secret in SECRETS:
            self.assertNotIn(secret, dump, secret)
            self.assertNotIn(secret, output, secret)
        self.assertNotIn(self.dir.name, dump + output)
        self.assertNotIn("rollout-", dump + output)
        self.assertIn("ValueError", output)  # 只記錄例外類別與檔案序號
        self.assertRegex(output, r"略過第 \d+ 個紀錄檔（ValueError）")

    def test_source_does_not_read_other_fields_or_files(self):
        source = Path(token_stats.__file__).read_text()
        for needle in ("cwd", "gitBranch", "last_agent_message", "userEmail", "gitStatus", "workspace_roots",
                       "lastPrompt", "customTitle", "auth.json", ".credentials", "stats-cache", "history.jsonl",
                       "rate_limits\"", "response_item", "\"text\""):
            self.assertNotIn(needle, source, needle)


class ClaudeTest(TokenStatsTestCase):
    def test_streaming_dedupe_keeps_last_usage(self):
        # 同一則回應寫成三行（每個內容區塊一行），usage 逐步變大
        self.write(self.claude_file(),
                   claude_assistant("msg_1", T0, inp=10, cw=100, cr=1000, out=1),
                   claude_assistant("msg_1", T0, inp=10, cw=100, cr=1000, out=7),
                   claude_assistant("msg_1", T0, inp=10, cw=100, cr=1000, out=30, compact=True))
        self.scan()
        self.assertEqual(self.totals("claude")[:5], (10, 100, 1000, 30, 0))
        self.assertEqual(self.records()["total_tokens"][0], 140)  # input + cache_write + output

    def test_streaming_split_across_scans_matches_one_pass(self):
        self.write(self.claude_file(), claude_user(T0), claude_assistant("msg_1", T0 + 1, inp=10, out=1))
        self.scan()
        self.write(self.claude_file(), claude_assistant("msg_1", T0 + 2, inp=10, cw=5, out=20),
                   claude_assistant("msg_2", T0 + 3, inp=3, out=4))
        self.scan()
        self.scan()  # 重掃不增加
        fresh = self.fresh((self.claude_file(), "claude"))
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))
        self.assertEqual(self.records(), self.records(fresh))
        self.assertEqual(self.totals("claude")[:4], (13, 5, 0, 24))

    def test_resume_copies_and_cross_file_duplicates(self):
        lines = [claude_user(T0), claude_assistant("msg_1", T0 + 60, inp=10, out=5),
                 claude_assistant("msg_2", T0 + 120, inp=1, out=1)]
        self.write(self.claude_file(), *lines)
        self.scan()
        before = self.table("daily_tokens")
        # --resume 與舊副本：相同的訊息出現在別的檔案（含較早、較小的串流行）
        self.write(self.claude_file(OTHER), claude_assistant("msg_1", T0 + 60, inp=10, out=2), *lines,
                   claude_user(T0 + DAY), claude_assistant("msg_3", T0 + DAY + 30, inp=2, out=2))
        self.write(self.project / f"{SESSION}.orphaned-1.jsonl", *lines)
        self.scan()
        after = self.totals("claude")
        self.assertEqual(after[:4], (13, 0, 0, 8))
        self.assertEqual(after[5], 2)  # 兩個任務（副本中的同一任務不重算）
        self.assertNotEqual(before, self.table("daily_tokens"))

    def test_requestid_fallback_and_lines_without_id(self):
        self.write(self.claude_file(),
                   claude_assistant(None, T0, inp=5, out=5, request_id="req_9"),
                   claude_assistant(None, T0, inp=5, out=6, request_id="req_9"),
                   json.dumps({"type": "assistant", "timestamp": iso(T0),
                               "message": {"usage": {"input_tokens": 99}}}))
        self.scan()
        self.assertEqual(self.totals("claude")[:4], (5, 0, 0, 6))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'token_bad_lines'").fetchone()[0], "1")

    def test_task_time(self):
        self.write(self.claude_file(),
                   claude_user(T0),
                   claude_assistant("a1", T0 + 60, out=1),
                   claude_user(T0 + 70, tool_result=True),  # 工具結果不算新的提示
                   claude_user(T0 + 71, meta=True),
                   claude_assistant("a2", T0 + 120, out=1),
                   claude_assistant("s1", T0 + 500, out=1, sidechain=True),  # 子代理只算 Token
                   claude_user(T0 + 1000),
                   claude_assistant("a3", T0 + 1030, out=1))
        self.scan()
        totals = self.totals("claude")
        self.assertEqual((totals[5], totals[6]), (2, 150))
        self.assertEqual(self.records()["longest_task_seconds"][0], 120)

    def test_compaction_and_automatic_messages_do_not_split_a_task(self):
        # 實際紀錄（2026-11）：自動壓縮後的摘要、背景工作完成通知、其他工作階段的事件都寫成 type == "user" 的行，
        # 以前被當成新的真人提示，一個 5 小時的任務被切成好幾段；壓縮摘要的時間戳還可能是好幾小時前的
        m = 60
        self.write(self.claude_file(),
                   claude_user(T0, origin="human", turn_origin="human"),
                   claude_assistant("a1", T0 + 10 * m, out=1),
                   claude_user(T0 + 30 * m, compact_summary=True, turn_origin="human"),
                   claude_assistant("a2", T0 + 50 * m, out=1),
                   claude_user(T0 + 80 * m, origin="task-notification", turn_origin="task_notification"),
                   claude_assistant("a3", T0 + 100 * m, out=1),
                   claude_user(T0 + 110 * m, turn_origin="sdk"),  # 沒有 origin：看 turnOrigin
                   claude_assistant("a4", T0 + 150 * m, out=1),
                   # 時間戳比任務開始還早好幾個小時的摘要：不能當成任務的開始
                   claude_user(T0 - 5 * HOUR, compact_summary=True, turn_origin="human"),
                   claude_assistant("a5", T0 + 160 * m, out=1),
                   claude_user(T0 + 170 * m, origin="human", turn_origin="human"),
                   claude_assistant("b1", T0 + 170 * m + 30, out=1))
        self.scan()
        totals = self.totals("claude")
        self.assertEqual((totals[5], totals[6]), (2, 160 * m + 30))
        self.assertEqual(self.records()["longest_task_seconds"][0], 160 * m)

    def test_older_logs_without_origin_still_split_on_user_lines(self):
        # 舊版 Claude Code 沒有 origin／turnOrigin：照舊以 type == "user"（非工具結果、非 isMeta）切
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("a1", T0 + 60, out=1),
                   claude_user(T0 + 100), claude_assistant("a2", T0 + 130, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (2, 90))

    def test_task_split_across_scans_and_idle_gaps(self):
        self.write(self.claude_file(), claude_user(T0), claude_assistant("a1", T0 + 60, out=1))
        self.scan()
        self.write(self.claude_file(), claude_assistant("a2", T0 + 200, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (1, 200))
        # 10 小時、每 50 分鐘有回覆：沒有上限，全部算
        start = T0 + 300
        self.write(self.claude_file(), claude_user(start),
                   *[claude_assistant(f"b{k}", start + k * 3000, out=1) for k in range(1, 13)])
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (2, 200 + 10 * HOUR))
        # 超過 1 小時的空檔整段不算（跨次掃描也記得）；剛好 1 小時的照算
        last = start + 10 * HOUR
        self.write(self.claude_file(), claude_assistant("c1", last + 3 * HOUR, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (2, 200 + 10 * HOUR))
        self.write(self.claude_file(), claude_assistant("c2", last + 4 * HOUR, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (2, 200 + 11 * HOUR))
        self.assertEqual(self.records()["longest_task_seconds"][0], 11 * HOUR)

    def test_gap_before_the_first_reply_is_idle_too(self):
        # 使用者的定義（2026-11-26）：從提示起，中間任何超過 1 小時沒有動靜的空檔都不算；剛好 1 小時照算
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("a1", T0 + 2 * HOUR, out=1),
                   claude_assistant("a2", T0 + 2 * HOUR + 600, out=1),
                   claude_user(T0 + 3 * HOUR), claude_assistant("b1", T0 + 4 * HOUR, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (2, 600 + HOUR))

    def old_rules_state(self, model="claude-opus-5-5"):
        """舊版（6 小時上限、壓縮摘要會切開任務）記下的樣子：a1 被切成 a1（600 秒）與 a2（假的 6 小時）兩段；
        另有一個紀錄檔已被刪除的任務 x1，與略過界以前的舊日子。回傳以新規則一次讀完的每日／每小時表。"""
        self.write(self.claude_file(),
                   claude_user(T0, origin="human"), claude_assistant("a1", T0 + 600, inp=3, out=1),
                   claude_user(T0 - 8 * HOUR, compact_summary=True), claude_assistant("a2", T0 + 1000, out=2))
        self.write(self.codex_file(), codex_turn(), codex_task("t1", T0, T0 + 2000, duration_ms=2_000_000))
        self.scan()
        expected = (self.table("daily_tokens"), self.table("hourly_tokens"))
        with self.db() as c:
            device = c.execute("SELECT value FROM meta WHERE key = 'device_id'").fetchone()[0]
            self.assertLess("2026-01-01", c.execute("SELECT value FROM meta WHERE key = 'seen_cutoff_day'").fetchone()[0])
            day, hour = c.execute("SELECT day, hour FROM seen_tasks WHERE id = 'a1'").fetchone()
            c.execute("UPDATE seen_tasks SET seconds = 600 WHERE id = 'a1'")
            c.execute("INSERT INTO seen_tasks (provider, id, day, hour, model, seconds) VALUES ('claude', 'a2', ?, ?, ?, 21600)",
                      (day, hour, model))
            for table in ("daily_tokens", "hourly_tokens"):
                c.execute(f"UPDATE {table} SET task_count = 2, task_seconds = 22200, longest_task_seconds = 21600"
                          " WHERE provider = 'claude'")
            # 紀錄檔已被 Claude Code 刪除的任務（略過界以後）：重讀不到，要原樣保留
            c.execute("INSERT INTO seen_tasks (provider, id, day, hour, model, seconds)"
                      " VALUES ('claude', 'x1', '2026-09-20', 9, ?, 900)", (model,))
            for table, extra in (("daily_tokens", ""), ("hourly_tokens", "9")):
                cols = "device_id, day, " + ("hour, " if extra else "") + "provider, model, output_tokens, task_count," \
                       " task_seconds, longest_task_seconds, updated_at"
                vals = "?, '2026-09-20', " + ("9, " if extra else "") + "'claude', ?, 5, 1, 900, 900, 0"
                c.execute(f"INSERT INTO {table} ({cols}) VALUES ({vals})", (device, model))
            # 略過界以前的日子：紀錄檔已不在，保留原本的數字
            c.execute("INSERT INTO daily_tokens (device_id, day, provider, model, task_count, task_seconds,"
                      " longest_task_seconds, updated_at) VALUES (?, '2026-01-01', 'claude', 'other', 1, 1500, 1500, 0)",
                      (device,))
            c.executemany("INSERT OR REPLACE INTO records (key, value, day) VALUES (?, 21600, ?)",
                          [("longest_task_seconds", day), ("longest_task_seconds:claude", day)])
            c.execute("DELETE FROM meta WHERE key = 'task_rules'")
            c.commit()
        return expected

    def without_extra_days(self, rows):
        return [r for r in rows if r[0] not in ("2026-01-01", "2026-09-20")]

    def test_tasks_recounted_once_with_new_rules(self):
        expected = self.old_rules_state()
        tokens = self.totals("claude")[:5]
        self.scan()
        self.assertEqual((self.without_extra_days(self.table("daily_tokens")),
                          self.without_extra_days(self.table("hourly_tokens"))), expected)
        self.assertEqual(self.totals("claude")[:5], tokens)  # Token 不變
        self.assertEqual(self.totals("claude")[5:], (3, 1000 + 900 + 1500))
        records = self.records()
        self.assertEqual(records["longest_task_seconds:claude"], (1500, "2026-01-01"))
        self.assertEqual(records["longest_task_seconds"], (2000, "2026-09-21"))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'task_rules'").fetchone()[0],
                             token_stats.TASK_RULES)
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.assertEqual(c.execute("SELECT id, seconds FROM seen_tasks WHERE provider = 'claude' ORDER BY id").fetchall(),
                             [("a1", 1000), ("x1", 900)])
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertFalse(tables & {"task_recount", "task_recount_seen"})
        # 只重算一次：之後照常累加
        self.write(self.claude_file(), claude_assistant("a3", T0 + 1100, out=1))
        self.scan()
        self.assertEqual(self.totals("claude")[5:], (3, 1100 + 900 + 1500))

    def test_recount_adds_rows_for_tasks_that_move_to_another_hour_or_day(self):
        # 第 2 輪審查 C-01：新規則把任務歸到提示那天、那個小時；那裡沒有 Token（提示在午夜前、回覆在午夜後）時要新增只有任務的列
        prompt = T0 + HOUR + 37 * 60  # 台北 23:50:20
        self.write(self.claude_file(), claude_user(prompt, origin="human"),
                   claude_assistant("a1", prompt + 1200, out=1), claude_assistant("a2", prompt + 2400, out=1))
        self.scan()
        expected = (self.table("daily_tokens"), self.table("hourly_tokens"))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT day, hour FROM seen_tasks WHERE id = 'a1'").fetchone(), ("2026-09-21", 23))
            # 舊版的樣子：任務記在回覆那天、那個小時，提示那天沒有列
            c.execute("DELETE FROM daily_tokens WHERE day = '2026-09-21'")
            c.execute("DELETE FROM hourly_tokens WHERE day = '2026-09-21'")
            c.execute("UPDATE seen_tasks SET day = '2026-09-22', hour = 0, seconds = 1200 WHERE id = 'a1'")
            for table in ("daily_tokens", "hourly_tokens"):
                c.execute(f"UPDATE {table} SET task_count = 1, task_seconds = 1200, longest_task_seconds = 1200")
            c.execute("DELETE FROM meta WHERE key = 'task_rules'")
            c.commit()
        self.scan()
        self.assertEqual((self.table("daily_tokens"), self.table("hourly_tokens")), expected)
        self.scan()
        self.assertEqual((self.table("daily_tokens"), self.table("hourly_tokens")), expected)

    def test_clear_and_rescan_during_recount_cancels_it(self):
        # 第 2 輪審查 C-02：重算還沒讀完時 App「清除並重新掃描」：重新掃描以新規則從頭算，
        # 不能再以舊的範圍略過略過界以前、紀錄檔還在的任務
        self.old_rules_state()
        self.write(self.claude_file(f"{SESSION[:-1]}9"), claude_user(T0 - 100 * DAY, origin="human"),
                   claude_assistant("old1", T0 - 100 * DAY + 700, out=1))
        self.scan(budget=token_stats.Budget(bytes_left=300))
        with self.db() as c:
            self.assertIsNotNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            # 與 HistoryStore.clear(rescan: true) 相同的刪除
            for table in ("daily_tokens", "hourly_tokens", "records", "record_days", "record_days_cached",
                          "scan_state", "seen_ids", "seen_tasks", "file_tokens"):
                c.execute(f"DELETE FROM {table}")
            c.execute("DELETE FROM meta WHERE key IN ('first_scan_progress', 'first_scan_done', 'token_bad_lines',"
                      " 'token_long_lines', 'token_days_from', 'seen_cutoff_day')")
            c.commit()
        for _ in range(50):
            if self.scan().done:
                break
        files = [(p, "claude") for p in self.project.glob("*.jsonl")] + [(p, "codex") for p in self.sessions.glob("*.jsonl")]
        fresh = self.fresh(*files)
        for table in ("daily_tokens", "hourly_tokens", "seen_tasks"):
            self.assertEqual(self.table(table), self.table(table, fresh), table)
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'task_rules'").fetchone()[0],
                             token_stats.TASK_RULES)
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertFalse(tables & {"task_recount", "task_recount_seen"})

    def test_recount_swap_is_fast_with_many_tasks(self):
        # 第 2 輪審查 C-03：換上時的最長任務不能逐列查 seen_tasks（2 萬個任務、90 天 × 3 個模型的每小時列，
        # 逐列子查詢約 8 秒；彙總後不到 0.1 秒）。門檻放寬，避免忙碌的機器誤判
        self.scan()
        days = [(date(2026, 9, 1) + timedelta(days=i)).isoformat() for i in range(90)]
        models = ("claude-a", "claude-b", "claude-c")
        with self.db() as c:
            device = c.execute("SELECT value FROM meta WHERE key = 'device_id'").fetchone()[0]
            c.executemany("INSERT INTO hourly_tokens (device_id, day, hour, provider, model, updated_at)"
                          " VALUES (?, ?, ?, 'claude', ?, 0)",
                          [(device, d, h, m) for d in days for h in range(24) for m in models])
            c.executemany("INSERT INTO daily_tokens (device_id, day, provider, model, updated_at) VALUES (?, ?, 'claude', ?, 0)",
                          [(device, d, m) for d in days for m in models])
            tasks = [(f"t{i}", days[i % 90], i % 24, models[i % 3], 1 + i % 5000) for i in range(20_000)]
            c.executemany("INSERT INTO seen_tasks (provider, id, day, hour, model, seconds) VALUES ('claude', ?, ?, ?, ?, ?)",
                          tasks)
            c.execute("CREATE TABLE task_recount (id TEXT PRIMARY KEY, day TEXT NOT NULL, hour INTEGER NOT NULL,"
                      " model TEXT NOT NULL, seconds INTEGER NOT NULL)")
            c.execute("CREATE TABLE task_recount_seen (id TEXT PRIMARY KEY)")
            c.executemany("INSERT INTO task_recount (id, day, hour, model, seconds) VALUES (?, ?, ?, ?, ?)", tasks)
            c.executemany("INSERT INTO task_recount_seen (id) VALUES (?)", [(t[0],) for t in tasks])
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_recount_from', '')")
            c.commit()
        conn = history.connect(self.path)
        try:
            started = time.monotonic()
            with history._transaction(conn):
                token_stats._finish_recount(conn, T0, ("", ""))
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            conn.close()
        with self.db() as c:
            # 舊任務與重算結果相同：次數不變，最長任務每一列都重算了
            self.assertEqual(c.execute("SELECT MAX(longest_task_seconds), COUNT(*), SUM(task_count) FROM daily_tokens"
                                       " WHERE provider = 'claude' AND longest_task_seconds > 0").fetchone(), (5000, 90, 0))

    def test_recount_keeps_older_personal_record(self):
        # 審查 C-02：最長任務的個人紀錄早於略過界（每日資料已超過保留期間刪除）時保留
        self.old_rules_state()
        with self.db() as c:
            c.executemany("INSERT OR REPLACE INTO records (key, value, day) VALUES (?, 20000, '2024-03-01')",
                          [("longest_task_seconds",), ("longest_task_seconds:claude",)])
            c.commit()
        self.scan()
        records = self.records()
        self.assertEqual(records["longest_task_seconds:claude"], (20000, "2024-03-01"))
        self.assertEqual(records["longest_task_seconds"], (20000, "2024-03-01"))

    def clear_history(self, now=T0 + DAY):
        """與 HistoryStore.clear(rescan: false) 相同：刪掉歷史與個人紀錄、保留去重表，今天以前的日子不再算回來"""
        with self.db() as c:
            for table in ("daily_tokens", "hourly_tokens", "records", "record_days", "record_days_cached"):
                c.execute(f"DELETE FROM {table}")
            c.execute("UPDATE file_tokens SET input_tokens = 0, cache_write_tokens = 0, cache_read_tokens = 0,"
                      " output_tokens = 0, reasoning_tokens = 0")
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('token_days_from', ?)",
                      (token_stats.history.local_day(now),))
            c.commit()

    def assert_cleared_records_stay_cleared(self, between):
        self.old_rules_state()
        if between:
            self.assertFalse(self.scan(budget=token_stats.Budget(bytes_left=300)).done)
        self.clear_history()
        for _ in range(50):
            if self.scan().done:
                break
        self.scan()
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
        self.assertEqual({k: v for k, v in self.records().items() if k.startswith("longest_task")}, {})
        self.assertEqual(self.table("daily_tokens"), [])
        self.assertEqual(self.table("hourly_tokens"), [])

    def test_recount_does_not_bring_back_records_cleared_before_it(self):
        # 第 3 輪審查 C-02：「清除歷史」（不重新掃描）後，重算不能從保留的去重表把清掉的最長任務紀錄算回來
        self.assert_cleared_records_stay_cleared(between=False)

    def test_recount_does_not_bring_back_records_cleared_during_it(self):
        # 第 3 輪審查 C-02：清除發生在兩輪重算之間也一樣
        self.assert_cleared_records_stay_cleared(between=True)

    @contextmanager
    def unopenable(self, path):
        """這個紀錄檔打不開（權限、暫時被鎖住）；其他檔案照常"""
        real = os.open

        def fake(file, *args, **kwargs):
            if os.fspath(file) == os.fspath(path):
                raise PermissionError(13, "Permission denied")
            return real(file, *args, **kwargs)
        with mock.patch.object(token_stats.os, "open", fake):
            yield

    def test_recount_waits_for_a_file_that_could_not_be_opened(self):
        # 第 3 輪審查 C-01：重算中某個紀錄檔這一輪打不開，不能就此換上（它的舊任務會永久留著舊規則的時間）；
        # 下一輪讀得到時再換上，結果與一次讀完相同
        expected = self.old_rules_state()
        before = (self.table("daily_tokens"), self.table("hourly_tokens"))
        with self.unopenable(self.claude_file()):
            self.assertTrue(self.scan().done)
        self.assertEqual((self.table("daily_tokens"), self.table("hourly_tokens")), before)
        with self.db() as c:
            self.assertIsNotNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_rules'").fetchone())
        self.scan(now=T0 + DAY + 600)
        self.assertEqual((self.without_extra_days(self.table("daily_tokens")),
                          self.without_extra_days(self.table("hourly_tokens"))), expected)
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.assertIsNone(c.execute("SELECT 1 FROM seen_tasks WHERE id = 'a2'").fetchone())

    def test_recount_stops_waiting_for_a_file_that_stays_unopenable(self):
        # 一直打不開（例如權限被改掉）時不會永遠等：等滿 TASK_RECOUNT_WAIT_SECONDS 就換上，
        # 那個檔案的舊任務和已刪除的紀錄檔一樣原樣保留
        self.old_rules_state()
        with self.unopenable(self.claude_file()):
            self.scan()
            self.scan(now=T0 + DAY + token_stats.TASK_RECOUNT_WAIT_SECONDS - 1)
            with self.db() as c:
                self.assertIsNotNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.scan(now=T0 + DAY + token_stats.TASK_RECOUNT_WAIT_SECONDS)
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone())
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'task_recount_waiting'").fetchone())
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'task_rules'").fetchone()[0],
                             token_stats.TASK_RULES)
            self.assertEqual(c.execute("SELECT seconds FROM seen_tasks WHERE id = 'a2'").fetchone()[0], 21600)

    def test_recount_in_small_batches_changes_nothing_until_done(self):
        # 審查 C-04：分好幾輪讀完；期間顯示的數字不變、略過界不前進，讀完後與一次重算相同
        expected = self.old_rules_state()
        before = (self.table("daily_tokens"), self.table("hourly_tokens"))
        with self.db() as c:
            cutoff = c.execute("SELECT value FROM meta WHERE key = 'seen_cutoff_day'").fetchone()[0]
        for i in range(1, 200):
            result = self.scan(budget=token_stats.Budget(bytes_left=300), now=T0 + DAY + i * DAY)
            if result.done:
                break
            self.assertEqual((self.table("daily_tokens"), self.table("hourly_tokens")), before)
            with self.db() as c:
                self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'seen_cutoff_day'").fetchone()[0], cutoff)
                self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'task_recount_from'").fetchone()[0], cutoff)
        self.assertGreater(i, 2)
        self.assertEqual((self.without_extra_days(self.table("daily_tokens")),
                          self.without_extra_days(self.table("hourly_tokens"))), expected)
        self.assertEqual(self.totals("claude")[5:], (3, 1000 + 900 + 1500))

    # 子代理與任務（使用者 2026-12-20 決定）：子代理的活動也算動靜；子代理還在跑時送出的真人訊息不開始新任務

    def agent_file(self, name="1"):
        return self.project / SESSION / "subagents" / f"agent-{name}.jsonl"

    def tasks(self, path=None):
        with self.db(path) as c:
            return dict(c.execute("SELECT id, seconds FROM seen_tasks WHERE provider = 'claude'").fetchall())

    def background_session(self, agent_from=T0 + 120, agent_to=T0 + 3 * HOUR):
        """真人訊息 T0 → 回覆 a1；子代理每 30 分鐘回覆一次（agent_from 到 agent_to）；
        T0 + 1 小時你插話 → 回覆 a2；子代理跑完後主對話回覆 a3（T0 + 3 小時 + 60 秒）。"""
        self.write(self.claude_file(),
                   claude_user(T0, origin="human"), claude_assistant("a1", T0 + 60, out=1),
                   claude_user(T0 + HOUR, origin="human"), claude_assistant("a2", T0 + HOUR + 20, out=1),
                   claude_assistant("a3", T0 + 3 * HOUR + 60, out=1))
        times = range(agent_from, agent_to + 1, 30 * 60)
        self.write(self.agent_file(), claude_user(agent_from - 10, sidechain=True),
                   *(claude_assistant(f"s{i}", t, out=1, sidechain=True) for i, t in enumerate(times)))

    def test_prompt_while_subagent_runs_does_not_split_the_task(self):
        # 子代理在 T0 + 1 小時之前就在跑、之後還在跑：那則訊息是插話，整段是一個任務；子代理在跑的 2 小時也不算空檔
        self.background_session()
        self.scan()
        self.assertEqual(self.tasks(), {"a1": 3 * HOUR + 60})
        self.assertEqual(self.totals("claude")[5:], (1, 3 * HOUR + 60))
        self.assertEqual(self.records()["longest_task_seconds:claude"][0], 3 * HOUR + 60)

    def test_subagents_handing_over_at_the_prompt_do_not_merge(self):
        # 第 3 輪審查 C-01：一個子代理剛好在訊息那一秒停、另一個剛好在那一秒開始：沒有一個子代理跨過訊息，
        # 照常開始新任務（兩段時段相接不算「之前就在跑、之後還在跑」）
        self.background_session(agent_to=T0 + 120)
        self.write(self.agent_file(), claude_user(T0 + 110, sidechain=True),
                   claude_assistant("s0", T0 + 120, out=1, sidechain=True),
                   claude_assistant("s1", T0 + HOUR, out=1, sidechain=True))
        self.write(self.agent_file("2"), claude_user(T0 + HOUR - 5, sidechain=True),
                   claude_assistant("t0", T0 + HOUR, out=1, sidechain=True),
                   claude_assistant("t1", T0 + 2 * HOUR, out=1, sidechain=True))
        self.scan()
        self.assertEqual(set(self.tasks()), {"a1", "a2"})

    def test_prompt_after_subagents_finished_starts_a_new_task(self):
        # 子代理在訊息之前就停了（最後一次回覆 T0 + 30 分鐘 + 120 秒）：照常開始新任務；
        # a2 → a3 之間 2 小時完全沒有動靜，照舊扣掉
        self.background_session(agent_to=T0 + 1800 + 120)
        self.scan()
        self.assertEqual(self.tasks(), {"a1": 60, "a2": 3 * HOUR + 60 - HOUR - (2 * HOUR + 40)})
        self.assertEqual(self.totals("claude")[5], 2)

    def test_subagent_started_by_the_new_prompt_does_not_merge(self):
        # 子代理是那則訊息之後才開始的（它開的）：不是插話，照常開始新任務；但它在跑的時間不算空檔
        self.background_session(agent_from=T0 + HOUR + 30)
        self.scan()
        self.assertEqual(self.tasks(), {"a1": 60, "a2": 3 * HOUR + 60 - HOUR})

    def test_subagent_read_after_the_main_log_merges_later(self):
        # 子代理檔晚一輪才讀到（或還沒寫出來）：先照兩個任務算，讀到後併成一個，每日／每小時與一次讀完相同
        self.background_session()
        agent = self.agent_file().read_bytes()
        self.agent_file().unlink()
        self.scan()
        self.assertEqual(set(self.tasks()), {"a1", "a2"})
        self.agent_file().write_bytes(agent)
        self.scan()
        self.scan()
        self.assertEqual(self.tasks(), {"a1": 3 * HOUR + 60})
        fresh = self.fresh((self.claude_file(), "claude"), (self.agent_file(), "claude"))
        for table in ("daily_tokens", "hourly_tokens", "seen_tasks"):
            self.assertEqual(self.table(table), self.table(table, fresh), table)
        self.assertEqual(self.records()["longest_task_seconds:claude"], self.records(fresh)["longest_task_seconds:claude"])

    def test_copy_with_only_the_merged_segment_is_not_counted_again(self):
        # 審查 C-01：只含被併掉那段（a2 開始）的副本，不論先讀副本或先讀主檔，都不再算成獨立的任務
        self.background_session()
        copy = self.project / f"{SESSION}.orphaned-x.jsonl"
        for copy_first in (True, False):
            with self.subTest(copy_first=copy_first):
                for p in (copy, self.claude_file(), self.agent_file()):
                    p.unlink(missing_ok=True)
                self.path.unlink(missing_ok=True)
                self.background_session()
                lines = [claude_user(T0 + HOUR, origin="human"), claude_assistant("a2", T0 + HOUR + 20, out=1),
                         claude_assistant("a3", T0 + 3 * HOUR + 60, out=1)]
                main = self.claude_file().read_bytes()
                if copy_first:
                    self.claude_file().unlink()
                    self.write(copy, *lines)
                    self.scan()
                    self.claude_file().write_bytes(main)
                    self.scan()
                else:
                    self.scan()
                    self.write(copy, *lines)
                    self.scan()
                self.scan()
                self.assertEqual(self.tasks(), {"a1": 3 * HOUR + 60})
                self.assertEqual(self.totals("claude")[5:], (1, 3 * HOUR + 60))

    def test_subagent_folder_that_is_not_a_session_id_is_not_stored(self):
        # 審查 C-02：子代理檔的上層資料夾不是工作階段 UUID 時（可能是專案或帳號名稱），不存那個名稱、
        # 也不拿來組合任務；Token 照算
        self.background_session()
        agent = self.agent_file().read_bytes()
        self.agent_file().unlink()
        odd = self.project / "secret-project-folder fake.person@example.com" / "subagents" / "agent-2.jsonl"
        odd.parent.mkdir(parents=True)
        odd.write_bytes(agent)
        self.scan()
        with self.db() as c:
            dump = "\n".join(c.iterdump())
        for secret in ("secret-project-folder", "fake.person@example.com"):
            self.assertNotIn(secret, dump + self.stderr.getvalue())
        self.assertEqual(set(self.tasks()), {"a1", "a2"})
        self.assertEqual(self.totals("claude")[3], 3 + 6)  # 主對話 3 則、子代理 6 則回覆的 output

    def test_assembly_is_fast_with_many_segments_and_subagents(self):
        # 審查 C-03：一個工作階段 2 萬則訊息、1 萬段子代理時段，組合一次不到 1 秒（逐段比對全部時段要 8 秒左右）
        self.scan()
        with self.db() as c:
            c.executemany("INSERT INTO claude_segments (file_key, session, prompt, task, model, last, day)"
                          " VALUES ('claude:x', ?, ?, ?, 'm', ?, '2026-09-21')",
                          ((SESSION, T0 + i * 600, f"t{i}", T0 + i * 600 + 300) for i in range(20000)))
            c.executemany("INSERT INTO claude_spans (file_key, session, agent, start, end, day)"
                          " VALUES (?, ?, 1, ?, ?, '2026-09-21')",
                          ((f"claude:agent-{i}", SESSION, T0 + i * 1200 + 400, T0 + i * 1200 + 700) for i in range(10000)))
            c.commit()
        conn = sqlite3.connect(self.path)
        try:
            totals = token_stats.Totals("d", T0 + DAY)
            started = time.monotonic()
            token_stats._assemble_tasks(conn, totals, "claude:x", SESSION)
            elapsed = time.monotonic() - started
            merged = conn.execute("SELECT count(*) FROM claude_merged").fetchone()[0]
        finally:
            conn.close()
        self.assertLess(elapsed, 1.0)
        # 每則奇數號訊息都落在子代理時段中間：併成 1 萬個任務
        self.assertEqual(merged, 10000)
        self.assertEqual(sum(b[5] for b in totals.buckets.values()), 10000)

    def test_assembly_waits_when_the_time_budget_is_used_up(self):
        # 審查 C-03：時間預算用完時不組合，工作階段留著標記、下一輪再組合；結果與一次完成相同
        self.background_session()
        self.scan(budget=token_stats.Budget(deadline=0))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM claude_dirty").fetchone()[0], 0)
        self.agent_file().unlink()
        self.claude_file().unlink()
        self.path.unlink()
        self.background_session()
        real = token_stats._read_lines

        def read_then_run_out(conn, f, fh, st, totals, budget, counters):
            at_end = real(conn, f, fh, st, totals, budget, counters)
            budget.deadline = 0  # 讀完這個檔案後時間就用完了
            return at_end
        with mock.patch.object(token_stats, "_read_lines", read_then_run_out):
            self.scan()
        with self.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM claude_dirty").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM seen_tasks").fetchone()[0], 0)
        for _ in range(5):
            self.scan()
        self.assertEqual(self.tasks(), {"a1": 3 * HOUR + 60})

    def test_copy_that_continues_after_the_merged_segment_extends_the_task(self):
        # 第 2 輪審查 C-01：只從被併段落（a2）開始、又比主檔多一則回覆（a4，T0 + 4 小時）的副本：
        # 不增加任務數，a1 延長到 a4；先讀副本或先讀主檔都一樣
        copy = self.project / f"{SESSION}.orphaned-x.jsonl"
        lines = [claude_user(T0 + HOUR, origin="human"), claude_assistant("a2", T0 + HOUR + 20, out=1),
                 claude_assistant("a3", T0 + 3 * HOUR + 60, out=1), claude_assistant("a4", T0 + 4 * HOUR, out=1)]
        for copy_first in (True, False):
            with self.subTest(copy_first=copy_first):
                for p in (copy, self.claude_file(), self.agent_file()):
                    p.unlink(missing_ok=True)
                self.path.unlink(missing_ok=True)
                self.background_session()
                main = self.claude_file().read_bytes()
                if copy_first:
                    self.claude_file().unlink()
                    self.write(copy, *lines)
                    self.scan()
                    self.claude_file().write_bytes(main)
                else:
                    self.scan()
                    self.write(copy, *lines)
                self.scan()
                self.scan()
                self.assertEqual(self.tasks(), {"a1": 4 * HOUR})
                self.assertEqual(self.totals("claude")[5:], (1, 4 * HOUR))

    def test_two_prompts_in_the_same_second_are_two_tasks(self):
        # 第 2 輪審查 C-02：兩則真人訊息與中間的回覆都在同一秒（時間只取到秒）：仍是兩個任務，分輪讀也一樣
        lines = [claude_user(T0 + 0.1, origin="human"), claude_assistant("b1", T0 + 0.5, out=1),
                 claude_user(T0 + 0.9, origin="human"), claude_assistant("b2", T0 + 50, out=1)]
        self.write(self.claude_file(), *lines[:2])
        self.scan()
        self.write(self.claude_file(), *lines[2:])
        self.scan()
        self.assertEqual(self.tasks(), {"b1": 0, "b2": 50})
        self.assertEqual(self.tasks(self.fresh((self.claude_file(), "claude"))), {"b1": 0, "b2": 50})

    def test_tasks_recounted_with_subagents_after_upgrade(self):
        # 第 2 版規則（不看子代理）記下兩個任務；升級後子代理檔也重讀，併成一個，Token 不變
        self.background_session()
        real = token_stats._save_span

        def no_agents(conn, totals, file_key, session, agent, start, end):
            if not agent:
                real(conn, totals, file_key, session, agent, start, end)
        with mock.patch.object(token_stats, "_save_span", no_agents):
            self.scan()
        self.assertEqual(set(self.tasks()), {"a1", "a2"})
        tokens = self.totals("claude")[:5]
        with self.db() as c:
            c.execute("UPDATE meta SET value = '2' WHERE key = 'task_rules'")
            c.commit()
        for _ in range(20):
            self.scan()
            with self.db() as c:
                if c.execute("SELECT value FROM meta WHERE key = 'task_rules'").fetchone()[0] == token_stats.TASK_RULES:
                    break
        self.assertEqual(self.tasks(), {"a1": 3 * HOUR + 60})
        self.assertEqual(self.totals("claude")[:5], tokens)
        self.assertEqual(self.totals("claude")[5:], (1, 3 * HOUR + 60))

    def test_subagent_file_counts_tokens_only(self):
        self.write(self.project / SESSION / "subagents" / "agent-1.jsonl",
                   claude_user(T0, sidechain=True), claude_assistant("s1", T0 + 99, inp=4, out=4, sidechain=True))
        self.scan()
        self.assertEqual(self.totals("claude")[:6], (4, 0, 0, 4, 0, 0))

    def test_rewritten_file_is_rescanned_without_double_counting(self):
        self.write(self.claude_file(), claude_user(T0), claude_assistant("a1", T0 + 5, inp=1, out=1))
        self.scan()
        # 改寫（較小的新檔案、不同 inode）：從頭重掃，以 seen_ids 去重
        self.claude_file().unlink()
        self.write(self.claude_file(), claude_assistant("a1", T0 + 5, inp=1, out=1))
        self.scan()
        self.write(self.claude_file(), claude_assistant("a9", T0 + 9, inp=2, out=2))
        self.scan()
        self.assertEqual(self.totals("claude")[:4], (3, 0, 0, 3))
        self.assertEqual(self.totals("claude")[5], 1)


class LineHandlingTest(TokenStatsTestCase):
    def test_incomplete_last_line_waits(self):
        full = claude_assistant("a1", T0, inp=1, out=1)
        self.write(self.claude_file(), full[:40], newline=False)
        self.scan()
        self.assertEqual(self.totals("claude")[:4], (0, 0, 0, 0))
        with open(self.claude_file(), "a") as fh:
            fh.write(full[40:] + "\n")
        self.scan()
        self.assertEqual(self.totals("claude")[:4], (1, 0, 0, 1))
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'token_bad_lines'").fetchone())

    def test_long_and_bad_lines_are_skipped_and_counted(self):
        long_line = claude_assistant("big", T0, inp=1000, out=1000).replace("reply", "x" * 5000)
        self.write(self.claude_file(), claude_assistant("a1", T0, inp=1, out=1), long_line,
                   "not json \"user\"", "[\"user\"]", claude_assistant("a2", T0, inp=2, out=2))
        with mock.patch.object(token_stats, "MAX_LINE_BYTES", 2048):
            self.scan()
        self.assertEqual(self.totals("claude")[:4], (3, 0, 0, 3))
        with self.db() as c:
            meta = dict(c.execute("SELECT key, value FROM meta"))
        self.assertEqual((meta["token_long_lines"], meta["token_bad_lines"]), ("1", "2"))
        self.scan()  # 重掃不增加計數
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'token_bad_lines'").fetchone()[0], "2")

    def test_long_line_at_end_without_newline_is_skipped_later(self):
        self.write(self.claude_file(), claude_assistant("a1", T0, inp=1, out=1), "x" * 5000, newline=False)
        with mock.patch.object(token_stats, "MAX_LINE_BYTES", 2048):
            self.scan()
            self.write(self.claude_file(), "y" * 3000, claude_assistant("a2", T0, inp=2, out=2))
            self.scan()
            self.scan()
        self.assertEqual(self.totals("claude")[:4], (3, 0, 0, 3))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'token_long_lines'").fetchone()[0], "1")

    def test_skipping_a_long_line_respects_the_budget(self):
        # 一行比整次預算還長：分好幾次丟完，不重讀已丟棄的部分
        self.write(self.claude_file(), claude_assistant("a1", T0, inp=1, out=1), "z" * 20_000,
                   claude_assistant("a2", T0, inp=2, out=2))
        size = self.claude_file().stat().st_size
        consumed, runs = 0, 0
        with mock.patch.object(token_stats, "MAX_LINE_BYTES", 2048), mock.patch.object(token_stats, "SKIP_CHUNK_BYTES", 1024):
            while runs < 50:
                budget = token_stats.Budget(bytes_left=4000)
                result = self.scan(budget=budget)
                consumed += 4000 - budget.bytes_left
                self.assertLessEqual(4000 - budget.bytes_left, 4000 + 2049)
                runs += 1
                if result.done:
                    break
        self.assertGreater(runs, 4)
        self.assertLessEqual(consumed, size)
        self.assertEqual(self.totals("claude")[:4], (3, 0, 0, 3))

    def test_model_whitelist(self):
        for value, expected in (("claude-opus-5-5", "claude-opus-5-5"), ("gpt-6.1-sol", "gpt-6.1-sol"),
                                ("codex-mini-latest", "codex-mini-latest"), ("o4-mini", "o4-mini"),
                                ("<synthetic>", "other"), ("my-proxy/claude", "other"), ("Claude-Opus", "other"),
                                ("claude-" + "x" * 60, "other"), ("omni", "other"), (None, "other"), (42, "other")):
            self.assertEqual(token_stats.normalize_model(value), expected, value)

    def test_local_timezone_day_and_hour(self):
        # 2026-09-21 16:30 UTC = 台北 9/22 00:30
        ts = int(datetime(2026, 9, 21, 16, 30, tzinfo=timezone.utc).timestamp())
        self.write(self.claude_file(), claude_assistant("a1", ts, inp=1, out=1))
        self.scan()
        with self.db() as c:
            self.assertEqual(c.execute("SELECT day, hour FROM hourly_tokens").fetchall(), [("2026-09-22", 0)])


class CodexTest(TokenStatsTestCase):
    def test_record_normalization_and_total(self):
        self.write(self.codex_file(), codex_turn("gpt-6.1-sol"), codex_noise(),
                   codex_record("r1", T0, inp=1000, cached=600, cw=100, out=50, reasoning=20),
                   codex_record("r1", T0, inp=1000, cached=600, cw=100, out=50, reasoning=20),  # 重送
                   codex_count(T0, inp=999999, out=1))  # 有 record 時忽略 token_count
        self.scan()
        inp, cw, cr, out, reasoning = self.totals("codex")[:5]
        self.assertEqual((inp, cw, cr, out, reasoning), (300, 100, 600, 50, 20))
        self.assertEqual(inp + cw + cr + out, 1000 + 50)  # == total_tokens
        with self.db() as c:
            self.assertEqual(c.execute("SELECT DISTINCT model FROM daily_tokens").fetchall(), [("gpt-6.1-sol",)])

    def test_record_dedupe_across_files(self):
        self.write(self.codex_file(), codex_record("r1", T0, inp=10, out=1))
        self.write(self.codex / "archived_sessions" / f"rollout-x-{OTHER}.jsonl", codex_record("r1", T0, inp=10, out=1))
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (10, 0, 0, 1))

    def test_token_count_positive_deltas_and_compaction(self):
        self.write(self.codex_file(), codex_turn(),
                   codex_count(T0),  # info 為 null
                   codex_count(T0, inp=100, cached=40, out=10),
                   codex_count(T0 + 1, inp=100, cached=40, out=10),  # 重送相同的累計值
                   codex_count(T0 + 2, inp=250, cached=100, out=30))
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (150, 0, 100, 30))
        # compaction：累計值變小 → 以新值重新起算，不計入
        self.write(self.codex_file(), codex_count(T0 + 3, inp=50, cached=0, out=5),
                   codex_count(T0 + 4, inp=80, cached=10, out=9))
        self.scan()
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (150 + 20, 0, 100 + 10, 30 + 4))
        fresh = self.fresh((self.codex_file(), "codex"))
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))

    def test_concurrent_collector_does_not_add_codex_deltas_twice(self):
        """兩個收集器同時執行（launchd 一輪＋手動執行）：第一個在交易外讀了掃描進度後，
        第二個先拿到寫入鎖並處理完同一段新內容；第一個拿到鎖後不能沿用舊 offset 再累加一次。"""
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=10))
        self.scan()
        self.write(self.codex_file(), codex_count(T0 + 1, inp=300, out=30))
        original = history._transaction
        other_ran = []

        @contextmanager
        def racing(conn):
            if not other_ran:
                other_ran.append(True)
                self.scan()  # 另一個收集器（另一條連線）先完成
            with original(conn):
                yield

        with mock.patch.object(history, "_transaction", racing):
            self.scan()
        self.assertTrue(other_ran)
        self.assertEqual(self.totals("codex")[:4], (300, 0, 0, 30))
        fresh = self.fresh((self.codex_file(), "codex"))
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))

    def test_concurrent_collector_append_is_not_mistaken_for_a_rewrite(self):
        """A 列舉後紀錄又附加、B 先處理完並寫下較新的 mtime：A 不能拿列舉時較舊的 mtime 判成改寫、整檔重算（審查 C-01）。"""
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=10))
        self.scan()
        self.write(self.codex_file(), codex_count(T0 + 1, inp=300, out=30))
        original = history._transaction
        other_ran = []

        @contextmanager
        def racing(conn):
            if not other_ran:
                other_ran.append(True)
                self.write(self.codex_file(), codex_count(T0 + 2, inp=600, out=60))
                later = time.time() + 100
                os.utime(self.codex_file(), (later, later))
                self.scan()  # B
            with original(conn):
                yield

        with mock.patch.object(history, "_transaction", racing), \
             mock.patch.object(token_stats, "_reset_codex", wraps=token_stats._reset_codex) as reset:
            self.scan()  # A
        self.assertTrue(other_ran)
        reset.assert_not_called()
        self.assertEqual(self.totals("codex")[:4], (600, 0, 0, 60))

    def test_records_go_down_when_a_codex_recount_subtracts(self):
        """Codex 重算扣除後，單日最高與連續天數跟著下修，與一次讀完相同（ADR-0014 LT-18）。"""
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=1_000_000, out=0),
                   codex_count(T0 + DAY, inp=1_000_100, out=0))
        self.scan(now=T0 + 2 * DAY)
        self.assertEqual(self.records()["best_day_tokens"][0], 1_000_000)
        self.assertEqual(self.records()["longest_streak_days"][0], 2)
        # 改寫成較小的內容（只剩第一天、數字小很多）→ 先扣再加
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=500, out=0), mode="w")
        os.utime(self.codex_file(), (T0 - DAY, T0 - DAY))
        self.scan(now=T0 + 2 * DAY)
        records = self.records()
        self.assertEqual(records["best_day_tokens"][0], 500)
        self.assertEqual(records["longest_streak_days"][0], 1)
        fresh = self.fresh((self.codex_file(), "codex"))
        for key in ("best_day_tokens", "best_day_tokens:codex", "longest_streak_days", "total_tokens"):
            self.assertEqual(records[key], self.records(fresh)[key], key)

    def test_copied_codex_rollout_counts_once(self):
        # 同一個 rollout 被複製（不是搬移）到 archived_sessions：token_count 沒有跨檔 ID，只算一份
        lines = (codex_turn(), codex_count(T0, inp=100, out=10), codex_count(T0 + 1, inp=300, out=30))
        self.write(self.codex_file(), *lines)
        copy = self.codex / "archived_sessions" / self.codex_file().name
        self.write(copy, *lines)
        self.assertEqual([f.key for f in token_stats.list_files(self.dirs)], [f"codex:{ROLLOUT}"])
        self.scan()
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (300, 0, 0, 30))
        # 原檔不見後改讀複本：視為同一檔被替換，先扣再重算，合計不變
        self.codex_file().unlink()
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (300, 0, 0, 30))

    def test_undecided_source_waits_for_token_events(self):
        self.write(self.codex_file(), codex_turn("gpt-6.1-sol"))
        self.scan()
        with self.db() as c:
            self.assertEqual(c.execute("SELECT source FROM scan_state").fetchone()[0], None)
        self.write(self.codex_file(), codex_record("r1", T0, inp=5, out=5))
        self.scan()
        with self.db() as c:
            self.assertEqual(c.execute("SELECT source FROM scan_state").fetchone()[0], "record")
            self.assertEqual(c.execute("SELECT DISTINCT model FROM daily_tokens").fetchall(), [("gpt-6.1-sol",)])

    def check_switch_to_records(self, overlap):
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=10),
                   codex_count(T0 + 1, inp=300, cached=100, out=30))
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (200, 0, 100, 30))
        # 之後出現 record：改用 record 從頭重算（先扣掉 token_count 計入的）
        lines = [codex_record("r1", T0, inp=100, out=10), codex_record("r2", T0 + 1, inp=200, cached=100, out=20)]
        if not overlap:
            lines = [codex_record("r9", T0 + 5, inp=7, out=7)]
        self.write(self.codex_file(), *lines, codex_count(T0 + 9, inp=999, out=99))
        self.scan()
        self.scan()
        fresh = self.fresh((self.codex_file(), "codex"))
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))
        self.assertEqual(self.records()["total_tokens"], self.records(fresh)["total_tokens"])
        with self.db() as c:
            self.assertEqual(c.execute("SELECT source FROM scan_state").fetchone()[0], "record")

    def test_token_count_then_overlapping_records(self):
        self.check_switch_to_records(overlap=True)

    def test_token_count_then_other_records(self):
        self.check_switch_to_records(overlap=False)

    def test_truncated_and_rewritten_file_recomputes(self):
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=10),
                   codex_count(T0 + 1, inp=500, out=50))
        self.scan()
        # 截斷後寫入不同的內容（較小）：先扣掉該檔的貢獻再從頭重算
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=40, out=4), mode="w")
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (40, 0, 0, 4))
        # 換成新的檔案（不同 inode、mtime 倒退）
        os.rename(self.codex_file(), Path(self.dir.name) / "moved-away.jsonl")
        self.write(self.codex_file(), codex_turn(), codex_record("r1", T0, inp=9, out=1), codex_record("r2", T0, inp=1, out=1))
        os.utime(self.codex_file(), (T0 - DAY, T0 - DAY))
        self.scan()
        self.scan()
        fresh = self.fresh((self.codex_file(), "codex"))
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))
        self.assertEqual(self.table("file_tokens"), self.table("file_tokens", fresh))
        self.assertEqual(self.records()["total_tokens"], self.records(fresh)["total_tokens"])

    def test_unreadable_or_replaced_file_changes_nothing(self):
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=10))
        self.scan()
        before = {t: self.table(t) for t in ("daily_tokens", "hourly_tokens", "records", "seen_ids", "file_tokens", "scan_state")}
        # 截斷（需要重算）但開不了：扣除不能先提交
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=1, out=1), mode="w")
        with mock.patch.object(token_stats.os, "open", side_effect=PermissionError("denied")):
            self.scan()
        self.assertEqual({t: self.table(t) for t in before}, before)
        # 列舉之後被換成另一個檔案（inode 不同）。舊檔移到紀錄資料夾外而不是刪除：
        # Linux 會立刻重用剛釋放的 inode，新檔可能與列舉到的檔案 inode 相同
        real_list = token_stats.list_files
        def swapped(dirs, *args):
            files = real_list(dirs, *args)
            os.rename(self.codex_file(), Path(self.dir.name) / "moved-away.jsonl")
            self.write(self.codex_file(), codex_count(T0, inp=5, out=5))
            return files
        with mock.patch.object(token_stats, "list_files", side_effect=swapped):
            self.scan()
        self.assertEqual({t: self.table(t) for t in before}, before)
        self.scan()  # 下次執行才處理新的檔案
        self.assertEqual(self.totals("codex")[:4], (5, 0, 0, 5))

    def test_cleared_history_recompute_only_clears(self):
        # App 的「清除歷史」把 file_tokens 歸零（對應的加總已刪除）：之後改寫時不會扣成負數或扣到新資料
        self.write(self.codex_file(), codex_count(T0, inp=100, out=10))
        self.write(self.claude_file(), claude_assistant("a1", T0, inp=7, out=7))
        self.scan()
        with self.db() as c:
            c.execute("DELETE FROM daily_tokens")
            c.execute("DELETE FROM hourly_tokens")
            c.execute("DELETE FROM records")
            c.execute("UPDATE file_tokens SET input_tokens = 0, cache_write_tokens = 0, cache_read_tokens = 0,"
                      " output_tokens = 0, reasoning_tokens = 0")
            c.commit()
        self.write(self.codex_file(), codex_count(T0 + DAY, inp=120, out=12))
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (20, 0, 0, 2))
        self.write(self.codex_file(), codex_count(T0, inp=50, out=5), mode="w")
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (50 + 0, 0, 0, 5))

    def test_rewrite_subtracts_then_adds_cached_records(self):
        # 含快取讀取的紀錄（FR-60）與主數字一樣：Codex 改寫時先扣掉該檔的貢獻再重算，結果與一次讀完相同
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, cached=60, out=10),
                   codex_count(T0 + 1, inp=500, cached=300, out=50))
        self.scan()
        self.assertEqual(self.records()["total_tokens_cached"][0], 550)
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=40, cached=20, out=4), mode="w")
        self.scan()
        fresh = self.fresh((self.codex_file(), "codex"))
        for key in ("total_tokens_cached", "total_tokens_cached:codex"):
            self.assertEqual(self.records()[key], (44, None))
            self.assertEqual(self.records()[key], self.records(fresh)[key])
        self.assertEqual(self.table("record_days_cached"), [("2026-09-21", "codex", 44)])
        self.assertEqual(self.table("record_days_cached"), self.table("record_days_cached", fresh))

    def test_tasks(self):
        self.write(self.codex_file(), codex_turn(),
                   codex_task("t1", T0, T0 + 30, duration_ms=29_500),
                   codex_task("t1", T0, T0 + 30, duration_ms=29_500),  # 重送
                   codex_task("t2", T0 + 100, T0 + 160))  # 沒有 duration_ms
        self.scan()
        self.assertEqual(self.totals("codex")[5:], (2, 29 + 60))
        self.write(self.codex / "archived_sessions" / f"rollout-x-{OTHER}.jsonl", codex_task("t1", T0, T0 + 30, 29_500))
        self.scan()
        self.assertEqual(self.totals("codex")[5:], (2, 89))


class ScanTest(TokenStatsTestCase):
    def test_chunked_first_scan_reports_progress_and_matches_one_pass(self):
        for i in range(6):
            self.write(self.claude_file(f"{SESSION[:-1]}{i}"), claude_user(T0 + i * DAY),
                       *[claude_assistant(f"m{i}-{j}", T0 + i * DAY + j, inp=j, out=j) for j in range(1, 40)])
        for i in range(3):
            self.write(self.codex_file(f"{ROLLOUT[:-1]}{i}"), codex_turn(),
                       *[codex_count(T0 + i * DAY + j, inp=100 * j, out=10 * j) for j in range(1, 40)])
        progress = []
        for _ in range(100):
            result = self.scan(budget=token_stats.Budget(bytes_left=6000))
            with self.db() as c:
                progress.append(int(c.execute("SELECT value FROM meta WHERE key = 'first_scan_progress'").fetchone()[0]))
            if result.done:
                break
        self.assertTrue(result.done)
        self.assertGreater(len(progress), 5)
        self.assertEqual(progress, sorted(progress))
        self.assertEqual(progress[-1], 100)
        self.assertLess(progress[0], 100)
        files = [(p, "claude") for p in self.project.glob("*.jsonl")] + [(p, "codex") for p in self.sessions.glob("*.jsonl")]
        fresh = self.fresh(*files)
        self.assertEqual(self.table("daily_tokens"), self.table("daily_tokens", fresh))
        self.assertEqual(self.table("hourly_tokens"), self.table("hourly_tokens", fresh))
        self.assertEqual(self.records(), self.records(fresh))
        self.assertIn("首次整理", self.stderr.getvalue())

    def test_time_budget(self):
        self.write(self.claude_file(), claude_assistant("a1", T0, inp=1, out=1))
        result = self.scan(budget=token_stats.Budget(deadline=time.monotonic() - 1))
        self.assertFalse(result.done)
        self.assertEqual(result.processed, 0)

    def test_records(self):
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("d1", T0 + 10, inp=100, cr=10_000, out=0),
                   claude_user(T0 + DAY), claude_assistant("d2", T0 + DAY + 500, inp=10, out=0),
                   claude_user(T0 + 2 * DAY), claude_assistant("d3", T0 + 2 * DAY + 20, inp=10, out=0),
                   claude_user(T0 + 5 * DAY), claude_assistant("d6", T0 + 5 * DAY + 20, inp=1, out=0))
        self.write(self.codex_file(), codex_record("r1", T0 + 3 * DAY, inp=5000, out=0))
        self.scan(now=T0 + 6 * DAY)
        records = self.records()
        self.assertEqual(records["total_tokens"][0], 100 + 10 + 10 + 1 + 5000)
        self.assertEqual(records["total_tokens:claude"][0], 121)
        self.assertEqual(records["total_tokens:codex"][0], 5000)
        self.assertEqual(records["best_day_tokens"], (5000, "2026-09-24"))
        self.assertEqual(records["best_day_tokens:claude"], (100, "2026-09-21"))
        self.assertEqual(records["longest_task_seconds"], (500, "2026-09-22"))
        self.assertEqual(records["longest_streak_days"], (4, "2026-09-24"))
        self.assertEqual(records["longest_streak_days:claude"], (3, "2026-09-23"))
        # 保留期間刪掉舊的每日資料後，個人紀錄不變
        with self.db() as c:
            c.execute("DELETE FROM daily_tokens")
            c.commit()
        self.write(self.claude_file(), claude_user(T0 + 6 * DAY), claude_assistant("d7", T0 + 6 * DAY + 5, inp=1, out=0))
        self.scan(now=T0 + 7 * DAY)
        self.assertEqual(self.records()["best_day_tokens"], (5000, "2026-09-24"))
        self.assertEqual(self.records()["longest_streak_days"], (4, "2026-09-24"))
        self.assertEqual(self.records()["total_tokens"][0], 5122)

    def test_cached_records(self):
        # 含快取讀取的單日最高與累計（FR-60）：快取讀取多的那天變成最高；連續天數不變；保留期間刪掉每日資料後不變
        self.write(self.claude_file(),
                   claude_user(T0), claude_assistant("d1", T0 + 10, inp=100, cr=10_000, out=0),
                   claude_user(T0 + DAY), claude_assistant("d2", T0 + DAY + 5, inp=10, cr=5, out=0))
        self.write(self.codex_file(), codex_record("r1", T0 + 3 * DAY, inp=5000, cached=1000, out=0))
        self.scan(now=T0 + 4 * DAY)
        records = self.records()
        self.assertEqual(records["total_tokens"][0], 100 + 10 + 4000)
        self.assertEqual(records["total_tokens_cached"][0], 10_100 + 15 + 5000)
        self.assertEqual(records["total_tokens_cached:claude"][0], 10_115)
        self.assertEqual(records["total_tokens_cached:codex"][0], 5000)
        self.assertEqual(records["best_day_tokens"], (4000, "2026-09-24"))
        self.assertEqual(records["best_day_tokens_cached"], (10_100, "2026-09-21"))
        self.assertEqual(records["best_day_tokens_cached:codex"], (5000, "2026-09-24"))
        self.assertNotIn("longest_streak_days_cached", records)
        with self.db() as c:
            c.execute("DELETE FROM daily_tokens")
            c.commit()
        self.write(self.claude_file(), claude_assistant("d5", T0 + 4 * DAY + 5, inp=1, cr=1, out=0))
        self.scan(now=T0 + 5 * DAY)
        self.assertEqual(self.records()["best_day_tokens_cached"], (10_100, "2026-09-21"))
        self.assertEqual(self.records()["total_tokens_cached"][0], 15_117)

    def test_retention_skips_old_rows_but_counts_records(self):
        self.write(self.claude_file(), claude_assistant("old", T0 - 400 * DAY, inp=10, out=0),
                   claude_assistant("hour", T0 - 100 * DAY, inp=20, out=0),
                   claude_assistant("new", T0, inp=30, out=0))
        self.scan(now=T0 + HOUR)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT SUM(input_tokens) FROM daily_tokens").fetchone()[0], 50)
            self.assertEqual(c.execute("SELECT SUM(input_tokens) FROM hourly_tokens").fetchone()[0], 30)
        self.assertEqual(self.records()["total_tokens"][0], 60)

    def test_records_ignore_retention(self):
        # 首次掃描的紀錄全部超過保留期間：單日最高與連續天數仍要算出來
        self.write(self.claude_file(), *[claude_assistant(f"old{i}", T0 - (400 - i) * DAY, inp=1000, out=0) for i in range(3)])
        self.scan(now=T0)
        records = self.records()
        self.assertEqual(records["total_tokens"][0], 3000)
        self.assertEqual(records["best_day_tokens"][0], 1000)
        self.assertEqual(records["longest_streak_days"][0], 3)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM daily_tokens").fetchone()[0], 0)
        # 保留 7 天、連續使用 12 天：最長連續天數是 12
        with self.db() as c:
            c.execute("UPDATE meta SET value = '7' WHERE key = 'retention_days'")
            c.commit()
        for i in range(12):
            self.write(self.claude_file(), claude_assistant(f"d{i}", T0 + i * DAY, inp=1, out=0))
            self.scan(now=T0 + i * DAY + HOUR)
            conn = history.connect(self.path)
            history.cleanup(conn, T0 + i * DAY + HOUR)
            conn.close()
        self.assertEqual(self.records()["longest_streak_days"][0], 12)

    def test_cleanup_applies_retention_to_token_tables(self):
        self.write(self.claude_file(), claude_assistant("a", T0 - 50 * DAY, inp=1, out=0),
                   claude_assistant("b", T0 - 5 * DAY, inp=2, out=0))
        self.scan(now=T0)
        conn = history.connect(self.path)
        conn.execute("UPDATE meta SET value = '30' WHERE key = 'retention_days'")
        conn.execute("UPDATE scan_state SET last_seen = ?", (T0 - 91 * DAY,))
        history.cleanup(conn, T0)
        self.assertEqual(conn.execute("SELECT SUM(input_tokens) FROM daily_tokens").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM scan_state").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM seen_ids").fetchone()[0], 2)  # cleanup 不動去重表
        conn.close()

    def test_unchanged_files_are_not_reopened(self):
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.scan()
        with mock.patch.object(token_stats.os, "open", side_effect=AssertionError("reopened")):
            result = self.scan()
        self.assertEqual(result.processed, 0)

    def test_volume_serial_above_signed_64_bits_is_counted(self):
        # Windows 的 st_dev 可能 ≥ 2⁶³：要能存進 scan_state，第二次掃描也認得是同一個檔案
        def big(st):
            t = list(st[:10])
            t[2] = 11962255239693178705
            return os.stat_result(t)
        entry_stat, fstat = system.entry_stat, token_stats.os.fstat
        with mock.patch.object(system, "entry_stat", lambda e: big(entry_stat(e))), \
                mock.patch.object(token_stats.os, "fstat", lambda fd: big(fstat(fd))):
            self.write(self.claude_file(), claude_assistant("a", T0, inp=3, out=4))
            self.scan()
            self.write(self.claude_file(), claude_assistant("b", T0 + 1, inp=3, out=4))
            self.scan()
        self.assertEqual(self.totals("claude")[:4], (6, 0, 0, 8))
        self.assertNotIn("OverflowError", self.stderr.getvalue())

    def test_locked_database_gives_up_once(self):
        for i in range(5):
            self.write(self.claude_file(f"{SESSION[:-1]}{i}"), claude_assistant(f"a{i}", T0, inp=1, out=1))
        history.connect(self.path).close()
        holder = sqlite3.connect(self.path, isolation_level=None)
        holder.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(history, "BUSY_TIMEOUT_MS", 100), mock.patch.object(token_stats.system, "lower_priority"), \
                 redirect_stderr(self.stderr):
                started = time.monotonic()
                with mock.patch.object(token_stats, "log_dirs", return_value=self.dirs):
                    self.assertFalse(token_stats.run_safely(self.path))
                elapsed = time.monotonic() - started
        finally:
            holder.rollback()
            holder.close()
        self.assertLess(elapsed, 1.5)
        self.assertIn("OperationalError", self.stderr.getvalue())

    def test_run_safely_never_raises(self):
        with mock.patch.object(token_stats, "run", side_effect=sqlite3.OperationalError("database is locked /Users/fake")), \
             mock.patch.object(token_stats.system, "lower_priority"), redirect_stderr(self.stderr):
            self.assertFalse(token_stats.run_safely(self.path))
        self.assertNotIn("/Users/fake", self.stderr.getvalue())
        self.assertIn("OperationalError", self.stderr.getvalue())

    def test_normal_run_overhead(self):
        """一般情況（首次掃描完成後、少量新增）每次執行增加的時間 < 1 秒（ADR-0009 第 7 節）。"""
        for i in range(300):
            self.write(self.claude_file(f"{SESSION[:-3]}{i:03d}"), claude_user(T0),
                       *[claude_assistant(f"m{i}-{j}", T0 + j, inp=j, out=j) for j in range(20)])
        for i in range(50):
            self.write(self.codex_file(f"{ROLLOUT[:-3]}{i:03d}"), codex_turn(),
                       *[codex_record(f"r{i}-{j}", T0 + j, inp=100, out=10) for j in range(20)])
        self.scan()
        self.write(self.claude_file(f"{SESSION[:-3]}000"), claude_assistant("new", T0 + 99, inp=1, out=1))
        started = time.monotonic()
        self.scan()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)

    def test_run_that_advances_the_window_stays_fast(self):
        """時間窗內的去重列到上限（90 天 × 每天 3,000 則 ≈ 27 萬列）、這一輪 D 前進一天並刪一天的列：仍 < 1 秒。"""
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=1))
        self.scan()
        start = datetime(2026, 6, 23, tzinfo=TAIPEI)
        with self.db() as c:
            c.executemany("INSERT INTO seen_ids (provider, id, day, hour, model, input_tokens) VALUES (?, ?, ?, 0, ?, 1)",
                          (("claude", f"msg_{d:03d}_{i:05d}_0123456789abcdef", (start + timedelta(days=d)).date().isoformat(),
                            "claude-opus-5-5") for d in range(91) for i in range(3000)))
            c.commit()
        self.write(self.claude_file(), claude_assistant("new", T0 + DAY, inp=1, out=1))
        started = time.monotonic()
        self.scan(now=T0 + 2 * DAY)
        elapsed = time.monotonic() - started
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'seen_cutoff_day'").fetchone()[0], "2026-06-25")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM seen_ids WHERE day < '2026-06-24'").fetchone()[0], 0)
        # 本機約 0.4 秒（前進與刪除只佔 0.01 秒，其餘是一般掃描）；CI 的 Windows 機器曾跑到 1.1 秒，門檻放寬到 2 秒
        self.assertLess(elapsed, 2.0)


class SeenWindowTest(TokenStatsTestCase):
    """去重時間窗（ADR-0014 第 1 節）：略過界 D 以前的訊息不計算也不記錄；一次讀完、分批讀、重掃、舊副本重現結果相同。"""

    def cutoff(self, path=None):
        with self.db(path) as c:
            row = c.execute("SELECT value FROM meta WHERE key = 'seen_cutoff_day'").fetchone()
        return row[0] if row else None

    def prime(self, path):
        """首次掃描已完成（沒有紀錄檔），略過界設好：之後的掃描都是一般的增量掃描。"""
        empty = Path(self.dir.name) / f"empty-{path.parent.name}"
        with redirect_stderr(io.StringIO()):
            token_stats.run(path, {"claude": empty / "claude", "codex": empty / "codex"}, now=T0 + DAY)

    def spread(self):
        """T0 往前 0～200 天、每 10 天一則：Claude 訊息、Codex record 與 Codex token_count（累計值）各一檔。"""
        self.write(self.claude_file(), *[claude_assistant(f"m{k}", T0 - k * 10 * DAY, inp=k + 1, out=1)
                                         for k in range(20, -1, -1)])
        self.write(self.codex_file(), codex_turn(), *[codex_record(f"r{k}", T0 - k * 10 * DAY, inp=100 * (k + 1), out=1)
                                                      for k in range(20, -1, -1)])
        total = 0
        lines = [codex_turn()]
        for k in range(20, -1, -1):
            total += 1000 * (k + 1)
            lines.append(codex_count(T0 - k * 10 * DAY, inp=total, out=0))
        self.write(self.codex_file(OTHER), *lines)

    def counted(self, path=None):
        with self.db(path) as c:
            return dict(c.execute("SELECT provider, SUM(input_tokens) FROM daily_tokens GROUP BY provider").fetchall())

    def snapshot(self, path=None):
        return [self.table(t, path) for t in ("daily_tokens", "hourly_tokens", "record_days", "record_days_cached")] \
            + [self.records(path)]

    def test_one_pass_batched_and_rescan_agree(self):
        self.prime(self.path)
        self.assertEqual(self.cutoff(), "2026-06-24")  # 2026-09-22（掃描當天）往前 90 天
        self.spread()
        for _ in range(200):
            result = self.scan(budget=token_stats.Budget(bytes_left=1500))
            if result.done and result.processed == 0:
                break
        one_pass = Path(self.dir.name) / "one" / "history.sqlite3"
        self.prime(one_pass)
        with redirect_stderr(io.StringIO()):
            token_stats.run(one_pass, self.dirs, now=T0 + DAY)
        self.assertEqual(self.snapshot(), self.snapshot(one_pass))
        # 只算 D 以後的：往前 0～80 天（k = 0～8）；90 天前是 06-23，早於 D
        in_window = range(9)
        self.assertEqual(self.counted(), {"claude": sum(k + 1 for k in in_window),
                                          "codex": sum(100 * (k + 1) + 1000 * (k + 1) for k in in_window)})
        with self.db() as c:
            for table in token_stats.SEEN_TABLES:
                self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table} WHERE day < '2026-06-24'").fetchone()[0], 0)
        # 重掃（掃描進度不見了，例如 90 天沒看到的檔案又出現）：每個檔案從頭讀，結果不變
        before = self.snapshot()
        with self.db() as c:
            c.execute("DELETE FROM scan_state")
            c.commit()
        self.scan()
        self.scan()
        self.assertEqual(self.snapshot(), before)

    def test_old_copy_after_the_window_is_not_counted_again(self):
        self.prime(self.path)
        self.write(self.claude_file(), claude_assistant("old", T0, inp=100, out=1))
        self.scan()
        # 時間往前走 100 天（每天一輪）：D 走過 T0，"old" 的去重列被刪
        for day in range(1, 101):
            self.scan(now=T0 + DAY + day * DAY)
        self.assertEqual(self.cutoff(), history.local_day(T0 + 101 * DAY - token_stats.SEEN_DAYS * DAY))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM seen_ids WHERE id = 'old'").fetchone()[0], 0)
        before = self.snapshot()
        # --resume 把舊訊息（原始時間戳，數字甚至更大）複製到新檔：不計入、不記錄
        self.write(self.claude_file(OTHER), claude_assistant("old", T0, inp=500, out=9),
                   claude_assistant("new", T0 + 101 * DAY, inp=7, out=0))
        self.scan(now=T0 + 101 * DAY)
        after = self.snapshot()
        self.assertEqual(after[-1]["total_tokens"][0], before[-1]["total_tokens"][0] + 7)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM seen_ids WHERE id = 'old'").fetchone()[0], 0)

    def test_copy_inside_the_window_adds_only_the_difference_once(self):
        self.prime(self.path)
        self.write(self.claude_file(), claude_assistant("a", T0 - 30 * DAY, inp=10, out=1))
        self.scan()
        self.write(self.claude_file(OTHER), claude_assistant("a", T0 - 30 * DAY, inp=15, out=1))
        self.scan()
        self.scan()
        self.assertEqual(self.counted(), {"claude": 15})

    def test_boundary_days(self):
        self.prime(self.path)
        cutoff = datetime(2026, 6, 24, 12, tzinfo=TAIPEI).timestamp()
        self.write(self.claude_file(), claude_assistant("on", int(cutoff), inp=1, out=0),
                   claude_assistant("day-1", int(cutoff - DAY), inp=10, out=0),
                   claude_assistant("day-2", int(cutoff - 2 * DAY), inp=100, out=0))
        self.scan()
        self.assertEqual(self.counted(), {"claude": 1})
        # 去重表留 D − 1 那天的列（吸收時區差），更早的刪掉
        with self.db() as c:
            c.execute("INSERT INTO seen_ids (provider, id, day, hour, model) VALUES ('claude', 'x1', '2026-06-23', 0, 'm'),"
                      " ('claude', 'x2', '2026-06-22', 0, 'm')")
            c.commit()
        self.scan(now=T0 + DAY + 60)
        with self.db() as c:
            self.assertEqual(sorted(r[0] for r in c.execute("SELECT id FROM seen_ids")), ["on", "x1"])

    def test_clock_jumps(self):
        self.prime(self.path)
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.scan()
        # 時鐘被設到一年後：D 最多前進兩天
        self.scan(now=T0 + 400 * DAY)
        self.assertEqual(self.cutoff(), "2026-06-26")
        # 改回來（比 D 對應的時間早）：D 不動、不刪；今天的新訊息照算
        self.write(self.claude_file(), claude_assistant("b", T0 + DAY, inp=2, out=0))
        self.scan(now=T0 + DAY + 60)
        self.assertEqual(self.cutoff(), "2026-06-26")
        # 倒退 10 天：D 不動，副本不重算
        self.write(self.claude_file(OTHER), claude_assistant("a", T0, inp=1, out=0))
        self.scan(now=T0 - 10 * DAY)
        self.assertEqual(self.cutoff(), "2026-06-26")
        self.assertEqual(self.counted(), {"claude": 3})

    def test_clock_ahead_for_many_runs_moves_the_cutoff_a_few_days(self):
        """時鐘被設到一年後、維持 8 小時（96 輪）：每個日期最多前進兩天（不是每輪）；改回後新訊息照算（總檢查 F-01）。"""
        self.prime(self.path)
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.scan()
        for i in range(96):
            self.scan(now=T0 + 400 * DAY + i * 300)
        self.assertEqual(self.cutoff(), "2026-06-28")  # 21:33 開始的 8 小時跨過一次午夜：兩個日期各兩天
        self.write(self.claude_file(), claude_assistant("b", T0 + DAY, inp=10, out=0))
        self.scan(now=T0 + DAY + 3600)
        for d in range(1, 4):
            self.write(self.claude_file(), claude_assistant(f"c{d}", T0 + (d + 1) * DAY, inp=100, out=0))
            self.scan(now=T0 + (d + 1) * DAY + 3600)
        self.assertEqual(self.counted(), {"claude": 311})
        self.assertEqual(self.cutoff(), "2026-06-28")  # 只進不退，等目標追上

    def test_cutoff_never_passes_the_newest_message(self):
        """升級那一輪時鐘剛好超前一年：D 不超過去重表裡最新的日期，不會跑到未來；時鐘改回後新訊息照算、
        舊訊息的副本不重複計入（總檢查 F-01、審查 C-01）。"""
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.scan_before_seen_window()
        self.scan(now=T0 + 400 * DAY)
        self.assertEqual(self.cutoff(), "2026-09-21")
        self.write(self.claude_file(), claude_assistant("b", T0 + DAY, inp=10, out=0))
        self.write(self.claude_file(OTHER), claude_assistant("a", T0, inp=1, out=0))  # --resume 的副本
        self.scan(now=T0 + DAY + 3600)
        self.assertEqual(self.counted(), {"claude": 11})
        self.assertEqual(self.cutoff(), "2026-09-21")

    def test_cutoff_catches_up_after_the_collector_stopped(self):
        """收集器停了 30 天：恢復後每天前進兩天，落差每天縮小一天，30 天後回到「今天往前 90 天」（審查 C-02）。"""
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.scan()
        self.assertEqual(self.cutoff(), "2026-06-24")
        for d in range(31, 62):
            self.write(self.claude_file(), claude_assistant(f"m{d}", T0 + d * DAY, inp=1, out=0))
            self.scan(now=T0 + d * DAY + 3600)
        with self.db() as c:
            self.assertEqual(self.cutoff(), history.local_day(T0 + 61 * DAY + 3600 - token_stats.SEEN_DAYS * DAY))
            prune_before = (date.fromisoformat(self.cutoff()) - timedelta(days=1)).isoformat()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM seen_ids WHERE day < ?", (prune_before,)).fetchone()[0], 0)
        self.assertEqual(self.counted(), {"claude": 32})

    def test_codex_rewrite_across_the_window_keeps_old_days(self):
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 120 * DAY, inp=1000, out=0),
                   codex_count(T0, inp=1500, out=0))
        self.scan()  # 首次掃描：不略過，兩段都計入
        self.assertEqual(self.counted(), {"codex": 1500})
        self.assertEqual(self.cutoff(), "2026-06-24")
        with self.db() as c:  # T0 − 120 天的帳本列已刪
            self.assertEqual(c.execute("SELECT COUNT(*) FROM file_tokens WHERE day < '2026-06-23'").fetchone()[0], 0)
        old_day = self.table("daily_tokens")[0]
        # 改寫（同樣內容、mtime 倒退 → 重算）：只扣 D 以後的帳本；舊事件重讀時略過，舊日子的數字不動
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 120 * DAY, inp=1000, out=0),
                   codex_count(T0, inp=1500, out=0), mode="w")
        os.utime(self.codex_file(), (T0 - DAY, T0 - DAY))
        self.scan()
        self.scan()
        self.assertEqual(self.counted(), {"codex": 1500})
        self.assertEqual(self.table("daily_tokens")[0], old_day)
        self.assertEqual(self.records()["total_tokens"][0], 1500)

    def test_leftover_old_ledger_rows_are_not_subtracted(self):
        """分段刪除還沒刪到的舊帳本列：改寫該檔時不能扣掉（那些事件不會再加回來）。"""
        self.prime(self.path)
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=50, out=0))
        self.scan()
        with self.db() as c:
            fk = c.execute("SELECT file_key FROM file_tokens").fetchone()[0]
            c.execute("INSERT INTO file_tokens (file_key, day, hour, model, input_tokens, cache_write_tokens,"
                      " cache_read_tokens, output_tokens, reasoning_tokens) VALUES (?, '2026-05-01', 0, 'gpt-6.1-sol',"
                      " 999, 0, 0, 0, 0)", (fk,))
            c.commit()
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=50, out=0), mode="w")
        os.utime(self.codex_file(), (T0 - DAY, T0 - DAY))
        self.scan()
        self.assertEqual(self.counted(), {"codex": 50})
        self.assertEqual(self.records()["total_tokens"][0], 50)

    def test_upgrade_prunes_existing_rows_in_chunks(self):
        self.write(self.claude_file(), *[claude_assistant(f"o{i}", T0 - 200 * DAY + i, inp=1, out=0) for i in range(12)],
                   claude_assistant("n", T0, inp=1, out=0))
        self.scan_before_seen_window()
        totals = self.snapshot()
        with mock.patch.object(token_stats, "SEEN_PRUNE_ROWS", 5):
            counts = []
            for _ in range(4):
                self.scan()
                with self.db() as c:
                    counts.append(c.execute("SELECT COUNT(*) FROM seen_ids").fetchone()[0])
        self.assertEqual(counts, [8, 3, 1, 1])
        self.assertEqual(self.snapshot(), totals)

    def test_first_scan_counts_the_whole_history(self):
        self.write(self.claude_file(), claude_assistant("old", T0 - 200 * DAY, inp=100, out=0),
                   claude_assistant("new", T0, inp=1, out=0))
        self.scan()
        self.assertEqual(self.records()["total_tokens"][0], 101)
        self.assertEqual(self.cutoff(), "2026-06-24")
        with self.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT id FROM seen_ids")], ["new"])

    def test_rescan_from_the_app_rebuilds_the_whole_history(self):
        self.write(self.claude_file(), claude_assistant("old", T0 - 200 * DAY, inp=100, out=0),
                   claude_assistant("new", T0, inp=1, out=0))
        self.scan()
        # 舊版 App 的「清除並重新掃描」：清空統計、去重表與掃描進度，刪 first_scan_done，但留著略過界
        with self.db() as c:
            for table in ("daily_tokens", "hourly_tokens", "records", "record_days", "record_days_cached",
                          "scan_state", "seen_ids", "seen_tasks", "file_tokens"):
                c.execute(f"DELETE FROM {table}")
            c.execute("DELETE FROM meta WHERE key IN ('first_scan_progress', 'first_scan_done')")
            c.commit()
        self.scan()
        self.assertEqual(self.records()["total_tokens"][0], 101)
        self.assertEqual(self.cutoff(), "2026-06-24")

    def test_tasks_started_before_the_cutoff_are_skipped(self):
        self.prime(self.path)
        old_start = int(datetime(2026, 6, 23, 23, tzinfo=TAIPEI).timestamp())
        self.write(self.codex_file(), codex_turn(), codex_task("t-old", old_start, old_start + 7200),
                   codex_task("t-new", T0, T0 + 60))
        self.scan()
        with self.db() as c:
            self.assertEqual(c.execute("SELECT SUM(task_count), SUM(task_seconds) FROM daily_tokens").fetchone(), (1, 60))

    # 以下是審查 C-01～C-03：Codex 重算分成幾輪讀時略過界前進、並行收集器、改時區
    def on_cutoff_day(self):
        return int(datetime(2026, 6, 24, 12, tzinfo=TAIPEI).timestamp())  # 略過界 D 當天

    def rewrite(self, *lines, mtime=T0 - DAY):
        """改寫（mtime 倒退）：Codex 會扣掉這個檔案的帳本、從頭重算"""
        self.write(self.codex_file(), *lines, mode="w")
        os.utime(self.codex_file(), (mtime, mtime))

    def file_state(self):
        with self.db() as c:
            row = c.execute("SELECT state FROM scan_state WHERE file_key LIKE 'codex%'").fetchone()  # 只有一個 Codex 檔
        return json.loads(row[0]) if row and row[0] else {}

    def test_codex_recount_split_across_runs_while_the_cutoff_advances(self):
        """重算的第一輪只讀到 turn_context（帳本已扣、事件還沒重讀），兩輪之間 D 前進一天：
        D 當天的事件仍要補回來（凍結重算開始時的 D，審查 C-01；舊版漏掉 1000）。"""
        self.prime(self.path)
        lines = (codex_turn(), codex_count(self.on_cutoff_day(), inp=1000, out=0), codex_count(T0, inp=1500, out=0))
        self.write(self.codex_file(), *lines)
        self.scan()
        self.assertEqual(self.counted(), {"codex": 1500})
        self.rewrite(*lines)
        result = self.scan(budget=token_stats.Budget(bytes_left=len(lines[0]) + 1), now=T0 + 2 * DAY)
        self.assertFalse(result.done)
        self.assertEqual(self.cutoff(), "2026-06-25")
        self.assertEqual(self.file_state().get("cutoff"), "2026-06-24")
        for _ in range(2):
            self.scan(now=T0 + 3 * DAY)
        self.assertEqual(self.counted(), {"codex": 1500})
        self.assertEqual(self.records()["total_tokens"][0], 1500)
        self.assertNotIn("cutoff", self.file_state())  # 讀到檔尾就放開

    def test_codex_recount_split_across_the_upgrade_run(self):
        """升級前（沒有略過界）計入的舊事件：升級那一輪剛好在重算中途設定 D，舊事件仍照原樣補回（審查 C-01）。"""
        lines = (codex_turn(), codex_count(T0 - 120 * DAY, inp=1000, out=0), codex_count(T0, inp=1500, out=0))
        self.write(self.codex_file(), *lines)
        self.scan_before_seen_window()
        self.assertIsNone(self.cutoff())
        self.assertEqual(self.counted(), {"codex": 1500})
        self.rewrite(*lines)
        self.scan(budget=token_stats.Budget(bytes_left=len(lines[0]) + 1), now=T0 + DAY)
        self.assertEqual(self.cutoff(), "2026-06-24")
        self.assertEqual(self.file_state().get("cutoff"), "")  # 凍結為「不設界」
        for _ in range(2):
            self.scan(now=T0 + DAY)
        self.assertEqual(self.counted(), {"codex": 1500})

    def test_rewrite_again_during_a_split_recount(self):
        """分輪重算還沒讀完又被改寫：以新的 D 重新凍結，結果和以目前的 D 一次讀完最後的內容相同。"""
        self.prime(self.path)
        on_d = self.on_cutoff_day()
        self.write(self.codex_file(), codex_turn(), codex_count(on_d, inp=1000, out=0), codex_count(T0, inp=1500, out=0))
        self.scan()
        self.rewrite(codex_turn(), codex_count(on_d, inp=400, out=0), codex_count(T0, inp=900, out=0))
        self.scan(budget=token_stats.Budget(bytes_left=len(codex_turn()) + 1), now=T0 + 2 * DAY)
        self.rewrite(codex_turn(), codex_count(on_d, inp=300, out=0), codex_count(T0, inp=700, out=0), mtime=T0 - 2 * DAY)
        for _ in range(2):
            self.scan(now=T0 + 3 * DAY)
        self.assertEqual(self.cutoff(), "2026-06-26")
        # 第二次改寫時的 D（06-25）以前的 06-24 只接上累計值、不計入：T0 那筆是 700 − 300
        self.assertEqual(self.counted(), {"codex": 400})
        self.assertNotIn("cutoff", self.file_state())

    def test_events_appended_after_a_recount_use_the_current_cutoff(self):
        """凍結只到讀完為止：之後附加、日期早於目前 D 的事件照樣略過。"""
        self.prime(self.path)
        self.write(self.codex_file(), codex_turn(), codex_count(T0, inp=100, out=0))
        self.scan()
        self.write(self.codex_file(), codex_count(T0 - 100 * DAY, inp=300, out=0))
        self.scan()
        self.assertEqual(self.counted(), {"codex": 100})

    def test_concurrent_collector_advances_the_cutoff_twice(self):
        """A 開始掃描後，另一個收集器跑了兩輪（D 06-24 → 06-26，刪掉 day < 06-25 的去重列）：
        A 不能用舊的 D 把副本裡的同一則訊息再算一次，也不能把 D 寫回較早的日期（審查 C-02）。"""
        self.prime(self.path)
        on_d = self.on_cutoff_day()
        self.write(self.claude_file(), claude_assistant("x", on_d, inp=100, out=0))
        self.scan()
        self.write(self.claude_file(OTHER), claude_assistant("x", on_d, inp=100, out=0))  # --resume 的副本
        original = history._transaction
        other_ran = []

        @contextmanager
        def racing(conn):
            if not other_ran:
                other_ran.append(True)
                empty = Path(self.dir.name) / "empty-b"
                for later in (T0 + 2 * DAY, T0 + 3 * DAY):
                    with redirect_stderr(io.StringIO()):
                        token_stats.run(self.path, {"claude": empty / "claude", "codex": empty / "codex"}, now=later)
            with original(conn):
                yield

        with mock.patch.object(history, "_transaction", racing):
            self.scan(now=T0 + DAY)
        self.assertTrue(other_ran)
        self.assertEqual(self.counted(), {"claude": 100})
        self.assertEqual(self.cutoff(), "2026-06-26")

    def test_clear_and_rescan_during_a_run_does_not_mark_the_first_scan_done(self):
        """App 的「清除並重新掃描」落在一輪中間（交易外判斷檔案沒變之後、最後一個交易之前）：這一輪不能標記
        首次掃描完成、不能設略過界，下一輪才會重建完整歷史（Codex 200 天前的紀錄也算回來；總檢查 F-02）。"""
        self.write(self.codex_file(), codex_turn(), codex_count(T0 - 200 * DAY, inp=100, out=0),
                   codex_count(T0, inp=101, out=0))
        self.scan()
        self.assertEqual(self.counted(), {"codex": 101})
        original = history._transaction
        cleared = []

        @contextmanager
        def racing(conn):
            if not cleared:  # 檔案都沒變：第一個交易就是最後一個，App 在它拿到鎖之前清除
                cleared.append(True)
                with self.db() as other:
                    for t in ("daily_tokens", "hourly_tokens", "records", "record_days", "record_days_cached",
                              "scan_state", "seen_ids", "seen_tasks", "file_tokens"):
                        other.execute(f"DELETE FROM {t}")
                    other.execute("DELETE FROM meta WHERE key IN ('first_scan_progress', 'first_scan_done',"
                                  " 'token_bad_lines', 'token_long_lines', 'token_days_from', 'seen_cutoff_day')")
                    other.commit()
            with original(conn):
                yield

        with mock.patch.object(history, "_transaction", racing):
            self.scan(now=T0 + DAY + 300)
        self.assertTrue(cleared)
        with self.db() as c:
            self.assertIsNone(c.execute("SELECT value FROM meta WHERE key = 'first_scan_done'").fetchone())
        self.assertIsNone(self.cutoff())
        self.scan(now=T0 + DAY + 600)
        self.scan(now=T0 + DAY + 900)
        self.assertEqual(self.counted(), {"codex": 101})
        self.assertEqual(self.records()["total_tokens"][0], 101)
        self.assertEqual(self.cutoff(), "2026-06-24")

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "chmod 000 擋不住 Windows 與 root")
    def test_unreadable_file_still_lets_the_first_scan_finish(self):
        """打不開的檔案沒有掃描進度列，但首次掃描照樣完成（ADR-0014 LT-19：下一輪再讀）。"""
        self.write(self.claude_file(), claude_assistant("a", T0, inp=1, out=0))
        self.write(self.claude_file(OTHER), claude_assistant("b", T0, inp=2, out=0))
        os.chmod(self.claude_file(OTHER), 0)
        try:
            self.scan()
        finally:
            os.chmod(self.claude_file(OTHER), 0o600)
        self.assertEqual(self.counted(), {"claude": 1})
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'first_scan_done'").fetchone()[0], "1")

    @unittest.expectedFailure
    def test_timezone_change_then_codex_rewrite(self):
        """已知限制（ADR-0014 第 1 節）：帳本只記當時時區的日期，改時區後重算一個含 D 附近事件的 Codex 檔，
        那幾小時可能多算或少算。需要「改時區＋Codex 改寫 90 天前的紀錄」同時發生，Codex 不改寫舊的 rollout。"""
        west = timezone(timedelta(hours=-7))
        event = int(datetime(2026, 6, 24, 1, tzinfo=timezone.utc).timestamp())  # UTC−7 是 06-23，台北是 06-24
        lines = (codex_turn(), codex_count(event, inp=100, out=0), codex_count(T0, inp=150, out=0))
        self.write(self.codex_file(), *lines)
        with mock.patch.object(system, "local_datetime", lambda ts: datetime.fromtimestamp(ts, west).replace(tzinfo=None)):
            self.scan()
        self.assertEqual(self.cutoff(), "2026-06-24")
        self.rewrite(*lines)
        self.scan()
        self.assertEqual(self.counted(), {"codex": 150})


class FormatChangeTest(TokenStatsTestCase):
    """紀錄格式改變的偵測（ADR-0009 第 9 節）：門檻保守，證據不足時沿用上次的判斷。"""

    def meta(self, key):
        with self.db() as c:
            row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def test_normal_logs_are_not_suspect(self):
        lines = []
        for i in range(60):
            lines += [claude_user(T0 + i * 60), claude_assistant(f"m{i}", T0 + i * 60 + 5, inp=1, out=1)]
        self.write(self.claude_file(), *lines)
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "0")
        scan = json.loads(self.meta("token_format_scan"))
        self.assertEqual((scan["candidates"], scan["bad"], scan["token_lines"]), (120, 0, 60))

    def test_many_unparseable_lines_are_suspect_then_clear(self):
        good = [claude_assistant(f"m{i}", T0 + i, inp=1, out=1) for i in range(80)]
        # 新格式：通過位元組篩選但缺少 message.id／requestId 等必要欄位
        bad = [json.dumps({"type": "assistant", "timestamp": iso(T0 + i), "usage": {"input_tokens": 1}})
               for i in range(30)]
        self.write(self.claude_file(), *good, *bad)
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "1")  # 30／110 ≥ 20%
        # 下一次只有少量新行：證據不足，維持「可能已改變」
        self.write(self.claude_file(), *[claude_assistant(f"n{i}", T0 + 500 + i, inp=1, out=1) for i in range(5)])
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "1")
        # 之後又有足夠的正常紀錄：清除
        self.write(self.claude_file(), *[claude_assistant(f"k{i}", T0 + 900 + i, inp=1, out=1) for i in range(120)])
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "0")

    def test_few_bad_lines_are_below_threshold(self):
        good = [claude_assistant(f"m{i}", T0 + i, inp=1, out=1) for i in range(100)]
        self.write(self.claude_file(), *good, *["not json \"user\""] * 10)
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "0")  # 10／110 < 20%

    def test_lots_of_new_bytes_without_any_token_line_is_suspect(self):
        # 欄位改名之後所有行都通不過位元組篩選：沒有候選行，但新內容很多
        renamed = json.dumps({"kind": "reply", "tokens": {"in": 1}, "pad": "z" * 2000})
        self.write(self.codex_file(), *[renamed] * 40)
        with mock.patch.object(token_stats, "FORMAT_MIN_BYTES", 64 * 1024):
            self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "1")

    def test_skipped_long_lines_do_not_count_as_read(self):
        # 貼上的圖片（base64 的 user 行）超過上限被丟棄、回覆還沒寫進檔案：不是格式改變
        self.write(self.claude_file(), json.dumps({"type": "user", "message": {"content": "z" * (300 * 1024)}}))
        with mock.patch.object(token_stats, "MAX_LINE_BYTES", 64 * 1024), \
                mock.patch.object(token_stats, "SKIP_CHUNK_BYTES", 16 * 1024), \
                mock.patch.object(token_stats, "FORMAT_MIN_BYTES", 256 * 1024):
            self.scan()
        self.assertIsNone(self.meta("token_format_suspect"))

    def test_a_modest_amount_of_normal_logs_clears_the_warning(self):
        bad = [json.dumps({"type": "assistant", "timestamp": iso(T0 + i), "usage": {"input_tokens": 1}})
               for i in range(100)]
        self.write(self.claude_file(), *bad)
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "1")
        lines = []
        for i in range(10):  # 10 個正常的回合（20 行候選）
            lines += [claude_user(T0 + 900 + i * 60), claude_assistant(f"k{i}", T0 + 905 + i * 60, inp=1, out=1)]
        self.write(self.claude_file(), *lines)
        self.scan()
        self.assertEqual(self.meta("token_format_suspect"), "0")

    def test_unfinished_last_line_is_not_counted(self):
        # 還沒寫完的最後一行下次會重讀，這次不算讀取量
        path = self.codex_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'{"kind": "reply", "pad": "' + b"z" * (300 * 1024))
        with mock.patch.object(token_stats, "FORMAT_MIN_BYTES", 256 * 1024):
            self.scan()
        self.assertIsNone(self.meta("token_format_suspect"))

    def test_small_scans_do_not_decide(self):
        self.write(self.claude_file(), claude_assistant("m1", T0, inp=1, out=1))
        self.scan()
        self.assertIsNone(self.meta("token_format_suspect"))

    def test_verdict_function(self):
        c = token_stats.Counters
        self.assertIsNone(token_stats.format_suspect(c(candidate_lines=99, bad_lines=99)))
        self.assertTrue(token_stats.format_suspect(c(candidate_lines=100, bad_lines=20)))
        self.assertFalse(token_stats.format_suspect(c(candidate_lines=100, bad_lines=19, token_lines=81)))
        self.assertTrue(token_stats.format_suspect(c(bytes_read=4 * 1024 * 1024, token_lines=0)))
        self.assertFalse(token_stats.format_suspect(c(bytes_read=4 * 1024 * 1024, token_lines=1)))
        self.assertFalse(token_stats.format_suspect(c(candidate_lines=20, bad_lines=3, token_lines=8)))
        self.assertIsNone(token_stats.format_suspect(c(candidate_lines=20, bad_lines=4, token_lines=8)))
        self.assertIsNone(token_stats.format_suspect(c(candidate_lines=19, token_lines=19)))
        self.assertIsNone(token_stats.format_suspect(c(candidate_lines=30, token_lines=0)))


# MARK: - Codex 壓縮紀錄（.jsonl.zst）


def _zstd_cli() -> str | None:
    for candidate in (shutil.which("zstd"), *system.executable_fallbacks("zstd")):
        if candidate and system.is_launchable(candidate):
            return candidate
    return None


def zstd_compress(data: bytes) -> bytes:
    """測試用的壓縮：標準函式庫（Python 3.14 以上）或 zstd 指令。"""
    module = token_stats._stdlib_zstd()
    if module is not None:
        return module.compress(data)
    return subprocess.run([_zstd_cli(), "-q", "-c"], input=data, capture_output=True, check=True).stdout


class CompressedCodexCases:
    """以 `backend` 解壓（下面的子類別各測一種；這個環境沒有的那種略過）。"""
    backend: str | None = None

    def setUp(self):
        if self.backend is None:
            self.skipTest("這個環境沒有這種 zstd 解壓方式")
        super().setUp()
        patcher = mock.patch.object(token_stats, "zstd_backend", lambda: self.backend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def zst_file(self, rid=ROLLOUT, folder=None):
        return (folder or self.sessions) / f"rollout-2026-09-21T21-33-20-{rid}.jsonl.zst"

    def write_zst(self, path: Path, *lines: str, newline=True, data: bytes | None = None):
        if data is None:
            data = ("\n".join(lines) + ("\n" if newline else "")).encode()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(zstd_compress(data))

    def compress(self, plain: Path, keep=False) -> Path:
        """Codex 的做法：寫一個新的 .jsonl.zst（不同 inode），再刪掉原檔。"""
        target = plain.with_name(plain.name + ".zst")
        self.write_zst(target, data=plain.read_bytes())
        if not keep:
            plain.unlink()
        return target

    def snapshot(self, path=None):
        return [self.table(t, path) for t in ("daily_tokens", "hourly_tokens", "record_days", "record_days_cached")] \
            + [self.records(path)]

    def scan_row(self):
        with self.db() as c:
            return c.execute("SELECT size, offset, state FROM scan_state WHERE file_key LIKE 'codex%'").fetchone()

    def test_compressed_rollout_is_read(self):
        self.write_zst(self.zst_file(), codex_turn(), codex_noise(), codex_record("r1", T0, inp=100, cached=40, out=10),
                       codex_task("turn_1", T0, T0 + 90, 90_000))
        self.assertEqual([(f.key, f.compressed) for f in token_stats.list_files(self.dirs)],
                         [(f"codex:{ROLLOUT}", True)])
        result = self.scan()
        self.assertEqual(result.counters.failed_files, 0)
        self.assertEqual(self.totals("codex"), (60, 0, 40, 10, 0, 1, 90))
        size, offset, state = self.scan_row()
        self.assertEqual(offset, size)  # 讀完：offset 記成壓縮檔的大小，下一輪不再解壓
        self.assertNotIn("zpos", state or "")
        self.scan()
        self.assertEqual(self.totals("codex"), (60, 0, 40, 10, 0, 1, 90))

    def test_last_line_without_newline_is_counted(self):
        self.write_zst(self.zst_file(), codex_turn(), codex_count(T0, inp=100, out=10),
                       codex_count(T0 + 5, inp=300, out=30), newline=False)
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (300, 0, 0, 30))

    def test_compressing_a_read_rollout_counts_once(self):
        """已讀過的 .jsonl 被換成 .jsonl.zst：先扣再重算，數字不變（含略過界以前、不會再加回來的舊日子）。"""
        plain = self.codex_file()
        self.write(plain, codex_turn(), codex_count(T0 - 120 * DAY, inp=1000, out=0),
                   codex_task("old", T0 - 120 * DAY, T0 - 120 * DAY + 50, 50_000),
                   codex_count(T0, inp=1500, out=7), codex_task("new", T0, T0 + 600, 600_000))
        self.scan()
        before = self.snapshot()
        self.assertEqual(self.totals("codex"), (1500, 0, 0, 7, 0, 2, 650))
        self.compress(plain, keep=True)  # 壓縮到一半：兩份都在時讀原檔
        self.assertEqual([f.path for f in token_stats.list_files(self.dirs)], [str(plain)])
        self.scan()
        self.assertEqual(self.snapshot(), before)
        plain.unlink()
        result = self.scan()
        self.assertEqual(result.counters.failed_files, 0)
        self.assertEqual(self.snapshot(), before)
        size, offset, _ = self.scan_row()
        self.assertEqual(offset, size)
        self.scan()
        self.assertEqual(self.snapshot(), before)

    def test_rest_of_a_partly_read_rollout_is_added_after_compression(self):
        """收集器讀過前半、Codex 之後又寫了一些才壓縮：重算後與一次讀完整個檔案相同。"""
        plain = self.codex_file()
        self.write(plain, codex_turn(), codex_count(T0, inp=100, out=10))
        self.scan()
        self.write(plain, codex_count(T0 + 60, inp=400, out=40), codex_task("t", T0, T0 + 60, 60_000))
        fresh = self.fresh((plain, "codex"))
        self.compress(plain)
        self.scan()
        self.assertEqual(self.snapshot(), self.snapshot(fresh))
        self.assertEqual(self.totals("codex"), (400, 0, 0, 40, 0, 1, 60))

    def test_compressed_file_split_across_runs(self):
        lines = [codex_turn()] + [codex_record(f"r{i}", T0 + i, inp=10 * (i + 1), out=1) for i in range(40)]
        self.write_zst(self.zst_file(), *lines)
        result = self.scan(budget=token_stats.Budget(bytes_left=len(lines[1]) * 10))
        self.assertFalse(result.done)
        _, offset, state = self.scan_row()
        self.assertEqual(offset, 0)  # 還沒讀完：解壓後的位置記在 state
        self.assertGreater(json.loads(state)["zpos"], 0)
        for _ in range(10):
            if self.scan(budget=token_stats.Budget(bytes_left=len(lines[1]) * 10)).done:
                break
        self.assertEqual(self.totals("codex")[:4], (sum(10 * (i + 1) for i in range(40)), 0, 0, 40))
        size, offset, state = self.scan_row()
        self.assertEqual(offset, size)
        self.assertNotIn("zpos", state or "")

    def test_broken_compressed_files_do_not_fail_the_scan(self):
        self.write(self.codex_file(), codex_turn(), codex_record("r1", T0, inp=100, out=10))
        broken = self.zst_file(OTHER)
        broken.write_bytes(b"not zstd at all SECRET-PROMPT-TEXT\n")
        result = self.scan()
        self.assertEqual(result.counters.failed_files, 1)
        self.assertEqual(self.totals("codex")[:4], (100, 0, 0, 10))
        output = self.stderr.getvalue()
        self.assertRegex(output, r"略過第 \d+ 個紀錄檔（ZstdError）")
        self.assertNotIn("rollout-", output)
        self.assertNotIn("SECRET", output)
        # 已讀過的原檔被換成截斷的壓縮檔：整個交易回復，數字不變；下一輪再試一次
        before = self.snapshot()
        data = zstd_compress(self.codex_file().read_bytes())
        self.zst_file().write_bytes(data[:-4])
        self.codex_file().unlink()
        broken.unlink()
        result = self.scan()
        self.assertEqual(result.counters.failed_files, 1)
        self.assertEqual(self.snapshot(), before)
        self.zst_file().write_bytes(data)  # 換成完整的檔案（不同大小）後正常重算
        self.scan()
        self.assertEqual(self.snapshot(), before)

    def test_failure_while_skipping_the_read_part_closes_the_decompressor(self):
        """接著讀時丟棄已處理的部分失敗（這裡是記錄的位置比內容長）：解壓器照樣關閉，交易回復（C-02）。"""
        lines = [codex_turn()] + [codex_record(f"r{i}", T0 + i, inp=1, out=1) for i in range(20)]
        self.write_zst(self.zst_file(), *lines)
        self.scan(budget=token_stats.Budget(bytes_left=len(lines[1]) * 5))
        before = self.snapshot()
        with self.db() as c:
            c.execute("UPDATE scan_state SET state = ? WHERE file_key LIKE 'codex%'", (json.dumps({"zpos": 10**9}),))
            c.commit()
        real_close = token_stats._Decompressed.close
        with mock.patch.object(token_stats._Decompressed, "close", autospec=True, side_effect=real_close) as close:
            result = self.scan()
        self.assertEqual(close.call_count, 1)
        self.assertEqual(result.counters.failed_files, 1)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(json.loads(self.scan_row()[2])["zpos"], 10**9)

    def test_skipping_the_read_part_respects_the_time_budget(self):
        """丟棄已處理的部分時時間用完：這一輪不讀、位置不變，之後照常讀完，結果與一次讀完相同（C-01）。"""
        lines = [codex_turn()] + [codex_record(f"r{i}", T0 + i, inp=i + 1, out=1) for i in range(20)]
        self.write_zst(self.zst_file(), *lines)
        self.scan(budget=token_stats.Budget(bytes_left=len(lines[1]) * 5))
        before, zpos = self.snapshot(), json.loads(self.scan_row()[2])["zpos"]

        class Expires(token_stats.Budget):
            """scan() 決定處理這個檔案之後就到時間"""
            calls = 0

            def exhausted(self):
                self.calls += 1
                return self.calls > 1

        real_readline = token_stats._Decompressed.readline
        with mock.patch.object(token_stats._Decompressed, "readline", autospec=True,
                               side_effect=real_readline) as readline:
            result = self.scan(budget=Expires())
        self.assertEqual(readline.call_count, 0)  # 到時間後不再解壓
        self.assertEqual(result.counters.failed_files, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(json.loads(self.scan_row()[2])["zpos"], zpos)
        self.scan()
        self.assertEqual(self.totals("codex")[:4], (sum(range(1, 21)), 0, 0, 20))


class CompressedCodexStdlibTest(CompressedCodexCases, TokenStatsTestCase):
    backend = "stdlib" if token_stats._stdlib_zstd() is not None else None


class CompressedCodexCommandTest(CompressedCodexCases, TokenStatsTestCase):
    backend = _zstd_cli()


class CompressedCodexWithoutDecompressorTest(TokenStatsTestCase):
    def test_compressed_files_are_left_alone(self):
        """找不到解壓方式：壓縮檔不列舉，已讀過的原檔被壓縮後數字不變；個數改變時只記一次日誌。"""
        plain = self.codex_file()
        self.write(plain, codex_turn(), codex_record("r1", T0, inp=100, out=10))
        self.scan()
        target = plain.with_name(plain.name + ".zst")
        target.write_bytes(b"(\xb5/\xfd not read")  # 不會被開啟
        plain.unlink()
        with mock.patch.object(token_stats, "zstd_backend", lambda: None):
            unread: list[str] = []
            self.assertEqual(token_stats.list_files(self.dirs, unread), [])
            self.assertEqual(unread, [f"codex:{ROLLOUT}"])
            self.scan()
            self.scan()
        self.assertEqual(self.totals("codex")[:4], (100, 0, 0, 10))
        self.assertEqual(self.stderr.getvalue().count("沒有讀，找不到解壓方式"), 1)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key = 'codex_zst_unread'").fetchone()[0], "1")


if __name__ == "__main__":
    unittest.main()
