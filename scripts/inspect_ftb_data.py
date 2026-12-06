#!/usr/bin/env python3
"""Read-only, privacy-conscious inspection of FTB SNBT/advancement files over SFTP.

Run from the Gaika project root. Reads selected small text files into memory only;
does not write to the server or save/download remote files.

The report is structural only: scalar values, chat/message history, player names,
UUIDs, and opaque FTB IDs are never printed.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections import Counter

from dotenv import load_dotenv
import paramiko

from ftb_snbt import parse_snbt

MAX_FILE_BYTES = 100_000
MAX_FILES = 100
MAX_DEPTH = 7
UUID_RE = re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b")
OPAQUE_ID_RE = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{16,32}(?![0-9a-f])")
SENSITIVE_KEY_RE = re.compile(
    r"(uuid|player|owner|name|member|user|team.?id|message|history|"
    r"chat|text|content|display|from|sender|recipient)",
    re.I,
)


def safe_identifier(value):
    """Hide UUIDs and opaque FTB IDs wherever they occur in paths or keys."""
    value = UUID_RE.sub("<UUID>", str(value))
    return OPAQUE_ID_RE.sub("<ID>", value)


def safe_path(path):
    return safe_identifier(path)


def inspect_node(node, path="$", depth=0, key=""):
    """Emit structure and types only; never emit scalar values."""
    rows = []
    if isinstance(node, dict):
        rows.append(f"{path}: compound ({len(node)} keys)")
        if depth >= MAX_DEPTH:
            return rows
        for raw_key, value in list(node.items())[:250]:
            original_key = str(raw_key)
            display_key = safe_identifier(original_key)
            child = f"{path}.{display_key}"

            # Do not inspect potentially private message or identity subtrees.
            if SENSITIVE_KEY_RE.search(original_key):
                kind = "compound" if isinstance(value, dict) else "list" if isinstance(value, list) else type(value).__name__
                count = f" ({len(value)} entries)" if isinstance(value, (dict, list)) else ""
                rows.append(f"{child}: <redacted {kind}{count}>")
                continue

            if isinstance(value, dict):
                rows.extend(inspect_node(value, child, depth + 1, original_key))
            elif isinstance(value, list):
                rows.append(f"{child}: list ({len(value)} items)")
                if value and depth < MAX_DEPTH:
                    counts = Counter(type(item).__name__ for item in value)
                    rows.append(f"{child} item types: {dict(counts)}")
                    if isinstance(value[0], dict):
                        rows.extend(inspect_node(value[0], child + "[0]", depth + 1, original_key))
                    else:
                        rows.append(f"{child}[0]: {type(value[0]).__name__} (value hidden)")
            else:
                rows.append(f"{child}: {type(value).__name__} (value hidden)")
    elif isinstance(node, list):
        rows.append(f"{path}: list ({len(node)} items)")
    else:
        rows.append(f"{path}: {type(node).__name__} (value hidden)")
    return rows


def read_remote(sftp, path):
    with sftp.open(path, "rb") as remote_file:
        data = remote_file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        return None, f"skipped: exceeds {MAX_FILE_BYTES} bytes"
    return data.decode("utf-8", "replace"), None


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
        targets = []

        def walk(relative_folder, max_depth=5):
            base = f"{root}/{relative_folder}"
            found = []

            def visit(remote_dir, depth):
                if depth > max_depth:
                    return
                try:
                    entries = sftp.listdir_attr(remote_dir)
                except IOError as exc:
                    print(f"UNAVAILABLE {safe_path(remote_dir)}: {type(exc).__name__}")
                    return
                for entry in entries:
                    remote = f"{remote_dir}/{entry.filename}"
                    if entry.st_mode is not None and stat.S_ISDIR(entry.st_mode):
                        visit(remote, depth + 1)
                    elif entry.filename.lower().endswith((".snbt", ".json")):
                        found.append((relative_folder, remote, entry.st_size or 0))

            visit(base, 0)
            return found

        for folder in (
            "world/ftbquests",
            "world/ftbteams",
            "config/ftbquests/quests",
            "world/advancements",
        ):
            targets.extend(walk(folder))

        targets.sort(key=lambda item: (item[0], item[2], item[1]))
        print("READ-ONLY FTB DATA INSPECTION")
        print("Remote files are read into memory only; no server writes or local downloads.")
        print("PRIVACY MODE: scalar values, chat history, player identities, UUIDs, and opaque IDs are hidden.")

        for group, path, size in targets[:MAX_FILES]:
            filename = safe_path(path.rsplit("/", 1)[-1])
            print(f"\n### {group}/{filename} ({size} bytes)")
            if size > MAX_FILE_BYTES:
                print(f"SKIPPED: larger than {MAX_FILE_BYTES} bytes")
                continue
            content, error = read_remote(sftp, path)
            if error:
                print(error)
                continue
            if path.lower().endswith(".json"):
                try:
                    data = json.loads(content)
                    print("JSON root type:", type(data).__name__)
                    if isinstance(data, dict):
                        print("Top-level key count:", len(data))
                    elif isinstance(data, list):
                        print("Top-level entry count:", len(data))
                except Exception as exc:
                    print("JSON parse error:", type(exc).__name__)
                continue
            try:
                parsed = parse_snbt(content)
                print("Parser: FTB-compatible SNBT parser")
                for line in inspect_node(parsed):
                    print(line)
            except Exception as exc:
                print("SNBT structural parse failed:", type(exc).__name__)
                # Fallback exposes key names only, after identifier sanitization.
                keys = re.findall(r'(?m)(?:^|[{,\s])([A-Za-z0-9_.+-]+)\s*:', content)
                safe_keys = [safe_identifier(key) for key in dict.fromkeys(keys[:100])]
                print("Detected key names:", ", ".join(safe_keys) or "(none)")

        if len(targets) > MAX_FILES:
            print(f"\nNOTE: inspected first {MAX_FILES} of {len(targets)} candidate files.")
        sftp.close()
    finally:
        transport.close()


if __name__ == "__main__":
    main()
