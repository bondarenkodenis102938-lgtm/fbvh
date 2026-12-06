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
