"""One-time launch tokens, custom-protocol URLs and browser launch page.

Tokens are random URL-safe strings.  Only their SHA-256 hash is stored in
``launch_tokens``; they expire (short TTL) and can be consumed exactly once via
an atomic conditional UPDATE.  A consumed token is exchanged for a normal JWT
(and the launch page stores that JWT in localStorage for the role dashboard).
"""
import hashlib
import html
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..lead_scope import annotator_visible, project_visible
from ..models import (
    DataAssignment,
    DataItem,
    LaunchToken,
    Project,
    UploadBatch,
    User,
    utcnow,
)
from ..schemas import LaunchConsumeRequest, LaunchTokenRequest, UserOut
from ..security import audit, create_access_token, get_current_user, require_roles

router = APIRouter(tags=["launch"])

PROTOCOL_SCHEME = "labelme-platform"
ROLE_HOME = {"admin": "/admin", "lead": "/lead", "annotator": "/annotator"}
ROLE_ACTIONS = {
    "admin": {"dashboard"},
    "lead": {"review", "dashboard"},
    "annotator": {"annotate", "dashboard"},
}
DEFAULT_ACTION = {"admin": "dashboard", "lead": "review", "annotator": "annotate"}


def _hash_token(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _check_data_item_access(db, user, data_item_id):
    item = db.get(DataItem, data_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Data item not found")
    if user.role == "annotator":
        own = (
            db.query(DataAssignment)
            .filter(
                DataAssignment.data_item_id == item.id,
                DataAssignment.annotator_id == user.id,
            )
            .first()
        )
        if own is None:
            raise HTTPException(status_code=404, detail="Data item not found")
    elif user.role == "lead":
        project = db.get(Project, item.project_id)
        if project is None or not project_visible(project, user):
            raise HTTPException(status_code=404, detail="Data item not found")
    return item


def _check_batch_access(db, user, batch_id):
    batch = db.get(UploadBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Upload batch not found")
    if user.role == "annotator":
        if batch.annotator_id != user.id:
            raise HTTPException(status_code=404, detail="Upload batch not found")
    elif user.role == "lead":
        project = db.get(Project, batch.project_id)
        annotator = db.get(User, batch.annotator_id)
        if (
            project is None
            or not project_visible(project, user)
            or annotator is None
            or not annotator_visible(annotator, user)
        ):
            raise HTTPException(status_code=404, detail="Upload batch not found")
    return batch


def _protocol_url(base_url, token, action):
    query = urlencode({"server": base_url, "token": token, "action": action})
    return "{}://launch?{}".format(PROTOCOL_SCHEME, query)


@router.post("/api/launch/tokens", status_code=201)
def create_launch_token(
    request: Request,
    body: LaunchTokenRequest = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    body = body or LaunchTokenRequest()
    action = body.action or DEFAULT_ACTION[user.role]
    if action not in ROLE_ACTIONS[user.role]:
        raise HTTPException(
            status_code=403,
            detail="Role '{}' cannot launch action '{}'".format(user.role, action),
        )
    if body.data_item_id is not None:
        _check_data_item_access(db, user, body.data_item_id)
    if body.upload_batch_id is not None:
        _check_batch_access(db, user, body.upload_batch_id)
    ttl = body.ttl_seconds or settings.launch_token_expires_seconds
    ttl = max(10, min(1800, int(ttl)))
    token = secrets.token_urlsafe(32)
    now = utcnow()
    expires = now + timedelta(seconds=ttl)
    row = LaunchToken(
        token_hash=_hash_token(token),
        user_id=user.id,
        action=action,
        data_item_id=body.data_item_id,
        upload_batch_id=body.upload_batch_id,
        expires_at=expires,
        created_at=now,
    )
    db.add(row)
    db.flush()
    audit(
        db,
        user.id,
        "launch.token.create",
        "launch_token",
        row.id,
        "action={} ttl={} data_item={} batch={}".format(
            action, ttl, body.data_item_id, body.upload_batch_id
        ),
    )
    db.commit()
    base = str(request.base_url).rstrip("/")
    return {
        "token": token,
        "token_type": "launch",
        "action": action,
        "user_id": user.id,
        "expires_at": expires.isoformat(),
        "expires_in": ttl,
        "launch_url": "{}/launch/{}".format(base, token),
        "protocol_url": _protocol_url(base, token, action),
        "data_item_id": body.data_item_id,
        "upload_batch_id": body.upload_batch_id,
    }


def _consume(db, token, expected_action=None):
    token_hash = _hash_token(token)
    now = utcnow()
    row = (
        db.query(LaunchToken)
        .filter(LaunchToken.token_hash == token_hash)
        .first()
    )
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise HTTPException(
            status_code=401, detail="Invalid, used or expired launch token"
        )
    if expected_action is not None and row.action != expected_action:
        raise HTTPException(
            status_code=400,
            detail="Launch token action '{}' cannot open '{}'".format(
                row.action, expected_action
            ),
        )
    user = db.get(User, row.user_id)
    if user is None or not user.active:
        raise HTTPException(status_code=401, detail="User inactive or missing")
    result = db.execute(
        update(LaunchToken)
        .where(
            LaunchToken.id == row.id,
            LaunchToken.used_at.is_(None),
            LaunchToken.expires_at > now,
        )
        .values(used_at=now)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=401, detail="Invalid, used or expired launch token"
        )
    row.used_at = now
    audit(
        db,
        user.id,
        "launch.consume",
        "launch_token",
        row.id,
        "action={} data_item={} batch={}".format(
            row.action, row.data_item_id, row.upload_batch_id
        ),
    )
    db.commit()
    db.refresh(user)
    return row, user


@router.post("/api/launch/consume")
def consume_launch_token(
    body: LaunchConsumeRequest, db: Session = Depends(get_db)
):
    row, user = _consume(db, body.token)
    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "action": row.action,
        "data_item_id": row.data_item_id,
        "upload_batch_id": row.upload_batch_id,
        "user": UserOut.model_validate(user).model_dump(),
    }


def _launch_error_page(message, status_code):
    page = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Launch failed - Annotation Platform</title>
<link rel="stylesheet" href="/static/styles.css"></head><body><main>
<h1>Launch failed</h1><section class="card"><p>{}</p>
<p><a href="/login">Sign in instead</a></p></section></main></body></html>""".format(
        html.escape(message)
    )
    return HTMLResponse(page, status_code=status_code, headers={"Cache-Control": "no-store"})


@router.get("/launch/{token}")
def launch_page(token: str, db: Session = Depends(get_db)):
    """Consume a dashboard launch token and seed the browser session."""
    try:
        row, user = _consume(db, token, expected_action="dashboard")
    except HTTPException as exc:
        return _launch_error_page(str(exc.detail), exc.status_code)
    access_token = create_access_token(user)
    user_json = json.dumps(UserOut.model_validate(user).model_dump(mode="json"))
    token_json = json.dumps(access_token)
    home = ROLE_HOME.get(user.role, "/login")
    # Escape '<' so a user-controlled email can never close the script tag.
    user_json = user_json.replace("<", "\\u003c")
    token_json = token_json.replace("<", "\\u003c")
    page = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Opening dashboard...</title></head><body>
<p>Opening your dashboard...</p>
<script>
localStorage.setItem("lp_token", {token});
localStorage.setItem("lp_user", {user});
window.location.replace({home});
</script>
<noscript><a href="/login">Continue to login</a></noscript>
</body></html>""".format(
        token=token_json, user=user_json, home=json.dumps(home)
    )
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
