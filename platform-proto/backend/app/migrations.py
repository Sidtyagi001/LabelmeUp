"""Lightweight in-place SQLite migrations for Iteration 2.

Fresh databases are created directly from the SQLAlchemy models.  Existing
phase-1..7 databases get missing columns added and the legacy QA item table
rebuilt so batch-backed QA items do not require a submission id.
"""
from sqlalchemy import inspect, text


def _table_exists(conn, table):
    return inspect(conn).has_table(table)


def _columns(conn, table):
    return {row[1]: row for row in conn.exec_driver_sql("PRAGMA table_info({})".format(table)).fetchall()}


def _add_column(conn, table, column, ddl):
    if not _table_exists(conn, table):
        return False
    columns = _columns(conn, table)
    if column in columns:
        return False
    conn.exec_driver_sql(
        'ALTER TABLE "{}" ADD COLUMN "{}" {}'.format(table, column, ddl)
    )
    return True


def apply_sqlite_migrations(engine):
    """Apply idempotent schema updates; returns list of changes made."""
    if engine.dialect.name != "sqlite":
        return []
    changes = []
    with engine.begin() as conn:
        additions = [
            ("users", "lead_id", "INTEGER"),
            ("projects", "type", "VARCHAR(20) NOT NULL DEFAULT 'annotation'"),
            ("projects", "lead_id", "INTEGER"),
            ("projects", "default_storage_config_id", "INTEGER"),
            ("qa_jobs", "storage_config_id", "INTEGER"),
            ("qa_job_items", "upload_batch_id", "INTEGER"),
            ("qa_job_items", "part_number", "INTEGER"),
        ]
        for table, column, ddl in additions:
            if _add_column(conn, table, column, ddl):
                changes.append("{}.{}".format(table, column))
        # Rebuild old qa_job_items (submission_id NOT NULL) to allow nullable.
        if _table_exists(conn, "qa_job_items"):
            columns = _columns(conn, "qa_job_items")
            submission_col = columns.get("submission_id")
            if submission_col is not None and int(submission_col[3]) == 1:
                old_rows = conn.exec_driver_sql(
                    "SELECT id, job_id, submission_id, source_bucket, source_key, "
                    "dest_bucket, dest_key, status, error, upload_batch_id, part_number "
                    "FROM qa_job_items"
                ).fetchall()
                conn.exec_driver_sql(
                    "ALTER TABLE qa_job_items RENAME TO qa_job_items_legacy"
                )
                conn.exec_driver_sql(
                    """
                    CREATE TABLE qa_job_items (
                        id INTEGER NOT NULL PRIMARY KEY,
                        job_id INTEGER NOT NULL,
                        submission_id INTEGER,
                        upload_batch_id INTEGER,
                        part_number INTEGER,
                        source_bucket VARCHAR(128) NOT NULL,
                        source_key VARCHAR(1024) NOT NULL,
                        dest_bucket VARCHAR(128) NOT NULL,
                        dest_key VARCHAR(1024) NOT NULL,
                        status VARCHAR(20) NOT NULL,
                        error TEXT,
                        FOREIGN KEY(job_id) REFERENCES qa_jobs (id),
                        FOREIGN KEY(submission_id) REFERENCES submissions (id),
                        FOREIGN KEY(upload_batch_id) REFERENCES upload_batches (id)
                    )
                    """
                )
                if old_rows:
                    conn.exec_driver_sql(
                        "INSERT INTO qa_job_items (id, job_id, submission_id, "
                        "upload_batch_id, part_number, source_bucket, source_key, "
                        "dest_bucket, dest_key, status, error) "
                        "SELECT id, job_id, submission_id, upload_batch_id, "
                        "part_number, source_bucket, source_key, dest_bucket, "
                        "dest_key, status, error FROM qa_job_items_legacy"
                    )
                conn.exec_driver_sql("DROP TABLE qa_job_items_legacy")
                changes.append("qa_job_items.rebuild_nullable_submission_id")
    return changes
