"""Historical gacha archive for the Festibattle private revival.

The live /api/gacha/top payload only carried the nine banners that were
running on the final day of the service.  All 177 historical banner sprites
are still present in the local asset bundle (bnr_<id>_1.ab), so this module
re-creates the missing banners as synthetic gacha entries that reuse the
original ids -- which makes the client draw the original artwork.

Banner names and dates come from the gacha-ticket master table (206:
11001..14021) plus a small table of names read off the remaining banner
artwork.  Pools are reconstructed by gacha_lib from the banner date and
collab group; the original line-ups and rates themselves were never shipped
to the client and cannot be recovered exactly.

Private, offline use only.
"""
import os
import re
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
BANNER_DIR = os.path.join(ROOT, "data", "assets", "a", "sprites", "banner", "gacha")
MASTER_DIR = os.path.join(ROOT, "data", "assets", "api", "fixed-data", "load")

OPEN_START = "2024-06-20T16:00:00.000+09:00"
OPEN_END = "2099-12-31T15:59:59.000+09:00"

# Product ids live in their own namespace so they never collide with the
# captured live products (which top out around 900000).
PRODUCT_BASE = 810000000

BANNER_RE = re.compile(r"^bnr_(\d+)_\d+_")

# Banners that were live on the final day.  They keep their captured
# entries and must not be duplicated.
LIVE_IDS = {99001, 99012, 99032, 99005, 99006, 99007, 99008, 10001, 40001}


# ---------------------------------------------------------------------------
# event start dates (JST), reconstructed from the release dates of the new
# hero skins in master 102 and cross-checked against the ticket expiry dates
# in master 206.
# ---------------------------------------------------------------------------
EVENT_START = {
    "ナイトメアヒロインズ": "2024-09-06",
    "真夏のプールサイド": "2024-09-17",
    "にゃんこ大戦争コラボ2": "2025-02-28",
    "にゃんこ大戦争": "2024-09-30",
    "ウィッチ＆ウルフ": "2024-10-14",
    "ウィッチ&ウルフ": "2024-10-14",
    "聖騎士と導きの妖精": "2024-11-15",
    "使命の剣士": "2024-10-31",
    "初音ミク": "2024-11-29",
    "スターダスト": "2024-12-16",
    "ネオ・サンライズ": "2024-12-30",
    "晴れ着のガーディアンズ": "2025-01-15",
    "シャインオブデスティニー": "2025-01-31",
    "祝祭のリベリオン": "2025-02-14",
    "黒猫のウィズ": "2025-03-14",
    "SPLASH RADIO": "2025-03-31",
    "エリジウム学園春選挙": "2025-04-14",
    "進撃の巨人第2弾": "2025-11-14",
    "進撃の巨人": "2025-04-30",
    "風雲 護刀少女伝": "2025-05-13",
    "護刀少女伝": "2025-05-13",
    "リゼロ": "2025-05-30",
    "Re:ゼロ": "2025-05-30",
    "異世界クエスト": "2025-06-13",
    "東京リベンジャーズ": "2025-06-30",
    "キラキラ☆サマービーチ": "2025-07-18",
    "とある科学の超電磁砲": "2025-07-31",
    "星咲く夜空": "2025-08-13",
    "空に翔けるFragment": "2025-08-29",
    "転生したらスライムだった件": "2025-09-30",
    "新祭戦": "2025-09-30",
    "デモニックインフルエンサー": "2025-11-28",
    "異空の幻惑者": "2025-10-14",
    "不屈の征服者": "2025-10-31",
    "ルナティック・ウィッチナイト": "2025-10-31",
    "恋のプリテンダー": "2025-12-12",
    "アクロスホーリーナイト": "2025-12-12",
    "聖夜のアツアツ収穫祭": "2025-12-24",
    "八雲めでたきお正月": "2025-12-31",
    "天穹の斬影剣": "2026-01-13",
    "輝跡のプレシャスガール": "2026-01-30",
    "聖炎の先導者": "2026-02-27",
    "果てなき": "2026-03-31",
    "ユニフォーム": "2025-02-28",
    # campaigns / celebrations
    "大感謝！オールスター": "2025-09-30",
    "3000万バトル感謝祭": "2025-04-30",
    "700万": "2025-11-28",
    "感謝祭": "2025-01-31",
    "Half anniv": "2025-03-31",
    "1.5周年": "2026-01-30",
    "前夜祭": "2025-08-13",
    "FGCS": "2025-07-18",
    "リリース記念": "2024-06-20",
    # short forms used by the 【復刻】 ticket names
    "プール": "2024-09-17",
    "ウィッチ": "2024-10-14",
    "聖騎士": "2024-11-15",
    "シャイン": "2025-01-31",
    "スターダスト": "2024-12-16",
    "晴れ着": "2025-01-15",
    "祝祭": "2025-02-14",
    "護刀": "2025-05-13",
    "サマービーチ": "2025-07-18",
    "空に翔ける": "2025-08-29",
    "デモニック": "2025-11-28",
    "異空": "2025-10-14",
    "不屈": "2025-10-31",
    "新祭戦": "2025-09-30",
    "アクロス": "2025-12-12",
    "聖夜": "2025-12-24",
    "八雲": "2025-12-31",
    "天穹": "2026-01-13",
    "鬼焔": "2025-12-24",
    "プレシャス": "2026-01-30",
    "聖炎": "2026-02-27",
}

# Keyword -> collab group.  Longest keyword wins.
GROUP_BY_NAME = {
    "モンスト": "monst",
    "白猫": "shiro",
    "ナイトメアヒロインズ": "shiro",
    "黒猫のウィズ": "shiro",
    "SPLASH RADIO": "shiro",
    "初音ミク": "miku",
    "転生したらスライムだった件": "tensura",
    "転スラ": "tensura",
    "進撃の巨人": "aot",
    "リゼロ": "rezero",
    "Re:ゼロ": "rezero",
    "東京リベンジャーズ": "tokyo",
    "とある科学の超電磁砲": "toaru",
    "にゃんこ大戦争": "nyanco",
}

# Ids that carry no gacha ticket in master 206.  Names were read from the
# extracted banner art; dates are the matching event start (or the nearest
# campaign window when the banner was a paid pick-up).
#   id: (name, start, group, kind, flags)
# kind: "chara" | "skill:any" | "skill:1".."skill:4"
# flags: set of "select" (whole collab group) / "allstar" (everything)
MANUAL = {
    1005: ("ユニフォーム★5確定", "2025-02-28", None, "chara", {"allstar"}),
    10002: ("サプライズ", "2024-06-20", None, "chara", {"allstar"}),
    11017: ("ヒーローピックアップ", "2025-11-14", None, "chara", set()),
    11025: ("水着だョ！全員集合！？", "2026-06-30", None, "chara", set()),

    12001: ("★5ウェア確定", "2024-06-20", None, "chara", {"allstar"}),
    12002: ("72時間限定★5ウェア確定", "2024-07-31", None, "chara", {"allstar"}),
    12003: ("リリース記念", "2024-06-20", None, "chara", {"allstar"}),
    12004: ("感謝祭★5ウェア確定", "2025-01-15", None, "chara", {"allstar"}),
    12005: ("1回限定★5ウェア確定", "2024-12-30", None, "chara", {"allstar"}),
    12006: ("謹賀新年 お正月限定", "2025-01-01", None, "chara", {"allstar"}),
    12007: ("★5ウェア確定！Half anniv.記念", "2025-03-31", None, "chara", {"allstar"}),
    12008: ("アタッカーウェア", "2025-02-28", None, "chara", {"allstar"}),
    12009: ("ガーディアンウェア", "2025-02-28", None, "chara", {"allstar"}),
    12010: ("キャスターウェア", "2025-02-28", None, "chara", {"allstar"}),
    12011: ("ランナーウェア", "2025-02-28", None, "chara", {"allstar"}),
    12013: ("Re:ゼロ", "2025-05-30", "rezero", "chara", set()),
    12014: ("東京リベンジャーズ", "2025-06-30", "tokyo", "chara", set()),
    12015: ("とある科学の超電磁砲", "2025-07-31", "toaru", "chara", set()),
    12016: ("ヒーローセレクション", "2025-01-15", None, "chara", {"allstar"}),
    12017: ("1回★5ウェア確定", "2025-02-14", None, "chara", {"allstar"}),
    12018: ("前夜祭", "2025-08-13", None, "chara", {"allstar"}),
    12019: ("前夜祭", "2025-08-13", None, "chara", {"allstar"}),
    12020: ("ヒーローセレクション", "2025-04-14", None, "chara", {"allstar"}),
    12021: ("1回★5ウェア確定", "2025-03-31", None, "chara", {"allstar"}),
    12022: ("ヒーローセレクション", "2025-05-13", None, "chara", {"allstar"}),
    12024: ("FGCS 2025 優勝チーム選抜", "2025-07-18", None, "chara", {"allstar"}),
    12025: ("空に翔けるFragment", "2025-08-29", None, "chara", set()),
    12026: ("転生したらスライムだった件", "2025-09-30", "tensura", "chara", set()),
    12027: ("初音ミク", "2024-11-29", "miku", "chara", set()),
    12028: ("ヒーローセレクション", "2025-06-13", None, "chara", {"allstar"}),
    12031: ("72時間限定★5ウェア確定", "2025-07-31", None, "chara", {"allstar"}),
    12032: ("進撃の巨人", "2025-04-30", "aot", "chara", set()),
    12033: ("ヒーローセレクション", "2025-08-29", None, "chara", {"allstar"}),
    12034: ("700万プレイ時間感謝祭EXスキルチップ", "2025-11-28", None, "skill:any", set()),
    12035: ("1回★5ウェア確定", "2025-09-30", None, "chara", {"allstar"}),
    12036: ("ヒーローセレクション", "2025-10-14", None, "chara", {"allstar"}),
    12037: ("豊穣の女神", "2025-11-28", None, "chara", set()),
    12039: ("使命の剣士EXスキル", "2024-10-31", None, "skill:any", set()),
    12040: ("天穹の斬影剣 春振袖", "2026-01-13", None, "chara", set()),
    12041: ("EXスキルセレクション", None, None, "skill:any", {"allstar"}),
    12042: ("1回★5EXスキル確定", "2025-12-31", None, "skill:any", {"allstar"}),
    12043: ("鬼焔の再臨者EXスキル", "2025-12-24", None, "skill:any", set()),
    12044: ("アクロスホーリーナイト", "2025-12-12", None, "chara", set()),
    12045: ("聖夜の収穫祭", "2025-12-24", None, "chara", set()),
    12046: ("八雲めでたきお正月", "2025-12-31", None, "chara", set()),
    12047: ("八雲めでたきお正月EXスキル", "2025-12-31", None, "skill:any", set()),
    12048: ("謹賀新年★5ウェア確定", "2026-01-13", None, "chara", {"allstar"}),
    12050: ("輝跡のプレシャスガール", "2026-01-30", None, "chara", set()),
    12051: ("不屈の征服者EXスキル", "2025-10-31", None, "skill:any", set()),
    12052: ("漆黒の終焉と鮮血の誓い", "2026-02-27", None, "chara", set()),

    13011: ("ヒーローピックアップ", "2025-08-13", None, "chara", set()),
    13014: ("使命の剣士EXスキル", "2024-10-31", None, "skill:any", set()),
    13015: ("天穹の斬影剣 春振袖", "2026-01-13", None, "chara", set()),
    13018: ("不屈の征服者EXスキル", "2025-10-31", None, "skill:any", set()),
    13019: ("デモニックインフルエンサー", "2025-11-28", None, "chara", set()),
    13020: ("にゃんこ大戦争", "2024-09-30", "nyanco", "chara", set()),

    14001: ("【復刻】ナイトメアヒロインズ", "2024-09-06", "shiro", "chara", set()),
    14003: ("【復刻】にゃんこ大戦争", "2024-09-30", "nyanco", "chara", set()),
    14004: ("【復刻】使命の剣士", "2024-10-31", None, "chara", set()),
    14005: ("【復刻】シャインオブデスティニー", "2025-01-31", None, "chara", set()),
    14009: ("【復刻】聖騎士と導きの妖精", "2024-11-15", None, "chara", set()),
    14011: ("【復刻】晴れ着のガーディアンズ", "2025-01-15", None, "chara", set()),
    14012: ("【復刻】キラキラ☆サマービーチ", "2025-07-18", None, "chara", set()),
    14016: ("【復刻】風雲 護刀少女伝", "2025-05-13", None, "chara", set()),
    14017: ("【復刻】黒世界エレジー", "2025-10-14", None, "chara", set()),
    14018: ("【復刻】スターダスト☆クリスマス", "2024-12-16", None, "chara", set()),
    14019: ("【復刻】キラキラ☆サマービーチ", "2025-07-18", None, "chara", set()),
    14020: ("星咲く夜空", "2025-08-13", None, "chara", set()),

    15001: ("アタッカーEXスキルチップ", None, None, "skill:1", set()),
    15002: ("ガーディアンEXスキルチップ", None, None, "skill:2", set()),
    15003: ("キャスターEXスキルチップ", None, None, "skill:3", set()),
    15004: ("ランナーEXスキルチップ", None, None, "skill:4", set()),

    30001: ("スペシャル", "2024-06-20", None, "chara", {"allstar"}),
    31001: ("チョコット", "2024-07-31", None, "chara", {"allstar"}),
    99000: ("フェスバ+オールスターガチャ", None, None, "chara", {"allstar"}),
}

# Numbered selection series derived from the banner artwork.
for _i in range(1, 10):
    MANUAL[16000 + _i] = (f"モンストセレクションガチャ{chr(0x2460 + _i - 1)}",
                          "2026-03-31", "monst", "chara", {"select"})
    MANUAL[17000 + _i] = (f"白猫セレクションガチャ{chr(0x2460 + _i - 1)}",
                          "2026-03-31", "shiro", "chara", {"select"})

# Older paid hero selections (banner art only shows the hero pair).
for _i in range(99009, 99017):
    MANUAL[_i] = ("モンストセレクション（アーカイブ）",
                  "2025-12-31", "monst", "chara", {"select"})
for _i in range(99017, 99035):
    MANUAL[_i] = ("白猫セレクション（アーカイブ）",
                  "2025-12-31", "shiro", "chara", {"select"})
for _i in (99002, 99003, 99004):
    MANUAL[_i] = ("フェスバ+オールスターガチャ", None, None, "chara", {"allstar"})


def _ids_on_disk():
    out = []
    for name in os.listdir(BANNER_DIR):
        m = BANNER_RE.match(name)
        if m:
            out.append(int(m.group(1)))
    return sorted(set(out))


def _ticket_names():
    """id -> banner name from master 206 (strip the ガチャチケット suffix)."""
    try:
        import msgpack
        with open(os.path.join(MASTER_DIR, "206.msgpack"), "rb") as f:
            data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
        tickets = list(data["fixedDataList"].values())[0]
    except Exception:
        return {}
    out = {}
    for t in tickets:
        tid = t.get("id")
        if not isinstance(tid, int):
            continue
        name = (t.get("name") or "").replace("ガチャチケット", "")
        if name.endswith("チケット"):
            name = name[:-len("チケット")]
        if name:
            out[tid] = name
    return out


def _group_for(name):
    best = None
    for kw, group in GROUP_BY_NAME.items():
        if kw in name and (best is None or len(kw) > len(best[0])):
            best = (kw, group)
    return best[1] if best else None


def _start_for(name, ticket):
    for kw in sorted(EVENT_START, key=len, reverse=True):
        if kw in name:
            return EVENT_START[kw]
    # Fall back to two weeks before the ticket expired; events ran 2-4 weeks
    # and the expiry date is the one reliable timestamp in the master data.
    exp = ticket.get("expireAt") if isinstance(ticket, dict) else None
    if exp:
        try:
            end = datetime.fromisoformat(str(exp))
            return (end - timedelta(days=18)).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def _kind_for(name):
    if "EXスキル" in name or "EXチップ" in name:
        return "skill:any"
    return "chara"


def load():
    """Return [{id, name, start, group, kind, select, allstar}] for the archive."""
    tickets = {}
    try:
        import msgpack
        with open(os.path.join(MASTER_DIR, "206.msgpack"), "rb") as f:
            data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
        for t in list(data["fixedDataList"].values())[0]:
            if isinstance(t.get("id"), int):
                tickets[t["id"]] = t
    except Exception:
        pass
    names = _ticket_names()

    out = []
    for gid in _ids_on_disk():
        if gid in LIVE_IDS:
            continue
        info = MANUAL.get(gid)
        ticket = tickets.get(gid)
        end = None
        if isinstance(ticket, dict) and ticket.get("expireAt"):
            end = str(ticket["expireAt"])[:10]
        if info:
            name, start, group, kind, flags = info
        else:
            if ticket:
                name = names.get(gid) or f"アーカイブ #{gid}"
            else:
                name = f"アーカイブ #{gid}"
            start = _start_for(name, ticket)
            group = _group_for(name)
            kind = _kind_for(name)
            flags = set()
        # The ticket expiry tracks the whole campaign (a shared ticket can
        # outlive a revival by months), so only keep it when it looks like
        # this banner's own end date.
        if end and start:
            try:
                span = (datetime.fromisoformat(end)
                        - datetime.fromisoformat(start)).days
                if span < 0 or span > 45:
                    end = None
            except ValueError:
                end = None
        else:
            end = None
        out.append({
            "id": gid,
            "name": name,
            "start": start,
            "end": end,
            "group": group,
            "kind": kind,
            "select": "select" in flags,
            "allstar": "allstar" in flags,
        })

    # Newest first; undated campaign banners last.
    out.sort(key=lambda m: (m["start"] or "", m["id"]), reverse=True)
    return out


def client_entry(meta, featured):
    """Build the clean GachaTop entry (no private keys) for one banner."""
    gid = meta["id"]
    base = PRODUCT_BASE + gid * 10
    rec = []
    for ref_type, ref_id in featured:
        rec.append({
            "rarity": 5,
            "reward": {"referenceType": ref_type, "referenceId": ref_id,
                       "referenceAmount": 1},
            "description": "",
        })
    skill = meta["kind"].startswith("skill")
    info = ("<color=#ffff00>アーカイブ復刻</color> "
            + ("EXスキルチップガチャ" if skill else "当時のラインナップで抽選"))
    return {
        "id": gid,
        "name": meta["name"],
        "infoText": info,
        "repertoireId": 1,
        "recommendedRewardSortType": 1,
        "isNoScrollRecommendedReward": False,
        "products": [
            {
                "id": base + 1, "gachaId": gid, "spinCount": 1,
                "costType": 2, "costAmount": 50,
                "startAt": OPEN_START, "endAt": OPEN_END,
            },
            {
                "id": base + 2, "gachaId": gid, "spinCount": 10,
                "costType": 2, "costAmount": 500,
                "buttonPopupText": "★3以上確定！",
                "startAt": OPEN_START, "endAt": OPEN_END,
            },
        ],
        "recommendedRewardList": rec,
    }
