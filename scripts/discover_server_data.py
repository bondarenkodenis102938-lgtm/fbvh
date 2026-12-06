#!/usr/bin/env python3
"""Read-only discovery of Minecraft/TFG world-data paths over SFTP.

Uses the existing .env file. Prints paths, names and file sizes only;
it never prints credentials or reads file contents.
"""
from __future__ import annotations

import os
import posixpath
import sys

import paramiko
from dotenv import load_dotenv

load_dotenv()


def env_required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing {name} in .env")
    return value


def list_dir(sftp: paramiko.SFTPClient, path: str, limit: int = 100) -> None:
    print(f"\n=== {path} ===")
    try:
        entries = sftp.listdir_attr(path)
    except (OSError, IOError) as exc:
        print(f"[not available] {exc}")
        return

    if not entries:
        print("(empty)")
        return

    entries.sort(key=lambda item: (not paramiko.SFTPAttributes.st_mode.__class__ if False else item.filename.lower()))
    for item in entries[:limit]:
        kind = "DIR " if item.st_mode is not None and (item.st_mode & 0o170000) == 0o040000 else "FILE"
        size = "" if kind == "DIR " else f"  {item.st_size} bytes"
        print(f"{kind} {item.filename}{size}")
    if len(entries) > limit:
        print(f"... and {len(entries) - limit} more entries")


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
        print("SFTP connected. Read-only discovery; no files will be changed.")
        print(f"Remote root: {root}")

        # Main world folders: advancement JSONs and data/ contain the likely sources.
        paths = [
            root,
            posixpath.join(root, "world"),
            posixpath.join(root, "world", "advancements"),
            posixpath.join(root, "world", "data"),
            posixpath.join(root, "world", "serverconfig"),
            posixpath.join(root, "config"),
            posixpath.join(root, "defaultconfigs"),
            posixpath.join(root, "kubejs"),
            posixpath.join(root, "patchouli_books"),
        ]
        for path in paths:
            list_dir(sftp, path, limit=80)

        # Show only quest/team-related names in world/data and config subfolders.
        for parent in (
            posixpath.join(root, "world", "data"),
            posixpath.join(root, "config"),
            posixpath.join(root, "defaultconfigs"),
        ):
            try:
                children = sftp.listdir_attr(parent)
            except OSError:
                continue
            for child in children:
                if child.st_mode is not None and (child.st_mode & 0o170000) == 0o040000:
                    name = child.filename.lower()
                    if any(key in name for key in ("ftb", "quest", "team", "patchouli")):
                        list_dir(sftp, posixpath.join(parent, child.filename), limit=80)

        # Mod filenames only; useful for identifying exact installed FTB versions.
        mods_path = posixpath.join(root, "mods")
        print(f"\n=== matching mod jars in {mods_path} ===")
        try:
            jars = sftp.listdir(mods_path)
            matches = [
                name for name in jars
                if name.lower().endswith(".jar")
                and any(key in name.lower() for key in ("ftb", "quest", "team", "patchouli", "emi"))
            ]
            for name in sorted(matches, key=str.lower):
                print(name)
            if not matches:
                print("(no matching jar names found)")
        except OSError as exc:
            print(f"[not available] {exc}")

        # Player identity cache filenames are useful for UUID/name mapping.
        for filename in ("usercache.json", "usernamecache.json"):
            path = posixpath.join(root, filename)
            try:
                stat = sftp.stat(path)
                print(f"\nFOUND {path} ({stat.st_size} bytes)")
            except OSError:
                print(f"\nNOT FOUND {path}")

        print("\nDiscovery complete. Send me the output (it contains paths/names, not credentials).")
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
