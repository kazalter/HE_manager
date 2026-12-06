"""Import a BD2 L2D Viewer release into the existing HE Manager library."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip
from hashlib import file_digest
from http.client import HTTPException
import json
import logging
from pathlib import Path, PurePosixPath
import re
from shutil import copyfile, copyfileobj
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen
from uuid import uuid4

VIEWER = "https://bd2l2dviewer.jelosus1.dev/"
OWNER = re.compile(r"(?:[0-9]{4,6}|npc-[A-Za-z0-9_-]+)")
FILENAME = re.compile(r'[^/\\\x00<>:"|?*]+')
CHECKSUM = re.compile(r"[a-f0-9]{64}")
REVISION = re.compile(r"[a-f0-9]{16}")
PART_BYTES = 256 * 1024
STEPS = ("standing-previews", "character-version-options")


class ImportCancelled(Exception):
    pass


def _noop(*args, **kwargs):
    pass


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    staging = path.with_name(f".{path.name}.{uuid4().hex}.part")
    try:
        staging.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def valid_file(path, checksum, size=None):
    if not path.is_file() or (size is not None and path.stat().st_size != size):
        return False
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest() == checksum


def atlas_pages(path):
    pages = []
    expect_page = True
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                expect_page = True
            elif expect_page:
                if ":" in line or "/" in line or "\\" in line:
                    return []
                pages.append(line)
                expect_page = False
    except (OSError, UnicodeError):
        return []
    return pages


def fetch(url, target, check_cancelled, byte_range=None, max_bytes=None):
    headers = {"User-Agent": "HE-Manager-BD2-Importer", "Accept-Encoding": "gzip" if url.endswith(".json") else "identity"}
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
        headers["Accept-Encoding"] = "identity"
    for attempt in range(3):
        check_cancelled()
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response, target.open("wb") as stream:
                compressed = response.headers.get("Content-Encoding") == "gzip"
                body = gzip.GzipFile(fileobj=response) if compressed else response
                size = 0
                while block := body.read(64 * 1024):
                    check_cancelled()
                    size += len(block)
                    if max_bytes is not None and size > max_bytes:
                        raise ValueError("Download exceeded its expected size")
                    stream.write(block)
                expected = response.headers.get("Content-Length", "")
                if not compressed and expected.isdecimal() and size != int(expected):
                    raise OSError("Incomplete response")
                return response.status
        except (EOFError, OSError, HTTPException) as error:
            if attempt == 2:
                raise ValueError(f"Could not fetch {url}: {error}") from error
            time.sleep(attempt + 1)


def download_parts(url, target, checksum, size, check_cancelled):
    """Resume media downloads in bounded ranges and verify the assembled file."""
    cache = target.parent / f".{checksum}.parts"
    cache.mkdir(exist_ok=True)
    for start in range(0, size, PART_BYTES):
        check_cancelled()
        end = min(start + PART_BYTES, size) - 1
        part = cache / str(start)
        if part.is_file() and part.stat().st_size == end - start + 1:
            continue
        stage = part.with_name(f".{start}.{uuid4().hex}.part")
        try:
            status = fetch(url, stage, check_cancelled, (start, end), size)
            if status == 200 and valid_file(stage, checksum, size):
                stage.replace(target)
                break
            if status != 206 or stage.stat().st_size != end - start + 1:
                raise ValueError(f"Invalid byte range {start}-{end}: {url}")
            stage.replace(part)
        finally:
            stage.unlink(missing_ok=True)
    else:
        with target.open("wb") as stream:
            for start in range(0, size, PART_BYTES):
                with (cache / str(start)).open("rb") as source:
                    copyfileobj(source, stream)
    if not valid_file(target, checksum, size):
        for part in cache.iterdir():
            if part.name.isdecimal():
                part.unlink(missing_ok=True)
        raise ValueError(f"Could not verify downloaded ranges: {url}")
    for part in cache.iterdir():
        if part.name.isdecimal():
            part.unlink(missing_ok=True)
    try:
        cache.rmdir()
    except OSError:
        pass


def asset_path(source):
    parts = source.split("/")
    if parts[0] not in {"assets", "data"} or any(
        part in {"", ".", ".."} or not FILENAME.fullmatch(part) for part in parts
    ):
        raise ValueError(f"Invalid release path: {source}")
    return Path(*parts)


def download(source, target, checksum=None, size=None, check_cancelled=_noop):
    asset_path(source)
    if checksum is not None and not CHECKSUM.fullmatch(checksum):
        raise ValueError(f"Invalid release checksum: {source}")
    if checksum and valid_file(target, checksum, size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.part")
    try:
        url = VIEWER + quote(source, safe="/")
        try:
            fetch(url, staging, check_cancelled, max_bytes=size if size is not None else 32 * 1024**2)
        except ValueError:
            if not size or size <= PART_BYTES:
                raise
            download_parts(url, staging, checksum, size, check_cancelled)
        if checksum and not valid_file(staging, checksum, size):
            if not size or size <= PART_BYTES:
                raise ValueError(f"Release file failed verification: {source}")
            download_parts(url, staging, checksum, size, check_cancelled)
        check_cancelled()
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


def cached_document(cache, url, checksum=None, check_cancelled=_noop):
    path = cache / asset_path(url)
    if not path.is_file() or checksum:
        download(url, path, checksum, check_cancelled=check_cancelled)
    return read_json(path)


def model_plan(job, cache, dest, check_cancelled):
    owner, kind, label, category, catalog_url, edition, aliases = job
    catalog = cached_document(cache, catalog_url, check_cancelled=check_cancelled)
    option = catalog["items"][0]["options"][0]
    checksum = option["sceneSha256"]
    scene = cached_document(cache, option["sceneUrl"], checksum, check_cancelled)
    media = scene["media"]
    components = [
        component for node in scene["nodes"] for component in node.get("components", [])
        if component["kind"] == "spine" and component["mediaId"] in media
    ]
    tracks = scene["timeline"]["spineTracks"]
    if kind == "standing":
        component = next((item for item in components if item["mediaId"] == "standing"), components[0])
    else:
        component_ids = {track["targetComponentId"] for track in tracks if track["clips"]}
        component = max(components, key=lambda item: (
            PurePosixPath(media[item["mediaId"]]["skeleton"]["url"]).stem.lower() == f"cutscene_char{owner}",
            item["id"] in component_ids,
        ))
    spine = media[component["mediaId"]]
    runtime = ".".join(spine["version"].split(".")[:2])
    if runtime not in {"4.1", "4.2"}:
        raise ValueError(f"Unsupported Spine version {spine['version']}")
    folder = dest / kind / owner / checksum[:16]
    model = {"runtime": runtime, "label": label, "category": category, "revision": checksum[:16],
             "edition": edition, "sourceCatalog": catalog_url}
    if aliases:
        model["animationAliases"] = aliases
    downloads = {}
    for key in ("atlas", "skeleton"):
        file = spine[key]
        filename = PurePosixPath(file["url"]).name
        model[key] = filename
        downloads[filename] = file
    if not spine.get("pages"):
        raise ValueError(f"Missing atlas pages for {owner} {kind}")
    downloads.update(spine["pages"])
    for filename in downloads:
        if filename in {".", ".."} or not FILENAME.fullmatch(filename):
            raise ValueError(f"Invalid atlas page: {filename}")
    timeline = None
    if kind == "cutscene":
        selected = [
            {"trackIndex": track["trackIndex"], "clips": [
                {"name": clip["animation"], **{key: clip[key] for key in ("start", "duration", "clipIn", "speed", "loop")}}
                for clip in track["clips"]
            ]}
            for track in tracks if track["targetComponentId"] == component["id"] and track["trackIndex"] == 0 and track["clips"]
        ]
        if not selected:
            raise ValueError(f"Missing complete skill timeline for {owner}")
        timeline = {"duration": scene["timeline"]["durationSeconds"], "tracks": selected}
        model["timeline"] = "timeline.json"
    files = [(file["url"], folder / name, file["sha256"], file["bytes"]) for name, file in downloads.items()]
    return folder, model, timeline, files


def release_jobs(release, indices, existing, installed, aliases, excluded, existing_standing_only=False):
    changed = {entry["id"] for entry in release["items"]}
    versions = {entry["id"]: entry for entry in indices["character-version-options"]["items"]}
    jobs = []

    def add(owner, kind, label, original, r18, animation_aliases=None):
        if not r18:
            return
        canonical = aliases.get(owner, owner)
        edition = "r18" if r18 != original or animation_aliases else "shared"
        prior = installed.get(owner, {}).get(kind, {})
        if (
            prior.get("sourceCatalog") == r18
            and prior.get("edition") == edition
            and (owner not in changed or prior.get("releaseRevision") == release["revision"])
            and existing.get(canonical, {}).get(kind)
        ):
            return
        if (
            not prior and existing.get(canonical, {}).get(kind) and owner not in changed
            and edition != "r18" and not existing_standing_only
        ):
            return
        jobs.append((owner, kind, label, "character", r18, edition, animation_aliases or {}))

    for standing in indices["standing-previews"]["items"]:
        owner, label = standing["id"], standing["label"]
        if standing["kind"] != "character" or not re.fullmatch(r"\d{6}", owner) or label.split(": ", 1)[0] in excluded:
            continue
        version = versions.get(owner, {})
        views = version.get("standing") or {}
        original = views.get("original") or {}
        r18 = views.get("r18") or {}
        animations = {
            key: name for key, name in (r18.get("animations") or {}).items()
            if isinstance(name, str) and (original.get("animations") or {}).get(key, key) != name
        }
        canonical = aliases.get(owner, owner)
        if (
            not existing_standing_only or existing.get(canonical, {}).get("standing")
            or installed.get(owner, {}).get("standing")
        ):
            add(owner, "standing", label, original.get("catalogUrl", standing.get("catalogUrl")),
                r18.get("catalogUrl"), animations)

        if existing_standing_only:
            continue

        ultimate = version.get("ultimate") or {}
        original = next((item for item in ultimate.get("original") or [] if item["variant"] == "cutscene"), {})
        r18 = next((item for item in ultimate.get("r18") or [] if item["variant"] == "cutscene"), {})
        add(owner, "cutscene", label, original.get("catalogUrl"), r18.get("catalogUrl"))
    return jobs


def release_plan(root, cache, catalog, workers, check_cancelled, report, excluded, existing_standing_only):
    preview = root / "preview"
    release = cached_document(cache, "data/content-release.json", check_cancelled=check_cancelled)
    with ThreadPoolExecutor(max_workers=4) as pool:
        indices = dict(zip(STEPS, pool.map(
            lambda name: cached_document(cache, f"data/{name}.json", check_cancelled=check_cancelled), STEPS,
        ), strict=True))
    if any(index["revision"] != release["sources"][name] for name, index in indices.items()):
        raise ValueError("The publisher's release and indexes are out of sync. Retry with a fresh metadata directory.")
    if release.get("schemaVersion") != 1 or not REVISION.fullmatch(release["revision"]):
        raise ValueError("Unsupported release")
    aliases = {
        alias: canonical for entry in read_json(preview / "index.json").values() if isinstance(entry, dict)
        for alias, canonical in entry.get("costumeIdAliases", {}).items()
    } if (preview / "index.json").is_file() else {}
    existing = {
        costume["id"]: costume
        for character in catalog.get("characters", []) if character["id"] not in {"other", "npc"}
        for costume in character["costumes"]
    }
    catalog_path = preview / "release" / "catalog.json"
    installed = read_json(catalog_path).get("models", {}) if catalog_path.is_file() else {}
    jobs = release_jobs(release, indices, existing, installed, aliases, excluded, existing_standing_only)
    report(step="viewer_planning", release_id=release["releaseId"], models_total=len(jobs))
    results = []
    errors = []
    with ThreadPoolExecutor(max_workers=min(workers, 12)) as pool:
        futures = [
            (job, pool.submit(model_plan, job, cache, preview / "release", check_cancelled))
            for job in jobs
        ]
        for job, future in futures:
            try:
                results.append((job, future.result()))
            except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
                errors.append(f"{job[0]} {job[1]}: {error}")
    return release, results, errors, installed, existing, aliases


def import_release(root, cache, *, catalog=None, workers=8, check_cancelled=_noop, report=_noop,
                   excluded=(), existing_standing_only=False):
    library = root / "preview" / "release"
    if not library.resolve().is_relative_to(root.resolve()):
        raise ValueError("Release directory is outside the configured library")
    release, results, plan_errors, installed, existing, aliases = release_plan(
        root, cache, catalog or {}, workers, check_cancelled, report, excluded, existing_standing_only,
    )
    jobs = [job for job, _ in results]
    plans = [plan for _, plan in results]
    tasks = []
    seen = {}
    copies = []
    for (owner, kind, *_), (_, model, _, files) in zip(jobs, plans, strict=True):
        old_revision = installed.get(owner, {}).get(kind, {}).get("revision") or ""
        candidates = []
        if REVISION.fullmatch(old_revision) and old_revision != model["revision"]:
            candidates.append(library / kind / owner / old_revision)
        asset = existing.get(aliases.get(owner, owner), {}).get(kind) or {}
        if path := installed_model_source(root, kind, asset.get("skeleton_url") or ""):
            if path not in candidates:
                candidates.append(path)
        for source, target, checksum, size in files:
            check_cancelled()
            for candidate in candidates:
                copy_verified(candidate / target.name, target, checksum, size)
            if checksum in seen:
                if seen[checksum] != target:
                    copies.append((seen[checksum], target, checksum, size))
            else:
                seen[checksum] = target
                tasks.append((source, target, checksum, size))
    tasks.sort(key=lambda task: task[3], reverse=True)
    remaining = [task for task in tasks if not valid_file(task[1], task[2], task[3])]
    transferred = 0
    report(step="viewer_downloading", files_total=len(remaining), files_done=0)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download, *task, check_cancelled): task for task in remaining}
        errors = []
        for count, future in enumerate(as_completed(futures), 1):
            try:
                future.result()
                transferred += futures[future][3]
            except (OSError, ValueError) as error:
                errors.append(f"{futures[future][0]}: {error}")
            report(files_done=count, pct=round(100 * count / len(remaining)), mb=round(transferred / 1024**2, 1))

    report(step="viewer_publishing")
    for source, target, checksum, size in copies:
        check_cancelled()
        copy_verified(source, target, checksum, size)
    check_cancelled()
    published = publish_models(library, release, jobs, plans)
    for job, _ in published:
        owner, kind, *_ = job
        if kind == "cutscene":
            discard_replaced_legacy_skill(root, catalog or {}, aliases.get(owner, owner))
    changed = [
        job for job, model in published
        if not existing.get(aliases.get(job[0], job[0]), {}).get(job[1])
        or any(installed.get(job[0], {}).get(job[1], {}).get(key) != model.get(key)
               for key in ("revision", "edition", "animationAliases"))
    ]
    costumes = {aliases.get(job[0], job[0]) for job in changed if job[3] == "character"}
    failed_models = len(plan_errors) + len(jobs) - len(published)
    return {
        "release_id": release["releaseId"],
        "new_costumes": len(costumes - existing.keys()),
        "updated_costumes": len(costumes & existing.keys()),
        "r18_models": sum(job[5] == "r18" for job in changed),
        "models_imported": len(changed),
        "failed_models": failed_models,
        "error": next(iter(plan_errors + errors), "") if failed_models else "",
    }


def copy_verified(source, target, checksum, size):
    if valid_file(target, checksum, size) or not valid_file(source, checksum, size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.part")
    try:
        try:
            staging.hardlink_to(source)
        except OSError:
            copyfile(source, staging)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


def installed_model_source(root, kind, url):
    legacy = "char" if kind == "standing" else "cutscene"
    legacy_folder = "char" if kind == "standing" else "cutscenes"
    for prefix, subdir in ((f"/bd2/spine/{legacy}/", f"spine/{legacy_folder}"),
                           (f"/bd2/spine/preview/release/{kind}/", f"preview/release/{kind}")):
        if url.startswith(prefix):
            base = root / subdir
            folder = base / PurePosixPath(unquote(url.removeprefix(prefix))).parent
            if folder.resolve().is_relative_to(base.resolve()) and folder.is_dir():
                return folder
    return None


def discard_replaced_legacy_skill(root, catalog, costume_id):
    prefix = "/bd2/spine/cutscene/"
    urls = [
        (costume["id"], (costume.get("cutscene") or {}).get("skeleton_url") or "")
        for character in catalog.get("characters", []) for costume in character["costumes"]
    ]
    candidates = [url for owner, url in urls if owner == costume_id and url.startswith(prefix)]
    if len(candidates) != 1:
        return
    asset_id = PurePosixPath(unquote(candidates[0].removeprefix(prefix))).parent.name
    if not re.fullmatch(r"cutscene_char\d{6}(?:_c)?", asset_id):
        return
    asset_prefix = prefix + asset_id + "/"
    if sum(unquote(url).startswith(asset_prefix) for _, url in urls) != 1:
        return
    folder = root / "spine" / "cutscenes" / asset_id
    if folder.resolve() != root.resolve() / "spine" / "cutscenes" / asset_id or not folder.is_dir():
        return
    media = re.compile(re.escape(asset_id) + r"(?:_[a-z0-9]+)?\.(?:skel|atlas|png|jpe?g|webp)", re.I)
    try:
        for file in folder.iterdir():
            if media.fullmatch(file.name) and file.is_file() and not file.is_symlink():
                file.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()
    except OSError:
        logging.getLogger(__name__).warning("Could not remove replaced legacy skill %s", asset_id, exc_info=True)


def discard_old_revision(root, kind, owner, revision, active_revision):
    if revision == active_revision or not REVISION.fullmatch(revision or ""):
        return
    folder = root / kind / owner / revision
    if folder.resolve() != root.resolve() / kind / owner / revision or not folder.is_dir():
        return
    for file in folder.iterdir():
        if not file.is_symlink() and file.is_file() and file.suffix.lower() in {".atlas", ".skel", ".json", ".png", ".webp", ".jpg", ".jpeg"}:
            file.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def publish_models(root, release, jobs, plans):
    catalog = root / "catalog.json"
    models = read_json(catalog).get("models", {}) if catalog.is_file() else {}
    published = []
    retired = []
    for job, (folder, model, timeline, files) in zip(jobs, plans, strict=True):
        if not all(valid_file(target, checksum, size) for _, target, checksum, size in files):
            continue
        pages = atlas_pages(folder / model["atlas"])
        if not pages or not set(pages).issubset({target.name for _, target, _, _ in files}):
            continue
        owner, kind, *_ = job
        if timeline:
            write_json(folder / model["timeline"], timeline)
        prior = models.get(owner, {}).get(kind, {})
        retired.append((kind, owner, prior.get("revision"), model["revision"]))
        models.setdefault(owner, {})[kind] = {**model, "releaseRevision": release["revision"]}
        published.append((job, model))
    if published:
        root.mkdir(parents=True, exist_ok=True)
        write_json(catalog, {"schemaVersion": 1, "releaseId": release["releaseId"], "models": models})
        for kind, owner, revision, active in retired:
            try:
                discard_old_revision(root, kind, owner, revision, active)
            except OSError:
                logging.getLogger(__name__).warning("Could not remove old %s %s/%s", kind, owner, revision, exc_info=True)
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="BD2 library directory")
    parser.add_argument("--existing-catalog", type=Path, help="Saved JSON from GET /bd2/spine/viewer, to skip existing legacy models")
    parser.add_argument("--metadata-dir", type=Path, help="Optional download cache for this release's metadata")
    parser.add_argument("--existing-standing-only", action="store_true", help="Migrate installed standing models only")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if not (args.root / "spine").is_dir():
        parser.error("root must contain the existing spine directory")
    if not 1 <= args.workers <= 96:
        parser.error("--workers must be between 1 and 96")
    if args.existing_standing_only and not args.existing_catalog:
        parser.error("--existing-standing-only requires --existing-catalog")
    catalog = read_json(args.existing_catalog) if args.existing_catalog else {}
    with TemporaryDirectory(prefix="he-bd2-release-") as cache:
        result = import_release(args.root, args.metadata_dir or Path(cache), catalog=catalog, workers=args.workers,
                                existing_standing_only=args.existing_standing_only,
                                report=lambda **progress: print(progress, flush=True))
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if result["failed_models"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
