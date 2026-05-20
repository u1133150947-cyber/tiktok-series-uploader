# TikTok Autoposter

Локальный скрипт для последовательной публикации mp4-роликов из папки в TikTok
(`001.mp4 → 002.mp4 → … → 020.mp4`). Авторизация — через cookies браузера,
без OAuth и без одобрения приложения в TikTok for Developers.

## 1. Установка

1. Установите **Python 3.10+** (https://python.org) и **Google Chrome**.
2. Откройте терминал в этой папке:
   ```bash
   pip install -r requirements.txt
   ```

## 2. Экспорт cookies

1. Войдите в TikTok в Chrome под нужным аккаунтом.
2. Установите расширение **"Get cookies.txt LOCALLY"**
   (https://chrome.google.com/webstore/search/get%20cookies.txt).
3. Открыв `tiktok.com`, нажмите иконку расширения → **Export** →
   сохраните файл как `cookies.txt` в эту папку (рядом с `upload_tiktok.py`).

Cookies живут ~30–60 дней. Когда скрипт начнёт ругаться на логин — переэкспортируйте.

## 3. Настройка

Отредактируйте `config.yaml`:

- `folder` — путь к папке с роликами (используйте `/` или `\\`).
- `caption_template` — описание для **всех** видео. По умолчанию:
  `К нам можно зайти с Пиратки и Официалки connect 1.inferno-rust.ru`.
  Плейсхолдеры по желанию: `{n}`, `{total}`, `{name}`.
- `hashtags` — список тегов (без `#`). Пустой список = без хештегов.
- `interval_minutes` — пауза между постами. `0` = без паузы (рискованно).
- `max_per_day` — стоп после N постов за сутки. `0` = без лимита.
- `mode` — режим по умолчанию: `ask` (спросит сколько), `once`, `all_now`.
- `headless` — `false` при первом запуске, чтобы видеть окно Chrome.

## 4. Запуск

```bash
# Интерактивный режим: спросит сколько публиковать, Enter = вся папка
python upload_tiktok.py

# Опубликовать ровно N следующих роликов без вопросов
python upload_tiktok.py --count 5

# Опубликовать все оставшиеся подряд (с паузой interval_minutes)
python upload_tiktok.py --all

# Опубликовать один следующий невыложенный ролик
python upload_tiktok.py --once

# Переопределить описание разово (без правки config.yaml)
python upload_tiktok.py --all --caption "Моё новое описание"

# Посмотреть очередь без публикации
python upload_tiktok.py --dry-run
```

Прогресс сохраняется в `progress.json` — скрипт никогда не публикует дважды
один и тот же файл. Логи — в `upload.log` и в консоли.

## 5. Автозапуск по расписанию (Windows)

Удобнее всего комбинировать `--once` + Планировщик задач Windows:

1. Win+R → `taskschd.msc` → **Создать задачу**.
2. Триггер: «По расписанию», повтор каждые **3 часа**, бесконечно.
3. Действие: `python.exe` с аргументами:
   ```
   C:\путь\к\tiktok-autoposter\upload_tiktok.py --once
   ```
   «Рабочая папка»: `C:\путь\к\tiktok-autoposter`.

На macOS/Linux то же самое через cron:
```cron
0 */3 * * * cd /path/to/tiktok-autoposter && /usr/bin/python3 upload_tiktok.py --once >> cron.log 2>&1
```

## 6. Безопасные лимиты

- Не больше **5–6 постов в сутки** с одного аккаунта.
- Интервал между постами **≥ 2–3 часа**.
- Запускайте с того же IP/устройства, где логинились в TikTok.
- При первой публикации может появиться капча — отключите `headless` и пройдите вручную.

## 7. Структура файлов

```
tiktok-autoposter/
  upload_tiktok.py
  config.yaml
  cookies.txt            ← вы добавляете сами
  progress.json          ← создаётся автоматически
  upload.log             ← создаётся автоматически
  requirements.txt
  README.md
```

## 8. Сброс прогресса

Удалите `progress.json` — скрипт начнёт публиковать с `001.mp4` заново.
(Будьте осторожны: TikTok может пометить повторные загрузки как дубликаты.)