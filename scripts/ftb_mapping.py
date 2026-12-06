"""Pure analysis helpers for mapping FTB Quests progress to definitions and FTB Teams.

All identifiers are compared in memory. Callers must not print raw identifiers.
"""
from __future__ import annotations

import re
from collections import Counter

_UUID_RE = re.compile(
    r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


def _uuid(value):
    if isinstance(value, str) and _UUID_RE.fullmatch(value):
        return value.lower()
    return None


def collect_definition_ids(chapters):
    """Return quest/task ID sets and duplicate counts from parsed chapter compounds."""
    quest_ids = []
    task_ids = []
    chapter_count = 0
    quest_count = 0
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        chapter_count += 1
        quests = chapter.get("quests", [])
        if not isinstance(quests, list):
            continue
        for quest in quests:
            if not isinstance(quest, dict):
                continue
            quest_count += 1
            qid = quest.get("id")
            if isinstance(qid, str) and qid:
                quest_ids.append(qid)
            tasks = quest.get("tasks", [])
            if isinstance(tasks, list):
                for task in tasks:
                    if isinstance(task, dict):
                        tid = task.get("id")
                        if isinstance(tid, str) and tid:
                            task_ids.append(tid)
    q_counts, t_counts = Counter(quest_ids), Counter(task_ids)
    return {
        "chapter_count": chapter_count,
        "quest_count": quest_count,
        "quest_ids": set(quest_ids),
        "task_ids": set(task_ids),
        "duplicate_quest_ids": sum(n - 1 for n in q_counts.values() if n > 1),
        "duplicate_task_ids": sum(n - 1 for n in t_counts.values() if n > 1),
    }


def _keys(value):
    return set(value.keys()) if isinstance(value, dict) else set()


def analyze_progress(progress_files, player_records, party_records, definitions):
    """Analyze parsed objects. No raw identifiers are included in the returned report."""
    players = {}
    for record in player_records:
        rid = _uuid(record.get("id"))
        if rid:
            players[rid] = record
    parties = {}
    for record in party_records:
        rid = _uuid(record.get("id"))
        if rid:
            parties[rid] = record

    players_in_party = set()
    party_owner_matches = 0
    for party in parties.values():
        ranks = party.get("ranks")
        for member_id in _keys(ranks):
            member = _uuid(member_id)
            if member in players:
                players_in_party.add(member)
        owner = _uuid(party.get("owner"))
        if owner in players:
            party_owner_matches += 1

    quest_ids = definitions["quest_ids"]
    task_ids = definitions["task_ids"]
    rows = []
    for progress in progress_files:
        embedded_value = progress.get("uuid")
        raw_uuid = _uuid(embedded_value)
        filename_uuid = _uuid(progress.get("_source_filename_uuid"))
        identity_uuid = filename_uuid or raw_uuid
        player_match = identity_uuid in players if identity_uuid else False
        party_match = identity_uuid in parties if identity_uuid else False
        if player_match and party_match:
            scope = "ambiguous_player_and_party"
        elif player_match:
            scope = "player"
        elif party_match:
            scope = "team"
        else:
            scope = "unmatched"

        completed = _keys(progress.get("completed"))
        started = _keys(progress.get("started"))
        task_progress = _keys(progress.get("task_progress"))
        claimed = progress.get("claimed_rewards")
        claimed_keys = _keys(claimed)
        claimed_quest_matches = sum(
            1 for key in claimed_keys
            if key in quest_ids or (isinstance(key, str) and key.split(":", 1)[0] in quest_ids)
        )
        rows.append({
            "scope": scope,
            "embedded_uuid_type": type(embedded_value).__name__ if "uuid" in progress else "missing",
            "embedded_uuid_is_standard_string": raw_uuid is not None,
            "identity_source": "filename" if filename_uuid else ("embedded_uuid" if raw_uuid else "unresolved"),
            "filename_uuid_matches_internal_uuid": (
                filename_uuid == raw_uuid if filename_uuid and raw_uuid else None
            ),
            "completed_keys": len(completed),
            "completed_quest_matches": len(completed & quest_ids),
            "completed_task_matches": len(completed & task_ids),
            "started_keys": len(started),
            "started_quest_matches": len(started & quest_ids),
            "started_task_matches": len(started & task_ids),
            "task_progress_keys": len(task_progress),
            "task_progress_task_matches": len(task_progress & task_ids),
            "claimed_reward_outer_keys": len(claimed_keys),
            "claimed_reward_quest_matches": claimed_quest_matches,
        })

    return {
        "players": len(players),
        "parties": len(parties),
        "players_found_in_party_ranks": len(players_in_party),
        "party_owner_matches_player_records": party_owner_matches,
        "definitions": {
            key: value for key, value in definitions.items()
            if key not in ("quest_ids", "task_ids")
        },
        "progress_files": rows,
        "scope_counts": dict(Counter(row["scope"] for row in rows)),
    }
