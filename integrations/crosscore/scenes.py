"""Join the pinned interaction catalog to the HE painting IDs, not file names."""
import hashlib
import json
import re

PREFIX = "Custom/prefabs_spine_"


def _switch(item):
    return (item.get("content") or {}).get("changerole")


def _add(skins, by_prefab, parent, prefab, title):
    if not re.fullmatch("[a-z0-9_]+", prefab):
        raise ValueError("Invalid prefab")
    if prefab not in by_prefab:
        key = "prefabs_spine_" + prefab
        if key in skins:
            raise ValueError("Duplicate scene")
        row = dict(character=parent["character"], name=title, painting=key,
                   type="spine", spine_key=PREFIX + prefab)
        skins[key] = by_prefab[prefab] = row
    return by_prefab[prefab]


def _voices(root, items, cues):
    audio = dict((root.get("actions") or {}).get("audio") or {})
    for item in items:
        for index in item.get("audioId", []):
            key = str(index)
            cue = cues.get(key) or {}
            if key not in audio and cue.get("cueName") and cue.get("bank"):
                audio[key] = {"cue": cue["cueName"], "sheet": cue["bank"],
                              "text": cue.get("script1") or cue.get("script2") or ""}
    return audio


def attach_scenes(skins, catalog):
    by_prefab = {row["spine_key"][len(PREFIX):]: row for row in skins.values()
                 if row.get("spine_key", "").startswith(PREFIX)}
    for model in catalog["models"]:
        items = model["actions"]
        changes = [(i["role"], _switch(i)) for i in items if _switch(i)]
        if not changes:
            continue
        # The sixth field identifies the destination in three-role outfits.
        roles = {}
        cuts = []
        for role, change in changes:
            target, cut = change[0].lower(), change[1].lower()
            dest = int(change[5]) if len(change) > 5 else 3 - role
            if roles.setdefault(dest, target) != target:
                raise ValueError("Ambiguous scene")
            if cut not in cuts:
                cuts.append(cut)
        root = by_prefab[roles[1]]
        title = model.get("title") or root["name"]
        rows = [_add(skins, by_prefab, root, roles[i], title + f"·场景{i}")
                for i in range(1, len(roles) + 1)]
        bridges = [_add(skins, by_prefab, root, cut, title + f"·转场{i}")
                   for i, cut in enumerate(cuts, 1)]
        ids = [row["painting"] for row in rows]
        transitions = [row["painting"] for row in bridges]
        audio = _voices(root, items, catalog["cues"])
        for bridge in bridges:
            bridge.update(transition=True, actions=None, voice_sheet="")
        for role, row in enumerate(rows, 1):
            actions = []
            for item in items:
                if (item.get("role") or 1) != role:
                    continue
                action = dict(item)
                change = _switch(item)
                if change:
                    action["switch"] = {
                        "target": by_prefab[change[0].lower()]["painting"],
                        "via": by_prefab[change[1].lower()]["painting"],
                        "ms": change[2],
                    }
                    if len(change) > 3 and isinstance(change[3], int):
                        action["switch"]["follow"] = str(change[3])
                    if len(change) > 4 and change[4]:
                        codes = str(change[4]).split("_")
                        action["switch"]["map"] = dict(zip(codes[::2], codes[1::2]))
                actions.append(action)
            used = {str(n) for a in actions for n in a.get("audioId", [])}
            row.update(scenes=ids, cuts=transitions, actions={"items": actions, "audio": {
                k: v for k, v in audio.items() if k in used}})
    return skins


def supplement(skins):
    # Preserve the previous GameKee ID and fallback. The NewCapriccio
    # asset has a different animation set, keep both independently selectable.
    osiris = skins["gk_70320_j78050s1"]
    osiris["spine_key"] = PREFIX + "78050_skin_osiris03_asmr_spine"
    cap = skins["prefabs_spine_20140_skin_capriccio04a_spine"]
    _add(skins, {}, cap, "20140_skin_newcapriccio04a_spine", "危机束缚·新版立绘")

    # Android 3.4.0. These prefabs are newer than both metadata snapshots.
    # The common unmatched tip is an inferred switch, not a game hitbox.
    for character, title, stem, suffix, tip in [
        ("绯瞳", "炽热侵袭", "78030_skin_crimsoneyes03", "_spine", 4),
        ("万华", "静谧夜吟", "78040_skin_halo03", "", 6),
    ]:
        parent = {"character": character}
        _add(skins, {}, parent, stem[:-2].replace("_skin_", "_break_") + "_spine", "跃变武装")
        _add(skins, {}, parent, stem + "_asmr_spine", title + "·ASMR")
        a, b, cut = [_add(skins, {}, parent, stem + letter + suffix, title + "·" + label)
                     for letter, label in zip("abc", ("场景一", "场景二", "转场"))]
        cut["transition"] = True
        for row in (a, b):
            row.update(scenes=[a["painting"], b["painting"]], cuts=[cut["painting"]], switchTip=tip)
    _add(skins, {}, {"character": "岁稔"}, "70430_skin_harvest04_spine", "窃心娇兔")
    _add(skins, {}, {"character": "拉"}, "70360_skin_ra05_spine", "惑情媚兔")


# The optional client export stays in the private library. Pin its bytes because
# rows include source keys and audio banks used by the download worker.
CLIENT_SHA256 = "2704eebe3504f29898140a4413d546bf414c2cd3fc5fa9aabbb764d6df5a830b"


def apply_client(skins, path):
    if path.is_symlink() or not path.is_file():
        return skins
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != CLIENT_SHA256:
        raise ValueError("Unexpected CrossCore client catalog")
    for key, patch in json.loads(data).items():
        row = skins.setdefault(key, {})
        row.pop("switchTip", None)
        row.update(patch)
    return skins
