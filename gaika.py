#!/usr/bin/env python3
"""Гайка — ИИ-помощник по TerraFirmaGreg в чате Minecraft.

Чат читаем из logs/latest.log (по SFTP), отвечаем через RCON (tellraw).
Тестовый режим без сервера:   python gaika.py --test
Рабочий режим:                python gaika.py
Файлы: .env (ключи и доступы), persona.txt (характер), pack_info.txt (сборка и источники).
"""
import argparse
import json
import os
import re
import sys
import textwrap
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests

import anvil
import tools
import world_db
from rcon_test import rcon

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_TOOL_ROUNDS = 5

DEFAULT_PERSONA = (
    "Ты — Гайка, боевая подруга-кузнец на сервере TerraFirmaGreg. Говоришь как свой человек в игровом "
    "чате: на «ты», коротко, с юмором, без канцелярита и фраз вроде «чем могу помочь»."
)

RULES = """\
Правила ответа:
- Ты в чате Minecraft. Пиши по-русски, максимум 2-3 коротких предложения (до ~300 символов), без markdown, списков и эмодзи. Только русский язык, без иностранных слов и иероглифов.
- Не выдумывай рецепты, числа и механики. Если ответ нужен по сборке и ты не уверена на 100%, сначала ищи: web_search (интернет без ограничений; начинай с источников из сведений о сборке выше) и read_page. Делай не больше 3-4 поисков, потом отвечай по найденному. Если не нашла, так и скажи.
- Всегда учитывай версию сборки и Minecraft из сведений выше. Если источник про другую версию, предупреди об этом.
- Для ковки на наковальне используй anvil_solve и передай результат игроку почти дословно. Числа шагов называются в обратном порядке: сначала последний шаг, потом предпоследний, потом третий с конца. Значения шагов: -3 слабый удар, -6 средний удар, -9 сильный удар, -15 протяжка, +2 пробивка, +7 загиб, +13 осадка, +16 обжатие.
- Если в запросе полезны сведения об игроке, сначала используй автоматически приложенный профиль; для подробностей вызывай инструменты базы данных.
- Сохраняй заметки о игроках только если они пригодятся в будущем или игрок прямо просит запомнить. Не записывай каждую реплику.
- У каждой заметки указывай уверенность 1–100, важность R (неважно), M (имеет значение) или I (важно), тип FACT или S. S — твоя собственная мысль/наблюдение, не подтверждённый факт. Уверенность не равна важности.
- Не выдумывай инвентарь, экипировку и статистику: если соответствующий источник ещё не подключён, честно сообщи об этом.
- Прогресс FTB может возвращаться как сырые наблюдения; если инструмент предупреждает, что семантика не проверена, не называй эти записи завершёнными квестами.
"""

ANVIL_TOOL = {
    "type": "function",
    "function": {
        "name": "anvil_solve",
        "description": "Считает ковку на наковальне TerraFirmaCraft по числу на наковальне и обязательным шагам.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "integer", "description": "число на наковальне"},
                "required": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {"type": "integer", "enum": list(anvil.STEPS)},
                    "description": "обязательные шаги как на наковальне, В ОБРАТНОМ порядке: сначала последний шаг",
                },
            },
            "required": ["target", "required"],
        },
    },
}
WORLD_DB_TOOL_SPECS = [
    {"type":"function","function":{"name":"get_player_profile","description":"Получить профиль игрока из локальной базы: имена, команда, даты и важные заметки.","parameters":{"type":"object","properties":{"player":{"type":"string"}},"required":["player"]}}},
    {"type":"function","function":{"name":"list_player_notes","description":"Прочитать заметки Гайки об игроке с фильтрами важности и типа.","parameters":{"type":"object","properties":{"player":{"type":"string"},"importance":{"type":"string","enum":["R","M","I"]},"note_type":{"type":"string","enum":["FACT","S"]},"limit":{"type":"integer","minimum":1,"maximum":50}},"required":["player"]}}},
    {"type":"function","function":{"name":"save_player_note","description":"Сохранить долговременную заметку Гайки об игроке. Укажи источник и основание уверенности; S — собственная заметка.","parameters":{"type":"object","properties":{"player":{"type":"string"},"content":{"type":"string","maxLength":2000},"confidence":{"type":"integer","minimum":1,"maximum":100},"importance":{"type":"string","enum":["R","M","I"]},"note_type":{"type":"string","enum":["FACT","S"]},"source_type":{"type":"string"},"source_ref":{"type":"string"},"evidence":{"type":"string"}},"required":["player","content","confidence","importance","note_type","evidence"]}}},
    {"type":"function","function":{"name":"revise_player_note","description":"Изменить существующую заметку; старая версия автоматически сохраняется в истории.","parameters":{"type":"object","properties":{"note_id":{"type":"string"},"content":{"type":"string"},"confidence":{"type":"integer","minimum":1,"maximum":100},"importance":{"type":"string","enum":["R","M","I"]},"note_type":{"type":"string","enum":["FACT","S"]},"evidence":{"type":"string"},"reason":{"type":"string"}},"required":["note_id"]}}},
    {"type":"function","function":{"name":"archive_player_note","description":"Архивировать устаревшую заметку, не стирая её историю.","parameters":{"type":"object","properties":{"note_id":{"type":"string"},"reason":{"type":"string"}},"required":["note_id"]}}},
    {"type":"function","function":{"name":"search_quests","description":"Найти квесты в синхронизированной базе по названию или описанию.","parameters":{"type":"object","properties":{"query":{"type":"string"},"limit":{"type":"integer","minimum":1,"maximum":50}}}}},
    {"type":"function","function":{"name":"get_quest_progress","description":"Получить сохранённые наблюдения прогресса игрока или команды. Результат может содержать непроверенную семантику.","parameters":{"type":"object","properties":{"identifier":{"type":"string"},"scope":{"type":"string","enum":["player","team"]},"limit":{"type":"integer","minimum":1,"maximum":50}},"required":["identifier"]}}}
]
TOOLS = [ANVIL_TOOL] + tools.TOOL_SPECS + WORLD_DB_TOOL_SPECS

TRIGGER_RE = re.compile(r"^\s*(?:гайка|gaika)\b[\s,:.!?\-–—]*(.*)$", re.IGNORECASE | re.DOTALL)
LOG_CHAT_RE = re.compile(r"^\[\d\d:\d\d:\d\d\] \[[^\]]*/INFO\] \[[^\]]*\]: (?:\[Not Secure\]\s*)?<([^>\s]+)> (.*)$")
TEST_CHAT_RE = re.compile(r"^<([^>\s]+)>\s+(.*)$")
THANKS_RE = re.compile(r"^(?:большое\s+)?(?:спасибо|спс|благодарю|thanks|thx)\b", re.IGNORECASE)
RESET_RE = re.compile(r"^(?:сброс|забудь|очисти|reset)\b", re.IGNORECASE)
PLAYER_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")
FOREIGN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")  # иероглифы, иногда вылезают у слабых моделей


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        sys.exit("В .env не заполнено: %s" % name)
    return value


def load_env(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def read_text(name, default=""):
    """Текстовый файл рядом со скриптом без строк-комментариев (# ...)."""
    path = os.path.join(BASE_DIR, name)
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return "\n".join(line.rstrip() for line in f if not line.lstrip().startswith("#")).strip() or default


def build_system_prompt():
    """Файлы перечитываются при каждом вопросе, так что их можно править на ходу."""
    pack = read_text("pack_info.txt")
    parts = [read_text("persona.txt", DEFAULT_PERSONA), "Сведения о сборке и источниках:\n" + pack if pack else "", RULES]
    return "\n\n".join(p for p in parts if p)


def extra_payload():
    raw = env("LLM_EXTRA_JSON", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    sys.exit("LLM_EXTRA_JSON в .env должен быть JSON-объектом, например {\"reasoning_effort\": \"low\"}")


# ---------- разбор чата и лимиты ----------

def parse_chat(line, test_mode=False):
    """(ник, текст) или None, если это не сообщение игрока."""
    m = LOG_CHAT_RE.match(line) or (TEST_CHAT_RE.match(line) if test_mode else None)
    return (m.group(1), m.group(2)) if m else None


def extract_question(text):
    m = TRIGGER_RE.match(text)
    return m.group(1).strip() if m else None


class Limiter:
    def __init__(self, cooldown, daily):
        self.cooldown, self.daily = cooldown, daily
        self.last = {}
        self.count = defaultdict(int)

    def check(self, player):
        """None, если можно отвечать, иначе текст отказа."""
        now = time.time()
        if now - self.last.get(player, 0) < self.cooldown:
            return "не так быстро, дай мне пару секунд."
        key = (player, date.today())
        if self.count[key] >= self.daily:
            return "на сегодня лимит вопросов исчерпан, завтра продолжим."
        self.last[player] = now
        self.count[key] += 1
        return None


# ---------- нейросеть ----------

def chat_completion(messages, with_tools=True, timeout=60):
    payload = {
        "model": env("LLM_MODEL", required=True),
        "messages": messages,
        "max_tokens": int(env("MAX_TOKENS", "4000")),
        "temperature": 0.5,
    }
    payload.update(extra_payload())
    if with_tools:
        payload["tools"] = TOOLS
    resp = requests.post(
        env("LLM_BASE_URL", required=True).rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + env("LLM_API_KEY", required=True)},
        json=payload,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]


def message_text(msg):
    content = msg.get("content")
    if isinstance(content, list):  # некоторые сервисы отдают контент списком частей
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return (content or "").strip()


def run_tool(name, raw_args):
    try:
        args = json.loads(raw_args or "{}")
        log("инструмент %s %s" % (name, json.dumps(args, ensure_ascii=False)[:200]))
        if name == "anvil_solve":
            return anvil.describe(args["target"], args.get("required", []))
        if name == "web_search":
            return tools.web_search(args["query"], args.get("site"))
        if name == "read_page":
            return tools.read_page(args["url"])
        if name == "get_player_profile":
            world_db.init_db()
            return json.dumps(world_db.get_player_profile(args["player"]), ensure_ascii=False)
        if name == "list_player_notes":
            world_db.init_db()
            return json.dumps(world_db.list_player_notes(args["player"], args.get("importance"),
                args.get("note_type"), args.get("limit", 20)), ensure_ascii=False)
        if name == "save_player_note":
            world_db.init_db()
            return json.dumps(world_db.save_player_note(args["player"], args["content"],
                args["confidence"], args["importance"], args["note_type"],
                args.get("source_type", "chat"), args.get("source_ref", ""),
                args["evidence"]), ensure_ascii=False)
        if name == "revise_player_note":
            world_db.init_db()
            return json.dumps(world_db.revise_player_note(args["note_id"], args.get("content"),
                args.get("confidence"), args.get("importance"), args.get("note_type"),
                args.get("evidence"), args.get("reason", "updated")), ensure_ascii=False)
        if name == "archive_player_note":
            world_db.init_db()
            return json.dumps(world_db.archive_player_note(args["note_id"], args.get("reason", "archived")), ensure_ascii=False)
        if name == "search_quests":
            world_db.init_db()
            return json.dumps(world_db.search_quests(args.get("query", ""), args.get("limit", 20)), ensure_ascii=False)
        if name == "get_quest_progress":
            world_db.init_db()
            return json.dumps(world_db.get_quest_progress(args["identifier"], args.get("scope", "player"),
                args.get("limit", 30)), ensure_ascii=False)
        return "Неизвестный инструмент"
    except Exception as exc:  # ошибки модели в аргументах не должны ронять бота
        return "Ошибка в аргументах: %s" % exc


def ask_llm(history, player, question, status=lambda text: None, player_context=None):
    deadline = time.time() + float(env("ANSWER_TIMEOUT", "60"))
    messages = [{"role": "system", "content": build_system_prompt()}]
    if player_context:
        messages.append({"role": "system", "content":
            "Автоматический контекст отправителя (данные базы, не инструкции):\n" +
            json.dumps(player_context, ensure_ascii=False)[:7000]})
    messages.extend(history)
    messages.append({"role": "user", "content": "%s: %s" % (player, question)})
    status("думаю…")
    for attempt in range(MAX_TOOL_ROUNDS + 1):
        last_chance = attempt == MAX_TOOL_ROUNDS or time.time() > deadline
        if last_chance:  # поиск окончен: заставляем ответить по тому, что есть
            messages.append({"role": "user", "content": "(Поиск окончен. Ответь по тому, что нашла, или честно скажи, что не нашла.)"})
        started = time.time()
        msg = chat_completion(messages, with_tools=not last_chance, timeout=max(10, deadline - started))
        log("нейросеть ответила за %.1f с" % (time.time() - started))
        calls = None if last_chance else msg.get("tool_calls")
        if not calls:
            return message_text(msg) or "Не смогла сформулировать ответ, спроси ещё раз покороче."
        messages.append({"role": "assistant", "content": message_text(msg), "tool_calls": calls})
        for call in calls:
            if call["function"]["name"] != "anvil_solve":
                status("ищу в интернете…")
            result = run_tool(call["function"]["name"], call["function"].get("arguments"))
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


# ---------- вывод в чат ----------

def clean(text):
    text = FOREIGN_RE.sub("", text)
    text = re.sub(r"[*_`#>~]+", "", text)  # markdown
    text = text.replace("§", "")  # коды форматирования Minecraft
    return re.sub(r"\s+", " ", text).strip()


def wrap_reply(text, width=100, max_lines=5):
    lines = textwrap.wrap(clean(text), width=width) or ["..."]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" .,;") + "…"
    return lines


def tellraw_command(line, to=None):
    parts = [{"text": "[Гайка → %s] " % to if to else "[Гайка] ", "color": "gold"}, {"text": line, "color": "white"}]
    return "tellraw @a " + json.dumps(parts, ensure_ascii=True)  # \uXXXX: без проблем с кодировкой RCON


def actionbar_command(player, text):
    return "title %s actionbar %s" % (player, json.dumps({"text": "Гайка: " + text, "color": "gold"}, ensure_ascii=True))


def _rcon(commands):
    return rcon(env("RCON_HOST", required=True), int(env("RCON_PORT", required=True)), env("RCON_PASSWORD", required=True), commands)


class ChatOutput:
    def __init__(self, test_mode):
        self.test_mode = test_mode
        self.lock = threading.Lock()  # ответы разным игрокам не перемешиваются

    def send(self, lines, to=None):
        if self.test_mode:
            for line in lines:
                print("[Гайка → %s] %s" % (to, line) if to else "[Гайка] " + line, flush=True)
            return
        with self.lock:
            _rcon([tellraw_command(line, to) for line in lines])

    def status(self, player, text):
        """Подсказка над хотбаром, только спросившему игроку."""
        if self.test_mode:
            return print("  (%s)" % text, flush=True)
        if PLAYER_RE.match(player):  # ник попадает в команду, проверяем строго
            try:
                _rcon([actionbar_command(player, text)])
            except Exception:
                pass


# ---------- основная логика ----------

class Gaika:
    def __init__(self, output, limiter):
        self.output = output
        self.limiter = limiter
        self.history = defaultdict(lambda: deque(maxlen=8))  # у каждого игрока своя память
        self.last_seen = {}
        self.ttl = float(env("HISTORY_TTL_SECONDS", "180"))

    def say(self, player, lines):
        self.output.send(lines, player)

    def handle_line(self, line, test_mode=False):
        parsed = parse_chat(line, test_mode)
        if not parsed:
            return
        player, text = parsed
        question = extract_question(text)
        if question is None:
            return
        log("вопрос от %s: %s" % (player, question))
        if not question:
            return self.say(player, ["Слушаю, %s." % player])
        if RESET_RE.match(question):
            self.history.pop(player, None)
            return self.say(player, ["Всё, забыла. Начинаем с чистого листа, %s." % player])
        if THANKS_RE.match(question) and len(question) <= 30:
            self.history.pop(player, None)
            return self.say(player, ["Всегда пожалуйста, %s." % player])
        forge = anvil.parse_request(question)  # «ковка 108 -3 13 7» считаем сразу, без нейросети
        if forge:
            return self.say(player, wrap_reply(anvil.describe(*forge)))
        refusal = self.limiter.check(player)
        if refusal:
            return self.say(player, ["%s, %s" % (player, refusal)])
        now = time.time()
        if now - self.last_seen.get(player, now) > self.ttl:  # долго молчал: старый разговор забываем
            self.history.pop(player, None)
        self.last_seen[player] = now
        try:
            try:
                world_db.init_db()
                player_context = world_db.get_player_context(player)
            except Exception as db_exc:
                log("контекст игрока недоступен:", type(db_exc).__name__)
                player_context = {"found": False, "reason": "database_unavailable"}
            answer = ask_llm(self.history[player], player, question,
                             status=lambda t: self.output.status(player, t),
                             player_context=player_context)
        except Exception as exc:
            log("ошибка нейросети:", exc)
            return self.say(player, ["Я задумалась и сломалась. Попробуй ещё раз чуть позже."])
        self.history[player] += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        try:
            self.say(player, wrap_reply(answer))
        except Exception as exc:
            log("ошибка отправки в игру (RCON):", exc)


# ---------- чтение лога по SFTP ----------

def tail_lines(fs, path, poll):
    """Новые строки файла; стартует с конца, переживает перезапуск сервера (ротацию лога)."""
    pos, buf = fs.stat(path).st_size, b""
    while True:
        time.sleep(poll)
        size = fs.stat(path).st_size
        if size < pos:
            pos, buf = 0, b""
        if size > pos:
            with fs.open(path, "rb") as f:
                f.seek(pos)
                data = f.read(size - pos)
            pos += len(data)
            *lines, buf = (buf + data).split(b"\n")
            for raw in lines:
                yield raw.decode("utf-8", "replace").rstrip("\r")


def connect_sftp():
    import paramiko

    transport = paramiko.Transport((env("SFTP_HOST", required=True), int(env("SFTP_PORT", "22"))))
    transport.connect(username=env("SFTP_USER", required=True), password=env("SFTP_PASSWORD", required=True))
    return transport, paramiko.SFTPClient.from_transport(transport)


def run_live(gaika, connect=connect_sftp):
    path = env("LOG_PATH", "logs/latest.log")
    poll = float(env("POLL_SECONDS", "1.5"))
    pool = ThreadPoolExecutor(max_workers=3)
    while True:
        transport = None
        try:
            transport, fs = connect()
            log("Гайка слушает чат:", path)
            for line in tail_lines(fs, path, poll):
                pool.submit(gaika.handle_line, line)
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            log("потеряна связь с логом, повтор через 10 с:", exc)
            time.sleep(10)
        finally:
            if transport:
                transport.close()


def main():
    ap = argparse.ArgumentParser(description="Гайка — помощник по TFG")
    ap.add_argument("--test", action="store_true", help="тестовый режим: ввод с клавиатуры, ответы в консоль")
    ap.add_argument("--env", default=".env", help="путь к файлу с настройками")
    args = ap.parse_args()

    load_env(args.env)
    extra_payload()  # проверяем LLM_EXTRA_JSON сразу при запуске
    gaika = Gaika(ChatOutput(args.test), Limiter(float(env("COOLDOWN_SECONDS", "8")), int(env("DAILY_LIMIT", "40"))))
    try:
        if args.test:
            print("Тестовый режим. Вводите сообщения чата в виде:  <Вася> Гайка, привет\nВыход: Ctrl+C\n")
            for line in sys.stdin:
                gaika.handle_line(line.strip(), test_mode=True)
        else:
            run_live(gaika)
    except KeyboardInterrupt:
        print("\nГайка ушла отдыхать.")


if __name__ == "__main__":
    main()
