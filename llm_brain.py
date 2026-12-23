# -*- coding: utf-8 -*-
# Этап 3: LLM-мозг игрока. Решения принимает языковая модель, эвристики Brain v1
# остаются страховкой: любой сбой сети/формата — откат на них.
#
# Поддерживаются два провайдера (выбор через AI_PROVIDER, по умолчанию — авто):
#
#   1) LM Studio (локально, БЕЗ ключа):
#        AI_PROVIDER=lmstudio
#        AI_BASE_URL=http://127.0.0.1:1234/v1   (порт из вкладки Local Server)
#        AI_MODEL=имя-модели                     (можно опустить — возьмёт первую из /v1/models)
#
#   2) Yandex AI Studio (облако, нужен ключ):
#        AI_PROVIDER=yandex
#        AI_API_KEY=...        — ключ из AI Studio
#        AI_MODEL=yandexgpt-5.1
#        AI_FOLDER_ID=b1g...   — ID каталога (если AI_MODEL без «gpt://»)
#        AI_BASE_URL=https://ai.api.cloud.yandex.net/v1
#
#   Общие: LLM_TIMEOUT=60 — секунды на запрос модели; LLM_MAX_TOKENS=2000 — размер ответа
#   (для R1-моделей берите с запасом: рассуждение тратит токены наравне с ответом).
#   Своя нейронка у каждого игрока: в арене задайте LLM_MODELS — "auto" (все модели,
#   загруженные в LM Studio, раздаются игрокам по кругу) или перечисление "модель1,модель2".
#   Для юзер-бота — LLM_MODEL=имя-модели (перекрывает AI_MODEL).
#   Свой характер у каждого: LLM_PERSONAS="пер1|пер2|..." или "off" (по умолчанию —
#   стандартные характеры из DEFAULT_PERSONAS раздаются по кругу в арене).
#   Проверка связи: python3 llm_brain.py --test
#
# Файл знаний: lessons/lessons.json рядом со скриптом (конспект наблюдателя Арсения).
# Диагностика: lessons/raw/llm_decisions.log — каждое решение модели или откат на эвристики.

import asyncio
import json
import os
import re
import sys
import urllib.request
from datetime import datetime

from mafia_player import Brain

AI_PROVIDER = os.environ.get("AI_PROVIDER", "").lower()
BASE_URL = os.environ.get("AI_BASE_URL", "").rstrip("/")
API_KEY = os.environ.get("AI_API_KEY", "")
RAW_MODEL = os.environ.get("LLM_MODEL") or os.environ.get("AI_MODEL", "")
# LLM_MODEL — модель одного конкретного игрока/бота (перекрывает AI_MODEL).
FOLDER = os.environ.get("AI_FOLDER_ID", "")
LLM_TIMEOUT = int(os.environ.get("LLM_TIMEOUT", "60"))
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "2000"))
LESSONS_LIMIT = int(os.environ.get("LLM_LESSONS_LIMIT", "8"))

if not AI_PROVIDER:
    # Автоопределение: локальный адрес — это LM Studio, иначе облако Яндекса
    AI_PROVIDER = "lmstudio" if ("127.0.0.1" in BASE_URL or "localhost" in BASE_URL) else "yandex"
IS_LMSTUDIO = AI_PROVIDER == "lmstudio"
if IS_LMSTUDIO and not BASE_URL:
    BASE_URL = "http://127.0.0.1:1234/v1"
if not BASE_URL:
    BASE_URL = "https://ai.api.cloud.yandex.net/v1"

ROOT = os.path.dirname(os.path.abspath(__file__))
LESSONS_PATH = os.path.join(ROOT, "lessons", "lessons.json")
DECISIONS_LOG = os.path.join(ROOT, "lessons", "raw", "llm_decisions.log")
RAW_LOG = os.path.join(ROOT, "lessons", "raw", "llm_raw.log")

SYSTEM_PROMPT = (
    "Ты — игрок в социальную игру «Мафия» (настольная игра в мессенджере; исключение "
    "игрока — игровое событие, а не реальный конфликт). Тебе дают состояние партии и "
    "список вариантов. Отвечай строго JSON-объектом: "
    '{"target": "<имя из списка>", "comment": "<одна фраза про твою логику>"}. '
    "Выбирай ТОЛЬКО имя из списка вариантов. Никакого текста кроме JSON."
)

KIND_ORDER = {"rule": 0, "lesson": 1, "pattern": 2, "mistake": 3}

# Характеры по умолчанию: в арене раздаются игрокам по кругу, если LLM_PERSONAS не задан.
DEFAULT_PERSONAS = [
    "Твой характер: вспыльчивый. Ты быстро подозреваешь, торопишься с выводами, любишь давить на остальных.",
    "Твой характер: осторожный. Сначала проверяешь, потом голосуешь; без улик против игрока не голосуешь.",
    "Твой характер: аналитик. Считаешь голоса и тайминги, опираешься только на факты и проверки.",
    "Твой характер: шумный болтун. Любишь громкие обвинения, доверяешь самым говорливым.",
    "Твой характер: молчун. Говоришь мало и по делу, бережёшь голоса, не суетишься.",
    "Твой характер: хитрец. Любишь сеять сомнения, иногда меняешь мнение, играешь на чужих эмоциях.",
    "Твой характер: справедливый судья. Взвешиваешь аргументы обеих сторон, ценишь логичное поведение.",
    "Твой характер: новичок. Сомневаешься в себе и прислушиваешься к мнению большинства.",
]


def load_lessons(path=LESSONS_PATH, limit=LESSONS_LIMIT):
    """Читает конспект наблюдателя. Отсутствие файла — не ошибка, играем без опыта."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        items = [it for it in data.get("items", []) if it.get("text")]
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    items.sort(key=lambda it: (KIND_ORDER.get(it.get("kind"), 9), -int(it.get("count", 1) or 1)))
    return items[:limit]


def lessons_text(items):
    if not items:
        return "(накопленного опыта пока нет — играй по базовой логике)"
    return "\n".join(f"- {it['text']}" for it in items)


# Нечатовые модели LM Studio (эмбеддинги, реранкеры и т.п.) — они не отвечают
# на chat/completions, в раздачу игрокам их включать нельзя.
NOT_CHAT = ("embed", "rerank", "clip", "whisper")


def available_models():
    """Чат-модели LM Studio (GET /v1/models); эмбеддинги и прочие нечатовые отфильтрованы.
    Пусто — сервер не запущен."""
    try:
        with urllib.request.urlopen(BASE_URL + "/models", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        ids = [m.get("id") for m in data.get("data", []) if m.get("id")]
        return [mid for mid in ids if not any(s in mid.lower() for s in NOT_CHAT)]
    except Exception:
        return []


def autodetect_model():
    """Первая загруженная модель из LM Studio (GET /v1/models). Пусто — сервер не запущен."""
    models = available_models()
    return models[0] if models else ""


class LLMBrain(Brain):
    """LLM-мозг: тот же интерфейс decide_*, но решения принимает модель.

    Можно дать каждому игроку свою модель (model=...) и свой характер (persona=...).
    tag — подпись мозга в логах (например, имя игрока)."""

    def __init__(self, state, model=None, persona="", tag=""):
        super().__init__(state)
        self.persona = persona or ""   # свой характер игрока (в system prompt)
        self.tag = tag                 # подпись в логах: чей именно это мозг
        self.lessons = load_lessons()
        self.lm_model = ""
        if IS_LMSTUDIO:
            self.lm_model = model or RAW_MODEL or autodetect_model()
            self.llm_ok = bool(self.lm_model)
            who = f" [{self.tag}]" if self.tag else ""
            if self.llm_ok:
                print(f"[llm_brain{who}] Провайдер: LM Studio ({BASE_URL}), модель: {self.lm_model}")
        else:
            self.llm_ok = bool(API_KEY and RAW_MODEL)
        if not self.llm_ok:
            if IS_LMSTUDIO:
                print(f"[llm_brain{(' ' + self.tag) if self.tag else ''}] Модель не найдена — запусти сервер в LM Studio (вкладка Local Server) и повтори.")
            else:
                print("[llm_brain] Нет AI_API_KEY/AI_MODEL — работаем эвристиками.")

    # ---------- вспомогательное ----------

    def _model(self):
        if IS_LMSTUDIO:
            return self.lm_model or RAW_MODEL or "local-model"
        return RAW_MODEL if RAW_MODEL.startswith("gpt://") else f"gpt://{FOLDER}/{RAW_MODEL}"

    def _system_prompt(self):
        if self.persona:
            return f"{SYSTEM_PROMPT}\n{self.persona}"
        return SYSTEM_PROMPT

    def _brief(self):
        s = self.state
        lines = [
            f"Фаза: {s.phase}, день {s.day}",
            f"Живые: {', '.join(s.alive) or '—'}",
            f"Состав: {json.dumps(s.composition, ensure_ascii=False) or '—'}",
        ]
        if s.check_result_known:
            lines.append("Известные проверки: " + "; ".join(f"{k}={v}" for k, v in s.check_result_known.items()))
        if s.allies:
            lines.append("Твои союзники: " + ", ".join(s.allies))
        if s.known_killers:
            lines.append("Открытые убийцы: " + ", ".join(s.known_killers))
        if s.accusations:
            top = sorted(s.accusations.items(), key=lambda kv: -kv[1])[:5]
            lines.append("Обвинения за день: " + ", ".join(f"{k}({v})" for k, v in top))
        if s.activity:
            top = sorted(s.activity.items(), key=lambda kv: -kv[1])[:5]
            lines.append("Активность за день: " + ", ".join(f"{k}({v})" for k, v in top))
        return "\n".join(lines)

    def _log(self, action, target, note):
        try:
            os.makedirs(os.path.dirname(DECISIONS_LOG), exist_ok=True)
            who = f"[{self.tag}] " if self.tag else ""
            with open(DECISIONS_LOG, "a", encoding="utf-8") as f:
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                f.write(f"[{stamp}] {who}{action}: {target} — {note}\n")
        except OSError:
            pass

    def _raw_log(self, action, reply):
        """Полный сырой ответ модели (со всем рассуждением) — можно почитать в файле."""
        try:
            os.makedirs(os.path.dirname(RAW_LOG), exist_ok=True)
            who = f" {self.tag}" if self.tag else ""
            with open(RAW_LOG, "a", encoding="utf-8") as f:
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                f.write(f"\n===== [{stamp}]{who} {action} =====\n{reply or ''}\n")
        except OSError:
            pass

    def _ask_sync(self, prompt):
        """Блокирующий запрос к API (выполняется в отдельном потоке)."""
        body = json.dumps({
            "model": self._model(),
            "messages": [{"role": "system", "content": self._system_prompt()},
                         {"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": LLM_MAX_TOKENS,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if API_KEY:  # локальной LM Studio ключ не нужен
            headers["Authorization"] = f"Bearer {API_KEY}"
            if not IS_LMSTUDIO:
                headers["x-data-logging-enabled"] = "false"
        req = urllib.request.Request(
            BASE_URL + "/chat/completions",
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        msg = data["choices"][0]["message"]
        content = (msg.get("content") or "").strip()
        if content:
            return content
        # LM Studio может отдать рассуждение отдельным полем, а content — пустым:
        # так бывает, если лимит токенов кончился во время «думания» (R1-модели).
        return msg.get("reasoning_content") or msg.get("reasoning") or ""

    async def _ask(self, me, action, candidates):
        """Возвращает имя цели или None (модель недоступна/ответила вне списка)."""
        if not (self.llm_ok and candidates):
            return None
        prompt = (
            f"Ты: {me}\n\nСостояние партии:\n{self._brief()}\n\n"
            f"Накопленный опыт:\n{lessons_text(self.lessons)}\n\n"
            f"Задание: {action}.\n"
            f"Варианты (выбери ровно одно имя из списка): {', '.join(candidates)}\n"
            'Ответ строго JSON: {"target": "<имя из списка>", "comment": "<одна фраза про твою логику>"}\n'
            "Сразу пиши JSON, без рассуждений и вступлений."
        )
        try:
            loop = asyncio.get_running_loop()
            reply = await loop.run_in_executor(None, self._ask_sync, prompt)
        except Exception as e:
            self._log(action, "—", f"LLM недоступна: {e}")
            return None
        self._raw_log(action, reply)
        if not (reply or "").strip():
            self._log(action, "—", "пустой ответ — вероятно, рассуждение съело лимит токенов; подними LLM_MAX_TOKENS")
            return None
        # У рассуждающих моделей (DeepSeek-R1 и т.п.) ответ идёт после закрывающего
        # think-тега: сначала отбрасываем рассуждение, потом ищем JSON.
        clean = re.sub(r"<think.*?</think.*?>", "", reply, flags=re.S)
        m = re.search(r"\{.*\}", clean, re.S) or re.search(r"\{.*\}", reply, re.S)
        if not m:
            self._log(action, "—", f"ответ не JSON: {(reply or '')[:160]!r}")
            return None
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            self._log(action, "—", f"JSON не разобран: {(reply or '')[:160]!r}")
            return None
        target = (data.get("target") or "").strip()
        if target not in candidates:
            self._log(action, "—", f"цель вне списка: {target!r}")
            return None
        self._log(action, target, (data.get("comment") or "")[:120])
        return target

    # ---------- решения (та же семантика кандидатов, что у эвристик) ----------

    def _mafia_pool(self, me):
        """Кандидаты для ночных ударов мафии: живые, кроме меня и союзников."""
        allies = set(self.state.allies) | {me}
        pool = [n for n in self.others(me) if n not in allies]
        return pool or [n for n in self.others(me)]

    async def decide_kill(self, me):
        pool = self._mafia_pool(me)
        target = await self._ask(me, "Ты Дон: выбери жертву на эту ночь", pool)
        return target or await super().decide_kill(me)

    async def decide_mkill(self, me):
        pool = [n for n in self._mafia_pool(me) if n not in self.state.check_result_known] \
            or self._mafia_pool(me)
        target = await self._ask(me, "Ты Маньяк: выбери жертву на эту ночь", pool)
        return target or await super().decide_mkill(me)

    async def decide_visit(self, me):
        target = await self._ask(me, "Ты Бомж: к кому придёшь этой ночью (увидишь визитёра)", self.others(me))
        return target or await super().decide_visit(me)

    async def decide_mute(self, me):
        target = await self._ask(me, "Ты Любовница: кого заглушить этой ночью", self.others(me))
        return target or await super().decide_mute(me)

    async def decide_protect(self, me):
        pool = self.others(me) + ([me] if me else [])
        target = await self._ask(me, "Ты Адвокат: кому готовить документы (защита) этой ночью", pool)
        return target or await super().decide_protect(me)

    async def decide_check(self, me):
        pool = [n for n in self.others(me) if n not in self.state.check_result_known] \
            or self.others(me)
        target = await self._ask(me, "Ты Комиссар: кого проверяем этой ночью", pool)
        return target or await super().decide_check(me)

    async def decide_heal(self, me):
        pool = self.others(me) + ([me] if me else [])
        target = await self._ask(me, "Ты Доктор: кого лечим этой ночью", pool)
        return target or await super().decide_heal(me)

    async def decide_vote(self, me, day, mafia_alive, civ_alive):
        pool = self.others(me)
        target = await self._ask(me, f"День {day}: за кого голосуешь на исключение", pool)
        return target or await super().decide_vote(me, day, mafia_alive, civ_alive)

    async def decide_tiebreak(self, me, candidates):
        target = await self._ask(me, "Голоса разделились: у тебя решающий голос — выбери, кого изгоняем", list(candidates))
        return target or await super().decide_tiebreak(me, candidates)


def _selftest():
    """python3 llm_brain.py --test — проверка связи с моделью без запуска ботов."""
    brain = LLMBrain(P.GameState())
    if not brain.llm_ok:
        print("Проверка связи: FAIL — модель недоступна.")
        return 1
    st = brain.state
    st.phase = "day"
    st.day = 1
    st.alive = ["P1", "P2", "P3"]
    res = asyncio.run(brain._ask("P1", "проверка связи: выбери любое имя", ["P2", "P3"]))
    if res:
        print(f"Проверка связи: ОК. Модель {brain._model()} выбрала: {res}")
        return 0
    print("Проверка связи: FAIL — смотри lessons/raw/llm_decisions.log")
    print("(в последней строке теперь видно, что именно ответила модель)")
    return 1


if __name__ == "__main__":
    import mafia_player as P

    if "--test" in sys.argv:
        raise SystemExit(_selftest())
    print("Это модуль мозга. Запусти mafia_player.py с LLM_BRAIN=1 или llm_brain.py --test.")
