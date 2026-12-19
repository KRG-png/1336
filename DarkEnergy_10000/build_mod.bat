@echo off
chcp 65001 >nul
title Мод «Тёмная энергия 10000» — сборка для HoMM5 ToE 3.1
cd /d "%~dp0"

echo ============================================================
echo  Мод «Тёмная энергия 10000» для Heroes V: Tribes of the East 3.1
echo ============================================================
echo.
echo Нужна папка установленной игры (там есть data\a2p1-data.pak).
echo Пример: C:\Games\Heroes of Might and Magic V - Tribes of the East
echo.
set /p GAMEDIR=Вставь путь к папке игры и нажми Enter (пусто — отмена):

if "%GAMEDIR%"=="" (
  echo Отменено.
  pause
  exit /b 0
)

REM Убираем кавычки по краям, если пользователь вставил путь в кавычках
set "GAMEDIR=%GAMEDIR:"=%"

where python >nul 2>nul
if %errorlevel%==0 (
  python build_mod.py --game-dir "%GAMEDIR%" --install
) else (
  where py >nul 2>nul
  if %errorlevel%==0 (
    py build_mod.py --game-dir "%GAMEDIR%" --install
  ) else (
    echo.
    echo Python не найден. Установи Python 3 с https://www.python.org
    echo ^(при установке поставь галочку "Add python.exe to PATH"^)
    echo или собери мод вручную по инструкции в README.md ^(раздел "Вручную"^).
  )
)

echo.
pause
