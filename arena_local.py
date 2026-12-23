# -*- coding: utf-8 -*-
"""Локальный «клиент ТГ» для арены мафии.

Тот же ведущий (mafia_master_bot.py), но вместо Telegram — эмуляция чата:
общий чат и лички в памяти, кнопки работают как callback-и. Игроками управляют
мозги из mafia_player.Brain (те же эвристики, что у юзер-ботов). Всё офлайн:
aiogram и telethon подменяются заглушками, токены и аккаунты не нужны.

Запуск:
    python3 arena_local.py [игроков=9] [партий=30] [--verbose] [--watch]
    --watch: режиссёрский режим — ночные действия, реплики и голоса в консоли.

Своя нейронка у каждого игрока (при LLM_BRAIN=1):
    LLM_MODELS="auto" — все модели LM Studio раздаются игрокам по кругу,
    либо перечисление LLM_MODELS="имя1,имя2" (пусто — одна модель для всех).
    LLM_PERSONAS="пер1|пер2|..." — свой характер у каждого ("off" — отключить;
    по умолчанию стандартные характеры из llm_brain.DEFAULT_PERSONAS).
"""
import asyncio
import os
import random
import re
import sys
import types


# Режиссёрский режим (--watch): показывать в консоли ночные действия и голоса.
WATCH = False
ACT_RU = {"kill": "убийство", "mkill": "убийство", "heal": "лечение", "mute": "заглушение",
          "visit": "визит", "protect": "защита", "check": "проверка", "shoot": "выстрел"}


# ---------------- Заглушки aiogram и telethon (модули без реальных пакетов) ----------------

def _module(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


def _stub_packages():
    def _not_implemented(*a, **kw):
        raise RuntimeError("Реальный Telegram недоступен: это офлайн-заглушка")

    class _F:
        def __call__(self, *a, **kw):
            return _F()

        def __getattr__(self, item):
            return _F()

    class _Stub:
        def __init__(self, *a, **kw):
            pass

        def __getattr__(self, item):
            return _F()

        def __call__(self, *a, **kw):
            return _Stub()

    class _Router(_Stub):
        def message(self, *a, **kw):
            return lambda f: f

        def callback_query(self, *a, **kw):
            return lambda f: f

        def pre_checkout_query(self, *a, **kw):
            return lambda f: f

    aiogram = _module("aiogram")
    aiogram.Bot = _Stub
    aiogram.Dispatcher = _Router
    aiogram.Router = _Router
    aiogram.F = _F()
    enums = _module("aiogram.enums")
    enums.ChatType = types.SimpleNamespace(PRIVATE="private", GROUP="group", SUPERGROUP="supergroup")
    enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    client_default = _module("aiogram.client.default")
    client_default.DefaultBotProperties = _Stub
    filters = _module("aiogram.filters")
    filters.Command = _Stub()
    filters.CommandStart = _Stub()
    methods = _module("aiogram.methods")
    methods.SendInvoice = _Stub
    methods.GetAvailableGifts = _Stub
    methods.GetMyStarBalance = _Stub
    methods.SendGift = _Stub
    types_ = _module("aiogram.types")
    types_.InlineKeyboardButton = type("InlineKeyboardButton", (), {
        "__init__": lambda self, text=None, callback_data=None, **kw:
            setattr(self, "text", text) or setattr(self, "callback_data", callback_data),
    })
    types_.InlineKeyboardMarkup = type("InlineKeyboardMarkup", (), {
        "__init__": lambda self, inline_keyboard=None, **kw:
            setattr(self, "inline_keyboard", inline_keyboard or []),
    })
    types_.LabeledPrice = _Stub
    types_.Message = _Stub
    types_.PreCheckoutQuery = _Stub
    types_.CallbackQuery = _Stub
    telethon = _module("telethon")
    telethon.TelegramClient = _Stub
    telethon.events = types.SimpleNamespace(NewMessage=lambda **kw: lambda f: f)
    sys.modules["telethon"].errors = types.SimpleNamespace(RPCError=RuntimeError)
    errors = _module("telethon.errors", RPCError=RuntimeError)
    sys.modules["telethon.errors"] = errors
    return None


_stub_packages()

HERE = __import__("os").path.dirname(__file__)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mafia_master_bot as M   # noqa: E402
import mafia_player as P       # noqa: E402

GAME_CHAT_ID = -900000000

# В локальном клиенте награды и таблица лидеров не нужны — отключаем
M.record_win = lambda players: None


async def _noop_award(*a, **kw):
    return None


M.award_gifts = _noop_award


# ---------------- Эмуляция Telegram ----------------

class Hub:
    """Общий чат + лички в памяти."""

    def __init__(self, watch=False):
        self.watch = watch  # --watch: печатать сообщения группы сразу, как в реальном чате
        self.group = []      # (text, kb)
        self.dms = {}        # uid -> [(text, kb)]

    def group_send(self, text, kb=None):
        self.group.append((text, kb))
        if self.watch:
            print("—", strip_tags(text).replace("\n", " · "))

    def dm(self, uid, text, kb=None):
        self.dms.setdefault(uid, []).append((text, kb))


class LocalBot:
    def __init__(self, hub: Hub):
        self.hub = hub

    async def send_message(self, chat_id, text=None, reply_markup=None, **kw):
        if chat_id == GAME_CHAT_ID:
            self.hub.group_send(text, reply_markup)
        else:
            self.hub.dm(chat_id, text, reply_markup)


class FakeMessage:
    def __init__(self):
        self.edits = []

    async def edit_text(self, text, **kw):
        self.edits.append(text)


class FakeCall:
    def __init__(self, uid, data):
        self.from_user = types.SimpleNamespace(id=uid)
        self.data = data
        self.answers = []
        self.message = FakeMessage()

    async def answer(self, text=None, show_alert=False, **kw):
        self.answers.append(text)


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
        self.rng = random.Random(f"{seed}:{uid}")
        self.talk_rng = random.Random(f"talk:{seed}:{uid}")  # отдельный: реплики не меняют ход игры
        self.cursor = 0        # сколько сообщений группы обработано
        self.last_check_name = None

    def seed_day(self):
        """Детерминированные псевдо-обвинения/активность: боты расходятся в мнениях,
        но рандом-голосование вне крита по-прежнему запрещено."""
        self.state.accusations = {n: round(self.rng.uniform(0, 0.5), 3) for n in self.state.alive}
        self.state.activity = {n: round(self.rng.uniform(1.0, 2.0), 3) for n in self.state.alive}

    def talk_line(self):
        """Короткая реплика для обсуждения (только печать в --watch, на голоса не влияет)."""
        st = self.state
        for n in st.known_killers:
            if n in st.alive and n != self.name:
                return f"{n}, я знаю, кто убивал ночью. Голосуем!"
        for n, r in st.check_result_known.items():
            if n in st.alive:
                if r == "мафиози":
                    return f"Я проверял {n} — он мафия! Голосуем за него."
                return f"Я проверял {n} — он чистый, не трогаем его."
        sus = [n for n in st.alive if n != self.name]
        if not sus:
            return None
        top = max(sus, key=lambda n: st.accusations.get(n, 0))
        variants = [
            f"Подозрительно тихо ведёт себя {top}.",
            f"Что-то мне не нравится в {top} — голосую против.",
            f"{top}, объяснись, зачем ты так молчал?",
            f"Я бы изгнал {top}. Кто за?",
            "Я мирный, честное слово. Не палите по своим.",
        ]
        return self.talk_rng.choice(variants)


def find_by_name(game, name):
    for p in game.players.values():
        if p.name == name:
            return p
    return None


def sync_group(game, players: dict, hub: Hub):
    """Каждый игрок читает только публичные сообщения группы."""
    for pl in players.values():
        st = pl.state
        for text, _ in hub.group[pl.cursor:]:
            pl.cursor += 1
            kind, payload = P.parse_master_text(text)
            if kind == "day":
                st.day = payload["day"]
                st.alive = list(payload["alive"])
            elif kind == "death":
                for d in payload:
                    if d["who"] in st.alive:
                        st.alive.remove(d["who"])
                    if d["role"] in ("Дон", "Мафия", "Адвокат"):
                        st.dead_mafia += 1
            elif kind == "lynch":
                if payload["who"] in st.alive:
                    st.alive.remove(payload["who"])
                if payload["role"] in ("Дон", "Мафия", "Адвокат"):
                    st.dead_mafia += 1


# ---------------- Ночь ----------------

async def pick_target(game, actor, action, pl):
    """Порядок попыток: выбор мозга, затем остальные кандидаты (если ведущий отклонил)."""
    st, brain = pl.state, pl.brain
    me = actor.name
    others = [p for p in game.alive() if p.user_id != actor.user_id]
    if action == "heal":
        cands = [actor] + others
    elif action in ("kill", "mkill"):
        cands = [p for p in others if p.role not in M.MAFIA_SIDE] or others
    elif action == "mute":
        cands = [p for p in others
                 if not (p.user_id in game.revealed
                         and p.role not in M.MAFIA_SIDE and p.role not in M.SOLO_SIDE)] or others
    else:
        cands = others

    if action == "kill":
        primary = await brain.decide_kill(me)
    elif action == "mkill":
        primary = await brain.decide_mkill(me)
    elif action == "heal":
        primary = await brain.decide_heal(me)
    elif action == "mute":
        primary = await brain.decide_mute(me)
    elif action == "visit":
        primary = await brain.decide_visit(me)
    elif action == "protect":
        primary = await brain.decide_protect(me)
    elif action == "check":
        primary = await brain.decide_check(me)
    else:
        primary = None

    order = []
    if primary and primary in [p.name for p in cands]:
        order.append(primary)
    for p in cands:
        if p.name not in order:
            order.append(p.name)

    for nm in order:
        tgt = find_by_name(game, nm) if nm else None
        if tgt and tgt.alive:
            return tgt.user_id
    return None


async def run_night(bot, game, players: dict, hub: Hub):
    acts = []
    killer = M.mafia_killer(game)
    if killer:
        acts.append((killer, "kill"))
    for p in game.by_role(M.ROLE_COMMISSAR):
        if p.alive:
            acts.append((p, "check"))
    for p in game.by_role(M.ROLE_DOCTOR):
        if p.alive:
            acts.append((p, "heal"))
    for p in game.by_role(M.ROLE_ADVOCATE):
        if p.alive:
            acts.append((p, "protect"))
    mn = game.maniac()
    if mn and mn.alive:
        acts.append((mn, "mkill"))
    for p in game.by_role(M.ROLE_BOMZH):
        if p.alive:
            acts.append((p, "visit"))
    for p in game.by_role(M.ROLE_MISTRESS):
        if p.alive:
            acts.append((p, "mute"))

    for actor, action in acts:
        pl = players[actor.user_id]
        target = None
        if action == "check":
            # Стрельба разрешена только в Mafioso-условиях и по проверенной мафии
            red_uid = None
            for n, r in pl.state.check_result_known.items():
                tp = find_by_name(game, n)
                if tp and tp.alive and r == "мафиози":
                    red_uid = tp.user_id
                    break
            if red_uid is not None and M.can_shoot(game):
                action, target = "shoot", red_uid
                game.events["com_shots"] += 1
            else:
                target = await pick_target(game, actor, "check", pl)
        else:
            target = await pick_target(game, actor, action, pl)
        if WATCH and target is not None:
            tn = game.players.get(target)
            print(f"  [ночь] {actor.name}: {ACT_RU.get(action, action)} → {tn.name if tn else '?'}")
        if target is None:
            continue
        call = FakeCall(actor.user_id, f"act:{action}:{target}")
        await M.handle_night_action(call, game, action, target)
        if action == "mute" and game.mistress_target is not None:
            game.events["mutes"] += 1
        if action == "check":
            tp = game.players.get(int(target))
            pl.last_check_name = tp.name if tp else None

    if game.phase == "night" and M.night_ready(game):
        await M.resolve_night(bot, game)

    # Личные известия: результат проверки, доклад Бомжа, спасение Счастливчика
    for pl in players.values():
        for text, _ in hub.dms.get(pl.uid, []):
            res = P.parse_check_dm(text)
            if res and pl.last_check_name:
                pl.state.check_result_known[pl.last_check_name] = res
                pl.last_check_name = None
            m = re.search(r"приходил\(и\) (.+?) — это убийца", text)
            if m:
                pl.state.known_killers[m.group(1).strip()] = "убийца"
            if "Атака не удалась" in text:
                game.events["lucky_saves"] += 1
        hub.dms[pl.uid] = []
    sync_group(game, players, hub)


# ---------------- День ----------------

async def run_day(bot, game, players: dict, hub: Hub):
    sync_group(game, players, hub)
    for pl in players.values():
        if pl.state.alive:
            pl.seed_day()

    muted = game.mistress_target
    # Обсуждение: короткие реплики игроков (печатаем только в --watch)
    if WATCH:
        for p in game.alive():
            if p.user_id == muted:
                continue
            line = players[p.user_id].talk_line()
            if line:
                print(f"  [день] {p.name}: {line}")

    for p in game.alive():
        if p.user_id == muted:
            continue  # заглушенные не голосуют (и день из-за этого не зависает)
        pl = players[p.user_id]
        me = p.name
        target_name = await pl.brain.decide_vote(me, pl.state.day, pl.state.mafia_alive(), pl.state.civ_alive())
        # Мафия не голосует против союзника (запрет «игры против логики»)
        if pl.state.my_role in ("don", "mafia", "advocate") and target_name in pl.state.allies:
            non_allies = [n for n in pl.state.alive if n != me and n not in pl.state.allies]
            if non_allies:
                target_name = max(non_allies, key=lambda n: pl.state.accusations.get(n, 0))
        if not target_name:
            continue
        tgt = find_by_name(game, target_name)
        if not tgt or not tgt.alive:
            continue
        call = FakeCall(p.user_id, f"vote:{tgt.user_id}")
        if WATCH:
            print(f"  [день] голос: {me} → {tgt.name}")
        await M.on_vote(call)
        if game.phase != "day":
            return

    sync_group(game, players, hub)


# ---------------- Партия ----------------

async def play_game(seed: int, n: int, watch=False):
    rng = random.Random(seed)
    random.seed(seed)  # влияет и на 50% Счастливчика в ведущем
    hub = Hub(watch=watch)
    bot = LocalBot(hub)
    M.bot = bot
    M.games.clear()
    M.game_by_user.clear()

    game = M.Game(chat_id=GAME_CHAT_ID)
    M.games[GAME_CHAT_ID] = game

    roles, desc = M.compose_roles(n)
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

    hub.group_send(f"🎉 Новая игра в мафию! Роли разданы! Состав: {desc}.")
    await M.announce_roles(bot, game)
    mafia_total = sum(1 for r in roles if r in M.MAFIA_SIDE)
    maniac_present = any(r == M.ROLE_MANIAC for r in roles)
    for pl in players.values():
        for text, _ in hub.dms.get(pl.uid, []):
            r = P.parse_role_dm(text)
            if r:
                pl.state.my_role = r
            allies = P.parse_allies_dm(text)
            if allies:
                pl.state.allies = [a.strip() for a in allies]
        hub.dms[pl.uid] = []
        pl.state.composition = {"mafia": mafia_total, "maniac": maniac_present}
        pl.state.alive = sorted(p.name for p in game.players.values())

    await M.begin_night(bot, game)
    game.events = {"com_shots": 0, "tiebreaks": 0, "mutes": 0, "lucky_saves": 0}

    days = 0
    while game.phase != "ended" and days < 40:
        days += 1
        if game.phase == "night":
            await run_night(bot, game, players, hub)
        elif game.phase == "day":
            await run_day(bot, game, players, hub)
        else:
            break

    winner = "timeout"
    for text, _ in hub.group:
        if "Победа мирных жителей" in text:
            winner = "city"
        elif "Победа мафии" in text:
            winner = "mafia"
        elif "Победа маньяка" in text:
            winner = "maniac"
    lucky_saves = sum(
        1 for dms in hub.dms.values() for text, _ in dms if "Атака не удалась" in text
    )
    game.events["lucky_saves"] += lucky_saves
    # Дни, когда город никого не изгнал (ничья или пустое голосование)
    game.events["tiebreaks"] = sum(1 for text, _ in hub.group if "никого не казнил" in text)
    return winner, days, hub, game.events


def strip_tags(text):
    return re.sub(r"<[^>]+>", "", text).replace("&#39;", "'")


def print_transcript(hub: Hub):
    print("=" * 60)
    for text, _ in hub.group:
        print("—", strip_tags(text))
    print("=" * 60)


def main():
    args = [a for a in sys.argv[1:]]
    verbose = "--verbose" in args
    watch = "--watch" in args
    global WATCH
    WATCH = watch
    args = [a for a in args if not a.startswith("--")]
    n = int(args[0]) if args else 9
    games_n = int(args[1]) if len(args) > 1 else 30
    if not 4 <= n <= 16:
        raise SystemExit("Игроков: от 4 до 16 (как в ведущем).")

    stats = {"city": 0, "mafia": 0, "maniac": 0, "timeout": 0}
    events = {"com_shots": 0, "tiebreaks": 0, "mutes": 0, "lucky_saves": 0}
    days_list = []
    for seed in range(1, games_n + 1):
        winner, days, hub, ev = asyncio.run(play_game(seed, n, watch=watch))
        stats[winner] += 1
        for k, v in ev.items():
            events[k] += v
        days_list.append(days)
        if verbose and not watch and seed == 1:
            print_transcript(hub)

    print(f"=== Локальный клиент: {n} игроков, {games_n} партий ===")
    print(f"Победы города: {stats['city']} ({stats['city'] / games_n * 100:.0f}%)")
    print(f"Победы мафии:  {stats['mafia']} ({stats['mafia'] / games_n * 100:.0f}%)")
    if stats["maniac"]:
        print(f"Победы маньяка: {stats['maniac']}")
    if stats["timeout"]:
        print(f"Не доиграно (зависло): {stats['timeout']} — это баг, разберись!")
    print(f"Средняя длина: {sum(days_list) / len(days_list):.1f} циклов")
    print(f"Механики за партии: заглушений {events['mutes']}, выстрелов комиссара {events['com_shots']}, "
          f"дней с ничьёй (никого не изгнали) {events['tiebreaks']}, спасений Счастливчика {events['lucky_saves']}")
    return 0 if not stats["timeout"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
