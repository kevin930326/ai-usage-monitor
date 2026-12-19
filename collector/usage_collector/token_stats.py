"""Token 統計（ADR-0009 第 3、4、7 節）：從本機 Claude Code、Codex CLI 與 Antigravity（Gemini，ADR-0023）的
對話紀錄累加每日／每小時的 Token。

隱私（NFR-9）：
- 只列舉 ADR 列出的檔案（一般檔案，不跟隨符號連結）；不讀憑證、設定或其他檔案。
- 逐行先以位元組篩選，解析後立刻只取白名單欄位，其餘丟棄；不保留原始行或整個物件。
- Codex 壓縮過的紀錄（`.jsonl.zst`）由收集器自己開檔（不跟隨連結）後交給標準函式庫或 `zstd` 指令的標準輸入解壓，
  解壓後的內容只在記憶體中逐行處理，不寫進任何檔案（ADR-0009 第 3 節）。
- Antigravity 的對話資料庫以唯讀開啟，只讀 gen_metadata 的用量數字與模型名稱、steps 的建立時間（不讀步驟內容）。
- 資料庫只存數字、時間、服務、正規化後的模型名稱與 ID；`file_key` 只用檔名中的 UUID。
- 日誌只記錄例外的類別名稱與檔案序號，不記錄檔名、路徑、行內容或例外訊息。
"""
from __future__ import annotations

import bisect
import functools
import importlib
import io
import json
import os
import re
import sqlite3
import subprocess
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import history, system
from .log import log
from .paths import CONFIG_PATH, resolve_executable

MAX_LINE_BYTES = 4 * 1024 * 1024
SKIP_CHUNK_BYTES = 1024 * 1024  # 丟棄過長的行時每次讀多少（每段都扣預算）
CHUNK_BYTES = 64 * 1024 * 1024  # 每次執行最多處理的位元組（首次掃描分段）
CHUNK_SECONDS = 15.0
# Claude 任務：提示到第一筆回覆、兩筆回覆之間超過 1 小時沒有動靜（等你核准、等背景工作、離開電腦）時，那整段空檔不算進任務時間
# （使用者 2026-11-26 決定，取代原本「超過 6 小時以 6 小時計」的上限）
TASK_IDLE_SECONDS = 3600
# 任務規則的版本：與資料庫的 meta.task_rules 不同時，Claude 的任務以新規則重算一次（`_start_recount`、`_finish_recount`）
# 3：子代理的活動也算動靜；子代理還在跑時送出的真人訊息不開始新任務（使用者 2026-12-20 決定）
TASK_RULES = "3"
# 重算中有 Claude 主紀錄檔打不開、被換掉或處理失敗時先不換上、下一輪再試；從第一次等起最多等這麼久，
# 之後照樣換上（那個檔案的舊任務和已刪除的紀錄檔一樣原樣保留），權限被改掉的檔案不會讓重算永遠停著（第 3 輪 C-01）
TASK_RECOUNT_WAIT_SECONDS = 3600
LAST_SEEN_REFRESH = 86400  # 沒有變化的檔案一天更新一次 last_seen
# 去重的時間窗（ADR-0014 第 1 節）：本機日期早於略過界 D（meta.seen_cutoff_day）的訊息、回應、任務與 Codex 累計差額
# 不計算也不記錄；D 每次執行最多前進一天到 SEEN_DAYS 天前、只進不退，首次掃描完成前不設定。
# 去重表只留 day >= D − 1 的列（多留一天吸收改時區後同一時間戳算出不同日期），每次最多刪 SEEN_PRUNE_ROWS 列
SEEN_DAYS = 90
SEEN_PRUNE_ROWS = 20_000
SEEN_STEP_DAYS = 2  # 略過界每個本機日期最多前進的天數
SEEN_TABLES = ("seen_ids", "seen_tasks", "file_tokens")
# Claude 任務的組合材料（ADR-0009「任務時間」），和去重表一樣只留時間窗內的列、只有時間與 ID：
# - claude_spans：每個紀錄檔（主對話、子代理檔，主檔裡的 sidechain 行另記一份）有回覆的時段，
#   相鄰兩筆回覆不超過 TASK_IDLE_SECONDS 就算同一段；agent = 1 是子代理
# - claude_segments：主紀錄檔裡每則真人訊息開始的一段：第一則回覆的 ID（任務 ID，段落以它識別）、訊息時間、模型、最後一筆回覆
# - claude_merged：併進前一個任務的段落（它的第一則回覆 ID）與併進的任務：同一段在別的副本裡也不再算成獨立的任務，
#   副本從這段開始、又寫得比原檔久時，新增的回覆延長併進的那個任務
TASK_TABLES = ("claude_spans", "claude_segments", "claude_merged")  # claude_dirty 不分日期、組合完就刪
_TASK_DDL = (
    "CREATE TABLE IF NOT EXISTS claude_spans (file_key TEXT NOT NULL, session TEXT NOT NULL, agent INTEGER NOT NULL,"
    " start INTEGER NOT NULL, end INTEGER NOT NULL, day TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS claude_spans_file ON claude_spans (file_key, start)",
    "CREATE INDEX IF NOT EXISTS claude_spans_session ON claude_spans (session, agent)",
    "CREATE TABLE IF NOT EXISTS claude_segments (file_key TEXT NOT NULL, session TEXT NOT NULL, prompt INTEGER NOT NULL,"
    " task TEXT NOT NULL, model TEXT NOT NULL, last INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY (file_key, task))",
    "CREATE INDEX IF NOT EXISTS claude_segments_session ON claude_segments (session)",
    "CREATE INDEX IF NOT EXISTS claude_segments_task ON claude_segments (task)",
    "CREATE TABLE IF NOT EXISTS claude_merged (id TEXT PRIMARY KEY, target TEXT NOT NULL, day TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS claude_dirty (session TEXT PRIMARY KEY)",
)

PROVIDERS = ("claude", "codex", "gemini")
# 向量順序：input、cache_write、cache_read、output、reasoning（與資料表欄位相同）
TOKEN_FIELDS = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens", "reasoning_tokens")
RECORD_KEYS = ("total_tokens", "best_day_tokens", "longest_task_seconds", "longest_streak_days",
               "total_tokens_cached", "best_day_tokens_cached")

_MODEL_RE = re.compile(r"^(claude-|gpt-|codex-|o[0-9]|gemini-)[a-z0-9._-]*$")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# 檔名只接受固定格式（file_key 會寫進資料庫，不能帶出專案或帳號名稱）：
# Claude 主紀錄 `<uuid>`、同一 session 的舊副本 `<uuid>.orphaned-…`／`<uuid>.superseded-…`、子代理 `agent-<hex>`
_CLAUDE_MAIN = re.compile(r"^(?P<uuid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
                          r"(?:\.(?:orphaned|superseded)-[0-9A-Za-z_]{1,40})?$")
_CLAUDE_SUBAGENT = re.compile(r"^agent-[0-9a-f]{1,64}$")
_DIGITS = {4: re.compile(r"^[0-9]{4}$"), 2: re.compile(r"^[0-9]{2}$")}
# Antigravity：<antigravity>/conversations/<uuid>.db（-wal／-shm 只併入大小與時間，不另外列）
_GEMINI_DB = re.compile(r"^(?P<uuid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.db$")
GEMINI_BATCH_ROWS = 500  # 每個交易最多讀幾筆 gen_metadata

_CLAUDE_NEEDLES = (b'"user"',)
_CODEX_NEEDLES = (b'"token_usage_record"', b'"token_count"', b'"task_started"', b'"task_complete"', b'"turn_context"')
# Codex 會把舊的 rollout 壓縮成 .jsonl.zst（同一個 UUID，原檔刪掉）
CODEX_SUFFIXES = (".jsonl", ".jsonl.zst")
ZSTD_SKIP_BYTES = 1024 * 1024  # 接著讀壓縮檔時，每次丟棄多少已處理過的解壓內容
ZSTD_WAIT_SECONDS = 10  # 讀完 zstd 的輸出後，等它結束的上限


def main_tokens(vec) -> int:
    """顯示用的「Token」主數字 = input + cache_write + output（不含 cache_read、不另加 reasoning）。"""
    return vec[0] + vec[1] + vec[3]


def cached_tokens(vec) -> int:
    """含快取讀取的數字 = input + cache_write + cache_read + output（FR-60，個人紀錄的 *_cached 用）。"""
    return vec[0] + vec[1] + vec[2] + vec[3]


def normalize_model(value) -> str:
    """模型名稱白名單（第二層會上傳）：其他一律記為 other。"""
    if isinstance(value, str) and len(value) <= 64 and _MODEL_RE.match(value):
        return value
    return "other"


def _count(value) -> int:
    # bool 是 int 的子類別，要排除；負數與其他型別當 0
    return value if type(value) is int and value > 0 else 0


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _epoch(value) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _day_hour(ts: int) -> tuple[str, int]:
    # 掃描當下的本機時區（之後改時區不回頭重算）
    local = system.local_datetime(ts)
    return local.date().isoformat(), local.hour


# MARK: - 紀錄資料夾與檔案列舉


def log_dirs(config_path: Path | None = None, environ: Mapping[str, str] = os.environ) -> dict[str, Path]:
    """config.json 的 claude_config_dir／codex_home → 環境變數 → 預設的 ~/.claude、~/.codex。
    Antigravity（~/.gemini/antigravity）只在 enabled_providers 列出 gemini 時才讀（ADR-0022、ADR-0023）。"""
    try:
        config = json.loads((config_path or CONFIG_PATH).read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            config = {}
    except (OSError, ValueError):
        config = {}

    def pick(key: str, env: str, default: str) -> Path:
        value = config.get(key)
        if isinstance(value, str) and value:
            return Path(value).expanduser()
        if environ.get(env):
            return Path(environ[env]).expanduser()
        return Path.home() / default

    dirs = {"claude": pick("claude_config_dir", "CLAUDE_CONFIG_DIR", ".claude"),
            "codex": pick("codex_home", "CODEX_HOME", ".codex")}
    enabled = config.get("enabled_providers")
    if isinstance(enabled, list) and "gemini" in enabled:
        dirs["gemini"] = Path.home() / ".gemini" / "antigravity"
    return dirs


@dataclass
class LogFile:
    provider: str
    key: str
    path: str  # 只留在記憶體中：不寫進資料庫、日誌或輸出
    device: int
    inode: int
    size: int
    mtime: int
    compressed: bool = False  # Codex 的 .jsonl.zst：整檔串流解壓，不能用 offset 接著讀


def _entries(path) -> list[os.DirEntry]:
    try:
        with os.scandir(path) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _is_file(entry: os.DirEntry) -> bool:
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def _subdir(path, name: str) -> str | None:
    for entry in _entries(path):
        if entry.name == name and _is_dir(entry):
            return entry.path
    return None


def _file_key(provider: str, name: str, subagent: bool = False) -> str | None:
    """檔名中的 UUID（或子代理 ID）；格式不符的檔案不讀。"""
    stem = name.removesuffix(".zst").removesuffix(".jsonl")
    if provider == "codex":
        ids = _UUID_RE.findall(stem)
        return "codex:" + ids[-1].lower() if ids else None
    if subagent:
        return f"claude:{stem}" if _CLAUDE_SUBAGENT.match(stem) else None
    return f"claude:{stem}" if _CLAUDE_MAIN.match(stem) else None


def _claude_candidates(root: Path) -> Iterable[tuple[os.DirEntry, bool]]:
    projects = _subdir(root, "projects")
    if projects is None:
        return
    for project in _entries(projects):
        if not _is_dir(project):
            continue
        for entry in _entries(project.path):
            if _is_file(entry) and entry.name.endswith(".jsonl"):
                yield entry, False  # <claude>/projects/*/<uuid>.jsonl（含 .orphaned-／.superseded- 副本）
            elif _is_dir(entry):
                subagents = _subdir(entry.path, "subagents")
                if subagents is None:
                    continue  # tool-results 等其他子資料夾不讀
                for sub in _entries(subagents):
                    if _is_file(sub) and sub.name.endswith(".jsonl"):
                        yield sub, True


def _codex_candidates(root: Path) -> Iterable[tuple[os.DirEntry, bool]]:
    def rollouts(path):
        for entry in _entries(path):
            if _is_file(entry) and entry.name.startswith("rollout-") and entry.name.endswith(CODEX_SUFFIXES):
                yield entry, False

    sessions = _subdir(root, "sessions")
    if sessions is not None:
        for year in _entries(sessions):
            if not (_is_dir(year) and _DIGITS[4].match(year.name)):
                continue
            for month in _entries(year.path):
                if not (_is_dir(month) and _DIGITS[2].match(month.name)):
                    continue
                for day in _entries(month.path):
                    if _is_dir(day) and _DIGITS[2].match(day.name):
                        yield from rollouts(day.path)
    archived = _subdir(root, "archived_sessions")
    if archived is not None:
        yield from rollouts(archived)


def _gemini_files(root: Path) -> Iterable[LogFile]:
    """對話資料庫：大小與時間併入 -wal（WAL 模式下新內容先寫進 -wal，主檔不變）。
    時間用毫秒：SQLite 改寫既有的頁、重用 -wal 時大小可以不變，只能靠時間判斷有沒有變（審查 C-01）。"""
    conversations = _subdir(root, "conversations")
    if conversations is None:
        return
    for entry in _entries(conversations):
        m = _GEMINI_DB.match(entry.name)
        if m is None or not _is_file(entry):
            continue
        try:
            st = system.entry_stat(entry)
        except OSError:
            continue
        size, mtime = st.st_size, st.st_mtime_ns // 1_000_000
        try:
            wal = os.stat(entry.path + "-wal", follow_symlinks=False)
            size, mtime = size + wal.st_size, max(mtime, wal.st_mtime_ns // 1_000_000)
        except OSError:
            pass
        yield LogFile("gemini", "gemini:" + m["uuid"], entry.path, *system.file_identity(st), size, mtime)


def list_files(dirs: Mapping[str, Path], unread: list[str] | None = None) -> list[LogFile]:
    """只回傳 ADR-0009 第 3 節與 ADR-0023 列出的檔案。沒有解壓方式時不列 Codex 的 .jsonl.zst
    （已讀過的原檔被壓縮後，帳本留著、數字不變；之後有了解壓方式再先扣再重算），它們的 file_key 放進 `unread`。"""
    files: dict[str, LogFile] = {}
    can_decompress = zstd_backend() is not None
    if dirs.get("gemini") is not None:
        files.update((f.key, f) for f in _gemini_files(dirs["gemini"]))
    for provider, candidates in (("claude", _claude_candidates(dirs["claude"])),
                                 ("codex", _codex_candidates(dirs["codex"]))):
        for entry, subagent in candidates:
            key = _file_key(provider, entry.name, subagent)
            if key is None:
                continue
            compressed = entry.name.endswith(".zst")
            if compressed and not can_decompress:
                if unread is not None:
                    unread.append(key)
                continue
            try:
                st = system.entry_stat(entry)
            except OSError:
                continue
            if key in files:  # 同名的檔案出現在兩個地方（複製而不是搬移）
                if provider == "codex":
                    # token_count 來源沒有跨檔的 ID 可以去重，兩份都算會重複計入：只算先列到的那份
                    # （sessions 優先；同一資料夾中 .jsonl 排在 .jsonl.zst 前面，壓縮到一半時讀原檔）
                    continue
                key = f"{key}#{st.st_ino}"  # Claude 以訊息 ID 跨檔去重，兩份都讀
            files[key] = LogFile(provider, key, entry.path, *system.file_identity(st), st.st_size, int(st.st_mtime),
                                 compressed)
    # 舊的先處理：首次掃描時第一次計入的日期、任務的先後都與實際順序一致
    return sorted(files.values(), key=lambda f: (f.mtime, f.key))


# MARK: - 加總


@dataclass
class Totals:
    """一次處理（一個檔案的一段）中累積的變化，最後一次寫進資料庫。"""
    device_id: str
    now: int
    buckets: dict = field(default_factory=dict)  # (provider, day, hour, model) → [5 tokens, tasks, seconds, longest]
    ledger: dict = field(default_factory=dict)  # Codex：(day, hour, model) → 5 tokens
    total: dict = field(default_factory=dict)  # provider → 主數字的變化（records.total_tokens）
    total_cached: dict = field(default_factory=dict)  # provider → 含快取讀取的變化（records.total_tokens_cached）
    longest: dict = field(default_factory=dict)  # provider → (seconds, day)
    seen_cutoff: str | None = None  # 略過界 D；None 時不略過（首次掃描）
    recount_from: str | None = None  # Claude 任務重算中（meta.task_recount_from）：新任務先記在 task_recount
    task_keys: set = field(default_factory=set)  # 併掉了任務的（日期、小時、模型）：寫入後重算那裡的最長任務

    def too_old(self, ts: int) -> bool:
        """這個時間點的本機日期早於略過界：不計算也不記錄（它的去重列可能已經刪了，算了會重複）。"""
        return self.seen_cutoff is not None and _day_hour(ts)[0] < self.seen_cutoff

    def add(self, provider: str, day: str, hour: int, model: str, vec=(0, 0, 0, 0, 0),
            tasks: int = 0, seconds: int = 0, longest: int = 0, ledger: bool = False) -> None:
        b = self.buckets.setdefault((provider, day, hour, model), [0] * 8)
        for i, v in enumerate(vec):
            b[i] += v
        b[5] += tasks
        b[6] += seconds
        b[7] = max(b[7], longest)
        if ledger:
            led = self.ledger.setdefault((day, hour, model), [0] * 5)
            for i, v in enumerate(vec):
                led[i] += v
        self.total[provider] = self.total.get(provider, 0) + main_tokens(vec)
        self.total_cached[provider] = self.total_cached.get(provider, 0) + cached_tokens(vec)
        if longest > self.longest.get(provider, (0, None))[0]:
            self.longest[provider] = (longest, day)

    def flush(self, conn: sqlite3.Connection, file_key: str | None, cutoffs: tuple[str, str]) -> None:
        daily_cutoff, hourly_cutoff = cutoffs
        cols = ", ".join(TOKEN_FIELDS)
        # 個人紀錄用的每日數字（主數字、含快取讀取）：不套用保留期間（超過保留期間的舊紀錄也算進單日最高與連續天數）
        for table, measure in (("record_days", main_tokens), ("record_days_cached", cached_tokens)):
            record_days: dict[tuple[str, str], int] = {}
            for (provider, day, _, _), b in self.buckets.items():
                record_days[(day, provider)] = record_days.get((day, provider), 0) + measure(b)
            for (day, provider), delta in record_days.items():
                if delta > 0:
                    conn.execute(f"INSERT INTO {table} (day, provider, tokens) VALUES (?, ?, ?)"
                                 " ON CONFLICT (day, provider) DO UPDATE SET tokens = tokens + excluded.tokens",
                                 (day, provider, delta))
                elif delta < 0:
                    conn.execute(f"UPDATE {table} SET tokens = max(0, tokens + ?) WHERE day = ? AND provider = ?",
                                 (delta, day, provider))
        sets = ", ".join(f"{c} = max(0, {c} + excluded.{c})" for c in TOKEN_FIELDS + ("task_count", "task_seconds"))
        for (provider, day, hour, model), b in self.buckets.items():
            values = [max(0, v) for v in b[:7]] + [b[7], self.now]
            for table, key_cols, key_vals, cutoff in (
                    ("daily_tokens", "device_id, day, provider, model", [self.device_id, day, provider, model], daily_cutoff),
                    ("hourly_tokens", "device_id, day, hour, provider, model",
                     [self.device_id, day, hour, provider, model], hourly_cutoff)):
                if day < cutoff:
                    continue  # 已超過保留期間（首次掃描讀到的舊紀錄）：只計入 records
                if min(b[:7]) < 0:
                    # 扣除（Codex 重算）：只更新既有的列，不新增
                    conn.execute(
                        f"UPDATE {table} SET " + ", ".join(
                            f"{c} = max(0, {c} + ?)" for c in TOKEN_FIELDS + ("task_count", "task_seconds"))
                        + ", updated_at = ? WHERE " + " AND ".join(f"{k.strip()} = ?" for k in key_cols.split(",")),
                        [*b[:7], self.now, *key_vals])
                    continue
                conn.execute(
                    f"INSERT INTO {table} ({key_cols}, {cols}, task_count, task_seconds, longest_task_seconds, updated_at)"
                    f" VALUES ({', '.join('?' * (len(key_vals) + 9))})"
                    f" ON CONFLICT ({key_cols}) DO UPDATE SET {sets},"
                    " longest_task_seconds = max(longest_task_seconds, excluded.longest_task_seconds),"
                    " updated_at = excluded.updated_at",
                    [*key_vals, *values])
        if file_key is not None:
            for (day, hour, model), led in self.ledger.items():
                conn.execute(
                    f"INSERT INTO file_tokens (file_key, day, hour, model, {cols}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    f" ON CONFLICT (file_key, day, hour, model) DO UPDATE SET "
                    + ", ".join(f"{c} = {c} + excluded.{c}" for c in TOKEN_FIELDS),
                    [file_key, day, hour, model, *led])
        for base, totals in (("total_tokens", self.total), ("total_tokens_cached", self.total_cached)):
            for provider, delta in totals.items():
                if not delta:
                    continue
                for key in (base, f"{base}:{provider}"):
                    conn.execute("INSERT INTO records (key, value, day) VALUES (?, max(0, ?), NULL)"
                                 " ON CONFLICT (key) DO UPDATE SET value = max(0, value + excluded.value)"
                                 if delta > 0 else
                                 "UPDATE records SET value = max(0, value + ?) WHERE key = ?",
                                 (key, delta) if delta > 0 else (delta, key))
        for provider, (seconds, day) in self.longest.items():
            for key in ("longest_task_seconds", f"longest_task_seconds:{provider}"):
                _raise_record(conn, key, seconds, day)
        self.buckets.clear()
        self.ledger.clear()
        self.total.clear()
        self.total_cached.clear()
        self.longest.clear()


def _raise_record(conn: sqlite3.Connection, key: str, value: int, day: str | None) -> None:
    """個人紀錄只會變大（不隨保留期間刪除）；同樣大時記最早的那天（與讀取順序無關）。"""
    conn.execute("INSERT INTO records (key, value, day) VALUES (?, ?, ?)"
                 " ON CONFLICT (key) DO UPDATE SET value = excluded.value, day = excluded.day"
                 " WHERE excluded.value > records.value"
                 " OR (excluded.value = records.value AND excluded.day < records.day)", (key, value, day))


def _count_id(conn: sqlite3.Connection, totals: Totals, provider: str, msg_id: str, ts: int, model: str,
              vec, file_key: str | None = None, deltas: bool = True) -> None:
    """以 seen_ids 去重。第一次計入時記下歸屬（日期、小時、模型）與數值；之後再看到同一 ID 時，
    每個欄位都不小於已計入值才把差額加到第一次的歸屬（串流被切在兩次掃描之間）；否則忽略。"""
    if totals.too_old(ts):
        return
    row = conn.execute(f"SELECT day, hour, model, {', '.join(TOKEN_FIELDS)} FROM seen_ids"
                       " WHERE provider = ? AND id = ?", (provider, msg_id)).fetchone()
    ledger = provider == "codex"
    if row is None:
        day, hour = _day_hour(ts)
        conn.execute(f"INSERT INTO seen_ids (provider, id, day, hour, model, {', '.join(TOKEN_FIELDS)}, file_key)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (provider, msg_id, day, hour, model, *vec, file_key))
        totals.add(provider, day, hour, model, vec, ledger=ledger)
        return
    if not deltas:
        return
    old = row[3:]
    if any(n < o for n, o in zip(vec, old)) or tuple(vec) == tuple(old):
        return
    delta = [n - o for n, o in zip(vec, old)]
    conn.execute(f"UPDATE seen_ids SET {', '.join(f'{c} = ?' for c in TOKEN_FIELDS)} WHERE provider = ? AND id = ?",
                 (*vec, provider, msg_id))
    totals.add(provider, row[0], row[1], row[2], delta, ledger=ledger)


def _count_task(conn: sqlite3.Connection, totals: Totals, provider: str, task_id: str, start: int,
                model: str, seconds: int) -> None:
    """以 seen_tasks 去重；同一任務之後變長（跨兩次掃描）時補上差額。任務歸到開始的那天與小時。"""
    if totals.too_old(start):
        return
    seconds = max(0, seconds)
    if provider == "claude" and totals.recount_from is not None:
        # 重算中：記在暫存表，讀完所有紀錄檔才一次換上（`_finish_recount`），期間顯示的數字不變
        day, hour = _day_hour(start)
        if day < totals.recount_from:
            return
        conn.execute("INSERT INTO task_recount (id, day, hour, model, seconds) VALUES (?, ?, ?, ?, ?)"
                     " ON CONFLICT (id) DO UPDATE SET seconds = max(seconds, excluded.seconds)",
                     (task_id, day, hour, model, seconds))
        return
    row = conn.execute("SELECT day, hour, model, seconds FROM seen_tasks WHERE provider = ? AND id = ?",
                       (provider, task_id)).fetchone()
    if row is None:
        day, hour = _day_hour(start)
        conn.execute("INSERT INTO seen_tasks (provider, id, day, hour, model, seconds) VALUES (?, ?, ?, ?, ?, ?)",
                     (provider, task_id, day, hour, model, seconds))
        totals.add(provider, day, hour, model, tasks=1, seconds=seconds, longest=seconds)
    elif seconds > row[3]:
        conn.execute("UPDATE seen_tasks SET seconds = ? WHERE provider = ? AND id = ?", (seconds, provider, task_id))
        totals.add(provider, row[0], row[1], row[2], seconds=seconds - row[3], longest=seconds)


# MARK: - Claude 任務的組合（ADR-0009「任務時間」）


def _is_agent(f: LogFile) -> bool:
    return f.key.startswith("claude:agent-")


_SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _session(f: LogFile) -> str | None:
    """紀錄檔所屬的工作階段：主紀錄檔是檔名的 UUID（副本的 .orphaned-…、#inode 不算），
    子代理檔是它所在的 <工作階段>/subagents/ 的上一層資料夾名稱。不是 UUID 時為 None：那個名稱可能是專案或
    帳號名稱，不存進資料庫，那個子代理檔也不拿來組合任務（Token 照算；審查 C-02）"""
    name = Path(f.path).parent.parent.name if _is_agent(f) else f.key.removeprefix("claude:")[:36]
    return name if _SESSION_ID.match(name) else None


def _extend_span(st: FileState, name: str, ts: int) -> None:
    """把一筆回覆併進記在 state 的目前時段；離它超過 TASK_IDLE_SECONDS 時另開一段（原本那段先放進 `spans`，
    讀完時一起寫入）。時段寫入時會和資料庫裡相鄰的時段合併，所以順序錯亂的行也一樣。"""
    cur = st.state.get(name)
    if isinstance(cur, list) and len(cur) == 2 and cur[0] - TASK_IDLE_SECONDS <= ts <= cur[1] + TASK_IDLE_SECONDS:
        st.state[name] = [min(cur[0], ts), max(cur[1], ts)]
        return
    if isinstance(cur, list) and len(cur) == 2:
        st.state.setdefault("spans", []).append([name, *cur])
    st.state[name] = [ts, ts]


def _save_span(conn: sqlite3.Connection, totals: Totals, file_key: str, session: str, agent: bool,
               start: int, end: int) -> None:
    """寫入一個時段，和同一個檔案裡相距不超過 TASK_IDLE_SECONDS 的時段合併成一段（重讀同一段也不會重複）。"""
    if totals.too_old(end):
        return
    while True:
        rows = conn.execute("SELECT rowid, start, end FROM claude_spans WHERE file_key = ? AND start <= ? AND end >= ?",
                            (file_key, end + TASK_IDLE_SECONDS, start - TASK_IDLE_SECONDS)).fetchall()
        if not rows:
            break
        start, end = min(start, *(r[1] for r in rows)), max(end, *(r[2] for r in rows))
        conn.executemany("DELETE FROM claude_spans WHERE rowid = ?", ((r[0],) for r in rows))
    conn.execute("INSERT INTO claude_spans (file_key, session, agent, start, end, day) VALUES (?, ?, ?, ?, ?, ?)",
                 (file_key, session, int(agent), start, end, _day_hour(start)[0]))


def _save_segment(conn: sqlite3.Connection, totals: Totals, st: FileState, session: str | None, f: LogFile) -> None:
    """把 state 裡目前的段落（有回覆了才有）寫入 claude_segments；同一段再寫只更新最後一筆回覆。"""
    prompt, task, model, last = (st.state.get(k) for k in ("prompt", "task", "model", "last"))
    if not (type(prompt) is int and isinstance(task, str) and isinstance(model, str) and type(last) is int) \
            or session is None or totals.too_old(prompt):
        return
    conn.execute("INSERT INTO claude_segments (file_key, session, prompt, task, model, last, day)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (file_key, task) DO UPDATE SET last = max(last, excluded.last)",
                 (f.key, session, prompt, task, model, last, _day_hour(prompt)[0]))


def _claude_done(conn: sqlite3.Connection, totals: Totals, st: FileState, f: LogFile) -> None:
    """一個 Claude 紀錄檔這次讀完了（或預算用完）：寫入段落與活動時段，並把它的工作階段標記成要重新組合
    （這次掃描最後、每個工作階段一次：`_assemble_sessions`）。子代理檔變了也要：它的活動可能讓主對話裡的訊息
    改成「插話」、讓空檔不再算空檔。標記存在資料庫裡，中途中斷時下一輪照樣組合。"""
    session, agent = _session(f), _is_agent(f)
    if session is None:
        st.state.pop("spans", None)
        return
    _save_segment(conn, totals, st, session, f)
    for item in [*st.state.pop("spans", []), *(
            [n, *st.state[n]] for n in ("span", "side") if isinstance(st.state.get(n), list))]:
        if isinstance(item, list) and len(item) == 3 and type(item[1]) is int and type(item[2]) is int:
            name, start, end = item
            _save_span(conn, totals, f.key + ("#side" if name == "side" else ""), session,
                       agent or name == "side", start, end)
    conn.execute("INSERT OR IGNORE INTO claude_dirty (session) VALUES (?)", (session,))


def _assemble_sessions(conn: sqlite3.Connection, now: int, cutoffs: tuple[str, str], budget: Budget) -> tuple[int, int]:
    """重新組合有變動的工作階段的任務，每個工作階段一個交易（和讀檔一樣以資料庫目前的略過界與重算狀態為準）。
    和讀檔共用時間預算（審查 C-03）：用完時剩下的留著標記，下一輪再組合。回傳（失敗、還沒組合）的工作階段數；
    失敗的交易回復、標記留著，下一輪再試。"""
    device_id = history.meta(conn, "device_id") or ""
    failed = 0
    sessions = conn.execute("SELECT session FROM claude_dirty").fetchall()
    for index, (session,) in enumerate(sessions, 1):
        if time.monotonic() >= budget.deadline:
            return failed, len(sessions) - index + 1
        try:
            with history._transaction(conn):
                if conn.execute("DELETE FROM claude_dirty WHERE session = ?", (session,)).rowcount == 0:
                    continue  # 另一個收集器剛組合過
                totals = Totals(device_id, now)
                totals.seen_cutoff = history.meta(conn, "seen_cutoff_day")
                totals.recount_from = history.meta(conn, "task_recount_from")
                keys = [r[0] for r in conn.execute("SELECT DISTINCT file_key FROM claude_segments WHERE session = ?",
                                                    (session,)).fetchall()]
                # 一個檔案新併掉的段落會影響同一個工作階段的其他檔案（副本）：組合到沒有新的合併為止
                for _ in range(len(keys) + 1):
                    before = conn.execute("SELECT count(*) FROM claude_merged").fetchone()[0]
                    for key in keys:
                        _assemble_tasks(conn, totals, key, session)
                    if len(keys) == 1 or conn.execute("SELECT count(*) FROM claude_merged").fetchone()[0] == before:
                        break
                totals.flush(conn, None, cutoffs)
                if totals.task_keys:
                    _refresh_longest(conn, totals)
        except sqlite3.DatabaseError:
            raise
        except Exception as e:
            failed += 1  # 和讀檔一樣不記錄工作階段 ID 或例外訊息
            log(f"Token 統計略過第 {index} 個工作階段的任務（{type(e).__name__}）")
    return failed, 0


def _blocks(spans, gap: int) -> tuple[list[list[int]], list[int]]:
    """把時段合併成依時間排序、互不重疊的區塊（相距不超過 `gap` 的也併在一起），回傳區塊與各區塊的開始時間
    （給 bisect 用：每個任務只看落在它範圍內的區塊，不必每次重新排序、比對全部時段；審查 C-03）。"""
    blocks: list[list[int]] = []
    for s, e in sorted(spans):
        if blocks and s - blocks[-1][1] <= gap:
            blocks[-1][1] = max(blocks[-1][1], e)
        else:
            blocks.append([s, e])
    return blocks, [b[0] for b in blocks]


def _inside(blocks: list[list[int]], starts: list[int], ts: int) -> bool:
    """`ts` 落在某個區塊中間（開始早於它、結束晚於它）"""
    i = bisect.bisect_left(starts, ts) - 1
    return i >= 0 and blocks[i][1] > ts


def _idle(start: int, end: int, blocks: list[list[int]], starts: list[int]) -> int:
    """[start, end] 之間超過 TASK_IDLE_SECONDS 完全沒有活動（主對話與子代理都沒有回覆）的空檔總長。
    `blocks` 是 `_blocks(…, TASK_IDLE_SECONDS)`：區塊之間的空檔都超過 TASK_IDLE_SECONDS。"""
    idle, cursor = 0, start
    i = max(0, bisect.bisect_right(starts, start) - 1)
    while i < len(blocks) and blocks[i][0] <= end:
        s, e = blocks[i]
        if e >= cursor:
            if s - cursor > TASK_IDLE_SECONDS:
                idle += s - cursor
            cursor = max(cursor, min(e, end))
        i += 1
    if end - cursor > TASK_IDLE_SECONDS:
        idle += end - cursor
    return idle


def _assemble_tasks(conn: sqlite3.Connection, totals: Totals, file_key: str, session: str) -> None:
    """由主紀錄檔的段落與這個工作階段的活動時段組合出任務，計入 seen_tasks（只會變長）。
    - 一則真人訊息送出時，有子代理在它之前就在跑、之後還在跑（某個子代理時段的開始早於它、結束晚於它），
      這則訊息是「插話」：它的段落併進前一個任務，原本算成獨立任務的那筆扣掉（claude_merged 記下，副本也不再算）
    - 任務時間 = 最後一筆回覆 − 第一則訊息 − 其間主對話與子代理都沒有活動、超過 TASK_IDLE_SECONDS 的空檔
    子代理的活動只會增加，所以任務只會合併、變長，不會再拆開或變短，和讀取順序無關。"""
    # 段落以第一則回覆的 ID 識別（時間只到秒，同一秒的兩則訊息也是兩段；第 2 輪 C-02），同一秒的依寫入順序
    segments = conn.execute("SELECT prompt, task, model, last, day FROM claude_segments WHERE file_key = ?"
                            " ORDER BY prompt, rowid", (file_key,)).fetchall()
    if not segments:
        return
    agents = conn.execute("SELECT start, end FROM claude_spans WHERE session = ? AND agent = 1", (session,)).fetchall()
    # 只合併真的重疊的時段（相接的不算：沒有一個子代理跨過交接那一秒；第 3 輪 C-01），
    # 所以「落在某個區塊中間」等於「有子代理的開始早於它、結束晚於它」
    running, running_starts = _blocks(agents, -1)
    activity: dict[tuple[str, ...], tuple[list[list[int]], list[int]]] = {}

    def blocks(*keys: str) -> tuple[list[list[int]], list[int]]:
        """主對話與子代理的活動區塊；副本延長別的檔案裡的任務時，加上那個檔案的時段"""
        if keys not in activity:
            own = [r for k in keys for r in conn.execute(
                "SELECT start, end FROM claude_spans WHERE file_key = ?", (k,)).fetchall()]
            activity[keys] = _blocks(agents + own, TASK_IDLE_SECONDS)
        return activity[keys]

    merged = dict(conn.execute("SELECT id, target FROM claude_merged WHERE id IN"
                               " (SELECT task FROM claude_segments WHERE file_key = ?)", (file_key,)).fetchall())
    groups: list[list] = []
    for prompt, task, model, last, day in segments:
        if not groups and task in merged:
            # 副本從已併掉的段落開始（第 1 輪 C-01、第 2 輪 C-01）：不算成獨立的任務；它比原檔多出來的回覆
            # 延長併進的那個任務（以那個任務開頭的段落與檔案計算）。找不到時略過（它的時間已算在原本的任務裡）
            head = _merge_target(conn, merged[task])
            if head is not None:
                head_prompt, head_task, head_model, head_file = head
                groups.append([head_prompt, head_task, head_model, last, [], head_file])
            continue
        if groups and (task in merged or _inside(running, running_starts, prompt)):
            groups[-1][3] = max(groups[-1][3], last)
            groups[-1][4].append((task, day))
        else:
            groups.append([prompt, task, model, last, [], file_key])  # 開頭、任務 ID、模型、最後回覆、併進來的段落、開頭所在檔案
    for prompt, task, model, last, followers, head_file in groups:
        keys = tuple(dict.fromkeys((file_key, head_file)))
        for follower, day in followers:
            if follower not in merged:
                _merge_task(conn, totals, follower, day, task)
        _count_task(conn, totals, "claude", task, prompt, model, last - prompt - _idle(prompt, last, *blocks(*keys)))


def _merge_target(conn: sqlite3.Connection, target: str) -> tuple[int, str, str, str] | None:
    """併進的任務開頭的段落：（訊息時間、任務 ID、模型、所在檔案）。那個任務後來又併進更早的任務時跟著往前找。"""
    for _ in range(100):
        row = conn.execute("SELECT target FROM claude_merged WHERE id = ?", (target,)).fetchone()
        if row is None:
            break
        target = row[0]
    head = conn.execute("SELECT prompt, task, model, file_key FROM claude_segments WHERE task = ? ORDER BY rowid LIMIT 1",
                        (target,)).fetchone()
    return None if head is None else (head[0], head[1], head[2], head[3])


def _merge_task(conn: sqlite3.Connection, totals: Totals, task_id: str, day: str, target: str) -> None:
    """這個段落併進前一個任務 `target`：記在 claude_merged；已算成獨立任務的那筆從 seen_tasks（重算中是暫存表）扣掉。"""
    conn.execute("INSERT OR IGNORE INTO claude_merged (id, target, day) VALUES (?, ?, ?)", (task_id, target, day))
    if totals.recount_from is not None:
        conn.execute("DELETE FROM task_recount WHERE id = ?", (task_id,))
        return
    old = conn.execute("SELECT day, hour, model, seconds FROM seen_tasks WHERE provider = 'claude' AND id = ?",
                       (task_id,)).fetchone()
    if old is None:
        return
    conn.execute("DELETE FROM seen_tasks WHERE provider = 'claude' AND id = ?", (task_id,))
    totals.add("claude", old[0], old[1], old[2], tasks=-1, seconds=-old[3])
    totals.task_keys.add((old[0], old[1], old[2]))


def _refresh_longest(conn: sqlite3.Connection, totals: Totals) -> None:
    """扣掉併進別的任務的那筆後，那個日期與小時的最長任務以 seen_tasks 重算（只更新既有的列）。"""
    for day, hour, model in totals.task_keys:
        for table, where, args in (("daily_tokens", "", ()), ("hourly_tokens", " AND hour = ?", (hour,))):
            longest = conn.execute("SELECT COALESCE(MAX(seconds), 0) FROM seen_tasks WHERE provider = 'claude'"
                                   f" AND day = ?{where} AND model = ?", (day, *args, model)).fetchone()[0]
            conn.execute(f"UPDATE {table} SET longest_task_seconds = ? WHERE device_id = ? AND day = ?{where}"
                         " AND provider = 'claude' AND model = ?", (longest, totals.device_id, day, *args, model))
    totals.task_keys.clear()


def _ensure_task_tables(conn: sqlite3.Connection) -> None:
    """建立 Claude 任務的組合材料表。App 的「清除並重新掃描」（首次掃描未完成、掃描進度與去重表都是空的）
    不認得這幾張表，在這裡一起清掉，從紀錄重建。平常的一輪（表都在、不用清）不開交易。"""
    tables = (*TASK_TABLES, "claude_dirty")

    def cleared() -> bool:
        return history.meta(conn, "first_scan_done") != "1" and not any(
            conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("scan_state", "seen_ids", "seen_tasks"))

    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if names.issuperset(tables) and not (
            cleared() and any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in tables)):
        return
    with history._transaction(conn):
        for statement in _TASK_DDL:
            conn.execute(statement)
        if cleared():
            for table in tables:
                conn.execute(f"DELETE FROM {table}")


# MARK: - 逐行處理


class _SwitchToRecord(Exception):
    """已用 token_count 的 Codex 檔案出現 token_usage_record：改用 record 從頭重算。"""


@dataclass
class FileState:
    offset: int = 0
    source: str | None = None
    last_total: list | None = None
    state: dict = field(default_factory=dict)
    # 正在丟棄一行過長的紀錄（跨次執行接著丟，不重讀）
    skipping: bool = False

    def state_json(self) -> str | None:
        state = {**self.state, "_skip": 1} if self.skipping else self.state
        return json.dumps(state) if state else None


@dataclass
class Counters:
    bad_lines: int = 0
    long_lines: int = 0
    failed_files: int = 0
    unopened: int = 0  # 打不開或不是列舉到的那一個（被換掉）而沒有處理的檔案
    # 紀錄格式改變的偵測（ADR-0009 第 9 節）：讀了多少位元組、多少行通過位元組篩選、多少行計入了 Token
    bytes_read: int = 0
    candidate_lines: int = 0
    token_lines: int = 0

    def add(self, other: Counters) -> None:
        for name in ("bad_lines", "long_lines", "bytes_read", "candidate_lines", "token_lines"):
            setattr(self, name, getattr(self, name) + getattr(other, name))


# 格式可能已改變的門檻（ADR-0009 第 9 節，保守：寧可晚報，不要誤報）：
# 一次掃描至少 100 行候選、其中 ≥ 20% 無法解析；或讀了 ≥ 4 MB 新內容（不含丟棄的過長行）卻沒有任何一行計入 Token。
# 清除的證據較少就夠：候選 ≥ 20 行、有計入 Token、無法解析 < 20%。都不足時沿用上一次的判斷
FORMAT_MIN_CANDIDATES = 100
FORMAT_CLEAR_CANDIDATES = 20
FORMAT_BAD_RATIO = 0.2
FORMAT_MIN_BYTES = 4 * 1024 * 1024


def format_suspect(c: Counters) -> bool | None:
    """這次掃描是否像是紀錄格式改變了；證據不足時為 None（不改變上次的判斷）。"""
    mostly_bad = c.bad_lines >= c.candidate_lines * FORMAT_BAD_RATIO
    if c.candidate_lines >= FORMAT_MIN_CANDIDATES and mostly_bad:
        return True
    if c.bytes_read >= FORMAT_MIN_BYTES and c.token_lines == 0:
        return True
    if c.candidate_lines >= FORMAT_MIN_CANDIDATES or c.bytes_read >= FORMAT_MIN_BYTES:
        return False
    if c.candidate_lines >= FORMAT_CLEAR_CANDIDATES and c.token_lines > 0 and not mostly_bad:
        return False
    return None


def _claude_line(conn, totals: Totals, st: FileState, line: bytes, counters: Counters, f: LogFile) -> None:
    if not ((b'"assistant"' in line and b'"usage"' in line) or b'"user"' in line):
        return
    counters.candidate_lines += 1
    try:
        obj = json.loads(line)
    except ValueError:
        counters.bad_lines += 1
        return
    if not isinstance(obj, dict):
        counters.bad_lines += 1
        return
    kind = obj.get("type")
    message = _dict(obj.get("message"))
    # 只取白名單欄位，之後不再使用 obj／message
    ts = _epoch(obj.get("timestamp"))
    sidechain = obj.get("isSidechain") is True
    if kind == "assistant":
        usage = message.get("usage")
        msg_id = message.get("id") if isinstance(message.get("id"), str) else obj.get("requestId")
        model = normalize_model(message.get("model"))
        vec = None
        if isinstance(usage, dict):
            vec = (_count(usage.get("input_tokens")), _count(usage.get("cache_creation_input_tokens")),
                   _count(usage.get("cache_read_input_tokens")), _count(usage.get("output_tokens")), 0)
        del obj, message, usage
        if ts is None or vec is None or not isinstance(msg_id, str) or not msg_id or len(msg_id) > 200:
            counters.bad_lines += 1
            return
        counters.token_lines += 1
        _count_id(conn, totals, "claude", msg_id, ts, model, vec)
        if totals.recount_from is not None and not sidechain:
            # 舊規則下以這則回覆為開頭的任務（被切開的一段）：這段紀錄已以新規則重讀，換上時以新的結果取代
            conn.execute("INSERT OR IGNORE INTO task_recount_seen (id)"
                         " SELECT id FROM seen_tasks WHERE provider = 'claude' AND id = ?", (msg_id,))
        # 活動時段：子代理檔與主檔裡的 sidechain 行算子代理（"side"），主對話的回覆另記一份（"span"）
        agent = _is_agent(f)
        _extend_span(st, "side" if sidechain and not agent else "span", ts)
        prompt = st.state.get("prompt")
        if not sidechain and not agent and isinstance(prompt, int):
            # 段落：真人訊息 → 下一則真人訊息之前最後一筆 assistant 行；以第一則回覆的 ID 當任務 ID。
            # 任務由這些段落與活動時段組合而成（讀完這個檔案時的 `_assemble_tasks`）
            st.state.setdefault("task", msg_id)
            st.state.setdefault("model", model)
            last = st.state.get("last")
            st.state["last"] = ts if type(last) is not int else max(last, ts)
    elif kind == "user":
        content = message.get("content")
        # 只判斷是否為 tool_result（型別），不讀文字
        tool_result = isinstance(content, list) and any(
            isinstance(c, dict) and c.get("type") == "tool_result" for c in content)
        meta = obj.get("isMeta") is True
        # 對話壓縮後的摘要（時間戳可能是好幾小時前的）與自動送出的訊息（背景工作完成通知、其他工作階段的事件等）
        # 不是真人提示：不切開任務，否則一個長任務被拆成好幾段。來源只看結構欄位 origin.kind（沒有時用 turnOrigin），不讀文字
        compact_summary = obj.get("isCompactSummary") is True
        agent = _is_agent(f)
        origin = _dict(obj.get("origin")).get("kind")
        if origin is None:
            origin = obj.get("turnOrigin")
        automated = isinstance(origin, str) and origin != "human"
        del obj, message, content
        if ts is not None and not sidechain and not agent and not meta and not tool_result and not compact_summary \
                and not automated:
            _save_segment(conn, totals, st, _session(f), f)
            for key in ("task", "model", "last"):
                st.state.pop(key, None)
            st.state["prompt"] = ts


def _codex_usage(raw) -> list[int] | None:
    if not isinstance(raw, dict):
        return None
    return [_count(raw.get("input_tokens")), _count(raw.get("cached_input_tokens")),
            _count(raw.get("cache_write_input_tokens")), _count(raw.get("output_tokens")),
            _count(raw.get("reasoning_output_tokens"))]


def _codex_vec(raw: list[int]) -> tuple[int, int, int, int, int]:
    """OpenAI 的快取是輸入的子集、推理是輸出的子集（ADR-0009 第 4 節的正規化）。"""
    inp, cached, cache_write, out, reasoning = raw
    return (max(0, inp - cached - cache_write), cache_write, cached, out, reasoning)


def _codex_line(conn, totals: Totals, st: FileState, line: bytes, counters: Counters, file_key: str) -> None:
    if not any(n in line for n in _CODEX_NEEDLES):
        return
    counters.candidate_lines += 1
    try:
        obj = json.loads(line)
    except ValueError:
        counters.bad_lines += 1
        return
    if not isinstance(obj, dict):
        counters.bad_lines += 1
        return
    kind = obj.get("type")
    payload = _dict(obj.get("payload"))
    ts = _epoch(obj.get("timestamp"))
    if kind == "turn_context":
        st.state["model"] = normalize_model(payload.get("model"))
        return
    if kind == "token_usage_record":
        response_id = payload.get("response_id")
        usage = _codex_usage(payload.get("usage"))
        del obj, payload
        if st.source == "token_count":
            raise _SwitchToRecord
        if ts is None or usage is None or not isinstance(response_id, str) or not response_id or len(response_id) > 200:
            counters.bad_lines += 1
            return
        st.source = "record"
        counters.token_lines += 1
        # record 是完成後的最終數值：同一 ID 只計一次，不補差額
        _count_id(conn, totals, "codex", response_id, ts, st.state.get("model", "other"), _codex_vec(usage),
                  file_key=file_key, deltas=False)
        return
    if kind != "event_msg":
        return
    ptype = payload.get("type")
    if ptype == "token_count":
        info = payload.get("info")
        raw = _codex_usage(info.get("total_token_usage")) if isinstance(info, dict) else None
        del obj, payload, info
        if st.source == "record" or raw is None:
            return  # info 為 null 時略過
        if ts is None:
            counters.bad_lines += 1
            return
        st.source = "token_count"
        counters.token_lines += 1
        last = st.last_total
        st.last_total = raw
        if last is not None and len(last) == 5:
            delta = [n - o for n, o in zip(raw, last)]
            if any(d < 0 for d in delta):
                return  # compaction：以新值重新起算，不計入
        else:
            delta = raw
        if any(delta) and not totals.too_old(ts):  # 太舊的只接上累計值，不計入
            day, hour = _day_hour(ts)
            totals.add("codex", day, hour, st.state.get("model", "other"), _codex_vec(delta), ledger=True)
    elif ptype == "task_complete":
        turn_id = payload.get("turn_id")
        completed = payload.get("completed_at")
        started = payload.get("started_at")
        duration_ms = payload.get("duration_ms")
        del obj, payload
        if not isinstance(turn_id, str) or not turn_id or type(completed) is not int:
            counters.bad_lines += 1
            return
        if type(duration_ms) is int and duration_ms >= 0:
            seconds = duration_ms // 1000
        elif type(started) is int:
            seconds = completed - started
        else:
            counters.bad_lines += 1
            return
        start = started if type(started) is int else completed - seconds
        _count_task(conn, totals, "codex", turn_id, start, st.state.get("model", "other"), seconds)


# MARK: - Codex 壓縮紀錄（.jsonl.zst）


def _stdlib_zstd():
    """Python 3.14 以上的標準函式庫 `compression.zstd`；更早的版本沒有，回傳 None。"""
    try:
        return importlib.import_module("compression.zstd")
    except ImportError:
        return None


@functools.cache
def zstd_backend() -> str | None:
    """解壓 .jsonl.zst 的方式（ADR-0009 第 3 節）：標準函式庫有 zstd 時為 "stdlib"；否則是 zstd 指令的完整路徑
    （config.json 的 `zstd_path`、PATH，再試 Homebrew／MacPorts 的位置：launchd 的 PATH 只有系統目錄）；
    都沒有時為 None，壓縮檔不列舉。每個程序只找一次。"""
    if _stdlib_zstd() is not None:
        return "stdlib"
    return resolve_executable("zstd_path", "zstd")


class ZstdError(Exception):
    """壓縮紀錄無法完整解壓（損毀、被截斷）：整個交易回復，這個檔案下次再試，其他檔案照常處理。"""


class _Decompressed:
    """壓縮紀錄的解壓串流，只往前讀；`tell()` 是解壓後的位置。檔案由呼叫端開啟（不跟隨連結、確認是列舉到的那一個），
    標準函式庫直接讀這個檔案物件；zstd 指令從標準輸入讀同一個 fd，拿不到路徑。讀到尾端時確認解壓完整。"""

    def __init__(self, fh, backend: str):
        self._pos = 0
        self._proc: subprocess.Popen | None = None
        if backend == "stdlib":
            self._stream = _stdlib_zstd().ZstdFile(fh, "rb")
        else:
            self._proc = subprocess.Popen([backend, "-d", "-c", "-q"], stdin=fh, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, **system.isolated_popen_kwargs())
            self._stream = self._proc.stdout

    def readline(self, limit: int) -> bytes:
        try:
            line = self._stream.readline(limit)
        except Exception as e:
            # 損毀（compression.zstd.ZstdError）、被截斷（EOFError）等：只留類別名稱，不帶出例外訊息
            raise ZstdError(type(e).__name__) from None
        if not line and self._proc is not None:
            try:
                code = self._proc.wait(timeout=ZSTD_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                raise ZstdError("timeout") from None
            if code != 0:
                raise ZstdError(f"zstd exit {code}")
        self._pos += len(line)
        return line

    def tell(self) -> int:
        return self._pos

    def skip(self, count: int, budget: Budget) -> bool:
        """丟棄已處理過的前 `count` 個位元組（上一輪讀到一半）。不扣位元組預算，但遵守時間上限：
        時間用完時回傳 False，呼叫端保留原本的位置、這一輪不讀。"""
        while self._pos < count:
            if budget.exhausted():
                return False
            chunk = self.readline(min(ZSTD_SKIP_BYTES, count - self._pos))
            if not chunk:
                raise ZstdError("shorter than recorded")
        return True

    def close(self) -> None:
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.kill()
            try:
                self._proc.wait(timeout=ZSTD_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            self._proc.stdout.close()  # type: ignore[union-attr]
        else:
            self._stream.close()  # 只關解壓器；底下的檔案由呼叫端的 with 關閉


# MARK: - 掃描


@dataclass
class Budget:
    bytes_left: int = CHUNK_BYTES
    deadline: float = field(default_factory=lambda: time.monotonic() + CHUNK_SECONDS)

    def exhausted(self) -> bool:
        return self.bytes_left <= 0 or time.monotonic() >= self.deadline


def _load_state(row) -> FileState:
    if row is None:
        return FileState()
    try:
        last_total = json.loads(row["last_total"]) if row["last_total"] else None
        state = json.loads(row["state"]) if row["state"] else {}
    except ValueError:
        last_total, state = None, {}
    state = state if isinstance(state, dict) else {}
    skipping = bool(state.pop("_skip", False))
    return FileState(offset=row["offset"], source=row["source"],
                     last_total=last_total if isinstance(last_total, list) else None, state=state, skipping=skipping)


def _reset_codex(conn: sqlite3.Connection, totals: Totals, file_key: str, cutoffs) -> None:
    """扣掉這個檔案在 file_tokens 的貢獻、清空帳本與它計入的回應 ID（ADR-0009 第 4 節的重算）。
    只扣略過界以後的日子：更早的事件重算時會被略過、不會加回來，那些日子的數字維持原樣（ADR-0014）。"""
    cols = ", ".join(TOKEN_FIELDS)
    for day, hour, model, *vec in conn.execute(
            f"SELECT day, hour, model, {cols} FROM file_tokens WHERE file_key = ? AND day >= ?",
            (file_key, totals.seen_cutoff or "")).fetchall():
        totals.add("codex", day, hour, model, [-v for v in vec])
    totals.flush(conn, None, cutoffs)
    conn.execute("DELETE FROM file_tokens WHERE file_key = ?", (file_key,))
    conn.execute("DELETE FROM seen_ids WHERE provider = 'codex' AND file_key = ?", (file_key,))


def _process(conn: sqlite3.Connection, f: LogFile, row, totals: Totals, budget: Budget,
             counters: Counters, cutoffs, switch: bool = False) -> int:
    """在一個交易內處理一個檔案從上次位置起的新內容。回傳處理後的 offset。
    `switch`：上一次嘗試遇到 _SwitchToRecord（交易已回復），這次先扣掉該檔的貢獻、改用 record 從頭重算。"""
    st = _load_state(row)
    # 先確認檔案打得開、而且是列舉到的那一個，才動統計：開不了或被換掉時這次什麼都不改（下次再處理）
    try:
        fd = os.open(f.path, system.OPEN_READ_FLAGS)
    except OSError:
        counters.unopened += 1
        return st.offset
    with os.fdopen(fd, "rb") as fh:
        opened = os.fstat(fh.fileno())
        if system.file_identity(opened) != (f.device, f.inode):
            counters.unopened += 1
            return st.offset
        # 大小與時間都用開檔後的 fstat：列舉在交易外，另一個收集器之後處理過新內容時，
        # 列舉時的 mtime 會比它寫下的舊，拿來比會把正常的附加誤判成改寫、整檔重算（審查 C-01）
        size, mtime = opened.st_size, int(opened.st_mtime)
        # 壓縮檔不會附加：大小不同就是換了內容。它的 offset 欄只記「讀完了沒有」（讀完時等於檔案大小，否則 0），
        # 讀到一半的位置（解壓後）記在 state 的 zpos。offset 不是這兩個值時，那一列是同一個檔案改名前（.jsonl）留下的
        rewritten = row is not None and (
            (row["device"], row["inode"]) != (f.device, f.inode) or mtime < row["mtime"]
            or (size != row["size"] or row["offset"] not in (0, size) if f.compressed else size < row["offset"]))
        if switch:
            _reset_codex(conn, totals, f.key, cutoffs)
            st = FileState(source="record", state={"cutoff": totals.seen_cutoff or ""})
        elif row is None or rewritten:
            st = FileState()  # Claude 從頭重掃，以 seen_ids／seen_tasks 避免重複計入
            if f.provider == "codex":
                # 新檔案也先扣：scan_state 已過期刪除、但帳本還在的檔案再出現時不重複計入
                _reset_codex(conn, totals, f.key, cutoffs)
                st.state["cutoff"] = totals.seen_cutoff or ""
        # Codex 重算把開始時的略過界凍結到讀到檔尾（"" 表示不設界）：扣帳本與重讀用同一個值，
        # 分成幾輪讀、期間 D 前進（含升級那一輪從無到有）都和一次讀完相同（審查 C-01）
        if "cutoff" in st.state:
            totals.seen_cutoff = st.state["cutoff"] or None
        at_end = False
        src: io.BufferedReader | _Decompressed = fh
        if not f.compressed:
            fh.seek(st.offset)
        elif st.offset == size:
            at_end = True  # 已經讀完（從頭重算時 offset 是 0，不會走到這裡，除非是空檔）
        else:
            src = _Decompressed(fh, zstd_backend() or "")
            st.offset = st.state.pop("zpos", 0)
        try:  # 丟棄已處理的部分也在裡面：任何例外（含中斷）都會結束並回收 zstd
            # 丟棄時時間用完：offset 仍是原本的位置，這一輪不讀（at_end 為 False，下面記回 zpos）
            if not at_end and (not isinstance(src, _Decompressed) or src.skip(st.offset, budget)):
                at_end = _read_lines(conn, f, src, st, totals, budget, counters)
        finally:
            if src is not fh:
                src.close()
        if f.compressed:
            if at_end:
                st.offset = size
            else:
                st.state["zpos"], st.offset = st.offset, 0
    if at_end:
        st.state.pop("cutoff", None)  # 重算讀完了：之後附加的內容照目前的略過界
    if f.provider == "claude":
        _claude_done(conn, totals, st, f)
    totals.flush(conn, f.key if f.provider == "codex" else None, cutoffs)
    conn.execute(
        "INSERT OR REPLACE INTO scan_state (file_key, inode, device, size, mtime, offset, source, last_total, state, last_seen)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f.key, f.inode, f.device, size, mtime, st.offset, st.source,
         json.dumps(st.last_total) if st.last_total is not None else None,
         st.state_json(), totals.now))
    return st.offset


def _read_lines(conn: sqlite3.Connection, f: LogFile, fh, st: FileState, totals: Totals, budget: Budget,
                counters: Counters) -> bool:
    """從 `fh` 目前的位置逐行處理到預算用完或檔尾，`st.offset` 跟著前進。回傳是否讀到檔尾。"""
    at_end = False
    while not budget.exhausted():
        if st.skipping:
            # 丟棄過長的一行：每段都扣預算，到換行為止；預算用完時下次從這裡接著丟
            chunk = fh.readline(SKIP_CHUNK_BYTES)
            if not chunk:
                at_end = True
                break
            budget.bytes_left -= len(chunk)  # 不算進格式偵測的讀取量：貼上的圖片（base64）就會超過上限
            st.offset = fh.tell()
            if chunk.endswith(b"\n"):
                st.skipping = False
                counters.long_lines += 1
            continue
        line = fh.readline(MAX_LINE_BYTES + 1)
        if not line:
            at_end = True
            break
        if not line.endswith(b"\n"):
            if len(line) > MAX_LINE_BYTES:
                # 超過 4 MB：開始丟棄這一行，只計次數
                budget.bytes_left -= len(line)
                st.offset = fh.tell()
                st.skipping = True
                continue
            if not f.compressed:
                at_end = True
                break  # 最後一行還沒寫完：下次再讀
            # 壓縮檔不會再附加：最後一行沒有換行也照常處理
        budget.bytes_left -= len(line)
        counters.bytes_read += len(line)
        if f.provider == "claude":
            _claude_line(conn, totals, st, line, counters, f)
        else:
            _codex_line(conn, totals, st, line, counters, f.key)  # 可能丟出 _SwitchToRecord
        del line
        st.offset = fh.tell()
    return at_end


# MARK: - Antigravity（Gemini，ADR-0023）


class _PbError(ValueError):
    pass


def _pb_fields(buf: bytes) -> list[tuple[int, int | bytes | None]]:
    """最小的 protobuf 解碼：只回傳（欄位編號、varint 或位元組）；fixed32／64 的值不需要，記為 None。"""
    out: list[tuple[int, int | bytes | None]] = []
    i, n = 0, len(buf)

    def varint() -> int:
        nonlocal i
        result = shift = 0
        while True:
            if i >= n or shift > 63:
                raise _PbError
            c = buf[i]
            i += 1
            result |= (c & 0x7F) << shift
            shift += 7
            if c < 0x80:
                return result

    while i < n:
        key = varint()
        number, wire = key >> 3, key & 7
        if wire == 0:
            out.append((number, varint()))
        elif wire == 2:
            size = varint()
            if i + size > n:
                raise _PbError
            out.append((number, buf[i:i + size]))
            i += size
        elif wire in (1, 5):
            i += 8 if wire == 1 else 4
            if i > n:
                raise _PbError
            out.append((number, None))
        else:
            raise _PbError
    return out


def _pb_first(fields, number: int, kind: type):
    for f, v in fields:
        if f == number and isinstance(v, kind):
            return v
    return None


def _gemini_generation(data) -> tuple[tuple[int, ...], str, int | None] | None:
    """gen_metadata.data → （Token 向量、模型、最後一個步驟的編號）；不是一次生成的列回傳 None。
    欄位（Antigravity 的 ModelUsageStats）：2 input、3 output（含思考）、4 cache_write、5 cache_read、9 思考。"""
    if not isinstance(data, bytes):
        raise _PbError
    meta = _pb_first(_pb_fields(data), 1, bytes)
    if meta is None:
        raise _PbError
    meta = _pb_fields(meta)
    usage = _pb_first(meta, 4, bytes)
    if usage is None:
        return None
    nums = {f: v for f, v in _pb_fields(usage) if isinstance(v, int)}
    vec = tuple(_count(nums.get(f)) for f in (2, 4, 5, 3, 9))
    if not any(vec):
        return None  # 失敗或取消的生成：沒有用量
    raw_model = _pb_first(meta, 19, bytes)
    model = normalize_model(raw_model.decode("ascii", "replace")) if raw_model is not None and len(raw_model) <= 64 \
        else "other"
    step = None
    for f, pair in meta:
        if f != 20 or not isinstance(pair, bytes):
            continue
        kv = _pb_fields(pair)
        if _pb_first(kv, 1, bytes) == b"last_step_index":
            value = _pb_first(kv, 2, bytes)
            if value is not None and value.isdigit() and len(value) <= 9:
                step = int(value)
            break
    return vec, model, step


def _gemini_step_time(db: sqlite3.Connection, step: int | None) -> int | None:
    """steps.metadata 的欄位 1.1 是步驟建立的時間（epoch 秒）；只讀這一欄，不讀步驟內容。"""
    if step is None:
        return None
    row = db.execute("SELECT metadata FROM steps WHERE idx = ?", (step,)).fetchone()
    if row is None or not isinstance(row[0], bytes):
        return None
    created = _pb_first(_pb_fields(row[0]), 1, bytes)
    ts = _pb_first(_pb_fields(created), 1, int) if created is not None else None
    return ts if ts is not None and 1_500_000_000 < ts < 4_000_000_000 else None


def _read_gemini(f: LogFile, last: int, budget: Budget, counters: Counters):
    """從 `last`（含）起讀生成，回傳（[(idx, 向量, 模型, 時間)], 讀到的最後編號, 讀了幾列, 還剩幾列）；
    打不開或讀到一半出錯時回傳 None。一次只載入一列的 data，載入前先看長度與預算（審查 C-03）。"""
    try:
        # 唯讀（不用 immutable：WAL 模式的新內容在 -wal，immutable 會讀不到）；Antigravity 寫入時最多等 1 秒
        db = sqlite3.connect(Path(f.path).as_uri() + "?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return None
    generations = []
    done = 0
    try:
        if system.file_identity(os.stat(f.path)) != (f.device, f.inode):
            return None
        op = ">="  # 第一批包含上次最後一筆
        while not budget.exhausted():
            batch = db.execute(f"SELECT idx, length(data) FROM gen_metadata WHERE idx {op} ? ORDER BY idx LIMIT ?",
                               (last, GEMINI_BATCH_ROWS)).fetchall()
            op = ">"
            if not batch:
                break
            for idx, size in batch:
                if budget.exhausted():
                    break
                size = size or 0
                if size > MAX_LINE_BYTES:
                    # 不載入過大的列（同 jsonl 的過長行）：只扣預算、計次數
                    budget.bytes_left -= size
                    counters.long_lines += 1
                else:
                    data = db.execute("SELECT data FROM gen_metadata WHERE idx = ?", (idx,)).fetchone()
                    data = data[0] if data is not None else None
                    budget.bytes_left -= size
                    counters.bytes_read += size
                    counters.candidate_lines += 1
                    try:
                        generation = _gemini_generation(data)
                        ts = _gemini_step_time(db, generation[2]) if generation is not None else None
                    except _PbError:
                        counters.bad_lines += 1
                    else:
                        if generation is not None:
                            if ts is None:
                                counters.bad_lines += 1
                            else:
                                counters.token_lines += 1
                                generations.append((idx, generation[0], generation[1], ts))
                    del data
                last = idx
                done += 1
        remaining = db.execute("SELECT count(*) FROM gen_metadata WHERE idx > ?", (last,)).fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        db.close()
    return generations, last, done, remaining


def _process_gemini(conn: sqlite3.Connection, f: LogFile, row, totals: Totals, budget: Budget,
                    counters: Counters, cutoffs) -> int:
    """一個 Antigravity 對話資料庫從上次的 gen_metadata 編號起的新生成。回傳處理後的 offset
    （讀完為列舉時的大小；還沒讀完時依比例估，只用於進度）。
    每次從上次最後一筆重讀：那一筆可能在上次讀到後才寫完，以 seen_ids 的差額補上。"""
    st = _load_state(row)
    if row is not None and (row["device"], row["inode"]) != (f.device, f.inode):
        st = FileState()  # 換成另一個檔案：從頭讀，以 seen_ids 避免重複計入
    last = st.state.get("idx", -1)
    last = last if type(last) is int else -1
    uuid = f.key.split(":", 1)[1]
    # 讀到一半的計數也回復：這次整個檔案不算（下次重讀時再計）
    before = Counters()
    before.add(counters)
    read = _read_gemini(f, last, budget, counters)
    if read is None:
        for name in ("bad_lines", "long_lines", "bytes_read", "candidate_lines", "token_lines"):
            setattr(counters, name, getattr(before, name))
        return st.offset  # 打不開、正在建立、損毀或不是 SQLite：這次不動統計（不中斷其他檔案的掃描）
    generations, last, done, remaining = read
    # 來源全部讀完、關閉後才寫統計：讀到一半失敗時不會留下計入一半的去重紀錄（審查 C-02）；
    # 這裡的錯誤來自 history.sqlite3，照常往外丟
    for idx, vec, model, ts in generations:
        _count_id(conn, totals, "gemini", f"{uuid}:{idx}", ts, model, vec)
    offset = f.size if remaining == 0 else min(f.size - 1, f.size * done // max(1, done + remaining))
    totals.flush(conn, None, cutoffs)
    conn.execute(
        "INSERT OR REPLACE INTO scan_state (file_key, inode, device, size, mtime, offset, source, last_total, state, last_seen)"
        " VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
        (f.key, f.inode, f.device, f.size, f.mtime, offset, json.dumps({"idx": last}), totals.now))
    return offset


def _update_records(conn: sqlite3.Connection) -> None:
    """單日最高與最長連續天數：從 record_days（不套用保留期間）重算後直接寫入。
    record_days 包含所有計入過的日子，所以重算值只會在 Codex 重算扣除時變小，這時紀錄也跟著下修（ADR-0014 LT-18）；
    同樣大時取最早的那天。含快取讀取的單日最高從 record_days_cached 算；連續天數只看主數字。"""
    for provider in (None, *PROVIDERS):
        suffix = f":{provider}" if provider else ""
        where, args = ("WHERE provider = ?", (provider,)) if provider else ("", ())
        cached = conn.execute(f"SELECT day, SUM(tokens) AS t FROM record_days_cached {where}"
                              " GROUP BY day HAVING t > 0 ORDER BY t DESC, day LIMIT 1", args).fetchone()
        _set_record(conn, "best_day_tokens_cached" + suffix, cached)
        days = conn.execute(
            f"SELECT day, SUM(tokens) AS t FROM record_days {where} GROUP BY day HAVING t > 0 ORDER BY day", args).fetchall()
        if not days:
            _set_record(conn, "best_day_tokens" + suffix, None)
            _set_record(conn, "longest_streak_days" + suffix, None)
            continue
        best = min(days, key=lambda r: (-r[1], r[0]))
        _set_record(conn, "best_day_tokens" + suffix, (best[0], best[1]))
        longest, run, prev, end = 0, 0, None, None
        for day, _ in days:
            d = datetime.fromisoformat(day).date()
            run = run + 1 if prev is not None and (d - prev).days == 1 else 1
            prev = d
            if run > longest:
                longest, end = run, day
        _set_record(conn, "longest_streak_days" + suffix, (end, longest))


def _set_record(conn: sqlite3.Connection, key: str, best) -> None:
    """`best` 是 (day, value)；None（全部扣到 0）時刪掉這項紀錄。"""
    if best is None:
        conn.execute("DELETE FROM records WHERE key = ?", (key,))
    else:
        conn.execute("INSERT OR REPLACE INTO records (key, value, day) VALUES (?, ?, ?)", (key, best[1], best[0]))


@dataclass
class ScanResult:
    files: int = 0
    processed: int = 0
    done: bool = False
    progress: int = 0
    counters: Counters = field(default_factory=Counters)


def _scan_row(conn: sqlite3.Connection, file_key: str) -> sqlite3.Row | None:
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM scan_state WHERE file_key = ?", (file_key,)).fetchone()
    finally:
        conn.row_factory = None


def scan(conn: sqlite3.Connection, files: list[LogFile], now: int | None = None,
         budget: Budget | None = None) -> ScanResult:
    now = int(time.time()) if now is None else now
    budget = budget or Budget()
    device_id = history.meta(conn, "device_id") or ""
    days = history.retention_days(conn)
    cutoffs = (history.local_day(now - days * 86400) if days > 0 else "",
               history.local_day(now - min(days or history.HOURLY_TOKENS_DAYS, history.HOURLY_TOKENS_DAYS) * 86400))
    _seen_cutoff(conn)  # 「清除並重新掃描」後刪掉舊的略過界；每個檔案在自己的交易內再讀目前的值
    _ensure_task_tables(conn)
    _start_recount(conn)
    conn.row_factory = sqlite3.Row
    rows = {r["file_key"]: r for r in conn.execute("SELECT * FROM scan_state")}
    conn.row_factory = None
    result = ScanResult(files=len(files))
    changed = False
    done_bytes = 0
    stale = []
    skipped = []  # 交易外判斷沒變而略過的檔案
    unread = 0  # 這次沒能讀的 Claude 主紀錄檔（打不開、被換掉、處理失敗）：重算中有這種檔案時先不換上
    for index, f in enumerate(files, 1):
        row = rows.get(f.key)
        # Gemini（SQLite）要時間完全相同：改寫既有的頁時大小不變、時間變了（審查 C-01）
        if row is not None and (row["device"], row["inode"]) == (f.device, f.inode) \
                and row["offset"] == f.size and (f.mtime == row["mtime"] if f.provider == "gemini"
                                                 else f.mtime >= row["mtime"]):
            done_bytes += f.size
            skipped.append(f.key)
            if now - row["last_seen"] >= LAST_SEEN_REFRESH or f.mtime != row["mtime"]:
                stale.append((now, f.mtime, f.key))
            continue
        if budget.exhausted():
            done_bytes += min(row["offset"], f.size) if row is not None else 0
            continue
        try:
            for switch in (False, True):
                # 換來源時整個交易回復（這一段已累積、還沒寫入帳本的數字一併丟掉），再從頭重算
                totals, counters = Totals(device_id, now), Counters()
                try:
                    with history._transaction(conn):
                        # 拿到寫入鎖後重新讀這個檔案的進度：上面的整批讀取在交易外，另一個收集器（手動執行、
                        # App 觸發）可能已經處理過同一段，沿用舊 offset 會讓 Codex 的累計差額再加一次
                        row = _scan_row(conn, f.key)
                        # 略過界也一樣：另一個收集器可能已前進 D、刪掉去重列，沿用交易外讀到的舊值會重複計入（審查 C-02）
                        totals.seen_cutoff = history.meta(conn, "seen_cutoff_day")
                        totals.recount_from = history.meta(conn, "task_recount_from")
                        if f.provider == "gemini":
                            offset = _process_gemini(conn, f, row, totals, budget, counters, cutoffs)
                        else:
                            offset = _process(conn, f, row, totals, budget, counters, cutoffs, switch)
                    break
                except _SwitchToRecord:
                    continue
            result.counters.add(counters)
            unread += bool(counters.unopened) and _recounted(f)
            done_bytes += min(offset, f.size)
            result.processed += 1
            changed = True
        except sqlite3.DatabaseError:
            raise  # 資料庫被鎖住或損毀：其他檔案也寫不進去，整次放棄（不要每個檔案各等 5 秒）
        except Exception as e:
            # 不記錄檔名、路徑或例外訊息（JSONDecodeError 等的訊息會帶出原文）
            result.counters.failed_files += 1
            unread += _recounted(f)
            log(f"Token 統計略過第 {index} 個紀錄檔（{type(e).__name__}）")
    failed_sessions, waiting_sessions = _assemble_sessions(conn, now, cutoffs, budget)
    result.counters.failed_files += failed_sessions
    unread += failed_sessions  # 重算中有工作階段組合失敗時也先不換上
    total_bytes = sum(f.size for f in files)
    result.done = not budget.exhausted() and not waiting_sessions
    result.progress = 100 if result.done or total_bytes == 0 else min(99, done_bytes * 100 // total_bytes)
    with history._transaction(conn):
        if stale:
            conn.executemany("UPDATE scan_state SET last_seen = ?, mtime = ? WHERE file_key = ?", stale)
        if result.done and history.meta(conn, "task_recount_from") is not None:
            waiting = history.meta(conn, "task_recount_waiting")
            since = int(waiting) if waiting is not None and waiting.isdigit() else None
            if unread and (since is None or now - since < TASK_RECOUNT_WAIT_SECONDS):
                if since is None:
                    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_recount_waiting', ?)", (str(now),))
            else:
                _finish_recount(conn, now, cutoffs)  # 所有紀錄檔都讀到檔尾了（或等夠久了）
                changed = True
        if changed:
            _update_records(conn)
        c = result.counters
        for key, value in (("token_bad_lines", c.bad_lines), ("token_long_lines", c.long_lines)):
            if value:
                old = int(history.meta(conn, key) or 0)
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(old + value)))
        suspect = format_suspect(c)
        if suspect is not None:
            # App 讀這個鍵顯示「紀錄格式可能已改變」；證據不足的掃描不改變上次的判斷
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('token_format_suspect', ?)",
                         ("1" if suspect else "0",))
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('token_format_scan', ?)",
                         (json.dumps({"bytes": c.bytes_read, "candidates": c.candidate_lines, "bad": c.bad_lines,
                                      "token_lines": c.token_lines, "at": now}),))
        if history.meta(conn, "first_scan_done") != "1" and not (result.done and _cleared_meanwhile(conn, skipped)):
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('first_scan_progress', ?)",
                         (str(result.progress),))
            if result.done:
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('first_scan_done', '1')")
        if history.meta(conn, "task_recount_from") is None:
            _advance_seen_window(conn, now)  # 重算中略過界不前進：重讀與換上用同一個範圍，去重列也不刪
    return result


def _start_recount(conn: sqlite3.Connection) -> None:
    """任務規則改變（`TASK_RULES`）後，開始以新規則重算 Claude 的任務：Claude 的主紀錄檔與子代理檔從頭重讀
    （Token 以 seen_ids 去重不變；組合任務的材料表清空重建），新規則算出的任務記在暫存表 task_recount，讀到的回覆若是舊任務的
    開頭記在 task_recount_seen；顯示的數字在讀完前不變。範圍是開始時的略過界 D 以後（meta.task_recount_from），
    重算期間 D 不前進（審查 C-04）。資料庫裡沒有 Claude 的任務時直接採用新規則。"""
    if history.meta(conn, "task_rules") == TASK_RULES:
        return
    with history._transaction(conn):
        if history.meta(conn, "task_rules") == TASK_RULES:
            return  # 另一個收集器剛換好
        if history.meta(conn, "task_recount_from") is not None:
            if history.meta(conn, "first_scan_done") == "1" or conn.execute("SELECT 1 FROM scan_state LIMIT 1").fetchone():
                return  # 重算進行中
            # App 的「清除並重新掃描」清空了掃描進度：重新掃描本來就以新規則從頭算，取消重算，
            # 不再以舊的範圍略過較早的任務（第 2 輪審查 C-02）
            _drop_recount(conn)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_rules', ?)", (TASK_RULES,))
            return
        has_tasks = any(conn.execute(sql).fetchone() for sql in (
            "SELECT 1 FROM seen_tasks WHERE provider = 'claude' LIMIT 1",
            "SELECT 1 FROM daily_tokens WHERE provider = 'claude' AND task_count > 0 LIMIT 1",
            "SELECT 1 FROM records WHERE key = 'longest_task_seconds:claude' AND value > 0"))
        if not has_tasks:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_rules', ?)", (TASK_RULES,))
            return
        conn.execute("CREATE TABLE IF NOT EXISTS task_recount (id TEXT PRIMARY KEY, day TEXT NOT NULL,"
                     " hour INTEGER NOT NULL, model TEXT NOT NULL, seconds INTEGER NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS task_recount_seen (id TEXT PRIMARY KEY)")
        conn.execute("DELETE FROM task_recount")
        conn.execute("DELETE FROM task_recount_seen")
        # 子代理檔也重讀：組合任務要它們的活動時段（Token 以 seen_ids 去重不變）
        conn.execute("UPDATE scan_state SET offset = 0, state = NULL WHERE file_key LIKE 'claude:%'")
        for table in (*TASK_TABLES, "claude_dirty"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_recount_from', ?)",
                     (history.meta(conn, "seen_cutoff_day") or "",))


def _recounted(f: LogFile) -> bool:
    """任務規則改變時要重讀的檔案：Claude 的主紀錄檔與子代理檔（組合任務要子代理的活動時段）"""
    return f.key.startswith("claude:")


def _finish_recount(conn: sqlite3.Connection, now: int, cutoffs: tuple[str, str]) -> None:
    """所有紀錄檔都以新規則讀完後（在掃描最後的交易內），一次換上重算的結果：
    - 只取代重讀時遇到的舊任務（task_recount_seen）；紀錄檔已刪除或打不開的舊任務照舊保留（審查 C-01）。
    - 每日／每小時的任務次數與時間以差額更新；任務改歸到沒有列的日期、小時或模型時新增只有任務的列（審查 2-C01），
      但超過保留期間、或早於 meta.token_days_from（「清除歷史」清掉的日子）時不新增，清掉的日子不會跑回來。
      最長任務以這台電腦範圍內所有任務重算。
    - 最長任務的個人紀錄：範圍以前的舊紀錄保留（不受保留期間影響，審查 C-02），範圍內以重算的任務為準；
      但不看 meta.token_days_from 以前的任務：「清除歷史」刪了紀錄、保留去重表，
      不能從去重表把清掉的紀錄算回來（第 3 輪 C-02）。"""
    start = history.meta(conn, "task_recount_from") or ""
    device_id = history.meta(conn, "device_id") or ""
    deltas: dict[tuple[str, int, str], list[int]] = {}
    old = conn.execute("SELECT day, hour, model, seconds FROM seen_tasks WHERE provider = 'claude' AND day >= ?"
                       " AND id IN (SELECT id FROM task_recount_seen)", (start,)).fetchall()
    new = conn.execute("SELECT day, hour, model, seconds FROM task_recount").fetchall()
    for rows, sign in ((old, -1), (new, 1)):
        for day, hour, model, seconds in rows:
            d = deltas.setdefault((day, hour, model), [0, 0])
            d[0] += sign
            d[1] += sign * seconds
    conn.execute("DELETE FROM seen_tasks WHERE provider = 'claude' AND day >= ?"
                 " AND id IN (SELECT id FROM task_recount_seen)", (start,))
    conn.execute("INSERT OR REPLACE INTO seen_tasks (provider, id, day, hour, model, seconds)"
                 " SELECT 'claude', id, day, hour, model, seconds FROM task_recount")
    daily: dict[tuple[str, str], list[int]] = {}
    for (day, _hour, model), (count, seconds) in deltas.items():
        d = daily.setdefault((day, model), [0, 0])
        d[0] += count
        d[1] += seconds
    kept_from = history.meta(conn, "token_days_from") or ""  # App 清除歷史／延長保留期間時記的「還有每日 Token 的第一天」
    changes: list[tuple[str, str, tuple, int, int]] = [
        ("hourly_tokens", cutoffs[1], (device_id, day, hour, model), count, seconds)
        for (day, hour, model), (count, seconds) in deltas.items()]
    changes += [("daily_tokens", cutoffs[0], (device_id, day, model), count, seconds)
                for (day, model), (count, seconds) in daily.items()]
    for table, cutoff, key, count, seconds in changes:
        hourly = table == "hourly_tokens"
        where = "device_id = ? AND day = ?" + (" AND hour = ?" if hourly else "") + " AND provider = 'claude' AND model = ?"
        updated = conn.execute(f"UPDATE {table} SET task_count = max(0, task_count + ?),"
                               f" task_seconds = max(0, task_seconds + ?), updated_at = ? WHERE {where}",
                               (count, seconds, now, *key)).rowcount
        if not updated and count > 0 and seconds >= 0 and key[1] >= max(cutoff, kept_from):
            conn.execute(f"INSERT INTO {table} (device_id, day{', hour' if hourly else ''}, provider, model, task_count,"
                         f" task_seconds, updated_at) VALUES (?, ?{', ?' if hourly else ''}, 'claude', ?, ?, ?, ?)",
                         (*key, count, seconds, now))
    # 最長任務：先一次彙總每個日期（小時）、模型的最大值，再以主鍵更新（逐列子查詢在 seen_tasks 上沒有索引可用，
    # 6 萬個任務要 20 幾秒，第 2 輪審查 C-03）
    for table, keys in (("daily_tokens", ("day", "model")), ("hourly_tokens", ("day", "hour", "model"))):
        conn.execute(f"UPDATE {table} SET longest_task_seconds = 0"
                     " WHERE device_id = ? AND provider = 'claude' AND day >= ?", (device_id, start))
        cols = ", ".join(keys)
        conn.executemany(f"UPDATE {table} SET longest_task_seconds = ? WHERE device_id = ? AND provider = 'claude' AND "
                         + " AND ".join(f"{k} = ?" for k in keys),
                         ((row[-1], device_id, *row[:-1]) for row in conn.execute(
                             f"SELECT {cols}, MAX(seconds) FROM seen_tasks WHERE provider = 'claude' AND day >= ?"
                             f" GROUP BY {cols}", (start,)).fetchall()))

    def record(key):
        row = conn.execute("SELECT day, value FROM records WHERE key = ?", (key,)).fetchone()
        return row if row is not None and row[1] > 0 else None

    since = max(start, kept_from)  # 以重算的任務為準的第一天；之前沿用舊紀錄（清除歷史後就沒有舊紀錄）

    def before(row):
        return row is not None and row[0] is not None and row[0] < since

    def best(*rows):
        rows = [r for r in rows if r is not None and r[1] > 0]
        return min(rows, key=lambda r: (-r[1], r[0] or "")) if rows else None

    claude = best(
        record("longest_task_seconds:claude") if before(record("longest_task_seconds:claude")) else None,
        conn.execute("SELECT day, longest_task_seconds FROM daily_tokens WHERE device_id = ? AND provider = 'claude'"
                     " AND day < ? ORDER BY longest_task_seconds DESC, day LIMIT 1", (device_id, start)).fetchone(),
        conn.execute("SELECT day, seconds FROM seen_tasks WHERE provider = 'claude' AND day >= ?"
                     " ORDER BY seconds DESC, day LIMIT 1", (since,)).fetchone())
    _set_record(conn, "longest_task_seconds:claude", claude)
    overall = record("longest_task_seconds")
    _set_record(conn, "longest_task_seconds", best(
        claude, overall if before(overall) else None,
        *(record(f"longest_task_seconds:{p}") for p in PROVIDERS if p != "claude")))
    _drop_recount(conn)
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('task_rules', ?)", (TASK_RULES,))


def _drop_recount(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS task_recount")
    conn.execute("DROP TABLE IF EXISTS task_recount_seen")
    conn.execute("DELETE FROM meta WHERE key IN ('task_recount_from', 'task_recount_waiting')")


def _cleared_meanwhile(conn: sqlite3.Connection, skipped: list[str]) -> bool:
    """這一輪在交易外判斷沒變而略過的檔案，到最後一個交易時掃描進度裡卻沒有它的列：App 的「清除並重新掃描」
    在這一輪中間清空了掃描進度。這時不能標記首次掃描完成（下一輪會帶著略過界重掃、90 天以前的紀錄不再計入），
    也不寫這一輪的進度（總檢查 F-02）。打不開的檔案本來就沒有列，但不在 `skipped` 裡，不影響首次掃描完成。"""
    if not skipped:
        return False
    tracked = {r[0] for r in conn.execute("SELECT file_key FROM scan_state")}
    return any(key not in tracked for key in skipped)


def _newest_seen_day(conn: sqlite3.Connection) -> str | None:
    """去重表裡最新的日期（沒有任何列時為 None）。只在首次設定略過界時查。"""
    days = [conn.execute(f"SELECT MAX(day) FROM {table}").fetchone()[0] for table in SEEN_TABLES]
    return max((d for d in days if d), default=None)


def _seen_cutoff(conn: sqlite3.Connection) -> str | None:
    """這次掃描的略過界。「清除並重新掃描」（首次掃描未完成、去重表與掃描進度都是空的）時刪掉舊的略過界，
    整個歷史重建（舊版 App 的重新掃描不會刪這個鍵）。"""
    cutoff = history.meta(conn, "seen_cutoff_day")
    if cutoff is None or history.meta(conn, "first_scan_done") == "1":
        return cutoff
    if any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("scan_state", "seen_ids", "seen_tasks")):
        return cutoff
    with history._transaction(conn):
        conn.execute("DELETE FROM meta WHERE key = 'seen_cutoff_day'")
    return None


def _advance_seen_window(conn: sqlite3.Connection, now: int) -> None:
    """略過界只進不退（往回退會讓去重列已刪掉的舊訊息副本再計入一次；審查 C-01），每個本機日期最多前進兩天
    （以 `seen_cutoff_stepped` 記上次前進的日期）：時鐘被設到未來時，不論那段時間跑了幾輪都只多縮幾天；
    收集器停擺後的落差每天縮小一天（審查 C-02）。首次設定（一次到位）不超過去重表裡最新的日期：訊息的時間來自
    寫紀錄時的時鐘，那一輪時鐘錯了 D 也不會跑過真實的今天、讓之後的訊息都被當成太舊（總檢查 F-01）。
    再刪掉 D − 1 以前的去重列。在交易內以資料庫目前的值為準：另一個收集器同時執行、已經前進過時
    不會被寫回較早的日期（審查 C-02）。"""
    if history.meta(conn, "first_scan_done") != "1":
        return
    today = history.local_day(now)
    target = history.local_day(now - SEEN_DAYS * 86400)
    current = history.meta(conn, "seen_cutoff_day")
    stepped = history.meta(conn, "seen_cutoff_stepped")
    if current is None:
        # 首次掃描剛完成，或升級前就完成了：一次到位，但不超過去重表裡最新的日期（沒有任何列時照目標）
        newest = _newest_seen_day(conn)
        cutoff = target if newest is None else min(target, newest)
    elif stepped == today:
        cutoff = current
    else:
        if current > today:
            # 只在首次設定那一輪時鐘就錯、而且紀錄的時間也是錯的時鐘才會發生；「清除並重新掃描」可以恢復
            log(f"去重的略過界 {current} 在今天（{today}）之後，系統時鐘可能曾被設到未來；"
                "今天以後的訊息要到那一天才會計入，可在設定中「清除並重新掃描」")
        cutoff = max(current, min(target, (date.fromisoformat(current) + timedelta(days=SEEN_STEP_DAYS)).isoformat()))
    if cutoff != current or stepped != today:
        conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                         (("seen_cutoff_day", cutoff), ("seen_cutoff_stepped", today)))
    prune_before = (date.fromisoformat(cutoff) - timedelta(days=1)).isoformat()
    left = SEEN_PRUNE_ROWS
    for table in (*SEEN_TABLES, *TASK_TABLES):
        if left <= 0:
            break
        left -= conn.execute(f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE day < ? LIMIT ?)",
                             (prune_before, left)).rowcount


def run(path: Path | None = None, dirs: Mapping[str, Path] | None = None, now: int | None = None,
        budget: Budget | None = None) -> ScanResult:
    path = path or history.HISTORY_PATH
    unread: list[str] = []
    files = list_files(dirs or log_dirs(), unread)
    with history._private_files():
        history._tighten_permissions(path)
        conn = history.connect(path)
        try:
            first = history.meta(conn, "first_scan_done") != "1"
            result = scan(conn, files, now, budget)
            _note_unread(conn, len(unread))
        finally:
            conn.close()
    history._tighten_permissions(path)
    if first and result.files:
        log(f"Token 統計：首次整理 {result.progress}%（{result.files} 個紀錄檔）")
    return result


def _note_unread(conn: sqlite3.Connection, count: int) -> None:
    """沒有解壓方式而沒讀的 Codex 壓縮紀錄：個數改變時記一次日誌（不是每輪都記），個數存在 meta。"""
    if history.meta(conn, "codex_zst_unread") == str(count):
        return
    with history._transaction(conn):
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('codex_zst_unread', ?)", (str(count),))
    if count:
        log(f"Token 統計：有 {count} 個 Codex 壓縮過的紀錄（.jsonl.zst）沒有讀，找不到解壓方式；"
            "用 Python 3.14 以上執行收集器，或安裝 zstd 指令（例如 brew install zstd）後會自動補上")


def run_safely(path: Path | None = None) -> bool:
    """`run` 的外層：不丟出任何例外（Token 統計失敗不影響收集器的結束碼）。"""
    try:
        try:
            system.lower_priority()  # 首次掃描可能讀數百 MB：降低優先順序
        except OSError:
            pass
        run(path)
        return True
    except history.HistoryError as e:
        log(f"略過 Token 統計：{e}")
    except sqlite3.DatabaseError as e:
        log(f"略過 Token 統計（{type(e).__name__}）：history.sqlite3 被鎖住或已損毀")
    except Exception as e:
        log(f"略過 Token 統計：{type(e).__name__}")
    return False
