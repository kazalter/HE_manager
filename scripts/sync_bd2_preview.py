"""Add preview data beside an existing BD2 Spine library.

Downloads are pinned to commit trees. Game media stays in the selected library,
outside the HE Manager repository. Existing Spine assets are not replaced.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha1
import json
from pathlib import Path, PurePosixPath
import re
import time
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

ASSETS = "LLsetnow/Brown-Dust-2-Asset"
PREVIEW = "LLsetnow/BD2ModPreview"
DATING_TREE = "spine-4.2/illust/illust_dating"
GUEST = re.compile(r"illust_dating\d+")
POSE = re.compile(r"illust_dating\d+(?:_\d+)?(?:_c)?")
COSTUME = re.compile(r"\d{6}")
HEADERS = {"User-Agent": "HE-Manager-BD2-Preview"}


def request(url):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=35) as response:
                return response.read()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def api(repo, path):
    return json.loads(request(f"https://api.github.com/repos/{repo}/{path}"))


def tree(repo, ref, directory="", recursive=False):
    for part in directory.split("/") if directory else []:
        entries = api(repo, f"git/trees/{ref}")["tree"]
        ref = next(entry["sha"] for entry in entries if entry["type"] == "tree" and entry["path"] == part)
    response = api(repo, f"git/trees/{ref}" + ("?recursive=1" if recursive else ""))
    if response.get("truncated"):
        raise ValueError(f"Incomplete tree for {repo}: {directory}")
    return {entry["path"]: entry for entry in response["tree"] if entry["type"] == "blob"}


def blob_hash(data):
    return sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def copy_asset(repo, ref, source, entry, target):
    if target.is_file() and target.stat().st_size == entry["size"] and blob_hash(target.read_bytes()) == entry["sha"]:
        return
    path = quote(source, safe="/")
    data = request(f"https://raw.githubusercontent.com/{repo}/{ref}/{path}")
    if blob_hash(data) != entry["sha"]:
        raise ValueError(f"Source checksum mismatch: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.part")
    try:
        staging.write_bytes(data)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Existing BD2 asset directory (contains spine/)")
    parser.add_argument("--scene", action="append", help="Scene ID to install. Repeat for multiple scenes. Defaults to all.")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    if not args.root.joinpath("spine").is_dir():
        parser.error("root must contain the existing spine directory")
    if args.workers < 1 or args.workers > 48:
        parser.error("--workers must be between 1 and 48")

    dest = args.root / "preview"
    asset_ref = api(ASSETS, "commits/master")["sha"]
    preview_ref = api(PREVIEW, "commits/main")["sha"]
    roots = tree(ASSETS, asset_ref)
    for name in ("index.json", "modpreview.json", "characters.json"):
        copy_asset(ASSETS, asset_ref, name, roots[name], dest / name)
    manifest = json.loads((dest / "modpreview.json").read_text(encoding="utf-8"))
    scenes = args.scene or list(manifest["datingAssets"])
    if any(not GUEST.fullmatch(scene) or scene not in manifest["datingAssets"] for scene in scenes):
        parser.error("unknown dating scene")
    guest_models = tree(ASSETS, asset_ref, DATING_TREE, recursive=True)
    guest_configs = tree(ASSETS, asset_ref, "audio/dating")
    cutscenes = tree(PREVIEW, preview_ref, "src/data/cutscenes")
    poses = {pose for scene in scenes for pose in manifest["datingAssets"][scene]}
    if any(not POSE.fullmatch(pose) for pose in poses):
        raise ValueError("Unexpected dating model path in the source manifest")

    jobs = []
    scene_documents = {}
    for source, entry in guest_models.items():
        path = PurePosixPath(source)
        if len(path.parts) == 2 and path.parts[0] in poses and path.suffix.lower() in {".atlas", ".skel", ".json", ".png", ".webp", ".jpg"}:
            jobs.append((ASSETS, asset_ref, f"{DATING_TREE}/{source}", entry, dest / "guest" / source))
    for scene in scenes:
        name = f"{scene}.json"
        target = dest / "guest" / name
        data = target.read_bytes() if target.is_file() else b""
        if blob_hash(data) != guest_configs[name]["sha"]:
            data = request(f"https://raw.githubusercontent.com/{ASSETS}/{asset_ref}/audio/dating/{name}")
        if blob_hash(data) != guest_configs[name]["sha"]:
            raise ValueError(f"Source checksum mismatch: {name}")
        document = json.loads(data)
        for event in document["scene"].get("audio", {}).get("events", {}).values():
            for digest in {event["file"], *event.get("languages", {}).values()}:
                if not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError(f"Invalid audio hash in {name}")
                clip = f"{digest}.ogg"
                jobs.append((ASSETS, asset_ref, f"audio/dating/{clip}", guest_configs[clip], dest / "guest-audio" / clip))
        scene_documents[target] = data
    installed = args.root / "spine" / "cutscenes"
    for asset in installed.iterdir() if installed.is_dir() else []:
        costume = asset.name.removeprefix("cutscene_char").removesuffix("_c")
        name = f"{costume}.json"
        if asset.is_dir() and COSTUME.fullmatch(costume) and name in cutscenes:
            jobs.append((PREVIEW, preview_ref, f"src/data/cutscenes/{name}", cutscenes[name], dest / "cutscene" / name))
    jobs = sorted({job[-1]: job for job in jobs}.values(), key=lambda job: job[3]["size"])
    print(f"Syncing {len(scenes)} scenes and {len(jobs)} files from {asset_ref[:10]} / {preview_ref[:10]}", flush=True)
    errors = []
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(copy_asset, *job): job[2] for job in jobs}
        for count, future in enumerate(as_completed(futures), 1):
            try:
                future.result()
            except (OSError, ValueError) as exc:
                errors.append(f"{futures[future]}: {exc}")
            if count % 25 == 0 or count == len(jobs):
                print(f"{count}/{len(jobs)} files checked", flush=True)
    if errors:
        raise SystemExit("\n".join(errors))
    for target, data in scene_documents.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f".{target.name}.{uuid4().hex}.part")
        try:
            staging.write_bytes(data)
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
