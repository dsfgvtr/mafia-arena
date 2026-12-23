# -*- coding: utf-8 -*-
# Локальный клиент: N ботов-игроков против ведущего-бота mafia_master_bot.
# Всё в памяти: заглушки aiogram/telethon, никакого Telegram и сети.
# Цель — гонять исход и отлаживать связку бот+мозг.
#
# Запуск:
#   py arena_local.py [N] [ПАРТИЙ] [--watch] [--seed S]
#     N       игроков (по умолчанию 9)
#     ПАРТИЙ  сколько игр сыграть (по умолчанию 1)
#     --watch показывать события каждой партии (режиссёрский режим)
#     --seed  воспроизводимый расклад
#
# Мозги: LLM_BRAIN=1 — решения принимает языковая модель (см. llm_brain.py).
# Своя нейронка у каждого игрока: LLM_MODELS="auto" — все модели LM Studio
# раздаются по кругу, либо перечисление LLM_MODELS="имя1,имя2".
# Свой характер у каждого: LLM_PERSONAS="пер1|пер2|..." ("off" — отключить).

import os
import sys
import random

import mafia_master_bot as M
import mafia_player as P


# ---------------- Заглушки Telegram-клиентов ----------------

class LocalClient:
    """Замена telethon-клиента: ничего не делает, лишь имитирует интерфейс."""

    def __init__(self, *a, **k):
        self.chats = []

    async def get_dialogs(self, limit=None):
        return []

    async def send_message(self, entity, text):
        pass


class LocalTG:
    """Замена aiogram-бота: сообщения ведущего печатает в консоль (если --watch)."""

    def __init__(self):
        self.handlers = {}
        self.chat_members = {}
        self.watch = "--watch" in sys.argv

    def message_handler(self, *a, **k):
        def deco(fn):
            self.handlers[fn.__name__] = fn
            return fn
        return deco

    async def send_message(self, chat_id, text):
        if self.watch:
            print(text)

    async def send_chat_action(self, chat_id, action):
        pass


class LocalUser:
    def __init__(self, uid, name):
        self.id = uid
        self.first_name = name
        self.is_bot = True


class LocalMessage:
    def __init__(self, chat_id, text, sender_id):
        self.chat = type("Chat", (), {"id": chat_id})()
        self.text = text
        self.from_user = LocalUser(sender_id, f"P{sender_id}")

    async def answer(self, text):
        pass


# ---------------- Хост-среда: вместо Telegram-группы ----------------

class Hub:
    """Комнатная переписка: участники, отложенные голоса/действия, таймеры."""

    def __init__(self):
        self.members = {}
        self.next_id = 1000
        self.messages = []

    def new_user(self, name):
        uid = self.next_id
        self.next_id += 1
        self.members[uid] = name
        return uid

    async def broadcast(self, text):
        pass  # печать делает LocalTG.send_message


class FakePlayer:
    """Каждый бот-игрок получает фейковое соединение вместо реального Telegram."""

    def __init__(self, uid, name, seed):
        self.uid = uid
        self.name = name
        self.seed = seed
        self.msgs = []
        self.reactions = []

    async def send(self, text):
        self.msgs.append(text)

    async def react(self, text):
        self.reactions.append(text)


# ---------------- Игроки с мозгами ----------------

def distribute_models(n):
    """Своя модель каждому игроку (LLM_MODELS):
       "auto" — все модели, загруженные в LM Studio, по кругу;
       "имя1,имя2" — перечисление по кругу;
       пусто — одна модель для всех (как раньше)."""
    raw = os.environ.get("LLM_MODELS", "").strip()
    models = None
    if raw in ("auto", "*"):
        try:
            from llm_brain import available_models
            models = available_models()
        except Exception:
            models = None
    elif raw:
        models = [m.strip() for m in raw.split(",") if m.strip()]
    if not models:
        return [None] * n
    return [models[i % len(models)] for i in range(n)]


def distribute_personas(n):
    """Свой характер каждому игроку (LLM_PERSONAS):
       "пер1|пер2|..." — перечисление по кругу;
       "off" — без характеров (все одинаково сухие);
       пусто — стандартные характеры из llm_brain.DEFAULT_PERSONAS по кругу."""
    raw = os.environ.get("LLM_PERSONAS", "").strip()
    if raw.lower() == "off":
        return [""] * n
    personas = None
    if raw:
        personas = [p.strip() for p in raw.split("|") if p.strip()]
    if not personas:
        try:
            from llm_brain import DEFAULT_PERSONAS
            personas = DEFAULT_PERSONAS
        except Exception:
            personas = []
    if not personas:
        return [""] * n
    return [personas[i % len(personas)] for i in range(n)]


class LocalPlayer:
    def __init__(self, uid, name, seed, model=None, persona=""):
        self.uid = uid
        self.name = name
        self.state = P.GameState()
        self.brain = P.Brain(self.state)
        if os.environ.get("LLM_BRAIN") == "1":
            try:
                from llm_brain import LLMBrain
                # tag = имя игрока: в логах видно, чей это ход; у каждого — своя модель и характер
                self.brain = LLMBrain(self.state, model=model, persona=persona, tag=name)
            except Exception as e:
                print(f"LLM-мозг недоступен ({e}), работаем эвристиками")
        self.seed = seed

    async def decide(self, action, candidates, **kwargs):
        fn = getattr(self.brain, f"decide_{action}", None)
        if fn is None:
            raise ValueError(f"нет метода decide_{action}")
        return await fn(self.name, **kwargs)

    async def talk_line(self, phase, rng, me, day):
        """Короткая реплика для --watch. Отдельный rng: ход партии не меняет."""
        return P.make_talk_line(phase, rng, me, day, seed=rng.random() * 10 ** 6)


# ---------------- Запуск симуляции ----------------

async def run_party(game, players, watch=False, seed=None):
    """Одна партия: пока живы мафия и мирные, крутим ночные/дневные фазы."""
    rng = random.Random(seed)
    talk_rng = random.Random((seed or 0) + 777)
    master = M.MafiaMaster()
    M.game_by_user = {}
    M.game_by_user["ARENA"] = game
    master.active_game = game
    M.bot = LocalTG()
    M.bot.watch = watch
    if watch:
        M.bot.watch = True
    if watch:
        M.watch_enabled = True

    # Подключаем мозги и отслеживаем их состояние
    P.clients = {}
    for uid, player in players.items():
        P.clients[uid] = player
        # Роли уже расставлены выше: game.players[uid].role

    # Заменяем реальных игроков на локальных, подключённых к game
    M.player_by_uid = {uid: player for uid, player in players.items()}

    day = 0
    tie_days = 0
    while True:
        day += 1
        if watch:
            print(f"— 🌃 Ночь {day}. Город засыпает...")
        await M.run_night(game, players_map={uid: players[uid] for uid in game.players})
        alive_after = [p for p in game.players.values() if p.alive]
        maf = [p for p in alive_after if M.is_mafia(p)]
        civ = [p for p in alive_after if not M.is_mafia(p)]
        if not maf or not civ:
            break
        if watch:
            print(f"— 🌅 Утро. Живых: {len(alive_after)} (мафия: {len(maf)}, мирных: {len(civ)})")
        await M.run_day(game, players_map={uid: players[uid] for uid in game.players})
        alive_after = [p for p in game.players.values() if p.alive]
        maf = [p for p in alive_after if M.is_mafia(p)]
        civ = [p for p in alive_after if not M.is_mafia(p)]
        if not maf or not civ:
            break
    return game


# ---------------- Статистика ----------------

def summarize(wins, master):
    """Печатает статистику по всем партиям."""
    total = len(wins)
    if not total:
        print("Нет партий.")
        return
    mafia_wins = sum(1 for w in wins if w == "mafia")
    civ_wins = total - mafia_wins
    print(f"Победы города: {civ_wins} ({100 * civ_wins // total}%)")
    print(f"Победы мафии:  {mafia_wins} ({100 * mafia_wins // total}%)")


async def play_game(n, seed=None, watch=False):
    """Одна партия с нуля: роли, ночи, дни, финал."""
    game = M.Game()
    game.chat_id = "ARENA"
    game.phase = "night"
    game.day = 1
    roles, desc = M.compose_roles(n)
    rng = random.Random(seed)
    rng.shuffle(roles)
    per_player_models = distribute_models(n)
    per_player_personas = distribute_personas(n)
    players = {}
    for i, role in enumerate(roles):
        uid = 1000 + i
        p = M.Player(uid, f"P{i + 1}")
        p.role = role
        game.players[uid] = p
        M.game_by_user[uid] = game
        players[uid] = LocalPlayer(uid, p.name, seed,
                                   model=per_player_models[i],
                                   persona=per_player_personas[i])
    await run_party(game, players, watch=watch, seed=seed)
    # Результат
    alive = [p for p in game.players.values() if p.alive]
    maf_alive = [p for p in alive if M.is_mafia(p)]
    winner = "mafia" if maf_alive else "civ"
    return winner, game


async def main_async(n, parties, watch, seed):
    wins = []
    lengths = []
    M.reset_events()
    for i in range(parties):
        M.reset_events()
        s = None if seed is None else seed + i * 101
        winner, game = await play_game(n, seed=s, watch=watch and (i == 0 or parties == 1))
        wins.append(winner)
        lengths.append(M.day_of(game))
        ev = M.get_events()
        if ev.get("tie_days"):
            M.tie_days_total += ev["tie_days"]
    print(f"=== Локальный клиент: {n} игроков, {parties} партий ===")
    summarize(wins, M)
    if lengths:
        print(f"Средняя длина: {sum(lengths) / len(lengths):.1f} циклов")
    stats = M.get_events()
    print(f"Механики за партии: заглушений {stats.get('mutes', 0)}, "
          f"выстрелов комиссара {stats.get('sheriff_shots', 0)}, "
          f"дней с ничьёй (никого не изгнали) {M.tie_days_total}, "
          f"спасений Счастливчика {stats.get('lucky_saves', 0)}")


def main():
    args = sys.argv[1:]
    n = 9
    parties = 1
    seed = None
    i = 0
    watch = "--watch" in args
    if watch:
        args.remove("--watch")
    while i < len(args):
        if args[i] == "--seed":
            seed = int(args[i + 1])
            i += 2
        elif args[i].isdigit():
            if i == 0:
                n = int(args[i])
            else:
                parties = int(args[i])
            i += 1
        else:
            i += 1
    import asyncio
    asyncio.run(main_async(n, parties, watch, seed))


if __name__ == "__main__":
    main()
