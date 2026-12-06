# Database and collector MVP

Status: first implementation committed; validate locally before using on the live server.

## What is implemented

- world_db.py creates the SQLite database and schema.
- Player profiles are imported from FTB Teams player records and keyed by UUID.
- Name history and FTB team membership are stored separately.
- Gaika can create, list, revise and archive her player notes.
- Notes have confidence (1–100), importance (R/M/I), type (FACT/S), evidence and revision history.
- Quest chapters, quests, tasks and rewards are imported from the existing FTB SNBT definitions.
- FTB progress maps are stored as raw observations with player/team scope and resolved quest/task labels where the ID match is known.
- gaika.py attaches a compact player context to each addressed message and exposes database tools to the model.
- collector.py checks RCON every five minutes. It syncs via read-only SFTP only when the server reports at least one online player. When no players are online, it skips the import and preserves the database.

## Files

- data/gaika_world.sqlite — local runtime database; ignored by Git.
- world_db.py — schema and safe database API.
- collector.py — online-aware SFTP collector.
- gaika.py — automatic player context and note/quest tools.
- tests/test_world_db.py — database and note lifecycle tests.

## Start

Run these commands from the repository root in two separate CMD windows. The same .env is used by Gaika and the collector.

Window 1 — collector:

~~~cmd
python collector.py
~~~

Window 2 — Gaika:

~~~cmd
python gaika.py
~~~

The collector starts with an immediate RCON list check, then waits DB_SYNC_INTERVAL_SECONDS (default 300). It requires:
- RCON_HOST
- RCON_PORT
- RCON_PASSWORD
- SFTP_HOST
- SFTP_PORT (defaults to 2022)
- SFTP_USER
- SFTP_PASSWORD
- optional SFTP_ROOT (defaults to .)

Optional interval override: DB_SYNC_INTERVAL_SECONDS=300.

## Current data and interpretation limits

- Player profile fields currently come from FTB Teams player records. Name history is recorded when the collector sees a source record. last_seen_at is updated only when the RCON online player list contains that name.
- Team membership is inferred from FTB Teams party rank-map keys and owner, but only linked to known player records. Old memberships are retained with active=0 when a current party file is read.
- Current quest definitions and FTB state files are imported. Progress values are preserved as raw JSON observations. started, completed, and task_progress values are not converted into guessed completion booleans.
- claimed_rewards ownership/meaning is not fully validated; those keys remain marked unknown.
- The currently inspected advancement JSON files contained no advancement entries. Inventory, equipment, coordinates, statistics, and live health are not yet imported.
- Chapter/quest titles may be localization keys. The raw title is preserved; translation resolution is not part of this MVP.
- If a source file is missing, malformed, too large, or temporarily unavailable, its last successful database rows are not deliberately erased. Errors are recorded without copying raw save contents into logs.
- The collector does not write to the Minecraft server.

## Validation

After pulling the branch:

~~~cmd
python -m unittest discover -s tests -v
python -m py_compile world_db.py collector.py gaika.py
~~~

Then start python collector.py and check its console output. A successful sync should report counts for player, team, changed chapter and progress files. Do not treat raw progress counters as verified quest completion until they are cross-checked against the installed FTB Quests version and in-game quest book.
