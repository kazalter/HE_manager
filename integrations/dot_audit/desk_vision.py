"""Read bounded visual evidence from server-owned indexes, never client paths."""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
from pathlib import Path
from threading import BoundedSemaphore

from PIL import Image, ImageOps

import gateway as g
from gateway import Reject, db

gate = BoundedSemaphore(2)


def visual(source, mid, page, manifest, opened, descend, max_page):
    def cached(parts):
        with descend(None, parts[:-1]) as fd:
            with os.fdopen(opened(fd, parts[-1]), "rb") as f:
                raw = f.read(max_page + 1)
                if not raw or len(raw) > max_page:
                    raise Reject(413)
                return raw

    info = {}
    if source in {"media", "finder_work"}:
        info = manifest(source, mid)
        if not 1 <= page <= info["count"]:
            raise Reject(404)
        raw = manifest(source, mid, page - 1, info["revision"])
    elif page != 1:
        raise Reject(400)
    elif source == "he_cover":
        with db(g.HF) as c:
            row = c.execute(
                """SELECT cover_path FROM media WHERE id=? AND is_missing=0
                AND duplicate_status!='dedup_excluded'""",
                (mid,),
            ).fetchone()
        if (
            not row
            or not row[0]
            or Path(row[0]).name != row[0]
            or not row[0].startswith("thumb_")
        ):
            raise Reject(404)
        raw = cached(
            [
                os.getenv(
                    "DESK_HE_THUMBS", "/opt/stacks/he-manager/volumes/thumbnails"
                ),
                row[0],
            ]
        )
    elif source == "post_asset":
        with db(g.MF) as c:
            row = c.execute(
                """SELECT x.post_id,x.media_index,x.content_hash,x.local_path,x.source_url,p.media
                FROM social_media_assets x JOIN social_posts p ON p.id=x.post_id
                JOIN social_accounts a ON a.id=p.account_id
                WHERE x.id=? AND x.status='archived' AND a.status='confirmed'
                AND p.availability_status='available'""",
                (mid,),
            ).fetchone()
        if not row:
            raise Reject(404)
        pid, i, digest, path, url, media = row
        images = json.loads(media)
        if (
            not digest
            or not re.fullmatch("[a-f0-9]{64}", digest)
            or path != f"archive/{pid}-{i}-{digest[:20]}.webp"
            or not 0 <= i < len(images)
            or images[i].get("type") != "image"
            or images[i].get("url") != url
        ):
            raise Reject(409)
        raw = cached(
            [
                os.getenv("DESK_SOCIAL_ROOT", "/mnt/hdd/mangafinder/social-media"),
                "archive",
                Path(path).name,
            ]
        )
        if hashlib.sha256(raw).hexdigest() != digest:
            raise Reject(409)
    elif source == "finder_cover":
        with db(g.MF) as c:
            rows = c.execute(
                """SELECT w.cover_url,s.provider,s.external_id FROM works w
                JOIN work_sources s ON s.work_id=w.id WHERE w.id=? AND w.cover_url IS NOT NULL
                AND s.provider IN ('nhentai','hanimeone','wnacg') ORDER BY s.id""",
                (mid,),
            ).fetchall()
        raw = None
        for url, provider, external in rows:
            if not external or not url:
                continue
            provider = "nhentai" if provider == "hanimeone" else provider
            name = re.sub("[^a-zA-Z0-9._-]+", "_", external).strip("._")[:100]
            if not name:
                continue
            digest = hashlib.sha256(
                f"{provider}\0{external}\0{url}".encode()
            ).hexdigest()
            for ext in (".jpg", ".png", ".webp"):
                try:
                    raw = cached(
                        [
                            os.getenv(
                                "DESK_COVER_ROOT", "/mnt/hdd/mangafinder/cover-cache"
                            ),
                            provider,
                            name,
                            digest + ext,
                        ]
                    )
                    break
                except FileNotFoundError:
                    continue
            if raw:
                break
        if not raw:
            raise Reject(404)
    else:
        raise Reject(404)
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as im:
        if im.width * im.height > 20000000 or max(im.size) > 12000:
            raise Reject(413)
        im.thumbnail((1440, 1440))
        preview = ImageOps.exif_transpose(im).convert("RGB")
        preview.info.clear()
        for quality in (86, 72, 55):
            buffer = io.BytesIO()
            preview.save(buffer, "JPEG", quality=quality)
            if buffer.tell() <= 850000:
                break
        else:
            raise Reject(413)
        return dict(
            source=source,
            id=mid,
            page=page,
            pages=info.get("count", 1),
            sha256=hashlib.sha256(raw).hexdigest(),
            width=preview.width,
            height=preview.height,
            mime_type="image/jpeg",
            data=base64.b64encode(buffer.getvalue()).decode(),
        )


def release(action, body):
    env = dict(
        os.environ,
        PYTHONPATH=os.getenv("MF_AUDIT_API_ROOT", "/opt/stacks/mangafinder/apps/api"),
        MF_AUDIT_DB=str(g.MF),
        PYTHONDONTWRITEBYTECODE="1",
    )
    if action not in {"preview", "apply", "audit_release", "list_release_posts"}:
        raise Reject(404)
    p = subprocess.run(
        [
            os.getenv("MF_AUDIT_PYTHON", "/opt/stacks/mangafinder/.venv/bin/python"),
            "-m",
            "app.modules.social.dot_review",
            action,
        ],
        input=body,
        capture_output=True,
        timeout=35,
        env=env,
    )
    if p.returncode or len(p.stdout) > g.MAX_BYTES:
        raise Reject(503)
    result = json.loads(p.stdout)
    if "error" in result:
        raise Reject(result["error"])
    return result
