"""Tool identities are DB-only hashes; HE user tokens never become tool tokens."""

import hashlib
import hmac
import json
from pathlib import Path
import secrets
from fastapi import HTTPException
from sqlalchemy import select
from . import config
from .models import AssistantRun, AssistantSession, AssistantToolIdentity
from .schemas import ProfileBinding, ToolPrincipal, ToolContext
from .store import require_admin, utcnow, write_transaction


def hash_tool_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def authenticate_tool_token(db, token: str) -> ToolPrincipal:
    config.require_enabled()
    if not isinstance(token, str) or not 32 <= len(token) <= 1000:
        raise HTTPException(401, "assistant_invalid_tool_token")
    digest = hash_tool_token(token)
    row = db.execute(
        select(AssistantToolIdentity)
        .where(AssistantToolIdentity.tool_token_hash == digest)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if (
        row is None
        or not row.enabled
        or not hmac.compare_digest(row.tool_token_hash, digest)
    ):
        raise HTTPException(401, "assistant_invalid_tool_token")
    require_admin(db, row.user_id)
    if row.profile_name != "he-user-" + str(row.user_id):
        raise HTTPException(401, "assistant_invalid_tool_token")
    return ToolPrincipal(user_id=row.user_id, profile_name=row.profile_name)


def require_tool_context(db, principal, context):
    config.require_enabled()
    require_admin(db, principal.user_id)
    identity = db.execute(
        select(AssistantToolIdentity)
        .where(AssistantToolIdentity.user_id == principal.user_id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    row = db.execute(
        select(AssistantRun)
        .where(
            AssistantRun.id == str(context.run_id),
            AssistantRun.session_id == str(context.session_id),
            AssistantRun.user_id == principal.user_id,
        )
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    session = db.execute(
        select(AssistantSession)
        .where(
            AssistantSession.id == str(context.session_id),
            AssistantSession.user_id == principal.user_id,
        )
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None or session is None:
        raise HTTPException(404, "assistant_not_found")
    if (
        not identity
        or not identity.enabled
        or identity.profile_name != principal.profile_name
        or identity.credential_generation != row.api_key_generation
    ):
        raise HTTPException(401, "assistant_invalid_tool_token")
    if (
        session.state != "active"
        or row.status not in ("submitting", "running")
        or row.stop_requested_at is not None
        or row.executor_exited_at is not None
        or (row.deadline_at and row.deadline_at <= utcnow())
    ):
        raise HTTPException(409, "assistant_run_unavailable")
    return row


def current_read_context(db, principal, context):
    """Refresh stale same-session read attribution without reviving old runs.

    Session history can retain a previous turn's IDs. Ownership and credential
    checks still run against that reference; only reads may bind to the one
    currently active executor. Writes must explicitly use the returned context.
    """
    try:
        require_tool_context(db, principal, context)
        return context
    except HTTPException as exc:
        if exc.detail != "assistant_run_unavailable":
            raise
    session = db.get(AssistantSession, str(context.session_id))
    if session.state != "active":
        raise HTTPException(409, "assistant_run_unavailable")
    row = db.execute(select(AssistantRun).where(
        AssistantRun.user_id == principal.user_id,
        AssistantRun.session_id == str(context.session_id),
        AssistantRun.status.in_(("submitting", "running")),
        AssistantRun.stop_requested_at.is_(None),
        AssistantRun.executor_exited_at.is_(None),
    ).execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise HTTPException(409, "assistant_run_unavailable")
    refreshed = ToolContext(session_id=context.session_id, run_id=row.id)
    require_tool_context(db, principal, refreshed)
    return refreshed


def prepare_profile(db, user_id, *, profile_root: Path | None = None) -> ProfileBinding:
    """Grant tools only to an explicitly selected HE administrator."""
    from .tool_catalog import TOOL_CATALOG
    config.load_model()
    root = config.data_dir()
    config.secure_directory(root)
    name = "he-user-" + str(user_id)
    grant_path = root / (name + ".grant.json")
    registry_path = root / "profiles.json"
    with write_transaction(db) as local:
        require_admin(local, user_id)
        if local.execute(select(AssistantRun.id).where(
            AssistantRun.user_id == user_id, AssistantRun.executor_exited_at.is_(None)
        ).limit(1)).first():
            raise HTTPException(409, "assistant_profile_busy")
        registry = config.read_private_json(registry_path) if registry_path.exists() else {"profiles": {}}
        prior = registry["profiles"].get(str(user_id))
        if grant_path.exists():
            grant = config.read_private_json(grant_path)
        elif prior is None:
            grant = {"token": secrets.token_urlsafe(48), "tools": list(TOOL_CATALOG)}
            config.atomic_private_write(grant_path, json.dumps(grant))
        else:
            raise HTTPException(503, "assistant_unconfigured")
        record = {"user_id": user_id, "profile_name": name,
                  "tool_token_hash": hash_tool_token(grant["token"]),
                  "api_key_generation": (prior or {}).get("api_key_generation", 1)}
        if prior is not None and prior != record:
            raise HTTPException(409, "assistant_profile_binding_conflict")
        binding = ProfileBinding.model_validate(record)
        row = local.get(AssistantToolIdentity, user_id)
        if row is None:
            row = AssistantToolIdentity(user_id=user_id)
            local.add(row)
        row.profile_name = name
        row.tool_token_hash = binding.tool_token_hash
        row.credential_generation = binding.api_key_generation
        row.enabled = True
        row.updated_at = utcnow()
        if prior is None:
            registry["profiles"][str(user_id)] = record
            config.atomic_private_write(registry_path, json.dumps(registry, indent=2))
        return binding


def update_model_config(db, user_id: int, request, *, profile_root: Path | None = None) -> dict:
    from .schemas import AssistantModelUpdateRequest

    config.require_enabled()
    require_admin(db, user_id)
    req = AssistantModelUpdateRequest.model_validate(request)
    if db.execute(
        select(AssistantRun.id)
        .where(AssistantRun.executor_exited_at.is_(None))
        .limit(1)
    ).first():
        raise HTTPException(409, "assistant_operation_busy")

    raw, _ = config._raw_model_source()
    current = config._validate_model_record(raw)
    stored_list = [dict(x) for x in raw.get("presets", []) if isinstance(x, dict)]

    if req.delete_preset_id:
        next_presets = [x for x in stored_list if x.get("id") != req.delete_preset_id]
        next_raw = dict(raw)
        next_raw["presets"] = next_presets
        config.atomic_private_write(
            config.data_dir() / "model.json",
            json.dumps(next_raw, ensure_ascii=False, indent=2) + "\n",
        )
        return config.get_model_config_summary()

    next_model = current["model"]
    next_display = (
        raw.get("display_model")
        if isinstance(raw.get("display_model"), str) and raw.get("display_model")
        else current["model"]
    )
    next_base_url = current["base_url"]
    next_api_key = current["api_key"]
    next_thinking_disabled = current["extra_body"].get("thinking") == {"type": "disabled"}

    if req.preset_id:
        stored_match = next((x for x in stored_list if x.get("id") == req.preset_id), None)
        builtin_match = next(
            (x for x in config._builtin_presets(current["base_url"], bool(current["api_key"])) if x["id"] == req.preset_id),
            None,
        )
        chosen = stored_match or builtin_match
        if not chosen:
            raise HTTPException(400, "assistant_invalid_model")
        next_model = str(chosen["model"]).strip()
        next_display = str(chosen.get("label") or next_model).strip()
        next_base_url = str(chosen["base_url"]).strip()
        if isinstance(chosen.get("api_key"), str) and chosen["api_key"].strip():
            next_api_key = chosen["api_key"].strip()
        next_thinking_disabled = bool(chosen.get("thinking_disabled", False))
    else:
        if req.model is not None:
            next_model = req.model.strip()
        if req.display_model is not None:
            next_display = req.display_model.strip() or next_model
        elif req.model is not None:
            next_display = next_model
        if req.base_url is not None and req.base_url.strip():
            next_base_url = req.base_url.strip()
        if req.api_key is not None and req.api_key.strip():
            next_api_key = req.api_key.strip()
        if req.thinking_disabled is not None:
            next_thinking_disabled = req.thinking_disabled

    candidate = {
        "provider": "custom",
        "model": next_model,
        "base_url": next_base_url.rstrip("/"),
        "api_key": next_api_key,
        "display_model": next_display,
        "extra_body": {"thinking": {"type": "disabled"}} if next_thinking_disabled else {},
    }
    try:
        validated = config._validate_model_record(candidate)
    except HTTPException:
        raise HTTPException(400, "assistant_invalid_model") from None

    if req.save_preset:
        preset_id = f"custom:{validated['model']}@{urlsplit_host(validated['base_url'])}"[:120]
        preset_entry = {
            "id": preset_id,
            "label": next_display[:120],
            "model": validated["model"],
            "base_url": validated["base_url"],
            "api_key": validated["api_key"],
            "thinking_disabled": next_thinking_disabled,
        }
        stored_list = [x for x in stored_list if x.get("id") != preset_id]
        stored_list.insert(0, preset_entry)

    next_raw = {
        **candidate,
        "presets": stored_list,
    }
    config.atomic_private_write(
        config.data_dir() / "model.json",
        json.dumps(next_raw, ensure_ascii=False, indent=2) + "\n",
    )
    return config.get_model_config_summary()


def urlsplit_host(url: str) -> str:
    from urllib.parse import urlsplit

    return (urlsplit(url).hostname or "custom").lower()
