@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

:: ====================================================
:: НАСТРОЙКИ (можешь менять тут)
:: ====================================================
set VIDEO_URL=https://vkvideo.ru/video-118518096_456239334
:: ВАЖНО: ID видео должен совпадать с тем, что скачает yt-dlp (обычно это часть ссылки после /video)
set VIDEO_ID=-118518096_456239334
set CLUSTERS=3

:: ====================================================
:: ПРОВЕРКА ОКРУЖЕНИЯ
:: ====================================================
echo ====================================================
echo   ЗАПУСК ПАЙПЛАЙНА АНАЛИЗА ВИДЕО
echo ====================================================
echo.

:: Проверка Python
where python >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [ОШИБКА] Python не найден в PATH!
    echo Установи Python и обязательно поставь галочку "Add Python to PATH" при установке.
    pause
    exit /b
)

:: Проверка FFmpeg
where ffmpeg >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [ВНИМАНИЕ] FFmpeg не найден в PATH!
    echo Шаг 2 упадет. Установи FFmpeg и добавь его в переменную среды PATH.
    echo Скачать можно тут: https://ffmpeg.org/download.html
    pause
)

:: Проверка виртуального окружения и установка зависимостей
if not exist "venv\Scripts\activate.bat" (
    echo [ИНФО] Создаем виртуальное окружение venv...
    python -m venv venv
)
call venv\Scripts\activate.bat

if not exist "requirements.txt" (
    echo [ОШИБКА] Файл requirements.txt не найден в текущей папке!
    pause
    exit /b
)
echo [ИНФО] Проверка зависимостей...
pip install -r requirements.txt -q
if %ERRORLEVEL% neq 0 (
    echo [ОШИБКА] Не удалось установить зависимости!
    pause
    exit /b
)

:: Создаем папку data, если ее нет
if not exist "data" mkdir data

:: ====================================================
:: ШАГИ ПАЙПЛАЙНА
:: ====================================================
echo.
echo [ШАГ 1/5] Скачивание видео и метаданных...
python video_analysis.py --step download --url "%VIDEO_URL%"
if %ERRORLEVEL% neq 0 goto error
echo.

:: Умный поиск файла (на случай если yt-dlp скачал .webm вместо .mp4)
set VIDEO_FILE=data\!VIDEO_ID!.mp4
if not exist "!VIDEO_FILE!" (
    :: Если mp4 нет, ищем любой файл с таким ID
    for %%f in (data\!VIDEO_ID!.*) do (
        set VIDEO_FILE=%%f
    )
)

echo [ШАГ 2/5] Извлечение аудио и кадров (FFmpeg)...
python video_analysis.py --step extract --video_path "!VIDEO_FILE!"
if %ERRORLEVEL% neq 0 goto error
echo.

echo [ШАГ 3/5] Распознавание речи (Whisper)...
echo (Это может занять несколько минут в зависимости от мощности ПК)
python video_analysis.py --step transcribe
if %ERRORLEVEL% neq 0 goto error
echo.

echo [ШАГ 4/5] Детекция объектов на кадрах (YOLO)...
python video_analysis.py --step detect
if %ERRORLEVEL% neq 0 goto error
echo.

echo [ШАГ 5/5] Кластеризация видео по темам (KMeans)...
python video_analysis.py --step cluster --clusters %CLUSTERS%
if %ERRORLEVEL% neq 0 goto error
echo.

echo ====================================================
echo ПАЙПЛАЙН УСПЕШНО ЗАВЕРШЕН! 
echo Все данные сохранены в папке data/
echo ====================================================
echo.
echo Чтобы запустить веб-интерфейс поиска, выполните:
echo python video_analysis.py --step api
echo Затем откройте в браузере: http://127.0.0.1:8000/docs
echo.
pause
exit /b

:error
echo.
echo ====================================================
echo [ОШИБКА] Выполнение пайплайна прервано на предыдущем шаге.
echo Проверь текст ошибки выше.
echo ====================================================
pause
exit /b 1