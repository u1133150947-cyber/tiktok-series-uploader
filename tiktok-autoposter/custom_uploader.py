"""
Собственный аплоадер для TikTok Studio на Selenium (Firefox).

Зачем: библиотека `tiktok-uploader` падает с ElementClickInterceptedException,
когда TikTok показывает обучающие модалки ("Добавлены новые функции
редактирования / Понятно"), баннеры cookies и тултипы — она не умеет их закрывать.

Этот модуль:
  * грузит cookies в формате Netscape (cookies.txt) в свежий firefox-профиль;
  * открывает https://www.tiktok.com/tiktokstudio/upload?lang=en;
  * агрессивно гасит все оверлеи перед каждым шагом;
  * загружает mp4 через <input type="file">;
  * пишет описание в contenteditable;
  * жмёт «Опубликовать» / «Post».
"""
from __future__ import annotations

import logging
import time
from http.cookiejar import MozillaCookieJar
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options as FFOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

LOG = logging.getLogger("tiktok-autoposter.custom")

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload?lang=en"

# Текст кнопок, которые надо тыкать, чтобы убрать всплывающие модалки/тултипы.
DISMISS_TEXTS = [
    "Понятно", "Got it", "OK", "Ок", "Принять все", "Accept all",
    "Allow all", "Разрешить все", "Skip", "Пропустить", "Close", "Закрыть",
    "Continue", "Продолжить", "I understand", "Я понимаю",
]


def _make_driver(headless: bool) -> webdriver.Firefox:
    opts = FFOptions()
    if headless:
        opts.add_argument("-headless")
    # отключаем notifications/перевод
    opts.set_preference("dom.webnotifications.enabled", False)
    opts.set_preference("intl.accept_languages", "ru-RU, ru, en-US, en")
    drv = webdriver.Firefox(options=opts)
    drv.set_page_load_timeout(120)
    return drv


def _load_cookies(driver: webdriver.Firefox, cookies_txt: Path) -> None:
    """Прочитать Netscape cookies.txt и добавить в драйвер."""
    jar = MozillaCookieJar(str(cookies_txt))
    jar.load(ignore_discard=True, ignore_expires=True)
    # сначала открываем домен, иначе add_cookie ругается
    driver.get("https://www.tiktok.com/")
    time.sleep(2)
    added = 0
    for c in jar:
        if "tiktok" not in (c.domain or ""):
            continue
        ck = {
            "name": c.name,
            "value": c.value or "",
            "domain": c.domain,
            "path": c.path or "/",
            "secure": bool(c.secure),
        }
        if c.expires:
            ck["expiry"] = int(c.expires)
        try:
            driver.add_cookie(ck)
            added += 1
        except WebDriverException as e:
            LOG.debug("cookie %s пропущена: %s", c.name, e)
    LOG.info("Загружено cookies: %d", added)


def _dismiss_overlays(driver: webdriver.Firefox) -> None:
    """Закрыть всё, что может перекрывать кнопки: модалки, баннеры cookies, тултипы."""
    # 1) клик по кнопкам с известным текстом
    for txt in DISMISS_TEXTS:
        try:
            xp = (
                f"//button[normalize-space()='{txt}']"
                f" | //div[@role='button' and normalize-space()='{txt}']"
                f" | //*[self::button or @role='button'][.//*[normalize-space()='{txt}']]"
            )
            for el in driver.find_elements(By.XPATH, xp):
                if el.is_displayed() and el.is_enabled():
                    try:
                        el.click()
                        LOG.info("Закрыл оверлей кнопкой '%s'", txt)
                        time.sleep(0.5)
                    except (ElementClickInterceptedException, StaleElementReferenceException):
                        driver.execute_script("arguments[0].click();", el)
                        time.sleep(0.5)
        except WebDriverException:
            pass

    # 2) брутальный JS: скрыть всё, что выглядит как модалка/маска
    js = r"""
    const killers = [
      '[class*="mask" i]', '[class*="overlay" i]', '[class*="Modal" i]',
      '[class*="dialog" i]', '[class*="popup" i]', '[class*="Tooltip" i]',
      '[class*="guide" i]', '[class*="Onboarding" i]', '[class*="cookie" i]',
    ];
    let killed = 0;
    for (const sel of killers) {
      document.querySelectorAll(sel).forEach(el => {
        const r = el.getBoundingClientRect();
        // только если реально перекрывает середину экрана
        if (r.width > 200 && r.height > 100 && el.offsetParent !== null) {
          el.style.setProperty('display', 'none', 'important');
          killed++;
        }
      });
    }
    return killed;
    """
    try:
        killed = driver.execute_script(js)
        if killed:
            LOG.info("Скрыл %d оверлей(ев) через JS", killed)
    except WebDriverException:
        pass


def _find_in_any_frame(driver: webdriver.Firefox, by: str, sel: str, timeout: int = 30):
    """Найти элемент в основном документе или в любом iframe."""
    end = time.time() + timeout
    while time.time() < end:
        driver.switch_to.default_content()
        try:
            return driver.find_element(by, sel)
        except NoSuchElementException:
            pass
        # пробуем все iframes
        for fr in driver.find_elements(By.TAG_NAME, "iframe"):
            try:
                driver.switch_to.frame(fr)
                try:
                    return driver.find_element(by, sel)
                except NoSuchElementException:
                    driver.switch_to.default_content()
            except WebDriverException:
                driver.switch_to.default_content()
        time.sleep(1)
    raise TimeoutException(f"Не найден элемент {by}={sel}")


def _set_description(driver: webdriver.Firefox, text: str) -> None:
    # TikTok Studio использует contenteditable div
    candidates = [
        (By.CSS_SELECTOR, "div[contenteditable='true']"),
        (By.CSS_SELECTOR, "div.public-DraftEditor-content"),
    ]
    el = None
    for by, sel in candidates:
        els = driver.find_elements(by, sel)
        if els:
            el = els[0]
            break
    if el is None:
        raise RuntimeError("Не нашёл поле описания")
    try:
        el.click()
    except ElementClickInterceptedException:
        _dismiss_overlays(driver)
        el.click()
    # очищаем
    el.send_keys(Keys.CONTROL, "a")
    el.send_keys(Keys.DELETE)
    # печатаем по символу, чтобы TikTok принял
    for ch in text:
        el.send_keys(ch)
    time.sleep(1)


def _click_publish(driver: webdriver.Firefox) -> None:
    xp = (
        "//button[normalize-space()='Опубликовать']"
        " | //button[normalize-space()='Post']"
        " | //button[contains(@data-e2e,'post') or contains(@data-e2e,'publish')]"
    )
    wait = WebDriverWait(driver, 60)
    btn = wait.until(EC.presence_of_element_located((By.XPATH, xp)))
    # ждём, пока станет enabled (TikTok проверяет видео ~10-30с)
    deadline = time.time() + 180
    while time.time() < deadline:
        _dismiss_overlays(driver)
        try:
            if btn.is_enabled() and btn.get_attribute("aria-disabled") != "true":
                break
        except StaleElementReferenceException:
            btn = driver.find_element(By.XPATH, xp)
        time.sleep(2)

    for attempt in range(5):
        _dismiss_overlays(driver)
        try:
            btn.click()
            LOG.info("Нажал «Опубликовать»")
            _confirm_publish_dialog(driver)
            return
        except (ElementClickInterceptedException, StaleElementReferenceException) as e:
            LOG.warning("Клик по «Опубликовать» перехвачен (%s), попытка %d/5", type(e).__name__, attempt + 1)
            time.sleep(2)
            try:
                btn = driver.find_element(By.XPATH, xp)
                driver.execute_script("arguments[0].click();", btn)
                LOG.info("Опубликовал JS-кликом")
                _confirm_publish_dialog(driver)
                return
            except WebDriverException:
                pass
    raise RuntimeError("Не удалось кликнуть «Опубликовать»: оверлеи не закрываются")


def _confirm_publish_dialog(driver: webdriver.Firefox) -> None:
    """
    После первого клика TikTok может показать модалку
    «Продолжить публикацию? Ваше видео ещё проверяется ... [Отмена] [Опубликовать]».
    Надо нажать красную «Опубликовать» внутри этой модалки.
    """
    # Текст заголовка, по которому ловим именно эту модалку
    dialog_xp = (
        "//*[contains(normalize-space(.), 'Продолжить публикацию')"
        " or contains(normalize-space(.), 'Continue to post')"
        " or contains(normalize-space(.), 'still being checked')"
        " or contains(normalize-space(.), 'ещё проверяется')]"
    )
    deadline = time.time() + 15
    found = False
    while time.time() < deadline:
        try:
            els = driver.find_elements(By.XPATH, dialog_xp)
            if any(e.is_displayed() for e in els):
                found = True
                break
        except WebDriverException:
            pass
        time.sleep(1)
    if not found:
        return  # модалки не было — всё ок

    LOG.info("Появилась модалка подтверждения публикации — подтверждаю")
    confirm_xp = (
        "//div[@role='dialog']//button[normalize-space()='Опубликовать']"
        " | //div[@role='dialog']//button[normalize-space()='Post']"
        " | //div[@role='dialog']//button[normalize-space()='Continue']"
        " | //div[@role='dialog']//button[normalize-space()='Продолжить']"
    )
    # fallback без role=dialog (TikTok иногда использует обычный div)
    confirm_xp_fb = (
        "//button[normalize-space()='Опубликовать']"
        " | //button[normalize-space()='Post']"
    )
    for attempt in range(6):
        for xp in (confirm_xp, confirm_xp_fb):
            try:
                btns = [b for b in driver.find_elements(By.XPATH, xp) if b.is_displayed() and b.is_enabled()]
                # Берём ПОСЛЕДНЮЮ — это та, что в модалке поверх основной
                if btns:
                    b = btns[-1]
                    try:
                        b.click()
                    except (ElementClickInterceptedException, StaleElementReferenceException):
                        driver.execute_script("arguments[0].click();", b)
                    LOG.info("Подтвердил публикацию (попытка %d)", attempt + 1)
                    time.sleep(3)
                    return
            except WebDriverException:
                continue
        time.sleep(2)
    LOG.warning("Не смог подтвердить модалку публикации — возможно, видео уже ушло")


def upload_video_custom(
    filename: str,
    description: str,
    cookies: str,
    headless: bool = False,
) -> None:
    """Опубликовать одно видео. Бросает исключение при ошибке."""
    video = Path(filename).resolve()
    if not video.exists():
        raise FileNotFoundError(video)

    driver = _make_driver(headless)
    try:
        _load_cookies(driver, Path(cookies))

        LOG.info("Открываю %s", UPLOAD_URL)
        driver.get(UPLOAD_URL)
        time.sleep(5)
        _dismiss_overlays(driver)

        # input[type=file] обычно вне iframe в TikTok Studio
        LOG.info("Загружаю файл: %s", video.name)
        try:
            file_input = WebDriverWait(driver, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='file']"))
            )
        except TimeoutException:
            file_input = _find_in_any_frame(driver, By.CSS_SELECTOR, "input[type='file']", timeout=30)
        file_input.send_keys(str(video))

        # ждём, пока появится поле описания (= видео начало обрабатываться)
        WebDriverWait(driver, 120).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div[contenteditable='true']"))
        )
        time.sleep(3)
        _dismiss_overlays(driver)

        LOG.info("Пишу описание")
        _set_description(driver, description)
        _dismiss_overlays(driver)

        _click_publish(driver)

        # ждём подтверждения публикации
        time.sleep(8)
        _dismiss_overlays(driver)
        # эвристика успеха — URL ушёл с /upload или появилась карточка "опубликовано"
        ok = False
        for _ in range(30):
            url = driver.current_url
            if "upload" not in url:
                ok = True
                break
            body = driver.page_source.lower()
            if any(k in body for k in ("опубликовано", "your video is being uploaded", "uploaded", "your post")):
                ok = True
                break
            time.sleep(2)
        if not ok:
            LOG.warning("Не получил явного подтверждения публикации — считаю успехом, если ошибок не было")
    finally:
        try:
            driver.quit()
        except WebDriverException:
            pass