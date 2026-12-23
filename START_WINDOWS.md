# Арена мафии на Windows

## 1. Python
Ставится с python.org (галочка "Add python.exe to PATH"!).

## 2. Пакеты (один раз)
    py -m pip install telethon aiogram

## 3. LM Studio
1. Вкладка Local Server -> загрузи модель (например, Qwen 2.5 7B Instruct)
2. Start Server (порт 1234)

## 4. Проверка связи с моделью
    set LLM_BRAIN=1
    set AI_PROVIDER=lmstudio
    python llm_brain.py --test

Ждём: "Проверка связи: ОК. Модель <имя> выбрала: <имя>"

## 5. Просмотр катки офлайн
    python arena_local.py 9 1 --watch

(при LLM_BRAIN=1 и lmstudio все 9 ботов будут ходить через LM Studio — медленно)

## 6. Реальная партия (бот-игрок с LLM-мозгом)
В mafia_arena/mafia_player.py секция КОНФИГ: API_ID, API_HASH, PHONE, SESSION,
GAME_CHAT_ID (группа-арена), MASTER_BOT_ID (id ведущего-бота).

    set LLM_BRAIN=1
    set AI_PROVIDER=lmstudio
    python mafia_player.py

Диагностика решений: mafia_arena/lessons/raw/llm_decisions.log
