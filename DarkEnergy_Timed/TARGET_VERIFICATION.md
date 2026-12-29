# Проверка native-layout для arena-ref candidate

## Границы доказательства

Этот документ относится **только** к root `H5_Game.exe` из arena-ref со
SHA-256 `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21`.
Независимый маркер «Heroes V Online 3.1.7 by Pioneer» в EXE не найден, поэтому
идентичность именно Pioneer **не считается подтверждённой**. Адреса PEST,
vanilla ToE и MMH55 сюда не переносятся.

Выполнены статическая байтовая/RTTI-проверка, сборка отдельной копии и x86-
эмуляция emitted cave на синтетических объектах. **Игра не запускалась**: нет
проверки реальных объектов, еженедельного refill, текущего пула, save/load,
multiplayer, launcher/anti-cheat и совместимости Pioneer.

## Исходные файлы

| Файл | Размер | SHA-256 |
|---|---:|---|
| `H5_Game.exe` | 13 089 792 | `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21` |
| `a2p1-data.pak` | 13 791 897 | `ba4fabbd4cb74f92964447371603eaddf60963812a6714cef2e64ae85835779f` |

PAK является читаемым ZIP из 920 записей, но standalone
`GameMechanics/RPGStats/DefaultStats.xdb` в нём отсутствует. Значения из
`types.xml` не являются доказательством runtime-значений статистик. Поэтому для этого
архива нужен явный `--native-only`; обычная EXE+H5U сборка должна отказаться,
а не молча пропустить data-fallback.

## EnergyBase patch site

| Элемент | Адрес/значение |
|---|---|
| Energy calculation entry | `0x00c26360` |
| Patch site | `0x00c264a6` |
| Оригинальные 6 байт | `8b6d1c0fafc8` |
| Инструкции | `mov ebp,[ebp+0x1c]`; `imul ecx,eax` |
| Resume | `0x00c264ac` |
| Image base | `0x00400000` |

В entry `0x00c26367` выполняется `mov esi,edx`; далее ESI используется для
virtual hero access через slot `+0xc0`. Это домен указателя `IPlayer`, а не
complete `CPlayer`. После resume calculation записывает пять terms: EBP в
`[out+0]`, EDI в `+4`, EBX в `+8`, ECX в `+0xc` и пятый term в `+0x10`.
Cave заменяет только EBP — timed `EnergyBase`; остальные terms не капаются.

## Доказанный путь `IPlayer -> CWorld`

1. `CPlayer` создаётся размером `0x6bc`; constructor `0x004ff2a0` записывает
   vtable `0x00e1a09c` в complete object `+0x1c` (`0x004ff33f`). Следовательно,
   `IPlayer = CPlayer + 0x1c`.
2. World creation `0x00c9fa80` получает CWorld через `0x00998fd0` /
   constructor `0x009978d0`. World constructor записывает vtable `0x00e6260c`
   (`0x0099796f`) и обнуляет absolute day в `world+0x48` (`0x009979b9`).
3. Вызов player factory на `0x00c9fcd3` передаёт этот CWorld в `0x004ffa50`.
   Factory `0x004ffa88..0x004ffa8b` передаёт исходный ECX первым stack
   argument в constructor `0x004ff2a0`.
4. В текущем stack frame конструктора инструкция `0x004ff5a9` читает этот первый
   argument, а `0x004ff5e9` сохраняет его в **complete `CPlayer+0x244`**.
   Тот же указатель затем используется для virtual calls в
   `0x004ff6c6..0x004ff6ce`.
5. `CPlayer+0x244 = IPlayer+0x228`, потому что `0x244 - 0x1c = 0x228`.
   Cell `0x00e1a09c` (IPlayer slot `0`) содержит `0x00b5acf0`; его байты:

   ```asm
   00b5acf0: 8b8128020000  mov eax, [ecx+0x228]
   00b5acf6: c3            ret
   ```

Таким образом slot `0` действительно возвращает сохранённый CWorld для этого
hash-pinning target. Format 2 отдельно хранит и проверяет арифметику доменов:
`player_subobject_offset=0x1c`, `player_world_offset=0x228`,
`player_world_complete_offset=0x244`.

### Energy offsets — только для справки

Эти offsets находятся в домене **IPlayer**, и cave не читает/не пишет pool
напрямую:

| Операция | Function / IPlayer slot | IPlayer field | Complete CPlayer field |
|---|---|---:|---:|
| Pool getter | `0x00500de0` / `+0x1fc` | `+0x638` | `+0x654` |
| Caps accessor | `0x00500df0` / `+0x200` | `+0x67c` | `+0x698` |
| Clamp | `0x004fb920` / `+0x204` | — | — |
| Spend | `0x004fb8f0` / `+0x208` | — | — |
| Refill | `0x004fbe90` / `+0x214` | — | — |

Статический refill вызывает recalc/clamp, но время его вызова и поведение
текущего пула в реальной Pioneer-игре здесь не проверялись.

## Date pointer и нумерация дней

| Элемент | Адрес/значение |
|---|---|
| CWorld vtable | `0x00e6260c` |
| Day getter slot | `+0xa8`, cell `0x00e626b4` |
| Day getter | `0x00c61ab0` |
| Getter bytes | `8d4148c3` — `lea eax,[ecx+0x48]; ret` |
| Возвращаемый date pointer | `CWorld+0x48` |
| Absolute day в returned date struct | `date+0` |

`Lua_GetDate` (`0x005d7170`) вызывает world slot `+0xa8` на `0x005d7279`.
Его jump table `0x005d73b8` содержит cases
`0x005d7291`, `0x005d72b1`, `0x005d72d1`, `0x005d72ec`. В
`scripts/advmap-startup.lua` IDs объявлены как `DAY=0`, `WEEK=1`, `MONTH=2`,
`DAY_OF_WEEK=3`:

- case `DAY=0` на `0x005d7291` читает `[date]`, прибавляет `1`;
- case `DAY_OF_WEEK=3` на `0x005d72ec` читает `[date]`, делит на `7` и
  прибавляет `1` к остатку.

Следовательно, `[date+0]` — zero-based absolute day, а Lua `GetDate(DAY)` —
one-based. Format 2 поэтому разделяет `world_day_offset=0x48` (проверяется в
getter) и `world_day_value_offset=0` (читается cave после вызова getter).
Старый format 1 и смешение complete/subobject offsets отклоняются.

## Фактически выполненная проверка cave

Команда:

```bash
PYTHONPATH=/path/to/unicorn python DarkEnergy_Timed/verify_target.py \
  --exe /path/to/exact/H5_Game.exe \
  --layout DarkEnergy_Timed/arena-ref-layout.json
```

Для указанного выше EXE проверка прошла:

- output SHA-256: `4bfe1329c03763197779d0fa5844597c6f2a659ddded597b1c600bab23ed453c`;
- cave VA `0x011d9000`, размер `156` байт;
- source SHA-256 после сборки не изменился; независимый rebuild совпал побайтово;
- относительно предыдущего candidate `+500 / 10000` изменились только пять
  immediate-байтов в cave: порог недели `19 → 29` по VA `0x011d907c`,
  множитель `500 → 1000` по VA `0x011d9081..0x011d9082`, cap
  `10000 → 30000` по VA `0x011d908d..0x011d908e`; patch site, PE layout и
  getter'ы не изменились;
- days `0,6,7,13,14,196,202,203,209,210,211,217,1000` дали соответственно
  `200,200,1200,1200,2200,28200,28200,29200,29200,30000,30000,30000,30000`;
- EAX/ECX/EDX/EBX/EDI/ESI/ESP и arithmetic flags сохранены;
- wrong player/world vtable, null world, wrong player/world getter и
  negative day вернули исходный sentinel вместо timed value.

Проверка выполняла фактически созданный x86-код и реальные байты target
getter’ов, но объекты были синтетическими. Полный calculation, engine refill и
gameplay не эмулировались.

## Что обязательно проверить в Windows/Pioneer перед использованием

1. Совпадение hash запускаемого EXE и отсутствие launcher/anti-cheat block.
2. Day 1/8/15/204/210/211: timed term 200/1200/2200/29200/29200/30000;
   последний шаг от 29200 — именно +800. Дополнительные bonuses суммируются
   сверх timed-лимита 30000.
3. Spending, clamp текущего пула и еженедельный refill до нового timed cap.
4. Save/load до и после семидневной границы (Lua days 7/8 и 210/211):
   абсолютное значение не должно накапливать ошибку.
5. Multiplayer только при одинаковом mod у всех участников; проверка desync.

До этих проверок результат является experimental scratch candidate, а не
готовым установочным модом.
