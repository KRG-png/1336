# Тёмная энергия по игровому времени — Heroes V Online 3.1.7 by Pioneer

## Статус: experimental candidate, не готовый установочный мод

Для root arena-ref EXE с SHA-256
`d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21`
теперь есть format-2 layout, safety-checked patcher и воспроизводимая проверка
emitted x86-кода. Статические проверки и эмуляция cave на синтетических
объектах прошли.

**Точная идентичность EXE как Pioneer 3.1.7 независимо не подтверждена. Игра
не запускалась.** Не проверены реальные refill/current pool, save/load,
multiplayer, launcher/anti-cheat и игровой UI. Поэтому собранный EXE пока
нельзя выдавать за проверенное Pioneer-решение. Подробные доказательства и
ограничения — в [TARGET_VERIFICATION.md](TARGET_VERIFICATION.md).

Для другого EXE нужен отдельный layout, выведенный из его байтов. PEST,
vanilla ToE и MMH55 addresses не подставляются. Patcher сверяет SHA-256 и при
несовпадении ничего не записывает. Исходные EXE/PAK не изменяются; выходной
файл уже существовать не должен. Перед любым экспериментом нужен backup.

## Принятое поведение

Растёт **только timed-составляющая `EnergyBase`**:

- старт — **200**;
- каждые **7 полных игровых дней (неделю)** — **+500**;
- timed-составляющая ограничена **10000**;
- на 20-й неделе последний шаг — **+300** (`9700 → 10000`), затем значение
  остаётся 10000;
- бонусы за героев, Necromancy Amplifier и Грааль сохраняются и **не
  ограничиваются** общей суммой 10000;
- engine spending/clamp/refill код не патчится, но его runtime-поведение ещё
  требует проверки в целевой игре.

Внутренний absolute day начинается с `0`, а Lua `GetDate(DAY)` — с `1`.
Формула: `min(10000, 200 + 500 * (elapsed_day // 7))`.

Границы:

| Полных дней | Lua `GetDate(DAY)` | Timed `EnergyBase` | Прирост |
|---:|---:|---:|---:|
| 0 | 1 | 200 | старт |
| 7 | 8 | 700 | +500 |
| 14 | 15 | 1200 | +500 |
| 21 | 22 | 1700 | +500 |
| 28 | 29 | 2200 | +500 |
| 35 | 36 | 2700 | +500 |
| 42 | 43 | 3200 | +500 |
| 49 | 50 | 3700 | +500 |
| 56 | 57 | 4200 | +500 |
| 63 | 64 | 4700 | +500 |
| 70 | 71 | 5200 | +500 |
| 77 | 78 | 5700 | +500 |
| 84 | 85 | 6200 | +500 |
| 91 | 92 | 6700 | +500 |
| 98 | 99 | 7200 | +500 |
| 105 | 106 | 7700 | +500 |
| 112 | 113 | 8200 | +500 |
| 119 | 120 | 8700 | +500 |
| 126 | 127 | 9200 | +500 |
| 133 | 134 | 9700 | +500 |
| 140 | 141 | 10000 | **+300** |
| дальше | дальше | 10000 | 0 |

Общий лимит движка = timed `EnergyBase` + обычные бонусы. Например, timed
10000 и дополнительные 337 дают 10337, а не обрезанные 10000.

## Что исправлено в native-части

- Доказан constructor-based путь `IPlayer -> CWorld`: complete
  `CPlayer+0x244` соответствует `IPlayer+0x228`; IPlayer subobject находится в
  complete object `+0x1c`, его slot `0` возвращает сохранённый мир.
- Format 2 разделяет complete-object и IPlayer-subobject offsets и отклоняет
  старый format 1.
- World day getter реально вызывается через CWorld slot `+0xa8`. Он возвращает
  `date = world+0x48`; cave читает zero-based absolute day из `[date+0]`.
  Lua `DAY=0` затем делает `[date]+1`; `DAY_OF_WEEK=3` использует `[date] mod 7 + 1`.
- Cave проверяет оба vtable и оба точных адреса getter’ов. При неожиданном
  объекте/getter или отрицательном дне сохраняется оригинальный `EnergyBase`.
- Эмулятор проверил границы формулы, fallback paths и сохранение регистров /
  arithmetic flags. Это не заменяет запуск игры.

## Файлы

- `curve.py` — абсолютная формула и преобразование Lua/day; загрузка сейва не
  накапливает ошибку по дизайну.
- `native_patch.py` — stdlib PE32 patcher с format-2 layout, hash-pinning,
  проверками getter/vtable, ASLR/overlay и atomic output.
- `arena-ref-layout.json` — layout только для указанного выше arena-ref hash;
  это candidate, не подтверждение Pioneer identity.
- `verify_target.py` — статическая проверка и запуск созданного cave в
  optional Unicorn на синтетических объектах; ничего не записывает.
- `data_mod.py` — optional base-200 data fallback builder; сам по себе не
  создаёт расписание.
- `build_timed.py` — staged-сборка EXE+H5U+manifest либо явный `--native-only`
  режим EXE+manifest; при ошибке не оставляет частичный deliverable.
- `TARGET_VERIFICATION.md` — адреса, machine-code evidence и непроверенные
  runtime-вопросы.
- `tests/` — формула, PE-безопасность, hash-pinning, staged/native-only сборка
  и optional x86-эмуляция.

## Сборка candidate для точного arena-ref EXE

Из корня репозитория:

```bash
python DarkEnergy_Timed/build_timed.py \
  --exe "/path/to/H5_Game.exe" \
  --layout DarkEnergy_Timed/arena-ref-layout.json \
  --native-only \
  --output-dir DarkEnergy_Timed/dist
```

Команда создаёт только `H5_Game_Timed.exe` и `manifest.json`. Она не устанавливает
мод и не перезаписывает исходники. `--native-only` выбран явно, потому что в
supplied arena-ref PAK нет standalone `GameMechanics/RPGStats/DefaultStats.xdb`.
В manifest фиксируется отсутствие H5U и непроверенный runtime.

Обычный режим остаётся доступен для layout/PAK, где standalone stats действительно
есть:

```bash
python DarkEnergy_Timed/build_timed.py \
  --exe "/path/to/H5_Game.exe" \
  --pak "/path/to/a2p1-data.pak" \
  --layout "/path/to/verified-layout.json" \
  --output-dir DarkEnergy_Timed/dist
```

Для supplied arena-ref PAK обычный режим должен завершиться ошибкой missing
`DefaultStats.xdb`; это ожидаемая защита от ложного data-fallback.

## Проверка перед любым использованием

```bash
PYTHONPATH=/path/to/unicorn python DarkEnergy_Timed/verify_target.py \
  --exe "/path/to/H5_Game.exe" \
  --layout DarkEnergy_Timed/arena-ref-layout.json
```

Затем на отдельной offline-копии Windows/Pioneer нужно проверить дни
1/8/15/127/134/141, bonuses сверх 10000, spending, clamp, еженедельный refill,
save/load вокруг границы и multiplayer без desync. Для онлайн-игры все участники
dолжны использовать одинаковый mod и game data; совместимость с launcher/
anti-cheat Pioneer отдельно не доказана.

## Тесты

```bash
python -m unittest discover -s DarkEnergy_Timed/tests -v
python -m unittest discover -s DarkEnergy_10000/tests -v
```

При установленном optional Unicorn timed-nабор содержит **30 выполняемых
тестов**. Без Unicorn **26 тестов выполняются, 4 эмуляционных пропускаются**.
Отдельный статический набор содержит **9 тестов**. Даже зелёные тесты не
подтверждают Pioneer compatibility или gameplay.
