# FTB data dictionary and future database layout

Status: discovery and schema design. This document separates confirmed file facts from interpretations that still require live validation.

Server target: TerraFirmaGreg-Modern 0.13.19, Minecraft 1.20.1, Forge 47.4.13.

## 1. Source inventory confirmed on the live server

All paths below are relative to the SFTP root. The collector must continue to use read-only SFTP.

| Source | Confirmed contents | What it represents |
|---|---|---|
| `config/ftbquests/quests/chapters/*.snbt` | 17 chapter files; parsed successfully | Static quest-book definitions |
| `world/ftbquests/*.snbt` | 4 UUID-named files; parsed successfully | 3 player-scoped and 1 team-scoped progress files, matched by filename UUID to FTB Teams records |
| `world/ftbteams/player/*.snbt` | 3 player records | FTB Teams player identity records |
| `world/ftbteams/party/*.snbt` | 1 party record | FTB Teams party record |
| `world/advancements/*.json` | 3 files, each containing only `DataVersion` | No earned advancement entries were present in the inspected files |

The chapter files contain a `quests` list. Quest objects can contain IDs, titles, descriptions, subtitles, dependencies, tasks, rewards, icons, and layout metadata. Tasks are nested inside quests and have their own IDs.

FTB Teams player records expose fields including `id`, `type`, `player_name`, `ranks`, `properties`, `message_history`, and `extra`. The party record exposes `id`, `type`, `owner`, `ranks`, `properties`, `message_history`, and `extra`.

The four quest-state files expose top-level fields including `uuid`, `task_progress`, `started`, `completed`, `repeatable`, `completion_count`, `claimed_rewards`, and `player_data`. Ownership is now confirmed by filename UUID: three files match player records and one matches the party record. The internal `uuid` field is a string but not a standard UUID string in these files, so it is not used as the identity key. Map value semantics still require validation against FTB Quests 2001.4.22 and the in-game quest book.

## 2. Separate data domains

Do not combine these domains into one generic progress field.

### A. Quest-book definitions (static)

- Chapter: chapter ID, filename, display title/subtitle, ordering, icon.
- Quest: quest ID, chapter ID, title, description, subtitle, dependencies, repeatability and presentation metadata.
- Task: task ID, parent quest ID, task type, item/target metadata, title.
- Reward: reward ID, parent quest ID, reward type and payload.
- Quest links: visual links between quests; keep separate from prerequisite dependencies.

Important: some titles/descriptions are localization keys such as `{quests...}`, not player-facing text. Preserve the raw key. Localization resolution is a separate later step.

### B. Player and team identity (dynamic)

- Player identity is keyed by the UUID from the FTB Teams player record.
- Team/party identity is keyed by the UUID from the party record.
- Party rank-map keys may encode member UUIDs. Treat this as a membership candidate until matched against player record IDs.
- The party owner field is another candidate relationship and should be checked against player IDs.
- Player names and team display names are mutable labels, never primary keys.
- Membership can change. A future database should preserve observed membership history rather than silently rewriting old progress ownership.

### C. Quest progress (dynamic)

Keep separate records for:
- progress scope (player or team);
- quest state;
- task state;
- reward claims;
- repeat/completion counts.

Do not infer the meaning of integer values merely because a map key matches a quest/task ID. First establish which IDs match and then verify the value semantics against the installed FTB Quests version and in-game UI.

A team-scoped quest completion must never be reported as a player's personal completion. A player may be a member of a team whose shared progress is visible to them; the answer must label it as team-shared.

### D. Advancements

Vanilla advancements are a separate source. The currently inspected files have no advancement entries, so the first database import should record the source as empty/observed rather than inventing progress.

### E. Recipes and mod knowledge

Recipes, machine requirements, TFG mechanics, and Field Guide content are knowledge data, not evidence that a player has crafted or unlocked something. Import them through a separate versioned knowledge pipeline.

## 3. Proposed normalized SQLite tables

This is a target design, not a claim that every source field has already been decoded.

| Table | Primary purpose |
|---|---|
| `players` | Stable player UUID and mutable display-name metadata |
| `teams` | Stable party UUID and mutable team metadata |
| `team_memberships` | Player-to-team membership with observed validity/history |
| `quest_chapters` | Chapter definitions |
| `quests` | Quest definitions, keyed by quest ID |
| `quest_dependencies` | Prerequisite edges between quests |
| `quest_tasks` | Task definitions, keyed by task ID and linked to parent quest |
| `quest_rewards` | Reward definitions linked to parent quest |
| `progress_scopes` | Explicit player/team scope registry |
| `quest_progress` | One observed quest-state record per scope and quest |
| `task_progress` | One observed task-state record per scope and task |
| `reward_claims` | Reward-claim observations per scope and reward |
| `advancements` | Vanilla advancement observations per player |
| `knowledge_entries` | Versioned recipe/mechanics/guide index |
| `source_files` | Source path, size, mtime, content hash, parser version and last-seen time |
| `sync_runs` | Collector run status, start/end time and summary |
| `sync_errors` | Bounded error metadata without secrets or raw file contents |

Suggested progress keys:

- `progress_scopes(scope_type, scope_uuid)`, where `scope_type` is strictly `player` or `team`.
- `quest_progress(scope_type, scope_uuid, quest_id)`.
- `task_progress(scope_type, scope_uuid, task_id)`.
- `reward_claims(scope_type, scope_uuid, reward_id)`.

Use foreign keys and uniqueness constraints. Do not use player names, chapter filenames, or display labels as identity keys.

Until the FTB value semantics are verified, preserve the original parsed value in a bounded JSON field and mark its interpretation as unknown. Do not expose a guessed boolean such as `completed=true` to Gaika.

## 4. Cross-reference analyzer

The new read-only tools are:

- `scripts/ftb_mapping.py`: pure in-memory comparison helpers.
- `scripts/analyze_ftb_mapping.py`: reads bounded SNBT files over SFTP and emits a privacy-safe cross-reference report.
- `scripts/inspect_ftb_progress_semantics.py`: reads bounded definitions/progress files and reports human-readable quest/task labels, map value shapes, nested key matches and scope attribution without printing UUIDs or opaque IDs.
- `tests/test_ftb_mapping.py`: synthetic tests for player/team attribution, quest/task ID intersections, and identifier redaction.

The analyzer checks:
1. progress filename UUID against FTB Teams player and party record IDs;
2. the embedded `uuid` field type and whether it is a standard UUID string;
3. party rank keys and owner against known player IDs;
4. `completed` and `started` map keys against quest and task definition IDs;
5. `task_progress` keys against task definition IDs;
6. claimed-reward outer keys against quest IDs, including a possible compound key form.

The latest live report confirms three player-scoped files and one team-scoped file. All observed `task_progress` keys match task definition IDs. The `completed` and `started` maps contain a mixture of quest-ID matches, task-ID matches and unmatched keys. These intersections do not establish the meaning of the values.

All identifiers are compared in memory. The report contains only counts, match totals, and scope labels. It does not print UUIDs, player names, team names, or opaque quest/task IDs.

A positive ID intersection is evidence for a relationship, not final proof of the field's game meaning. The report must be reviewed before schema semantics are promoted from inferred to confirmed.

## 5. Incremental synchronization rules

1. Hash each source file and record its size, modification time and parser version.
2. Parse only files whose hash or parser version changed.
3. Import each source file in a single SQLite transaction.
4. Preserve the last known good rows if a source file is temporarily missing or malformed.
5. Record parse errors without storing raw private file contents.
6. Reconcile deleted files explicitly; do not erase records on a transient SFTP failure.
7. Periodically perform a consistency scan because modification times alone are not sufficient.
8. Keep a full rebuild command that recreates the world database from current source files.
9. Keep Gaika read-only against the world database. Store Gaika's own notes separately.

## 5A. Progress semantics evidence from live inspection

Latest live inspection (FTB Quests jar reported by the server inventory: 2001.4.22) produced four progress files: one team scope and three player scopes. No parser/read/limit errors occurred.

Observed value shapes:
- `started` and `completed` are compounds whose values are integers around 1.795e12. These are consistent with Unix epoch timestamps in milliseconds. FTB Quests source exposes `getStartedTime(object.id)` and `getCompletedTime(object.id)` as dates in the quest UI, and quest completion records a timestamp. Treat these as timestamp observations, not booleans.
- `task_progress` is a compound keyed by task IDs; observed values are integers (the sampled values are 1). These are progress counters/values, not timestamps. Their meaning must be interpreted using each task's type and max-progress rules; do not globally convert every nonzero value to completed.
- The `started` and `completed` maps match both quest IDs and task IDs. This is expected to be possible because tasks are quest objects too; do not treat task-ID matches as duplicate quests or count them as separate quest completions.
- `claimed_rewards` has timestamp-like integer values, but its outer keys did not match the string reward IDs collected by the current analyzer. FTB issue discussion for the same FTB Quests data format notes that UUIDs in claimed-reward data are player UUIDs, not team UUIDs. The current report does not inspect enough of the map hierarchy to assign each claim safely. Keep reward-claim interpretation unknown until we inspect the exact structure and version-matched source.
- Chapter and quest labels in the report are mostly localization keys (for example `{quests.steam_age}`), not readable display names. Preserve raw keys and add localization resolution as a separate import step.

Source references consulted:
- FTB Quests `Quest.java`: quest start/completion events record started/completed state and completion handling.
- FTB Quests `QuestScreen.java`: extended tooltips retrieve started/completed times and render them as dates.
- FTB issue #1991 discussion: claimed-reward data contains player UUIDs, distinct from the team UUID.

Caution: these source references support the field interpretation, but the final implementation must be checked against the installed 2001.4.22 source/tag or in-game UI before promoting every detail to production semantics.

## 6. Current unknowns / validation gates

- The exact meaning and value shape of `completed`, `started`, and `task_progress` entries in FTB Quests 2001.4.22.
- Whether claimed-reward keys refer to reward IDs, quest IDs, or a compound encoding; inspect nested keys as well as outer keys.
- Whether quest completion should be derived from task completion, explicit quest state, or both for this mod version.
- Which quest chains represent TerraFirmaGreg age progression, and whether those chains align with actual unlocked gameplay.
- Whether chapter/quest titles are localization keys and how to resolve them into player-facing labels.

Do not implement the production importer or expose interpreted player progress to Gaika until the value semantics and age progression have been validated against the installed mod and the in-game quest book.

## 7. Next validation tool: progress value semantics

Run after pulling the latest branch:

```cmd
python scripts/inspect_ftb_progress_semantics.py
```

This bounded, read-only inspector:
- reads the same quest definitions and four progress files over SFTP;
- attributes each file to player/team using the already validated filename UUID mapping;
- compares progress-map keys against quest, task and reward definition IDs;
- prints human-readable quest/task labels and bounded value shapes, not opaque IDs or personal identifiers;
- summarizes `completion_count`, `repeatable`, and `player_data` structures.

The output is diagnostic evidence, not yet a production progress interpretation. Do not populate boolean completion fields or infer the current age until value semantics and the age quest chain have been validated against the installed mod and the in-game quest book.
