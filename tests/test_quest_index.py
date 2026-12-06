import os
import tempfile
import unittest

import quest_index
import world_db


class QuestIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "quest-index.sqlite")
        self.old_db_path = os.environ.get("GAIKA_DB_PATH")
        os.environ["GAIKA_DB_PATH"] = self.path
        world_db.init_db(self.path)
        with world_db.connect(self.path) as db:
            db.executescript(quest_index.SCHEMA)

    def tearDown(self):
        if self.old_db_path is None:
            os.environ.pop("GAIKA_DB_PATH", None)
        else:
            os.environ["GAIKA_DB_PATH"] = self.old_db_path
        self.temp.cleanup()


    def _seed_quests(self):
        with world_db.connect(self.path) as db:
            for chapter_id, filename, title in (
                ("c1", "questsstoneage.snbt", "Каменный век"),
                ("c2", "lv__low_voltage.snbt", "Низкое напряжение"),
            ):
                db.execute(
                    """INSERT INTO quest_chapters(
                        chapter_id,filename,title,raw_json,source_hash,updated_at
                    ) VALUES(?,?,?,?,?,?)""",
                    (chapter_id, filename, title, "{}", "fixture", 1),
                )
            for quest_id, chapter_id, title in (
                ("q1", "c1", "Получить медь"), ("q2", "c2", "Собрать генератор")
            ):
                db.execute(
                    """INSERT INTO quest_definitions(
                        quest_id,chapter_id,title,description_json,dependencies_json,
                        repeatable,raw_json,source_hash,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (quest_id, chapter_id, title, "[]", "[]", 0, "{}", "fixture", 1),
                )
            db.execute(
                """INSERT INTO qx_quest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("q1", "c1", "questsstoneage", "Каменный век", 0, 1, "STONE",
                 "Получить медь", "plain", "Найти медную руду", "tfc: copper", 1),
            )
            db.execute(
                """INSERT INTO qx_quest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("q2", "c2", "lv__low_voltage", "Низкое напряжение", 1, 4, "LV",
                 "Собрать генератор", "plain", "Сделать генератор", "gtceu: generator", 1),
            )
            db.execute(
                "INSERT INTO quest_tasks(task_id,quest_id,task_type,title,raw_json,updated_at) VALUES(?,?,?,?,?,?)",
                ("t1", "q1", "item", "", "{}", 1),
            )
            db.execute(
                "INSERT INTO quest_tasks(task_id,quest_id,task_type,title,raw_json,updated_at) VALUES(?,?,?,?,?,?)",
                ("t2", "q2", "craft", "", "{}", 1),
            )
            db.execute(
                "INSERT INTO schema_meta(key,value) VALUES('qx_signature',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (quest_index._signature(db),),
            )

    def test_search_filters_by_chapter_tier_and_task_type(self):
        self._seed_quests()
        with world_db.connect(self.path) as db:
            rows = quest_index._search_quests(
                db, "", 20, chapter="каменный", tier="stone", task_type="item"
            )
        self.assertEqual([row["quest_id"] for row in rows], ["q1"])
        self.assertEqual(rows[0]["task_types"], ["item"])

    def test_search_filters_completed_and_open_for_player(self):
        self._seed_quests()
        player_uuid = "00000000-0000-0000-0000-000000000001"
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO players(uuid,last_known_name,first_seen_at,last_seen_at) VALUES(?,?,?,?)",
                (player_uuid, "TestPlayer", 1, 1),
            )
            db.execute(
                """INSERT INTO progress_observations(
                    scope_type,scope_id,state_kind,object_id,object_type,value_json,source_file,observed_at
                ) VALUES(?,?,?,?,?,?,?,?)""",
                ("player", player_uuid, "completed", "q1", "quest", "123000", "test.snbt", 1),
            )
            done = quest_index._search_quests(db, "", 20, "TestPlayer", status="done")
            opened = quest_index._search_quests(db, "", 20, "TestPlayer", status="open")
        self.assertEqual([row["quest_id"] for row in done], ["q1"])
        self.assertEqual([row["quest_id"] for row in opened], ["q2"])


    def test_personal_and_team_progress_are_separate(self):
        self._seed_quests()
        player_uuid = "00000000-0000-0000-0000-000000000001"
        team_id = "00000000-0000-0000-0000-000000000002"
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO players(uuid,last_known_name,first_seen_at,last_seen_at) VALUES(?,?,?,?)",
                (player_uuid, "TestPlayer", 1, 1),
            )
            db.execute(
                "INSERT INTO teams(team_id,display_name,updated_at) VALUES(?,?,?)",
                (team_id, "Test Team", 1),
            )
            db.execute(
                "INSERT INTO team_memberships(team_id,player_uuid,first_seen_at,last_seen_at,active) VALUES(?,?,?,?,1)",
                (team_id, player_uuid, 1, 1),
            )
            for scope_type, scope_id, quest_id in (
                ("player", player_uuid, "q1"), ("team", team_id, "q2")
            ):
                db.execute(
                    """INSERT INTO progress_observations(
                        scope_type,scope_id,state_kind,object_id,object_type,value_json,source_file,observed_at
                    ) VALUES(?,?,?,?,?,?,?,?)""",
                    (scope_type, scope_id, "completed", quest_id, "quest", "123000", "test.snbt", 1),
                )
            p, personal_map, team_map, combined_map = quest_index._progress_maps(db, "TestPlayer")
        self.assertIn("q1", personal_map)
        self.assertNotIn("q2", personal_map)
        self.assertIn("q2", team_map)
        self.assertNotIn("q1", team_map)
        self.assertEqual(set(combined_map), {"q1", "q2"})

    def test_quest_tree_contains_prerequisite_and_unlock_edges(self):
        self._seed_quests()
        with world_db.connect(self.path) as db:
            db.execute("INSERT INTO qx_dep(quest_id,dep_id) VALUES(?,?)", ("q2", "q1"))
        result = quest_index.get_quest_tree("q1", max_depth=3)
        self.assertTrue(result["found"])
        self.assertEqual({n["quest_id"] for n in result["nodes"]}, {"q1", "q2"})
        self.assertIn({"from": "q1", "to": "q2", "type": "unlocks"}, result["edges"])
        self.assertTrue(all(n["url"].startswith("quest://") for n in result["nodes"]))

    def test_details_include_raw_task_and_reward_structures(self):
        self._seed_quests()
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO quest_rewards(reward_id,quest_id,reward_type,raw_json,updated_at) VALUES(?,?,?,?,?)",
                ("r1", "q1", "item", '{"item":{"id":"minecraft:iron_ingot","Count":4}}', 1),
            )
        result = quest_index.get_quest_details("q1")
        self.assertEqual(result["tasks"][0]["type"], "item")
        self.assertIn("data", result["tasks"][0])
        self.assertEqual(result["rewards"][0]["type"], "item")
        self.assertEqual(result["rewards"][0]["data"]["item"]["Count"], 4)


    def test_chapter_overview_keeps_side_chapters_separate(self):
        self._seed_quests()
        chapters = quest_index.list_quest_chapters()
        self.assertEqual(len(chapters), 2)
        self.assertEqual({row["chapter"] for row in chapters},
                         {"Каменный век", "Низкое напряжение"})

    def test_unknown_dependency_is_reported_not_treated_as_satisfied(self):
        self._seed_quests()
        with world_db.connect(self.path) as db:
            db.execute("INSERT INTO qx_dep(quest_id,dep_id) VALUES(?,?)", ("q2", "missing-id"))
        player_uuid = "00000000-0000-0000-0000-000000000001"
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO players(uuid,last_known_name,first_seen_at,last_seen_at) VALUES(?,?,?,?)",
                (player_uuid, "TestPlayer", 1, 1),
            )
        result = quest_index.get_next_quests("TestPlayer")
        self.assertNotIn("q2", [q["quest_id"] for q in result["quests"]])
        self.assertIn("missing-id", result["unresolved_dependency_ids"])

    def test_signature_changes_when_translation_text_changes(self):
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO qx_lang(key,text) VALUES(?,?)",
                ("quests.example.title", "First title"),
            )
            first = quest_index._signature(db)

            db.execute(
                "UPDATE qx_lang SET text=? WHERE key=?",
                ("Updated title", "quests.example.title"),
            )
            second = quest_index._signature(db)

        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
