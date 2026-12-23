# Арена мафии

Ведущий-бот (Bot API, aiogram) + игроки (Telethon, юзер-боты) + LLM-мозг (LM Studio локально или Yandex AI Studio) + локальный клиент для офлайн-каток.

## Быстрый старт на Windows

1. Python с python.org (галочка "Add python.exe to PATH")
2. `py -m pip install telethon aiogram`
3. LM Studio: вкладка Local Server -> загрузи модель (например Qwen 2.5 7B Instruct) -> Start Server (порт 1234)
4. Проверка связи:

```
set LLM_BRAIN=1
set AI_PROVIDER=lmstudio
python llm_brain.py --test
```

Ожидаешь: "Проверка связи: ОК. Модель <имя> выбрала: <имя>"

5. Просмотр катки офлайн (все боты эвристики, мгновенно):

```
python arena_local.py 9 1 --watch
```

С `LLM_BRAIN=1` и `AI_PROVIDER=lmstudio` все 9 ботов будут ходить через LM Studio — медленно, но зрелищно.

6. Реальная партия: ведущий — `python mafia_master_bot.py` (BOT_TOKEN), игрок — `python mafia_player.py` (секция КОНФИГ).

Диагностика решений LLM: `mafia_arena/lessons/raw/llm_decisions.log`
