"""Private Unix socket only. Run separately from the legacy gateway."""

import contextlib
import hashlib
import json
import os
import re
import shutil
import socketserver
import stat
import sys
import time
import zipfile
from pathlib import Path

import gateway as g
from gateway import Reject, data, db, group_detail, member_digest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.media_files import SKIP_FOLDERS, archive_image_files, is_manga_page

os.environ["HE_DESK_PRIVATE_ADAPTER"] = "1"
MAX_PAGES = 2048
MAX_PAGE = 16 * 1024 * 1024
MAX_BOOK = 512 * 1024 * 1024
ROOTS = json.loads(os.getenv("DESK_MEDIA_ROOTS", "{}"))
WRITE = os.getenv("DESK_ALLOW_APPLY") == "1"


def natural(s):
    return tuple(
        (0, int(x)) if x.isdecimal() else (1, x.casefold())
        for x in re.split(r"(\d+)", s)
    )


def locate(kind, mid):
    if kind == "media":
        with db(g.HF) as c:
            row = c.execute(
                """SELECT absolute_path,extension,page_count FROM media
              WHERE id=? AND media_type='manga' AND is_missing=0 AND coalesce(duplicate_status,'')!='dedup_excluded'""",
                (mid,),
            ).fetchone()
        if not row:
            raise Reject(404, "unavailable")
        path, ext, count = row
    else:
        with db(g.MF) as c:
            rows = c.execute(
                """SELECT DISTINCT json_extract(payload,'$.output_path') FROM jobs
             WHERE kind='download_chapter' AND status='SUCCEEDED' AND json_extract(payload,'$.work_id')=? LIMIT 2""",
                (mid,),
            ).fetchall()
            count = c.execute(
                "SELECT page_count FROM work_fingerprints WHERE work_id=?", (mid,)
            ).fetchone()
        if len(rows) != 1 or not rows[0][0]:
            raise Reject(404, "unavailable")
        path, ext, count = rows[0][0], ".cbz", count[0] if count else None
    for prefix, root in ROOTS.get(kind, {}).items():
        if not path.startswith(prefix.rstrip("/") + "/"):
            continue
        relative = Path(path).relative_to(prefix)
        if ".." in relative.parts or not relative.parts:
            raise Reject(403)
        return root, relative, ext, count
    raise Reject(404, "unavailable")


def opened(parent, name, folder=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags | (os.O_DIRECTORY if folder else 0), dir_fd=parent)
    if not folder and not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Reject(403)
    return fd


@contextlib.contextmanager
def descend(root, parts):
    with contextlib.ExitStack() as stack:
        current = root
        for name in parts:
            current = opened(current, name, True)
            stack.callback(os.close, current)
        yield current


def identity(s):
    return (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)


def verified_download(mid, stream, ident, entries):
    # Both supported downloaders enumerate the provider gallery from 1, then
    # persist a verification receipt for the final CBZ (including ComicInfo).
    # An archive sorted by name or insertion order alone is not proof.
    if any(not re.fullmatch(rf"{i:04d}\.[a-zA-Z0-9]+", row[0])
           for i, row in enumerate(entries, 1)):
        return False
    with db(g.MF) as c:
        rows = c.execute(
            """SELECT DISTINCT json_extract(j.payload,'$.verification.sha256')
               FROM jobs j JOIN work_sources s
                 ON s.work_id=json_extract(j.payload,'$.work_id')
                AND s.provider=json_extract(j.payload,'$.provider')
                AND s.external_id=CAST(json_extract(j.payload,'$.chapter_id') AS TEXT)
               WHERE j.kind='download_chapter' AND j.status='SUCCEEDED'
                 AND s.work_id=? AND s.provider IN ('nhentai','wnacg')
                 AND json_extract(j.payload,'$.verification.page_count')=?
                 AND json_extract(j.payload,'$.verification.byte_size')=?
                 AND json_extract(j.payload,'$.verification.path')=json_extract(j.payload,'$.output_path')
               ORDER BY 1 LIMIT 2""", (mid, len(entries), ident[-1])
        ).fetchall()
    if len(rows) != 1 or not rows[0][0]:
        return False
    stream.seek(0)
    digest = hashlib.sha256()
    remaining = ident[-1]
    while remaining:
        chunk = stream.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise Reject(409, "stale")
        digest.update(chunk)
        remaining -= len(chunk)
    if identity(os.fstat(stream.fileno())) != ident:
        raise Reject(409, "stale")
    return digest.hexdigest() == rows[0][0]


def manifest(kind, mid, index=None, expected=None):
    root, relative, ext, count = locate(kind, mid)
    entries = []

    def include(name, size, key):
        if len(entries) >= MAX_PAGES or not 0 < size <= MAX_PAGE:
            raise Reject(413, "limit")
        entries.append((name, size, key))

    with contextlib.ExitStack() as stack:
        base = stack.enter_context(descend(None, [root, *relative.parts[:-1]]))
        if ext == ".dir":
            directory = stack.enter_context(descend(base, [relative.name]))
            remaining = 2048

            def walk(fd, prefix):
                nonlocal remaining
                if len(prefix) > 8:
                    raise Reject(413)
                with os.scandir(fd) as it:
                    for e in it:
                        remaining -= 1
                        if remaining < 0:
                            raise Reject(413)
                        if e.is_symlink():
                            raise Reject(403)
                        if e.is_dir(follow_symlinks=False):
                            if e.name.lower() not in SKIP_FOLDERS:
                                with descend(fd, [e.name]) as child:
                                    walk(child, prefix + [e.name])
                        elif e.is_file(follow_symlinks=False) and is_manga_page(e.name):
                            s = e.stat(follow_symlinks=False)
                            include("/".join(prefix + [e.name]), s.st_size, identity(s))

            walk(directory, [])
        elif ext.lower() in (".zip", ".cbz"):
            f = stack.enter_context(os.fdopen(opened(base, relative.name), "rb"))
            ident = identity(os.fstat(f.fileno()))
            if ident[-1] > MAX_BOOK:
                raise Reject(413)
            # Bound central directory before ZipFile builds its member list.
            end = zipfile._EndRecData(f)
            if not end or end[4] > 2048 or end[5] > 1024 * 1024:
                raise Reject(413)
            z = stack.enter_context(zipfile.ZipFile(f))
            if len(z.infolist()) > 2048:
                raise Reject(413)
            for entry in z.infolist():
                name = entry.filename.replace("\\", "/")
                if (
                    name.startswith("/")
                    or ".." in name.split("/")
                    or stat.S_ISLNK(entry.external_attr >> 16)
                ):
                    raise Reject(403)
                if entry.is_dir() or not is_manga_page(name):
                    continue
                if (
                    entry.flag_bits & 1
                    or entry.file_size > max(1, entry.compress_size) * 200
                    or entry.compress_type not in (0, 8)
                ):
                    raise Reject(413)
                include(entry.filename, entry.file_size, (ident, entry.CRC))
        else:
            raise Reject(404, "unavailable")
        if len(entries) < 2 or sum(e[1] for e in entries) > MAX_BOOK:
            raise Reject(413)
        # For directories use the same relative ordering as media_files.py,
        # without a second path walk outside the bounded descriptor tree.
        if kind == "media":
            entries.sort(key=lambda row: row[0])
        elif ext == ".dir":
            raise Reject(404, "unavailable")
        # Finder sequences stay in emitted order. Verify the publisher-specific
        # numbering AND the successful download receipt before trusting them.
        if len({natural(e[0]) for e in entries}) != len(entries):
            raise Reject(409, "ambiguous page order")
        digest = member_digest(["reader-v1", kind, mid, entries, count])
        numbers = [re.findall(r"\d+", Path(e[0]).stem) for e in entries]
        seq = [int(x[-1]) for x in numbers[1:] if x and len(x[-1]) <= 9]
        reliable = (
            count == len(entries)
            and len(seq) == len(entries) - 1
            and all(y == x + 1 for x, y in zip(seq, seq[1:]))
        )
        if index is None:
            if kind == "media":
                reader_ok = ext == ".dir" or archive_image_files(z) == [e[0] for e in entries]
                method = "he-reader-v1"
            else:
                reader_ok = verified_download(mid, f, ident, entries)
                method = "finder-download-v1"
            return dict(
                revision=digest,
                reader_order_verified=reader_ok,
                reader_order_version=method,
                count=len(entries),
                ordered=reliable and reader_ok,
                total_bytes=sum(e[1] for e in entries),
            )
        if expected != digest or index >= len(entries):
            raise Reject(409, "stale")
        name, size, key = entries[index]
        if ext == ".dir":
            p = Path(name)
            parent = stack.enter_context(descend(directory, p.parts[:-1]))
            stream = stack.enter_context(os.fdopen(opened(parent, p.name), "rb"))
            if identity(os.fstat(stream.fileno())) != key:
                raise Reject(409)
        else:
            stream = stack.enter_context(z.open(name))
        raw = stream.read(size + 1)
        if len(raw) != size:
            raise Reject(409)
        return raw


def status():
    # No dependency on the legacy scheduled report. Never return mount paths.
    with db(g.HF) as c:
        he = {
            k: g.scalar(c, q)
            for k, q in {
                "total": "SELECT count(*) FROM media",
                "missing": "SELECT count(*) FROM media WHERE is_missing",
                "receipts": "SELECT count(*) FROM dot_audit_entries",
            }.items()
        }
    with db(g.MF) as c:
        mf = {
            t: g.scalar(c, "SELECT count(*) FROM " + t)
            for t in ("works", "work_groups", "catalog_operations")
        }
        mf["failed_jobs"] = g.scalar(
            c, "SELECT count(*) FROM jobs WHERE status='FAILED'"
        )
        mf["failed_sources"] = g.scalar(
            c, "SELECT count(*) FROM work_sources WHERE detail_failure_count>0"
        )
        mf["suggestions_by_status"] = data(
            c, "SELECT status,count(*) AS count FROM merge_suggestions GROUP BY status"
        )
    seen = set()
    usage = []
    for path in [
        g.HF.parent,
        *(Path(v) for roots in ROOTS.values() for v in roots.values()),
    ]:
        try:
            device = path.stat().st_dev
            if device not in seen:
                seen.add(device)
                stat = shutil.disk_usage(path)
                usage.append({"free": stat.free, "total": stat.total})
        except OSError:
            continue
    return dict(checked_at=int(time.time()), he_manager=he, mangafinder=mf, disk=usage)


def context(mid):
    """Bounded evidence only. No files, local paths or raw source posts."""
    with db(g.HF) as c:
        c.execute("BEGIN")
        if not data(c, """SELECT id FROM media WHERE id=? AND media_type='manga'
                         AND is_missing=0 AND duplicate_status!='dedup_excluded'""", (mid,)):
            raise Reject(404)
        metadata = data(c, """SELECT parsed_title,parsed_artist,parsed_circle,parody,language,
             substr(external_summary,1,1200) derived_summary,confidence,
             updated_at FROM manga_metadata_profiles WHERE media_id=?""", (mid,))
        profile = data(c, """SELECT substr(content_summary,1,1200) summary,substr(ocr_text,1,1200) ocr_excerpt,substr(recommendation_keywords,1,800) keywords,substr(sampled_pages,1,180) sampled_pages,
             style_tags,story_tags,tone_tags,updated_at FROM manga_ai_profiles WHERE media_id=?""", (mid,))
        for item in profile:
            for key in ("style_tags", "story_tags", "tone_tags"):
                item[key] = (g.parsed(item[key], []) or [])[:25]
        pairs = data(c, """SELECT d.id pair_id,m.id media_id,d.level,d.similarity,m.page_count,m.title
            FROM duplicate_candidates d JOIN media m ON m.id=CASE WHEN d.existing_media_id=?
            THEN d.candidate_media_id ELSE d.existing_media_id END
            WHERE (d.existing_media_id=? OR d.candidate_media_id=?) AND d.status='pending'
            AND m.media_type='manga' AND m.is_missing=0 AND m.duplicate_status!='dedup_excluded'
            ORDER BY d.similarity DESC,d.id LIMIT 20""", (mid,mid,mid))
        return {"derived":metadata, "profile":profile, "duplicate_pairs":pairs}


def page_text(mid, page, language):
    """Run one bounded OCR job in a separate process. Only a short excerpt leaves the server."""
    import subprocess
    import resource
    import io
    from PIL import Image

    home = os.environ.get("DESK_OCR_ROOT")
    if not home or language not in {"auto", "zh", "ja", "vertical", "en"}:
        raise Reject(404)
    languages = {"auto":"chi_sim+chi_tra+jpn+eng", "zh":"chi_sim+chi_tra",
                 "ja":"jpn", "vertical":"jpn_vert", "en":"eng"}
    info = manifest("media",mid)
    if not 1 <= page <= info["count"]:
        raise Reject(404)
    raw = manifest("media",mid,page-1,info["revision"])
    image = io.BytesIO()
    with Image.open(io.BytesIO(raw),formats=("JPEG","PNG","WEBP")) as im:
        if im.width*im.height>20000000 or max(im.size)>12000:
            raise Reject(413)
        im.thumbnail((1600,2000))
        im.convert("L").save(image,format="PNG")

    def limit():
        resource.setrlimit(resource.RLIMIT_AS,(768<<20,768<<20))
        resource.setrlimit(resource.RLIMIT_CPU,(12,12))

    try:
        proc = subprocess.run([home+"/usr/bin/tesseract","stdin","stdout","-l",languages[language],
                               "--psm","5" if language=="vertical" else "11"],
            input=image.getvalue(),capture_output=True,timeout=18,preexec_fn=limit,
            env={"OMP_THREAD_LIMIT":"1","LD_LIBRARY_PATH":home+"/usr/lib/x86_64-linux-gnu",
                 "TESSDATA_PREFIX":home+"/usr/share/tesseract-ocr/5/tessdata","LANG":"C.UTF-8"})
    except subprocess.TimeoutExpired:
        raise Reject(503)
    if proc.returncode:
        raise Reject(503)
    excerpt=" ".join(proc.stdout.decode("utf-8","replace").split())[:900]
    return {"media_id":mid,"page":page,"pages":info["count"],"manifest_revision":info["revision"],
            "ordered":info["ordered"],"language":language,"ocr_excerpt":excerpt,
            "availability":"partial" if excerpt else "unavailable"}


def lookup(path):
    match = re.fullmatch(r"/v1/desk/image/([a-z_]+)/(\d+)/(\d{1,4})",path)
    if match:
        from desk_vision import gate, visual
        with gate:
            return visual(match[1],int(match[2]),int(match[3]),manifest,opened,descend,MAX_PAGE)
    match = re.fullmatch(r"/v1/desk/topics/([a-z_]+)/(\d+)/(\d+)",path)
    if match:
        from desk_topics import scan
        return scan(match[1],int(match[2]),min(50,int(match[3])))

    match = re.fullmatch(r"/v1/desk/ocr/(\d+)/(\d{1,4})/([a-z]+)",path)
    if match:
        return page_text(int(match[1]),int(match[2]),match[3])

    match = re.fullmatch(r"/v1/desk/context/(\d+)", path)
    if match:
        return context(int(match[1]))
    match = re.fullmatch(r"/v1/desk/duplicates/(\d+)/(\d+)", path)
    if match:
        with db(g.HF) as c:
            return {"items": data(c, """SELECT d.id,d.existing_media_id left_id,d.candidate_media_id right_id,
                d.level,d.similarity FROM duplicate_candidates d JOIN media x ON x.id=d.existing_media_id
                JOIN media y ON y.id=d.candidate_media_id WHERE d.id>? AND d.status='pending'
                AND x.media_type='manga' AND y.media_type='manga' AND x.is_missing=0 AND y.is_missing=0
                AND x.duplicate_status!='dedup_excluded' AND y.duplicate_status!='dedup_excluded'
                ORDER BY d.id LIMIT ?""", (int(match[1]),min(50,int(match[2]))))}
    match = re.fullmatch(r"/v1/desk/tags/(\d+)/([0-9a-f]+)", path)
    if match:
        query = bytes.fromhex(match[2]).decode("utf8")
        with db(g.HF) as c:
            return {"items":data(c, """SELECT id,name,namespace FROM tags
                WHERE id>? AND instr(lower(name),lower(?))>0 ORDER BY id LIMIT 40""",(int(match[1]),query))}

    m = re.fullmatch(
        r"/v1/desk/(media|finder_work)/(\d{1,10})/pages(?:/(\d{1,4})/([a-f0-9]{64}))?",
        path,
    )
    if m:
        kind, mid, idx, digest = m.groups()
        return manifest(kind, int(mid), int(idx) if idx else None, digest)
    m = re.fullmatch(r"/v1/desk/work/(\d+)", path)
    if m:
        wid = int(m[1])
        with db(g.MF) as c:
            c.execute("BEGIN")
            row = c.execute(
                "SELECT group_id FROM work_group_members WHERE work_id=?", (wid,)
            ).fetchone()
            if not row:
                raise Reject(404)
            group = group_detail(c, row[0])
            item = next(x for x in group["members"] if x["work_id"] == wid)
            item.update(
                group_id=row[0],
                group_revision=group["revision"],
                members=[x["work_id"] for x in group["members"]],
            )
            item["authors"] = data(
                c,
                "SELECT a.id,a.name FROM authors a JOIN author_works w ON a.id=w.author_id WHERE w.work_id=? ORDER BY a.id",
                (wid,),
            )
            item["fixed_fields"] = group.get("locked_fields", [])
            item["manual_members"] = [x["work_id"] for x in group["members"] if x["is_manual"]]
            item["manual"] = bool(
                g.parsed(
                    c.execute(
                        "SELECT manual_metadata FROM work_groups WHERE id=?", (row[0],)
                    ).fetchone()[0],
                    {},
                )
            ) or any(x["is_manual"] for x in group["members"])
            item["protected"] = data(
                c,
                """SELECT source_group_id,target_group_id FROM merge_suggestions WHERE status='rejected' AND (source_group_id=? OR target_group_id=?)
             UNION SELECT source_group_id,target_group_id FROM work_relations WHERE is_manual AND (source_group_id=? OR target_group_id=?)""",
                (row[0],) * 4,
            )
            item["revision"] = member_digest(item)
            return item
    m = re.fullmatch(r"/v1/desk/tag/(\d+)", path)
    if m:
        with db(g.HF) as c:
            tags = data(
                c, "SELECT id,name,namespace FROM tags WHERE id=?", (int(m[1]),)
            )
            if not tags:
                raise Reject(404)
            return tags[0]
    m = re.fullmatch(r"/v1/desk/receipt/(he|finder)/([0-9a-f]{32})", path)
    if m:
        key = "desk:" + m[2]
        if m[1] == "he":
            with db(g.HF) as c:
                rows = data(
                    c,
                    "SELECT id AS audit_id,media_id,revision_before,revision_after,changes_json FROM dot_audit_entries WHERE evidence=? LIMIT 2",
                    (key,),
                )
            if len(rows) != 1:
                raise Reject(404)
            r = rows[0]
            r.update(json.loads(r.pop("changes_json")))
            return r
        with db(g.MF) as c:
            rows = data(
                c,
                "SELECT id AS operation_id,kind,undone_at,after_group_ids FROM catalog_operations WHERE instr(summary,?)>0 LIMIT 2",
                (key,),
            )
        if len(rows) != 1:
            raise Reject(404)
        rows[0]["after_group_ids"] = json.loads(rows[0]["after_group_ids"])
        return rows[0]
    raise Reject(404)


def native_undo(body):
    import subprocess

    env = dict(
        os.environ,
        PYTHONPATH=os.environ.get(
            "MF_AUDIT_API_ROOT", "/opt/stacks/mangafinder/apps/api"
        ),
        PYTHONDONTWRITEBYTECODE="1",
    )
    p = subprocess.run(
        [
            os.environ.get(
                "MF_AUDIT_PYTHON", "/opt/stacks/mangafinder/.venv/bin/python"
            ),
            str(g.BASE / "finder_actions.py"),
            "undo",
        ],
        input=body,
        capture_output=True,
        timeout=45,
        env=env,
        cwd=g.BASE,
    )
    if p.returncode:
        raise Reject(503)
    result = json.loads(p.stdout)
    if not result["ok"]:
        raise Reject(result.get("status", 409))
    return result["result"]


class Handler(g.Handler):
    def setup(self):
        super().setup()
        self.client_address = ("local", 0)

    def handle_request(self):
        try:
            if len(self.path) > 512 or self.headers.get("Transfer-Encoding"):
                raise Reject()
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) > 1:
                raise Reject()
            n = g.numeric(lengths[0] if lengths else "0", 0, 16384)
            if (self.command == "POST") != bool(n):
                raise Reject()
            body = self.rfile.read(n)
            stamp, nonce, sig = [
                self.headers.get("X-Audit-" + k, "")
                for k in ("Timestamp", "Nonce", "Signature")
            ]
            if (
                len(body) != n
                or not g.verify(g.PUB, self.command, self.path, stamp, nonce, sig, body)
                or not g.reserve_nonce(nonce)
            ):
                raise Reject(401)
            u = g.urlsplit(self.path)
            if u.scheme or u.netloc or u.fragment:
                raise Reject()
            if self.command == "GET":
                out = (
                    status()
                    if u.path == "/v1/status"
                    else lookup(u.path)
                    if u.path.startswith("/v1/desk/")
                    else g.route(
                        u.path,
                        g.parse_qs(u.query, strict_parsing=True, max_num_fields=4),
                    )
                )
            elif self.command == "POST" and not u.query:
                if u.path.endswith(("/apply", "/undo")) and not WRITE:
                    raise Reject(403)
                if u.path.startswith("/v1/desk/release/"):
                    from desk_vision import release
                    self.reply(200, release(u.path.removeprefix("/v1/desk/release/"),body))
                    return
                if u.path == "/v1/desk/undo":
                    self.reply(200, native_undo(body))
                    return
                out = (
                    g.he_action(u.path, body, self.headers)
                    if u.path.startswith("/v1/he/actions/")
                    else g.finder_action(u.path, body)
                )
            else:
                raise Reject()
            if u.path == "/v1/status":
                out["he_write_enabled"] = WRITE
                out["mode"] = "private-desk"
            if u.path == "/v1/finder/history":
                with db(g.MF) as c:
                    for op in out["items"]:
                        ids = set(
                            op["group_ids"]
                            + op["before_group_ids"]
                            + op["after_group_ids"]
                        )
                        op["live_ids"] = [
                            i
                            for i in sorted(ids)
                            if c.execute(
                                "SELECT 1 FROM work_groups WHERE id=?", (i,)
                            ).fetchone()
                        ]
            if isinstance(out, bytes):
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            else:
                self.reply(200, out)
        except Reject as e:
            self.reply(e.status, {"error": e.msg})
        except (FileNotFoundError, zipfile.BadZipFile):
            self.reply(404, {"error": "unavailable"})
        except Exception:
            self.reply(503, {"error": "adapter unavailable"})


if __name__ == "__main__":
    os.umask(0o077)
    sock = g.STATE / "desk.sock"
    # The private state directory survives reboots. Serialize restarts and only
    # reclaim our own abandoned Unix socket, never a symlink or a regular file.
    import fcntl
    import socket
    import stat

    lock = (g.STATE / "desk.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if sock.exists():
        old = sock.lstat()
        if old.st_uid != os.getuid() or not stat.S_ISSOCK(old.st_mode):
            raise SystemExit("invalid socket path")
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(2)
            try:
                probe.connect(str(sock))
            except ConnectionRefusedError:
                sock.unlink()
            else:
                raise SystemExit("desk adapter is already active")
    import signal

    def shutdown(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    with socketserver.UnixStreamServer(str(sock), Handler) as server:
        try:
            server.serve_forever()
        finally:
            sock.unlink(missing_ok=True)
