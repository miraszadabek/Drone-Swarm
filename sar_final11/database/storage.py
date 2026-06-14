"""
Mission Storage — SQLite logger for SAR drone swarm.
Records utility decisions, victim events, and mission summaries.
"""
import sqlite3
import time
import os

from config.settings import DB_PATH


class MissionStorage:
    def __init__(self):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self._init_tables()

    def _init_tables(self):
        with sqlite3.connect(DB_PATH) as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS utility_decisions (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp  REAL,
                    drone_id   INTEGER,
                    reason     TEXT,
                    score      REAL
                );
                CREATE TABLE IF NOT EXISTS victim_events (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp  REAL,
                    drone_id   INTEGER,
                    victim_id  INTEGER,
                    priority   TEXT,
                    x          REAL,
                    y          REAL
                );
                CREATE TABLE IF NOT EXISTS mission_summaries (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp      REAL,
                    coverage_pct   REAL,
                    victims_found  INTEGER,
                    total_decisions INTEGER,
                    elapsed_seconds REAL
                );
            """)
            self._ensure_column(c, "utility_decisions", "timestamp", "REAL")
            self._ensure_column(c, "victim_events", "timestamp", "REAL")
            self._ensure_column(c, "mission_summaries", "timestamp", "REAL")
            self._ensure_column(c, "mission_summaries", "total_decisions", "INTEGER")
            self._ensure_column(c, "mission_summaries", "elapsed_seconds", "REAL")

    def _ensure_column(self, connection, table: str, column: str, column_type: str):
        columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    def save_utility_decision(self, drone_id: int, reason: str, score: float):
        with sqlite3.connect(DB_PATH) as c:
            c.execute(
                "INSERT INTO utility_decisions (timestamp,drone_id,reason,score) VALUES (?,?,?,?)",
                (time.time(), drone_id, reason, score)
            )

    def save_victim_event(self, drone_id: int, victim_id: int,
                          priority: str, x: float, y: float):
        with sqlite3.connect(DB_PATH) as c:
            c.execute(
                "INSERT INTO victim_events (timestamp,drone_id,victim_id,priority,x,y) VALUES (?,?,?,?,?,?)",
                (time.time(), drone_id, victim_id, priority, x, y)
            )

    def save_mission_summary(self, coverage: float, found: int,
                             total_decisions: int, elapsed: float):
        with sqlite3.connect(DB_PATH) as c:
            c.execute(
                "INSERT INTO mission_summaries "
                "(timestamp,coverage_pct,victims_found,total_decisions,elapsed_seconds) "
                "VALUES (?,?,?,?,?)",
                (time.time(), coverage, found, total_decisions, elapsed)
            )
