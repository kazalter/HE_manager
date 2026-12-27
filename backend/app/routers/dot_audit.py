"""Opt-in, independently authenticated metadata-only maintenance lane.

Interactive assistant proposals and normal user authorization are unchanged.
This router never opens, moves, deletes, downloads, or rewrites media files.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Column, DateTime, Integer, String, Text, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import database, models, tagging
from ..assistant.proposals import full_tags, public_snapshot
from ..assistant.schemas import MediaPatch
from ..assistant.store import canonical_json, input_hash, write_transaction
from ..services.media_operation_guard import project_mutation

router = APIRouter(prefix="/assistant/internal/dot-audit", tags=["dot-audit"], include_in_schema=False)
MAX_BODY = 16384
FIELDS = {"title", "artist", "source_url", "add_tags", "remove_tag_ids"}
_NONCES: dict[str, int] = {}
_NONCE_LOCK = threading.Lock()


class DotAuditEntry(database.Base):
    """Private and atomic receipt of one successful metadata-only write."""
    __tablename__ = "dot_audit_entries"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    nonce = Column(String(32), nullable=False, unique=True)
    media_id = Column(Integer, nullable=False, index=True)
    revision_before = Column(String(64), nullable=False)
    revision_after = Column(String(64), nullable=False)
    changes_json = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    media_id: int = Field(gt=0, le=2147483647)


class EditRequest(SnapshotRequest):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    patch: dict
    evidence: str = Field(min_length=12, max_length=1000)
    confidence: float = Field(ge=0.90, le=1.0)


def key_file() -> Path:
    return Path(os.environ.get("HE_DOT_AUDIT_PUBLIC_KEY_FILE", "/data/dot-audit/client-public.pem"))


def verify_signature(action: str, stamp: str, nonce: str, signature: str, body: bytes) -> bool:
    if action not in {"snapshot", "preview", "apply"}:
        return False
    try:
        pub = key_file()
        if not pub.is_file() or pub.stat().st_size > 4096:
            return False
        if not re.fullmatch(r"[0-9]{10}", stamp) or abs(time.time() - int(stamp)) > 120:
            return False
        if not re.fullmatch(r"[0-9a-f]{32}", nonce) or len(signature) > 100:
            return False
        sig = base64.b64decode(signature, validate=True)
        if len(sig) != 64:
            return False
        message = "\n".join(("POST", f"/v1/he/actions/{action}", stamp, nonce, hashlib.sha256(body).hexdigest())).encode()
        with tempfile.TemporaryDirectory(prefix="he-dot-audit-") as tmp:
            m, s = Path(tmp)/"message", Path(tmp)/"signature"
            m.write_bytes(message)
            s.write_bytes(sig)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", str(pub), "-in", str(m), "-sigfile", str(s)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
            )
        if result.returncode:
            return False
    except (ValueError, OSError, subprocess.SubprocessError):
        return False
    with _NONCE_LOCK:
        now = int(time.time())
        for old in list(_NONCES):
            if _NONCES[old] < now - 300:
                _NONCES.pop(old)
        if nonce in _NONCES or len(_NONCES) >= 10000:
            return False
        _NONCES[nonce] = now
    return True


def snapshot(row: models.Media) -> tuple[str, dict]:
    # Hash exact values including the file identity and all tag relationships;
    # paths and unsafe URLs never leave the server.
    raw = {
        "id": row.id, "title": row.title, "artist": row.artist,
        "source_url": row.source_url, "source_site": row.source_site,
        "is_missing": bool(row.is_missing), "duplicate_status": row.duplicate_status,
        "folder_id": row.folder_id, "absolute_path": row.absolute_path,
        "relative_path": row.relative_path, "tags": full_tags(row),
    }
    shown = public_snapshot({k: v for k, v in raw.items() if k not in {"absolute_path", "relative_path", "folder_id"}})
    return input_hash(raw), shown


def validate_edit(payload: bytes) -> tuple[EditRequest, dict]:
    try:
        req = EditRequest.model_validate_json(payload)
        if not req.patch or not set(req.patch) <= FIELDS or not req.evidence.strip():
            raise ValueError("unsupported change")
        patch = MediaPatch.model_validate(req.patch).model_dump(exclude_unset=True)
        if not patch or not set(patch) <= FIELDS:
            raise ValueError("unsupported change")
        if "title" in patch and not patch["title"].strip():
            raise ValueError("blank title")
        if not any(key in patch for key in ("title", "artist", "source_url")) and not patch.get("add_tags") and not patch.get("remove_tag_ids"):
            raise ValueError("empty change")
        return req, patch
    except (ValueError, ValidationError):
        raise HTTPException(422, "invalid metadata-only change") from None


def perform(action: str, payload: bytes, nonce: str, db: Session) -> dict:
    if action == "snapshot":
        try:
            req = SnapshotRequest.model_validate_json(payload)
        except ValidationError:
            raise HTTPException(422, "invalid media ID") from None
        row = db.get(models.Media, req.media_id)
        if row is None:
            raise HTTPException(404, "media not found")
        revision, before = snapshot(row)
        return {"revision": revision, "media": before}
    req, patch = validate_edit(payload)
    # The same process-local mutation guard used by ordinary HE Manager routes,
    # plus a fresh BEGIN IMMEDIATE write transaction for stale-safe reads.
    with project_mutation(), write_transaction(db) as local:
        row = local.get(models.Media, req.media_id)
        if row is None:
            raise HTTPException(404, "media not found")
        if row.is_missing or row.duplicate_status == "dedup_excluded":
            raise HTTPException(409, "missing or hidden media; metadata change deferred")
        revision, before = snapshot(row)
        if revision != req.revision:
            raise HTTPException(409, "stale metadata revision")
        if local.scalar(select(DotAuditEntry.id).where(DotAuditEntry.nonce == nonce)):
            raise HTTPException(409, "duplicate request")
        tags = full_tags(row)
        if "source_url" in patch and before.get("source_url") != row.source_url:
            raise HTTPException(409, "existing source URL is protected")
        remove = set(patch.get("remove_tag_ids", []))
        additions = {(t["name"], t["namespace"]) for t in patch.get("add_tags", [])}
        if not remove <= {t["id"] for t in tags} or any(t["id"] in remove and (t["name"], t["namespace"]) in additions for t in tags):
            raise HTTPException(422, "conflicting tags")
        # Only metadata fields are accepted; no paths, user preferences, scans,
        # cover/file operations, global tag merges or arbitrary model fields.
        if action == "preview":
            return {"applied": False, "revision_before": revision, "before": before, "patch": patch}
        immutable = (row.id, row.folder_id, row.absolute_path, row.relative_path, row.is_missing, row.duplicate_status)
        for field in ("title", "artist", "source_url"):
            if field in patch:
                setattr(row, field, patch[field])
        if "title" in patch:
            from ..dedup.normalize import normalize_title
            row.normalized_title = normalize_title(row.title)
        row.tags = [tag for tag in row.tags if tag.id not in remove]
        for name, namespace in sorted(additions):
            tagging.attach_tag(local, row, name, namespace)
        local.flush()
        if immutable != (row.id, row.folder_id, row.absolute_path, row.relative_path, row.is_missing, row.duplicate_status):
            raise HTTPException(409, "media identity changed; rolled back")
        after_revision, after = snapshot(row)
        entry = DotAuditEntry(nonce=nonce, media_id=row.id, revision_before=revision, revision_after=after_revision,
                              changes_json=canonical_json({"before": before, "after": after, "patch": patch, "tags_before": tags, "tags_after": full_tags(row)}), evidence=req.evidence.strip())
        local.add(entry)
        local.flush()
        receipt = {"applied": True, "audit_id": entry.id, "media_id": row.id, "revision_before": revision,
                   "revision_after": after_revision, "before": before, "after": after}
    from ..creators import clear_creator_cache
    clear_creator_cache()
    return receipt


async def read_bounded(request: Request) -> bytes:
    if request.headers.get("transfer-encoding"):
        raise HTTPException(400, "unsupported transfer encoding")
    size = request.headers.get("content-length", "")
    if not re.fullmatch(r"[0-9]{1,5}", size) or not 0 < int(size) <= MAX_BODY:
        raise HTTPException(413, "invalid body size")
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(400, "invalid content type")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, "body too large")
    if len(body) != int(size):
        raise HTTPException(400, "incomplete body")
    return bytes(body)


@router.post("/{action}")
async def metadata_action(action: str, request: Request):
    if action not in {"snapshot", "preview", "apply"} or request.url.query:
        raise HTTPException(404, "unknown audit action")
    body = await read_bounded(request)
    stamp = request.headers.get("X-Audit-Timestamp", "")
    nonce = request.headers.get("X-Audit-Nonce", "")
    signature = request.headers.get("X-Audit-Signature", "")
    if not await run_in_threadpool(verify_signature, action, stamp, nonce, signature, body):
        raise HTTPException(401, "audit authentication required")

    def execute():
        with database.SessionLocal() as db:
            return perform(action, body, nonce, db)

    return await run_in_threadpool(execute)
