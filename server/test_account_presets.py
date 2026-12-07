"""Regression coverage using the workspace's offline account and master data."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import msgpack

import bootstrap_server as bootstrap
import gacha_lib as gl
import savedata_lib as sd
import savedata_server as dashboard


class AccountPresetsTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(sd, "STATE_PATH", str(Path(temp) / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(Path(temp) / "gacha.json")))

    def create(self, preset):
        status, result = dashboard._create_preset({"preset": preset})
        self.assertEqual(status, 201, result)
        return result["slot"]

    def login(self):
        body, _headers = bootstrap.response_for("/api/user/top")
        return msgpack.unpackb(body, raw=False, strict_map_key=False)["userPersistentData"]

    def test_collection_is_separate_and_retains_account_progress(self):
        original = self.login()
        slot = self.create("collection")
        self.assertEqual(self.login(), original)
        sd.select_slot(slot["id"])
        collection = self.login()
        self.assertEqual(collection["user"]["level"], original["user"]["level"])
        heroes = {r["id"]: r for r in gl.charas() if r.get("levelParameters")}
        owned = {r["charaId"]: r["userChara"] for r in collection["charas"]
                 if r.get("userChara")}
        self.assertEqual(owned.keys(), heroes.keys())
        skin_colors = {r["charaSkinId"]: {c["charaSkinColorId"] for c in r["unlockedColors"]}
                       for r in collection["charaSkins"]}
        for skin in gl.skins():
            if skin["charaId"] in heroes:
                self.assertEqual(skin_colors[skin["id"]], {c["id"] for c in skin["colors"]})
        card_ids = {card["charaStyleCardId"] for card in collection["charaStyleCards"]}
        self.assertTrue(all(r["equipStyleCardId"] in card_ids for r in owned.values()))
        self.assertEqual(collection, self.login())
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.login(), original)

    def test_max_profile_is_shared_by_dashboard_and_character_actions(self):
        slot = self.create("max-level")
        sd.select_slot(slot["id"])
        profile = self.login()
        level = profile["user"]["level"]
        self.assertEqual((level["level"], level["nextLevelExp"]), (500, None))
        self.assertEqual(level["exp"], level["currentLevelExp"])
        self.assertEqual({(r["userChara"]["level"], r["userChara"]["skillLevel"])
                          for r in profile["charas"]}, {(50, 5)})
        for field, id_key, masters in (
            ("charaStyleCards", "charaStyleCardId", gl._master(103)),
            ("badges", "badgeId", gl.badges()),
            ("extraSkills", "extraSkillId", gl.extra_skills()),
        ):
            self.assertEqual(
                {r[id_key]: r["level"] for r in profile[field]},
                {r["id"]: max(lv["level"] for lv in r["levelParameters"]) for r in masters},
            )
        self.assertEqual(bootstrap._merged_top()[0], profile)
        preview = dashboard.api_dispatch("/api/state")[1]["account"]
        self.assertEqual((preview["level"], preview["charas"], preview["skins"]),
                         (500, len(profile["charas"]), len(profile["charaSkins"])))
        self.assertEqual(gl.load_state(), {"slots": {}})

    def test_fresh_account_starts_as_a_new_player_and_keeps_later_pulls(self):
        import account_presets

        original = self.login()
        slot = self.create("fresh")
        self.assertEqual(self.login(), original)
        sd.select_slot(slot["id"])
        profile = self.login()
        user = profile["user"]
        self.assertEqual((user["name"], user["level"]["level"], user["level"]["exp"]),
                         ("New-Player", 1, 0))
        self.assertEqual(user["tutorialStep"], 13)
        self.assertNotIn("iconPath", user)
        self.assertEqual(profile["jewel"], {"paid": 0, "free": 0})
        for field in ("resources", "charaAccessories", "badges", "extraSkills",
                      "charaSkinTokens", "gachaTickets"):
            self.assertEqual(profile[field], [], field)

        starters = {row["id"] for row in account_presets.starter_heroes()}
        self.assertEqual(len(starters), 14)
        owned = {r["charaId"]: r["userChara"] for r in profile["charas"] if r.get("userChara")}
        self.assertEqual(owned.keys(), starters)
        self.assertEqual({(uc["level"], uc["skillLevel"]) for uc in owned.values()}, {(1, 1)})
        archived_ids = {r["userChara"]["userCharaId"] for r in original["charas"]
                        if r.get("userChara")}
        self.assertFalse(archived_ids & {uc["userCharaId"] for uc in owned.values()})
        self.assertEqual(user["playerCharaId"], owned[1]["userCharaId"])
        skins = {r["charaSkinId"] for r in profile["charaSkins"]}
        self.assertEqual(skins, {uc["equipSkinId"] for uc in owned.values()})
        self.assertEqual({r["charaStyleCardId"] for r in profile["charaStyleCards"]},
                         {uc["equipStyleCardId"] for uc in owned.values()})
        self.assertFalse(sd.episodes_unlocked(slot))
        import profile_lib
        page = profile_lib.my_page(profile, sd.get_active_slot(), {})["user"]
        self.assertEqual((page["name"], page["comment"], page["playerCharaId"]),
                         ("New-Player", "", 1))
        self.assertEqual(profile, self.login())

        # Edits from the dashboard and gacha pulls layer on top of the reset.
        sd.update_slot(slot["id"], overrides={"level": 5, "freeJewel": 300})
        later = next(r for r in gl.charas() if r.get("category") == 1
                     and r["id"] not in starters)
        skin = next(s for s in gl.skins() if s["charaId"] == later["id"])
        state = gl.load_state()
        inventory = gl.slot_state(state, slot["id"])
        inventory["charaSkins"][str(skin["id"])] = {
            "charaSkinId": skin["id"], "equipSkinColorId": skin["colors"][0]["id"],
            "unlockedColors": [{"charaSkinColorId": skin["colors"][0]["id"], "level": 0}],
            "stockCount": 0}
        gl.save_state(state)
        profile = self.login()
        self.assertEqual((profile["user"]["level"]["level"], profile["jewel"]["free"]), (5, 300))
        owned = {r["charaId"] for r in profile["charas"] if r.get("userChara")}
        self.assertEqual(owned, starters | {later["id"]})

        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.login(), original)

    def test_invalid_preset_does_not_create_a_slot(self):
        before = sd.load_state()
        self.assertEqual(dashboard._create_preset({"preset": "unknown"})[0], 400)
        self.assertEqual(sd.load_state(), before)

    def test_unlisted_prototype_weapons_are_hidden_without_changing_saved_ownership(self):
        prototype = 32000004003  # Noah's Plain Jelly
        listed = 32000004004     # Noah's lantern jelly
        self.assertIn(prototype, {r["id"] for r in gl.accessories()})
        self.assertNotIn(prototype, {r["id"] for r in gl.selectable_accessories()})
        self.assertIn(listed, {r["id"] for r in gl.selectable_accessories()})

        def noah(profile):
            return next(r for r in profile["charas"] if r["charaId"] == 4)

        state = gl.load_state()
        inventory = gl.slot_state(state, sd.DEFAULT_SLOT["id"])
        inventory["charaAccessories"][str(prototype)] = {"charaAccessoryId": prototype}
        entry = noah(self.login())
        old_equipment = dict(entry["userChara"]["equipAccessoryInfo"] or {},
                             weaponAccessoryId=prototype, weaponAccessoryColorId=prototype * 10 + 1)
        entry["userChara"]["equipAccessoryInfo"] = old_equipment
        inventory["charas"]["4"] = entry
        gl.save_state(state)

        profile = self.login()
        self.assertNotIn(prototype, {r["charaAccessoryId"] for r in profile["charaAccessories"]})
        equipped = noah(profile)["userChara"]["equipAccessoryInfo"]
        self.assertEqual(equipped, {key: value for key, value in old_equipment.items()
                                    if not key.startswith("weapon")} or [])
        self.assertEqual(gl.load_state(), state)

        for preset in ("collection", "max-level"):
            slot = self.create(preset)
            sd.select_slot(slot["id"])
            profile = self.login()
            self.assertEqual({r["charaAccessoryId"] for r in profile["charaAccessories"]},
                             {r["id"] for r in gl.selectable_accessories()})

        banner = {"name": "Hero", "recommendedRewardList": [
            {"reward": {"referenceType": gl.RT_CHARA_ACCESSORY, "referenceId": prototype}},
        ]}
        pool = gl.build_pools(banner, profile)
        accessories = {reward["referenceId"] for rarity in pool.values() for reward in rarity.values()
                       if reward["referenceType"] == gl.RT_CHARA_ACCESSORY}
        self.assertIn(listed, accessories)
        self.assertNotIn(prototype, accessories)
