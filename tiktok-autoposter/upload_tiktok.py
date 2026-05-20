#!/usr/bin/env python3
"""
TikTok auto-uploader: публикует mp4-ролики из папки по порядку (001.mp4 -> 020.mp4).

Авторизация — через cookies.txt (Netscape формат), экспортированный из браузера.
Подробности — см. README.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import yaml

try:
    from tiktok_uploader.upload import upload_video  # внешняя библиотека (engine=lib)
except ImportError:
    upload_video = None  # type: ignore[assignment]

from custom_uploader import upload_video_custom


LOG = logging.getLogger("tiktok-autoposter")


# --------------------------- утилиты --------------------------- #

def setup_logging(log_path: Path) -> None:
    LOG.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    LOG.addHandler(sh)

    fh = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    LOG.addHandler(fh)


def natural_key(s: str) -> list:
    """Натуральная сортировка: '2.mp4' < '10.mp4'."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def sha1_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    # значения по умолчанию
    cfg.setdefault("state_file", "progress.json")
    cfg.setdefault(
        "caption_template",
        "К нам можно зайти с Пиратки и Официалки connect 1.inferno-rust.ru",
    )
    cfg.setdefault("hashtags", [])
    cfg.setdefault("mode", "ask")
    cfg.setdefault("interval_minutes", 180)
    cfg.setdefault("max_per_day", 0)
    cfg.setdefault("retry", {})
    cfg["retry"].setdefault("attempts", 3)
    cfg["retry"].setdefault("backoff_seconds", 60)
    cfg.setdefault("headless", False)
    cfg.setdefault("browser", "firefox")
    cfg.setdefault("engine", "custom")
    return cfg


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"posted": []}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_state(path: Path, state: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def posted_today(state: dict[str, Any]) -> int:
    today = datetime.now(timezone.utc).date()
    n = 0
    for rec in state.get("posted", []):
        ts = rec.get("posted_at")
        if not ts:
            continue
        try:
            d = datetime.fromisoformat(ts).date()
        except ValueError:
            continue
        if d == today:
            n += 1
    return n


def build_caption(template: str, hashtags: list[str], n: int, total: int, name: str) -> str:
    try:
        base = template.format(n=n, total=total, name=name)
    except (KeyError, IndexError):
        base = template
    tags = " ".join(f"#{t.lstrip('#')}" for t in (hashtags or []))
    return f"{base} {tags}".strip()


def scan_videos(folder: Path) -> list[Path]:
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"]
    files.sort(key=lambda p: natural_key(p.name))
    return files


def pending(files: list[Path], state: dict[str, Any]) -> list[Path]:
    done_names = {rec["file"] for rec in state.get("posted", []) if rec.get("status") == "ok"}
    return [p for p in files if p.name not in done_names]


# --------------------------- публикация --------------------------- #

def publish_one(
    video: Path,
    description: str,
    cookies_path: Path,
    headless: bool,
    retry_cfg: dict[str, Any],
    browser: str = "firefox",
    engine: str = "custom",
) -> None:
    attempts = int(retry_cfg["attempts"])
    backoff = int(retry_cfg["backoff_seconds"])
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            LOG.info("Публикация %s (попытка %d/%d)", video.name, attempt, attempts)
            if engine == "lib":
                if upload_video is None:
                    raise RuntimeError(
                        "Пакет tiktok-uploader не установлен. "
                        "Поставь его (pip install tiktok-uploader) или переключи engine на 'custom'."
                    )
                failed = upload_video(
                    filename=str(video),
                    description=description,
                    cookies=str(cookies_path),
                    headless=headless,
                    browser=browser,
                )
                if failed:
                    raise RuntimeError(f"библиотека вернула failed={failed!r}")
            else:
                # Наш аплоадер — сам гасит модалки TikTok Studio
                upload_video_custom(
                    filename=str(video),
                    description=description,
                    cookies=str(cookies_path),
                    headless=headless,
                )
            LOG.info("OK: %s", video.name)
            return
        except Exception as e:  # noqa: BLE001
            last_err = e
            LOG.warning("Ошибка публикации %s: %s", video.name, e)
            if attempt < attempts:
                LOG.info("Жду %d с перед повтором…", backoff)
                time.sleep(backoff)
                backoff *= 2
    raise RuntimeError(f"Не удалось опубликовать {video.name}: {last_err}")


# --------------------------- основной поток --------------------------- #

def ask_count(remaining: int) -> int:
    """Интерактивно спросить сколько роликов публиковать. Enter = все."""
    while True:
        raw = input(
            f"\nСколько роликов опубликовать? (1-{remaining}, Enter = все {remaining}): "
        ).strip()
        if raw == "":
            return remaining
        if raw.isdigit():
            n = int(raw)
            if 1 <= n <= remaining:
                return n
        print(f"  Введите число от 1 до {remaining} или нажмите Enter.")


def ask_delay() -> int:
    """Интерактивно спросить задержку между публикациями. Enter = без задержки. Возвращает секунды."""
    while True:
        raw = input(
            "\nЗадержка между публикациями в минутах? (Enter = без задержки): "
        ).strip()
        if raw == "":
            return 0
        if raw.isdigit():
            n = int(raw)
            if n >= 0:
                return n * 60
        print("  Введите целое число минут (>=0) или нажмите Enter.")


def ask_folder(default: str | None = None) -> str:
    """Интерактивно спросить путь к папке с видео."""
    while True:
        hint = f"\n  (Enter = {default})" if default else ""
        raw = input(f"\nУкажи путь к папке с видео{hint}\n> ").strip().strip('"').strip("'")
        if raw == "" and default:
            raw = default
        if raw and Path(raw).expanduser().is_dir():
            return raw
        print(f"  Папка не найдена: {raw or '(пусто)'}. Попробуй ещё раз.")


def pick_subfolder(parent: Path) -> str | None:
    """Показать подпапки и дать выбрать по номеру. None — если подпапок нет."""
    subs = sorted(
        [p for p in parent.iterdir() if p.is_dir()],
        key=lambda p: natural_key(p.name),
    )
    # оставим только те, где есть mp4
    subs_with_video = [p for p in subs if any(f.suffix.lower() == ".mp4" for f in p.iterdir() if f.is_file())]
    if not subs_with_video:
        return None
    print(f"\nНайдены папки с видео в {parent}:")
    for i, p in enumerate(subs_with_video, 1):
        n_mp4 = sum(1 for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".mp4")
        print(f"  [{i}] {p.name}  ({n_mp4} mp4)")
    while True:
        raw = input(f"\nВыбери папку (1-{len(subs_with_video)}): ").strip()
        if raw.isdigit():
            n = int(raw)
            if 1 <= n <= len(subs_with_video):
                return str(subs_with_video[n - 1])
        print("  Введи номер из списка.")


def show_status(files: list[Path], state: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Вывести в консоль статус: что уже выложено, что с ошибкой, что осталось.
    Возвращает (ok_names, error_names, pending_names)."""
    ok, errors = [], []
    for rec in state.get("posted", []):
        if rec.get("status") == "ok":
            ok.append(rec["file"])
        elif rec.get("status") == "error":
            errors.append(rec["file"])
    ok_set = set(ok)
    pending_names = [p.name for p in files if p.name not in ok_set]

    print("\n=== Статус загрузки ===")
    print(f"  Всего в папке:        {len(files)}")
    print(f"  Уже опубликовано:     {len(ok)}")
    print(f"  Ошибок (можно повтор):{len(errors)}")
    print(f"  Осталось в очереди:   {len(pending_names)}")
    if ok:
        last = ok[-5:]
        print(f"  Последние выложенные: {', '.join(last)}")
    if pending_names:
        first = pending_names[:5]
        print(f"  Следующие на очереди: {', '.join(first)}")
    return ok, errors, pending_names


def ask_resume_mode(files: list[Path], state: dict[str, Any], state_path: Path) -> list[Path]:
    """Меню старта: продолжить / начать заново / начать с номера N.
    Возвращает финальный список файлов для публикации (по порядку)."""
    ok, _errors, pending_names = show_status(files, state)

    print("\nЧто делаем?")
    print("  [1] Продолжить с места остановки (по умолчанию)")
    print("  [2] Начать заново с первого ролика (очистить историю)")
    print("  [3] Начать с конкретного номера")
    print("  [4] Только показать список и выйти")
    while True:
        raw = input("Выбор (Enter = 1): ").strip()
        if raw in ("", "1"):
            return [p for p in files if p.name not in set(ok)]
        if raw == "2":
            confirm = input(
                f"  Точно сбросить историю ({len(ok)} записей) и начать с {files[0].name}? (y/N): "
            ).strip().lower()
            if confirm == "y":
                state["posted"] = []
                save_state(state_path, state)
                LOG.info("История очищена. Старт с первого ролика.")
                return list(files)
            print("  Отмена сброса.")
            continue
        if raw == "3":
            while True:
                num = input(f"  С какого номера начать? (1-{len(files)}): ").strip()
                if num.isdigit() and 1 <= int(num) <= len(files):
                    idx = int(num) - 1
                    # пометим всё, что ДО этого номера, как уже сделанное (чтобы не трогать)
                    skip_names = {files[i].name for i in range(idx)}
                    return [p for p in files[idx:] if p.name not in set(ok)] or list(files[idx:])
                print("  Введи корректный номер.")
        if raw == "4":
            sys.exit(0)
        print("  Введи 1, 2, 3 или 4.")


def run(
    cfg: dict[str, Any],
    state_path: Path,
    mode: str,
    dry_run: bool,
    count: int | None = None,
    folder_override: str | None = None,
    resume_choice: str | None = None,
    from_index: int | None = None,
) -> int:
    folder_str = folder_override or cfg.get("folder") or ""
    if not folder_str or not Path(folder_str).expanduser().is_dir():
        folder_str = ask_folder(cfg.get("folder"))
    folder = Path(folder_str).expanduser()
    if not folder.is_dir():
        LOG.error("Папка не найдена: %s", folder)
        return 2

    # Если в папке нет mp4, но есть подпапки с mp4 — предложить выбрать по номеру.
    has_mp4 = any(f.is_file() and f.suffix.lower() == ".mp4" for f in folder.iterdir())
    if not has_mp4:
        picked = pick_subfolder(folder)
        if picked:
            folder = Path(picked)
        else:
            LOG.error("В %s нет .mp4 и подпапок с .mp4", folder)
            return 2

    LOG.info("Папка с видео: %s", folder)

    cookies_path = Path(cfg["cookies"]).expanduser()
    if not dry_run and not cookies_path.exists():
        LOG.error("Файл cookies не найден: %s", cookies_path)
        return 2

    files = scan_videos(folder)
    if not files:
        LOG.warning("В папке нет .mp4 файлов: %s", folder)
        return 0
    total = len(files)

    state = load_state(state_path)

    # CLI-режимы возобновления (имеют приоритет над интерактивным меню)
    if resume_choice == "reset":
        LOG.info("Сброс истории по флагу --reset (было %d записей).", len(state.get("posted", [])))
        state["posted"] = []
        save_state(state_path, state)
    if from_index is not None:
        if not (1 <= from_index <= total):
            LOG.error("--from %d вне диапазона 1..%d", from_index, total)
            return 2
        ok_names = {rec["file"] for rec in state.get("posted", []) if rec.get("status") == "ok"}
        queue = [p for p in files[from_index - 1:] if p.name not in ok_names]
    elif mode == "ask" and not dry_run and count is None:
        # Интерактивное меню «продолжить / заново / с номера»
        queue = ask_resume_mode(files, state, state_path)
    else:
        queue = pending(files, state)

    LOG.info("Всего роликов: %d, в очереди: %d", total, len(queue))

    if not queue:
        LOG.info("Очередь пуста — публиковать нечего.")
        return 0

    if dry_run:
        for p in queue:
            n = files.index(p) + 1
            cap = build_caption(cfg["caption_template"], cfg["hashtags"], n, total, p.stem)
            LOG.info("DRY-RUN [%d/%d] %s -> %s", n, total, p.name, cap)
        return 0

    max_per_day = int(cfg.get("max_per_day") or 0)  # 0 / None = без лимита

    if count is not None:
        to_publish = queue[: max(count, 0)]
    elif mode == "ask":
        n = ask_count(len(queue))
        to_publish = queue[:n]
    elif mode in ("all_now", "interval"):
        to_publish = queue
    else:  # once
        to_publish = queue[:1]

    if not to_publish:
        LOG.info("Нечего публиковать.")
        return 0

    # Спрашиваем задержку, если будем грузить больше одного и режим интерактивный.
    if len(to_publish) > 1 and mode == "ask":
        interval = ask_delay()
    else:
        interval = int(cfg.get("interval_minutes") or 0) * 60

    LOG.info("К публикации: %d ролик(ов)", len(to_publish))

    for i, video in enumerate(to_publish):
        if max_per_day > 0 and posted_today(state) >= max_per_day:
            LOG.warning("Достигнут дневной лимит %d. Останавливаюсь.", max_per_day)
            break

        n = files.index(video) + 1
        caption = build_caption(cfg["caption_template"], cfg["hashtags"], n, total, video.stem)
        digest = sha1_of(video)

        try:
            publish_one(
                video, caption, cookies_path,
                cfg["headless"], cfg["retry"], cfg.get("browser", "firefox"),
                engine=cfg.get("engine", "custom"),
            )
            state.setdefault("posted", []).append({
                "file": video.name,
                "index": n,
                "sha1": digest,
                "caption": caption,
                "posted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "ok",
            })
            save_state(state_path, state)
        except Exception as e:  # noqa: BLE001
            state.setdefault("posted", []).append({
                "file": video.name,
                "index": n,
                "sha1": digest,
                "error": str(e),
                "posted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "error",
            })
            save_state(state_path, state)
            LOG.error("Прерываюсь из-за ошибки на %s", video.name)
            return 1

        if i < len(to_publish) - 1 and interval > 0:
            next_at = datetime.now() + timedelta(seconds=interval)
            LOG.info(
                "Следующий пост в %s (через %d мин)",
                next_at.strftime("%H:%M:%S"), interval // 60,
            )
            time.sleep(interval)

    LOG.info("Готово.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TikTok auto-uploader (по порядку).")
    parser.add_argument("--config", default="config.yaml", help="Путь к config.yaml")
    parser.add_argument(
        "--count", type=int, default=None,
        help="Сколько роликов опубликовать (по порядку). Без флага — спросит интерактивно.",
    )
    parser.add_argument(
        "--caption", default=None,
        help="Переопределить описание для этой публикации (иначе берётся из config.yaml).",
    )
    parser.add_argument(
        "--dir", "--folder", dest="folder", default=None,
        help="Путь к папке с видео. Перебивает folder из config.yaml.",
    )
    parser.add_argument(
        "--reset", action="store_true",
        help="Очистить progress.json и начать с первого ролика.",
    )
    parser.add_argument(
        "--from", dest="from_index", type=int, default=None,
        help="Начать с ролика под номером N (1-based, по порядку в папке).",
    )
    parser.add_argument(
        "--status", action="store_true",
        help="Показать статус загрузки (что выложено, что осталось) и выйти.",
    )
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--once", action="store_true", help="Опубликовать один следующий ролик")
    g.add_argument("--all", action="store_true", help="Опубликовать все оставшиеся подряд с паузой")
    g.add_argument("--dry-run", action="store_true", help="Показать очередь без публикации")
    args = parser.parse_args()

    base = Path(__file__).resolve().parent
    os.chdir(base)

    cfg_path = Path(args.config)
    if not cfg_path.is_absolute():
        cfg_path = base / cfg_path
    if not cfg_path.exists():
        print(f"Не найден config: {cfg_path}", file=sys.stderr)
        return 2

    cfg = load_config(cfg_path)
    if args.caption is not None:
        cfg["caption_template"] = args.caption
    state_path = Path(cfg["state_file"])
    if not state_path.is_absolute():
        state_path = base / state_path

    setup_logging(base / "upload.log")

    resume_choice = "reset" if args.reset else None

    if args.status:
        folder_str = args.folder or cfg.get("folder") or ""
        if not folder_str or not Path(folder_str).expanduser().is_dir():
            folder_str = ask_folder(cfg.get("folder"))
        folder = Path(folder_str).expanduser()
        if not any(f.suffix.lower() == ".mp4" for f in folder.iterdir() if f.is_file()):
            picked = pick_subfolder(folder)
            if picked:
                folder = Path(picked)
        files = scan_videos(folder)
        state = load_state(state_path)
        show_status(files, state)
        return 0

    if args.dry_run:
        return run(cfg, state_path, mode="all_now", dry_run=True, count=args.count, folder_override=args.folder, resume_choice=resume_choice, from_index=args.from_index)
    if args.all:
        return run(cfg, state_path, mode="all_now", dry_run=False, count=args.count, folder_override=args.folder, resume_choice=resume_choice, from_index=args.from_index)
    if args.once:
        return run(cfg, state_path, mode="once", dry_run=False, count=1, folder_override=args.folder, resume_choice=resume_choice, from_index=args.from_index)
    if args.count is not None:
        return run(cfg, state_path, mode="all_now", dry_run=False, count=args.count, folder_override=args.folder, resume_choice=resume_choice, from_index=args.from_index)
    # по умолчанию — режим из конфига (обычно "ask")
    return run(cfg, state_path, mode=cfg["mode"], dry_run=False, folder_override=args.folder, resume_choice=resume_choice, from_index=args.from_index)


if __name__ == "__main__":
    sys.exit(main())