"""Local Dashboard device assignments. ADB serials locate devices only."""

import json
import os
from pathlib import Path
import subprocess
import threading

import friend_lib


REGISTRY_PATH = Path(__file__).with_name("devices.json")
_LOCK = threading.RLock()


def discover(adb):
    try:
        output = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=4, check=True)
    except (OSError, subprocess.SubprocessError):
        return {}, "無法讀取 ADB 裝置。已儲存的綁定仍可管理。"
    devices = {}
    for line in output.stdout.partition("List of devices attached")[2].splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0].startswith("*"):
            continue
        serial, status, *details = fields
        model = next((part[6:] for part in details if part.startswith("model:")), "")
        devices[serial] = {"status": status, "model": model}
    return devices, ""


def _read():
    try:
        registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(registry, dict) or any(not isinstance(entry, dict) for entry in registry.values()):
        raise OSError("Invalid device registry")
    return registry


def _linked_slot(entry, slots):
    slot = slots.get(entry.get("slotId"))
    if slot and friend_lib.public_id(slot) == entry.get("playerId"):
        return slot
    return None


def bound_slot(serial, slots):
    with _LOCK:
        entry = _read().get(serial, {})
    return _linked_slot(entry, {slot["id"]: slot for slot in slots})


def dashboard_view(main_serial, active_slot, slots, connected, adb_error):
    by_id = {slot["id"]: slot for slot in slots}
    with _LOCK:
        registry = _read()
    serials = [main_serial, *sorted((connected.keys() | registry.keys()) - {main_serial})]
    devices = []
    for serial in serials:
        main = serial == main_serial
        entry = registry.get(serial, {})
        link = connected.get(serial, {})
        slot = active_slot if main else _linked_slot(entry, by_id)
        devices.append({
            "serial": serial,
            "label": "Main" if main else entry.get("label") or link.get("model") or serial,
            "main": main,
            "status": link.get("status", "unknown" if adb_error else "offline"),
            "slotId": slot["id"] if slot else None,
        })
    return {"devices": devices, "adbError": adb_error}


def bind(serial, label, slot_id, *, main_serial, active_slot, slots, connected):
    if any(not isinstance(value, str) for value in (serial, label, slot_id)):
        raise ValueError("裝置資料格式錯誤")
    label = label.strip()
    if not label or len(label) > 60:
        raise ValueError("裝置名稱須為 1 至 60 個字")
    if serial == main_serial:
        raise ValueError("Main 使用 Dashboard 的目前存檔")
    by_id = {slot["id"]: slot for slot in slots}
    slot = by_id.get(slot_id)
    if slot_id and slot is None:
        raise ValueError("找不到選擇的存檔")
    if slot_id and slot_id == active_slot["id"]:
        raise ValueError("請選擇與 Main 不同的存檔")
    with _LOCK:
        registry = _read()
        if serial not in registry and connected.get(serial, {}).get("status") != "device":
            raise ValueError("請先連接此裝置至 ADB")
        if slot and any(other_serial != serial and _linked_slot(entry, by_id) == slot
                        for other_serial, entry in registry.items()):
            raise ValueError("此存檔已綁定至另一台裝置")
        registry[serial] = {"label": label, "slotId": slot_id or None,
                            "playerId": friend_lib.public_id(slot) if slot else None}
        temporary = REGISTRY_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, REGISTRY_PATH)
