#!/usr/bin/env python3
"""Read-only, privacy-safe cross-reference analysis of live FTB save data.

Reads bounded SNBT files over SFTP into memory. It never writes to the server,
downloads files to disk, or prints UUIDs, player names, or opaque quest IDs.
"""
from __future__ import annotations

import json
import os
import posixpath
import stat

import paramiko
from dotenv import load_dotenv

from ftb_snbt import parse_snbt
from ftb_mapping import analyze_progress, collect_definition_ids

MAX_FILE_BYTES = 100_000
MAX_FILES_PER_GROUP = 100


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
    files = []
    skipped = 0
    for entry in entries:
        if not entry.filename.lower().endswith(".snbt"):
            continue
        if entry.st_mode is not None and not stat.S_ISREG(entry.st_mode):
            continue
        if (entry.st_size or 0) > MAX_FILE_BYTES:
            skipped += 1
            continue
        files.append(posixpath.join(folder, entry.filename))
    files.sort()
    if len(files) > MAX_FILES_PER_GROUP:
        skipped += len(files) - MAX_FILES_PER_GROUP
        files = files[:MAX_FILES_PER_GROUP]
    return files, skipped


def read_group(sftp, paths, include_source_uuid=False):
    values = []
    errors = 0
    for path in paths:
        try:
            value = read_snbt(sftp, path)
            if include_source_uuid:
                value["_source_filename_uuid"] = posixpath.basename(path)[:-5]
            values.append(value)
        except Exception:
            # Never include paths or raw parser/server errors in the report.
            errors += 1
    return values, errors


def main():
    load_dotenv()
    host = os.getenv("SFTP_HOST")
    user = os.getenv("SFTP_USER")
    password = os.getenv("SFTP_PASSWORD")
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
        chapter_paths, chapter_skipped = list_snbt(
            sftp, root, "config/ftbquests/quests/chapters"
        )

        progress, progress_errors = read_group(sftp, progress_paths, include_source_uuid=True)
        players, player_errors = read_group(sftp, player_paths)
        parties, party_errors = read_group(sftp, party_paths)
        chapters, chapter_errors = read_group(sftp, chapter_paths)

        definitions = collect_definition_ids(chapters)
        report = analyze_progress(progress, players, parties, definitions)
        report["input_files"] = {
            "progress_candidates": len(progress_paths),
            "player_team_records": len(player_paths),
            "party_records": len(party_paths),
            "chapter_files": len(chapter_paths),
        }
        report["parse_errors"] = {
            "progress": progress_errors,
            "player_records": player_errors,
            "party_records": party_errors,
            "chapters": chapter_errors,
        }
        report["skipped_over_limit"] = {
            "progress": progress_skipped,
            "player_records": player_skipped,
            "party_records": party_skipped,
            "chapters": chapter_skipped,
        }
        report["privacy"] = (
            "Identifiers are compared in memory and never included in this report."
        )
        print("FTB CROSS-REFERENCE REPORT (READ-ONLY)")
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        sftp.close()
    finally:
        transport.close()


if __name__ == "__main__":
    main()
