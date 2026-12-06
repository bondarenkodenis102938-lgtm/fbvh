import unittest

from scripts.ftb_mapping import analyze_progress, collect_definition_ids


class FtbMappingTests(unittest.TestCase):
    def test_definition_ids_include_nested_tasks_and_detect_duplicates(self):
        definitions = collect_definition_ids([
            {"quests": [
                {"id": "Q1", "tasks": [{"id": "T1"}, {"id": "T2"}]},
                {"id": "Q2", "tasks": [{"id": "T1"}]},
            ]}
        ])
        self.assertEqual(definitions["quest_count"], 2)
        self.assertEqual(definitions["quest_ids"], {"Q1", "Q2"})
        self.assertEqual(definitions["task_ids"], {"T1", "T2"})
        self.assertEqual(definitions["duplicate_task_ids"], 1)

    def test_progress_scope_and_id_intersections(self):
        player_id = "12345678-1234-4234-8234-123456789abc"
        party_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        definitions = collect_definition_ids([
            {"quests": [{"id": "Q1", "tasks": [{"id": "T1"}]}]}
        ])
        report = analyze_progress(
            [
                {"uuid": player_id, "_source_filename_uuid": player_id,
                 "completed": {"Q1": 1}, "started": {"Q1": 1},
                 "task_progress": {"T1": 1}, "claimed_rewards": {}},
                {"uuid": party_id, "completed": {"Q1": 1}, "started": {},
                 "task_progress": {"UNKNOWN": 1}, "claimed_rewards": {}},
                {"uuid": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
            ],
            [{"id": player_id}],
            [{"id": party_id, "ranks": {player_id: "owner"}}],
            definitions,
        )
        self.assertEqual(report["scope_counts"], {
            "player": 1, "team": 1, "unmatched": 1
        })
        self.assertEqual(report["players_found_in_party_ranks"], 1)
        self.assertTrue(report["progress_files"][0]["filename_uuid_matches_internal_uuid"])
        self.assertEqual(report["progress_files"][0]["completed_quest_matches"], 1)
        self.assertEqual(report["progress_files"][0]["task_progress_task_matches"], 1)
        self.assertEqual(report["progress_files"][1]["task_progress_task_matches"], 0)
        self.assertNotIn(player_id, repr(report))
        self.assertNotIn(party_id, repr(report))

    def test_filename_uuid_can_resolve_progress_when_embedded_uuid_is_not_string(self):
        player_id = "12345678-1234-4234-8234-123456789abc"
        definitions = collect_definition_ids([])
        report = analyze_progress(
            [{"uuid": [1, 2, 3, 4], "_source_filename_uuid": player_id}],
            [{"id": player_id}],
            [],
            definitions,
        )
        row = report["progress_files"][0]
        self.assertEqual(row["scope"], "player")
        self.assertEqual(row["identity_source"], "filename")
        self.assertEqual(row["embedded_uuid_type"], "list")

    def test_invalid_uuid_does_not_match(self):
        definitions = collect_definition_ids([])
        report = analyze_progress([{"uuid": "not-a-uuid"}], [], [], definitions)
        self.assertEqual(report["progress_files"][0]["scope"], "unmatched")


if __name__ == "__main__":
    unittest.main()
