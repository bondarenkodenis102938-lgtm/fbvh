#!/usr/bin/env python3
"""Inspect FTB Quests progress value semantics without exposing player identifiers.

Reads bounded quest definitions and save files over read-only SFTP. Output is
limited to human-readable quest/task labels, structural value summaries and
aggregate counts. It never prints UUIDs, player names, team names or opaque IDs.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import stat
from collections import Counter

import paramiko
from dotenv import load_dotenv

try:
    # Package import: used by unittest and `python -m`.
    from .ftb_snbt import parse_snbt
except ImportError:
    # Direct script execution: `python scripts/inspect_ftb_progress_semantics.py`.
    from ftb_snbt import parse_snbt

MAX_FILE_BYTES = 100_000
MAX_FILES_PER_GROUP = 100
SAMPLES_PER_KIND = 12
UUID_RE = re.compile(r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def valid_uuid(value):
    return value.lower() if isinstance(value, str) and UUID_RE.fullmatch(value) else None


def read_snbt(sftp, path):
    with sftp.open(path, "rb") as remote:
        raw = remote.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("file exceeds safety limit")
    value = parse_snbt(raw.decode("utf-8", "replace"))
    if not isinstance(value, dict):
        raise ValueError("SNBT root is not a compound")
    return value


def list_snbt(sftp, root, relative):
    folder = posixpath.join(root, relative)
    try:
        entries = sftp.listdir_attr(folder)
    except IOError:
        return [], 0
    paths, skipped = [], 0
    for entry in entries:
        if not entry.filename.lower().endswith(".snbt"):
            continue
        if entry.st_mode is not None and not stat.S_ISREG(entry.st_mode):
            continue
        if (entry.st_size or 0) > MAX_FILE_BYTES:
            skipped += 1
            continue
        paths.append(posixpath.join(folder, entry.filename))
    paths.sort()
    if len(paths) > MAX_FILES_PER_GROUP:
        skipped += len(paths) - MAX_FILES_PER_GROUP
        paths = paths[:MAX_FILES_PER_GROUP]
    return paths, skipped


def read_many(sftp, paths, filename_uuid=False):
    values, errors = [], 0
    for path in paths:
        try:
            item = read_snbt(sftp, path)
            if filename_uuid:
                item["_filename_uuid"] = posixpath.basename(path)[:-5]
            values.append(item)
        except Exception:
            errors += 1
    return values, errors


def value_shape(value, depth=0):
    """Describe types and sizes, not arbitrary identifiers or full payloads."""
    if isinstance(value, dict):
        result = {"type": "compound", "size": len(value)}
        if depth < 1:
            result["value_types"] = dict(Counter(type(v).__name__ for v in value.values()))
        return result
    if isinstance(value, list):
        return {"type": "list", "size": len(value)}
    if value is None:
        return {"type": "null"}
    if isinstance(value, (bool, int, float)):
        return {"type": type(value).__name__, "value": value}
    if isinstance(value, str):
        return {"type": "string", "length": len(value)}
    return {"type": type(value).__name__}


def definition_indexes(chapters):
    quests, tasks, rewards = {}, {}, {}
    chapter_rows = []
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        chapter_title = chapter.get("title") or chapter.get("subtitle") or "(untitled chapter)"
        chapter_rows.append({
            "title": str(chapter_title)[:100],
            "quest_count": len(chapter.get("quests", [])) if isinstance(chapter.get("quests"), list) else 0,
        })
        for quest in chapter.get("quests", []) if isinstance(chapter.get("quests"), list) else []:
            if not isinstance(quest, dict):
                continue
            qid = quest.get("id")
            if isinstance(qid, str):
                quests[qid] = {
                    "title": str(quest.get("title") or "(untitled quest)")[:120],
                    "chapter": str(chapter_title)[:100],
                    "dependencies": len(quest.get("dependencies", [])) if isinstance(quest.get("dependencies"), list) else 0,
                    "task_count": len(quest.get("tasks", [])) if isinstance(quest.get("tasks"), list) else 0,
                    "repeatable": quest.get("repeatable"),
                }
            for task in quest.get("tasks", []) if isinstance(quest.get("tasks"), list) else []:
                if isinstance(task, dict) and isinstance(task.get("id"), str):
                    tasks[task["id"]] = {
                        "quest_title": str(quest.get("title") or "(untitled quest)")[:120],
                        "task_title": str(task.get("title") or task.get("type") or "(untitled task)")[:100],
                        "task_type": str(task.get("type") or "unknown")[:60],
                    }
            for reward in quest.get("rewards", []) if isinstance(quest.get("rewards"), list) else []:
                if isinstance(reward, dict) and isinstance(reward.get("id"), str):
                    rewards[reward["id"]] = {
                        "quest_title": str(quest.get("title") or "(untitled quest)")[:120],
                        "reward_type": str(reward.get("type") or "unknown")[:60],
                    }
    return quests, tasks, rewards, chapter_rows


def classify_map(mapping, quest_index, task_index, reward_index=None):
    if not isinstance(mapping, dict):
        return {"container": value_shape(mapping), "key_matches": {}, "nested_key_matches": {}, "samples": []}
    counts = Counter()
    nested_counts = Counter()
    sample_buckets = {"quest": [], "task": [], "reward": [], "other": []}
    for key, value in mapping.items():
        key = str(key)
        if key in quest_index:
            kind = "quest"
            details = {"quest": quest_index[key]["title"], "chapter": quest_index[key]["chapter"]}
        elif key in task_index:
            kind = "task"
            details = {"task": task_index[key]["task_title"], "quest": task_index[key]["quest_title"], "task_type": task_index[key]["task_type"]}
        elif reward_index is not None and key in reward_index:
            kind = "reward"
            details = {"reward_type": reward_index[key]["reward_type"], "quest": reward_index[key]["quest_title"]}
        else:
            kind = "other"
            details = {"label": "unmatched definition key"}
        counts[kind] += 1
        if isinstance(value, dict):
            for nested_key in value:
                nested_key = str(nested_key)
                if nested_key in quest_index:
                    nested_counts["quest"] += 1
                elif nested_key in task_index:
                    nested_counts["task"] += 1
                elif reward_index is not None and nested_key in reward_index:
                    nested_counts["reward"] += 1
                else:
                    nested_counts["other"] += 1
        if len(sample_buckets[kind]) < 6:
            sample_buckets[kind].append({"kind": kind, **details, "value": value_shape(value)})
    samples = [sample for kind in ("quest", "task", "reward", "other") for sample in sample_buckets[kind]]
    return {
        "container": value_shape(mapping),
        "key_matches": dict(counts),
        "nested_key_matches": dict(nested_counts),
        "samples": samples,
    }

def main():
    load_dotenv()
    host, user, password = os.getenv("SFTP_HOST"), os.getenv("SFTP_USER"), os.getenv("SFTP_PASSWORD")
    port = int(os.getenv("SFTP_PORT", "2022"))
    root = os.getenv("SFTP_ROOT", ".").rstrip("/") or "."
    if not all((host, user, password)):
        raise SystemExit("Missing SFTP_HOST / SFTP_USER / SFTP_PASSWORD in .env")

    transport = paramiko.Transport((host, port))
    try:
        transport.connect(username=user, password=password)
        sftp = paramiko.SFTPClient.from_transport(transport)
        progress_paths, progress_skipped = list_snbt(sftp, root, "world/ftbquests")
        player_paths, player_skipped = list_snbt(sftp, root, "world/ftbteams/player")
        party_paths, party_skipped = list_snbt(sftp, root, "world/ftbteams/party")
        chapter_paths, chapter_skipped = list_snbt(sftp, root, "config/ftbquests/quests/chapters")
        progress, progress_errors = read_many(sftp, progress_paths, filename_uuid=True)
        players, player_errors = read_many(sftp, player_paths)
        parties, party_errors = read_many(sftp, party_paths)
        chapters, chapter_errors = read_many(sftp, chapter_paths)
        player_ids = {valid_uuid(record.get("id")) for record in players}
        party_ids = {valid_uuid(record.get("id")) for record in parties}
        quest_index, task_index, reward_index, chapter_rows = definition_indexes(chapters)

        rows = []
        for item in progress:
            filename_id = item.get("_filename_uuid")
            # Scope is determined only by the opaque filename UUID, never printed.
            normalized_filename_id = valid_uuid(filename_id)
            scope = (
                "ambiguous" if normalized_filename_id in player_ids and normalized_filename_id in party_ids
                else "player" if normalized_filename_id in player_ids
                else "team" if normalized_filename_id in party_ids
                else "unmatched"
            )
            rows.append({
                "scope": scope,
                "completed": classify_map(item.get("completed"), quest_index, task_index),
                "started": classify_map(item.get("started"), quest_index, task_index),
                "task_progress": classify_map(item.get("task_progress"), quest_index, task_index),
                "claimed_rewards": classify_map(item.get("claimed_rewards"), quest_index, task_index, reward_index),
                "completion_count": value_shape(item.get("completion_count")),
                "repeatable": value_shape(item.get("repeatable")),
                "player_data": value_shape(item.get("player_data")),
            })

        report = {
            "warning": "Value shapes and ID matches are evidence only; verify semantics against FTB Quests 2001.4.22 and the in-game quest book.",
            "definitions": {
                "chapters": chapter_rows,
                "quest_count": len(quest_index),
                "task_count": len(task_index),
                "reward_count": len(reward_index),
            },
            "progress_files": rows,
            "read_errors": {
                "progress": progress_errors, "players": player_errors,
                "parties": party_errors, "chapters": chapter_errors,
            },
            "skipped_over_limit": {
                "progress": progress_skipped, "players": player_skipped,
                "parties": party_skipped, "chapters": chapter_skipped,
            },
            "privacy": "No UUIDs, player names, team names or opaque quest/task/reward IDs are printed.",
        }
        print("FTB PROGRESS SEMANTICS INSPECTION (READ-ONLY)")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        sftp.close()
    finally:
        transport.close()


if __name__ == "__main__":
    main()
