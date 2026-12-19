#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Мод «Тёмная энергия 10000» для Heroes of Might and Magic V: Tribes of the East 3.1.

Что делает:
  1. Открывает data/a2p1-data.pak из твоей установленной игры (ToE 3.1).
  2. Достаёт GameMechanics/RPGStats/DefaultStats.xdb.
  3. Меняет <EnergyBase>250</EnergyBase> (в старых версиях было 200) на
     <EnergyBase>10000</EnergyBase>.
  4. Упаковывает результат в DarkEnergy_10000.h5u (+ .pak) — обычный ZIP,
     который кладётся в папку UserMODs.

Почему генератор, а не готовый .h5u из репозитория:
  DefaultStats.xdb — это большой файл игровой механики из твоей копии игры.
  Он отличается между версиями/языками, а в ToE 3.1 его надо брать именно
  из a2p1-data.pak (файл из data.pak даёт баги, например у боевых грифонов
  и чемпионов). Поэтому мод собирается из файлов ТВОЕЙ игры — так он
  гарантированно подходит под твою версию 3.1 и не ломает остальную механику.

Использование (Windows):
  build_mod.bat — двойной клик, дальше по подсказкам.
  или вручную:
    python build_mod.py --game-dir "C:\\Games\\Heroes of Might and Magic V - Tribes of the East" --install

Использование (вручную указать .pak):
    python build_mod.py --pak "C:\\Games\\...\\data\\a2p1-data.pak"

Только стандартная библиотека Python 3. Зависимостей нет.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import zipfile
from pathlib import Path

# Путь внутри .pak / .h5u (регистр в архивах может отличаться, ищем без учёта регистра)
TARGET_IN_PAK = "GameMechanics/RPGStats/DefaultStats.xdb"

# Приоритет .pak-файлов: сначала ToE 3.1, потом остальные (с предупреждением)
PAK_PRIORITY = [
    "data/a2p1-data.pak",   # Tribes of the East 3.1 — правильный файл
    "data/a2-data.pak",     # Hammers of Fate / старые патчи ToE
    "data/data.pak",        # базовая игра (НЕ подходит для 3.1, только запасной вариант)
]

# Дата внутри ZIP: игра выбирает файл с более свежей датой.
# Оригиналы датированы 2007 годом, поэтому 2026-01-01 гарантированно новее.
ZIP_DATE = (2026, 1, 1, 12, 0, 0)

DEFAULT_ENERGY_BASE = 10000


class ModBuildError(Exception):
    """Понятная ошибка сборки мода."""


def find_entry_in_zip(zf: zipfile.ZipFile, target: str) -> str | None:
    """Найти запись в ZIP без учёта регистра. Вернуть реальное имя или None."""
    target_norm = target.replace("\\", "/").lower()
    for name in zf.namelist():
        if name.replace("\\", "/").lower() == target_norm:
            return name
    return None


def find_pak(game_dir: Path) -> Path:
    """Найти .pak с DefaultStats.xdb в папке игры. Вернуть путь к .pak."""
    # 1) Прямые кандидаты по приоритету
    for rel in PAK_PRIORITY:
        candidate = game_dir / rel
        if candidate.is_file():
            return candidate
    # 2) Поиск рекурсивно (на случай нестандартной раскладки папок)
    for pak in sorted(game_dir.rglob("*.pak")):
        try:
            with zipfile.ZipFile(pak) as zf:
                if find_entry_in_zip(zf, TARGET_IN_PAK) is not None:
                    return pak
        except zipfile.BadZipFile:
            continue
    raise ModBuildError(
        f"В папке {game_dir} не нашёлся .pak с файлом {TARGET_IN_PAK}.\n"
        "Проверь, что указал папку установленной игры Tribes of the East 3.1\n"
        "(там должны быть подпапки data\\ и bin\\), либо укажи .pak напрямую:\n"
        "  python build_mod.py --pak \"<путь>\\data\\a2p1-data.pak\""
    )


def read_default_stats(pak_path: Path) -> tuple[bytes, str]:
    """Прочитать DefaultStats.xdb из .pak. Вернуть (байты, реальное имя записи)."""
    if not pak_path.is_file():
        raise ModBuildError(f"Файл не найден: {pak_path}")
    try:
        with zipfile.ZipFile(pak_path) as zf:
            entry = find_entry_in_zip(zf, TARGET_IN_PAK)
            if entry is None:
                # Подсказка: показать похожие записи
                similar = [n for n in zf.namelist() if "defaultstats" in n.lower()]
                hint = f"\nПохожие записи в архиве: {similar}" if similar else ""
                raise ModBuildError(
                    f"В {pak_path.name} нет файла {TARGET_IN_PAK}.{hint}\n"
                    "Для ToE 3.1 нужен именно a2p1-data.pak."
                )
            return zf.read(entry), entry
    except zipfile.BadZipFile as exc:
        raise ModBuildError(
            f"{pak_path} — не ZIP-архив (.pak должен открываться как ZIP). Ошибка: {exc}"
        ) from exc


def patch_energy_base(data: bytes, energy_base: int) -> bytes:
    """Заменить <EnergyBase>...</EnergyBase> на новое значение. Требует ровно 1 совпадение."""
    pattern = re.compile(rb"<EnergyBase>\s*\d+\s*</EnergyBase>")
    matches = pattern.findall(data)
    if len(matches) == 0:
        raise ModBuildError(
            "В DefaultStats.xdb не нашёлся тег <EnergyBase>...</EnergyBase>.\n"
            "Возможно, файл повреждён или это не тот .pak. "
            "Для ToE 3.1 бери data\\a2p1-data.pak."
        )
    if len(matches) > 1:
        raise ModBuildError(
            f"В DefaultStats.xdb нашлось {len(matches)} тегов <EnergyBase> — "
            "неожиданно. Сборка остановлена, чтобы не сломать механику."
        )
    return pattern.sub(f"<EnergyBase>{energy_base}</EnergyBase>".encode("ascii"), data, count=1)


def patch_strict_cap(data: bytes) -> bytes:
    """Строгий лимит: обнулить бонусы героев/зданий, чтобы пул был ровно EnergyBase."""
    strict_tags = [
        "EnergyPerNecromancerLevel",
        "EnergyPerNecromancyAmplifier",
        "EnergyForGrailBuilding",
    ]
    for tag in strict_tags:
        pattern = re.compile(
            rb"<" + tag.encode("ascii") + rb">\s*\d+\s*</" + tag.encode("ascii") + rb">"
        )
        matches = pattern.findall(data)
        if len(matches) != 1:
            raise ModBuildError(
                f"Строгий режим: тег <{tag}> найден {len(matches)} раз (ожидался 1). "
                "Сборка остановлена."
            )
        data = pattern.sub(f"<{tag}>0</{tag}>".encode("ascii"), data, count=1)
    return data


def get_energy_base(data: bytes) -> int | None:
    """Прочитать текущее значение EnergyBase (для отчёта)."""
    m = re.search(rb"<EnergyBase>\s*(\d+)\s*</EnergyBase>", data)
    return int(m.group(1)) if m else None


def write_mod_zip(out_path: Path, patched_data: bytes) -> None:
    """Записать .h5u/.pak: ZIP с одним файлом и свежей датой."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo(TARGET_IN_PAK, date_time=ZIP_DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        zf.writestr(info, patched_data)


def build_mod(
    pak_path: Path,
    output_dir: Path,
    energy_base: int = DEFAULT_ENERGY_BASE,
    strict_cap: bool = False,
) -> list[Path]:
    """Собрать мод из .pak. Вернуть список созданных файлов."""
    if energy_base <= 0:
        raise ModBuildError("Лимит тёмной энергии должен быть положительным числом.")
    original, _entry = read_default_stats(pak_path)
    old_value = get_energy_base(original)
    patched = patch_energy_base(original, energy_base)
    if strict_cap:
        patched = patch_strict_cap(patched)
    if patched == original:
        raise ModBuildError("Файл не изменился — проверь исходный .pak.")
    # Проверка: новое значение на месте
    if get_energy_base(patched) != energy_base:
        raise ModBuildError("Проверка после правки не прошла: EnergyBase не обновился.")

    suffix = "_strict" if strict_cap else ""
    base_name = f"DarkEnergy_{energy_base}{suffix}"
    outputs = [output_dir / f"{base_name}.h5u", output_dir / f"{base_name}.pak"]
    for out in outputs:
        write_mod_zip(out, patched)
    print(f"Исходный .pak: {pak_path}")
    print(f"Было: <EnergyBase>{old_value}</EnergyBase>  ->  Стало: <EnergyBase>{energy_base}</EnergyBase>")
    if strict_cap:
        print("Строгий лимит: бонусы героев и зданий обнулены (пул всегда ровно 10000).")
    else:
        print("Бонусы героев/зданий оставлены как в ванили (пул = 10000 + бонусы).")
    for out in outputs:
        print(f"Создан: {out} ({out.stat().st_size} байт)")
    return outputs


def install_mod(h5u_path: Path, game_dir: Path) -> Path:
    """Скопировать .h5u в UserMODs игры."""
    usermods = game_dir / "UserMODs"
    usermods.mkdir(parents=True, exist_ok=True)
    dest = usermods / h5u_path.name
    shutil.copy2(h5u_path, dest)
    return dest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Сборка мода «Тёмная энергия 10000» для HoMM5 Tribes of the East 3.1.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Примеры:\n"
            "  python build_mod.py --game-dir \"C:\\Games\\Heroes V ToE\" --install\n"
            "  python build_mod.py --pak \"C:\\Games\\Heroes V ToE\\data\\a2p1-data.pak\"\n"
            "  python build_mod.py --game-dir \"C:\\Games\\Heroes V ToE\" --strict-cap\n"
        ),
    )
    p.add_argument("--game-dir", type=Path, default=None,
                   help="Папка установленной игры Tribes of the East 3.1")
    p.add_argument("--pak", type=Path, default=None,
                   help="Путь к data\\a2p1-data.pak (если папку игры указать нельзя)")
    p.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "dist",
                   help="Куда положить готовый .h5u (по умолчанию: dist\\)")
    p.add_argument("--energy-base", type=int, default=DEFAULT_ENERGY_BASE,
                   help=f"Лимит/база тёмной энергии (по умолчанию: {DEFAULT_ENERGY_BASE})")
    p.add_argument("--strict-cap", action="store_true",
                   help="Строгий лимит: пул всегда ровно 10000 (бонусы = 0)")
    p.add_argument("--install", action="store_true",
                   help="После сборки скопировать .h5u в <игра>\\UserMODs\\")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.pak is not None:
            pak_path = args.pak
            game_dir = args.game_dir
        elif args.game_dir is not None:
            game_dir = args.game_dir
            if not game_dir.is_dir():
                raise ModBuildError(f"Папка игры не найдена: {game_dir}")
            pak_path = find_pak(game_dir)
        else:
            # Попытка автоопределения: рядом с репозиторием / в текущей папке
            here = Path(__file__).parent
            candidates = [Path.cwd(), here, here.parent]
            pak_path = None
            game_dir = None
            for cand in candidates:
                try:
                    pak_path = find_pak(cand)
                    game_dir = cand
                    break
                except ModBuildError:
                    continue
            if pak_path is None:
                raise ModBuildError(
                    "Не указал --game-dir и --pak, а рядом с модом игра не нашлась.\n"
                    "Укажи папку игры, например:\n"
                    "  python build_mod.py --game-dir \"C:\\Games\\Heroes of Might and Magic V - Tribes of the East\" --install"
                )
        if pak_path.name.lower() != "a2p1-data.pak":
            print(
                f"ВНИМАНИЕ: взят {pak_path.name}, а для ToE 3.1 нужен a2p1-data.pak. "
                "Если игра ведёт себя странно — пересобери из a2p1-data.pak.",
                file=sys.stderr,
            )
        outputs = build_mod(pak_path, args.output_dir, args.energy_base, args.strict_cap)
        if args.install:
            if game_dir is None:
                print("Установка пропущена: папка игры неизвестна (укажи --game-dir).", file=sys.stderr)
            else:
                dest = install_mod(outputs[0], game_dir)
                print(f"Установлено: {dest}")
                print("Запусти игру — тёмная энергия у Некрополиса теперь 10000 (+ бонусы).")
        else:
            print("\nДальше: положи DarkEnergy_10000.h5u в папку игры UserMODs\\")
            print("  (если папки UserMODs нет — создай её). Подробности в README.md.")
        return 0
    except ModBuildError as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
