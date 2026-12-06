"""Читаемый слой над сырыми данными FTB Quests для Гайки.

Сырые таблицы (quest_definitions, quest_tasks, progress_observations) не трогаем.
Поверх них строим:
  qx_lang    - переводы {quests.xxx} -> текст (если collector смог найти lang-файл)
  qx_quest   - квест с готовым названием, главой, этапом (tier), предметами
  qx_item    - предметы из задач/наград, по одному на строку (для поиска)
  qx_dep     - зависимости квестов
  v_quest_done - вид: кто и когда реально закрыл квест (по FTB: completed -> время в мс)

Все функции отдают ТОЛЬКО человекочитаемые названия, без голых ID там, где название есть.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import posixpath
import re
from typing import Any

from world_db import connect, resolve_player

# имя файла главы (без .snbt) -> (порядок этапа, код этапа, название). None = побочная глава.
CHAPTERS = {
    "questsstoneage":  (1, "STONE", "Каменный век"),
    "questsmetallurgy": (2, "METAL", "Металлургия (TFC)"),
    "questssteam_age": (3, "STEAM", "Паровой век"),
    "lv__low_voltage": (4, "LV", "LV Low Voltage"),
    "mv__medium_voltage": (5, "MV", "MV Medium Voltage"),
    "hv__high_voltage": (6, "HV", "HV High Voltage"),
    "ev__extreme_voltage": (7, "EV", "EV Extreme Voltage"),
    "iv__insane_voltage": (8, "IV", "IV Insane Voltage"),
    "applied_energistics_2": (None, None, "Applied Energistics 2"),
    "cc": (None, None, "Компьютеры (CC)"),
    "chemical_elements": (None, None, "Химические элементы"),
    "gregtech_energy": (None, None, "Энергетика GregTech"),
    "ore_processing": (None, None, "Переработка руды"),
    "progression": (None, None, "Развитие"),
    "queststfg": (None, None, "TFG"),
    "tips__combat": (None, None, "Советы: бой"),
    "tips__tools": (None, None, "Советы: инструменты"),
}
STAGE_MIN_PERCENT = 10  # этап игрока = высший tier, где закрыто хотя бы столько % квестов

SCHEMA = """
CREATE TABLE IF NOT EXISTS qx_lang (key TEXT PRIMARY KEY, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS qx_quest (
    quest_id TEXT PRIMARY KEY, chapter_id TEXT, chapter_file TEXT, chapter_name TEXT,
    chapter_order INTEGER, tier_order INTEGER, tier TEXT,
    title TEXT, title_source TEXT, description TEXT, items_text TEXT, task_count INTEGER
);
CREATE TABLE IF NOT EXISTS qx_item (quest_id TEXT, role TEXT, item_id TEXT, count INTEGER);
CREATE INDEX IF NOT EXISTS qx_item_q ON qx_item(quest_id);
CREATE TABLE IF NOT EXISTS qx_dep (quest_id TEXT, dep_id TEXT);
CREATE INDEX IF NOT EXISTS qx_dep_q ON qx_dep(quest_id);
CREATE INDEX IF NOT EXISTS qx_dep_d ON qx_dep(dep_id);
CREATE VIEW IF NOT EXISTS v_quest_done AS
    SELECT scope_type, scope_id, object_id AS quest_id, CAST(value_json AS INTEGER) AS done_ms
    FROM progress_observations WHERE state_kind='completed' AND object_type='quest';
"""

_KEY_RE = re.compile(r"^\{([^{}]+)\}$")
_COLOR_RE = re.compile(r"&[0-9a-fk-orA-FK-OR]")
_FILTER_ITEM_RE = re.compile(r"item\(([a-z0-9_.\-]+:[a-z0-9_/.\-]+)\)")


# ---------------------------------------------------------------- lang

def clean_text(text: str) -> str:
    return _COLOR_RE.sub("", str(text)).replace("\\n", " ").strip()


def sync_lang(sftp, root: str, db) -> int:
    """Достаёт ключи quests.* из lang-файлов сервера. Вызывается из collector.run_sync.

    Ищет kubejs/assets/<namespace>/lang/en_us.json. Нужный путь можно задать явно
    через QUEST_LANG_PATHS в .env (через запятую, относительно SFTP_ROOT).
    """
    import os
    db.executescript(SCHEMA)
    paths = [p.strip() for p in os.getenv("QUEST_LANG_PATHS", "").split(",") if p.strip()]
    if not paths:
        base = posixpath.join(root, "kubejs/assets")
        try:
            namespaces = [e.filename for e in sftp.listdir_attr(base)]
        except IOError:
            namespaces = []
        paths = [posixpath.join("kubejs/assets", ns, "lang/en_us.json") for ns in namespaces]
    found = {}
    stamps = []
    for rel in paths:
        full = posixpath.join(root, rel)
        try:
            attr = sftp.stat(full)
            with sftp.open(full, "rb") as remote:
                raw = remote.read(8_000_000)
            data = json.loads(raw.decode("utf-8", "replace"))
        except (IOError, ValueError):
            continue
        stamps.append((rel, "%s:%s" % (attr.st_size, int(attr.st_mtime or 0))))
        if isinstance(data, dict):
            for key, text in data.items():
                if isinstance(key, str) and key.startswith("quests.") and isinstance(text, (str, list)):
                    found[key] = text if isinstance(text, str) else "\n".join(map(str, text))
    signature = ";".join("%s=%s" % s for s in stamps)
    row = db.execute("SELECT content_hash FROM sync_state WHERE source_key='qx_lang'").fetchone()
    if found and not (row and row["content_hash"] == signature):
        with db:
            db.execute("DELETE FROM qx_lang")
            db.executemany("INSERT INTO qx_lang(key,text) VALUES(?,?)", found.items())
            db.execute(
                "INSERT INTO sync_state(source_key,source_path,content_hash,size_bytes,mtime,synced_at,parser_version) "
                "VALUES('qx_lang','kubejs lang',?,0,0,strftime('%s','now'),'qx-1') "
                "ON CONFLICT(source_key) DO UPDATE SET content_hash=excluded.content_hash,synced_at=excluded.synced_at",
                (signature,))
    total = db.execute("SELECT COUNT(*) FROM qx_lang").fetchone()[0]
    print("LANG keys in database:", total, flush=True)
    return total


# ---------------------------------------------------------------- построение индекса

def _pretty_item(item_id: str) -> str:
    name = item_id.split(":", 1)[-1].replace("/", " ").replace("_", " ")
    return name.strip().title()


def _slug_title(key: str) -> str:
    parts = key.split(".")
    if parts and parts[0] == "quests":
        parts = parts[1:]
    if parts and parts[-1] in ("title", "subtitle", "desc", "task", "chapter_title"):
        parts = parts[:-1]
    return " / ".join(p.replace("_", " ") for p in parts) or key


def _resolve(text: str, lang: dict) -> tuple[str | None, str]:
    """-> (текст или None, ключ). Обычный текст возвращается как есть."""
    text = str(text or "").strip()
    m = _KEY_RE.match(text)
    if not m:
        return (clean_text(text) or None), ""
    key = m.group(1)
    return (clean_text(lang[key]) if key in lang else None), key


def _items_of(entry: Any) -> list[tuple[str, int]]:
    """Предметы из задачи/награды: строка, словарь с id, или FTB smart_filter."""
    out: list[tuple[str, int]] = []
    item = entry.get("item") if isinstance(entry, dict) else None
    if isinstance(item, str):
        out.append((item, int(entry.get("count", 1) or 1)))
    elif isinstance(item, dict):
        count = int(item.get("Count", item.get("count", 1)) or 1)
        flt = ((item.get("tag") or {}).get("ftbfiltersystem:filter")) if isinstance(item.get("tag"), dict) else None
        if isinstance(flt, str):
            out.extend((i, count) for i in _FILTER_ITEM_RE.findall(flt))
        elif isinstance(item.get("id"), str):
            out.append((item["id"], count))
    return out


def _task_extra(task: dict) -> str:
    for k in ("dimension", "biome", "entity", "structure", "stage", "observe"):
        if isinstance(task.get(k), str):
            return "%s:%s" % (k, task[k])
    return ""


def _signature(db) -> str:
    h = hashlib.sha256()
    for r in db.execute("SELECT content_hash FROM sync_state WHERE source_path LIKE '%ftbquests/quests/chapters/%' ORDER BY 1"):
        h.update(str(r[0]).encode())
    # Количество ключей недостаточно: перевод может измениться без изменения числа строк.
    # Включаем в подпись сами ключи и тексты, чтобы индекс пересобирался при любом изменении.
    for row in db.execute("SELECT key,text FROM qx_lang ORDER BY key"):
        h.update(str(row["key"]).encode("utf-8"))
        h.update(b"\0")
        h.update(str(row["text"]).encode("utf-8"))
        h.update(b"\0")
    h.update(b"v2")
    return h.hexdigest()


def rebuild_index(db) -> dict:
    db.executescript(SCHEMA)
    lang = {r["key"]: r["text"] for r in db.execute("SELECT key,text FROM qx_lang")}
    chapters = db.execute("SELECT chapter_id,filename,title FROM quest_chapters ORDER BY rowid").fetchall()
    stats = {"quests": 0}
    with db:
        for t in ("qx_quest", "qx_item", "qx_dep"):
            db.execute("DELETE FROM %s" % t)
        for order, ch in enumerate(chapters):
            stem = ch["filename"].rsplit(".", 1)[0]
            tier_order, tier, fallback_name = CHAPTERS.get(stem, (None, None, stem))
            ch_title, _ = _resolve(ch["title"], lang)
            chapter_name = ch_title or fallback_name
            for q in db.execute("SELECT * FROM quest_definitions WHERE chapter_id=?", (ch["chapter_id"],)).fetchall():
                qid = q["quest_id"]
                items: list[tuple[str, str, int]] = []
                extras: list[str] = []
                tasks = db.execute("SELECT raw_json FROM quest_tasks WHERE quest_id=? ORDER BY rowid", (qid,)).fetchall()
                for row in tasks:
                    task = json.loads(row["raw_json"] or "{}")
                    items += [("task", i, c) for i, c in _items_of(task)]
                    if extra := _task_extra(task):
                        extras.append(extra)
                for row in db.execute("SELECT raw_json FROM quest_rewards WHERE quest_id=? ORDER BY rowid", (qid,)):
                    items += [("reward", i, c) for i, c in _items_of(json.loads(row["raw_json"] or "{}"))]
                title, key = _resolve(q["title"], lang)
                if title and key:
                    source = "lang"
                elif title:
                    source = "plain"
                elif key:
                    title, source = _slug_title(key), "key"
                else:
                    task_items = [i for r, i, _ in items if r == "task"]
                    if task_items:
                        title, source = _pretty_item(task_items[0]), "item"
                    elif extras:
                        title, source = extras[0], "item"
                    else:
                        title, source = "(без названия)", "none"
                stats[source] = stats.get(source, 0) + 1
                lines = []
                for d in json.loads(q["description_json"] or "[]"):
                    text, k = _resolve(d, lang)
                    if text:
                        lines.append(text)
                db.execute(
                    "INSERT INTO qx_quest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (qid, ch["chapter_id"], stem, chapter_name, order, tier_order, tier, title, source,
                     " ".join(lines)[:700],
                     " ".join(sorted({i for _, i, _ in items})) + " " + " ".join(extras), len(tasks)),
                )
                db.executemany("INSERT INTO qx_item VALUES(?,?,?,?)", [(qid, r, i, c) for r, i, c in items])
                for dep in json.loads(q["dependencies_json"] or "[]"):
                    dep_id = dep if isinstance(dep, str) else (dep or {}).get("id")
                    if dep_id:
                        db.execute("INSERT INTO qx_dep VALUES(?,?)", (qid, str(dep_id)))
                stats["quests"] += 1
        db.execute("INSERT INTO schema_meta(key,value) VALUES('qx_signature',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_signature(db),))
    return stats


def ensure_index(db) -> None:
    """Дёшево проверяет, не устарел ли индекс (сменились главы или переводы), и пересобирает."""
    db.executescript(SCHEMA)
    row = db.execute("SELECT value FROM schema_meta WHERE key='qx_signature'").fetchone()
    have = db.execute("SELECT COUNT(*) FROM qx_quest").fetchone()[0]
    if not have or row is None or row["value"] != _signature(db):
        rebuild_index(db)


# ---------------------------------------------------------------- прогресс

def _scopes(db, player) -> tuple[dict | None, list[tuple[str, str]]]:
    p = resolve_player(player, db)
    if not p:
        return None, []
    scopes = [("player", p["uuid"])]
    for r in db.execute("SELECT team_id FROM team_memberships WHERE player_uuid=? AND active=1", (p["uuid"],)):
        scopes.append(("team", r["team_id"]))
    return dict(p), scopes


def _done_map(db, scopes) -> dict[str, int]:
    """quest_id -> время закрытия (мс). Личный и командный прогресс объединены."""
    done: dict[str, int] = {}
    for st, sid in scopes:
        for r in db.execute(
            """SELECT d.quest_id,d.done_ms FROM v_quest_done d
               JOIN qx_quest q ON q.quest_id=d.quest_id
               WHERE d.scope_type=? AND d.scope_id=?""", (st, sid)
        ):
            done[r["quest_id"]] = max(done.get(r["quest_id"], 0), r["done_ms"] or 0)
    return done


def _progress_maps(db, player) -> tuple[dict | None, dict[str, int], dict[str, int], dict[str, int]]:
    """Раздельные карты прогресса: личная, командная и объединённая."""
    p = resolve_player(player, db)
    if not p:
        return None, {}, {}, {}
    personal = _done_map(db, [("player", p["uuid"])])
    team_scopes = [("team", r["team_id"]) for r in db.execute(
        "SELECT team_id FROM team_memberships WHERE player_uuid=? AND active=1", (p["uuid"],))]
    team = _done_map(db, team_scopes)
    combined = dict(personal)
    for qid, stamp in team.items():
        combined[qid] = max(combined.get(qid, 0), stamp)
    return dict(p), personal, team, combined


def _select_progress(personal, team, combined, scope):
    scope = str(scope or "combined").lower()
    if scope in ("personal", "player"):
        return personal, "personal"
    if scope == "team":
        return team, "team"
    return combined, "combined"


def _iso(ms: int | None) -> str | None:
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M") if ms else None


def _short(r) -> dict:
    return {"quest_id": r["quest_id"], "title": r["title"], "chapter": r["chapter_name"],
            "tier": r["tier"], "url": "quest://" + r["quest_id"]}


# ---------------------------------------------------------------- инструменты

def get_player_stage(player: str, scope: str = "combined") -> dict:
    with connect() as db:
        ensure_index(db)
        p, personal, team, combined = _progress_maps(db, player)
        if not p:
            return {"found": False, "player": str(player)[:64]}
        done, scope_name = _select_progress(personal, team, combined, scope)
        rows = db.execute("SELECT quest_id,chapter_file,chapter_name,chapter_order,tier_order,tier,title FROM qx_quest").fetchall()
        by_ch: dict[str, dict] = {}
        for r in rows:
            c = by_ch.setdefault(r["chapter_file"], {"chapter": r["chapter_name"], "tier": r["tier"],
                                                      "tier_order": r["tier_order"], "done": 0, "total": 0})
            c["total"] += 1
            c["done"] += r["quest_id"] in done
        chapters = sorted(by_ch.values(), key=lambda c: (c["tier_order"] is None, c["tier_order"] or 0, c["chapter"]))
        for c in chapters:
            c["percent"] = round(100 * c["done"] / c["total"]) if c["total"] else 0
        tiered = [c for c in chapters if c["tier_order"]]
        reached = [c for c in tiered if c["percent"] >= STAGE_MIN_PERCENT and c["done"] >= 3]
        stage = reached[-1] if reached else (tiered[0] if tiered else None)
        recent = sorted(((qid, ms) for qid, ms in done.items()), key=lambda x: -x[1])[:8]
        titles = {r["quest_id"]: r for r in rows}
        recent_out = [{"title": titles[q]["title"], "chapter": titles[q]["chapter_name"], "closed_at": _iso(ms)}
                      for q, ms in recent if q in titles]
        total = len(rows)
        text = "%s: этап %s, закрыто квестов %d из %d" % (
            p["last_known_name"], stage["tier"] if stage else "?", len(done), total)
        return {
            "found": True, "player": p["last_known_name"],
            "stage": stage["tier"] if stage else None,
            "stage_rule": "высший этап, где закрыто >= %d%% квестов главы" % STAGE_MIN_PERCENT,
            "quests_completed": len(done), "quests_total": total,
            "last_quest_closed_at": _iso(recent[0][1]) if recent else None,
            "by_chapter": [{k: c[k] for k in ("chapter", "tier", "done", "total", "percent")} for c in chapters],
            "recent_completed": recent_out,
            "summary": text,
            "progress_scope": scope_name,
            "progress_breakdown": {
                "personal_completed": len(personal), "team_completed": len(team),
                "combined_completed": len(combined),
            },
            "note": "Личный и командный прогресс доступны раздельно; combined объединяет оба источника. Закрыто = квест выполнен целиком.",
        }


def get_recent_quests(player: str, limit: int = 15, scope: str = "combined") -> dict:
    limit = max(1, min(int(limit), 40))
    with connect() as db:
        ensure_index(db)
        p, personal, team, combined = _progress_maps(db, player)
        if not p:
            return {"found": False}
        done, scope_name = _select_progress(personal, team, combined, scope)
        out = []
        for qid, ms in sorted(done.items(), key=lambda x: -x[1])[:limit]:
            r = db.execute("SELECT * FROM qx_quest WHERE quest_id=?", (qid,)).fetchone()
            if r:
                out.append({**_short(r), "closed_at": _iso(ms)})
        return {"found": True, "player": p["last_known_name"], "progress_scope": scope_name, "completed": out}


def get_next_quests(player: str, chapter: str = "", limit: int = 10, scope: str = "combined") -> dict:
    """Квесты, которые ещё не закрыты, а все их зависимости уже закрыты."""
    limit = max(1, min(int(limit), 30))
    with connect() as db:
        ensure_index(db)
        p, personal, team, combined = _progress_maps(db, player)
        if not p:
            return {"found": False}
        done, scope_name = _select_progress(personal, team, combined, scope)
        stage = get_player_stage(player, scope_name).get("stage")
        stage_order = next((r["tier_order"] for r in db.execute(
            "SELECT DISTINCT tier,tier_order FROM qx_quest WHERE tier=?", (stage,))), None)
        available = []
        unresolved_dependencies = set()
        for q in db.execute("SELECT * FROM qx_quest ORDER BY chapter_order").fetchall():
            if q["quest_id"] in done:
                continue
            deps = [r["dep_id"] for r in db.execute("SELECT dep_id FROM qx_dep WHERE quest_id=?", (q["quest_id"],))]
            known_deps = set()
            for dep_id in deps:
                if db.execute("SELECT 1 FROM qx_quest WHERE quest_id=?", (dep_id,)).fetchone():
                    known_deps.add(dep_id)
                else:
                    unresolved_dependencies.add(dep_id)
            if all(d in done for d in known_deps) and len(known_deps) == len(deps):
                available.append(q)
        needle = chapter.strip().lower()
        if needle:
            available = [q for q in available if needle in (q["chapter_name"] + " " + (q["tier"] or "") +
                                                            " " + q["chapter_file"]).lower()]
        counts: dict[str, int] = {}
        for q in available:
            counts[q["chapter_name"]] = counts.get(q["chapter_name"], 0) + 1

        def rank(q):
            if q["tier_order"] is None or stage_order is None:
                return (1, 0, q["chapter_order"])
            return (0, abs(q["tier_order"] - stage_order), q["chapter_order"])
        available.sort(key=rank)
        result = []
        for q in available[:limit]:
            key_items = [r["item_id"] for r in db.execute(
                "SELECT DISTINCT item_id FROM qx_item WHERE quest_id=? AND role='task' LIMIT 4", (q["quest_id"],))]
            result.append({**_short(q), "needs": key_items})
        return {"found": True, "player": p["last_known_name"], "current_stage": stage,
                "progress_scope": scope_name,
                "progress_breakdown": {"personal_completed": len(personal), "team_completed": len(team),
                                       "combined_completed": len(combined)},
                "available_total": sum(counts.values()), "available_by_chapter": counts, "quests": result,
                "unresolved_dependency_ids": sorted(unresolved_dependencies)}


def _search_quests(db, query: str = "", limit: int = 15, player: str = "",
                   chapter: str = "", tier: str = "", status: str = "",
                   task_type: str = "", scope: str = "combined") -> list[dict]:
    """Поиск с независимыми фильтрами; status доступен только при переданном player."""
    limit = max(1, min(int(limit), 40))
    tokens = [t for t in re.split(r"[\s,]+", str(query).lower().strip()) if t][:6]
    chapter = str(chapter or "").strip().lower()
    tier = str(tier or "").strip().lower()
    status = str(status or "").strip().lower()
    task_type = str(task_type or "").strip().lower()
    if status not in ("", "all", "done", "open"):
        status = ""
    done = {}
    progress_scope = None
    player_found = False
    if player:
        p, personal, team, combined = _progress_maps(db, player)
        player_found = p is not None
        done, progress_scope = _select_progress(personal, team, combined, scope) if p else ({}, "combined")
    scored = []
    for q in db.execute("SELECT * FROM qx_quest ORDER BY chapter_order").fetchall():
        if chapter and chapter not in (q["chapter_name"] + " " + q["chapter_file"]).lower():
            continue
        if tier and tier not in (q["tier"] or "").lower():
            continue
        if task_type:
            found_type = db.execute(
                "SELECT 1 FROM quest_tasks WHERE quest_id=? AND lower(task_type) LIKE ? LIMIT 1",
                (q["quest_id"], "%" + task_type + "%"),
            ).fetchone()
            if not found_type:
                continue
        is_done = q["quest_id"] in done
        if status in ("done", "open") and (not player_found or (status == "done") != is_done):
            continue
        title = q["title"].lower()
        task_types = [r["task_type"] for r in db.execute(
            "SELECT DISTINCT task_type FROM quest_tasks WHERE quest_id=? ORDER BY task_type", (q["quest_id"],))]
        hay = " ".join((title, q["chapter_name"].lower(), (q["items_text"] or "").lower().replace("_", " "),
                        (q["description"] or "").lower(), " ".join(task_types).lower()))
        if tokens and not all(t.replace("_", " ") in hay for t in tokens):
            continue
        score = sum(2 for t in tokens if t in title) + sum(
            1 for t in tokens if t in (q["items_text"] or "").lower())
        scored.append((-score, q, task_types))
    scored.sort(key=lambda x: x[0])
    out = []
    for _, q, task_types in scored[:limit]:
        row = _short(q)
        row["task_types"] = task_types
        if player_found:
            row["done"] = q["quest_id"] in done
            row["progress_scope"] = progress_scope
        out.append(row)
    return out


def search_quests(query: str = "", limit: int = 15, player: str = "", chapter: str = "",
                  tier: str = "", status: str = "", task_type: str = "",
                  scope: str = "combined") -> list[dict]:
    """Поиск по тексту плюс фильтры по главе, этапу, статусу и типу задачи."""
    with connect() as db:
        ensure_index(db)
        return _search_quests(db, query, limit, player, chapter, tier, status, task_type, scope)


def get_quest_details(quest_id: str, player: str = "", scope: str = "combined") -> dict:
    with connect() as db:
        ensure_index(db)
        q = db.execute("SELECT * FROM qx_quest WHERE quest_id=?", (str(quest_id).strip(),)).fetchone()
        if not q:
            return {"found": False, "quest_id": quest_id}
        p, personal, team, combined = _progress_maps(db, player) if player else (None, {}, {}, {})
        done, scope_name = _select_progress(personal, team, combined, scope)

        def link(qid):
            r = db.execute("SELECT * FROM qx_quest WHERE quest_id=?", (qid,)).fetchone()
            if not r:
                return {"quest_id": qid, "title": "(неизвестный квест)", "resolved": False}
            d = {"quest_id": qid, "title": r["title"], "chapter": r["chapter_name"],
                 "tier": r["tier"], "resolved": True,
                 "url": "quest://" + qid}
            if p:
                d["done"] = qid in done
            return d

        def raw_entries(table, id_col, kind_col):
            rows = db.execute(
                "SELECT * FROM " + table + " WHERE quest_id=? ORDER BY rowid", (q["quest_id"],)
            ).fetchall()
            out = []
            for r in rows:
                try:
                    raw = json.loads(r["raw_json"] or "{}")
                except (TypeError, ValueError):
                    raw = {}
                entry = {"id": r[id_col], "type": r[kind_col],
                         "title": r["title"] if "title" in r.keys() else "", "data": raw}
                if p and table == "quest_tasks":
                    observations = []
                    scopes = [("personal", p["uuid"])] if p else []
                    if p:
                        scopes.extend(("team", x["team_id"]) for x in db.execute(
                            "SELECT team_id FROM team_memberships WHERE player_uuid=? AND active=1",
                            (p["uuid"],)))
                    for scope_type, scope_id in scopes:
                        observation = db.execute(
                            """SELECT value_json,observed_at FROM progress_observations
                               WHERE scope_type=? AND scope_id=? AND state_kind='task_progress'
                                 AND object_id=? ORDER BY observed_at DESC LIMIT 1""",
                            (("player" if scope_type == "personal" else "team"), scope_id, r[id_col]),
                        ).fetchone()
                        if observation:
                            try:
                                value = json.loads(observation["value_json"])
                            except (TypeError, ValueError):
                                value = observation["value_json"]
                            observations.append({"scope": scope_type, "value": value,
                                                 "observed_at": observation["observed_at"]})
                    entry["progress_observations"] = observations
                out.append(entry)
            return out

        task_rows = raw_entries("quest_tasks", "task_id", "task_type")
        reward_rows = raw_entries("quest_rewards", "reward_id", "reward_type")
        requires = [link(r["dep_id"]) for r in db.execute(
            "SELECT dep_id FROM qx_dep WHERE quest_id=? ORDER BY dep_id", (q["quest_id"],))]
        unlocks = [link(r["quest_id"]) for r in db.execute(
            "SELECT quest_id FROM qx_dep WHERE dep_id=? ORDER BY quest_id LIMIT 100", (q["quest_id"],))]
        out = {
            "found": True, **_short(q), "url": "quest://" + q["quest_id"],
            "description": q["description"], "requires": requires, "unlocks": unlocks,
            "tasks": task_rows, "rewards": reward_rows,
            "task_items": [{"item": r["item_id"], "count": r["count"]} for r in db.execute(
                "SELECT item_id,count FROM qx_item WHERE quest_id=? AND role='task'", (q["quest_id"],))],
            "reward_items": [{"item": r["item_id"], "count": r["count"]} for r in db.execute(
                "SELECT item_id,count FROM qx_item WHERE quest_id=? AND role='reward'", (q["quest_id"],))],
        }
        if p:
            out["progress_scope"] = scope_name
            out["done"] = q["quest_id"] in done
            out["progress"] = {
                "personal_done": q["quest_id"] in personal,
                "team_done": q["quest_id"] in team,
                "combined_done": q["quest_id"] in combined,
            }
        return out


def get_quest_tree(quest_id: str, player: str = "", scope: str = "combined",
                   max_depth: int = 4, direction: str = "both") -> dict:
    """Ограниченное дерево prerequisites/unlocks; узлы связаны quest:// ссылками."""
    max_depth = max(1, min(int(max_depth), 8))
    direction = direction if direction in ("both", "requires", "unlocks") else "both"
    with connect() as db:
        ensure_index(db)
        root = db.execute("SELECT * FROM qx_quest WHERE quest_id=?", (str(quest_id).strip(),)).fetchone()
        if not root:
            return {"found": False, "quest_id": quest_id}
        p, personal, team, combined = _progress_maps(db, player) if player else (None, {}, {}, {})
        done, scope_name = _select_progress(personal, team, combined, scope)
        nodes, edges, unresolved = {}, [], set()
        queue = [(root["quest_id"], 0)]
        visited = set()
        truncated_by_depth = False
        while queue and len(nodes) < 250:
            current, depth = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            row = db.execute("SELECT * FROM qx_quest WHERE quest_id=?", (current,)).fetchone()
            if not row:
                unresolved.add(current)
                continue
            node = {"quest_id": current, "title": row["title"], "chapter": row["chapter_name"],
                    "tier": row["tier"], "url": "quest://" + current,
                    "done": current in done if p else None}
            if p:
                node["progress"] = {"personal_done": current in personal,
                                    "team_done": current in team,
                                    "combined_done": current in combined}
            nodes[current] = node
            if depth >= max_depth:
                has_more = False
                if direction in ("both", "requires"):
                    has_more = has_more or bool(db.execute(
                        "SELECT 1 FROM qx_dep WHERE quest_id=? LIMIT 1", (current,)).fetchone())
                if direction in ("both", "unlocks"):
                    has_more = has_more or bool(db.execute(
                        "SELECT 1 FROM qx_dep WHERE dep_id=? LIMIT 1", (current,)).fetchone())
                truncated_by_depth = truncated_by_depth or has_more
                continue
            relations = []
            if direction in ("both", "requires"):
                relations.extend(("requires", r["dep_id"], current) for r in db.execute(
                    "SELECT dep_id FROM qx_dep WHERE quest_id=? ORDER BY dep_id", (current,)))
            if direction in ("both", "unlocks"):
                relations.extend(("unlocks", current, r["quest_id"]) for r in db.execute(
                    "SELECT quest_id FROM qx_dep WHERE dep_id=? ORDER BY quest_id", (current,)))
            for rel, source, target in relations:
                edges.append({"from": source, "to": target, "type": rel})
                other = source if rel == "requires" else target
                if other not in visited:
                    queue.append((other, depth + 1))
        unique_edges = {}
        for edge in edges:
            unique_edges.setdefault((edge["from"], edge["to"]), edge)
        edges = list(unique_edges.values())
        for edge in edges:
            for endpoint in (edge["from"], edge["to"]):
                if endpoint not in nodes and db.execute(
                    "SELECT 1 FROM qx_quest WHERE quest_id=?", (endpoint,)).fetchone() is None:
                    unresolved.add(endpoint)
        return {"found": True, "root": quest_id, "direction": direction,
                "progress_scope": scope_name if p else None,
                "nodes": list(nodes.values()), "edges": edges,
                "unresolved_dependencies": sorted(unresolved),
                "truncated": truncated_by_depth or bool(queue) or len(nodes) >= 250}


def list_quest_chapters(player: str = "", scope: str = "combined") -> list[dict]:
    with connect() as db:
        ensure_index(db)
        p, personal, team, combined = _progress_maps(db, player) if player else (None, {}, {}, {})
        done, scope_name = _select_progress(personal, team, combined, scope)
        rows = db.execute(
            """SELECT chapter_file, chapter_name AS chapter, COALESCE(tier,'-') AS tier,
                      chapter_order, tier_order, COUNT(*) AS quests
               FROM qx_quest
               GROUP BY chapter_file, chapter_name, tier, chapter_order, tier_order
               ORDER BY COALESCE(tier_order,99), chapter_order, chapter_name"""
        ).fetchall()
        out = []
        for row in rows:
            quest_ids = [r["quest_id"] for r in db.execute(
                "SELECT quest_id FROM qx_quest WHERE chapter_file=?", (row["chapter_file"],))]
            completed = sum(qid in done for qid in quest_ids)
            item = {"chapter_file": row["chapter_file"], "chapter": row["chapter"],
                    "tier": row["tier"], "quests": row["quests"]}
            if p:
                item.update({"completed": completed, "remaining": row["quests"] - completed,
                             "percent": round(100 * completed / row["quests"]) if row["quests"] else 0,
                             "progress_scope": scope_name})
            out.append(item)
        return out


# ---------------------------------------------------------------- описание для модели

_P = {"type": "string"}
QUEST_TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "get_player_stage",
        "description": "Сводка этапа и прогресса игрока. scope: personal (только игрок), team (командные квесты), combined (оба вместе, по умолчанию). ВЫЗЫВАЙ ПЕРВЫМ для определения этапа; смотри также progress_breakdown.",
        "parameters": {"type": "object", "properties": {"player": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]}}, "required": ["player"]}}},
    {"type": "function", "function": {
        "name": "get_recent_quests",
        "description": "Последние закрытые квесты. scope: personal, team или combined (по умолчанию).",
        "parameters": {"type": "object", "properties": {"player": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 40}}, "required": ["player"]}}},
    {"type": "function", "function": {
        "name": "get_next_quests",
        "description": "Что доступно дальше по зависимостям. scope: personal, team или combined (по умолчанию). chapter фильтрует главу/этап.",
        "parameters": {"type": "object", "properties": {"player": _P, "chapter": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}, "required": ["player"]}}},
    {"type": "function", "function": {
        "name": "list_quest_chapters",
        "description": "Список всех глав FTB Quests с количеством квестов и этапом; с player также показывает выполнено/осталось/процент. scope: personal/team/combined.",
        "parameters": {"type": "object", "properties": {"player": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]}}}}},
    {"type": "function", "function": {
        "name": "search_quests",
        "description": "Поиск квестов с комбинируемыми фильтрами: chapter, tier, task_type, status и текст. status требует player. scope: personal/team/combined. Возвращает также типы задач и статус выбранного источника прогресса.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Текстовый поиск; передай пустую строку, если нужны только фильтры."},
            "player": _P, "chapter": _P, "tier": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]},
            "status": {"type": "string", "enum": ["done", "open", "all"]},
            "task_type": _P, "limit": {"type": "integer", "minimum": 1, "maximum": 40}
        }, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "get_quest_details",
        "description": "Полная карточка квеста: описание, структурированные данные всех задач/наград, предметы, требования и открываемые квесты. С player — прогресс; scope personal/team/combined.",
        "parameters": {"type": "object", "properties": {"quest_id": _P, "player": _P, "scope": {"type": "string", "enum": ["personal", "team", "combined"]}}, "required": ["quest_id"]}}},
    {"type": "function", "function": {
        "name": "get_quest_tree",
        "description": "Дерево зависимостей: что требуется до квеста и что он открывает. Возвращает nodes/edges со ссылками quest://ID, статусы выполненных узлов и неизвестные ID. Вызывай для цепочек и веток квестов.",
        "parameters": {"type": "object", "properties": {
            "quest_id": _P, "player": _P,
            "scope": {"type": "string", "enum": ["personal", "team", "combined"]},
            "direction": {"type": "string", "enum": ["both", "requires", "unlocks"]},
            "max_depth": {"type": "integer", "minimum": 1, "maximum": 8}
        }, "required": ["quest_id"]}}},
]
QUEST_TOOL_NAMES = {s["function"]["name"] for s in QUEST_TOOL_SPECS}


def run_quest_tool(name: str, args: dict) -> Any:
    if name == "get_player_stage":
        return get_player_stage(args["player"], args.get("scope", "combined"))
    if name == "get_recent_quests":
        return get_recent_quests(args["player"], args.get("limit", 15), args.get("scope", "combined"))
    if name == "get_next_quests":
        return get_next_quests(args["player"], args.get("chapter", ""), args.get("limit", 10), args.get("scope", "combined"))
    if name == "list_quest_chapters":
        return list_quest_chapters(args.get("player", ""), args.get("scope", "combined"))
    if name == "search_quests":
        return search_quests(
            args.get("query", ""), args.get("limit", 15), args.get("player", ""),
            args.get("chapter", ""), args.get("tier", ""), args.get("status", ""),
            args.get("task_type", ""), args.get("scope", "combined"),
        )
    if name == "get_quest_details":
        return get_quest_details(args["quest_id"], args.get("player", ""), args.get("scope", "combined"))
    if name == "get_quest_tree":
        return get_quest_tree(args["quest_id"], args.get("player", ""), args.get("scope", "combined"),
                              args.get("max_depth", 4), args.get("direction", "both"))
    return {"error": "unknown quest tool"}
