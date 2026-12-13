"""Route DeepSeek chat to the local, restricted Harness. Preserve Hermes for other models."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID

import httpx
import yaml
from sqlalchemy import select

from .. import database
from . import config
from .hermes_client import HermesClient, UpstreamError, iter_sse
from .models import AssistantRun

MARKER = "run_d59ac01d"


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
    folder = config.data_dir().parent / "hermes" / "profiles" / profile.profile_name
    try:
        env = (folder / ".env").read_text().splitlines()
        token = next(x.partition("=")[2].strip().strip("'\"") for x in env if x.startswith("HE_TOOL_TOKEN="))
        tools = yaml.safe_load((folder / "config.yaml").read_text())["mcp_servers"]["he"]["tools"]["include"]
        if not tools or not isinstance(tools, list) or hashlib.sha256(token.encode()).hexdigest() != profile.tool_token_hash:
            raise ValueError
        return token, tools
    except (OSError, ValueError, KeyError, StopIteration, yaml.YAMLError):
        raise UpstreamError("assistant_upstream_unconfigured") from None


class HarnessClient(HermesClient):
    def __init__(self, base_url, socket):
        super().__init__(base_url=base_url)
        self.socket = socket
        self.bridge = HermesClient(base_url="http://harness", transport=httpx.AsyncHTTPTransport(uds=socket))

    async def create_session(self, profile, he_session_id):
        # HE owns the transcript. Create a remote Hermes session only on fallback.
        return self.session_id("he-" + str(UUID(str(he_session_id))))

    async def start_run(self, profile, envelope):
        model = config.load_model()
        if (not envelope.model.startswith("deepseek-")
                or model["base_url"] not in ("https://api.deepseek.com", "https://api.deepseek.com/v1")
                or os.path.exists(os.path.join(os.path.dirname(self.socket), "use-legacy"))):
            await super().create_session(profile, envelope.session_id[3:])
            return await super().start_run(profile, envelope)
        if model["model"] != envelope.model:
            raise UpstreamError("assistant_credential_changed")
        token, tools = credentials(profile)
        payload = dict(owner=profile.user_id, id=str(envelope.idempotency_key),
                       session_id=envelope.session_id, system=envelope.instructions,
                       question=envelope.input, prompt=envelope.input, model=envelope.model,
                       key=model["api_key"], token=token, tools=tools,
                       history=history(profile.user_id, envelope.session_id[3:]))
        try:
            response = await self.bridge.http.post("http://harness/start", json=payload)
        except httpx.ConnectError:
            # Only a definite connect failure is safe to replay on another executor.
            await super().create_session(profile, envelope.session_id[3:])
            return await super().start_run(profile, envelope)
        if response.status_code != 200:
            raise UpstreamError("upstream_busy" if response.status_code == 429 else "upstream_unavailable", response.status_code)
        return self.run_id(response.json()["run_id"])

    async def get_run(self, profile, upstream_run_id):
        client = self.bridge if upstream_run_id.startswith(MARKER) else super()
        return await client.get_run(profile, upstream_run_id)

    async def stop_run(self, profile, upstream_run_id):
        client = self.bridge if upstream_run_id.startswith(MARKER) else super()
        return await client.stop_run(profile, upstream_run_id)

    async def stream_events(self, profile, upstream_run_id, last_event_id=None):
        if not upstream_run_id.startswith(MARKER):
            async for item in super().stream_events(profile, upstream_run_id, last_event_id):
                yield item
            return
        rid = self.run_id(upstream_run_id)
        url = self.bridge._url(profile, "/v1/runs/" + rid + "/events")
        headers = {} if last_event_id is None else {"Last-Event-ID": str(int(last_event_id))}
        async with self.bridge.stream_http.stream("GET", url, headers=headers) as r:
            if r.status_code != 200:
                raise UpstreamError("upstream_events_expired", r.status_code)
            async for event in iter_sse(r.aiter_raw()):
                yield event

    async def delete_session(self, profile, upstream_session_id):
        await super().delete_session(profile, upstream_session_id)
        url = self.bridge._url(profile, "/clear/" + self.session_id(upstream_session_id))
        response = await self.bridge.http.delete(url)
        if response.status_code != 200:
            raise UpstreamError("upstream_unavailable", response.status_code)

    async def aclose(self):
        await self.bridge.aclose()
        await super().aclose()
