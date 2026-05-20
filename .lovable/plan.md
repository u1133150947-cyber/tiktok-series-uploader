# Автозагрузчик TikTok-видео по порядку (Вариант A)

Локальный Python-скрипт, который читает папку с пронумерованными mp4 (`001.mp4 … 020.mp4`), сортирует их и публикует по очереди в TikTok через библиотеку `tiktok-uploader` (авторизация по cookies, без OAuth).

## Структура файлов

```text
tiktok-autoposter/
  upload_tiktok.py        # основной скрипт
  config.yaml             # настройки (папка, расписание, шаблон описания)
  cookies.txt             # экспорт cookies из браузера (Netscape формат)
  progress.json           # что уже опубликовано (создаётся автоматически)
  upload.log              # лог запусков
  requirements.txt
  README.md
```

## config.yaml (пример)

```yaml
folder: "C:/tiktok_pipeline/output/48_800_Rust-TEJrGbvxIPE"
cookies: "cookies.txt"
state_file: "progress.json"

caption_template: "Rust survival — part {n}/{total} 🔥"
hashtags: ["rust", "rustgame", "gaming", "survival", "fyp"]

mode: "interval"          # interval | once | all_now
interval_minutes: 180     # пауза между постами в режиме interval/all_now
max_per_day: 6            # стоп после N постов за сутки

retry:
  attempts: 3
  backoff_seconds: 60
```

## Логика скрипта

1. Загрузить `config.yaml`, прочитать `progress.json`.
2. Сканировать `folder`, отобрать `*.mp4`, отсортировать натурально (`001 → 020`).
3. Отбросить файлы, уже отмеченные опубликованными (по имени + sha1).
4. Сформировать описание: подставить `{n}`, `{total}` в шаблон + добавить хештеги.
5. Вызвать `tiktok_uploader.upload.upload_video(filename, description, cookies)`.
6. При успехе — записать запись в `progress.json` (file, posted_at, sha1).
7. При ошибке — retry с бэк-оффом, потом лог и выход с кодом ≠0.
8. Режимы запуска:
   - `--once` — публикует следующий невыложенный и выходит (удобно для Планировщика задач Windows / cron).
   - `--all` — цикл по всем оставшимся с паузой `interval_minutes`, уважая `max_per_day`.
   - `--dry-run` — показать что будет опубликовано, без отправки.

## Зависимости (requirements.txt)

```text
tiktok-uploader>=1.0.7
pyyaml>=6.0
```

`tiktok-uploader` сам подтянет Selenium и драйвер Chrome.

## README — шаги для пользователя

1. Установить Python 3.10+ и Chrome.
2. `pip install -r requirements.txt`.
3. Залогиниться в TikTok в Chrome, расширением "Get cookies.txt LOCALLY" экспортировать cookies для `tiktok.com` → сохранить как `cookies.txt` рядом со скриптом.
4. Отредактировать `config.yaml` (путь к папке, шаблон, интервал).
5. Запуск:
   - Разово: `python upload_tiktok.py --once`
   - Подряд с паузами: `python upload_tiktok.py --all`
   - Проверка: `python upload_tiktok.py --dry-run`
6. Для авторасписания на Windows — добавить `--once` в Планировщик задач каждые N часов.

## Технические заметки

- Натуральная сортировка: split имени файла на цифровые/нецифровые куски, чтобы `2.mp4 < 10.mp4`.
- Cookies живут ~30–60 дней; при ошибке логина — переэкспортировать.
- Безопасные лимиты: ≤ 6 постов/сутки, интервал ≥ 2–3 ч.
- Логи дублируются в stdout и `upload.log` (ротация по размеру).
- `progress.json` хранит sha1 — если файл перезапишут с тем же именем, он опубликуется повторно только при изменении контента (опционально, через флаг).

## Что НЕ входит

- Авто-генерация обложек из 1-й секунды через ffmpeg (можно добавить позже).
- Ротация нескольких аккаунтов.
- GUI — только CLI + конфиг.

После одобрения плана соберу все файлы и положу пример `cookies.txt` с инструкцией по экспорту.