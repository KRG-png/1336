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
- каждые **7 полных игровых дней (неделю)** — **+1000**;
- timed-составляющая ограничена **30000**;
- на 30-й неделе последний шаг — **+800** (`29200 → 30000`), затем значение
  остаётся 30000;
- бонусы за героев, Necromancy Amplifier и Грааль сохраняются и **не
  ограничиваются** timed-лимитом 30000;
- engine spending/clamp/refill код не патчится, но его runtime-поведение ещё
  требует проверки в целевой игре.

Внутренний absolute day начинается с `0`, а Lua `GetDate(DAY)` — с `1`.
Формула: `min(30000, 200 + 1000 * (elapsed_day // 7))`.

Границы:

| Полных дней | Lua `GetDate(DAY)` | Timed `EnergyBase` | Прирост |
|---:|---:|---:|---:|
| 0 | 1 | 200 | старт |
| 7 | 8 | 1200 | +1000 |
| 14 | 15 | 2200 | +1000 |
| 21 | 22 | 3200 | +1000 |
| 28 | 29 | 4200 | +1000 |
| 35 | 36 | 5200 | +1000 |
| 42 | 43 | 6200 | +1000 |
| 49 | 50 | 7200 | +1000 |
| 56 | 57 | 8200 | +1000 |
| 63 | 64 | 9200 | +1000 |
| 70 | 71 | 10200 | +1000 |
| 77 | 78 | 11200 | +1000 |
| 84 | 85 | 12200 | +1000 |
| 91 | 92 | 13200 | +1000 |
| 98 | 99 | 14200 | +1000 |
| 105 | 106 | 15200 | +1000 |
| 112 | 113 | 16200 | +1000 |
| 119 | 120 | 17200 | +1000 |
| 126 | 127 | 18200 | +1000 |
| 133 | 134 | 19200 | +1000 |
| 140 | 141 | 20200 | +1000 |
| 147 | 148 | 21200 | +1000 |
| 154 | 155 | 22200 | +1000 |
| 161 | 162 | 23200 | +1000 |
| 168 | 169 | 24200 | +1000 |
| 175 | 176 | 25200 | +1000 |
| 182 | 183 | 26200 | +1000 |
| 189 | 190 | 27200 | +1000 |
| 196 | 197 | 28200 | +1000 |
| 203 | 204 | 29200 | +1000 |
| 210 | 211 | 30000 | **+800** |
| дальше | дальше | 30000 | 0 |

Общий пул движка = timed `EnergyBase` + обычные бонусы. Например, timed
30000 и дополнительные 337 дают 30337, а не обрезанные 30000.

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
1/8/15/204/210/211/218, bonuses сверх 30000, spending, clamp, еженедельный refill,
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
