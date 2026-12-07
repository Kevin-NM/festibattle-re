"""Per-slot profile editing and generated artwork for the offline game."""

import base64
import binascii
import os
import re
import subprocess
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

import friend_lib
import gacha_lib as gl
import savedata_lib as sd

IMAGE_DIR = Path(__file__).with_name("profile_images")
IMAGE_ROUTE = sd.PROFILE_IMAGE_PREFIX
MAX_IMAGE_BYTES = 8 * 1024 * 1024
PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_client_cache = None
_cache_lock = Lock()
_cached_paths = set()


@lru_cache(maxsize=None)
def _archive(filename):
    return gl._unpack_file(os.path.join(gl.RAW_DIR, filename))


@lru_cache(maxsize=1)
def _public_profiles():
    profiles = {}
    for path in sorted(Path(gl.RAW_DIR).glob("*_api_user_profile.res.bin")):
        data = _archive(path.name)
        if isinstance(data, dict) and data.get("user", {}).get("userId"):
            profiles[data["user"]["userId"]] = data
    return profiles


def _common(**fields):
    return {"commonData": {"userPersistentData": fields, "homeResume": True}}


def _player_chara(pdata):
    uid = pdata["user"].get("playerCharaId")
    return next((entry for entry in pdata.get("charas", [])
                 if (entry.get("userChara") or {}).get("userCharaId") == uid), {})


def _my_page(pdata, slot):
    archived = _archive("0130_api_user_my-page.res.bin")
    user = pdata["user"]
    saved = slot.get("profile", {})
    # A fresh account must not inherit the archived player's self-introduction.
    default_comment = "" if slot.get("preset") == "fresh" else archived["user"]["comment"]
    summary = dict(archived["user"], comment=saved.get("comment", default_comment),
                   level=user["level"]["level"])
    for key in ("userId", "name", "iconPath", "imagePath", "emblemId", "subEmblemIds",
                "certificationBadgeType"):
        summary.pop(key, None)
        if key in user:
            summary[key] = user[key]
    hero = _player_chara(pdata)
    if hero:
        summary["playerCharaId"] = hero["charaId"]
    return dict(archived, user=summary)


def my_page(pdata, slot, request, *, friends=None, load_peer=None):
    result = _my_page(pdata, slot)
    if friends is not None:
        result["relationshipCount"] = friends.counts(friends.active)
    return result


def _local_summary(pdata, slot, peer, friends):
    return dict(_my_page(pdata, slot)["user"], userId=peer,
                relationshipStatus=friends.status(peer), onlineStatus=friends.online_status(peer))


def friend_response(path, request, friends, load_peer):
    if path in friend_lib.WRITE_ROUTES:
        return friends.change(path, request)

    def summary(slot, peer):
        return _local_summary(load_peer(slot), slot, peer, friends)

    if path == friend_lib.SEARCH_ROUTE:
        return friends.search(request, summary)
    return friends.listing(path, request, summary)


def _chara_summary(entry):
    loadout = entry["userChara"]
    grade = entry.get("userCharaGrade") or {}
    return {"charaId": entry["charaId"], "skinId": loadout.get("equipSkinId"),
            "skinColorId": loadout.get("equipSkinColorId"), "level": loadout["level"],
            "skillLevel": loadout["skillLevel"], "gradeId": grade.get("gradeId", 0),
            "subGradeId": grade.get("subGradeId", 0),
            "accessories": loadout.get("equipAccessoryInfo") or {}}


def custom_match_player(pdata, slot):
    entry = _player_chara(pdata)
    return {"user": _my_page(pdata, slot)["user"],
            "chara": _chara_summary(entry) if entry else None, "isLeader": True}


def _public_chara(pdata):
    entry = _player_chara(pdata)
    if not entry:
        return {}
    loadout = entry["userChara"]
    result = {"chara": _chara_summary(entry)}
    inventory = {
        "charaStyleCards": {row["charaStyleCardId"]: row["level"]
                           for row in pdata.get("charaStyleCards", [])},
        "badges": {row["badgeId"]: row["level"] for row in pdata.get("badges", [])},
        "extraSkills": {row["extraSkillId"]: row["level"] for row in pdata.get("extraSkills", [])},
    }
    equipped_style = loadout.get("equipStyleCardId")
    if equipped_style:
        result["styleCard"] = {
            "charaStyleCardId": equipped_style,
            "level": inventory["charaStyleCards"].get(equipped_style, 1),
        }
    for field, key, collection in (("subStyleCardSlots", "styleCardId", "charaStyleCards"),
                                    ("badgeSlots", "badgeId", "badges"),
                                    ("extraSkillSlots", "extraSkillId", "extraSkills")):
        result[field] = [
            dict(row, level=inventory[collection][row[key]])
            if row.get(key) in inventory[collection] else dict(row)
            for row in loadout.get(field, [])
        ]
    return result


def public_profile(pdata, slot, request, *, friends=None, load_peer=None):
    user_id = request.get("userId")
    if (not user_id or user_id == pdata["user"]["userId"]
            or (friends is not None and user_id == friends.active)):
        return dict(my_page(pdata, slot, request, friends=friends), chara=_public_chara(pdata),
                    topicLiveSubscriptionStatus={"isSubscribing": False})
    if friends is not None and user_id in friends.slots:
        peer = friends.slots[user_id]
        peer_data = load_peer(peer)
        return {"user": _local_summary(peer_data, peer, user_id, friends),
                "relationshipCount": friends.counts(user_id), "chara": _public_chara(peer_data),
                "topicLiveSubscriptionStatus": {"isSubscribing": False}}
    profile = _public_profiles().get(user_id)
    if profile is None:
        raise LookupError("unknown local profile")
    return profile


def _save_user(pdata, slot, changes, *, name=None):
    updated = sd.update_profile(slot["id"], changes, name=name)
    sd.apply_user_top({"userPersistentData": pdata}, updated)
    return _common(user=pdata["user"])


def change_name(pdata, slot, request):
    name = request["name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("empty player name")
    return _save_user(pdata, slot, {}, name=name)


def change_comment(pdata, slot, request):
    comment = request.get("comment", "")
    if not isinstance(comment, str):
        raise ValueError("invalid profile comment")
    sd.update_profile(slot["id"], {"comment": comment})
    return _common()


def set_emblem(pdata, slot, request):
    emblem_id = request.get("emblemId")
    sub_ids = request.get("subEmblemIds", [])
    owned = {row["emblemId"] for row in pdata.get("emblems", [])}
    if not isinstance(sub_ids, list) or any(item not in owned for item in sub_ids):
        raise ValueError("invalid sub emblem")
    if emblem_id is not None and emblem_id not in owned:
        raise ValueError("invalid main emblem")
    return _save_user(pdata, slot, {"emblemId": emblem_id, "subEmblemIds": sub_ids})


def set_captain(pdata, slot, request):
    captain = {key: request[key] for key in ("charaId", "charaSkinId", "charaSkinColorId")}
    if any(type(value) is not int for value in captain.values()):
        raise ValueError("invalid captain appearance")
    sd.update_profile(slot["id"], {"captain": captain})
    return _common(captain=captain)


def _chat_texts(pdata):
    return sorted(pdata.get("chatTexts", []), key=lambda row: (row["type"], row["slotNo"]))


def edit_chat(pdata, slot, request):
    return {"chatTexts": _chat_texts(pdata)}


def update_chat(pdata, slot, request):
    rows = _chat_texts(pdata)
    key = (request["type"], request["slotNo"])
    for row in rows:
        if (row["type"], row["slotNo"]) == key:
            text = request["text"]
            if not isinstance(text, str):
                raise ValueError("invalid chat text")
            row["text"] = text
            sd.update_profile(slot["id"], {"chatTexts": rows})
            return _common(chatTexts=rows)
    raise ValueError("unknown chat slot")


def reset_chat(pdata, slot, request):
    category = request["type"]
    rows = [row for row in _chat_texts(pdata) if row["type"] != category]
    defaults = [row for row in _archive("0131_api_chat-text_edit.res.bin")["chatTexts"]
                if row["type"] == category]
    if not defaults:
        raise ValueError("unknown chat category")
    rows = sorted(rows + defaults, key=lambda row: (row["type"], row["slotNo"]))
    sd.update_profile(slot["id"], {"chatTexts": rows})
    return _common(chatTexts=rows)


def _materials(pdata, icon):
    categories = {3, 7, 8, 9, 10, 11} if icon else {2, 3, 4, 5, 8, 9, 10, 11}
    owned = {row["ugcMaterialId"] for row in pdata.get("ugcMaterials", [])}
    return [{"ugcMaterialId": row["id"], "status": 1} for row in gl._master(205)
            if row["category"] in categories and row["id"] in owned]


def material_list(pdata, slot, request):
    return {"availableUgcMaterials": _materials(pdata, icon=False)}


def edit_icon(pdata, slot, request):
    saved = slot.get("profile", {})
    if "icon" in saved:
        icon = _versioned_artwork(saved["icon"])
    else:
        icon = _archive("0140_api_generated-contents_edit-icon.res.bin")["userGeneratedIcon"]
    return {"availableUgcMaterials": _materials(pdata, icon=True), "userGeneratedIcon": icon}


def unlock_material(pdata, slot, request):
    material_id = request["ugcMaterialId"]
    row = next((row for row in pdata.get("ugcMaterials", [])
                if row["ugcMaterialId"] == material_id), None)
    if row is None:
        raise ValueError("unknown editor material")
    return dict(_common(ugcMaterials=[row]),
                availableUgcMaterial={"ugcMaterialId": material_id, "status": 1})


def _decode_png(encoded):
    if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE_BYTES + 2) // 3 * 4:
        raise ValueError("invalid artwork size")
    try:
        image = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64 image") from exc
    if not image.startswith(PNG_HEADER) or len(image) > MAX_IMAGE_BYTES:
        raise ValueError("invalid artwork PNG")
    return image


def _store_image(request):
    image = _decode_png(request["base64EncodedImage"])
    file_name = sha256(image).hexdigest() + ".png"
    IMAGE_DIR.mkdir(exist_ok=True)
    destination = IMAGE_DIR / file_name
    if not destination.is_file():
        with NamedTemporaryFile(dir=IMAGE_DIR, delete=False) as temporary:
            tmp = Path(temporary.name)
            try:
                temporary.write(image)
            except OSError:
                temporary.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            tmp.replace(destination)
        finally:
            tmp.unlink(missing_ok=True)
    return sd.profile_image_path(IMAGE_ROUTE + file_name)


@lru_cache(maxsize=1)
def _archived_artwork():
    icon = _archive("0140_api_generated-contents_edit-icon.res.bin")["userGeneratedIcon"]
    icon_upload = _archive("0141_api_generated-contents_upload-icon.req.bin")
    image = _archive("0138_api_generated-contents_upload-image.res.bin")["userGeneratedImage"]
    card_upload = _archive("0138_api_generated-contents_upload-image.req.bin")
    artwork = {image["imagePath"].partition("?")[0]: card_upload["base64EncodedImage"]}
    if icon["rawData"] == icon_upload["rawData"]:
        artwork[icon["imagePath"].partition("?")[0]] = icon_upload["base64EncodedImage"]
    return {path: _decode_png(encoded) for path, encoded in artwork.items()}


def artwork_bytes(path):
    if path.startswith(IMAGE_ROUTE):
        name = path[len(IMAGE_ROUTE):]
        if re.fullmatch(r"[0-9a-f]{64}\.png", name):
            try:
                return (IMAGE_DIR / name).read_bytes()
            except FileNotFoundError:
                pass
        return None
    return _archived_artwork().get(path)


def configure_client_cache(adb, serial, package):
    """Configure the local MuMu session's Unity image cache."""
    global _client_cache
    if os.path.isfile(adb):
        _client_cache = ([adb, "-s", serial],
                         f"/sdcard/Android/data/{package}/files/cache/downloads/{IMAGE_ROUTE}")


def seed_client_artwork(paths, *, refresh=False):
    """Publish saved PNGs to the configured offline client's download cache."""
    if _client_cache is None or sd.REQUEST_SLOT.get() is not None:
        return
    command, directory = _client_cache
    with _cache_lock:
        for url in dict.fromkeys(path for path in paths if isinstance(path, str)):
            match = re.fullmatch(re.escape(IMAGE_ROUTE) + r"([0-9a-f]{64}\.png)\?v=1", url)
            if not match or (url in _cached_paths and not refresh):
                continue
            filename = match[1]
            source = IMAGE_DIR / filename
            if not source.is_file():
                continue
            destination = directory + filename + ".v=1"
            temporary = destination + ".tmp"
            try:
                for args in (("shell", "mkdir", "-p", directory),
                             ("push", str(source), temporary),
                             ("shell", "mv", "-f", temporary, destination)):
                    subprocess.run(command + list(args), check=True, capture_output=True,
                                   timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"  ! could not refresh MuMu artwork cache: {type(exc).__name__}",
                      flush=True)
                return
            _cached_paths.add(url)


def response_artwork_paths(response):
    persistent = (response.get("commonData", {}).get("userPersistentData") or {})
    user = response.get("user") or persistent.get("user") or {}
    yield user.get("iconPath")
    yield user.get("imagePath")
    for key in ("userGeneratedImage", "userGeneratedIcon"):
        yield (response.get(key) or {}).get("imagePath")
    for row in response.get("userGeneratedImages", []):
        yield row.get("imagePath")
    for row in response.get("list", []):
        yield row.get("iconPath")
        yield row.get("imagePath")
    for row in response.get("rankingUsers", []):
        yield row.get("iconPath")


def _artwork_fields(request):
    raw_data = request["rawData"]
    if not isinstance(raw_data, str) or not raw_data:
        raise ValueError("invalid editor data")
    return {"formatVersion": request.get("formatVersion") or 1, "rawData": raw_data,
            "imagePath": _store_image(request)}


def upload_icon(pdata, slot, request):
    icon = _artwork_fields(request)
    return _save_user(pdata, slot, {"icon": icon, "iconPath": icon["imagePath"]})


def _versioned_artwork(row):
    return dict(row, imagePath=sd.profile_image_path(row.get("imagePath")))


def _images(slot):
    saved = slot.get("profile", {})
    rows = saved.get("images")
    if rows is None:
        rows = _archive("0433_api_generated-contents_image-list.res.bin")["userGeneratedImages"]
    return {row["slotNo"]: _versioned_artwork(row) for row in rows}


def image_list(pdata, slot, request):
    images = _images(slot)
    return {"userGeneratedImages": [images[key] for key in sorted(images)]}


def _card_slot(request, key="slotNo"):
    slot_no = request[key]
    if type(slot_no) is not int or slot_no < 1:
        raise ValueError("invalid profile card slot")
    return slot_no


def _card_name(request):
    name = request["slotName"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("invalid profile card name")
    return name


def _save_images(pdata, slot, images):
    profile_image = next((row for row in images.values() if row["isProfileImage"]), None)
    changes = {"images": [images[key] for key in sorted(images)],
               "imagePath": profile_image["imagePath"] if profile_image else None}
    return _save_user(pdata, slot, changes)


def upload_image(pdata, slot, request):
    slot_no, name = _card_slot(request), _card_name(request)
    images = _images(slot)
    previous = images.get(slot_no, {})
    image = dict(_artwork_fields(request), slotNo=slot_no, slotName=name,
                 imageId=previous.get("imageId") or str(uuid4()),
                 version=previous.get("version", 0) + 1,
                 isProfileImage=previous.get("isProfileImage", False),
                 isLiveImage=previous.get("isLiveImage", False))
    images[slot_no] = image
    return dict(_save_images(pdata, slot, images), userGeneratedImage=image)


def rename_image(pdata, slot, request):
    images = _images(slot)
    image = images[_card_slot(request)]
    image["slotName"] = _card_name(request)
    return dict(_save_images(pdata, slot, images), userGeneratedImage=image)


def move_image(pdata, slot, request):
    images = _images(slot)
    source, target = _card_slot(request), _card_slot(request, "toSlotNo")
    if source != target:
        image = images.pop(source)
        if target in images:
            images[source] = dict(images[target], slotNo=source)
        images[target] = dict(image, slotNo=target)
    return _save_images(pdata, slot, images)


def delete_image(pdata, slot, request):
    images = _images(slot)
    images.pop(_card_slot(request), None)
    return _save_images(pdata, slot, images)


def set_profile_image(pdata, slot, request):
    images = _images(slot)
    slot_no = _card_slot(request) if request.get("slotNo") is not None else None
    if slot_no is not None and slot_no not in images:
        raise ValueError("profile card slot is empty")
    for image in images.values():
        image["isProfileImage"] = image["slotNo"] == slot_no
    return _save_images(pdata, slot, images)


READ_ROUTES = {
    "/api/user/my-page": my_page,
    "/api/user/profile": public_profile,
    "/api/chat-text/edit": edit_chat,
    "/api/generated-contents/edit-icon": edit_icon,
    "/api/generated-contents/image-list": image_list,
    "/api/generated-contents/image-material-list": material_list,
}
WRITE_ROUTES = {
    "/api/user/change-name": change_name,
    "/api/user/change-comment": change_comment,
    "/api/user/set-emblem": set_emblem,
    "/api/user/set-captain": set_captain,
    "/api/chat-text/update": update_chat,
    "/api/chat-text/reset": reset_chat,
    "/api/generated-contents/unlock-ugc-material": unlock_material,
    "/api/generated-contents/upload-icon": upload_icon,
    "/api/generated-contents/upload-image": upload_image,
    "/api/generated-contents/change-image-slot-name": rename_image,
    "/api/generated-contents/move-image-slot": move_image,
    "/api/generated-contents/delete-image": delete_image,
    "/api/generated-contents/set-profile-image-slot": set_profile_image,
}
