#!/usr/bin/env python3
"""Read-only, privacy-conscious inspection of FTB SNBT/advancement files over SFTP.

Run from the Gaika project root. Reads selected small text files into memory only;
does not write to the server or save/download remote files.
"""
from __future__ import annotations

import json
import os
import re
import sys
import stat
from collections import Counter
from dotenv import load_dotenv
import paramiko

try:
    import nbtlib
except ImportError:
    nbtlib = None

MAX_FILE_BYTES = 100_000
MAX_FILES = 100
MAX_DEPTH = 7
UUID_RE = re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b")
SENSITIVE_KEY_RE = re.compile(r"(uuid|player|owner|name|member|user|team.?id)", re.I)

class Parser:
    """Small SNBT structural parser. Preserves structure, not source formatting."""
    token_re = re.compile(
        r'\s*(?:(?P<punct>[{}\[\],:])|(?P<quoted>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|(?P<bare>[^{}\[\],:\s]+))',
        re.S,
    )
    def __init__(self, source):
        self.tokens = []
        pos = 0
        while pos < len(source):
            m = self.token_re.match(source, pos)
            if not m:
                if source[pos:].strip() == "":
                    break
                raise ValueError(f"Unrecognized SNBT near offset {pos}")
            self.tokens.append(m.group("punct") or m.group("quoted") or m.group("bare"))
            pos = m.end()
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def pop(self):
        t = self.peek()
        if t is None:
            raise ValueError("Unexpected end of SNBT")
        self.i += 1
        return t

    def parse(self):
        return self.value()

    def value(self):
        t = self.peek()
        if t == "{":
            self.pop()
            obj = {}
            while self.peek() != "}":
                if self.peek() is None: raise ValueError("Unclosed compound")
                key = self.pop()
                if key in (",", ":"): raise ValueError("Unexpected delimiter")
                if key[:1] in ('"', "'"):
                    key = key[1:-1]
                if self.pop() != ":": raise ValueError("Expected colon")
                obj[key] = self.value()
                if self.peek() == ",": self.pop()
                elif self.peek() != "}": raise ValueError("Expected comma or }")
            self.pop()
            return obj
        if t == "[":
            self.pop()
            # Typed arrays use [B;...], [I;...], [L;...]
            if self.peek() and re.fullmatch(r"[BILbili];", self.peek()):
                self.pop()
            arr = []
            while self.peek() != "]":
                if self.peek() is None: raise ValueError("Unclosed list")
                arr.append(self.value())
                if self.peek() == ",": self.pop()
                elif self.peek() != "]": raise ValueError("Expected comma or ]")
            self.pop()
            return arr
        t = self.pop()
        if t[:1] in ('"', "'"):
            return t[1:-1]
        return t

def clean_scalar(value, key=""):
    if isinstance(value, (dict, list)):
        return None
    s = str(value)
    if SENSITIVE_KEY_RE.search(key):
        return "<redacted>"
    s = UUID_RE.sub("<UUID>", s)
    if len(s) > 90:
        s = s[:87] + "..."
    return s

def inspect_node(node, path="$", depth=0, key=""):
    rows = []
    if isinstance(node, dict):
        rows.append(f"{path}: compound ({len(node)} keys)")
        if depth >= MAX_DEPTH:
            return rows
        for k, v in list(node.items())[:250]:
            safe_k = UUID_RE.sub("<UUID>", str(k))
            child = f"{path}.{safe_k}"
            if isinstance(v, dict):
                rows.extend(inspect_node(v, child, depth + 1, str(k)))
            elif isinstance(v, list):
                rows.append(f"{child}: list ({len(v)} items)")
                if v and depth < MAX_DEPTH:
                    counts = Counter(type(x).__name__ for x in v)
                    rows.append(f"{child} item types: {dict(counts)}")
                    if isinstance(v[0], dict):
                        rows.extend(inspect_node(v[0], child + "[0]", depth + 1, str(k)))
                    elif not SENSITIVE_KEY_RE.search(str(k)):
                        rows.append(f"{child}[0] sample: {clean_scalar(v[0], str(k))}")
            else:
                sample = clean_scalar(v, str(k))
                rows.append(f"{child}: {sample}")
    elif isinstance(node, list):
        rows.append(f"{path}: list ({len(node)} items)")
    else:
        rows.append(f"{path}: {clean_scalar(node, key)}")
    return rows

def safe_path(path):
    return UUID_RE.sub("<UUID>", path)

def read_remote(sftp, path):
    with sftp.open(path, "rb") as f:
        data = f.read(MAX_FILE_BYTES + 1)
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
                    print(f"UNAVAILABLE {safe_path(remote_dir)}: {exc}")
                    return
                for entry in entries:
                    remote = f"{remote_dir}/{entry.filename}"
                    if entry.st_mode is not None and stat.S_ISDIR(entry.st_mode):
                        visit(remote, depth + 1)
                    elif entry.filename.lower().endswith((".snbt", ".json")):
                        found.append((relative_folder, remote, entry.st_size or 0))
            visit(base, 0)
            return found

        for folder in ("world/ftbquests", "world/ftbteams", "config/ftbquests/quests", "world/advancements"):
            targets.extend(walk(folder))

        targets.sort(key=lambda x: (x[0], x[2], x[1]))
        print("READ-ONLY FTB DATA INSPECTION")
        print("Remote files are read into memory only; no server writes or local downloads.")
        print("UUIDs and identity-related fields are redacted. Scalar samples are limited.")
        for group, path, size in targets[:MAX_FILES]:
            print(f"\n### {group}/{safe_path(path.rsplit('/', 1)[-1])} ({size} bytes)")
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
                    print("JSON root:", type(data).__name__)
                    if isinstance(data, dict):
                        print("Top-level keys:", ", ".join(sorted(data.keys())[:80]) or "(none)")
                        print("Top-level entry count:", len(data))
                    else:
                        print("Entry count:", len(data) if hasattr(data, "__len__") else "n/a")
                except Exception as exc:
                    print("JSON parse error:", type(exc).__name__)
                continue
            try:
                if nbtlib is not None:
                    parsed = nbtlib.parse_nbt(content)
                    print("Parser: nbtlib")
                else:
                    parsed = Parser(content).parse()
                    print("Parser: built-in lightweight parser")
                for line in inspect_node(parsed):
                    print(line)
            except Exception as exc:
                print("SNBT structural parse failed:", type(exc).__name__, str(exc)[:160])
                # Fallback: show key names only, never raw values.
                keys = re.findall(r'(?m)(?:^|[{,\\s])([A-Za-z0-9_.+-]+)\\s*:', content)
                print("Detected keys:", ", ".join(dict.fromkeys(keys[:100])) or "(none)")
        if len(targets) > MAX_FILES:
            print(f"\nNOTE: inspected first {MAX_FILES} of {len(targets)} candidate files.")
        sftp.close()
    finally:
        transport.close()

if __name__ == "__main__":
    main()
