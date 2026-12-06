# Gaika

ИИ-помощник для Minecraft / TerraFirmaGreg.

## Архитектура памяти и игровых данных

Проектируемая система разделяет три ответственности:

1. **Data Collector** — отдельный Python-процесс без LLM. Читает серверные файлы по SFTP, проверяет изменения и поддерживает структурированную SQLite-базу.
2. **World State DB** — фактические данные мира: игроки, достижения Minecraft, прогресс FTB Quests/FTB Teams и справочная информация TFG.
3. **Gaika Notes** — отдельная небольшая память заметок Гайки. Гайка может сохранять полезные наблюдения, но не собирает и не переписывает исходные игровые данные.

Гайка получает нужные факты через ограниченные read-only инструменты. Сборщик работает независимо от LLM и не передаёт нейросети полные файлы мира.

Подробный проектный документ: [World Data Pipeline](docs/architecture/world-data-pipeline.md).

**Важно:** это пока архитектурный план, не готовая реализация. Перед написанием парсеров нужно проверить фактическую структуру сохранения сервера и формат данных FTB Quests/FTB Teams на установленной версии сборки.


### Автоматический контекст игрока и память Гайки

При каждом входящем сообщении Minecraft Гайка автоматически получает компактный контекст отправителя: личность, команду, краткую сводку прогресса и важные заметки. Подробности (например, инвентарь, экипировка и полная история) она запрашивает самостоятельно через ограниченные инструменты только при необходимости. Заметки Гайки имеют уверенность 1–100%, важность R / M / I и тип FACT или S (собственная заметка); уверенность и важность независимы. Предположения и собственные наблюдения не выдаются за подтверждённые факты.

Спецификация: [Player Memory and Automatic Message Context](docs/architecture/player-memory-and-message-context.md).


## SQLite database and automatic collector

The first database MVP is implemented in world_db.py and collector.py. It stores player profiles, Gaika's own notes, FTB quest definitions and raw progress observations in a local SQLite database. Gaika receives a compact sender profile automatically and can use database tools for deeper lookups or note management.

Start the collector and Gaika in two separate CMD windows:

~~~cmd
python collector.py
~~~

~~~cmd
python gaika.py
~~~

The collector checks RCON every five minutes and imports server data over read-only SFTP only while at least one player is online. It skips synchronization while the server is empty and preserves the last successful database state. Configure RCON and SFTP values in the local .env file; never commit that file.

Run validation:

~~~cmd
python -m unittest discover -s tests -v
python -m py_compile world_db.py collector.py gaika.py
~~~

Implementation notes and current data limitations: [Database and Collector MVP](docs/architecture/database-collector-mvp.md).


## Quest graph and navigation

The next quest-database milestone is specified in [Quest Graph and Navigation](docs/architecture/quest-graph-and-navigation.md). It separates chapter membership, prerequisite dependencies, visual links, layout metadata and player/team progress. The current MVP stores raw dependency arrays but does not yet expose a validated quest tree or completion-aware route planner.
