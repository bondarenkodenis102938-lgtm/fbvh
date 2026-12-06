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
