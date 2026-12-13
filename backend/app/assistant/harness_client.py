"""HE chat via DeepSeek Harness. Transcripts and tool grants are owned by HE."""
import hashlib
import json
from uuid import UUID

import httpx
from sqlalchemy import select

from .. import database
from . import config
from .run_transport import RunTransport, UpstreamError, iter_sse
from .models import AssistantRun


def history(owner, sid):
    with database.SessionLocal() as db:
        rows = db.execute(
            select(AssistantRun)
            .where(AssistantRun.user_id == owner, AssistantRun.session_id == sid,
                   AssistantRun.status == "completed", AssistantRun.output != "",
                   AssistantRun.submission_envelope_json.is_not(None))
            .order_by(AssistantRun.created_at.desc()).limit(12)
        ).scalars().all()
        out = []
        total = 0
        for row in rows:
            prompt = json.loads(row.submission_envelope_json)["input"]
            total += len(prompt) + len(row.output)
            if total > 48000:
                break
            out[0:0] = [{"role": "user", "content": prompt},
                        {"role": "assistant", "content": row.output}]
        return out


def credentials(profile):
    from .tool_catalog import TOOL_CATALOG
    try:
        grant = config.read_private_json(config.data_dir() / (profile.profile_name + ".grant.json"))
        token = grant["token"]
        tools = grant["tools"]
        if (not isinstance(tools, list) or not tools
                or any(name not in TOOL_CATALOG for name in tools)
                or not isinstance(token, str)
                or hashlib.sha256(token.encode()).hexdigest() != profile.tool_token_hash):
            raise ValueError
        return token, tools
    except (OSError, KeyError, ValueError, TypeError):
        raise UpstreamError("assistant_upstream_unconfigured") from None


class HarnessClient(RunTransport):
    async def create_session(self, profile, he_session_id):
        return self.session_id("he-" + str(UUID(str(he_session_id))))

    async def start_run(self, profile, envelope):
        model = config.load_model()
        if model["model"] != envelope.model:
            raise UpstreamError("assistant_credential_changed")
        token, tools = credentials(profile)
        payload = dict(owner=profile.user_id, id=str(envelope.idempotency_key),
                       session_id=envelope.session_id, system=envelope.instructions,
                       question=envelope.input, prompt=envelope.input, model=envelope.model,
                       key=model["api_key"], token=token, tools=tools,
                       base_url=model["base_url"], extra_body=model["extra_body"],
                       history=history(profile.user_id, envelope.session_id[3:]))
        response = await self.http.post("http://harness/start", json=payload)
        if response.status_code != 200:
            raise UpstreamError("upstream_busy" if response.status_code == 429 else "upstream_unavailable", response.status_code)
        return self.run_id(response.json()["run_id"])

    async def stream_events(self, profile, upstream_run_id, last_event_id=None):
        rid = self.run_id(upstream_run_id)
        url = self._url(profile, "/v1/runs/" + rid + "/events")
        headers = {} if last_event_id is None else {"Last-Event-ID": str(int(last_event_id))}
        async with self.stream_http.stream("GET", url, headers=headers) as r:
            if r.status_code != 200:
                raise UpstreamError("upstream_events_expired", r.status_code)
            async for event in iter_sse(r.aiter_raw()):
                yield event

    async def delete_session(self, profile, upstream_session_id):
        url = self._url(profile, "/clear/" + self.session_id(upstream_session_id))
        response = await self.http.delete(url)
        if response.status_code != 200:
            raise UpstreamError("upstream_unavailable", response.status_code)
