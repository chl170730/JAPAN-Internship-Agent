from __future__ import annotations

from datetime import date
from pathlib import Path

from app.core.db import Database


def generate_report(db: Database, report_date: date | None = None, output_dir: str | Path = "reports") -> Path:
    day = report_date or date.today()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"{day.isoformat()}.md"
    jobs = db.list_jobs()
    runs = db.recent_runs(limit=20)
    lines = [
        f"# Japan Internship Frontier Report - {day.isoformat()}",
        "",
        f"- Total jobs: {len(jobs)}",
        f"- Open jobs: {sum(1 for job in jobs if job['status'] == 'open')}",
        f"- Recent runs: {len(runs)}",
        "",
        "## Open Jobs",
    ]
    for job in jobs:
        if job["status"] != "open":
            continue
        lines.extend(
            [
                "",
                f"### {job['company']} - {job['title']}",
                f"- Category: {job['category']}",
                f"- Location: {job['location']}",
                f"- Apply: {job['apply_url']}",
                f"- Skills: {job['skills_requirements'] or 'Unknown'}",
                f"- Evidence: {job['evidence_text'][:240]}",
            ]
        )
    lines.extend(["", "## Recent Runs"])
    for run in runs:
        lines.append(f"- {run.get('canonical_company') or 'Unknown'}: {run['outcome_status']} ({run['jobs_found']} jobs)")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
