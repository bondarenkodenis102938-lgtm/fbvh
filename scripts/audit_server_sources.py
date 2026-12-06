#!/usr/bin/env python3
"""Read-only inventory of useful Minecraft server files over SFTP.

Lists remote paths and metadata only. Never downloads file contents and never
writes, renames, or deletes anything on the server.
"""
from __future__ import annotations

import os
import posixpath
import stat
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import paramiko
from dotenv import load_dotenv

MAX_DEPTH = 8
MAX_FILES = 5000
MAX_DIRECTORIES = 2000
MAX_ENTRIES_PER_DIRECTORY = 3000

# Large/generated data that is not useful for a source inventory.
SKIP_DIR_NAMES = {
    ".git", ".venv", "venv", "__pycache__", "logs", "crash-reports",
    "backups", "backup", "region", "entities", "poi", "cache",
    "sounds", "textures", "models", "shaders", "font", "particles",
}
SKIP_FILE_NAMES = {".env", ".env.local", ".env.production"}

# Lower number = inspect earlier. This prevents resource-pack assets from
# consuming the file limit before gameplay data is inventoried.
PRIORITY_DIRS = {
    "world": 0, "config": 1, "defaultconfigs": 2, "mods": 3,
    "kubejs": 4, "datapacks": 5, "scripts": 6, "crafttweaker": 7,
    "ftbquests": 0, "ftbteams": 0, "resourcepacks": 20, "tacz": 15,
}

CATEGORY_RULES = (
    ("FTB Quests", ("ftbquests",)),
    ("FTB Teams / игроки", ("ftbteams",)),
    ("Рецепты / datapacks", ("/datapacks/", "/kubejs/data/", "/kubejs/server_scripts/", "/kubejs/startup_scripts/", "/crafttweaker/", "/scripts/")),
    ("Моды и библиотеки", ("/mods/",)),
    ("Конфигурация", ("/config/", "/defaultconfigs/")),
    ("Ресурспаки и переводы", ("resourcepacks", "/assets/", "/lang/")),
    ("Достижения и статистика", ("/advancements/", "/stats/")),
    ("Мир / измерения (только метаданные)", ("/world/", "/dimensions/")),
)


def classify(path: str) -> str:
    lower = path.lower().replace("\\", "/")
    for label, needles in CATEGORY_RULES:
        if any(needle in lower for needle in needles):
            return label
    suffix = Path(lower).suffix or "(без расширения)"
    return "Прочее " + suffix


def fmt_time(timestamp) -> str:
    if not timestamp:
        return "—"
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def md_escape(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def dir_priority(path: str) -> tuple[int, str]:
    name = posixpath.basename(path).lower()
    return PRIORITY_DIRS.get(name, 10), path.lower()


def audit(sftp, root: str):
    files = []
    directories = []
    errors = []
    visited_dirs = 0
    truncated = False
    stack = [(root or ".", 0)]

    while stack:
        folder, depth = stack.pop()
        if visited_dirs >= MAX_DIRECTORIES or len(files) >= MAX_FILES:
            truncated = True
            break
        visited_dirs += 1
        try:
            entries = sftp.listdir_attr(folder)
        except Exception as exc:
            errors.append((folder, type(exc).__name__))
            continue

        if len(entries) > MAX_ENTRIES_PER_DIRECTORY:
            entries = entries[:MAX_ENTRIES_PER_DIRECTORY]
            truncated = True

        child_dirs = []
        for entry in entries:
            name = entry.filename
            if name in {".", ".."} or name in SKIP_FILE_NAMES:
                continue
            remote_path = posixpath.join(folder, name)
            mode = entry.st_mode or 0

            if stat.S_ISLNK(mode):
                continue
            if stat.S_ISDIR(mode):
                directories.append(remote_path)
                if name.lower() not in SKIP_DIR_NAMES and depth < MAX_DEPTH:
                    child_dirs.append((remote_path, depth + 1))
                elif depth >= MAX_DEPTH:
                    truncated = True
                continue
            if stat.S_ISREG(mode) or mode == 0:
                files.append({
                    "path": remote_path,
                    "size": int(entry.st_size or 0),
                    "mtime": int(entry.st_mtime or 0),
                    "category": classify(remote_path),
                })
                if len(files) >= MAX_FILES:
                    truncated = True
                    break

        # Stack is LIFO: append low-priority directories first so important
        # game-data folders are popped and inspected first.
        stack.extend(sorted(child_dirs, key=lambda item: dir_priority(item[0]), reverse=True))

    return files, directories, errors, visited_dirs, truncated


def write_report(files, directories, errors, visited_dirs, truncated, root):
    report_dir = Path("reports")
    report_dir.mkdir(parents=True, exist_ok=True)
    output = report_dir / "server_sources_audit.md"

    category_counts = Counter(item["category"] for item in files)
    extension_counts = Counter(
        Path(item["path"]).suffix.lower() or "(без расширения)" for item in files
    )
    lines = [
        "# Аудит источников Minecraft-сервера", "",
        f"- Дата аудита: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- SFTP root: `{root}`",
        "- Режим: только список путей и метаданных; содержимое файлов не скачивалось.",
        "- Серверные файлы не изменялись.",
        f"- Просмотрено каталогов: {visited_dirs}",
        f"- Найдено файлов: {len(files)}",
        f"- Найдено каталогов: {len(directories)}",
        f"- Ошибок доступа к каталогам: {len(errors)}",
        f"- Достигнут лимит обхода: {'ДА — аудит может быть неполным' if truncated else 'нет'}",
        "", "## Сводка по категориям", "",
        "| Категория | Файлов |", "|---|---:|",
    ]
    for category, count in sorted(category_counts.items()):
        lines.append(f"| {md_escape(category)} | {count} |")

    lines += ["", "## Типы файлов", "", "| Расширение | Файлов |", "|---|---:|"]
    for ext, count in extension_counts.most_common():
        lines.append(f"| {md_escape(ext)} | {count} |")

    lines += [
        "", "## Найденные файлы", "",
        "| Категория | Путь | Размер, байт | Изменён (UTC) |",
        "|---|---|---:|---|",
    ]
    for item in sorted(files, key=lambda x: (x["category"], x["path"].lower())):
        lines.append(
            f"| {md_escape(item['category'])} | `{md_escape(item['path'])}` | "
            f"{item['size']} | {fmt_time(item['mtime'])} |"
        )

    lines += ["", "## Обнаруженные каталоги", ""]
    for folder in sorted(directories, key=str.lower):
        lines.append(f"- `{md_escape(folder)}`")

    lines += ["", "## Каталоги, к которым нет доступа", ""]
    if errors:
        for folder, error in errors:
            lines.append(f"- `{md_escape(folder)}` — {md_escape(error)}")
    else:
        lines.append("- Ошибок доступа не обнаружено.")

    lines += [
        "", "## Ограничения и безопасность", "",
        "- Скрипт не читает содержимое удалённых файлов.",
        "- Скрипт не скачивает JAR, мир, чанки, playerdata или логи.",
        "- Каталоги с большими данными мира (region/entities/poi), логи, резервные копии, звуки, текстуры и модели пропускаются.",
        "- Символические ссылки не обходятся.",
        "- Если указан лимит обхода, аудит может быть неполным.",
        "- Наличие файла ещё не означает, что его формат уже разобран или что данные доступны для импорта.",
        "",
    ]
    output.write_text("\n".join(lines), encoding="utf-8")
    return output


def main():
    load_dotenv()
    host = os.getenv("SFTP_HOST")
    user = os.getenv("SFTP_USER")
    password = os.getenv("SFTP_PASSWORD")
    if not all((host, user, password)):
        raise SystemExit("Не найдены SFTP_HOST / SFTP_USER / SFTP_PASSWORD в .env")

    port = int(os.getenv("SFTP_PORT", "2022"))
    root = os.getenv("SFTP_ROOT", ".").rstrip("/") or "."
    transport = paramiko.Transport((host, port))
    sftp = None
    try:
        transport.connect(username=user, password=password)
        sftp = paramiko.SFTPClient.from_transport(transport)
        files, directories, errors, visited_dirs, truncated = audit(sftp, root)
    finally:
        if sftp is not None:
            sftp.close()
        transport.close()

    output = write_report(files, directories, errors, visited_dirs, truncated, root)
    print("SFTP audit completed (read-only)")
    print("Files:", len(files))
    print("Directories:", len(directories))
    print("Directory access errors:", len(errors))
    print("Traversal capped:", "YES" if truncated else "NO")
    print("Local report:", output.as_posix())


if __name__ == "__main__":
    main()
