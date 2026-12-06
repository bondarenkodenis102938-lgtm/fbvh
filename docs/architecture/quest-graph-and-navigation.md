# Quest graph and navigation design

Status: approved design; implementation is the next quest-database milestone.

Target: TerraFirmaGreg-Modern 0.13.19, Minecraft 1.20.1, FTB Quests 2001.4.22.

## Goal

Gaika must understand the quest book as a navigable knowledge graph, not as a flat list of quest names. She should be able to answer:
- Which chapter and category a quest belongs to.
- What the quest asks the player to do and what it rewards.
- Which quests must be completed before it.
- Which quests become reachable after it.
- Which branches are alternatives and where branches converge.
- What the player/team has already done and what remains on the route to a goal.
- Where a quest appears visually in the quest-book layout.

## Keep five different concepts separate

1. **Chapter/category membership** — the chapter file containing a quest. Chapter ordering is a presentation hint, not proof that every quest in one chapter must precede every quest in the next.
2. **Prerequisite dependencies** — explicit dependency IDs in the quest definition. These are the authoritative source for prerequisite edges, subject to confirming FTB's exact dependency semantics.
3. **Visual links** — lines/links shown by the quest-book layout, if present in the installed format. Store separately; a visual connection must not automatically become a gameplay prerequisite.
4. **Layout metadata** — x/y positions, shapes, colors, icons, and other presentation fields. Preserve them so a future tree/map can resemble the in-game book. Coordinates do not imply progression order.
5. **Player/team progress** — dynamic state from separate progress files. Keep personal and shared team scopes separate. Do not mark a node complete from an unverified raw value.

## Data model additions

The current MVP already stores chapter, quest, task, reward definitions and raw dependencies JSON. The graph milestone should normalize and validate them into:

- quest_dependencies(quest_id, prerequisite_quest_id, source_file, validation_status)
- quest_visual_links(from_quest_id, to_quest_id, source_file, raw_json)
- quest_layout(quest_id, x, y, shape, color, icon, raw_json)
- quest_chapter_order(chapter_id, sort_index, source_file) only when the source provides a real order; otherwise preserve filename/source order as a hint with provenance.
- quest_localizations(raw_key, language, resolved_text, source_file) in a later localization milestone.
- quest_graph_issues(issue_type, quest_id, related_id, details, detected_at) for missing references, self-links, duplicate edges, cycles and unresolved keys.

Do not delete the original raw SNBT JSON. Normalized rows are derived indexes and must be rebuildable from source definitions.

## Graph rules

- A directed prerequisite edge points from prerequisite to the quest it unlocks. Keep the original dependency direction in the imported row and expose a clearly documented graph direction in APIs.
- A quest with no prerequisites is a possible starting node, not automatically available: visibility, hidden state, team settings or other FTB rules may also matter.
- Multiple prerequisites may mean all-required or another condition. Do not assume AND/OR semantics until verified against installed FTB Quests 2001.4.22 and in-game behavior.
- Detect cycles and missing prerequisite IDs. Never silently drop invalid edges.
- Branches are derived from the prerequisite graph; do not infer them from title wording or chapter names.
- A quest can have multiple tasks and rewards. Tasks are children of a quest, not separate chapter-level quests.
- Visual links and prerequisite edges must remain independently queryable.
- Chapter order is not a substitute for dependency order.

## Required Gaika read-only tools

1. list_quest_chapters() — list chapters with raw/resolved titles and ordering provenance.
2. get_quest_tree(chapter_id?, root_quest_id?, depth?, include_progress?) — return a bounded subgraph, including prerequisites, successors, tasks and optional progress.
3. get_quest_details(quest_id) — full quest definition: chapter, description, tasks, rewards, dependencies, layout and data provenance.
4. get_available_quests(player_id, scope) — only after availability semantics and progress semantics are validated. Until then return candidates and clearly label uncertainty.
5. get_quest_path(target_quest_id, player_id, scope) — compute prerequisite route and mark each node as known complete / known incomplete / unknown. Never turn unknown into incomplete.
6. search_quests(query, chapter_id?, limit?) — text search that returns stable quest IDs and chapter context.

All graph tools must have depth/node/row limits, parameterized SQL and stable ID references. They are read-only.

## Automatic context vs on-demand

Do not attach the entire quest book to every chat prompt. Automatic player context should include only a compact summary of the player's personal and team progress, with an explicit freshness marker and uncertainty warning.

When a player asks how to craft/unlock/reach something, Gaika should search the quest definitions and request the relevant graph/path on demand. She can then explain the chain in natural language.

## Import and sync behavior

- Parse all 17 chapter files through the existing custom SNBT parser.
- Store source hash, parser version and source path.
- Rebuild normalized graph rows atomically for a changed chapter; keep last-known-good rows if parsing fails.
- Validate cross-chapter references after all chapter files have been imported.
- Rebuild graph diagnostics after changed definitions.
- Keep the collector's existing five-minute, only-while-players-online policy and read-only SFTP boundary.
- A no-player interval skips import and preserves the last successful snapshot.

## Validation plan before claiming a real tree

1. Inspect actual SNBT fields in all chapter files for chapter order, dependencies, visual links and layout coordinates.
2. Confirm dependency field meaning and AND/OR behavior against the installed FTB Quests 2001.4.22 source or in-game book.
3. Cross-reference every dependency ID against all imported quest IDs.
4. Check for cycles, self-dependencies and missing references.
5. Compare a few graph paths against the in-game quest book.
6. Verify personal and team progress separately before enabling get_available_quests or completion-aware path recommendations.
7. Add fixture-based unit tests for branches, convergences, missing IDs, cycles, multiple prerequisites, visual-only links and cross-chapter edges.

## Current limitations

The current MVP imports chapters, quest titles/descriptions, nested tasks/rewards and raw dependency arrays. It does not yet expose a normalized prerequisite graph, visual link graph, chapter tree, localization layer or verified available-quest calculation. Progress maps are stored as observations and their completion semantics remain unverified.

Do not tell users that the full tree exists until the graph importer, diagnostics, tests and in-game comparison are complete.
