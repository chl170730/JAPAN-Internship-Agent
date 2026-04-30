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

                CREATE TABLE IF NOT EXISTS crawl_page_visits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    parent_url TEXT,
                    depth INTEGER NOT NULL,
                    priority REAL NOT NULL,
                    fetch_status TEXT NOT NULL,
                    http_status INTEGER NOT NULL,
                    page_type TEXT NOT NULL,
                    recommended_action TEXT NOT NULL,
                    should_continue INTEGER NOT NULL,
                    confidence REAL NOT NULL,
                    evidence_text TEXT NOT NULL,
                    error TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_link_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    from_url TEXT NOT NULL,
                    to_url TEXT NOT NULL,
                    link_text TEXT NOT NULL,
                    score REAL NOT NULL,
                    accepted INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    depth INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_job_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    source_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    status TEXT NOT NULL,
                    accepted INTEGER NOT NULL,
                    rejection_reasons_json TEXT NOT NULL,
                    evidence_text TEXT NOT NULL,
                    confidence REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_page_digests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    rendered INTEGER NOT NULL,
                    render_method TEXT NOT NULL,
                    block_count INTEGER NOT NULL,
                    link_count INTEGER NOT NULL,
                    action_count INTEGER NOT NULL,
                    top_blocks_json TEXT NOT NULL,
                    top_links_json TEXT NOT NULL,
                    open_signals_json TEXT NOT NULL,
                    closed_signals_json TEXT NOT NULL,
                    noise_removed_json TEXT NOT NULL,
                    uncertainties_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_frontier_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    from_url TEXT NOT NULL,
                    to_url TEXT NOT NULL,
                    link_text TEXT NOT NULL,
                    priority REAL NOT NULL,
                    accepted INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    depth INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_retry_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    attempt INTEGER NOT NULL,
                    trigger TEXT NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    queued_urls_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS crawl_debug_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL UNIQUE,
                    why_no_jobs TEXT NOT NULL,
                    open_signals_json TEXT NOT NULL,
                    close_signals_json TEXT NOT NULL,
                    frontier_left_json TEXT NOT NULL,
                    verifier_notes_json TEXT NOT NULL,
                    termination_reason TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS job_status_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER NOT NULL,
                    old_status TEXT NOT NULL,
                    new_status TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_crawl_page_visits_run_id ON crawl_page_visits(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_link_decisions_run_id ON crawl_link_decisions(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_job_candidates_run_id ON crawl_job_candidates(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_page_digests_run_id ON crawl_page_digests(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_frontier_events_run_id ON crawl_frontier_events(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_retry_attempts_run_id ON crawl_retry_attempts(run_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_runs_source_id ON crawl_runs(source_id);
                """
            )
            _ensure_column(conn, "crawl_debug_summaries", "termination_reason", "TEXT NOT NULL DEFAULT ''")

    def reset(self) -> dict[str, int]:
        tables = [
            "job_status_events",
            "crawl_debug_summaries",
            "crawl_retry_attempts",
            "crawl_frontier_events",
            "crawl_page_digests",
            "crawl_job_candidates",
            "crawl_link_decisions",
            "crawl_page_visits",
            "crawl_runs",
            "jobs",
            "confirmed_sources",
            "resolution_sessions",
        ]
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

    def seed_test_sources(self) -> list[int]:
        seeds = [
            ("Rakuten", "Rakuten", "https://global.rakuten.com/corp/careers/graduates/recruit_engineer/"),
            ("NRI", "野村総合研究所 (NRI)", "https://working.nri.co.jp/recruit/2028/"),
            ("Mercari", "Mercari", "https://careers.mercari.com/en/new-graduates/"),
            ("Preferred Networks", "Preferred Networks", "https://www.preferred.jp/en/careers/internship"),
            ("Sony Japan", "Sony Japan", "https://www.sony.com/en/SonyInfo/Careers/japan/"),
        ]
        ids: list[int] = []
        for query, canonical, url in seeds:
            ids.append(
                self.confirm_source(
                    query,
                    canonical,
                    SourceCandidate(
                        url=url,
                        title=f"{canonical} official recruiting test source",
                        snippet="Official test source for evidence-driven agent smoke tests.",
                        source_type="official_recruiting_page",
                        confidence=0.95,
                        reason="Seeded official test source.",
                    ),
                )
            )
        return ids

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
            cursor = conn.execute(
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
            run_id = int(cursor.lastrowid)
            self._save_debug_report(conn, run_id, outcome)
        return len(outcome.jobs)

    def _save_debug_report(self, conn: sqlite3.Connection, run_id: int, outcome: SearchOutcome) -> None:
        debug = outcome.debug_report
        for visit in debug.page_visits:
            conn.execute(
                """
                INSERT INTO crawl_page_visits
                (run_id, url, final_url, parent_url, depth, priority, fetch_status, http_status,
                 page_type, recommended_action, should_continue, confidence, evidence_text, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    visit.url,
                    visit.final_url,
                    visit.parent_url,
                    visit.depth,
                    visit.priority,
                    visit.fetch_status,
                    visit.http_status,
                    visit.page_type,
                    visit.recommended_action,
                    int(visit.should_continue),
                    visit.confidence,
                    visit.evidence_text,
                    visit.error,
                ),
            )
        for link in debug.link_decisions:
            conn.execute(
                """
                INSERT INTO crawl_link_decisions
                (run_id, from_url, to_url, link_text, score, accepted, reason, depth)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    link.from_url,
                    link.to_url,
                    link.link_text,
                    link.score,
                    int(link.accepted),
                    link.reason,
                    link.depth,
                ),
            )
        for candidate in debug.job_candidates:
            conn.execute(
                """
                INSERT INTO crawl_job_candidates
                (run_id, source_url, title, category, status, accepted, rejection_reasons_json, evidence_text, confidence)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    candidate.source_url,
                    candidate.title,
                    candidate.category,
                    candidate.status,
                    int(candidate.accepted),
                    json.dumps(candidate.rejection_reasons, ensure_ascii=False),
                    candidate.evidence_text,
                    candidate.confidence,
                ),
            )
        for digest in debug.digests:
            conn.execute(
                """
                INSERT INTO crawl_page_digests
                (run_id, url, rendered, render_method, block_count, link_count, action_count,
                 top_blocks_json, top_links_json, open_signals_json, closed_signals_json,
                 noise_removed_json, uncertainties_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    digest.url,
                    int(digest.rendered),
                    digest.render_method,
                    digest.block_count,
                    digest.link_count,
                    digest.action_count,
                    digest.top_blocks_json,
                    digest.top_links_json,
                    digest.open_signals_json,
                    digest.closed_signals_json,
                    digest.noise_removed_json,
                    digest.uncertainties_json,
                ),
            )
        for event in debug.frontier_events:
            conn.execute(
                """
                INSERT INTO crawl_frontier_events
                (run_id, from_url, to_url, link_text, priority, accepted, reason, event_type, depth)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    event.from_url,
                    event.to_url,
                    event.link_text,
                    event.priority,
                    int(event.accepted),
                    event.reason,
                    event.event_type,
                    event.depth,
                ),
            )
        for retry in debug.retry_attempts:
            conn.execute(
                """
                INSERT INTO crawl_retry_attempts
                (run_id, attempt, trigger, action, reason, queued_urls_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    retry.attempt,
                    retry.trigger,
                    retry.action,
                    retry.reason,
                    json.dumps(retry.queued_urls, ensure_ascii=False),
                ),
            )
        conn.execute(
            """
            INSERT INTO crawl_debug_summaries
            (run_id, why_no_jobs, open_signals_json, close_signals_json, frontier_left_json, verifier_notes_json, termination_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                debug.why_no_jobs,
                json.dumps(debug.open_signals, ensure_ascii=False),
                json.dumps(debug.close_signals, ensure_ascii=False),
                json.dumps([item.model_dump() for item in debug.frontier_left], ensure_ascii=False),
                json.dumps(debug.verifier_notes, ensure_ascii=False),
                debug.termination_reason,
            ),
        )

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

    def delete_job(self, job_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM job_status_events WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def recent_runs(self, limit: int = 20) -> list[dict[str, object]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, s.canonical_company, s.start_url,
                       (SELECT COUNT(*) FROM crawl_page_visits pv WHERE pv.run_id = r.id) AS page_visit_count,
                       (SELECT COUNT(*) FROM crawl_link_decisions ld WHERE ld.run_id = r.id AND ld.accepted = 1) AS accepted_link_count,
                       (SELECT COUNT(*) FROM crawl_job_candidates jc WHERE jc.run_id = r.id) AS job_candidate_count,
                       (SELECT why_no_jobs FROM crawl_debug_summaries ds WHERE ds.run_id = r.id) AS why_no_jobs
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

    def get_run(self, run_id: int) -> dict[str, object] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT r.*, s.canonical_company, s.start_url
                FROM crawl_runs r
                LEFT JOIN confirmed_sources s ON s.id = r.source_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            if not row:
                return None
            page_visits = conn.execute("SELECT * FROM crawl_page_visits WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            link_decisions = conn.execute(
                "SELECT * FROM crawl_link_decisions WHERE run_id = ? ORDER BY accepted DESC, score DESC, id LIMIT 500",
                (run_id,),
            ).fetchall()
            job_candidates = conn.execute("SELECT * FROM crawl_job_candidates WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            digests = conn.execute("SELECT * FROM crawl_page_digests WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            frontier_events = conn.execute("SELECT * FROM crawl_frontier_events WHERE run_id = ? ORDER BY id LIMIT 800", (run_id,)).fetchall()
            retry_attempts = conn.execute("SELECT * FROM crawl_retry_attempts WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            debug = conn.execute("SELECT * FROM crawl_debug_summaries WHERE run_id = ?", (run_id,)).fetchone()

        item = dict(row)
        item["checked_urls"] = json.loads(row["checked_urls_json"])
        item["evidence"] = json.loads(row["evidence_json"])
        item["errors"] = json.loads(row["errors_json"])
        item["page_visits"] = [dict(visit) for visit in page_visits]
        item["link_decisions"] = [dict(link) for link in link_decisions]
        item["job_candidates"] = [_job_candidate_row(candidate) for candidate in job_candidates]
        item["digests"] = [_digest_row(digest) for digest in digests]
        item["frontier_events"] = [dict(event) for event in frontier_events]
        item["retry_attempts"] = [_retry_row(retry) for retry in retry_attempts]
        if debug:
            verifier_notes = json.loads(debug["verifier_notes_json"])
            item["debug"] = {
                "why_no_jobs": debug["why_no_jobs"],
                "open_signals": json.loads(debug["open_signals_json"]),
                "close_signals": json.loads(debug["close_signals_json"]),
                "frontier_left": json.loads(debug["frontier_left_json"]),
                "verifier_notes": verifier_notes,
                "termination_reason": debug["termination_reason"] if "termination_reason" in debug.keys() else "",
            }
        else:
            item["debug"] = {"why_no_jobs": "", "open_signals": [], "close_signals": [], "frontier_left": [], "verifier_notes": []}
        return item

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
    if _looks_like_generic_apply_url(apply_url):
        return "|".join(
            [
                "generic-apply",
                job.company.lower().strip(),
                job.title.lower().strip(),
                job.location.lower().strip(),
                normalize_url(job.source_url).lower(),
            ]
        )
    if apply_url:
        return apply_url
    return "|".join([job.company.lower(), job.title.lower(), job.location.lower()])


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _looks_like_generic_apply_url(url: str) -> bool:
    lower = (url or "").lower()
    return any(
        marker in lower
        for marker in [
            "ac.ebis.ne.jp",
            "tr_set.php",
            "tracking",
            "track",
            "redirect",
            "login",
            "personal",
            "mypage",
        ]
    )


def _job_row(row: sqlite3.Row) -> dict[str, object]:
    item = dict(row)
    item["tags"] = json.loads(row["tags_json"])
    return item


def _job_candidate_row(row: sqlite3.Row) -> dict[str, object]:
    item = dict(row)
    item["rejection_reasons"] = json.loads(row["rejection_reasons_json"])
    return item


def _digest_row(row: sqlite3.Row) -> dict[str, object]:
    item = dict(row)
    for key in [
        "top_blocks_json",
        "top_links_json",
        "open_signals_json",
        "closed_signals_json",
        "noise_removed_json",
        "uncertainties_json",
    ]:
        item[key.removesuffix("_json")] = json.loads(row[key])
    return item


def _retry_row(row: sqlite3.Row) -> dict[str, object]:
    item = dict(row)
    item["queued_urls"] = json.loads(row["queued_urls_json"])
    return item
