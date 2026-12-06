import os
import tempfile
import unittest

import world_db


class WorldDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "test.sqlite")
        world_db.init_db(self.path)
        self.player_id = "12345678-1234-4234-8234-123456789abc"
        world_db.upsert_player(self.player_id, "TestPlayer", db_path=self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_profile_resolves_by_name_and_uuid(self):
        by_name = world_db.get_player_profile("testplayer", self.path)
        by_uuid = world_db.get_player_profile(self.player_id, self.path)
        self.assertTrue(by_name["found"])
        self.assertEqual(by_name["player_id"], by_uuid["player_id"])
        self.assertEqual(by_name["name"], "TestPlayer")

    def test_note_validation_and_label(self):
        result = world_db.save_player_note(
            "TestPlayer", "Likes exploring", 87, "I", "S",
            evidence="Repeatedly chose exploration", db_path=self.path
        )
        self.assertTrue(result["saved"])
        self.assertEqual(result["label"], "(87%, I, S)")
        notes = world_db.list_player_notes("TestPlayer", db_path=self.path)
        self.assertEqual(len(notes["notes"]), 1)
        self.assertEqual(notes["notes"][0]["note_type"], "S")

    def test_revision_preserves_old_version(self):
        result = world_db.save_player_note(
            "TestPlayer", "Old note", 60, "M", "FACT",
            evidence="First observation", db_path=self.path
        )
        updated = world_db.revise_player_note(
            result["note_id"], content="Updated note", confidence=90,
            reason="New evidence", db_path=self.path
        )
        self.assertTrue(updated["updated"])
        with world_db.connect(self.path) as db:
            revision = db.execute(
                "SELECT old_content,old_confidence FROM player_note_revisions WHERE note_id=?",
                (result["note_id"],)
            ).fetchone()
        self.assertEqual(revision["old_content"], "Old note")
        self.assertEqual(revision["old_confidence"], 60)

    def test_archive_keeps_record(self):
        result = world_db.save_player_note(
            "TestPlayer", "Temporary fact", 100, "R", "FACT",
            evidence="Direct statement", db_path=self.path
        )
        self.assertTrue(world_db.archive_player_note(result["note_id"], db_path=self.path)["archived"])
        notes = world_db.list_player_notes("TestPlayer", db_path=self.path)
        self.assertEqual(notes["notes"], [])

    def test_quest_details_returns_tasks_rewards_and_dependencies(self):
        now = 1
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO quest_chapters(chapter_id,filename,title,subtitle,icon,raw_json,source_hash,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("chapter-a", "chapter-a.snbt", "Chapter A", "", "", "{}", "hash", now),
            )
            db.execute(
                """INSERT INTO quest_definitions(quest_id,chapter_id,title,description_json,dependencies_json,
                   repeatable,raw_json,source_hash,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                ("quest-a", "chapter-a", "Quest A", "[]", "[]", 0, '{"id":"quest-a"}', "hash", now),
            )
            db.execute(
                """INSERT INTO quest_definitions(quest_id,chapter_id,title,description_json,dependencies_json,
                   repeatable,raw_json,source_hash,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                ("quest-b", "chapter-a", "Quest B", "[]", '["quest-a"]', 0, '{"id":"quest-b"}', "hash", now),
            )
            db.execute(
                "INSERT INTO quest_tasks(task_id,quest_id,task_type,title,raw_json,updated_at) VALUES(?,?,?,?,?,?)",
                ("task-b", "quest-b", "item", "Get item", '{"id":"task-b"}', now),
            )
            db.execute(
                "INSERT INTO quest_rewards(reward_id,quest_id,reward_type,raw_json,updated_at) VALUES(?,?,?,?,?)",
                ("reward-b", "quest-b", "item", '{"id":"reward-b"}', now),
            )
        details = world_db.get_quest_details("quest-b", self.path)
        self.assertTrue(details["found"])
        self.assertEqual(details["chapter_title"], "Chapter A")
        self.assertEqual(details["resolved_dependencies"][0]["title"], "Quest A")
        self.assertEqual(details["tasks"][0]["title"], "Get item")
        self.assertEqual(details["rewards"][0]["reward_id"], "reward-b")

    def test_list_quest_chapters_counts_quests(self):
        with world_db.connect(self.path) as db:
            db.execute(
                "INSERT INTO quest_chapters(chapter_id,filename,title,subtitle,icon,raw_json,source_hash,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("chapter-b", "chapter-b.snbt", "Chapter B", "", "", "{}", "hash", 1),
            )
            db.execute(
                """INSERT INTO quest_definitions(quest_id,chapter_id,title,description_json,dependencies_json,
                   repeatable,raw_json,source_hash,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                ("quest-c", "chapter-b", "Quest C", "[]", "[]", 0, "{}", "hash", 1),
            )
        chapters = world_db.list_quest_chapters(db_path=self.path)
        chapter = next(item for item in chapters if item["chapter_id"] == "chapter-b")
        self.assertEqual(chapter["quest_count"], 1)

    def test_note_constraints(self):
        with self.assertRaises(ValueError):
            world_db.save_player_note(
                "TestPlayer", "bad confidence", 101, "I", "FACT",
                evidence="test", db_path=self.path
            )
        with self.assertRaises(ValueError):
            world_db.save_player_note(
                "TestPlayer", "bad importance", 90, "X", "FACT",
                evidence="test", db_path=self.path
            )


if __name__ == "__main__":
    unittest.main()
