"""Execution-agent roster: one identity per agent, plus what each agent owns.

Identity is the same slug the log store already keys journals by, so
"Email to Sam", "email to sam" and "Mom&#x27;s birthday" (the HTML-escaped
form the interaction agent sees) resolve to the agent that owns that journal
instead of becoming new roster entries.

agents.db (next to roster.json) holds identity, activity order and ownership
facts. roster.json stays an upstream-compatible list of names: it is
rewritten atomically after every change, and names found in it but not in the
database (written by an older checkout) are imported on load.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ...config import get_settings
from ...logging_config import logger
from .facts import Fact, from_text, from_tool_call
from .log_store import _slugify, get_execution_agent_logs

# Slugs that would collide with journals no roster agent should own: the
# fallback slug for empty or symbol-only names, and the tool-level journals.
RESERVED_KEYS = frozenset({"agent", "gmail-execution-agent", "task-email-search"})
FACTS_PER_KIND = 20  # newest facts kept per agent and kind; open drafts are never dropped
PURPOSE_CHARS = 160

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    created_seq INTEGER NOT NULL,
    last_seq INTEGER NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS agent_facts (
    key TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'write',
    seq INTEGER NOT NULL,
    updated REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (key, kind, value)
);
CREATE INDEX IF NOT EXISTS idx_agent_facts_value ON agent_facts (kind, value);
"""


def _now() -> float:
    return time.time()


def _stale_before() -> float:
    """Open drafts untouched since this time count as abandoned (sent or deleted elsewhere)."""
    return _now() - get_settings().agent_open_draft_days * 86400


def plain_name(name: str) -> str:
    """The name with HTML escaping undone, however many times it was applied."""
    text = name or ""
    while (unescaped := unescape(text)) != text:
        text = unescaped
    return text


def agent_key(name: str) -> str:
    return _slugify(plain_name(name).strip())


@dataclass(frozen=True)
class AgentRecord:
    name: str
    key: str
    purpose: str  # the first instruction the agent got; never rewritten, so it cannot drift
    created_seq: int
    last_seq: int  # activity order: higher ran more recently
    runs: int


class AgentRoster:
    """Execution agents by identity, with activity order and ownership facts."""

    def __init__(self, roster_path: Path):
        self._roster_path = roster_path
        self._agents: list[str] = []
        self._lock = threading.RLock()
        self._schema_ready: set[Path] = set()
        self.load()

    # -- storage ---------------------------------------------------------------
    @property
    def _db_path(self) -> Path:
        return self._roster_path.with_name("agents.db")

    def _connect(self) -> sqlite3.Connection:
        self._roster_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        if self._db_path not in self._schema_ready:
            conn.executescript(_SCHEMA)
            self._schema_ready.add(self._db_path)
        return conn

    def _read_mirror(self) -> List[str]:
        if not self._roster_path.exists():
            return []
        try:
            data = json.loads(self._roster_path.read_text(encoding="utf-8"))
            return [str(name) for name in data] if isinstance(data, list) else []
        except Exception as exc:
            # Keep the unreadable file for inspection; the database still has every agent.
            quarantine = self._roster_path.with_name(f"{self._roster_path.name}.corrupt")
            logger.warning(f"roster.json unreadable ({exc}); moved to {quarantine.name}")
            try:
                self._roster_path.replace(quarantine)
            except OSError:
                pass
            return []

    def save(self) -> None:
        """Rewrite roster.json atomically from the current names (last writer wins)."""
        # a temp file per write, so concurrent writers never share one
        tmp = self._roster_path.with_name(f".{self._roster_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            self._roster_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._agents, indent=2), encoding="utf-8")
            os.replace(tmp, self._roster_path)
        except Exception as exc:
            logger.warning(f"Failed to save roster.json: {exc}")
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _next_seq(conn: sqlite3.Connection) -> int:
        return conn.execute(
            "SELECT COALESCE(MAX(s), 0) + 1 FROM "
            "(SELECT MAX(last_seq) AS s FROM agents UNION ALL SELECT MAX(seq) FROM agent_facts)"
        ).fetchone()[0]

    def load(self) -> None:
        """Refresh names from the database, importing any names only roster.json knows."""
        with self._lock:
            mirror = self._read_mirror()
            with self._connect() as conn:
                known = {row["key"] for row in conn.execute("SELECT key FROM agents")}
                for name in mirror:
                    key = agent_key(name)
                    if key in RESERVED_KEYS:
                        continue  # an older checkout let the model name an agent "" or after a tool journal
                    if key not in known:  # first spelling wins; slug twins already share a journal
                        seq = self._next_seq(conn)
                        conn.execute(
                            "INSERT INTO agents (key, name, purpose, created_seq, last_seq) VALUES (?, ?, ?, ?, ?)",
                            (key, name, self._first_request(name), seq, seq),
                        )
                        known.add(key)
                rows = conn.execute("SELECT name FROM agents ORDER BY created_seq").fetchall()
            self._agents = [row["name"] for row in rows]
            if mirror != self._agents:
                self.save()

    @staticmethod
    def _first_request(name: str) -> str:
        """Purpose of an agent created by an older checkout: its first logged request."""
        for tag, _timestamp, payload in get_execution_agent_logs().iter_entries(name):
            if tag == "agent_request":
                return payload[:PURPOSE_CHARS]
        return ""

    # -- identity --------------------------------------------------------------
    def resolve(self, name: str) -> Optional[str]:
        """Canonical name of the agent ``name`` refers to, or None for a new agent."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT name FROM agents WHERE key = ?", (agent_key(name),)).fetchone()
        return row["name"] if row else None

    @staticmethod
    def is_reserved(name: str) -> bool:
        return agent_key(name) in RESERVED_KEYS

    def ensure(self, name: str, purpose: str = "") -> Tuple[str, bool]:
        """(canonical name, created). Raises ValueError for names no agent may take."""
        with self._lock:
            existing = self.resolve(name)
            if existing:
                return existing, False
            if self.is_reserved(name):
                raise ValueError(f"'{name}' is not a usable agent name")
            clean = plain_name(name).strip()
            with self._connect() as conn:
                seq = self._next_seq(conn)
                conn.execute(
                    "INSERT INTO agents (key, name, purpose, created_seq, last_seq) VALUES (?, ?, ?, ?, ?)",
                    (agent_key(name), clean, (purpose or "").strip()[:PURPOSE_CHARS], seq, seq),
                )
            self._agents.append(clean)
            self.save()
            return clean, True

    def add_agent(self, agent_name: str) -> None:
        """Upstream API: add the agent unless an agent with the same identity exists."""
        try:
            self.ensure(agent_name)
        except ValueError as exc:
            logger.warning(str(exc))

    def get_agents(self) -> list[str]:
        """Canonical names in creation order."""
        return list(self._agents)

    def records(self) -> List[AgentRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM agents ORDER BY created_seq").fetchall()
        return [AgentRecord(r["name"], r["key"], r["purpose"], r["created_seq"], r["last_seq"], r["runs"])
                for r in rows]

    def clear(self) -> None:
        with self._lock:
            self._agents = []
            self._schema_ready.discard(self._db_path)
            for path in (self._roster_path, self._db_path):
                try:
                    if path.exists():
                        path.unlink()
                except Exception as exc:
                    logger.warning(f"Failed to clear {path.name}: {exc}")
            logger.info("Cleared agent roster")

    # -- activity and ownership ------------------------------------------------
    def _store_facts(self, agent_name: str, facts: Sequence[Fact], *, ran: bool = False) -> None:
        key = agent_key(agent_name)
        with self._lock, self._connect() as conn:
            if not conn.execute("SELECT 1 FROM agents WHERE key = ?", (key,)).fetchone():
                return  # tool-level journals and unknown names own nothing
            seq = self._next_seq(conn)
            if ran:
                conn.execute("UPDATE agents SET last_seq = ?, runs = runs + 1 WHERE key = ?", (seq, key))
            for fact in facts:
                if fact.kind == "draft" and fact.status in ("sent", "deleted"):
                    # whoever created the draft, it is no longer open
                    conn.execute("UPDATE agent_facts SET status = ? WHERE kind = 'draft' AND value = ?",
                                 (fact.status, fact.value))
                conn.execute(
                    """
                    INSERT INTO agent_facts (key, kind, value, label, status, source, seq, updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (key, kind, value) DO UPDATE SET
                        label = CASE WHEN excluded.label != '' THEN excluded.label ELSE label END,
                        status = CASE WHEN excluded.status != '' THEN excluded.status ELSE status END,
                        source = CASE WHEN excluded.source = 'write' THEN 'write' ELSE source END,
                        seq = excluded.seq,
                        updated = excluded.updated
                    """,
                    (key, fact.kind, fact.value, fact.label, fact.status, fact.source, seq, _now()),
                )
                # keep the newest facts per kind, plus open drafts that are not yet stale
                conn.execute(
                    """
                    DELETE FROM agent_facts WHERE key = ? AND kind = ?
                    AND NOT (kind = 'draft' AND status = 'open' AND updated >= ?)
                    AND rowid NOT IN (SELECT rowid FROM agent_facts WHERE key = ? AND kind = ?
                                      ORDER BY seq DESC, rowid DESC LIMIT ?)
                    """,
                    (key, fact.kind, _stale_before(), key, fact.kind, FACTS_PER_KIND),
                )

    def record_tool_facts(self, agent_name: str, tool_name: str, arguments: str, result: str) -> None:
        self._store_facts(agent_name, from_tool_call(tool_name, arguments, result))

    def record_answer(self, agent_name: str, answer: str) -> None:
        """An agent finished a run: mark it most recently active and keep what it reported."""
        self._store_facts(agent_name, from_text(answer), ran=True)

    @staticmethod
    def _fact(row: sqlite3.Row, stale_before: float) -> Fact:
        status = row["status"]
        if row["kind"] == "draft" and status == "open" and row["updated"] < stale_before:
            status = "stale"  # probably sent or deleted outside the agent's tools
        return Fact(row["kind"], row["value"], row["label"], status, row["source"])

    def facts(self) -> Dict[str, List[Fact]]:
        """Every agent's facts by canonical name, newest first."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT a.name, f.kind, f.value, f.label, f.status, f.source, f.updated FROM agent_facts f "
                "JOIN agents a ON a.key = f.key ORDER BY f.seq DESC, f.rowid DESC"
            ).fetchall()
        stale_before = _stale_before()
        out: Dict[str, List[Fact]] = {}
        for r in rows:
            out.setdefault(r["name"], []).append(self._fact(r, stale_before))
        return out

    def facts_for(self, agent_name: str) -> List[Fact]:
        """One agent's facts, newest first."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT kind, value, label, status, source, updated FROM agent_facts WHERE key = ? ORDER BY seq DESC, rowid DESC",
                (agent_key(agent_name),),
            ).fetchall()
        stale_before = _stale_before()
        return [self._fact(r, stale_before) for r in rows]

    def owners(self, kind: str, value: str) -> List[str]:
        """Agents that acted on this draft, thread or contact (written, not just seen)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT a.name FROM agent_facts f JOIN agents a ON a.key = f.key "
                "WHERE f.kind = ? AND f.value = ? AND f.source = 'write' ORDER BY a.last_seq DESC",
                (kind, value),
            ).fetchall()
        return [r["name"] for r in rows]


_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_ROSTER_PATH = _DATA_DIR / "execution_agents" / "roster.json"

_agent_roster = AgentRoster(_ROSTER_PATH)


def get_agent_roster() -> AgentRoster:
    """Get the singleton roster instance."""
    return _agent_roster
