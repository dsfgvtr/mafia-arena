# -*- coding: utf-8 -*-
# Ведущий мафии для изолированной арены (по правилам Mafioso Official Chat).
#
# Установка:   pip install "aiogram>=3.4"
# Запуск:      python mafia_master_bot.py
#
# Настройка:
# 1) Создай бота у @BotFather, получи токен и вставь его в BOT_TOKEN ниже.
# 2) В @BotFather выполни /setprivacy -> Disable, чтобы бот видел сообщения в группе.
# 3) Добавь бота в приватную группу. /newgame -> игроки пишут /join -> /startgame.
# 4) Каждый игрок должен один раз нажать /start в личке бота — иначе бот не сможет
#    прислать ему роль и ночные действия.
#
# Роли (как в Mafioso):
#   Дон      — ночной убийца, все действия мафии от его имени.
#   Мафия    — помощник Дона (появляется при 7+ игроках).
#   Адвокат  — мафия: ночью готовит документы для одного игрока. Комиссар видит
#              защищённого мафиози как мирного, а город не может его повесить (с 14+).
#   Комиссар — ночью проверяет игрока: мафиози или мирный.
#   Доктор   — ночью лечит одного игрока (можно себя), спасает от выстрела.
#   Шпион    — мирный: ночью видит ходы мафии и докладывает в чат (с 11+).
#   Счастливчик — мирный: при покушении ночью выживает с шансом 50%
#              (казнь голосованием не спасает; появляется с 9 игроков).
#   Бомж     — мирный: ночью идёт к игроку; если к нему приходил убийца — узнаёт
#              убийцу и докладывает в чат. Приоритет — открытый Комиссар (с 7+).
#   Любовница— мирная: ночью глушит одному игроку действия на день; нельзя садиться
#              на открытых мирных; если убийца пришёл к ней, а она к нему —
#              заглушение срывается (с 8+).
#   Маньяк   — одиночка: ночью убивает любого, побеждает, оставшись последним (с 15+).
#   Мирный   — днём ищет мафию.
#
# Состав: 1 мафия на каждые 3 игрока (Дон + Мафия; Адвокат заменяет обычную мафию).
# Условия победы: мафия и маньяк уничтожены -> победа города; мирных (не считая
# одиночек) остался 1 -> победа мафии; маньяк остался последним живым -> победа маньяка.

import html
import json
import logging
import random
from collections import Counter
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command
from aiogram.methods import GetAvailableGifts, GetMyStarBalance, SendGift
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

BOT_TOKEN = "PASTE_BOTFATHER_TOKEN_HERE"
MIN_PLAYERS = 4
MAX_PLAYERS = 16
BOMZH_FROM = 5      # Бомж появляется при 5 игроках
MISTRESS_FROM = 8   # Любовница появляется при 8 игроках
LUCKY_FROM = 9      # Счастливчик появляется при 9 игроках (состав 9: 3 мафии/6 города)
SPY_FROM = 11       # шпион появляется при 11 игроках
ADVOCATE_FROM = 14  # адвокат появляется при 14 игроках
MANIAC_FROM = 15    # маньяк появляется при 15 игроках

ROLE_DON = "don"
ROLE_MAFIA = "mafia"
ROLE_ADVOCATE = "advocate"
ROLE_COMMISSAR = "commissar"
ROLE_DOCTOR = "doctor"
ROLE_SPY = "spy"
ROLE_BOMZH = "bomzh"
ROLE_LUCKY = "lucky"
ROLE_MISTRESS = "mistress"
ROLE_MANIAC = "maniac"
ROLE_CIVILIAN = "civilian"

ROLE_TITLES = {
    ROLE_DON: "Дон",
    ROLE_MAFIA: "Мафия",
    ROLE_ADVOCATE: "Адвокат",
    ROLE_COMMISSAR: "Комиссар",
    ROLE_DOCTOR: "Доктор",
    ROLE_SPY: "Шпион",
    ROLE_BOMZH: "Бомж",
    ROLE_LUCKY: "Счастливчик",
    ROLE_MISTRESS: "Любовница",
    ROLE_MANIAC: "Маньяк",
    ROLE_CIVILIAN: "Мирный житель",
}
ROLE_DESC = {
    ROLE_DON: "Главный мафиози. Все действия мафии идут от твоего имени. Ночью выбираешь жертву.",
    ROLE_MAFIA: "Помощник Дона: голосуешь с ним, после его смерти занимаешь его место.",
    ROLE_ADVOCATE: "Роль мафии. Ночью готовишь документы для одного игрока: Комиссар видит защищённого мафиози как мирного, а город не сможет его повесить днём.",
    ROLE_COMMISSAR: "Твоя задача — находить мафию и нейтралов. Ночью проверяешь игрока: мафиози он или мирный.",
    ROLE_DOCTOR: "Лечишь ночью одного игрока, в том числе себя. Приоритет — открытый Комиссар.",
    ROLE_SPY: "Ты мирный. Ночью видишь ходы мафии и докладываешь город в общий чат.",
    ROLE_BOMZH: "Ты мирный. Ночью идёшь к игроку: если к нему приходил убийца — узнаёшь, кто именно, и докладываешь в чат. Приоритет — открытый Комиссар.",
    ROLE_LUCKY: "Ты мирный с везением: при покушении ночью выживаешь с шансом 50%. Казнь голосованием тебя не спасает. Играй как обычный мирный: помогай городу днём.",
    ROLE_MISTRESS: "Ты мирная. Ночью садишься к нераскрытому игроку и глушишь его действия на день. Нельзя садиться на открытых мирных. Если убийца пришёл к тебе, а ты к нему — заглушение срывается.",
    ROLE_MANIAC: "Одиночка-убийца. Ночью убиваешь любого. Цель — остаться последним живым.",
    ROLE_CIVILIAN: "Простой житель: помогай своей фракции днём на голосовании.",
}

# Мафия-фракция для подсчёта крита и побед (Дон, Мафия, Адвокат).
MAFIA_SIDE = {ROLE_DON, ROLE_MAFIA, ROLE_ADVOCATE}
SOLO_SIDE = {ROLE_MANIAC}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("mafia")

bot = None  # создаётся в main() после проверки токена
dp = Dispatcher()

# ---------- Награждение победителей гифтами за Stars ----------
# gifts_config.json:
#   "gifts_enabled"    — true, чтобы дарить гифты победителям;
#   "gift_id"          — id гифта из каталога (см. /gifts);
#   "pay_for_upgrade"  — true: бот оплачивает апгрейд гифта в NFT (уникальный номер,
#                        фон, модель — NFT-подарок виден в профиле получателя);
#   "gift_text"        — подпись к подарку (до 128 символов);
#   "owner_id"         — твой Telegram ID: только владелец может выполнять /gifts и /topup;
#   "topup_stars"      — сумма инвойса пополнения в /topup.
GIFTS_CONFIG_FILE = Path(__file__).resolve().parent / "gifts_config.json"


def load_gifts_config() -> dict:
    cfg = {
        "gifts_enabled": False,
        "gift_id": None,
        "pay_for_upgrade": False,
        "gift_text": "🏆 Победа в партии мафии! Спасибо за игру.",
        "owner_id": 0,
        "topup_stars": 100,
    }
    if GIFTS_CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(GIFTS_CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception as e:
            log.warning("gifts_config.json не читается: %s", e)
    return cfg


GIFTS_CFG = load_gifts_config()


def is_owner(user_id: int) -> bool:
    return bool(GIFTS_CFG.get("owner_id")) and user_id == GIFTS_CFG["owner_id"]


async def award_gifts(bot: Bot, winners) -> None:
    """Дарит гифт каждому победителю. Не срывает игру: ошибки только в лог."""
    if not GIFTS_CFG.get("gifts_enabled") or not GIFTS_CFG.get("gift_id"):
        return
    gift_id = GIFTS_CFG["gift_id"]
    text = str(GIFTS_CFG.get("gift_text", ""))[:128]
    upgrade = bool(GIFTS_CFG.get("pay_for_upgrade"))
    for p in winners:
        try:
            await bot(SendGift(user_id=p.user_id, gift_id=gift_id, text=text,
                               pay_for_upgrade=upgrade))
            log.info("Подарок %s отправлен игроку %s (upgrade=%s)", gift_id, p.name, upgrade)
        except Exception as e:
            log.warning("Подарок не доставлен %s: %s — проверь баланс Stars бота (/gifts)",
                        p.name, type(e).__name__)


# ---------- Еженедельная награда «Лучший игрок недели» ----------
# Бот запоминает каждую победу в leaderboard.json:
#   { user_id: {"name": str, "wins": {"2026-W51": 3, ...}} }
# Команды:
#   /week_top — топ игроков за текущую неделю (кто больше всех победил);
#   /reward_week — дарит гифт week_gift_id лучшему игроку недели;
#   /reward_week @ник — дарит конкретному игроку вручную (решение владельца).
# week_gift_id берётся из gifts_config.json (можно другой гифт, не как за партию).
WEEKLY_FILE = Path(__file__).resolve().parent / "leaderboard.json"


def week_key() -> str:
    return datetime.now().strftime("%G-W%V")  # ISO-неделя, сбрасывается в понедельник


def load_leaderboard() -> dict:
    if WEEKLY_FILE.exists():
        try:
            return json.loads(WEEKLY_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("leaderboard.json не читается: %s", e)
    return {}


def save_leaderboard(board: dict) -> None:
    WEEKLY_FILE.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")


def record_win(players) -> None:
    """Записывает победу каждому игроку (живые победившие). Игнорирует ошибки."""
    board = load_leaderboard()
    wk = week_key()
    for p in players:
        entry = board.setdefault(str(p.user_id), {"name": p.name, "wins": {}})
        entry["name"] = p.name
        entry["wins"][wk] = entry["wins"].get(wk, 0) + 1
    try:
        save_leaderboard(board)
    except Exception as e:
        log.warning("Не удалось сохранить leaderboard.json: %s", e)


def week_top(board: dict, week: str) -> list[tuple[int, str, int]]:
    """Топ игроков недели: [(user_id, name, победы)] по убыванию."""
    result = []
    for uid, entry in board.items():
        n = entry.get("wins", {}).get(week)
        if n > 0:
            result.append((int(uid), entry.get("name", f"user{uid}"), n))
    result.sort(key=lambda x: (-x[2], x[1].lower()))
    return result


# ---------- Реестр игроков для живых столов ----------
# Бот НЕ находится в группе, партии идут вне Telegram. Игрок один раз пишет боту
# в личку: /me Даша — бот запоминает его Telegram ID под этим именем в registry.json.
# После этого владелец может в личке: /win @Даша (или несколько ников через пробел).
REGISTRY_FILE = Path(__file__).resolve().parent / "registry.json"


def load_registry() -> dict:
    if REGISTRY_FILE.exists():
        try:
            return json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("registry.json не читается: %s", e)
    return {}


def save_registry(reg: dict) -> None:
    REGISTRY_FILE.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def register_user(user_id: int, name: str) -> None:
    reg = load_registry()
    reg[str(user_id)] = name
    try:
        save_registry(reg)
    except Exception as e:
        log.warning("Не удалось сохранить registry.json: %s", e)


def find_user_by_name(board: dict, name: str):
    """Ищет игрока по имени в leaderboard, потом в registry. Возвращает (user_id, name) или None."""
    q = name.lstrip("@").lower()
    for uid, entry in board.items():
        if entry.get("name", "").lstrip("@").lower() == q:
            return int(uid), entry.get("name", name)
    for uid, nm in load_registry().items():
        if nm.lstrip("@").lower() == q:
            return int(uid), nm
    return None


class Player:
    def __init__(self, user_id: int, name: str):
        self.user_id = user_id
        self.name = name
        self.role = None
        self.alive = True


class Game:
    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.players: dict[int, Player] = {}
        self.phase = "lobby"  # lobby | night | day | ended
        self.day = 0
        self.mafia_target = None      # uid жертвы мафии
        self.comissar_target = None   # uid цели проверки
        self.doctor_target = None     # uid цели лечения или "skip"
        self.advocate_target = None   # uid защищённого адвокатом (действует весь день)
        self.maniac_target = None     # uid жертвы маньяка
        self.bomzh_target = None      # uid, к кому пришёл Бомж
        self.mistress_target = None   # uid, к кому села Любовница (заглушение на день)
        self.night_report = None      # доклад для шпиона
        self.com_act = None           # действие комиссара этой ночью: "check" | "shoot" | None
        self.comissar_shot = None     # uid, в которого выстрелил комиссар
        self.pending_tie = None       # список uid при ничьей — ждём решающий голос Дона
        self.revealed: set[int] = set()   # uid с публично раскрытой ролью (/claim и трупы)
        self.votes: dict[int, int] = {}
        self.check_history: dict[int, list[int]] = {}  # uid комиссара -> проверенные uid

    def alive(self):
        return [p for p in self.players.values() if p.alive]

    def by_role(self, role):
        return [p for p in self.players.values() if p.role == role]

    def find(self, user_id: int):
        return self.players.get(user_id)

    def mafias(self):
        return [p for p in self.players.values() if p.role in MAFIA_SIDE]

    def maniac(self):
        ms = self.by_role(ROLE_MANIAC)
        return ms[0] if ms else None


def mafia_killer(game: Game):
    """Активный убийца: живой Дон, иначе — живая мафия (стала на место Дона)."""
    for p in game.by_role(ROLE_DON):
        if p.alive:
            return p
    for p in game.by_role(ROLE_MAFIA):
        if p.alive:
            return p
    return None


def can_shoot(game: Game) -> bool:
    """Комиссар может выстрелить ночью только в трёх случаях (как в Mafioso):
    1) крит — мафии на одного меньше мирных;
    2) все живые мирные роли раскрыты — остались только нераскрытые мафии;
    3) живая мафия раскрыта, а живого доктора (Энерджайзера) больше нет.
    """
    maf = game.mafias()
    if not maf:
        return False
    civs = [p for p in game.alive() if p.role not in MAFIA_SIDE and p.role not in SOLO_SIDE]
    if len(maf) + 1 >= len(civs):
        return True
    if all(p.user_id in game.revealed for p in civs):
        return True
    if any(p.user_id in game.revealed for p in maf) and not any(
            p.alive for p in game.by_role(ROLE_DOCTOR)):
        return True
    return False


def compose_roles(n: int):
    """Состав по числу игроков (пороги как в Mafioso). Возвращает (roles, desc)."""
    mafia_side_n = max(1, n // 3)  # вся мафия-фракция: Дон + Мафия + Адвокат (с 14+)
    advocate_n = 1 if n >= ADVOCATE_FROM else 0
    plain_mafia_n = mafia_side_n - 1 - advocate_n
    bomzh_n = 1 if n >= BOMZH_FROM else 0
    mistress_n = 1 if n >= MISTRESS_FROM else 0
    lucky_n = 1 if n >= LUCKY_FROM else 0
    spy_n = 1 if n >= SPY_FROM else 0
    maniac_n = 1 if n >= MANIAC_FROM else 0
    special_civs = 2 + bomzh_n + mistress_n + lucky_n + spy_n  # 2 = комиссар + доктор
    civilians = n - mafia_side_n - special_civs - maniac_n
    roles = (
        [ROLE_DON]
        + [ROLE_MAFIA] * plain_mafia_n
        + [ROLE_ADVOCATE] * advocate_n
        + [ROLE_COMMISSAR, ROLE_DOCTOR]
        + [ROLE_BOMZH] * bomzh_n
        + [ROLE_MISTRESS] * mistress_n
        + [ROLE_LUCKY] * lucky_n
        + [ROLE_SPY] * spy_n
        + [ROLE_MANIAC] * maniac_n
        + [ROLE_CIVILIAN] * civilians
    )
    desc = (
        f"{mafia_side_n} мафия (с Доном{', с Адвокатом' if advocate_n else ''}), "
        f"1 комиссар, 1 доктор{', 1 бомж' if bomzh_n else ''}"
        f"{', 1 любовница' if mistress_n else ''}{', 1 счастливчик' if lucky_n else ''}"
        f"{', 1 шпион' if spy_n else ''}{', 1 маньяк' if maniac_n else ''}, {civilians} мирных"
    )
    return roles, desc


games: dict[int, Game] = {}          # chat_id -> Game
game_by_user: dict[int, Game] = {}   # user_id -> Game (для личных сообщений)


def esc(name: str) -> str:
    return html.escape(name)


def build_action_kb(game: Game, action: str, actor: Player) -> InlineKeyboardMarkup:
    rows = []
    for p in game.alive():
        if p.user_id == actor.user_id and action != "heal" and action != "protect":
            continue
        rows.append([InlineKeyboardButton(text=p.name, callback_data=f"act:{action}:{p.user_id}")])
    if action == "heal":
        rows.append([InlineKeyboardButton(text="Пропустить ночь", callback_data="act:heal:skip")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def announce_roles(bot: Bot, game: Game):
    for p in game.players.values():
        extra = ""
        if p.role in MAFIA_SIDE:
            allies = [q.name for q in game.players.values()
                      if q.role in MAFIA_SIDE and q.user_id != p.user_id]
            if allies:
                extra = f"\n🤝 Твои союзники: {', '.join(allies)}"
        try:
            await bot.send_message(
                p.user_id,
                f"🎭 Твоя роль: <b>{ROLE_TITLES[p.role]}</b>\n{ROLE_DESC[p.role]}{extra}",
            )
        except Exception:
            log.warning("Не удалось написать роль игроку %s — пусть нажмёт /start боту", p.name)


async def begin_night(bot: Bot, game: Game):
    game.phase = "night"
    game.day += 1
    game.mafia_target = None
    game.comissar_target = None
    game.doctor_target = None
    game.advocate_target = None
    game.maniac_target = None
    game.bomzh_target = None
    game.mistress_target = None
    game.com_act = None
    game.comissar_shot = None
    game.pending_tie = None
    await bot.send_message(game.chat_id, f"🌃 <b>Ночь {game.day}.</b> Город засыпает...")

    killer = mafia_killer(game)
    if killer:
        await bot.send_message(killer.user_id, "Ночь: выбери жертву.", reply_markup=build_action_kb(game, "kill", killer))
    for com in game.by_role(ROLE_COMMISSAR):
        if com.alive:
            await bot.send_message(com.user_id, "Ночь: кого проверяем?", reply_markup=build_action_kb(game, "check", com))
            if can_shoot(game):
                await bot.send_message(
                    com.user_id,
                    "🔫 <b>Стрельба разрешена!</b> Крит или все мирные/мафия раскрыты. "
                    "Можно выстрелить вместо проверки — одно действие за ночь.",
                    reply_markup=build_action_kb(game, "shoot", com),
                )
    for doc in game.by_role(ROLE_DOCTOR):
        if doc.alive:
            await bot.send_message(doc.user_id, "Ночь: кого лечим? Можно себя.", reply_markup=build_action_kb(game, "heal", doc))
    for adv in game.by_role(ROLE_ADVOCATE):
        if adv.alive:
            await bot.send_message(adv.user_id, "Ночь: кому готовим документы?", reply_markup=build_action_kb(game, "protect", adv))
    maniac = game.maniac()
    if maniac and maniac.alive:
        await bot.send_message(maniac.user_id, "Ночь: кто твоя жертва?", reply_markup=build_action_kb(game, "mkill", maniac))
    for bomzh in game.by_role(ROLE_BOMZH):
        if bomzh.alive:
            await bot.send_message(bomzh.user_id, "Ночь: к кому идём?", reply_markup=build_action_kb(game, "visit", bomzh))
    for mis in game.by_role(ROLE_MISTRESS):
        if mis.alive:
            await bot.send_message(mis.user_id, "Ночь: кого глушим?", reply_markup=build_action_kb(game, "mute", mis))


def night_ready(game: Game) -> bool:
    killer = mafia_killer(game)
    don_done = killer is None or game.mafia_target is not None
    com_done = all(
        game.com_act is not None and (game.com_act != "check" or game.comissar_target is not None)
        for p in game.by_role(ROLE_COMMISSAR) if p.alive
    )
    doc_done = all(game.doctor_target is not None for p in game.by_role(ROLE_DOCTOR) if p.alive)
    adv_done = all(game.advocate_target is not None for p in game.by_role(ROLE_ADVOCATE) if p.alive)
    bomzh_done = all(game.bomzh_target is not None for p in game.by_role(ROLE_BOMZH) if p.alive)
    mistress_done = True
    for p in game.by_role(ROLE_MISTRESS):
        if not p.alive:
            continue
        if game.mistress_target is not None:
            continue
        # Если у Любовницы нет валидной цели (все остальные — открытые мирные),
        # ночь не блокируем: она «пропускает» ход.
        has_target = any(
            q.user_id != p.user_id
            and not (q.user_id in game.revealed and q.role not in MAFIA_SIDE and q.role not in SOLO_SIDE)
            for q in game.alive()
        )
        if has_target:
            mistress_done = False
    maniac = game.maniac()
    maniac_done = not (maniac and maniac.alive) or game.maniac_target is not None
    return don_done and com_done and doc_done and adv_done and bomzh_done and mistress_done and maniac_done


async def resolve_night(bot: Bot, game: Game):
    killer = mafia_killer(game)
    deaths = []          # (Player, кто убил)
    mafia_saved = False
    lucky_survived = []  # Счастливчики, отбившиеся от покушения
    mistress = next((p for p in game.by_role(ROLE_MISTRESS) if p.alive), None)
    muted_uid = game.mistress_target if (game.mistress_target is not None and mistress) else None

    def lucky_survives(target) -> bool:
        """Счастливчик при покушении выживает с шансом 50% (казнь не спасает)."""
        return bool(target) and target.role == ROLE_LUCKY and random.random() < 0.5

    if killer and game.mafia_target not in (None, "skip"):
        target = game.players.get(game.mafia_target)
        if target and target.alive:
            if muted_uid == killer.user_id:
                # Любовница у Дона: если убийца сам пришёл к ней — заглушение срывается
                if target is mistress:
                    deaths.append((target, "мафия"))
                else:
                    await bot.send_message(game.chat_id, "🔇 Ночью кого-то заглушили — убийца не сработал.")
            elif game.doctor_target == target.user_id:
                mafia_saved = True
            elif lucky_survives(target):
                lucky_survived.append(target)
            else:
                deaths.append((target, "мафия"))

    maniac = game.maniac()
    if maniac and maniac.alive and game.maniac_target not in (None, "skip"):
        victim = game.players.get(game.maniac_target)
        if muted_uid == maniac.user_id and victim is not mistress:
            victim = None  # маньяк заглушен
        already_dead = any(v is victim for v, _ in deaths) if victim else True
        if victim and victim.alive and not already_dead:
            if game.doctor_target != victim.user_id:
                if lucky_survives(victim):
                    lucky_survived.append(victim)
                else:
                    deaths.append((victim, "маньяк"))

    # Заглушение гасит ночные действия активных ролей
    if muted_uid is not None:
        com = next((p for p in game.by_role(ROLE_COMMISSAR) if p.alive), None)
        if com and com.user_id == muted_uid:
            game.comissar_target = None  # проверки не было
            game.com_act = None
        doc = next((p for p in game.by_role(ROLE_DOCTOR) if p.alive), None)
        if doc and doc.user_id == muted_uid:
            game.doctor_target = "skip"
        adv = next((p for p in game.by_role(ROLE_ADVOCATE) if p.alive), None)
        if adv and adv.user_id == muted_uid:
            game.advocate_target = None

    # Выстрел комиссара (если решён проверке — одно действие за ночь)
    com = next((p for p in game.by_role(ROLE_COMMISSAR) if p.alive), None)
    if com is not None and game.com_act == "shoot" and game.comissar_shot is not None:
        victim = game.players.get(game.comissar_shot)
        if victim and victim.alive and victim.user_id != com.user_id:
            if not any(v is victim for v, _ in deaths):
                if game.doctor_target == victim.user_id:
                    pass  # доктор спас и от выстрела
                elif lucky_survives(victim):
                    lucky_survived.append(victim)
                else:
                    deaths.append((victim, "комиссар"))

    killer_label = {"мафия": "мафией", "маньяк": "маньяком", "комиссар": "комиссаром"}
    if deaths:
        parts = ", ".join(f"{esc(p.name)} (роль: <b>{ROLE_TITLES[p.role]}</b>, убит {killer_label.get(who, who)})" for p, who in deaths)
        for p, _ in deaths:
            p.alive = False
            game.revealed.add(p.user_id)
        text = f"🌅 <b>Утро.</b> Ночью погибли: {parts}."
        if mafia_saved:
            text += " Но первую жертву доктор успел спасти."
        await bot.send_message(game.chat_id, text)
    elif lucky_survived:
        await bot.send_message(game.chat_id, "🌅 <b>Утро.</b> Ночь прошла спокойно.")
    elif mafia_saved:
        await bot.send_message(game.chat_id, "🌅 <b>Утро.</b> Ночью стреляли, но доктор спас жертву. Никто не погиб.")
    else:
        await bot.send_message(game.chat_id, "🌅 <b>Утро.</b> Ночь прошла спокойно.")

    # Счастливчику — личное известие о выживании (город не узнаёт: тихая удача)
    for lk in lucky_survived:
        try:
            await bot.send_message(lk.user_id, "🍀 Атака не удалась — ты выжил! Счастливчик ещё в игре.")
        except Exception:
            log.warning("Не удалось сообщить Счастливчику %s", lk.name)

    # Результат проверки комиссара — с учётом защиты адвоката за всю ночь.
    # Если комиссара этой ночью убили — результата он не получает.
    # Если комиссар стрелял — проверки этой ночью не было.
    if game.com_act == "check" and game.comissar_target is not None:
        com = next((p for p in game.by_role(ROLE_COMMISSAR) if p.alive), None)
        if com is not None:
            target_player = game.players.get(game.comissar_target)
            is_mafia = target_player and target_player.role in MAFIA_SIDE
            is_solo = target_player and target_player.role in SOLO_SIDE
            protected = target_player and game.advocate_target == target_player.user_id
            if is_mafia and protected:
                result = "✅ Проверка: цель — мирный житель."  # поддельные документы адвоката
            elif is_mafia or is_solo:
                result = "🎭 Проверка: цель — <b>мафиози</b>!"
            else:
                result = "✅ Проверка: цель — мирный житель."
            try:
                await bot.send_message(com.user_id, result)
            except Exception:
                log.warning("Не удалось отправить результат проверки %s", com.name)

    # Доклад шпиону: ходы мафии за ночь (заглушенный шпион ничего не видит)
    spy = next((p for p in game.by_role(ROLE_SPY) if p.alive), None)
    if spy and spy.user_id != muted_uid:
        kill_name = game.players.get(game.mafia_target).name if game.players.get(game.mafia_target) else "—"
        adv = game.players.get(game.advocate_target)
        report = f"🤵 <b>Доклад шпиона (ночь {game.day})</b>:\n🔪 Мафия целилась в: {esc(kill_name)}" + \
                 (f" — доктор спас." if mafia_saved else "") + \
                 (f"\n💼 Адвокат готовил документы для: {esc(adv.name)}" if adv else "\n💼 Адвокат не действовал.")
        try:
            await bot.send_message(spy.user_id, report)
        except Exception:
            log.warning("Не удалось отправить доклад шпиону %s", spy.name)

    # Доклад Бомжу: кто приходил к его цели этой ночью
    bomzh = next((p for p in game.by_role(ROLE_BOMZH) if p.alive), None)
    if bomzh and bomzh.user_id != muted_uid and game.bomzh_target is not None:
        visited = game.players.get(game.bomzh_target)
        attackers = []
        if killer and game.mafia_target == game.bomzh_target:
            attackers.append((killer.name, killer.role))
        if maniac and maniac.alive and game.maniac_target == game.bomzh_target:
            attackers.append((maniac.name, maniac.role))
        if attackers:
            names = ", ".join(f"{esc(n)}" for n, _ in attackers)
            try:
                await bot.send_message(
                    bomzh.user_id,
                    f"🕵 <b>Доклад Бомжа</b>: ночью к {esc(visited.name) if visited else '—'} приходил(и) {names} — это убийца!",
                )
            except Exception:
                log.warning("Не удалось отправить доклад Бомжу %s", bomzh.name)

    if await check_win(bot, game):
        return
    await begin_day(bot, game)


async def begin_day(bot: Bot, game: Game):
    game.phase = "day"
    game.votes = {}
    alive_names = ", ".join(esc(p.name) for p in game.alive())
    await bot.send_message(
        game.chat_id,
        f"☀️ <b>День {game.day}.</b> Живы: {alive_names}.\n"
        "Обсуждайте и голосуйте. Голосовать — кнопкой ниже (один голос от игрока).",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=p.name, callback_data=f"vote:{p.user_id}")] for p in game.alive()]
        ),
    )


async def lynch_and_night(bot: Bot, game: Game, lynched):
    """Казнь (или отсутствие жертвы) и переход к ночи. Раскрывает казнённого."""
    game.advocate_target = None  # защита действует только один день
    if lynched:
        lynched.alive = False
        game.revealed.add(lynched.user_id)
        await bot.send_message(
            game.chat_id,
            f"🌆 Голосование завершено. Город изгоняет {esc(lynched.name)}. Роль: <b>{ROLE_TITLES[lynched.role]}</b>.",
        )
    if await check_win(bot, game):
        return
    await begin_night(bot, game)


async def resolve_day(bot: Bot, game: Game):
    counts = Counter(game.votes.values())
    if not counts:
        await bot.send_message(game.chat_id, "🌆 Никто не голосовал — сегодня город никого не казнил.")
        await lynch_and_night(bot, game, None)
        return
    top = max(counts.values())
    leaders = [uid for uid, c in counts.items() if c == top]
    if len(leaders) > 1:
        # Решающий голос Дона при ничьей (если Дон жив и не заглушен)
        don = next((p for p in game.by_role(ROLE_DON)
                    if p.alive and p.user_id != game.mistress_target), None)
        if don:
            game.pending_tie = leaders
            await bot.send_message(game.chat_id, "🌆 Голоса разделились — решающий голос у Дона.")
            try:
                await bot.send_message(
                    don.user_id,
                    "⚖ Решающий голос: выбери, кого изгоняем (бездействовать нельзя).",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [InlineKeyboardButton(text=game.players[uid].name, callback_data=f"tiebreak:{uid}")]
                            for uid in leaders
                        ]
                    ),
                )
            except Exception:
                log.warning("Не удалось отправить решающий голос Дону %s", don.name)
        else:
            await bot.send_message(game.chat_id, "🌆 Голоса разделились — сегодня город никого не казнил.")
            await lynch_and_night(bot, game, None)
        return
    lynched = game.players.get(leaders[0])
    if lynched and game.advocate_target == lynched.user_id:
        await bot.send_message(
            game.chat_id,
            f"🌆 Город собрался изгонять {esc(lynched.name)}, но Адвокат предъявил документы — изгнание сорвано.",
        )
        await lynch_and_night(bot, game, None)
    else:
        await lynch_and_night(bot, game, lynched)


async def check_win(bot: Bot, game: Game) -> bool:
    alive = game.alive()
    mafias_alive = [p for p in alive if p.role in MAFIA_SIDE]
    civilians_alive = [p for p in alive if p.role not in MAFIA_SIDE and p.role not in SOLO_SIDE]
    maniac_alive = [p for p in alive if p.role in SOLO_SIDE]

    if maniac_alive and len(alive) == 1:
        await bot.send_message(game.chat_id, "🔪 <b>Маньяк остался последним живым! Победа маньяка.</b>\n/newgame — сыграть ещё.")
        game.phase = "ended"
        await award_gifts(bot, maniac_alive)
        record_win(maniac_alive)
        return True
    if not mafias_alive and not maniac_alive:
        await bot.send_message(game.chat_id, "🏆 <b>Мафия повержена! Победа мирных жителей.</b>\n/newgame — сыграть ещё.")
        game.phase = "ended"
        await award_gifts(bot, civilians_alive)
        record_win(civilians_alive)
        return True
    if len(civilians_alive) <= 1:
        await bot.send_message(game.chat_id, "😈 <b>Мафия захватила город! Победа мафии.</b>\n/newgame — сыграть ещё.")
        game.phase = "ended"
        await award_gifts(bot, mafias_alive)
        record_win(mafias_alive)
        return True
    return False


def cleanup(game: Game):
    games.pop(game.chat_id, None)
    for uid in list(game_by_user):
        if game_by_user[uid] is game:
            game_by_user.pop(uid, None)


# ---------- Хендлеры ----------

@dp.message(Command("newgame"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_newgame(message: Message):
    old = games.get(message.chat.id)
    if old:
        cleanup(old)
    game = Game(message.chat.id)
    games[message.chat.id] = game
    await message.answer(
        f"🎭 <b>Новая игра в мафию!</b>\n"
        f"Игроков нужно минимум {MIN_PLAYERS} (максимум {MAX_PLAYERS}).\n"
        "Шпион — с 11 игроков, Адвокат — с 14, Маньяк — с 15, Бомж — с 5, Любовница — с 8, Счастливчик — с 9.\n"
        "Каждый пишет <code>/join</code>, затем кто-то запускает <code>/startgame</code>."
    )


@dp.message(Command("join"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_join(message: Message):
    game = games.get(message.chat.id)
    if not game or game.phase != "lobby":
        await message.answer("Сначала /newgame.")
        return
    if message.from_user.id in game.players:
        await message.answer("Ты уже в игре.")
        return
    if len(game.players) >= MAX_PLAYERS:
        await message.answer("Стол полон.")
        return
    name = message.from_user.username and f"@{message.from_user.username}" or message.from_user.first_name
    game.players[message.from_user.id] = Player(message.from_user.id, name)
    game_by_user[message.from_user.id] = game
    await message.answer(f"Игрок {esc(name)} за столом ({len(game.players)}/{MAX_PLAYERS}).")


@dp.message(Command("startgame"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_startgame(message: Message):
    game = games.get(message.chat.id)
    if not game or game.phase != "lobby":
        await message.answer("Нет активного лобби. Создай /newgame.")
        return
    if len(game.players) < MIN_PLAYERS:
        await message.answer(f"Нужно минимум {MIN_PLAYERS} игроков, сейчас {len(game.players)}.")
        return
    n = len(game.players)
    roles, desc = compose_roles(n)
    random.shuffle(roles)
    for p, role in zip(game.players.values(), roles):
        p.role = role
    await message.answer(f"🎲 Роли разданы! Состав: {desc}.")
    await announce_roles(bot, game)
    await begin_night(bot, game)


@dp.callback_query(F.data.startswith("tiebreak:"))
async def on_tiebreak(call: CallbackQuery):
    """Решающий голос Дона при ничьей дневного голосования."""
    target_id = int(call.data.split(":")[1])
    game = game_by_user.get(call.from_user.id)
    if not game or game.phase != "day" or not game.pending_tie:
        await call.answer("Сейчас нет решающего голосования.", show_alert=True)
        return
    don = game.find(call.from_user.id)
    if not don or don.role != ROLE_DON or not don.alive:
        await call.answer("Решающий голос — только у Дона.", show_alert=True)
        return
    if game.mistress_target == don.user_id:
        await call.answer("Ты заглушен — молчи до вечера.", show_alert=True)
        return
    if target_id not in game.pending_tie:
        await call.answer("Этот игрок не в списке кандидатов.", show_alert=True)
        return
    game.pending_tie = None
    lynched = game.players.get(target_id)
    if lynched and game.advocate_target == lynched.user_id:
        await call.message.edit_text("Документы Адвоката сорвали изгнание.")
        await lynch_and_night(bot, game, None)
    else:
        await call.message.edit_text("Решающий голос подан.")
        await lynch_and_night(bot, game, lynched)
    await call.answer()


@dp.message(Command("endgame"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_endgame(message: Message):
    game = games.get(message.chat.id)
    if game:
        cleanup(game)
        await message.answer("Игра сброшена.")


@dp.message(Command("status"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_status(message: Message):
    game = games.get(message.chat.id)
    if not game:
        await message.answer("Игры нет. /newgame")
        return
    lines = [f"Фаза: {game.phase}, день {game.day}." if game.phase != "lobby" else "Лобби."]
    for p in game.players.values():
        state = "жив" if p.alive else "мертв"
        role = f", {ROLE_TITLES[p.role]}" if game.phase == "ended" else ""
        lines.append(f"• {esc(p.name)} — {state}{role}")
    await message.answer("\n".join(lines))


CLAIM_ALIASES = {
    "don": ROLE_DON, "дон": ROLE_DON,
    "mafia": ROLE_MAFIA, "мафия": ROLE_MAFIA,
    "advocate": ROLE_ADVOCATE, "адвокат": ROLE_ADVOCATE,
    "commissar": ROLE_COMMISSAR, "комиссар": ROLE_COMMISSAR,
    "doctor": ROLE_DOCTOR, "доктор": ROLE_DOCTOR,
    "bomzh": ROLE_BOMZH, "бомж": ROLE_BOMZH,
    "lucky": ROLE_LUCKY, "счастливчик": ROLE_LUCKY,
    "mistress": ROLE_MISTRESS, "любовница": ROLE_MISTRESS,
    "spy": ROLE_SPY, "шпион": ROLE_SPY,
    "maniac": ROLE_MANIAC, "маньяк": ROLE_MANIAC,
    "civilian": ROLE_CIVILIAN, "мирный": ROLE_CIVILIAN,
}


@dp.message(Command("claim"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def cmd_claim(message: Message):
    """Публичное раскрытие роли: /claim дон, /claim комиссар и т.д.
    Ведущий не проверяет правдивость — раскрытие это игровое действие.
    Открытые роли учитываются ограничениями: Любовница не глушит открытых мирных,
    Доктор не лечит открытую мафию, Комиссар получает право выстрела."""
    game = games.get(message.chat.id)
    if not game or game.phase in ("lobby", "ended"):
        await message.answer("Игра не идёт.")
        return
    player = game.find(message.from_user.id)
    if not player or not player.alive:
        await message.answer("Раскрыться может только живой участник игры.")
        return
    claimed = CLAIM_ALIASES.get((message.get_args() or "").strip().lower())
    if not claimed:
        await message.answer(
            "Укажи роль: /claim дон | мафия | адвокат | комиссар | доктор | бомж | "
            "счастливчик | любовница | шпион | маньяк | мирный"
        )
        return
    game.revealed.add(player.user_id)
    await message.answer(f"📣 {esc(player.name)} публично раскрылся: <b>{ROLE_TITLES[claimed]}</b>.")


@dp.message(Command("gifts"))
async def cmd_gifts(message: Message):
    if not is_owner(message.from_user.id):
        await message.answer("Команда только для владельца бота.")
        return
    balance = await bot(GetMyStarBalance())
    catalog = await bot(GetAvailableGifts())
    lines = [f"⭐ Баланс бота: {balance.amount} Stars.", ""]
    for g in catalog.gifts:
        upgrade = f", апгрейд +{g.upgrade_star_count}★" if g.upgrade_star_count else ""
        lines.append(f"• {g.name}: {g.star_count}★{upgrade} — id: <code>{g.id}</code>")
    lines += ["",
              "Выбери гифт, впиши его id в gifts_config.json (gift_id), включи gifts_enabled: true.",
              "Пополнить звёзды: /topup"]
    await message.answer("\n".join(lines))


@dp.message(Command("topup"))
async def cmd_topup(message: Message):
    if not is_owner(message.from_user.id):
        await message.answer("Команда только для владельца бота.")
        return
    amount = int(GIFTS_CFG.get("topup_stars", 100))
    await message.answer_invoice(
        title="Пополнение звёзд бота",
        description=f"{amount} Stars на баланс бота — пойдут на награды победителям",
        payload=f"topup:{amount}",
        currency="XTR",
        prices=[LabeledPrice(label="Stars", amount=amount)],
    )


@dp.message(Command("week_top"))
async def cmd_week_top(message: Message):
    board = load_leaderboard()
    top = week_top(board, week_key())
    if not top:
        await message.answer("Побед за эту неделю ещё нет. /week_top обновится после партий.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Лучшие игроки недели</b>"]
    for i, (uid, name, wins) in enumerate(top[:10]):
        icon = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{icon} {esc(name)} — {wins} побед(ы)")
    lines.append("")
    lines.append("Наградить лучшего: /reward_week (владелец бота).")
    await message.answer("\n".join(lines))


@dp.message(Command("reward_week"))
async def cmd_reward_week(message: Message):
    if not is_owner(message.from_user.id):
        await message.answer("Команда только для владельца бота.")
        return
    gift_id = GIFTS_CFG.get("week_gift_id") or GIFTS_CFG.get("gift_id")
    if not gift_id:
        await message.answer("Не задан гифт. Сначала /gifts — и впиши week_gift_id в gifts_config.json.")
        return
    if not GIFTS_CFG.get("gifts_enabled"):
        await message.answer("Награждение выключено (gifts_enabled: false в gifts_config.json).")
        return

    text = str(GIFTS_CFG.get("week_text", "🏆 Лучший игрок недели в мафии!"))[:128]
    upgrade = bool(GIFTS_CFG.get("pay_for_upgrade"))

    # Ручной выбор: /reward_week в ответ на сообщение игрока или /reward_week @ник
    target = None
    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
    elif message.get_args():
        board = load_leaderboard()
        arg = message.get_args().strip().lstrip("@")
        for uid, entry in board.items():
            if entry.get("name", "").lstrip("@").lower() == arg.lower():
                from aiogram.types import User  # локальный импорт для лёгкости
                target = User(id=int(uid), is_bot=False, first_name=entry.get("name", arg))
                break
    if target is None:
        top = week_top(load_leaderboard(), week_key())
        if not top:
            await message.answer("За эту неделю побед ещё нет — награждать некого.")
            return
        if len(top) > 1 and top[0][2] == top[1][2]:
            lines = ["🤝 Лидеры недели делят первое место:",
                     ", ".join(esc(n) for _, n, _ in top[:5]),
                     "Выбери вручную: /reward_week в ответ на сообщение игрока."]
            await message.answer("\n".join(lines))
            return
        _, name, wins = top[0]
        await message.answer(f"🏆 Лучший игрок недели: <b>{esc(name)}</b> — {wins} побед(ы). Дарю награду!")
        await message.bot(SendGift(user_id=top[0][0], gift_id=gift_id, text=text,
                                   pay_for_upgrade=upgrade))
        return

    try:
        await message.bot(SendGift(user_id=target.id, gift_id=gift_id, text=text,
                                   pay_for_upgrade=upgrade))
        await message.answer(f"🎁 Награда отправлена <b>{esc(target.first_name)}</b>!")
    except Exception as e:
        await message.answer(
            f"Не удалось отправить награду ({type(e).__name__}). Проверь баланс Stars бота: /gifts.")


@dp.message(Command("me"))
async def cmd_me(message: Message):
    """Регистрация игрока для живых столов: /me Даша — имя на твоё усмотрение."""
    name = message.get_args().strip() or message.from_user.first_name
    register_user(message.from_user.id, name[:64])
    await message.answer(
        f"✅ Запомнил: <b>{esc(name[:64])}</b>.",
    )
    await message.answer(
        "Теперь ведущий может записывать тебе победы командой /win @" + esc(name.lstrip('@')[:64])
        + ". Если награждение включено — гифт придёт сюда, в личку."
    )


@dp.message(Command("win"))
async def cmd_win(message: Message):
    """Ручная фиксация результата живого стола (роли боту неизвестны).
    /win в ответ на сообщение игрока — победил этот игрок;
    /win @ник @ник2 — победили перечисленные.
    Каждый победитель: +1 победа в неделю, гифт (если включено награждение).
    Команда доступна в группе и личке бота (из лички — по нику из leaderboard).
    """
    if not is_owner(message.from_user.id):
        await message.answer("Команда /win только для владельца бота.")
        return
    gift_id = GIFTS_CFG.get("gift_id")
    enabled = bool(GIFTS_CFG.get("gifts_enabled"))
    upgrade = bool(GIFTS_CFG.get("pay_for_upgrade"))
    text = str(GIFTS_CFG.get("gift_text", ""))[:128]
    winners = []
    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        winners.append((u.id, f"@{u.username}" if u.username else u.first_name))
    elif message.get_args():
        for arg in message.get_args().split():
            hit = find_user_by_name(load_leaderboard(), arg)
            winners.append(hit if hit else (None, f"@{arg}"))
    else:
        await message.answer(
            "Как фиксировать: /win в ответ на сообщение победителя (в группе) "
            "или /win @ник1 @ник2 (можно из лички — игроки должны один раз написать боту /me)."
        )
        return

    if not winners:
        await message.answer("Победители не распознаны.")
        return

    # Запись побед и отправка наград
    board = load_leaderboard()
    wk = week_key()
    ok, failed = [], []
    for uid, name in winners:
        if uid is None:
            failed.append(f"{esc(name)} — не найден в leaderboard (пусть напишет боту или /join в группе)")
            continue
        entry = board.setdefault(str(uid), {"name": name, "wins": {}})
        entry["name"] = name
        entry["wins"][wk] = entry["wins"].get(wk, 0) + 1
        if enabled and gift_id:
            try:
                await message.bot(SendGift(user_id=uid, gift_id=gift_id, text=text,
                                           pay_for_upgrade=upgrade))
                ok.append(esc(name))
            except Exception as e:
                failed.append(f"{esc(name)} — подарок не доставлен ({type(e).__name__}), /gifts для баланса")
        else:
            ok.append(esc(name))
    save_leaderboard(board)

    parts = []
    if ok:
        parts.append("🏆 Победа записана: " + ", ".join(ok))
    if failed:
        parts.append("⚠ " + "; ".join(failed))
    if not enabled or not gift_id:
        parts.append("(гифты выключены — только статистика; включи в gifts_config.json)")
    await message.answer("\n".join(parts))


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=query.invoice_payload.startswith("topup:"))


@dp.message(F.successful_payment)
async def on_successful_payment(message: Message):
    sp = message.successful_payment
    await message.answer(f"⭐ Баланс бота пополнен на {sp.total_amount} Stars. Теперь награды сработают сами!")


async def handle_night_action(call: CallbackQuery, game: Game, action: str, target):
    player = game.find(call.from_user.id)
    if not player or not player.alive or game.phase != "night":
        await call.answer("Сейчас не твоя очередь действия.", show_alert=True)
        return

    if action == "kill":
        if player is not mafia_killer(game):
            await call.answer("Убивает только Дон!", show_alert=True)
            return
        game.mafia_target = target
        await call.message.edit_text("Выбор сделан. Ждём остальных...")
    elif action == "mkill":
        if player.role != ROLE_MANIAC:
            await call.answer("Убивает только Маньяк!", show_alert=True)
            return
        game.maniac_target = target
        await call.message.edit_text("Выбор сделан. Ждём остальных...")
    elif action == "check":
        if player.role != ROLE_COMMISSAR:
            await call.answer("Проверяет только Комиссар!", show_alert=True)
            return
        if game.com_act is not None:
            await call.answer("Одно действие за ночь.", show_alert=True)
            return
        target_player = game.players.get(int(target))
        # Результат выдаём только после конца ночи — чтобы защита адвоката сработала
        # независимо от порядка ночных кликов.
        game.com_act = "check"
        game.comissar_target = int(target)
        game.check_history.setdefault(player.user_id, []).append(target_player.user_id if target_player else -1)
        await call.message.edit_text("Проверка выполнена. Результат придёт после конца ночи...")
    elif action == "heal":
        if player.role != ROLE_DOCTOR:
            await call.answer("Лечит только Доктор!", show_alert=True)
            return
        if target != "skip":
            tgt = game.players.get(int(target))
            if tgt and tgt.user_id in game.revealed and tgt.role in MAFIA_SIDE:
                # Играть против логики: лечить открытую мафию запрещено
                await call.answer("Открытую мафию лечить нельзя.", show_alert=True)
                return
        game.doctor_target = "skip" if target == "skip" else int(target)
        await call.message.edit_text("Выбор сделан. Ждём остальных...")
    elif action == "protect":
        if player.role != ROLE_ADVOCATE:
            await call.answer("Готовит документы только Адвокат!", show_alert=True)
            return
        game.advocate_target = target
        await call.message.edit_text("Документы готовы. Ждём остальных...")
    elif action == "visit":
        if player.role != ROLE_BOMZH:
            await call.answer("Ходит только Бомж!", show_alert=True)
            return
        game.bomzh_target = target
        await call.message.edit_text("Выбор сделан. Ждём остальных...")
    elif action == "mute":
        if player.role != ROLE_MISTRESS:
            await call.answer("Глушит только Любовница!", show_alert=True)
            return
        tgt = game.players.get(int(target))
        if tgt and tgt.user_id in game.revealed and tgt.role not in MAFIA_SIDE and tgt.role not in SOLO_SIDE:
            # Открытых мирных глушить нельзя (правило Mafioso)
            await call.answer("Открытых мирных глушить нельзя.", show_alert=True)
            return
        game.mistress_target = target
        await call.message.edit_text("Выбор сделан. Ждём остальных...")
    elif action == "shoot":
        if player.role != ROLE_COMMISSAR:
            await call.answer("Стреляет только Комиссар!", show_alert=True)
            return
        if game.com_act is not None:
            await call.answer("Одно действие за ночь.", show_alert=True)
            return
        if not can_shoot(game):
            await call.answer("Сейчас стрелять нельзя.", show_alert=True)
            return
        game.com_act = "shoot"
        game.comissar_shot = target
        await call.message.edit_text("Выстрел готов. Ждём остальных...")

    if night_ready(game):
        await resolve_night(bot, game)


@dp.callback_query(F.data.startswith("act:"))
async def on_action(call: CallbackQuery):
    _, action, target = call.data.split(":")
    game = game_by_user.get(call.from_user.id)
    if not game:
        await call.answer("Игра не найдена.", show_alert=True)
        return
    await handle_night_action(call, game, action, int(target) if target != "skip" else "skip")
    await call.answer()


@dp.callback_query(F.data.startswith("vote:"))
async def on_vote(call: CallbackQuery):
    target_id = int(call.data.split(":")[1])
    game = game_by_user.get(call.from_user.id)
    if not game or game.phase != "day":
        await call.answer("Сейчас не голосование.", show_alert=True)
        return
    voter = game.find(call.from_user.id)
    if not voter or not voter.alive:
        await call.answer("Мёртвые не голосуют.", show_alert=True)
        return
    if game.pending_tie:
        await call.answer("Идёт решающий голос Дона.", show_alert=True)
        return
    if game.mistress_target == voter.user_id:
        await call.answer("Ты заглушен — молчи до вечера.", show_alert=True)
        return
    if voter.user_id in game.votes:
        await call.answer("Голос уже отдан.", show_alert=True)
        return
    target = game.players.get(target_id)
    if not target or not target.alive:
        await call.answer("Цель вне игры.", show_alert=True)
        return
    game.votes[voter.user_id] = target_id
    await call.answer(f"Голос за {target.name} принят.")
    # Заглушенные Любовницей не голосуют — ждём только остальных живых
    expected = len([p for p in game.alive() if p.user_id != game.mistress_target])
    if len(game.votes) >= expected:
        await resolve_day(bot, game)


@dp.message(F.chat.type == ChatType.PRIVATE)
async def dm_fallback(message: Message):
    await message.answer(
        "Я ведущий мафии. Роли и ночные действия приходят кнопками во время игры.\n"
        "Если играешь — нажми /start в группе и дождись раздачи ролей."
    )


@dp.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def group_fallback(message: Message):
    pass  # свободное обсуждение в чате — ведущий не вмешивается


async def main():
    global bot
    if BOT_TOKEN.startswith("PASTE_"):
        raise SystemExit("Вставь токен бота в BOT_TOKEN.")
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
