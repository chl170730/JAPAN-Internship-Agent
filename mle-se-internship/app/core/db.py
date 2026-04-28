from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from app.core.models import JobOpening, ResolveOutcome, SearchOutcome, SourceCandidate
from app.core.url_rules import normalize_url


class Database:
    def __init__(self, path: str | Path = "data/internships.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS resolution_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_query TEXT NOT NULL,
                    canonical_company TEXT NOT NULL,
                    status TEXT NOT NULL,
                    queries_json TEXT NOT NULL,
                    candidates_json TEXT NOT NULL,
                    notes_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS confirmed_sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_query TEXT NOT NULL,
                    canonical_company TEXT NOT NULL,
                    start_url TEXT NOT NULL UNIQUE,
                    source_type TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    reason TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL,
                    dedupe_key TEXT NOT NULL UNIQUE,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL,
                    category TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    apply_url TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    skills_requirements TEXT NOT NULL,
                    deadline TEXT NOT NULL,
                    evidence_text TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    outcome_status TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    checked_urls_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    errors_json TEXT NOT NULL,
                    jobs_found INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS job_status_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER NOT NULL,
                    old_status TEXT NOT NULL,
                    new_status TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );
                """
            )

    def reset(self) -> dict[str, int]:
        tables = ["job_status_events", "crawl_runs", "jobs", "confirmed_sources", "resolution_sessions"]
        with self.connect() as conn:
            counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}
            for table in tables:
                conn.execute(f"DELETE FROM {table}")
            conn.execute("DELETE FROM sqlite_sequence")
        return counts

    def find_confirmed_source(self, company_query: str) -> dict[str, object] | None:
        needle = company_query.strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM confirmed_sources
                WHERE enabled = 1 AND (lower(company_query) = ? OR lower(canonical_company) = ?)
                ORDER BY confidence DESC, id DESC
                LIMIT 1
                """,
                (needle, needle),
            ).fetchone()
        return dict(row) if row else None

    def list_sources(self, enabled_only: bool = False) -> list[dict[str, object]]:
        query = "SELECT * FROM confirmed_sources"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY created_at DESC"
        with self.connect() as conn:
            rows = conn.execute(query).fetchall()
        return [dict(row) for row in rows]

    def get_source(self, source_id: int) -> dict[str, object] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM confirmed_sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row) if row else None

    def save_resolution(self, outcome: ResolveOutcome) -> ResolveOutcome:
        now = datetime.now(tz=UTC).isoformat()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO resolution_sessions
                (company_query, canonical_company, status, queries_json, candidates_json, notes_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome.company_query,
                    outcome.canonical_company,
                    outcome.status,
                    json.dumps(outcome.queries, ensure_ascii=False),
                    json.dumps([item.model_dump() for item in outcome.candidates], ensure_ascii=False),
                    json.dumps(outcome.notes, ensure_ascii=False),
                    now,
                ),
            )
            outcome.session_id = int(cursor.lastrowid)
        return outcome

    def get_resolution(self, session_id: int) -> ResolveOutcome | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM resolution_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            return None
        return ResolveOutcome(
            company_query=row["company_query"],
            canonical_company=row["canonical_company"],
            status=row["status"],
            queries=json.loads(row["queries_json"]),
            candidates=[SourceCandidate.model_validate(item) for item in json.loads(row["candidates_json"])],
            notes=json.loads(row["notes_json"]),
            session_id=row["id"],
        )

    def confirm_source(self, company_query: str, canonical_company: str, candidate: SourceCandidate) -> int:
        now = datetime.now(tz=UTC).isoformat()
        start_url = normalize_url(candidate.url)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO confirmed_sources
                (company_query, canonical_company, start_url, source_type, confidence, reason, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(start_url) DO UPDATE SET
                    company_query=excluded.company_query,
                    canonical_company=excluded.canonical_company,
                    source_type=excluded.source_type,
                    confidence=excluded.confidence,
                    reason=excluded.reason,
                    enabled=1
                """,
                (
                    company_query,
                    canonical_company,
                    start_url,
                    candidate.source_type,
                    candidate.confidence,
                    candidate.reason,
                    now,
                ),
            )
            row = conn.execute("SELECT id FROM confirmed_sources WHERE start_url = ?", (start_url,)).fetchone()
        return int(row["id"])

    def set_source_enabled(self, source_id: int, enabled: bool) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE confirmed_sources SET enabled = ? WHERE id = ?", (int(enabled), source_id))

    def delete_source(self, source_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM jobs WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM crawl_runs WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM confirmed_sources WHERE id = ?", (source_id,))

    def save_outcome(self, source_id: int | None, outcome: SearchOutcome) -> int:
        now = datetime.now(tz=UTC).isoformat()
        with self.connect() as conn:
            if source_id:
                conn.execute("UPDATE confirmed_sources SET last_checked_at = ? WHERE id = ?", (now, source_id))
                current_keys = [_job_key(job) for job in outcome.jobs]
                if current_keys:
                    placeholders = ", ".join("?" for _ in current_keys)
                    conn.execute(
                        f"DELETE FROM jobs WHERE source_id = ? AND dedupe_key NOT IN ({placeholders})",
                        (source_id, *current_keys),
                    )
                elif outcome.checked_urls and outcome.status != "error":
                    conn.execute("DELETE FROM jobs WHERE source_id = ?", (source_id,))
            for job in outcome.jobs:
                dedupe_key = _job_key(job)
                existing = conn.execute("SELECT id, status, first_seen_at FROM jobs WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE jobs SET
                            source_id=?, company=?, title=?, location=?, category=?, tags_json=?, status=?,
                            source_url=?, apply_url=?, summary=?, skills_requirements=?, deadline=?,
                            evidence_text=?, confidence=?, last_seen_at=?
                        WHERE dedupe_key=?
                        """,
                        (
                            source_id or 0,
                            job.company,
                            job.title,
                            job.location,
                            job.category,
                            json.dumps(job.tags, ensure_ascii=False),
                            job.status,
                            job.source_url,
                            job.apply_url or job.source_url,
                            job.summary,
                            job.skills_requirements,
                            job.deadline,
                            job.evidence_text,
                            job.confidence,
                            now,
                            dedupe_key,
                        ),
                    )
                    if existing["status"] != job.status:
                        conn.execute(
                            "INSERT INTO job_status_events (job_id, old_status, new_status, changed_at) VALUES (?, ?, ?, ?)",
                            (existing["id"], existing["status"], job.status, now),
                        )
                else:
                    conn.execute(
                        """
                        INSERT INTO jobs
                        (source_id, dedupe_key, company, title, location, category, tags_json, status,
                         source_url, apply_url, summary, skills_requirements, deadline, evidence_text,
                         confidence, first_seen_at, last_seen_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            source_id or 0,
                            dedupe_key,
                            job.company,
                            job.title,
                            job.location,
                            job.category,
                            json.dumps(job.tags, ensure_ascii=False),
                            job.status,
                            job.source_url,
                            job.apply_url or job.source_url,
                            job.summary,
                            job.skills_requirements,
                            job.deadline,
                            job.evidence_text,
                            job.confidence,
                            now,
                            now,
                        ),
                    )
            conn.execute(
                """
                INSERT INTO crawl_runs
                (source_id, started_at, finished_at, outcome_status, confidence, checked_urls_json, evidence_json, errors_json, jobs_found)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    now,
                    now,
                    outcome.status,
                    outcome.confidence,
                    json.dumps(outcome.checked_urls, ensure_ascii=False),
                    json.dumps([item.model_dump() for item in outcome.evidence], ensure_ascii=False),
                    json.dumps(outcome.errors, ensure_ascii=False),
                    len(outcome.jobs),
                ),
            )
        return len(outcome.jobs)

    def list_jobs(self, query: str = "", status: str = "", category: str = "", company: str = "") -> list[dict[str, object]]:
        clauses: list[str] = []
        params: list[object] = []
        if query:
            clauses.append("(lower(title) LIKE ? OR lower(summary) LIKE ? OR lower(skills_requirements) LIKE ?)")
            needle = f"%{query.lower()}%"
            params.extend([needle, needle, needle])
        if status:
            clauses.append("status = ?")
            params.append(status)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if company:
            clauses.append("company = ?")
            params.append(company)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(f"SELECT * FROM jobs {where} ORDER BY datetime(last_seen_at) DESC LIMIT 500", tuple(params)).fetchall()
        return [_job_row(row) for row in rows]

    def recent_runs(self, limit: int = 20) -> list[dict[str, object]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, s.canonical_company, s.start_url
                FROM crawl_runs r
                LEFT JOIN confirmed_sources s ON s.id = r.source_id
                ORDER BY r.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["checked_urls"] = json.loads(row["checked_urls_json"])
            item["evidence"] = json.loads(row["evidence_json"])
            item["errors"] = json.loads(row["errors_json"])
            items.append(item)
        return items

    def stats(self) -> dict[str, object]:
        with self.connect() as conn:
            total_jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            open_jobs = conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'open'").fetchone()[0]
            unknown_jobs = conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'unknown'").fetchone()[0]
            sources = conn.execute("SELECT COUNT(*) FROM confirmed_sources WHERE enabled = 1").fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM crawl_runs").fetchone()[0]
            companies = conn.execute("SELECT DISTINCT company FROM jobs ORDER BY company").fetchall()
        return {
            "total_jobs": total_jobs,
            "open_jobs": open_jobs,
            "unknown_jobs": unknown_jobs,
            "source_count": sources,
            "run_count": runs,
            "companies": [row["company"] for row in companies],
        }


def _job_key(job: JobOpening) -> str:
    apply_url = normalize_url(job.apply_url or job.source_url)
    if apply_url:
        return apply_url
    return "|".join([job.company.lower(), job.title.lower(), job.location.lower()])


def _job_row(row: sqlite3.Row) -> dict[str, object]:
    item = dict(row)
    item["tags"] = json.loads(row["tags_json"])
    return item
