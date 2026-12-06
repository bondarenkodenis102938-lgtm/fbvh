# Player memory and automatic message context

Status: approved architecture decision; implementation follows after the world-data schema is established.

## 1. Goals

When a player sends a chat message, Gaika should immediately receive a compact, useful baseline profile for that sender. Gaika should not need to call a tool just to learn who is speaking or recall the most relevant known context.

The baseline must stay small and predictable. Detailed or expensive information is loaded only when Gaika decides it is relevant and calls a dedicated tool.

This is a two-level context model:
1. **Automatic player context** — attached to every incoming player message.
2. **On-demand player details** — retrieved by Gaika through tools when deeper inspection is useful.

## 2. Automatic player context

Incoming-message flow:
1. Receive the Minecraft chat event.
2. Resolve the sender to a stable player UUID. Never use the mutable nickname as the identity key.
3. Query a compact player-context view in SQLite.
4. Attach the result to the LLM request as structured context, separate from the player's literal message.
5. Keep the existing chat message and sender attribution unchanged.

The automatic context should include, when known:
- Stable player identity and current display name.
- Current team/party membership.
- A short player activity summary and last-seen timestamp.
- A compact progress summary, with personal progress and shared team progress clearly separated.
- Important (I) and meaningful (M) active notes, plus relevant own notes (S).
- A small number of recent/high-value facts, with confidence and importance labels.
- Data freshness / last successful sync time, so Gaika can recognize stale or missing information.

R notes are stored but normally excluded from automatic context. They can be retrieved on demand.

Do not inject the full note history, full inventory, all statistics, every quest, raw SNBT/JSON, or large knowledge records into every prompt. Apply a configurable token/character budget and deterministic ordering (importance first, then relevance/recency). If the context exceeds the budget, omit lower-priority entries and indicate that more details are available through tools.

If the sender cannot be resolved, attach an explicit unknown-player context rather than guessing from a nickname.

## 3. On-demand detail tools

Gaika can independently request deeper information only when it helps answer the current question. Examples:
- get_player_profile(player_id) — full structured profile.
- get_player_notes(player_id, filters) — notes by importance, type, status or topic.
- get_player_progress(player_id, scope) — personal or team-shared quest progress.
- get_player_inventory(player_id) — latest available inventory snapshot, if a validated source exists.
- get_player_equipment(player_id) — equipment snapshot, if available.
- get_player_statistics(player_id, filters) — selected statistics.
- get_player_activity(player_id, range) — bounded activity history.
- search_game_knowledge(query) — recipes, items, machines and mechanics.

Tool calls must be bounded and return compact, human-readable structured data. Large inventories or histories should support filters and limits. If a data source is unavailable or stale, the tool must say so; it must not fabricate a result.

Inventory, equipment and location data are not assumed to be available from the currently inspected SFTP files. Add them only after identifying and validating a safe read-only source (for example, a server-side query/API or a reliable player-data source). Do not write to the server or modify the world to obtain them.

## 4. Gaika notes format

Gaika may autonomously create, revise, archive and connect notes about players. Each note stores:
- player_id — target player.
- content — note text.
- confidence — integer from 1 to 100.
- importance — one of R, M, I.
- note_type — FACT or S (Gaika's own note/thought).
- source_type and source_ref — where the information came from, when available.
- evidence — concise reason/evidence supporting the note and confidence.
- status — ACTIVE, OUTDATED or ARCHIVED.
- created_at and updated_at.

The human-readable suffix is:
- (87%, I) for a fact with 87% confidence and high importance.
- (72%, M) for a meaningful fact with 72% confidence.
- (100%, R) for a low-importance fact.
- (80%, I, S) for Gaika's own note.

Confidence and importance are independent. High confidence does not imply high importance. An S note is explicitly Gaika's own observation or thought and must not be presented as a verified fact. Preserve the source/evidence and distinguish observation from inference.

When information conflicts, do not silently overwrite the old note. Keep revision history or archive the previous version, then create/update the current note with its evidence. Never increase confidence merely because a note has been repeated by the model; confidence should reflect source quality and corroboration.

## 5. Suggested database objects

Core note storage:
- player_notes: current note records and metadata.
- player_note_revisions: prior content/metadata versions and change reason.
- player_note_links: optional relationships between notes, players, goals or events.

Automatic context:
- v_player_message_context: compact view assembled for the sender on each message.
- v_player_progress_summary: separate personal and team-shared summaries.
- v_player_important_notes: active I and M notes, with selected S notes.

The view names are design targets; implement them only once the underlying tables and verified progress semantics are ready.

## 6. Access and safety boundaries

- The Data Collector is the only component that imports authoritative server/world data.
- Gaika's game-data tools are read-only.
- Gaika may write only to the Gaika Notes domain through dedicated validated note-management functions.
- A note must never mutate player identity, team membership, quest progress, inventory, or any other authoritative game state.
- All SQL must be parameterized. Tools must validate player IDs, filter values and result limits.
- Do not expose credentials, raw server files, or unrelated players' private detail in a player's automatic context.
- A player context is scoped to the sender by default. Team-wide data is labeled as shared.
- If the context lookup fails, Gaika still receives the message and is told that player context is unavailable.

## 7. Implementation sequence

1. Finalize the normalized SQLite schema for players, teams, progress and notes.
2. Implement and test player identity resolution.
3. Implement the compact automatic context builder and token budget.
4. Attach automatic context to every incoming Minecraft chat message.
5. Add read-only on-demand tools for profile, notes and progress.
6. Add additional detail tools (inventory, equipment, statistics, location) only after their data sources are validated.
7. Add note creation/revision/archive tools with confidence, importance, type and evidence validation.

This design deliberately avoids loading everything into every prompt: Gaika starts with the essentials and explores deeper only when needed.