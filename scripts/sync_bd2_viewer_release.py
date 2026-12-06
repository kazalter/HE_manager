"""Import a BD2 L2D Viewer release into the existing HE Manager library."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import re
from shutil import copyfile, copyfileobj
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

VIEWER = "https://bd2l2dviewer.jelosus1.dev/"
OWNER = re.compile(r"(?:[0-9]{4,6}|npc-[A-Za-z0-9_-]+)")
FILENAME = re.compile(r"[^/\\\x00]+")
CHECKSUM = re.compile(r"[a-f0-9]{64}")
REVISION = re.compile(r"[a-f0-9]{16}")
PART_BYTES = 256 * 1024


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


def curl(url, target, *options):
    return subprocess.run([
        "curl", "--fail", "--silent", "--show-error", "--connect-timeout", "12",
        "--retry", "3", "--retry-delay", "1", "--retry-all-errors",
        "--speed-limit", "500", "--speed-time", "24",
        "--output", str(target), *options, url,
    ], check=True, capture_output=True, text=True).stdout


def download_parts(url, target, checksum, size):
    """Resume media downloads in bounded ranges and verify the assembled file."""
    cache = target.parent / f".{checksum}.parts"
    cache.mkdir(exist_ok=True)
    for start in range(0, size, PART_BYTES):
        end = min(start + PART_BYTES, size) - 1
        part = cache / str(start)
        if part.is_file() and part.stat().st_size == end - start + 1:
            continue
        stage = part.with_name(f".{start}.{uuid4().hex}.part")
        try:
            status = curl(url, stage, "--range", f"{start}-{end}", "--write-out", "%{http_code}")
            if status == "200" and valid_file(stage, checksum, size):
                stage.replace(target)
                break
            if status != "206" or stage.stat().st_size != end - start + 1:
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


def download(source, target, checksum=None, size=None):
    asset_path(source)
    if checksum is not None and not CHECKSUM.fullmatch(checksum):
        raise ValueError(f"Invalid release checksum: {source}")
    if checksum and valid_file(target, checksum, size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.part")
    try:
        url = VIEWER + quote(source, safe="/")
        if size and size > PART_BYTES:
            download_parts(url, staging, checksum, size)
        else:
            curl(url, staging, "--compressed")
        if checksum and not valid_file(staging, checksum, size):
            raise ValueError(f"Release file failed verification: {source}")
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


def cached_document(cache, url, checksum=None):
    path = cache / asset_path(url)
    if not path.is_file() or checksum:
        download(url, path, checksum)
    return read_json(path)


def model_plan(job, cache, dest):
    owner, kind, label, category, catalog_url = job
    catalog = cached_document(cache, catalog_url)
    option = catalog["items"][0]["options"][0]
    checksum = option["sceneSha256"]
    scene = cached_document(cache, option["sceneUrl"], checksum)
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
    model = {"runtime": runtime, "label": label, "category": category, "revision": checksum[:16]}
    downloads = {}
    for key in ("atlas", "skeleton"):
        file = spine[key]
        filename = PurePosixPath(file["url"]).name
        model[key] = filename
        downloads[filename] = file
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
        if selected:
            timeline = {"duration": scene["timeline"]["durationSeconds"], "tracks": selected}
            model["timeline"] = "timeline.json"
    files = [(file["url"], folder / name, file["sha256"], file["bytes"]) for name, file in downloads.items()]
    return folder, model, timeline, files


def release_plan(args, cache):
    preview = args.root / "preview"
    release = cached_document(cache, "data/content-release.json")
    indices = {
        name: cached_document(cache, f"data/{name}.json")
        for name in ("standing-previews", "cutscene-previews", "ultimate-options")
    }
    if any(index["revision"] != release["sources"][name] for name, index in indices.items()):
        raise ValueError("The publisher's release and indexes are out of sync. Retry with a fresh metadata directory.")
    if release.get("schemaVersion") != 1 or not REVISION.fullmatch(release["revision"]):
        raise ValueError("Unsupported release")
    tags = {entry["id"] for entry in release["items"]}
    aliases = {
        alias: canonical for entry in read_json(preview / "index.json").values() if isinstance(entry, dict)
        for alias, canonical in entry.get("costumeIdAliases", {}).items()
    } if (preview / "index.json").is_file() else {}
    existing = {
        costume["id"]: costume
        for character in read_json(args.existing_catalog)["characters"] if character["id"] not in {"other", "npc"}
        for costume in character["costumes"]
    } if args.existing_catalog else {}

    def needs_import(owner, kind):
        prior = existing.get(aliases.get(owner, owner), {}).get(kind)
        return OWNER.fullmatch(owner) and (
            owner in tags or not prior or prior["skeleton_url"].startswith("/bd2/spine/preview/release/")
        )

    standing = indices["standing-previews"]["items"]
    cutscenes = {entry["id"]: entry for entry in indices["cutscene-previews"]["items"]}
    jobs = [
        (entry["id"], "standing", entry["label"], entry["kind"], entry["catalogUrl"])
        for entry in standing if needs_import(entry["id"], "standing")
    ]
    standing_labels = {entry["id"]: entry["label"] for entry in standing}
    for entry in indices["ultimate-options"]["items"]:
        owner = entry["id"]
        if not needs_import(owner, "cutscene"):
            continue
        full = next(cutscenes[option] for option in entry["options"] if cutscenes[option]["variant"] == "cutscene")
        jobs.append((owner, "cutscene", standing_labels[owner], "character", full["catalogUrl"]))

    print(f"Release {release['releaseId']}: planning {len(jobs)} models", flush=True)
    # Start larger assets first so only small downloads remain at the end.
    with ThreadPoolExecutor(max_workers=min(args.workers, 32)) as pool:
        plans = list(pool.map(lambda job: model_plan(job, cache, preview / "release"), jobs))
    return release["releaseId"], jobs, plans


def import_release(args, cache):
    release_id, jobs, plans = release_plan(args, cache)
    tasks = []
    seen = {}
    copies = []
    for _, _, _, files in plans:
        for source, target, checksum, size in files:
            if checksum in seen:
                if seen[checksum] != target:
                    copies.append((seen[checksum], target, checksum, size))
            else:
                seen[checksum] = target
                tasks.append((source, target, checksum, size))
    tasks.sort(key=lambda task: task[3], reverse=True)
    remaining = [task for task in tasks if not valid_file(task[1], task[2], task[3])]
    size = sum(task[3] for task in remaining)
    print(f"Downloading {len(remaining)} files ({size / 1024**2:.0f} MiB)", flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(download, *task): task[0] for task in remaining}
        errors = []
        for count, future in enumerate(as_completed(futures), 1):
            try:
                future.result()
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                errors.append(error)
                message = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
                print(f"{futures[future]}: {message}", flush=True)
            if count % 20 == 0 or count == len(remaining):
                print(f"{count}/{len(remaining)} transfers completed", flush=True)

    for source, target, checksum, size in copies:
        if not valid_file(target, checksum, size) and valid_file(source, checksum, size):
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

    published = publish_models(args.root / "preview" / "release", release_id, jobs, plans)
    if published < len(jobs) or errors:
        raise SystemExit(f"{published}/{len(jobs)} models ready. Re-run to retry missing files.")


def publish_models(root, release_id, jobs, plans):
    catalog = root / "catalog.json"
    models = read_json(catalog).get("models", {}) if catalog.is_file() else {}
    published = 0
    for (owner, kind, *_), (folder, model, timeline, files) in zip(jobs, plans, strict=True):
        if not all(valid_file(target, checksum, size) for _, target, checksum, size in files):
            continue
        if timeline:
            write_json(folder / model["timeline"], timeline)
        models.setdefault(owner, {})[kind] = model
        published += 1
    root.mkdir(parents=True, exist_ok=True)
    write_json(catalog, {"schemaVersion": 1, "releaseId": release_id, "models": models})
    print(f"Published {published} verified models from release {release_id}", flush=True)
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="BD2 library directory")
    parser.add_argument("--existing-catalog", type=Path, help="Saved JSON from GET /bd2/spine/viewer, to skip existing legacy models")
    parser.add_argument("--metadata-dir", type=Path, help="Optional download cache for this release's metadata")
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()
    if not (args.root / "spine").is_dir():
        parser.error("root must contain the existing spine directory")
    if not 1 <= args.workers <= 96:
        parser.error("--workers must be between 1 and 96")
    if args.metadata_dir:
        import_release(args, args.metadata_dir)
    else:
        with TemporaryDirectory(prefix="he-bd2-release-") as cache:
            import_release(args, Path(cache))


if __name__ == "__main__":
    main()
