# -*- coding: utf-8 -*-
# Юзер-бот-игрок для изолированной арены мафии (этап 2, скелет).
#
# Установка:   pip install "telethon>=1.34"
# Запуск:      python mafia_player.py
#
# Настройка (всё вводится только у тебя на машине):
# 1) Зайди на my.telegram.org -> API development tools -> получи API_ID и API_HASH.
# 2) Впиши их ниже, вместе с номером аккаунта игрока.
# 3) Впиши ID игровой группы и ID бота-ведущего (узнать ID можно через @userinfobot,
#    переслав ему сообщение из группы, или в самом ведущем /status).
# 4) Первый запуск: Telethon попросит код из Telegram и создаст файл сессии.
#
# Мозги: по умолчанию Brain v1 (эвристики, без рандома в первые два дня голосования,
# рандом только в крит). С LLM_BRAIN=1 решения принимает языковая модель (llm_brain.py:
# подмешивается конспект из lessons/lessons.json; эвристики остаются страховкой).
# Режим «прораб» (ANNOUNCE_ACTIONS): перед нажатием кнопки бот пишет, что сделает
# (голосование/лечение/проверка/защита...), и ждёт «стоп» от владельца (P_OWNER_ID).

import asyncio
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field

from telethon import TelegramClient, events

# ---------------- Конфиг игрока ----------------
# Всё задаётся переменными окружения (удобно для запуска нескольких игроков):
#   P_API_ID, P_API_HASH, P_PHONE, P_SESSION, P_GAME_CHAT_ID, P_MASTER_BOT_ID
#   P_SESSION=player1 ../mafia_player.py  — по одному процессу на каждый аккаунт.
API_ID = int(os.environ.get("P_API_ID", "0") or 0)
API_HASH = os.environ.get("P_API_HASH", "")
PHONE = os.environ.get("P_PHONE", "")
SESSION = os.environ.get("P_SESSION", "player1")

GAME_CHAT_ID = int(os.environ.get("P_GAME_CHAT_ID", "0") or 0)   # группа-арена (напр. -100...)
MASTER_BOT_ID = int(os.environ.get("P_MASTER_BOT_ID", "0") or 0)  # числовой ID бота-ведущего

# --- Режим «прораб» (21.12): бот объявляет ход ПЕРЕД нажатием кнопки ---
#   ANNOUNCE_ACTIONS — какие действия объявлять (через запятую):
#     vote (голосование), heal (доктор), check (комиссар), protect (адвокат),
#     mute (любовница), visit (бомж), kill (Дон), mkill (маньяк).
#     Осторожно: объявление мафиозных ходов (kill/mute) раскрывает мафию, если
#     в арене есть живые соперники. В приватной песочнице Арсения — можно всё.
#   ANNOUNCE_CHAT=dm|group|console — куда писать объявление: личка владельцу,
#     группа арены или просто в терминал. В console-режиме «стоп» набирается
#     в том же терминале; P_OWNER_ID не нужен.
#   ANNOUNCE_VETO_SEC — сколько секунд ждать «стоп» от владельца; 0 = без ожидания.
#   P_OWNER_ID — числовой ID аккаунта Арсения (узнать через @userinfobot).
ANNOUNCE_ACTIONS = {a.strip() for a in os.environ.get(
    "ANNOUNCE_ACTIONS", "vote,heal,check,protect").split(",") if a.strip()}
ANNOUNCE_CHAT_MODE = os.environ.get("ANNOUNCE_CHAT", "group")
ANNOUNCE_VETO_SEC = float(os.environ.get("ANNOUNCE_VETO_SEC", "10"))
OWNER_ID = int(os.environ.get("P_OWNER_ID", "0") or 0)
VETO_FLAG = {"veto": False}   # флаг вето: выставляется сообщением «стоп» от владельца

# ---------------- Состояние игры ----------------

@dataclass
class GameState:
    phase: str = "unknown"        # lobby | night | day | ended
    day: int = 0
    my_role: str = None           # don | mafia | commissar | doctor | civilian
    alive: list = field(default_factory=list)   # имена живых из сообщений ведущего
    composition: dict = field(default_factory=dict)  # мафия/комиссар/доктор/мирные из «Состав:»
    dead_mafia: int = 0           # сколько мафии уже убито (по объявлениям ведущего)
    check_result_known: dict = field(default_factory=dict)  # имя -> "мафиози"/"мирный"
    allies: list = field(default_factory=list)   # союзники по мафии (Дон/Мафия/Адвокат)
    known_killers: dict = field(default_factory=dict)  # имя -> "убийца" (из докладов Бомжа)
    adv_targets: dict = field(default_factory=dict)    # имя -> сколько раз адвокат его защищал
    accusations: dict = field(default_factory=dict)  # имя -> количество обвинений за день
    activity: dict = field(default_factory=dict)     # имя -> количество сообщений за день
    votes_seen: dict = field(default_factory=dict)   # имя голосующего -> имя цели
    claims: dict = field(default_factory=dict)       # имя -> публично раскрытая роль (/claim)

    def mafia_alive(self) -> int:
        base = self.composition.get("mafia", 1) - self.dead_mafia
        return max(base, 1) if self.alive else 0

    def civ_alive(self) -> int:
        # маньяк — одиночка: в подсчёте мирных не участвует
        solo = 1 if self.composition.get("maniac") else 0
        return max(len(self.alive) - self.mafia_alive() - solo, 0)

    def crit(self) -> bool:
        """Крит: мафии на одного меньше мирных (2-3, 3-4...). Одиночки не считаются."""
        m, c = self.mafia_alive(), self.civ_alive()
        return m > 0 and c - m <= 1


ROLE_MAP = {
    "Дон": "don",
    "Мафия": "mafia",
    "Адвокат": "advocate",
    "Комиссар": "commissar",
    "Доктор": "doctor",
    "Бомж": "bomzh",
    "Любовница": "mistress",
    "Счастливчик": "lucky",
    "Шпион": "spy",
    "Маньяк": "maniac",
    "Мирный житель": "civilian",
}
MAFIA_ROLES = {"Дон", "Мафия", "Адвокат"}  # мафия-фракция для подсчёта крита

DEATH_RE = re.compile(r"Ночью погибли")
LYNCH_RE = re.compile(r"Город изгоняет (.+?)\. Роль: (.+?)\.")
NIGHT_RE = re.compile(r"Ночь (\d+)\.")
DAY_RE = re.compile(r"День (\d+)\.\s*Живы: (.+?)\s*\n")
CHECK_MAFIA_RE = re.compile(r"Проверка: цель — мафиози")
CHECK_CLEAR_RE = re.compile(r"Проверка: цель — мирный житель")


def parse_master_text(text: str):
    """Парсер сообщений ведущего. Возвращает (тип, payload) или (None, None)."""
    m = NIGHT_RE.search(text)
    if m:
        return "night", int(m.group(1))
    m = DAY_RE.search(text)
    if m:
        names = [n.strip().rstrip(".") for n in m.group(2).split(",")]
        return "day", {"day": int(m.group(1)), "alive": names}
    if DEATH_RE.search(text):
        # Формат ведущего: «Ночью погибли: X (роль: Роль, убит кто), Y (роль: ...).
        # первый сегмент: «…Ночью погибли: @u5», последующие: «…), @u8»
        deaths = []
        segments = text.split("(роль:")
        for seg, nxt in zip(segments, segments[1:]):
            tail = seg.split(")")[-1]
            name = tail.split(":")[-1].strip().strip(", ").strip()
            role = nxt.split(")")[0].split(",")[0].strip()
            if name and role:
                deaths.append({"who": name, "role": role})
        if deaths:
            return "death", deaths
    m = LYNCH_RE.search(text)
    if m:
        return "lynch", {"who": m.group(1), "role": m.group(2)}
    if "доктор спас жертву" in text:
        return "no_death", None
    if "Голоса разделились" in text:
        return "tie", None
    if "Новая игра в мафию" in text:
        return "new_game", None
    if "Роли разданы" in text:
        m = re.search(
            r"Состав: (\d+) мафия \(с Доном(?: и Адвокатом)?\), (\d+) комиссар, (\d+) доктор"
            r"(?:, (\d+) бомж)?(?:, (\d+) любовница)?(?:, (\d+) счастливчик)?(?:, (\d+) шпион)?(?:, (\d+) маньяк)?, (\d+) мирных",
            text,
        )
        if m:
            return "roles_dealt", {
                "mafia": int(m.group(1)),
                "commissar": int(m.group(2)),
                "doctor": int(m.group(3)),
                "bomzh": int(m.group(4) or 0),
                "mistress": int(m.group(5) or 0),
                "lucky": int(m.group(6) or 0),
                "spy": int(m.group(7) or 0),
                "maniac": int(m.group(8) or 0),
                "civilian": int(m.group(9)),
            }
        return "roles_dealt", None
    m = re.search(r"к (.+?) приходил(?:\(и\))? (.+?) — это убийца", text)
    if m:
        return "bomzh_report", {"victim": m.group(1), "killer": m.group(2)}
    m = re.search(r"Адвокат готовил документы для: (.+)", text)
    if m:
        return "spy_report", {"adv_target": m.group(1).strip()}
    m = re.search(r"(.+?) публично раскрылся: (.+)", text)
    if m:
        return "claim", {"who": m.group(1).strip().lstrip("📣 ").strip(), "role": m.group(2).strip().rstrip(".")}
    if "Победа мирных жителей" in text or "Победа мафии" in text:
        return "ended", None
    return None, None


def parse_role_dm(text: str):
    """Роль в личке: '🎭 Твоя роль: <b>Дон</b>' -> 'don' (или None)."""
    m = re.search(r"Твоя роль: (.+?)\n", text)
    if not m:
        return None
    name = m.group(1).replace("<b>", "").replace("</b>", "").strip()
    return ROLE_MAP.get(name)


def parse_check_dm(text: str):
    if CHECK_MAFIA_RE.search(text):
        return "mafia"
    if CHECK_CLEAR_RE.search(text):
        return "civilian"
    return None


def parse_allies_dm(text: str):
    """Список союзников в личке: '🤝 Твои союзники: @a, @b' -> список или None."""
    m = re.search(r"Твои союзники: (.+)", text)
    if not m:
        return None
    return [x.strip() for x in m.group(1).split(",")]


def parse_spy_dm(text: str):
    """Доклад шпиону от ведущего: '🤵 <b>Доклад шпиона (ночь N)</b>: ...'"""
    return "Доклад шпиона" in text


# ---------------- Мозги игрока (v1, эвристики) ----------------

class Brain:
    """Точка подключения LLM: методы decide_* заменяются на запросы к модели."""

    def __init__(self, state: GameState):
        self.state = state

    def names(self) -> list:
        return list(self.state.alive)

    def others(self, me: str) -> list:
        return [n for n in self.names() if n != me]

    # --- ночные решения (async: LLM-мозг делает сетевой запрос без блокировки) ---
    async def decide_kill(self, me: str) -> str:
        """Дон: убираем самого активного подозрительного мирного (не рандом)."""
        candidates = self.others(me)
        if not candidates:
            return None
        return max(candidates, key=lambda n: self.state.activity.get(n, 0))

    async def decide_mkill(self, me: str) -> str:
        """Маньяк: убивает любого, кроме себя; не бьём по уже вскрытым мирным ролям."""
        candidates = [n for n in self.others(me)
                      if n not in self.state.check_result_known]
        if not candidates:
            candidates = self.others(me)
        if not candidates:
            return None
        return max(candidates, key=lambda n: self.state.activity.get(n, 0))

    async def decide_visit(self, me: str) -> str:
        """Бомж: открытый Комиссар — приоритет; иначе к самому активному."""
        opened_com = [n for n, r in self.state.claims.items() if r == "Комиссар" and n in self.names()]
        candidates = opened_com or self.others(me)
        if not candidates:
            return None
        return max(candidates, key=lambda n: self.state.activity.get(n, 0))

    async def decide_mute(self, me: str) -> str:
        """Любовница: открытый Дон — обязана; открытых мирных глушить нельзя."""
        opened_don = [n for n, r in self.state.claims.items() if r == "Дон" and n in self.names()]
        if opened_don:
            return opened_don[0]
        known = [n for n in self.state.known_killers if n in self.names()]
        if known:
            return known[0]  # открытый Дон/убийца — заглушение его действий это приоритет
        opened_peaceful = {
            n for n, r in self.state.claims.items()
            if r in ("Комиссар", "Доктор", "Бомж", "Счастливчик", "Мирный житель") and n in self.names()
        }
        candidates = [n for n in self.others(me) if n not in opened_peaceful] or self.others(me)
        if not candidates:
            return None
        return max(candidates, key=lambda n: self.state.activity.get(n, 0))

    async def decide_protect(self, me: str) -> str:
        """Адвокат: защищаем найденную комиссаром мафию (если жива), иначе союзника."""
        red = next((n for n, res in self.state.check_result_known.items()
                    if res == "мафиози" and n in self.names()), None)
        if red:
            return red
        allies = [n for n in self.state.allies if n in self.names() and n != me]
        if allies:
            return allies[0]
        return me if me in self.names() else None

    async def decide_check(self, me: str) -> str:
        """Комиссар: первый непроверенный игрок (без рандома)."""
        candidates = self.others(me)
        for n in candidates:
            if n not in self.state.check_result_known:
                return n
        return candidates[0] if candidates else None

    async def decide_shoot(self, me: str) -> str:
        """Выстрел комиссара: сначала проверенная мафия, иначе самый активный."""
        red = next((n for n, res in self.state.check_result_known.items()
                    if res == "мафиози" and n in self.names()), None)
        if red:
            return red
        candidates = self.others(me)
        if not candidates:
            return None
        return max(candidates, key=lambda n: self.state.activity.get(n, 0))

    async def decide_tiebreak(self, me: str, candidates: list) -> str:
        """Решающий голос Дона: среди кандидатов выбираем не-мафию (без рандома)."""
        if not candidates:
            return None
        non_allies = [c for c in candidates if c not in self.state.allies and c != me]
        pool = non_allies or candidates
        return max(pool, key=lambda n: self.state.accusations.get(n, 0) + self.state.activity.get(n, 0))

    async def decide_heal(self, me: str) -> str:
        """Доктор: открытый Комиссар — приоритет, иначе лечим себя."""
        opened_com = [n for n, r in self.state.claims.items() if r == "Комиссар" and n in self.names()]
        if opened_com:
            return opened_com[0]
        return me

    # --- дневное решение ---
    async def decide_vote(self, me: str, day: int, mafia_alive: int, civ_alive: int) -> str:
        candidates = self.others(me)
        if not candidates:
            return None
        known_mafia = [n for n in candidates if self.state.check_result_known.get(n) == "мафиози"]
        if known_mafia:
            return known_mafia[0]
        if self.state.crit():
            return random.choice(candidates)  # крит: рандом разрешён
        # без рандома: голосуем против самого активного обвинителя
        return max(candidates, key=lambda n: self.state.accusations.get(n, 0))


# ---------------- Телеграм-клиент ----------------

client = None  # создаётся в main() после проверки конфига
state = GameState()
brain = Brain(state)
ME_NAME = None  # заполнится из аккаунта


# ---------------- Режим «прораб»: объявление ходов ----------------

ACTION_LABELS = {
    "kill": "ночь: жертва (Дон)",
    "mkill": "ночь: жертва (маньяк)",
    "visit": "ночь: визит (бомж)",
    "mute": "ночь: глушим",
    "protect": "ночь: защита (адвокат)",
    "check": "ночь: проверка (комиссар)",
    "shoot": "ночь: выстрел (комиссар)",
    "tiebreak": "решающий голос (Дон)",
    "heal": "ночь: лечение (доктор)",
    "vote": "голосование",
}


def announce_wanted(key: str) -> bool:
    return key in ANNOUNCE_ACTIONS and client is not None


async def announce_action(key: str, target: str) -> bool:
    """Объявляет ход и ждёт «стоп» от владельца. True — жми кнопку, False — отмена."""
    label = ACTION_LABELS.get(key, key)
    if ANNOUNCE_CHAT_MODE == "console":
        print(f"🤖 Прораб: {label} → {target}", flush=True)
    else:
        chat = OWNER_ID if (ANNOUNCE_CHAT_MODE == "dm" and OWNER_ID) else GAME_CHAT_ID
        try:
            await client.send_message(chat, f"🤖 Прораб: {label} → {target}")
        except Exception as e:
            print("[announce] не отправилось:", e)
    if ANNOUNCE_VETO_SEC <= 0:
        return True
    if ANNOUNCE_CHAT_MODE != "console" and not OWNER_ID:
        return True
    # Ожидание вето через флаг (без asyncio.Event — тот привязывается к циклу
    # и ломается, если цикл пересоздаётся; флаг работает всегда).
    VETO_FLAG["veto"] = False
    deadline = time.monotonic() + ANNOUNCE_VETO_SEC
    while time.monotonic() < deadline:
        await asyncio.sleep(min(0.1, max(deadline - time.monotonic(), 0.01)))
        if VETO_FLAG["veto"]:
            print(f"[announce] ход «{label} → {target}» отменён владельцем")
            return False
    return True


def _console_veto_thread():
    """Читает терминал: строка «стоп» ставит флаг вето (для ANNOUNCE_CHAT=console)."""
    try:
        for line in sys.stdin:
            if line.strip().lower() == "стоп":
                VETO_FLAG["veto"] = True
                print("[прораб] вето получено — отменяю текущий ход (если он ещё в окне ожидания)",
                      flush=True)
    except OSError:
        pass  # нет терминала (запуск в фоне) — вето из консоли недоступно


def register(client: TelegramClient):
    veto_chats = [GAME_CHAT_ID] + ([OWNER_ID] if OWNER_ID else [])

    @client.on(events.NewMessage(chats=veto_chats))
    async def on_veto(event):
        if OWNER_ID and event.message.sender_id != OWNER_ID:
            return
        if (event.raw_text or "").strip().lower() == "стоп":
            VETO_FLAG["veto"] = True
    @client.on(events.NewMessage(chats=GAME_CHAT_ID, from_=MASTER_BOT_ID))
    async def on_master_chat(event):
        kind, payload = parse_master_text(event.raw_text or event.message.message)
        if kind == "night":
            state.phase, state.day = "night", payload
            state.accusations, state.activity, state.votes_seen = {}, {}, {}
        elif kind == "day":
            state.phase = "day"
            state.day = payload["day"]
            state.alive = payload["alive"]
            await asyncio.sleep(random.uniform(4, 12))  # живая задержка ответа
            await make_vote(event)
        elif kind in ("death", "lynch"):
            items = payload if isinstance(payload, list) else [payload]
            for d in items:
                state.alive = [n for n in state.alive if n != d["who"]]
                if d["role"] in MAFIA_ROLES:
                    state.dead_mafia += 1
        elif kind == "claim":
            state.claims[payload["who"]] = payload["role"]
        elif kind == "ended":
            state.phase = "ended"
        elif kind == "bomzh_report":
            # город узнал убийцу — запоминаем (днём под подозрение, ночью Любовница глушит)
            for name in re.split(r",\s*", payload["killer"]):
                state.known_killers[name.strip()] = "убийца"
        elif kind == "spy_report" and payload:
            state.adv_targets[payload["adv_target"]] = state.adv_targets.get(payload["adv_target"], 0) + 1
        elif kind == "roles_dealt" and payload:
            state.composition = payload
    @client.on(events.NewMessage(chats=GAME_CHAT_ID))
    async def on_any_chat(event):
        """Счётчик активности и обвинений за день (для эвристик)."""
        if state.phase != "day" or event.message.sender_id == MASTER_BOT_ID:
            return
        sender = await event.get_sender()
        name = f"@{sender.username}" if sender.username else sender.first_name
        state.activity[name] = state.activity.get(name, 0) + 1
        for other in state.alive:
            if other != name and other.split("@")[-1] in (event.raw_text or ""):
                state.accusations[other] = state.accusations.get(other, 0) + 1

    @client.on(events.NewMessage(chats=MASTER_BOT_ID))
    async def on_master_dm(event):
        text = event.raw_text or event.message.message
        role = parse_role_dm(text)
        if role:
            state.my_role = role
            return
        check = parse_check_dm(text)
        if check:
            # результат последней проверки (кого проверяли — знаем сами из истории решений)
            return
        allies = parse_allies_dm(text)
        if allies is not None:
            state.allies = allies
            return
        if parse_spy_dm(text):
            # шпион публикует доклад мафии в общий чат — его задача по правилам
            await client.send_message(GAME_CHAT_ID, text)
            return
        if "Доклад Бомжа" in text:
            # бомж публикует доклад в общий чат — его задача по правилам
            await client.send_message(GAME_CHAT_ID, text)
            return
        # Ночные действия: кнопки в личке ведущего
        buttons = event.message.buttons
        if not buttons:
            return
        flat = [b for row in buttons for b in row]
        action_key = None
        if "Ночь: выбери жертву" in text:
            action_key = "kill"
            target_name = await brain.decide_kill(ME_NAME)
        elif "Ночь: кто твоя жертва" in text:
            action_key = "mkill"
            target_name = await brain.decide_mkill(ME_NAME)
        elif "Ночь: к кому идём" in text:
            action_key = "visit"
            target_name = await brain.decide_visit(ME_NAME)
        elif "Ночь: кого глушим" in text:
            action_key = "mute"
            target_name = await brain.decide_mute(ME_NAME)
        elif "Ночь: кому готовим документы" in text:
            action_key = "protect"
            target_name = await brain.decide_protect(ME_NAME)
        elif "Ночь: кого проверяем" in text:
            action_key = "check"
            target_name = await brain.decide_check(ME_NAME)
        elif "Ночь: можешь выстрелить" in text:
            action_key = "shoot"
            target_name = await brain.decide_shoot(ME_NAME)
        elif "Решающий голос" in text:
            action_key = "tiebreak"
            candidates = [b.text for row in buttons for b in row]
            target_name = await brain.decide_tiebreak(ME_NAME, candidates)
        elif "Ночь: кого лечим" in text:
            action_key = "heal"
            target_name = await brain.decide_heal(ME_NAME)
        else:
            return
        if target_name is None:
            for b in flat:
                if "Пропустить" in b.text:
                    return await b.click()
            return
        if action_key and announce_wanted(action_key):
            if not await announce_action(action_key, target_name):
                for b in flat:
                    if "Пропустить" in b.text:
                        return await b.click()
                return
        for b in flat:
            if b.text == target_name:
                await b.click()
                return


async def make_vote(event):
    """День: выбираем цель и жмём кнопку голосования в сообщении ведущего."""
    target = await brain.decide_vote(ME_NAME, state.day, state.mafia_alive(), state.civ_alive())
    if target is None:
        return
    if announce_wanted("vote"):
        if not await announce_action("vote", target):
            return
    for row in event.message.buttons or []:
        for b in row:
            if b.text == target:
                await b.click()
                return


async def main():
    global client, ME_NAME, brain
    if not API_ID or not API_HASH:
        raise SystemExit("Задай P_API_ID и P_API_HASH (my.telegram.org -> API development tools).")
    if not GAME_CHAT_ID or not MASTER_BOT_ID:
        raise SystemExit("Задай P_GAME_CHAT_ID (группа-арена) и P_MASTER_BOT_ID (ведущий).")
    if ANNOUNCE_CHAT_MODE == "console":
        threading.Thread(target=_console_veto_thread, daemon=True).start()
    if os.environ.get("LLM_BRAIN") == "1":
        try:
            from llm_brain import LLMBrain
            brain = LLMBrain(state)
            print(f"Мозг: LLM ({os.environ.get('AI_MODEL', '') or 'yandexgpt-5.1'})")
        except Exception as e:
            brain = Brain(state)
            print("LLM-мозг недоступен, работаем эвристиками:", e)
    client = TelegramClient(SESSION, API_ID, API_HASH)
    register(client)
    await client.start(phone=PHONE)
    me = await client.get_me()
    ME_NAME = f"@{me.username}" if me.username else me.first_name
    print(f"Игрок {ME_NAME} в игре.")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
