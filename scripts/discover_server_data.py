#!/usr/bin/env python3
"""Read-only discovery of Minecraft/TFG world-data paths over SFTP.

Uses the existing .env file. Prints paths, names and file sizes only.
It never prints credentials, file contents, UUIDs, or player cache contents.
"""
from __future__ import annotations

import os
import posixpath
import re
import stat
import sys

import paramiko
from dotenv import load_dotenv

load_dotenv()

UUID_RE = re.compile(
    r"(?i)(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])"
)


def env_required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing {name} in .env")
    return value


def safe_name(name: str) -> str:
    return UUID_RE.sub("<UUID>", name)


def list_dir(sftp: paramiko.SFTPClient, path: str, limit: int = 100) -> list:
    print(f"\n=== {safe_name(path)} ===")
    try:
        entries = sftp.listdir_attr(path)
    except (OSError, IOError) as exc:
        print(f"[not available: {type(exc).__name__}]")
        return []

    entries.sort(key=lambda item: item.filename.lower())
    if not entries:
        print("(empty)")
        return entries

    for item in entries[:limit]:
        is_dir = item.st_mode is not None and stat.S_ISDIR(item.st_mode)
        kind = "DIR " if is_dir else "FILE"
        size = "" if is_dir else f"  {item.st_size} bytes"
        print(f"{kind} {safe_name(item.filename)}{size}")
    if len(entries) > limit:
        print(f"... and {len(entries) - limit} more entries")
    return entries


def walk_target(sftp: paramiko.SFTPClient, start: str, max_depth: int = 3) -> None:
    """List a bounded subtree; never read file contents or follow symlinks."""
    print(f"\n######## TREE: {safe_name(start)} (max depth {max_depth}) ########")
    seen = 0

    def visit(path: str, depth: int) -> None:
        nonlocal seen
        if depth > max_depth or seen >= 250:
            return
        try:
            entries = sftp.listdir_attr(path)
        except (OSError, IOError) as exc:
            print(f"{safe_name(path)} [not available: {type(exc).__name__}]")
            return

        entries.sort(key=lambda item: item.filename.lower())
        if not entries:
            print(f"{safe_name(path)} [empty]")
            return

        for item in entries:
            if seen >= 250:
                print("[stopped at 250 entries]")
                return
            seen += 1
            child_path = posixpath.join(path, item.filename)
            name = safe_name(item.filename)
            if item.st_mode is not None and stat.S_ISDIR(item.st_mode):
                print(f"{'  ' * depth}DIR  {name}/")
                if depth < max_depth:
                    visit(child_path, depth + 1)
            else:
                print(f"{'  ' * depth}FILE {name}  {item.st_size} bytes")

    visit(start, 0)


def main() -> int:
    host = env_required("SFTP_HOST")
    username = env_required("SFTP_USER")
    password = env_required("SFTP_PASSWORD")
    port = int(os.getenv("SFTP_PORT", "2022"))
    root = os.getenv("SFTP_ROOT", ".").strip() or "."

    transport = paramiko.Transport((host, port))
    sftp = None
    try:
        transport.connect(username=username, password=password)
        sftp = paramiko.SFTPClient.from_transport(transport)
        print("SFTP connected. READ-ONLY inventory; no files are changed or downloaded.")
        print(f"Remote root: {safe_name(root)}")

        # Detailed, bounded trees for the actual FTB definitions/progress locations.
        targets = (
            posixpath.join(root, "world", "ftbquests"),
            posixpath.join(root, "world", "ftbteams"),
            posixpath.join(root, "config", "ftbquests", "quests"),
            posixpath.join(root, "world", "advancements"),
        )
        for target in targets:
            walk_target(sftp, target, max_depth=4)

        # FTB-related world data directories, if present.
        list_dir(sftp, posixpath.join(root, "world", "data"), limit=100)

        # Show relevant configuration filenames only.
        for target in (
            posixpath.join(root, "defaultconfigs", "ftbquests"),
            posixpath.join(root, "defaultconfigs", "ftbranks"),
            posixpath.join(root, "world", "serverconfig"),
        ):
            list_dir(sftp, target, limit=100)

        print("\n=== identity cache metadata (contents intentionally not read) ===")
        for filename in ("usercache.json", "usernamecache.json"):
            path = posixpath.join(root, filename)
            try:
                info = sftp.stat(path)
                print(f"FOUND {safe_name(path)} ({info.st_size} bytes)")
            except OSError:
                print(f"NOT FOUND {safe_name(path)}")

        print("\nDiscovery complete. This output contains filenames and sizes only.")
        print("Do not send .env, credentials, or the large server archive.")
        return 0
    finally:
        if sftp is not None:
            sftp.close()
        transport.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
