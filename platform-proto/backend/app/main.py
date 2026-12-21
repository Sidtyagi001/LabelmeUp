"""FastAPI entry point for the local annotation platform prototype."""
import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import SessionLocal, init_db
from .models import User
from .routers import (
    admin,
    annotator,
    auth,
    common,
    intake,
    launch,
    lead,
    lead_tools,
    review,
    storage_configs,
    upload_batches,
)
from .security import hash_password

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def seed_admin():
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if missing."""
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.email == settings.admin_email).first()
        if existing is None:
            db.add(
                User(
                    email=settings.admin_email,
                    password_hash=hash_password(settings.admin_password),
                    role="admin",
                    active=True,
                )
            )
            db.commit()
    finally:
        db.close()


async def _auto_scan_loop():
    """Periodically scan raw sources flagged auto_scan (simple asyncio loop)."""
    interval = max(0, int(settings.auto_scan_interval_seconds))
    if interval <= 0:
        return
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(intake.run_auto_scan_once)
        except Exception:  # noqa: BLE001 - keep the loop alive
            import logging

            logging.getLogger(__name__).exception("auto scan failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_admin()
    task = asyncio.create_task(_auto_scan_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task


app = FastAPI(
    title="Centralized Annotation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(common.router)
app.include_router(admin.router)
app.include_router(intake.router)
app.include_router(storage_configs.router)
app.include_router(launch.router)
app.include_router(lead_tools.router)
app.include_router(upload_batches.router)
if annotator.router is not None:
    app.include_router(annotator.router)
if lead.router is not None:
    app.include_router(lead.router)
if review.router is not None:
    app.include_router(review.router)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _page(name: str):
    path = STATIC_DIR / name
    if not path.is_file():
        return {"detail": "page not found", "page": name}
    return FileResponse(str(path))


@app.get("/")
def index():
    return RedirectResponse("/login")


@app.get("/login")
def login_page():
    return _page("login.html")


@app.get("/admin")
def admin_page():
    return _page("admin.html")


@app.get("/lead")
def lead_page():
    return _page("lead.html")


@app.get("/annotator")
def annotator_page():
    return _page("annotator.html")


@app.get("/storage")
def storage_page():
    return _page("storage.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}
