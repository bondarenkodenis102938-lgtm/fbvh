import unittest

from scripts.inspect_ftb_progress_semantics import classify_map, definition_indexes, value_shape


class ProgressSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.quests, self.tasks, self.rewards, _ = definition_indexes([
            {"title": "Steam", "quests": [{
                "id": "Q1", "title": "Steam power",
                "tasks": [{"id": "T1", "title": "Make a boiler", "type": "item"}],
                "rewards": [{"id": "R1", "type": "item"}],
            }]}
        ])

    def test_map_keys_match_quest_and_task_definitions(self):
        report = classify_map(
            {"Q1": 1, "T1": {"progress": 3}, "UNKNOWN": False},
            self.quests, self.tasks, self.rewards,
        )
        self.assertEqual(report["key_matches"], {"quest": 1, "task": 1, "other": 1})
        self.assertEqual(report["nested_key_matches"], {"other": 1})
        self.assertEqual(len(report["samples"]), 3)

    def test_nested_reward_id_is_detected(self):
        report = classify_map(
            {"opaque-parent": {"R1": True}},
            self.quests, self.tasks, self.rewards,
        )
        self.assertEqual(report["key_matches"], {"other": 1})
        self.assertEqual(report["nested_key_matches"], {"reward": 1})

    def test_string_values_are_not_exposed(self):
        self.assertEqual(value_shape("private-player-label"), {"type": "string", "length": 20})


if __name__ == "__main__":
    unittest.main()
