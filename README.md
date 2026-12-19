# Мод «Тёмная энергия 10000» — Heroes of Might and Magic V: Tribes of the East 3.1

> **Актуальная задача:** timed-мод для **Heroes V Online 3.1.7 by Pioneer** —
> 200, затем +1000 каждые 14 игровых дней, timed-лимит 10000 с последним +800.
> В [`DarkEnergy_Timed/`](DarkEnergy_Timed/README.md) есть hash-pinned arena-ref
> candidate, format-2 native patcher и пройденная x86-эмуляция cave. Точная
> Pioneer identity и runtime (refill, save/load, multiplayer, launcher) ещё не
> подтверждены, поэтому это experimental candidate, не готовый установочный мод.
> Статический вариант ниже не является timed-решением.

База тёмной энергии Некрополиса: **250 → 10000** (`<EnergyBase>` в
`GameMechanics/RPGStats/DefaultStats.xdb` из `data/a2p1-data.pak`).

## Как поставить

1. Установи Python 3 (https://www.python.org, галочка «Add python.exe to PATH»).
2. Открой папку `DarkEnergy_10000` и дважды кликни `build_mod.bat`.
3. Вставь путь к папке игры Tribes of the East 3.1 и нажми Enter.
4. Запусти игру — полоска тёмной энергии у некроманта покажет ~10000.

Подробная инструкция, ручная установка без Python, строгий лимит и удаление —
в [`DarkEnergy_10000/README.md`](DarkEnergy_10000/README.md).

## Почему мод собирается из твоей игры

`DefaultStats.xdb` — файл из `a2p1-data.pak` твоей копии игры. Он отличается
между версиями, а файл из `data.pak` для 3.1 не подходит (баги у грифонов
и чемпионов). Поэтому `build_mod.py` достаёт файл из твоего `.pak`, меняет
только `<EnergyBase>` на 10000 и упаковывает в `DarkEnergy_10000.h5u`
для папки `UserMODs`. Никаких чужих игровых файлов в репозитории нет.

## Файлы

| Файл | Назначение |
|---|---|
| `DarkEnergy_10000/build_mod.bat` | Сборка в один клик (Windows) |
| `DarkEnergy_10000/build_mod.py` | Сборщик: `.pak` → `.h5u`, только stdlib |
| `DarkEnergy_10000/example_patch.diff` | Пример правки (ваниль → мод) |
| `DarkEnergy_10000/tests/` | Тесты сборки |
| `DarkEnergy_10000/dist/` | Сюда падает готовый `.h5u` (генерируется локально) |
