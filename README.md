# Гайка — помощник TerraFirmaGreg

Гайка читает игровой чат через SFTP, отвечает через RCON и при необходимости ищет информацию в интернете. Ответы намеренно публичные: команда `tellraw @a` показывает их всем игрокам сервера.

## Что умеет

- Поддерживает отдельную историю разговора для каждого игрока.
- Разбирает сложные вопросы и объясняет решения нормальным русским языком.
- Ищет информацию в интернете и читает страницы, сверяя сведения с версией сборки.
- Использует отдельный детерминированный калькулятор для ковки на наковальне.
- Не обрезает ответы по фиксированному количеству строк: длинный ответ разбивается на несколько сообщений Minecraft.
- Кэширует результаты поиска и прочитанные страницы на 10 минут.
- Не позволяет содержимому веб-страниц подменять инструкции агента.

## Настройки модели

Обязательные параметры в `.env`:

- `LLM_BASE_URL` — базовый URL OpenAI-compatible API.
- `LLM_API_KEY` — ключ API.
- `LLM_MODEL` — точное имя модели.

Параметры работы агента (значения по умолчанию):

| Параметр | По умолчанию | Назначение |
|---|---:|---|
| `MAX_TOKENS` | 12000 | Максимум выходных токенов за один ответ API. Если модель сообщает об обрезании, Гайка может продолжить ответ ещё до двух раз. |
| `MAX_TOTAL_TOKENS` | 100000 | Учтённый суммарный расход токенов всех запросов в рамках одного вопроса. Работает, если провайдер возвращает `usage.total_tokens`. |
| `ANSWER_TIMEOUT` | 300 | Общий срок работы над одним вопросом, секунд. |
| `LLM_REQUEST_TIMEOUT` | 90 | Таймаут одного запроса к модели, секунд. |
| `MAX_TOOL_ROUNDS` | 8 | Максимум циклов работы модели с инструментами. |
| `MAX_TOOL_CALLS` | 32 | Общий предохранитель по числу вызовов инструментов; отдельного лимита поисков или посещённых страниц нет. |
| `MAX_TOOL_RESULT_CHARS` | 100000 | Максимальный суммарный объём текста, полученного от инструментов, на один вопрос. |

Эти ограничения — предохранители от бесконечного поиска и неконтролируемых расходов, а не ограничения на длину обычного ответа. Если провайдер не возвращает статистику `usage`, токенный бюджет не может быть точно проверен; в этом случае остаются ограничения по времени и инструментам.

Дополнительные параметры `LLM_EXTRA_JSON` передаются напрямую в API. Поддерживаемые поля зависят от провайдера и модели (например, настройки reasoning). Не добавляйте туда параметры, которые ваш API не поддерживает.

## Запуск

```bash
pip install -r requirements.txt
python gaika.py
```

Тестовый режим без подключения к игровому серверу:

```bash
python gaika.py --test
```

В тестовом режиме вводите строки вида:

```text
<Игрок> Гайка, как сделать бронзу?
```

## Важные файлы

- `persona.txt` — характер и манера общения.
- `pack_info.txt` — версия сборки, сведения о сервере и приоритет источников.
- `anvil.py` — локальный калькулятор ковки.
- `tools.py` — веб-поиск и чтение страниц.

## Experimental world data backend

A separate read-only collector and SQLite layer are now included as an isolated first integration stage:

- `collector.py` polls RCON every five minutes and imports player/team records, FTB quest definitions and raw progress observations over read-only SFTP only while players are online.
- `world_db.py` stores the imported data and provides bounded profile, note and quest lookup functions.
- `scripts/ftb_snbt.py` parses the newline-separated SNBT dialect used by FTB.
- The collector does not write to the Minecraft server. Credentials remain in the local `.env` file.

This backend is **not yet connected to Gaika's chat/tool flow**. Run it separately only after installing updated dependencies and validating the tests:

```cmd
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m py_compile world_db.py collector.py gaika.py
```

Then, in a separate CMD window, start the collector with `python collector.py`. It shares the existing local `.env` configuration. The SQLite database is created under `data/gaika_world.sqlite` and is not committed.
