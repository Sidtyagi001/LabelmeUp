"""Project-wise data item stats shared by admin and lead panels."""
from sqlalchemy import func

from .models import DataItem

STATUSES = (
    "unassigned",
    "assigned",
    "downloaded",
    "in_progress",
    "submitted",
    "approved",
    "rejected",
)


def project_stats_rows(db, projects):
    project_ids = [p.id for p in projects]
    grouped = {}
    if project_ids:
        rows = (
            db.query(DataItem.project_id, DataItem.status, func.count(DataItem.id))
            .filter(DataItem.project_id.in_(project_ids))
            .group_by(DataItem.project_id, DataItem.status)
            .all()
        )
        for pid, status, count in rows:
            grouped.setdefault(pid, {})[status] = int(count)
    result = []
    for project in projects:
        counts = grouped.get(project.id, {})
        total = sum(counts.values())
        pending = counts.get("unassigned", 0)
        shared = total - pending
        result.append(
            {
                "project_id": project.id,
                "project_name": project.name,
                "project_type": project.type,
                "lead_id": project.lead_id,
                "total": total,
                "shared": shared,
                "pending": pending,
                "assigned": counts.get("assigned", 0),
                "downloaded": counts.get("downloaded", 0),
                "in_progress": counts.get("in_progress", 0),
                "submitted": counts.get("submitted", 0),
                "approved": counts.get("approved", 0),
                "rejected": counts.get("rejected", 0),
                "by_status": {s: counts.get(s, 0) for s in STATUSES},
            }
        )
    return result
