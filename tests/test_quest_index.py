import os
import tempfile
import unittest

import quest_index
import world_db


class QuestIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "quest-index.sqlite")
        world_db.init_db(self.path)
        with world_db.connect(self.path) as db:
            db.executescript(quest_index.SCHEMA)

    def tearDown(self):
        self.temp.cleanup()


    def _seed_quests(self):
        with world_db.connect(self.path) as db:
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
