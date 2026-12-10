import asyncio
from datetime import datetime
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
from typing import Any
import zipfile
from zoneinfo import ZoneInfo

import aiohttp
from aiohttp import web
from bs4 import BeautifulSoup

# ==============================================================================
# ЗАГРУЗКА .env И КОНФИГУРАЦИЯ СЕРВЕРА (СЕКРЕТЫ СТРОГО ЧЕРЕЗ ENV)
# ==============================================================================


def _load_dotenv_files() -> None:
    """Подгружает .env из текущей или родительской папки (/home/container/.env) без зависимостей."""
    here = Path(__file__).resolve().parent
    for env_path in (here / ".env", here.parent / ".env"):
        if not env_path.is_file():
            continue
        try:
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[7:].strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                if k:
                    os.environ.setdefault(k, v)
        except Exception:
            pass


_load_dotenv_files()
BOOTSTRAP_MODE = os.getenv("BOOTSTRAP_MODE") == "1"

SERVER_IP = os.getenv("SERVER_IP", "78.154.103.46")
SERVER_PORT = int(os.getenv("SERVER_PORT") or os.getenv("PORT") or "11903")
SERVER_HOST = "0.0.0.0"

# Короткий путь доступа (не обрезается браузерами и легко вводится вручную)
SECRET_SLUG = os.getenv("SECRET_SLUG", "ufa").strip("/") or "ufa"
COOKIE_NAME = "ufa_access"
COOKIE_MAX_AGE = 31536000  # 1 год

TZ_UFA = ZoneInfo("Asia/Yekaterinburg")

# ЭлЖур (читается строго из переменных окружения)
ELJUR_BASE_URL = os.getenv("ELJUR_BASE_URL", "https://bksmpp.eljur.ru").rstrip("/")
ELJUR_LOGIN = os.getenv("ELJUR_LOGIN", "").strip()
ELJUR_PASSWORD = os.getenv("ELJUR_PASSWORD", "").strip()
ELJUR_STUDENT_ID = os.getenv("ELJUR_STUDENT_ID", "u.2489").strip()

# Автобус №165 (ост. «Детская библиотека», go.2gis.com/OVtvJ -> «Дорогино», UTC+5)
BUS_165_STATION_ID = "2393323281055814"
BUS_165_PLATFORM_ID = "2393220201841489"
BUS_165_STOP_LAT = 54.817197
BUS_165_STOP_LON = 56.075855
BUS_165_2GIS_SHORT_URL = "https://go.2gis.com/OVtvJ"
BUS_165_2GIS_STATION_URL = f"https://2gis.ru/ufa/station/{BUS_165_STATION_ID}"
BUS_165_2GIS_STOP_URL = (
    "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197"
    "?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21"
)
BUS_165_2GIS_ROUTE_URL = "https://2gis.ru/ufa/route/2393143076755373"
BUS_STOP_OFFSET_MIN = 0  # без искусственных сдвигов: 2ГИС отдаёт точное время с остановки
BUS_CACHE_TTL = 24 * 3600  # кэш расписания автобуса на 24 часа для снижения CPU
BUS_MAX_RESPONSE_BYTES = 250 * 1024  # жёсткий лимит чтения HTML (250 КБ)
TRANSPORT_PROXY = os.getenv("TRANSPORT_PROXY", "").strip() or None

# Карта «Алга» (номер из ENV, никаких серверных HTTP-запросов к alga-card.ru)
ALGA_CARD_NUMBER = os.getenv("ALGA_CARD_NUMBER", "").strip()
ALGA_CARD_MASK = (
    f"•••• {ALGA_CARD_NUMBER[-4:]}" if len(ALGA_CARD_NUMBER) >= 4 else "•••• ----"
)
ALGA_SITE_URL = "https://alga-card.ru"

# Автообновление из GitHub (по умолчанию 300 сек / 5 мин для экономии CPU)
GIT_REMOTE = os.getenv("GIT_REMOTE", "origin").strip() or "origin"
GIT_BRANCH = os.getenv("GIT_BRANCH", "main").strip() or "main"
AUTO_UPDATE_INTERVAL = max(30, int(os.getenv("AUTO_UPDATE_INTERVAL", "300")))
UPDATE_WEBHOOK_KEY = os.getenv("UPDATE_WEBHOOK_KEY", "").strip()

# Локальные файлы состояния (вне папки app/ при запуске через загрузчик)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR.parent if BOOTSTRAP_MODE else BASE_DIR
CONFIG_FILE = DATA_DIR / "config.json"
CACHE_FILE = DATA_DIR / "cache.json"
ALGA_BALANCE_FILE = DATA_DIR / "alga_balance.json"
BUS_CUSTOM_FILE = DATA_DIR / "bus_165_custom.json"
EXTENSION_DIR = BASE_DIR / "browser_extension"

ELJUR_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=7)
TRANSPORT_TIMEOUT = aiohttp.ClientTimeout(total=12, connect=6)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

WEEKDAYS_RU_FULL = [
    "Понедельник", "Вторник", "Среда", "Четверг",
    "Пятница", "Суббота", "Воскресенье",
]
MONTHS_RU_GEN = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
DEFAULT_BELLS = {
    1: ("08:30", "09:15"),
    2: ("09:20", "10:05"),
    3: ("10:15", "11:00"),
    4: ("11:05", "11:50"),
    5: ("12:20", "13:05"),
    6: ("13:10", "13:55"),
    7: ("14:05", "14:50"),
    8: ("14:55", "15:40"),
    9: ("15:50", "16:35"),
    10: ("16:40", "17:25"),
}

# Регулярка для очистки дублирующегося времени/номера урока в начале названия предмета
LEADING_TIME_OR_NUM_RE = re.compile(
    r"^\s*(?:"
    r"(?:№\s*)?\d{1,2}\s*[.)]\s*"
    r"|"
    r"[\(\[]?\d{1,2}[:.]\d{2}\s*(?:[-–—−]\s*\d{1,2}[:.]\d{2})?[\)\]]?\s*(?:[-–—−:·•|]\s*)?"
    r")+"
)
TIME_RANGE_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*[-–—−]\s*(\d{1,2})[:.](\d{2})\b")
SINGLE_TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\b")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("ufa_pwa")

REFRESH_LOCK = asyncio.Lock()
BUS_LOCK = asyncio.Lock()
UPDATE_LOCK = asyncio.Lock()

# ==============================================================================
# УТИЛИТЫ И ХРАНЕНИЕ ДАННЫХ
# ==============================================================================


def now_ufa() -> datetime:
    return datetime.now(TZ_UFA)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Ошибка чтения %s: %s", path.name, exc)
        return default


def save_json(path: Path, data: Any) -> None:
    try:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        logger.error("Ошибка записи %s: %s", path.name, exc)


def get_legacy_key() -> str:
    env_key = os.getenv("ACCESS_KEY", "").strip()
    if env_key:
        return env_key
    cfg = load_json(CONFIG_FILE, {})
    return str(cfg.get("access_key") or "").strip()


LEGACY_KEY = get_legacy_key()


def make_http_session(timeout: aiohttp.ClientTimeout) -> aiohttp.ClientSession:
    connector = aiohttp.TCPConnector(ssl=False)
    return aiohttp.ClientSession(
        connector=connector,
        timeout=timeout,
        headers=DEFAULT_HEADERS,
        cookie_jar=aiohttp.CookieJar(unsafe=True),
    )


def clean_subject_name(raw: str) -> str:
    """Удаляет дублирующееся время и номер урока в начале названия предмета."""
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    cleaned = LEADING_TIME_OR_NUM_RE.sub("", text).strip()
    cleaned = LEADING_TIME_OR_NUM_RE.sub("", cleaned).strip()
    cleaned = re.sub(r"^[-–—−:·•|]+\s*", "", cleaned).strip()
    return cleaned or text


def add_minutes_hhmm(hhmm: str, delta_minutes: int = 45) -> str:
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(hhmm or "").strip())
    if not m:
        return hhmm
    total = int(m.group(1)) * 60 + int(m.group(2)) + delta_minutes
    total = total % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def normalize_lesson_times(start_t: str, end_t: str) -> tuple[str, str]:
    """Если время окончания совпадает со временем начала (например, 08:30–08:30), подставляет +45 минут."""
    s = str(start_t or "").strip()
    e = str(end_t or "").strip()
    m_s = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if not m_s:
        return s, e
    s_norm = f"{int(m_s.group(1)):02d}:{m_s.group(2)}"
    m_e = re.match(r"^(\d{1,2}):(\d{2})$", e)
    e_norm = f"{int(m_e.group(1)):02d}:{m_e.group(2)}" if m_e else ""
    if s_norm != "00:00" and (not e_norm or e_norm == s_norm or e_norm == "00:00"):
        e_norm = add_minutes_hhmm(s_norm, 45)
    return s_norm, e_norm


# ==============================================================================
# МОДУЛЬ АВТООБНОВЛЕНИЯ И АВТО-РЕСТАРТА (WISPBYTE + GITHUB)
# ==============================================================================


async def _run_subprocess(*args: str, timeout: float = 60.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(BASE_DIR),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"Таймаут команды: {' '.join(args)}")
    return (
        proc.returncode or 0,
        stdout_b.decode("utf-8", errors="replace").strip(),
        stderr_b.decode("utf-8", errors="replace").strip(),
    )


async def _is_git_repository() -> bool:
    if not (BASE_DIR / ".git").exists():
        return False
    try:
        code, out, _ = await _run_subprocess(
            "git", "rev-parse", "--is-inside-work-tree", timeout=10.0
        )
        return code == 0 and out.strip().lower() == "true"
    except Exception:
        return False


async def _graceful_restart(
    app: web.Application, delay: float = 0.6, exit_code: int = 0
) -> None:
    """Корректно завершает фоновые задачи/сессии и вызывает os._exit для рестарта контейнера."""
    await asyncio.sleep(delay)
    logger.info("[AUTO-UPDATE] Обновление установлено, перезапуск...")
    try:
        for key in ("bg_task",):
            task = app.get(key)
            if task and not task.done():
                task.cancel()
        session = app.get("shared_session")
        if session and not session.closed:
            await session.close()
    except Exception as exc:
        logger.warning("[AUTO-UPDATE] Ошибка при закрытии ресурсов перед рестартом: %s", exc)
    finally:
        for handler in logging.getLogger().handlers:
            try:
                handler.flush()
            except Exception:
                pass
        os._exit(exit_code)


async def check_and_apply_update(
    app: web.Application, trigger: str = "timer"
) -> dict[str, Any]:
    async with UPDATE_LOCK:
        if not await _is_git_repository():
            return {
                "ok": False,
                "updated": False,
                "reason": "not_git_repo",
                "message": "Локальная директория не является git-репозиторием",
            }

        code, _, err = await _run_subprocess(
            "git", "fetch", GIT_REMOTE, GIT_BRANCH, timeout=30.0
        )
        if code != 0:
            raise RuntimeError(f"git fetch завершился с кодом {code}: {err}")

        code_l, local_sha, err_l = await _run_subprocess(
            "git", "rev-parse", "HEAD", timeout=10.0
        )
        code_r, remote_sha, err_r = await _run_subprocess(
            "git", "rev-parse", f"{GIT_REMOTE}/{GIT_BRANCH}", timeout=10.0
        )
        if code_l != 0 or code_r != 0:
            raise RuntimeError(f"Ошибка получения SHA коммитов: {err_l or err_r}")

        if local_sha == remote_sha:
            return {
                "ok": True,
                "updated": False,
                "reason": "up_to_date",
                "commit": local_sha[:7],
            }

        logger.info(
            "[AUTO-UPDATE] Найден новый коммит (%s -> %s, источник: %s)",
            local_sha[:7],
            remote_sha[:7],
            trigger,
        )

        _, changed_files_raw, _ = await _run_subprocess(
            "git", "diff", "--name-only", f"{local_sha}..{remote_sha}", timeout=15.0
        )
        changed_files = {
            line.strip() for line in changed_files_raw.splitlines() if line.strip()
        }
        req_changed = "requirements.txt" in changed_files

        code_p, pull_out, pull_err = await _run_subprocess(
            "git", "pull", GIT_REMOTE, GIT_BRANCH, timeout=45.0
        )
        if code_p != 0:
            raise RuntimeError(f"git pull завершился с кодом {code_p}: {pull_err}")
        logger.info("[AUTO-UPDATE] git pull выполнен: %s", pull_out or "OK")

        if req_changed:
            logger.info("[AUTO-UPDATE] Обнаружены изменения в requirements.txt, установка зависимостей...")
            code_pip, _, pip_err = await _run_subprocess(
                sys.executable, "-m", "pip", "install", "-r", "requirements.txt",
                timeout=180.0,
            )
            if code_pip != 0:
                logger.error("[AUTO-UPDATE] Ошибка pip install: %s", pip_err)
            else:
                logger.info("[AUTO-UPDATE] Зависимости успешно обновлены.")

        delay = 0.8 if trigger == "webhook" else 0.2
        asyncio.create_task(_graceful_restart(app, delay=delay))

        return {
            "ok": True,
            "updated": True,
            "old_commit": local_sha[:7],
            "new_commit": remote_sha[:7],
            "requirements_updated": req_changed,
            "restarting": True,
        }


async def auto_updater(app: web.Application) -> None:
    if BOOTSTRAP_MODE:
        logger.info("[AUTO-UPDATE] Управление обновлениями передано загрузчику (GitHub API).")
        return
    if not await _is_git_repository():
        logger.warning(
            "[AUTO-UPDATE] Директория %s не является git-репозиторием — автообновление отключено.",
            BASE_DIR,
        )
        return

    logger.info(
        "[AUTO-UPDATE] Модуль автообновления активен (ветка %s/%s, интервал %d сек).",
        GIT_REMOTE,
        GIT_BRANCH,
        AUTO_UPDATE_INTERVAL,
    )
    while True:
        await asyncio.sleep(AUTO_UPDATE_INTERVAL)
        try:
            await check_and_apply_update(app, trigger="timer")
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("[AUTO-UPDATE] Ошибка проверки обновлений: %s", exc)


# ==============================================================================
# ПАРСИНГ ЭЛЖУР (РАСПИСАНИЕ НА ВСЮ НЕДЕЛЮ И ОЦЕНКИ)
# ==============================================================================


def _parse_date_from_text(text: str, ref_dt: datetime) -> str | None:
    cleaned = " ".join(text.lower().split())
    m_num = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b", cleaned)
    if m_num:
        day = int(m_num.group(1))
        month = int(m_num.group(2))
        year_raw = m_num.group(3)
        if year_raw:
            year = int(year_raw) + 2000 if len(year_raw) == 2 else int(year_raw)
        else:
            year = ref_dt.year
            if month == 1 and ref_dt.month == 12:
                year += 1
            elif month == 12 and ref_dt.month == 1:
                year -= 1
        try:
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            pass

    for m_name, m_idx in MONTHS_RU_GEN.items():
        m_word = re.search(rf"\b(\d{{1,2}})\s+{m_name}\b", cleaned)
        if m_word:
            day = int(m_word.group(1))
            year = ref_dt.year
            if m_idx == 1 and ref_dt.month == 12:
                year += 1
            elif m_idx == 12 and ref_dt.month == 1:
                year -= 1
            try:
                return datetime(year, m_idx, day).strftime("%Y-%m-%d")
            except ValueError:
                pass
    return None


def _extract_lessons_from_html(
    page_html: str, ref_dt: datetime
) -> dict[str, list[dict[str, Any]]]:
    soup = BeautifulSoup(page_html, "html.parser")
    schedule_by_date: dict[str, list[dict[str, Any]]] = {}

    day_blocks = soup.select(
        "div.dnevnik-day, div.schedule__day, section.dnevnik-day, div[data-date]"
    )
    if not day_blocks:
        for header in soup.find_all(["h2", "h3", "h4", "div", "caption"]):
            txt = header.get_text(" ", strip=True)
            if any(w.lower() in txt.lower() for w in WEEKDAYS_RU_FULL):
                parent = header.parent
                if parent and parent not in day_blocks and len(txt) < 80:
                    day_blocks.append(parent)

    for block in day_blocks:
        date_str = block.get("data-date")
        if not date_str or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(date_str)):
            header_el = block.select_one(
                ".dnevnik-day__title, .dnevnik-day__header, .schedule__day-title, h2, h3, h4, caption"
            )
            header_text = (
                header_el.get_text(" ", strip=True)
                if header_el
                else block.get_text(" ", strip=True)[:80]
            )
            date_str = _parse_date_from_text(header_text, ref_dt)

        if not date_str:
            continue

        lesson_nodes = block.select(
            "div.dnevnik-lesson, div.schedule__lesson, tr.dnevnik-lesson, tr"
        )
        parsed_lessons: list[dict[str, Any]] = []

        for idx, node in enumerate(lesson_nodes, start=1):
            node_text = " ".join(node.get_text(" ", strip=True).split())
            if not node_text or len(node_text) < 3:
                continue
            if node.name == "tr" and node.find("th") and not node.find("td"):
                continue

            subj_el = node.select_one(
                ".dnevnik-lesson__subject, .js-rt_licey-dnevnik-subject, "
                ".schedule__subject, .lesson-subject, td.subject"
            )
            raw_subject = ""
            if subj_el:
                raw_subject = " ".join(subj_el.get_text(" ", strip=True).split())
            else:
                tds = node.find_all("td")
                if len(tds) >= 2:
                    candidates = [
                        " ".join(td.get_text(" ", strip=True).split()) for td in tds
                    ]
                    raw_subject = next(
                        (
                            c
                            for c in candidates
                            if len(c) > 2
                            and not re.match(r"^[\d\s:.\-–—−/]+$", c)
                        ),
                        "",
                    )
                else:
                    raw_subject = TIME_RANGE_RE.sub("", node_text)
                    raw_subject = re.sub(r"^\d+[\.)]?\s*", "", raw_subject).strip()

            time_el = node.select_one(
                ".dnevnik-lesson__time, .schedule__time, .lesson-time"
            )
            time_sources = [
                time_el.get_text(" ", strip=True) if time_el else "",
                raw_subject,
                node_text,
            ]
            m_time = None
            for src in time_sources:
                if src:
                    m_time = TIME_RANGE_RE.search(src)
                    if m_time:
                        break

            if m_time:
                start_t = f"{int(m_time.group(1)):02d}:{m_time.group(2)}"
                end_t = f"{int(m_time.group(3)):02d}:{m_time.group(4)}"
            else:
                m_single = None
                for src in time_sources:
                    if src:
                        m_single = SINGLE_TIME_RE.search(src)
                        if m_single:
                            break
                if m_single:
                    start_t = f"{int(m_single.group(1)):02d}:{m_single.group(2)}"
                    end_t = add_minutes_hhmm(start_t, 45)
                else:
                    num_el = node.select_one(
                        ".dnevnik-lesson__number, .schedule__number, .lesson-num"
                    )
                    num_match = re.search(
                        r"\b([1-9]|10)\b",
                        num_el.get_text(strip=True) if num_el else "",
                    )
                    lesson_num = int(num_match.group(1)) if num_match else idx
                    start_t, end_t = DEFAULT_BELLS.get(lesson_num, ("00:00", "00:00"))

            start_t, end_t = normalize_lesson_times(start_t, end_t)

            subject = clean_subject_name(raw_subject)
            if not subject or len(subject) < 2:
                continue
            if subject.lower() in {"предмет", "время", "урок", "кабинет", "дз"}:
                continue

            marks: list[str] = []
            mark_els = node.select(
                ".dnevnik-mark, .dnevnik-lesson__marks .mark, .schedule__mark, span.ball, a.mark"
            )
            for m_el in mark_els:
                m_val = m_el.get_text(strip=True)
                if m_val and len(m_val) <= 5 and m_val not in marks:
                    marks.append(m_val)

            lesson_item = {
                "start": start_t,
                "end": end_t,
                "subject": subject,
                "marks": marks,
            }
            if lesson_item not in parsed_lessons:
                parsed_lessons.append(lesson_item)

        if parsed_lessons:
            parsed_lessons.sort(key=lambda x: x["start"])
            if date_str not in schedule_by_date or len(parsed_lessons) >= len(
                schedule_by_date[date_str]
            ):
                schedule_by_date[date_str] = parsed_lessons

    return schedule_by_date


def _extract_grades_from_html(page_html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(page_html, "html.parser")
    grades_list: list[dict[str, Any]] = []
    seen_subjects: set[str] = set()

    def _add_grade_entry(
        subject_raw: str,
        marks: list[str],
        avg_val: float | None,
        final_val: str | None = None,
    ) -> None:
        subj = clean_subject_name(subject_raw)
        if not subj or len(subj) < 2:
            return
        if subj.lower() in {"предмет", "дисциплина", "итого", "средний балл", "№", "всего"}:
            return
        if avg_val is None:
            numeric_marks = [
                int(m[0]) for m in marks if m and m[0] in {"2", "3", "4", "5"}
            ]
            if numeric_marks:
                avg_val = round(sum(numeric_marks) / len(numeric_marks), 2)
        if not marks and avg_val is None and not final_val:
            return
        key = subj.lower()
        if key not in seen_subjects:
            seen_subjects.add(key)
            entry: dict[str, Any] = {
                "subject": subj,
                "marks": marks,
                "avg": avg_val,
            }
            if final_val:
                entry["final"] = final_val
            grades_list.append(entry)

    for table in soup.select("table"):
        for row in table.select("tr"):
            cells = row.find_all(["td", "th"])
            if len(cells) < 2 or all(c.name == "th" for c in cells):
                continue

            first_text = " ".join(cells[0].get_text(" ", strip=True).split())
            if not first_text or len(first_text) < 2:
                continue
            start_idx = 1
            if first_text.lower() in {"№", "n"} or re.match(r"^\d{1,2}\.?$", first_text):
                if len(cells) >= 3:
                    first_text = " ".join(cells[1].get_text(" ", strip=True).split())
                    start_idx = 2
                else:
                    continue

            marks: list[str] = []
            mark_els = row.select(
                ".dnevnik-mark, .mark, span.ball, a[data-mark], .cell-data, .gq-mark"
            )
            if mark_els:
                for el in mark_els:
                    val = el.get_text(strip=True)
                    if re.match(r"^([2-5][+-]?|н|н/а|зач|осв)$", val.lower()):
                        marks.append(val)
            else:
                for c in cells[start_idx:]:
                    c_txt = c.get_text(" ", strip=True)
                    if re.match(r"^[1-5][.,]\d{1,2}$", c_txt):
                        continue
                    for token in re.findall(r"\b[2-5][+-]?\b", c_txt):
                        marks.append(token)

            avg_val: float | None = None
            final_val: str | None = None
            for c in reversed(cells[start_idx:]):
                c_txt = c.get_text(strip=True).replace(",", ".")
                if avg_val is None and re.match(r"^[1-5]\.\d{1,2}$", c_txt):
                    avg_val = float(c_txt)
                    continue
                if final_val is None and re.match(r"^([2-5]|зач|н/а)$", c_txt.lower()):
                    cls_str = " ".join(c.get("class") or []).lower()
                    if any(w in cls_str for w in ("itog", "final", "total", "period")):
                        final_val = c_txt

            _add_grade_entry(first_text, marks, avg_val, final_val)

    if not grades_list:
        for row in soup.select(
            "div.gq-row, div.grades-row, div.dnevnik-grades__row, div.journal-grades__row, div[data-subject]"
        ):
            subj_el = row.select_one(
                ".gq-subject, .grades-subject, .dnevnik-grades__subject, .subject, [data-subject-name]"
            )
            subj_txt = (
                subj_el.get_text(" ", strip=True)
                if subj_el
                else str(row.get("data-subject") or "")
            )
            if not subj_txt:
                continue
            marks = []
            for el in row.select(".dnevnik-mark, .mark, .gq-mark, span.ball, a[data-mark]"):
                val = el.get_text(strip=True)
                if re.match(r"^([2-5][+-]?|н|н/а|зач|осв)$", val.lower()):
                    marks.append(val)
            avg_val = None
            avg_el = row.select_one(".gq-avg, .avg, .average, .ball-avg")
            if avg_el:
                raw_avg = avg_el.get_text(strip=True).replace(",", ".")
                if re.match(r"^[1-5]\.\d{1,2}$", raw_avg):
                    avg_val = float(raw_avg)
            _add_grade_entry(subj_txt, marks, avg_val)

    return grades_list


async def fetch_eljur_data() -> dict[str, Any]:
    if not ELJUR_LOGIN or not ELJUR_PASSWORD:
        raise RuntimeError("Не заданы ELJUR_LOGIN / ELJUR_PASSWORD в переменных окружения")

    ref_dt = now_ufa()
    async with make_http_session(ELJUR_TIMEOUT) as session:
        auth_page_url = f"{ELJUR_BASE_URL}/authorize"
        async with session.get(auth_page_url) as resp:
            auth_html = await resp.text()

        soup = BeautifulSoup(auth_html, "html.parser")
        payload: dict[str, str] = {
            "username": ELJUR_LOGIN,
            "password": ELJUR_PASSWORD,
            "return_uri": "/journal-app",
        }
        form = soup.find("form")
        if form:
            for inp in form.find_all("input"):
                name = inp.get("name")
                val = inp.get("value", "")
                if name and name not in payload and inp.get("type") == "hidden":
                    payload[name] = val

        ajax_url = f"{ELJUR_BASE_URL}/ajaxauthorize"
        ajax_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": auth_page_url,
            "Origin": ELJUR_BASE_URL,
        }
        async with session.post(
            ajax_url, data=payload, headers=ajax_headers
        ) as auth_resp:
            auth_text = await auth_resp.text()
            if auth_resp.status >= 400:
                raise RuntimeError(f"HTTP {auth_resp.status} при входе в ЭлЖур")
            try:
                auth_json = json.loads(auth_text)
                if auth_json.get("result") is False:
                    raise RuntimeError(auth_json.get("error") or "Ошибка входа ЭлЖур")
            except json.JSONDecodeError:
                pass

        urls = {
            "week0": f"{ELJUR_BASE_URL}/journal-app",
            "week1": f"{ELJUR_BASE_URL}/journal-app?week=1",
            "sched": f"{ELJUR_BASE_URL}/journal-schedule-action/{ELJUR_STUDENT_ID}",
            "grades": f"{ELJUR_BASE_URL}/journal-student-grades-action/{ELJUR_STUDENT_ID}",
        }

        async def _get_text(url: str) -> str:
            try:
                async with session.get(url) as r:
                    return await r.text()
            except Exception as exc:
                logger.warning("Ошибка загрузки %s: %s", url, exc)
                return ""

        html_week0, html_week1, html_sched, html_grades = await asyncio.gather(
            _get_text(urls["week0"]),
            _get_text(urls["week1"]),
            _get_text(urls["sched"]),
            _get_text(urls["grades"]),
        )

        schedule: dict[str, list[dict[str, Any]]] = {}
        for page_content in (html_sched, html_week0, html_week1):
            if page_content:
                extracted = _extract_lessons_from_html(page_content, ref_dt)
                for d_key, lessons in extracted.items():
                    if d_key not in schedule or len(lessons) >= len(schedule[d_key]):
                        schedule[d_key] = lessons

        grades = _extract_grades_from_html(html_grades) if html_grades else []
        if not grades and html_week0:
            grades = _extract_grades_from_html(html_week0)

        if not schedule and not grades:
            raise RuntimeError("Не удалось распарсить страницы ЭлЖура")

        return {
            "schedule": schedule,
            "grades": grades,
            "fetched_at": ref_dt.strftime("%H:%M:%S"),
        }


# ==============================================================================
# ПАРСЕР РАСПИСАНИЯ АВТОБУСА №165 (2ГИС SSR -> BUSTIME / UFATRANSPORT -> CLIENT SYNC)
# ==============================================================================

BUS_HHMM_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
BUS_DIR_FORWARD_KWS = ("дорогин", "якутов", "иглин", "шакш")
BUS_DIR_REVERSE_KWS = ("колхозн",)
BUS_WEEKDAY_KWS = ("будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon-fri")
BUS_WEEKEND_KWS = ("выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat-sun", "holiday")


def _normalize_hhmm_list(raw_times: list[str], offset_min: int = 0) -> list[str]:
    """Валидирует, сдвигает на offset_min (если задано), дедуплицирует и сортирует рейсы HH:MM."""
    seen: set[int] = set()
    for item in raw_times:
        m = BUS_HHMM_RE.search(str(item or ""))
        if not m:
            continue
        hh, mm = int(m.group(1)), int(m.group(2))
        total = hh * 60 + mm + offset_min
        if total < 0 or total >= 24 * 60:
            total = total % (24 * 60)
        # Отсекаем ночные артефакты (маршрут 165 работает примерно с 05:00 до 23:55)
        if 300 <= total <= 1435:
            seen.add(total)
    return [f"{t // 60:02d}:{t % 60:02d}" for t in sorted(seen)]


def _extract_2gis_initial_state(html: str) -> dict[str, Any] | None:
    """Извлекает SSR JSON (initialState / window.__INITIAL_STATE__) со страницы 2ГИС."""
    if not html:
        return None
    # Вариант 1: var initialState = JSON.parse("...");
    m = re.search(r'''initialState\s*=\s*JSON\.parse\((['"])(.*?)\1\)\s*;''', html, re.S)
    if m:
        try:
            raw_str = json.loads(f'"{m.group(2)}"') if m.group(1) == '"' else m.group(2)
            parsed = json.loads(raw_str)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    # Вариант 2: window.__INITIAL_STATE__ = {...}; или var initialState = {...};
    for marker in ("window.__INITIAL_STATE__", "var initialState", "initialState"):
        idx = html.find(marker)
        if idx == -1:
            continue
        eq_idx = html.find("=", idx)
        if eq_idx == -1:
            continue
        brace_idx = html.find("{", eq_idx)
        if brace_idx == -1 or brace_idx - eq_idx > 40:
            continue
        depth = 0
        in_str = False
        esc = False
        end_idx = -1
        for pos in range(brace_idx, min(len(html), brace_idx + 2_500_000)):
            ch = html[pos]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end_idx = pos + 1
                        break
        if end_idx != -1:
            try:
                parsed = json.loads(html[brace_idx:end_idx])
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
    return None


def _collect_times_from_obj(obj: Any) -> tuple[list[str], list[str], list[str]]:
    """Рекурсивно собирает (weekdays, weekends, generic) времена HH:MM из узла 2ГИС."""
    weekdays: list[str] = []
    weekends: list[str] = []
    generic: list[str] = []

    def _walk(node: Any, bucket: str = "generic") -> None:
        if isinstance(node, str):
            found = [f"{int(a):02d}:{b}" for a, b in BUS_HHMM_RE.findall(node)]
            if found:
                if bucket == "weekday":
                    weekdays.extend(found)
                elif bucket == "weekend":
                    weekends.extend(found)
                else:
                    generic.extend(found)
            return
        if isinstance(node, list):
            for el in node:
                _walk(el, bucket)
            return
        if isinstance(node, dict):
            # Определяем, относится ли этот словарь к будням или выходным
            local_bucket = bucket
            meta_txt = " ".join(
                str(node.get(k, ""))
                for k in ("title", "name", "label", "days", "day_type", "type", "comment", "description")
                if k in node
            ).lower()
            if any(k in meta_txt for k in BUS_WEEKEND_KWS):
                local_bucket = "weekend"
            elif any(k in meta_txt for k in BUS_WEEKDAY_KWS):
                local_bucket = "weekday"
            elif isinstance(node.get("days"), list):
                days_set = {str(d).lower() for d in node["days"]}
                if days_set & {"sat", "sun", "6", "7", "сб", "вс"} and not (days_set & {"mon", "tue", "wed", "1", "2", "3", "пн", "вт"}):
                    local_bucket = "weekend"
                elif days_set & {"mon", "tue", "wed", "1", "2", "3", "пн", "вт"} and not (days_set & {"sat", "sun", "6", "7", "сб", "вс"}):
                    local_bucket = "weekday"

            for k, v in node.items():
                kl = str(k).lower()
                child_bucket = local_bucket
                if any(w in kl for w in BUS_WEEKEND_KWS):
                    child_bucket = "weekend"
                elif any(w in kl for w in BUS_WEEKDAY_KWS):
                    child_bucket = "weekday"
                if kl in ("updated", "updated_at", "timestamp", "created_at", "current_time"):
                    continue
                _walk(v, child_bucket)

    _walk(obj)
    return weekdays, weekends, generic


def _extract_schedule_from_2gis_state(
    state: dict[str, Any], offset_min: int = 0
) -> tuple[list[str], list[str]]:
    """Ищет в SSR JSON 2ГИС маршрут №165 (в сторону Дорогино/Якутова) и извлекает сетку рейсов."""
    candidates: list[tuple[int, list[str], list[str]]] = []

    def _search(node: Any) -> None:
        if isinstance(node, dict):
            name_val = str(
                node.get("name")
                or node.get("route_name")
                or node.get("number")
                or node.get("short_name")
                or ""
            ).strip()
            is_165 = bool(re.match(r"^(?:автобус\s*)?165$", name_val, re.I))
            if is_165:
                blob = json.dumps(node, ensure_ascii=False).lower()
                # Оцениваем релевантность направления
                score = 1
                if any(k in blob for k in BUS_DIR_FORWARD_KWS):
                    score += 5
                if "детская библиотека" in blob:
                    score += 3
                wd, we, gen = _collect_times_from_obj(node)
                wd_n = _normalize_hhmm_list(wd or gen, offset_min=offset_min)
                we_n = _normalize_hhmm_list(we or gen or wd, offset_min=offset_min)
                if len(wd_n) >= 4:
                    candidates.append((score + min(len(wd_n), 40), wd_n, we_n))
            for v in node.values():
                _search(v)
        elif isinstance(node, list):
            for el in node:
                _search(el)

    _search(state)
    if not candidates:
        return [], []
    candidates.sort(key=lambda x: x[0], reverse=True)
    _, best_wd, best_we = candidates[0]
    return best_wd, best_we


async def _read_limited_text(resp: aiohttp.ClientResponse, limit: int = BUS_MAX_RESPONSE_BYTES) -> str:
    """Читает не более limit байт (250 КБ) для защиты CPU и памяти от многомегабайтных страниц."""
    raw = await resp.content.read(limit)
    return raw.decode("utf-8", errors="ignore")


def _parse_portal_schedule_html(
    html: str, offset_min: int = BUS_STOP_OFFSET_MIN
) -> tuple[list[str], list[str]]:
    """Лёгкий regex-парсер (без BeautifulSoup4) для bustime.ru / ufatransport.ru в пределах 250 КБ."""
    head_html = html[:BUS_MAX_RESPONSE_BYTES]
    # Удаляем <script> и <style> лёгкой регуляркой, затем теги
    cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", head_html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", cleaned)
    text = " ".join(text.split())

    m_fwd = re.search(r"Колхозный рынок([\s\S]{30,2200}?)Детская библиотека", text, flags=re.I)
    if m_fwd:
        fwd_times = [f"{int(a):02d}:{b}" for a, b in BUS_HHMM_RE.findall(m_fwd.group(1))]
        fwd_norm = _normalize_hhmm_list(fwd_times, offset_min=offset_min)
        if 6 <= len(fwd_norm) <= 60:
            return fwd_norm, fwd_norm

    weekdays_raw: list[str] = []
    weekends_raw: list[str] = []
    forward_generic: list[str] = []
    all_generic: list[str] = []

    # Разбиваем по крупным смысловым разделителям или скользящим окнам вокруг групп времени
    chunks = re.split(r"(?=(?:будн|выходн|рабоч|пн[–-]пт|сб[–-]вс|колхозн|якутов|дорогино))", text, flags=re.I)
    for chunk in chunks:
        if len(chunk) > 3500:
            chunk = chunk[:3500]
        ctx = chunk[:260].lower()
        if "текущее время" in ctx and len(BUS_HHMM_RE.findall(chunk)) <= 2:
            continue
        times = [f"{int(a):02d}:{b}" for a, b in BUS_HHMM_RE.findall(chunk)]
        if len(times) < 3:
            continue
        is_reverse = (
            ("до колхозн" in ctx or "в сторону колхозн" in ctx or "→ колхозн" in ctx)
            and not any(k in ctx for k in ("до якутов", "до дорогино", "до иглино", "→ якутов", "→ дорог", "→ иглин"))
        )
        if is_reverse:
            continue

        is_forward = any(k in ctx for k in BUS_DIR_FORWARD_KWS) or "колхозный рынок" in ctx
        if any(k in ctx for k in BUS_WEEKEND_KWS) and not any(k in ctx for k in BUS_WEEKDAY_KWS):
            weekends_raw.extend(times)
        elif any(k in ctx for k in BUS_WEEKDAY_KWS) and not any(k in ctx for k in BUS_WEEKEND_KWS):
            weekdays_raw.extend(times)
        elif is_forward:
            forward_generic.extend(times)
        else:
            all_generic.extend(times)

    effective_offset = 0 if "расписание остановки детская библиотека" in text.lower() else offset_min
    wd = _normalize_hhmm_list(weekdays_raw or forward_generic or all_generic, offset_min=effective_offset)
    we = _normalize_hhmm_list(weekends_raw or forward_generic or weekdays_raw or all_generic, offset_min=effective_offset)
    return wd, we


async def _fetch_bus_from_2gis(session: aiohttp.ClientSession) -> tuple[list[str], list[str], str]:
    """Источник 1: лёгкий regex-разбор первых 250 КБ 2ГИС Уфа (без BeautifulSoup4)."""
    headers = {
        **DEFAULT_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://2gis.ru/ufa",
    }
    targets = [
        (BUS_165_2GIS_STATION_URL, 0),
        (BUS_165_2GIS_STOP_URL, 0),
        (BUS_165_2GIS_SHORT_URL, 0),
    ]
    for url, offset_min in targets:
        try:
            async with session.get(
                url, headers=headers, proxy=TRANSPORT_PROXY, allow_redirects=True
            ) as resp:
                if resp.status != 200:
                    logger.info("[BUS-165] 2ГИС %s вернул HTTP %s", url, resp.status)
                    continue
                html = await _read_limited_text(resp, BUS_MAX_RESPONSE_BYTES)
                state = _extract_2gis_initial_state(html)
                if state:
                    wd, we = _extract_schedule_from_2gis_state(state, offset_min=offset_min)
                    if len(wd) >= 4:
                        logger.info("[BUS-165] Получено из 2ГИС SSR (<=250KB): будни=%d, вых=%d", len(wd), len(we))
                        return wd, we, "2gis"
                # Лёгкий regex-фоллбэк по фрагменту вокруг "165" в первых 250 КБ
                idx = html.find('"165"')
                if idx != -1:
                    frag = html[max(0, idx - 300):min(len(html), idx + 4500)]
                    wd_re = _normalize_hhmm_list(
                        [f"{int(a):02d}:{b}" for a, b in BUS_HHMM_RE.findall(frag)],
                        offset_min=offset_min,
                    )
                    if len(wd_re) >= 4:
                        return wd_re, wd_re, "2gis"
        except Exception as exc:
            logger.warning("[BUS-165] Ошибка запроса 2ГИС (%s): %s", url, exc)
    return [], [], ""


async def _fetch_bus_from_portals(session: aiohttp.ClientSession) -> tuple[list[str], list[str], str]:
    """Источник 2: открытые транспортные порталы Уфы (<=250 КБ, regex без BS4)."""
    headers = {
        **DEFAULT_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    portal_urls = [
        ("bustime", "https://bustime.ru/ufa/bus-165/"),
        ("bustime", "https://ru.busti.me/ufa/bus-165/"),
    ]
    for src_code, url in portal_urls:
        try:
            async with session.get(
                url, headers=headers, proxy=TRANSPORT_PROXY, allow_redirects=True
            ) as resp:
                if resp.status != 200:
                    logger.info("[BUS-165] Портал %s вернул HTTP %s", url, resp.status)
                    continue
                html = await _read_limited_text(resp, BUS_MAX_RESPONSE_BYTES)
                wd, we = _parse_portal_schedule_html(html, offset_min=BUS_STOP_OFFSET_MIN)
                if len(wd) >= 4:
                    logger.info(
                        "[BUS-165] Получено с %s (%s): будни=%d, вых=%d",
                        src_code, url, len(wd), len(we),
                    )
                    return wd, we, src_code
        except Exception as exc:
            logger.warning("[BUS-165] Ошибка портала %s: %s", url, exc)
    return [], [], ""


def _bus_source_label(source: str) -> str:
    return {
        "2gis": "2ГИС (авто)",
        "bustime": "Bustime (авто)",
        "ufatransport": "UfaTransport (авто)",
        "client_sync": "Синхронизация с телефона",
        "2gis_extension": "Расширение 2ГИС",
        "manual_edit": "Ручной график",
        "default_real": "Базовый график (2ГИС/Bustime)",
    }.get(source, "Базовый график")


def load_alga_balance() -> dict[str, Any]:
    data = load_json(ALGA_BALANCE_FILE, {})
    if not isinstance(data, dict):
        data = {}
    return {
        "balance": str(data.get("balance") or "").strip(),
        "updated_at": str(data.get("updated_at") or "").strip(),
        "updated_date": str(data.get("updated_date") or "").strip(),
        "updated_ts": float(data.get("updated_ts") or 0),
    }


DEFAULT_BUS_165_WEEKDAYS: list[str] = [
    "07:03",
    "07:13", "07:28", "07:43", "07:58",
    "08:13", "08:28", "08:43", "08:58",
    "09:13", "09:28", "09:43", "09:58",
    "10:13", "10:28", "10:43", "10:58",
    "11:13", "11:28", "11:43", "11:58",
    "12:13", "12:28", "12:43", "12:58",
    "13:13", "13:28", "13:43", "13:58",
    "14:13", "14:28", "14:43", "14:58",
    "15:13", "15:28", "15:43", "15:58",
    "16:13", "16:28", "16:43", "16:58",
    "17:13", "17:28", "17:43", "17:58",
    "18:13", "18:28", "18:43", "18:58",
    "19:18", "19:48", "20:18", "20:48",
    "21:23",
]
DEFAULT_BUS_165_WEEKENDS: list[str] = list(DEFAULT_BUS_165_WEEKDAYS)


def _merge_bus_schedule(base_times: list[str], incoming_times: list[str]) -> list[str]:
    """Умное слияние: заменяет отрезок [min(incoming)..max(incoming)] в базовом графике точными рейсами из 2ГИС."""
    inc_mins = sorted({m for t in incoming_times if (m := _hhmm_to_min(t)) is not None})
    if not inc_mins:
        return list(base_times)
    if len(inc_mins) >= 24:
        return [f"{m // 60:02d}:{m % 60:02d}" for m in inc_mins]
    t_min, t_max = inc_mins[0], inc_mins[-1]
    base_mins = sorted({m for t in base_times if (m := _hhmm_to_min(t)) is not None})
    kept = [m for m in base_mins if m < t_min or m > t_max]
    merged = sorted(set(kept) | set(inc_mins))
    return [f"{m // 60:02d}:{m % 60:02d}" for m in merged]


def _hhmm_to_min(hhmm: str) -> int | None:
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(hhmm or "").strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _is_valid_bus_schedule(times: list[str] | Any) -> bool:
    """Проверяет, что расписание полное: >= 18 рейсов и нет дыр > 150 мин днём (07:00-21:00)."""
    if not isinstance(times, list) or len(times) < 18:
        return False
    mins = sorted({m for t in times if (m := _hhmm_to_min(t)) is not None})
    if len(mins) < 18:
        return False
    day_mins = [m for m in mins if 420 <= m <= 1260]
    if len(day_mins) < 14:
        return False
    if day_mins[0] > 600 or day_mins[-1] < 1110:
        return False
    for i in range(1, len(day_mins)):
        if day_mins[i] - day_mins[i - 1] > 150:
            return False
    return True


def _default_bus_state(error: str | None = None) -> dict[str, Any]:
    return {
        "weekdays": list(DEFAULT_BUS_165_WEEKDAYS),
        "weekends": list(DEFAULT_BUS_165_WEEKENDS),
        "source": "default_real",
        "source_label": "Базовый график (Детская библ.)",
        "updated_ts": 0,
        "updated_at": "",
        "updated_date": "",
        "stop_name": "Детская библиотека",
        "stop_address": "ул. Первомайская, Уфа",
        "station_id": BUS_165_STATION_ID,
        "station_url": BUS_165_2GIS_STOP_URL,
        "needs_client_sync": False,
        "error": error,
    }


def _cleanup_broken_bus_files() -> None:
    """Удаляет битый bus_165_custom.json и сбрасывает битый bus_165 в cache.json при старте."""
    if BUS_CUSTOM_FILE.exists():
        data = load_json(BUS_CUSTOM_FILE, {})
        src = str(data.get("source") or "") if isinstance(data, dict) else ""
        wd = data.get("weekdays") if isinstance(data, dict) else []
        if src != "manual_edit" and not _is_valid_bus_schedule(wd):
            logger.warning(
                "[BUS-165] Обнаружен битый %s (рейсов=%d, source=%s) — удаляю и перехожу на базовый график",
                BUS_CUSTOM_FILE.name,
                len(wd) if isinstance(wd, list) else 0,
                src,
            )
            try:
                BUS_CUSTOM_FILE.unlink(missing_ok=True)
            except Exception as exc:
                logger.warning("[BUS-165] Не удалось удалить %s: %s", BUS_CUSTOM_FILE.name, exc)

    if CACHE_FILE.exists():
        cache = load_json(CACHE_FILE, {})
        if isinstance(cache, dict) and isinstance(cache.get("bus_165"), dict):
            b = cache["bus_165"]
            if b.get("source") != "manual_edit" and not _is_valid_bus_schedule(b.get("weekdays")):
                logger.warning("[BUS-165] Сброс битого расписания bus_165 в cache.json")
                cache["bus_165"] = _default_bus_state()
                save_json(CACHE_FILE, cache)


def load_custom_bus_165() -> dict[str, Any] | None:
    """Читает пользовательское расписание из bus_165_custom.json (удаляя битое автоматическое)."""
    data = load_json(BUS_CUSTOM_FILE, {})
    if not isinstance(data, dict) or not data.get("weekdays"):
        return None
    src = str(data.get("source") or "")
    if src != "manual_edit" and not _is_valid_bus_schedule(data.get("weekdays")):
        logger.warning("[BUS-165] Битый %s (рейсов=%d) удалён", BUS_CUSTOM_FILE.name, len(data.get("weekdays") or []))
        try:
            BUS_CUSTOM_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        return None
    data["station_id"] = BUS_165_STATION_ID
    data["station_url"] = BUS_165_2GIS_STOP_URL
    data.setdefault("stop_name", "Детская библиотека")
    data.setdefault("stop_address", "ул. Первомайская, Уфа")
    data["needs_client_sync"] = False
    return data


async def fetch_bus_165_live() -> dict[str, Any]:
    """Каскадная загрузка расписания №165 (Детская библиотека -> Дорогино): 2ГИС -> порталы Уфы."""
    dt = now_ufa()
    async with make_http_session(TRANSPORT_TIMEOUT) as session:
        wd, we, src = await _fetch_bus_from_2gis(session)
        if not _is_valid_bus_schedule(wd):
            wd, we, src = await _fetch_bus_from_portals(session)

    if not _is_valid_bus_schedule(wd):
        raise RuntimeError("В 2ГИС/порталах нет полного дневного графика №165")

    return {
        "weekdays": wd,
        "weekends": we if _is_valid_bus_schedule(we) else wd,
        "source": src,
        "source_label": _bus_source_label(src),
        "updated_ts": dt.timestamp(),
        "updated_at": dt.strftime("%H:%M"),
        "updated_date": dt.strftime("%d.%m.%Y"),
        "stop_name": "Детская библиотека",
        "stop_address": "ул. Первомайская, Уфа",
        "station_id": BUS_165_STATION_ID,
        "station_url": BUS_165_2GIS_STOP_URL,
        "needs_client_sync": False,
        "error": None,
    }


async def refresh_bus_165(cache: dict[str, Any], force: bool = False) -> dict[str, Any]:
    """Приоритет: 1) валидный bus_165_custom.json; 2) валидный кэш 24ч; 3) парсер; 4) базовый график."""
    async with BUS_LOCK:
        custom = load_custom_bus_165()
        if custom is not None:
            cache["bus_165"] = custom
            return custom

        dt = now_ufa()
        existing = cache.get("bus_165")
        if isinstance(existing, dict):
            existing.setdefault("station_id", BUS_165_STATION_ID)
            existing.setdefault("station_url", BUS_165_2GIS_STOP_URL)
            existing.setdefault("stop_name", "Детская библиотека")
            existing.setdefault("stop_address", "ул. Первомайская, Уфа")
        else:
            existing = None

        has_valid = bool(
            existing
            and (
                existing.get("source") == "manual_edit"
                or _is_valid_bus_schedule(existing.get("weekdays"))
            )
        )
        age = dt.timestamp() - float(existing.get("updated_ts") or 0) if existing else BUS_CACHE_TTL + 1

        if has_valid and existing is not None and existing.get("source") != "default_real":
            if (not force and age < BUS_CACHE_TTL) or (force and age < 300):
                existing["needs_client_sync"] = False
                return existing

        try:
            fresh = await fetch_bus_165_live()
            cache["bus_165"] = fresh
            return fresh
        except Exception as exc:
            logger.warning("[BUS-165] Серверное обновление не удалось: %s", exc)
            if has_valid and existing is not None:
                existing["error"] = None
                existing["needs_client_sync"] = False
                cache["bus_165"] = existing
                return existing
            fallback = _default_bus_state()
            cache["bus_165"] = fallback
            return fallback


# ==============================================================================
# ОБНОВЛЕНИЕ И КЭШИРОВАНИЕ ДАННЫХ
# ==============================================================================


def _sanitize_cached_schedule(eljur_data: dict[str, Any]) -> dict[str, Any]:
    """Очищает названия предметов и исправляет время (start==end -> +45 мин) даже в старом cache.json."""
    sched = eljur_data.get("schedule")
    if isinstance(sched, dict):
        for lessons in sched.values():
            if isinstance(lessons, list):
                for les in lessons:
                    if isinstance(les, dict):
                        if "subject" in les:
                            les["subject"] = clean_subject_name(les["subject"])
                        if "start" in les:
                            s, e = normalize_lesson_times(
                                les.get("start", ""), les.get("end", "")
                            )
                            les["start"] = s
                            les["end"] = e
    return eljur_data


async def refresh_all_data(force: bool = False, skip_bus: bool = False) -> dict[str, Any]:
    async with REFRESH_LOCK:
        cache = load_json(CACHE_FILE, {})
        dt = now_ufa()
        alga_data = load_alga_balance()

        if skip_bus:
            cached_bus = cache.get("bus_165")
            if not isinstance(cached_bus, dict) or (cached_bus.get("source") != "manual_edit" and not _is_valid_bus_schedule(cached_bus.get("weekdays"))):
                cached_bus = None
            bus_165 = load_custom_bus_165() or cached_bus or _default_bus_state()
        else:
            bus_165 = await refresh_bus_165(cache, force=force)

        if not force and cache.get("updated_ts"):
            if (dt.timestamp() - float(cache["updated_ts"])) < 180:
                save_json(CACHE_FILE, cache)
                eljur_cached_data = _sanitize_cached_schedule(
                    cache.get("eljur") or {"schedule": {}, "grades": []}
                )
                return {
                    "eljur": eljur_cached_data,
                    "bus_165": bus_165,
                    "alga": alga_data,
                    "eljur_cached": bool(cache.get("eljur_error")),
                    "eljur_error": cache.get("eljur_error"),
                    "updated_at": cache.get("updated_at", dt.strftime("%H:%M:%S")),
                    "updated_date": cache.get("updated_date", dt.strftime("%d.%m.%Y")),
                }

        eljur_cached = False
        eljur_error = None
        try:
            eljur_data = await fetch_eljur_data()
            cache["eljur"] = eljur_data
        except Exception as exc:
            logger.warning("Сбой ЭлЖур: %s", exc)
            eljur_error = str(exc)
            eljur_data = _sanitize_cached_schedule(
                cache.get("eljur") or {"schedule": {}, "grades": []}
            )
            if cache.get("eljur"):
                eljur_cached = True

        updated_at = dt.strftime("%H:%M:%S")
        updated_date = dt.strftime("%d.%m.%Y")
        cache["updated_ts"] = dt.timestamp()
        cache["updated_at"] = updated_at
        cache["updated_date"] = updated_date
        cache["eljur_error"] = eljur_error
        save_json(CACHE_FILE, cache)

        return {
            "eljur": eljur_data,
            "bus_165": bus_165,
            "alga": alga_data,
            "eljur_cached": eljur_cached,
            "eljur_error": eljur_error,
            "updated_at": updated_at,
            "updated_date": updated_date,
        }


async def background_updater() -> None:
    """Ступенчатый старт (6с -> ЭлЖур, 15с -> Автобус №165), чтобы не перегружать CPU при запуске."""
    try:
        await asyncio.sleep(6)
        await refresh_all_data(force=True, skip_bus=True)

        await asyncio.sleep(9)
        cache = load_json(CACHE_FILE, {})
        await refresh_bus_165(cache, force=False)
        save_json(CACHE_FILE, cache)
    except asyncio.CancelledError:
        return
    except Exception as exc:
        logger.error("Ошибка стартового фонового обновления: %s", exc)

    while True:
        await asyncio.sleep(600)
        try:
            await refresh_all_data(force=True, skip_bus=False)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Ошибка фонового обновления: %s", exc)


# ==============================================================================
# HTML / PWA ИНТЕРФЕЙС (v16 — COZY WINTER OCEAN + FLUFFY SNOW + SMART MERGE)
# ==============================================================================

INDEX_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover" />
  <meta name="color-scheme" content="dark only" />
  <meta name="supported-color-schemes" content="dark" />
  <meta name="theme-color" content="#040D14" />
  <meta name="mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <title>Уфа 165 • Cozy Winter Ocean</title>
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" type="image/svg+xml" href="/icon.svg" />
  <link rel="apple-touch-icon" href="/icon.svg" />
  <style>
    :root {
      color-scheme: dark only;
      --bg: #040D14;
      --card: #091924;
      --card-elevated: #0E2333;
      --border: rgba(0, 212, 255, 0.25);
      --border-soft: rgba(0, 212, 255, 0.14);
      --accent: #00D4FF;
      --accent-mid: #38BDF8;
      --accent-dark: #004E7C;
      --accent-soft: rgba(0, 212, 255, 0.14);
      --text: #EEF9FF;
      --text-soft: #B8D9EA;
      --muted: #6C93AA;
      --green-soft: rgba(34, 197, 94, 0.16);
      --blue-soft: rgba(56, 189, 248, 0.18);
      --amber: #FBBF24;
      --amber-soft: rgba(251, 191, 36, 0.16);
      --danger: #FB7185;
      --danger-soft: rgba(251, 113, 133, 0.16);
      --nav-height: 74px;
    }

    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }

    html, body {
      color-scheme: dark only;
      forced-color-adjust: none;
      margin: 0;
      padding: 0;
      background-color: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", Roboto, Inter, sans-serif;
      line-height: 1.4;
      min-height: 100%;
      overflow-x: hidden;
      -webkit-font-smoothing: antialiased;
    }

    body {
      background-image:
        radial-gradient(circle at 14% 0%, rgba(0, 212, 255, 0.13) 0%, transparent 42%),
        radial-gradient(circle at 82% 5%, rgba(255, 196, 92, 0.09) 0%, transparent 36%),
        radial-gradient(circle at 88% 22%, rgba(0, 78, 124, 0.26) 0%, transparent 46%),
        radial-gradient(circle at 20% 82%, rgba(255, 196, 92, 0.05) 0%, transparent 38%),
        linear-gradient(180deg, #040D14 0%, #051420 55%, #030A10 100%);
    }

    /* Полупрозрачный океанический водяной знак с хищником (без тяжёлых фильтров) */
    .ocean-watermark {
      position: fixed;
      right: -24px;
      bottom: 76px;
      width: 340px;
      height: 200px;
      opacity: 0.06;
      pointer-events: none;
      z-index: 0;
      forced-color-adjust: none;
    }

    /* УЮТНЫЙ ЧИСТЫЙ СНЕГОПАД (26 GPU-снежинок, z-index 40, contain, без инверсии цветов) */
    .snowfall {
      position: fixed;
      inset: 0;
      pointer-events: none;
      overflow: hidden;
      z-index: 40;
      contain: layout style paint;
      forced-color-adjust: none;
    }
    .snowfall .sf-dust {
      position: absolute;
      top: -12px;
      left: var(--x, 50%);
      width: var(--s, 5px);
      height: var(--s, 5px);
      border-radius: 50%;
      background: #E0F2FE;
      box-shadow: 0 0 5px rgba(224, 242, 254, 0.85);
      opacity: var(--o, 0.65);
      animation: snowFall var(--d, 12s) linear var(--dl, 0s) infinite !important;
      will-change: transform;
    }
    .snowfall .sf-dot {
      position: absolute;
      top: -14px;
      left: var(--x, 50%);
      width: var(--s, 7px);
      height: var(--s, 7px);
      border-radius: 50%;
      background: radial-gradient(circle at 35% 35%, #FFFFFF 0%, #E0F2FE 70%, rgba(224, 242, 254, 0) 100%);
      box-shadow: 0 0 8px rgba(255, 255, 255, 0.9);
      opacity: var(--o, 0.85);
      animation: snowFall var(--d, 10s) linear var(--dl, 0s) infinite !important;
      will-change: transform;
    }
    .snowfall .sf-flake {
      position: absolute;
      top: -18px;
      left: var(--x, 50%);
      font-size: var(--s, 12px);
      line-height: 1;
      color: #FFFFFF;
      text-shadow: 0 0 7px rgba(186, 230, 253, 0.95);
      opacity: var(--o, 0.88);
      animation: snowFallSpin var(--d, 11s) linear var(--dl, 0s) infinite !important;
      will-change: transform;
      user-select: none;
    }
    @keyframes snowFall {
      0% { transform: translate3d(0, -14px, 0); }
      50% { transform: translate3d(var(--sway, 16px), 52vh, 0); }
      100% { transform: translate3d(calc(var(--sway, 16px) * -0.45), 105vh, 0); }
    }
    @keyframes snowFallSpin {
      0% { transform: translate3d(0, -18px, 0) rotate(0deg); }
      50% { transform: translate3d(var(--sway, 18px), 52vh, 0) rotate(180deg); }
      100% { transform: translate3d(calc(var(--sway, 18px) * -0.45), 105vh, 0) rotate(360deg); }
    }

    /* МНОГОСЛОЙНЫЕ МЯГКИЕ ПУШИСТЫЕ СУГРОБЫ НА КРИВЫХ БЕЗЬЕ (без острых треугольников!) + МОРОЗНЫЕ УЗОРЫ */
    :root {
      --snow-cap-card: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 24' preserveAspectRatio='none'%3E%3Cdefs%3E%3ClinearGradient id='csg' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0%25' stop-color='%23FFFFFF'/%3E%3Cstop offset='68%25' stop-color='%23F0F9FF'/%3E%3Cstop offset='100%25' stop-color='%23E0F2FE'/%3E%3C/linearGradient%3E%3C/defs%3E%3Cpath d='M0 0 H240 V12 C232 18 220 17 210 12 C198 19 182 18 168 11 C154 18 136 18 122 11 C106 18 90 17 76 11 C62 18 44 19 30 12 C18 17 8 18 0 12 Z' fill='%23BAE6FD' fill-opacity='0.92'/%3E%3Cpath d='M0 0 H240 V9 C232 14 221 13 210 9 C198 15 182 14 168 8 C154 14 136 14 122 8 C106 14 90 13 76 8 C62 14 44 15 30 9 C18 13 8 14 0 9 Z' fill='url(%23csg)'/%3E%3Ccircle cx='24' cy='4' r='1.3' fill='%23FFFFFF'/%3E%3Ccircle cx='72' cy='3.5' r='1.1' fill='%23FFFFFF'/%3E%3Ccircle cx='126' cy='4.2' r='1.4' fill='%23FFFFFF'/%3E%3Ccircle cx='178' cy='3.4' r='1.2' fill='%23FFFFFF'/%3E%3Ccircle cx='216' cy='4' r='1.2' fill='%23FFFFFF'/%3E%3C/svg%3E");
      --snow-cap-btn: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 140 20' preserveAspectRatio='none'%3E%3Cdefs%3E%3ClinearGradient id='bsg' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0%25' stop-color='%23FFFFFF'/%3E%3Cstop offset='65%25' stop-color='%23F0F9FF'/%3E%3Cstop offset='100%25' stop-color='%23E0F2FE'/%3E%3C/linearGradient%3E%3C/defs%3E%3Cpath d='M2 12 C0 8 4 3 14 4 C24 1 38 1 48 4 C60 1 78 1 90 4 C102 1 116 1 126 4 C136 3 140 8 138 12 C136 17 128 18 122 14 C112 18 98 17 88 13 C76 18 62 18 50 13 C38 18 24 18 16 14 C10 18 4 17 2 12 Z' fill='%23BAE6FD' fill-opacity='0.94'/%3E%3Cpath d='M3 10 C2 6 6 2 15 3 C25 0.5 38 0.5 48 3.5 C60 0.5 78 0.5 90 3.5 C102 0.5 115 0.5 125 3 C134 2 138 6 137 10 C135 14 128 14.5 122 11 C112 15 98 14 88 10.5 C76 15 62 15 50 10.5 C38 15 24 15 16 11 C10 14.5 5 14 3 10 Z' fill='url(%23bsg)'/%3E%3Ccircle cx='18' cy='4.8' r='1.2' fill='%23FFFFFF'/%3E%3Ccircle cx='46' cy='4.2' r='1' fill='%23FFFFFF'/%3E%3Ccircle cx='72' cy='3.6' r='1.3' fill='%23FFFFFF'/%3E%3Ccircle cx='100' cy='4.4' r='1.1' fill='%23FFFFFF'/%3E%3Ccircle cx='122' cy='4.8' r='1.2' fill='%23FFFFFF'/%3E%3C/svg%3E");
      --frost-corner: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64' fill='none'%3E%3Cpath d='M62 2 C46 6 34 16 26 30 M62 2 C54 16 48 28 48 44 M54 10 L44 8 M46 18 L36 16 M38 24 L36 34 M56 22 L62 28' stroke='%23BAE6FD' stroke-opacity='0.28' stroke-width='1.2' stroke-linecap='round'/%3E%3Ccircle cx='50' cy='14' r='1.4' fill='%23E0F2FE' fill-opacity='0.45'/%3E%3Ccircle cx='38' cy='22' r='1.2' fill='%23E0F2FE' fill-opacity='0.35'/%3E%3C/svg%3E");
    }

    /* КРУГЛЫЙ ВРАЩАЮЩИЙСЯ МЯТНО-КЛУБНИЧНЫЙ ЛЕДЕНЕЦ (.candy-loader) */
    .candy-loader {
      position: relative;
      display: inline-block;
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background:
        radial-gradient(circle at 35% 30%, rgba(255, 255, 255, 0.88) 0%, rgba(255, 255, 255, 0.15) 36%, rgba(255, 255, 255, 0) 58%),
        repeating-conic-gradient(
          from 0deg,
          #FF1736 0deg 30deg,
          #FFFFFF 30deg 60deg
        );
      border: 1.5px solid rgba(255, 255, 255, 0.92);
      box-shadow: inset 0 2px 4px rgba(255, 255, 255, 0.8), 0 0 10px rgba(255, 23, 54, 0.6);
      animation: candySpin 1.2s linear infinite !important;
      flex-shrink: 0;
      vertical-align: middle;
      will-change: transform;
    }
    .candy-loader.sm { width: 16px; height: 16px; }
    .candy-loader.lg { width: 42px; height: 42px; border-width: 2px; box-shadow: inset 0 3px 6px rgba(255, 255, 255, 0.85), 0 0 16px rgba(255, 23, 54, 0.65); }
    @keyframes candySpin {
      0% { transform: rotate(0deg); }
      100% { transform: rotate(360deg); }
    }
    .init-loader-box {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      padding: 24px 12px;
      color: var(--text-soft);
      font-size: 13px;
      font-weight: 700;
    }

    .app-shell {
      position: relative;
      z-index: 2;
      max-width: 520px;
      margin: 0 auto;
      padding: calc(12px + env(safe-area-inset-top, 0px)) 14px calc(var(--nav-height) + 26px + env(safe-area-inset-bottom, 0px));
    }

    /* COZY WINTER OCEAN PANORAMA TOPBAR */
    .topbar {
      position: relative;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 14px;
      padding: 20px 14px 13px;
      border-radius: 10px 22px 10px 22px;
      border: 1px solid rgba(186, 230, 253, 0.34);
      background: linear-gradient(180deg, #051624 0%, #072236 52%, #04131F 100%);
      overflow: hidden;
      box-shadow: 0 10px 26px -16px rgba(0, 212, 255, 0.36), inset 0 1px 16px rgba(255, 209, 102, 0.08);
      forced-color-adjust: none;
    }

    .ny-garland {
      position: absolute;
      top: 0;
      left: 0;
      width: 100%;
      height: 22px;
      pointer-events: none;
      z-index: 3;
    }
    .ny-bulb {
      animation: bulbTwinkle 2.6s ease-in-out infinite;
    }
    .ny-bulb.b2 { animation-delay: 0.65s; }
    .ny-bulb.b3 { animation-delay: 1.3s; }
    .ny-bulb.b4 { animation-delay: 1.95s; }
    @keyframes bulbTwinkle {
      0%, 100% { opacity: 0.58; }
      50% { opacity: 1; }
    }

    .topbar-actions {
      position: relative;
      z-index: 2;
      display: flex;
      align-items: center;
      gap: 7px;
      flex-shrink: 0;
    }

    .ocean-panorama {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 0;
    }

    .brand-row {
      position: relative;
      z-index: 2;
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .apex-emblem {
      width: 42px;
      height: 42px;
      border-radius: 8px 15px 8px 15px;
      background: linear-gradient(145deg, rgba(0, 212, 255, 0.22), #061824);
      border: 1px solid rgba(0, 212, 255, 0.38);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }

    .brand-date {
      font-size: 18px;
      font-weight: 900;
      letter-spacing: -0.4px;
      color: #FFFFFF;
      text-shadow: 0 1px 4px rgba(2, 8, 19, 0.95);
      font-variant-numeric: tabular-nums;
      text-transform: uppercase;
    }

    .status-line {
      margin-top: 3px;
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 11.5px;
      color: var(--text-soft);
      font-weight: 600;
    }

    /* Пульсирующие биолюминесцентные кольца сонара */
    .sonar-wrap {
      position: relative;
      width: 10px;
      height: 10px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }
    .pulse-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--accent);
      position: relative;
      z-index: 2;
    }
    .sonar-ring {
      position: absolute;
      inset: 0;
      border-radius: 50%;
      border: 1.5px solid var(--accent);
      opacity: 0;
      animation: sonarPing 2.2s cubic-bezier(0, 0, 0.2, 1) infinite;
      will-change: transform, opacity;
    }
    .sonar-ring.r2 { animation-delay: 1.1s; }
    .sonar-wrap.cached .pulse-dot { background: var(--amber); }
    .sonar-wrap.cached .sonar-ring { border-color: var(--amber); }
    .sonar-wrap.offline .pulse-dot { background: #64748b; }
    .sonar-wrap.offline .sonar-ring { display: none; }

    @keyframes sonarPing {
      0% { transform: scale(0.8); opacity: 0.85; }
      100% { transform: scale(2.8); opacity: 0; }
    }

    .icon-btn {
      position: relative;
      z-index: 2;
      width: 42px;
      height: 42px;
      border-radius: 8px 15px 8px 15px;
      border: 1px solid rgba(0, 212, 255, 0.35);
      background: linear-gradient(145deg, rgba(0, 212, 255, 0.16), #071926);
      color: #fff;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      transition: transform 0.12s ease;
      flex-shrink: 0;
    }
    .icon-btn:active { transform: scale(0.92); }
    .icon-btn .candy-loader { display: none; }
    .icon-btn.loading svg { display: none; }
    .icon-btn.loading .candy-loader { display: inline-block; }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* CARDS — 60 FPS, эффект заиндевевшего стекла, объёмные сугробы и морозные узоры в углах */
    .card {
      position: relative;
      background: linear-gradient(160deg, #0C2131 0%, var(--card) 58%, #06131D 100%);
      border: 1px solid rgba(186, 230, 253, 0.3);
      border-radius: 8px 22px 8px 22px;
      padding: 18px 16px 16px;
      margin-bottom: 14px;
      box-shadow: 0 10px 24px -16px rgba(0, 0, 0, 0.9), inset 0 0 20px rgba(56, 189, 248, 0.11), inset 0 1px 0 rgba(255, 224, 150, 0.12);
      overflow: hidden;
      contain: layout style paint;
      forced-color-adjust: none;
    }

    .card::before {
      content: "";
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      height: 17px;
      background: var(--snow-cap-card) no-repeat center top / 100% 17px;
      filter: drop-shadow(0 3px 4px rgba(2, 12, 24, 0.5));
      pointer-events: none;
      z-index: 4;
    }

    .card::after {
      content: "";
      position: absolute;
      top: 4px;
      right: 4px;
      width: 58px;
      height: 58px;
      background: var(--frost-corner) no-repeat right top / 58px 58px;
      pointer-events: none;
      z-index: 1;
    }

    .speed-lines {
      position: absolute;
      top: 0;
      right: 0;
      width: 150px;
      height: 62px;
      pointer-events: none;
      opacity: 0.42;
      overflow: hidden;
    }

    /* Три биолюминесцентные «жаберные» насечки в углу карточки Алга */
    .alga-gills {
      position: absolute;
      top: 11px;
      right: 13px;
      display: flex;
      gap: 4px;
      pointer-events: none;
    }
    .alga-gills span {
      display: block;
      width: 3px;
      height: 18px;
      background: linear-gradient(180deg, var(--accent), var(--accent-dark));
      transform: skewX(-24deg);
      border-radius: 2px;
    }

    .card-head {
      position: relative;
      z-index: 2;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 12px;
    }

    .card-label {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      font-size: 11.5px;
      font-weight: 800;
      letter-spacing: 0.85px;
      text-transform: uppercase;
      color: var(--text-soft);
    }
    .card-label svg { color: var(--accent); flex-shrink: 0; }

    .chip {
      font-size: 11px;
      font-weight: 800;
      padding: 4px 10px;
      border-radius: 4px 10px 4px 10px;
      background: rgba(0, 212, 255, 0.06);
      border: 1px solid rgba(0, 212, 255, 0.16);
      color: var(--text-soft);
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }
    .chip.crimson {
      background: var(--accent-soft);
      border-color: rgba(0, 212, 255, 0.4);
      color: #7CE8FF;
    }

    /* НАСТОЯЩАЯ КАРАМЕЛЬНАЯ ТРОСТЬ (CANDY CANE): 12px, #FF1736/#FFFFFF, движение вправо 1.3s / 0.7s */
    .turbo-bar-outer {
      position: relative;
      padding-top: 2px;
    }

    .turbo-track {
      position: relative;
      height: 12px;
      border-radius: 999px;
      background: rgba(5, 18, 30, 0.92);
      border: 1px solid rgba(186, 230, 253, 0.35);
      overflow: hidden;
    }

    .turbo-fill,
    .progress-fill,
    .bus-progress-fill,
    .lesson-progress-fill {
      position: relative;
      height: 100%;
      width: 0%;
      border-radius: 999px;
      background-color: #FFFFFF !important;
      background: repeating-linear-gradient(
        -45deg,
        #FF1736 0px,
        #FF1736 10px,
        #FFFFFF 10px,
        #FFFFFF 20px
      ) !important;
      background-size: 28.28px 28.28px !important;
      box-shadow:
        inset 0 2px 3px rgba(255, 255, 255, 0.85),
        inset 0 -1px 2px rgba(200, 16, 46, 0.35),
        0 0 10px rgba(255, 23, 54, 0.55) !important;
      animation: candyRollRight 1.4s linear infinite !important;
      transition: width 0.5s linear;
      overflow: hidden;
      will-change: width, background-position;
      forced-color-adjust: none;
    }

    .turbo-plasma { display: none !important; }

    .turbo-tip {
      position: absolute;
      top: 1px;
      right: 1px;
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: radial-gradient(circle, #FFFFFF 0%, #FFF3B0 55%, rgba(255, 255, 255, 0) 100%);
      box-shadow: 0 0 8px 2px rgba(255, 255, 255, 0.95), 0 0 12px rgba(255, 209, 102, 0.85);
      pointer-events: none;
    }

    .turbo-fill.turbo-fast {
      animation-duration: 0.75s !important;
    }

    @keyframes candyRollRight {
      0% { background-position: 0 0; }
      100% { background-position: 28.28px 0; }
    }

    /* BUS 165 */
    .route-banner {
      font-size: 11px;
      font-weight: 900;
      letter-spacing: 1px;
      color: var(--accent);
      text-transform: uppercase;
      margin-bottom: 8px;
    }

    .bus-hero {
      position: relative;
      z-index: 2;
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 8px;
    }

    .bus-caption { font-size: 11.5px; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; }

    .bus-next-time {
      font-size: 46px;
      font-weight: 900;
      letter-spacing: -1.8px;
      line-height: 0.95;
      color: #fff;
      font-variant-numeric: tabular-nums;
    }

    .bus-countdown-pill {
      display: inline-flex;
      align-items: center;
      padding: 9px 13px;
      border-radius: 6px 14px 6px 14px;
      background: linear-gradient(135deg, rgba(0, 212, 255, 0.22), rgba(0, 78, 124, 0.55));
      border: 1px solid rgba(0, 212, 255, 0.48);
      color: #fff;
      font-size: 15px;
      font-weight: 900;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }

    .bus-countdown-pill.soon {
      background: linear-gradient(135deg, #00D4FF, #006EA6);
      border-color: #9EEFFF;
      color: #03121C;
    }

    .bus-countdown-pill.done {
      background: rgba(255, 255, 255, 0.05);
      border-color: rgba(255, 255, 255, 0.12);
      color: var(--muted);
    }

    .progress-wrap { margin-bottom: 12px; }
    .progress-meta {
      display: flex;
      justify-content: space-between;
      font-size: 11px;
      color: var(--muted);
      margin-top: 6px;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }

    .bus-upcoming-row {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      margin-bottom: 12px;
    }

    .bus-mini-chip {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 6px 12px 6px 12px;
      padding: 9px 11px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-variant-numeric: tabular-nums;
    }
    .bus-mini-time { font-size: 16px; font-weight: 900; color: #fff; }
    .bus-mini-in { font-size: 11.5px; color: var(--accent-mid); font-weight: 700; }

    .btn-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .btn-row-3 { display: grid; grid-template-columns: 1fr 1.05fr 1.1fr; gap: 7px; }
    .btn-row-3 .btn { padding: 10px 6px 9px; font-size: 12px; white-space: nowrap; }
    .btn {
      position: relative;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 11px 12px 10px;
      border-radius: 6px 13px 6px 13px;
      border: 1px solid var(--border);
      background: var(--card-elevated);
      color: var(--text);
      text-decoration: none;
      font-size: 13px;
      font-weight: 800;
      cursor: pointer;
      transition: transform 0.12s ease;
      overflow: visible;
    }
    .btn::before {
      content: "";
      position: absolute;
      top: -6px;
      left: -2px;
      right: -2px;
      height: 14px;
      background: var(--snow-cap-btn) no-repeat center top / 100% 14px;
      filter: drop-shadow(0 3px 4px rgba(2, 12, 24, 0.5));
      pointer-events: none;
      z-index: 2;
    }
    .btn:hover { background: #122C3F; border-color: rgba(56, 189, 248, 0.45); }
    .btn:active { transform: scale(0.96); background: #0C2333; }
    .btn:disabled { opacity: 0.65; cursor: wait; }
    .btn.primary {
      background: linear-gradient(135deg, #00B8E6 0%, #00588A 100%);
      border-color: rgba(0, 212, 255, 0.65);
      color: #fff;
    }
    .btn.primary:hover { background: linear-gradient(135deg, #1CC8F2 0%, #006EA6 100%); }
    .btn.primary:active { background: linear-gradient(135deg, #009BC4 0%, #004E7C 100%); }

    /* SCHEDULE & WEEK BAR */
    .sched-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 11px;
      flex-wrap: wrap;
    }

    .seg {
      display: inline-flex;
      background: #040D14;
      border: 1px solid var(--border-soft);
      padding: 3px;
      border-radius: 6px 12px 6px 12px;
      gap: 2px;
    }
    .seg button {
      background: transparent;
      border: none;
      color: var(--muted);
      font-size: 11px;
      font-weight: 800;
      padding: 6px 8px;
      border-radius: 4px 8px 4px 8px;
      cursor: pointer;
    }
    .seg button.active {
      position: relative;
      background: linear-gradient(135deg, #00B8E6, #00588A);
      color: #fff;
    }
    .seg button.active::before {
      content: "";
      position: absolute;
      top: -4px;
      left: -1px;
      right: -1px;
      height: 9px;
      background: var(--snow-cap-btn) no-repeat center top / 100% 9px;
      filter: drop-shadow(0 2px 3px rgba(2, 12, 24, 0.45));
      pointer-events: none;
    }

    .week-strip {
      display: none;
      grid-template-columns: repeat(6, 1fr);
      gap: 6px;
      margin-bottom: 11px;
    }
    .week-strip.visible { display: grid; }
    .week-day-btn {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 4px 10px 4px 10px;
      padding: 7px 2px;
      color: var(--text-soft);
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 2px;
      cursor: pointer;
      font-variant-numeric: tabular-nums;
      transition: transform 0.12s ease, border-color 0.15s;
    }
    .week-day-btn:active { transform: scale(0.95); }
    .week-day-btn .wd-name { font-size: 11px; font-weight: 900; text-transform: uppercase; }
    .week-day-btn .wd-date { font-size: 10px; color: var(--muted); font-weight: 700; }
    .week-day-btn.today { border-color: rgba(0, 212, 255, 0.55); }
    .week-day-btn.active {
      background: linear-gradient(135deg, #00B8E6, #00588A);
      border-color: #7CE8FF;
      color: #fff;
    }
    .week-day-btn.active .wd-date { color: rgba(255, 255, 255, 0.85); }

    .day-banner {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 6px;
      margin-bottom: 11px;
    }
    .day-label { font-size: 15.5px; font-weight: 800; color: #fff; }

    /* Плашка перемены / до начала урока */
    .break-banner {
      background: linear-gradient(135deg, rgba(0, 212, 255, 0.13), #0E2333);
      border: 1px solid rgba(0, 212, 255, 0.38);
      border-radius: 6px 14px 6px 14px;
      padding: 11px 12px;
      margin-bottom: 10px;
    }
    .break-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 4px;
    }
    .break-title {
      font-size: 11.5px;
      font-weight: 800;
      color: var(--text-soft);
      text-transform: uppercase;
      letter-spacing: 0.4px;
    }
    .break-timer {
      font-size: 13.5px;
      font-weight: 900;
      color: var(--accent);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }

    .lessons-anim {
      animation: cardFadeUp 0.24s ease;
    }
    @keyframes cardFadeUp {
      from { opacity: 0; transform: translateY(7px); }
      to { opacity: 1; transform: translateY(0); }
    }

    .lesson-card {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 12px 13px;
      border-radius: 6px 14px 6px 14px;
      background: var(--card-elevated);
      border: 1px solid rgba(0, 212, 255, 0.08);
      margin-bottom: 8px;
    }
    .lesson-card:last-child { margin-bottom: 0; }
    .lesson-card.past { opacity: 0.42; }
    .lesson-card.past .lesson-subj {
      text-decoration: line-through;
      text-decoration-color: rgba(0, 212, 255, 0.5);
    }

    /* Тонкое пульсирующее биолюминесцентное свечение рамки у текущего урока */
    .lesson-card.current {
      background: linear-gradient(145deg, rgba(0, 212, 255, 0.16), #0B2030);
      border-color: rgba(0, 212, 255, 0.72);
      box-shadow: 0 0 12px -4px rgba(0, 212, 255, 0.35);
      animation: activeBorderPulse 2.6s ease-in-out infinite;
    }
    @keyframes activeBorderPulse {
      0%, 100% { border-color: rgba(0, 212, 255, 0.38); }
      50% { border-color: rgba(0, 212, 255, 0.92); }
    }

    .lesson-main { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .lesson-info { min-width: 0; flex: 1; }
    .lesson-meta { display: flex; align-items: center; gap: 7px; margin-bottom: 3px; }
    .lesson-num {
      width: 21px;
      height: 21px;
      border-radius: 4px 8px 4px 8px;
      background: rgba(0, 212, 255, 0.1);
      color: var(--muted);
      font-size: 11px;
      font-weight: 900;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      font-variant-numeric: tabular-nums;
    }
    .lesson-card.current .lesson-num { background: var(--accent); color: #03121C; }
    .lesson-time { font-size: 12px; font-weight: 800; color: var(--muted); font-variant-numeric: tabular-nums; }
    .lesson-card.current .lesson-time { color: #7CE8FF; }
    .lesson-live-badge {
      font-size: 11px;
      font-weight: 900;
      color: #fff;
      background: linear-gradient(135deg, #00B8E6, #00588A);
      padding: 2px 8px;
      border-radius: 4px 8px 4px 8px;
      margin-left: auto;
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }
    .lesson-subj { font-size: 14.5px; font-weight: 800; color: var(--text); word-break: break-word; }
    .lesson-marks { display: flex; flex-wrap: wrap; gap: 5px; justify-content: flex-end; flex-shrink: 0; }

    /* MARK PILLS */
    .mark-pill {
      display: inline-flex; align-items: center; justify-content: center; min-width: 28px; height: 26px;
      padding: 0 8px; border-radius: 4px 8px 4px 8px; font-size: 13px; font-weight: 900;
      font-variant-numeric: tabular-nums; background: rgba(255, 255, 255, 0.08); color: var(--text);
    }
    .mark-5 { background: var(--green-soft); color: #4ade80; border: 1px solid rgba(34, 197, 94, 0.35); }
    .mark-4 { background: var(--blue-soft); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.38); }
    .mark-3 { background: var(--amber-soft); color: #fbbf24; border: 1px solid rgba(251, 191, 36, 0.35); }
    .mark-2 { background: var(--danger-soft); color: var(--danger); border: 1px solid rgba(251, 113, 133, 0.42); }

    /* GRADES VIEW */
    .gpa-hero { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
    .gpa-big { font-size: 48px; font-weight: 900; letter-spacing: -1.8px; line-height: 1; font-variant-numeric: tabular-nums; }
    .gpa-green { color: #4ade80; }
    .gpa-blue { color: #38bdf8; }
    .gpa-amber { color: var(--amber); }
    .gpa-red { color: var(--danger); }
    .gpa-stats { display: flex; gap: 7px; flex-wrap: wrap; justify-content: flex-end; }
    .stat-box {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 6px 12px 6px 12px;
      padding: 8px 10px;
      text-align: center;
      min-width: 56px;
    }
    .stat-val { font-size: 17px; font-weight: 900; font-variant-numeric: tabular-nums; }
    .stat-lbl { font-size: 10px; color: var(--muted); font-weight: 700; text-transform: uppercase; }

    .subject-grade-card {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 6px 14px 6px 14px;
      padding: 13px;
      margin-bottom: 9px;
    }
    .subject-grade-card:last-child { margin-bottom: 0; }
    .sg-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
    .sg-name { font-size: 14.5px; font-weight: 800; color: var(--text); }
    .sg-badges { display: flex; align-items: center; gap: 6px; }
    .sg-avg { font-size: 13px; font-weight: 900; padding: 3px 9px; border-radius: 4px 9px 4px 9px; font-variant-numeric: tabular-nums; white-space: nowrap; }
    .sg-avg.avg-green { background: var(--green-soft); color: #4ade80; }
    .sg-avg.avg-blue { background: var(--blue-soft); color: #38bdf8; }
    .sg-avg.avg-amber { background: var(--amber-soft); color: var(--amber); }
    .sg-avg.avg-red { background: var(--danger-soft); color: var(--danger); }
    .sg-bar { height: 5px; border-radius: 999px; background: rgba(0, 212, 255, 0.08); overflow: hidden; margin-bottom: 9px; }
    .sg-bar-fill { height: 100%; border-radius: 999px; }
    .sg-bar-fill.avg-green { background: linear-gradient(90deg, #16a34a, #4ade80); }
    .sg-bar-fill.avg-blue { background: linear-gradient(90deg, #004E7C, #00D4FF); }
    .sg-bar-fill.avg-amber { background: linear-gradient(90deg, #d97706, #fbbf24); }
    .sg-bar-fill.avg-red { background: linear-gradient(90deg, #be123c, #fb7185); }
    .sg-chips { display: flex; flex-wrap: wrap; gap: 6px; }

    /* BUS GRID & EDITOR */
    .bus-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
    .bus-cell {
      text-align: center; padding: 10px 4px; border-radius: 6px 11px 6px 11px;
      background: var(--card-elevated); border: 1px solid rgba(0, 212, 255, 0.1);
      font-size: 14px; font-weight: 800; font-variant-numeric: tabular-nums; color: var(--text);
    }
    .bus-cell.past { opacity: 0.34; text-decoration: line-through; }
    .bus-cell.next {
      background: linear-gradient(135deg, rgba(0, 212, 255, 0.28), rgba(0, 78, 124, 0.62));
      border-color: var(--accent);
      color: #fff;
    }

    .editor-label {
      display: block;
      font-size: 11.5px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      color: var(--text-soft);
      margin-bottom: 6px;
    }
    .editor-textarea {
      width: 100%;
      min-height: 78px;
      background: #040D14;
      color: #fff;
      border: 1px solid var(--border);
      border-radius: 8px 14px 8px 14px;
      padding: 10px 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 13.5px;
      line-height: 1.45;
      resize: vertical;
      margin-bottom: 12px;
    }
    .editor-textarea:focus { outline: none; border-color: var(--accent); }

    /* TABS & BOTTOM NAV (без тяжёлого блюра для 60 FPS) */
    .view-panel { display: none; }
    .view-panel.active { display: block; animation: cardFadeUp 0.22s ease; }

    .bottom-nav {
      position: fixed; left: 50%; bottom: calc(10px + env(safe-area-inset-bottom, 0px)); transform: translateX(-50%);
      width: calc(100% - 24px); max-width: 496px;
      background: #071520;
      border: 1px solid var(--border);
      border-radius: 10px 22px 10px 22px;
      padding: 6px;
      display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px;
      box-shadow: 0 14px 32px rgba(0, 0, 0, 0.9);
      z-index: 50;
    }
    .nav-item {
      background: transparent; border: none; color: var(--muted);
      border-radius: 6px 15px 6px 15px; padding: 8px 6px;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      gap: 4px; font-size: 11px; font-weight: 800; cursor: pointer;
    }
    .nav-item:active { transform: scale(0.95); }
    .nav-item.active {
      position: relative;
      background: linear-gradient(135deg, rgba(0, 212, 255, 0.24), rgba(0, 78, 124, 0.52));
      color: #fff;
      box-shadow: inset 0 0 0 1px rgba(0, 212, 255, 0.42);
    }
    .nav-item.active::before {
      content: "";
      position: absolute;
      top: -4px;
      left: 4px;
      right: 4px;
      height: 10px;
      background: var(--snow-cap-btn) no-repeat center top / 100% 10px;
      filter: drop-shadow(0 2px 3px rgba(2, 12, 24, 0.45));
      pointer-events: none;
    }
    .nav-item.active svg { color: var(--accent); }

    /* BOTTOM SHEET (без тяжёлого блюра для 60 FPS) */
    .sheet-backdrop {
      position: fixed; inset: 0; background: rgba(2, 8, 14, 0.85);
      opacity: 0; pointer-events: none; transition: opacity 0.22s ease; display: flex; align-items: flex-end; justify-content: center;
      z-index: 100; padding: 0 8px calc(8px + env(safe-area-inset-bottom, 0px));
    }
    .sheet-backdrop.open { opacity: 1; pointer-events: auto; }
    .sheet {
      width: 100%; max-width: 520px; max-height: 84vh; background: var(--card); border: 1px solid var(--border);
      border-radius: 12px 26px 12px 26px; display: flex; flex-direction: column; overflow: hidden;
      transform: translateY(105%); transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1);
      will-change: transform;
    }
    .sheet-backdrop.open .sheet { transform: translateY(0); }
    .sheet-handle { width: 42px; height: 4px; border-radius: 999px; background: rgba(0, 212, 255, 0.48); margin: 10px auto 4px; flex-shrink: 0; }
    .sheet-head { padding: 8px 18px 14px; border-bottom: 1px solid var(--border-soft); display: flex; justify-content: space-between; align-items: center; font-size: 14.5px; font-weight: 900; text-transform: uppercase; letter-spacing: 0.4px; }
    .sheet-close { width: 32px; height: 32px; border-radius: 50%; border: 1px solid var(--border); background: var(--card-elevated); color: var(--text); font-size: 15px; cursor: pointer; }
    .sheet-body { padding: 16px 18px 20px; overflow-y: auto; }

    .skeleton { height: 58px; border-radius: 6px 14px 6px 14px; background: linear-gradient(90deg, rgba(0,212,255,0.05) 25%, rgba(0,212,255,0.13) 50%, rgba(0,212,255,0.05) 75%); background-size: 200% 100%; animation: shimmer 1.2s infinite; margin-bottom: 8px; }
    @keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }

    .toast {
      position: fixed; top: calc(16px + env(safe-area-inset-top, 0px)); left: 50%; transform: translate(-50%, -140%);
      background: linear-gradient(135deg, #061826 0%, #0E3A53 100%);
      border: 1px solid #38BDF8;
      box-shadow: 0 8px 24px rgba(56, 189, 248, 0.3);
      color: #EEF9FF;
      padding: 10px 18px; border-radius: 10px 14px 10px 14px; font-size: 13px; font-weight: 800;
      z-index: 200; transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1); max-width: calc(100% - 28px);
      will-change: transform;
    }
    .toast.show { transform: translate(-50%, 0); }

    .footer-meta { text-align: center; font-size: 11px; color: var(--muted); margin-top: 8px; font-variant-numeric: tabular-nums; font-weight: 600; }
    .empty-state { text-align: center; padding: 20px 10px; color: var(--muted); font-size: 13.5px; font-weight: 600; }
  </style>
</head>
<body>
  <!-- Уютный чистый снегопад (26 GPU-элементов, 60 FPS, без чёрных точек) -->
  <div class="snowfall" aria-hidden="true">
    <span class="sf-flake" style="--x:4%;--s:13px;--o:0.9;--d:9.6s;--dl:-1.2s;--sway:16px">❄</span>
    <span class="sf-dust" style="--x:8%;--s:5px;--o:0.68;--d:13.6s;--dl:-5.8s;--sway:-10px"></span>
    <span class="sf-dot" style="--x:12%;--s:8px;--o:0.86;--d:9.0s;--dl:-3.1s;--sway:14px"></span>
    <span class="sf-flake" style="--x:16%;--s:11px;--o:0.84;--d:11.8s;--dl:-7.4s;--sway:-16px">❄</span>
    <span class="sf-dot" style="--x:20%;--s:7px;--o:0.84;--d:9.8s;--dl:-6.3s;--sway:-14px"></span>
    <span class="sf-flake" style="--x:24%;--s:14px;--o:0.92;--d:8.8s;--dl:-0.8s;--sway:18px">❄</span>
    <span class="sf-dust" style="--x:28%;--s:5px;--o:0.65;--d:13.0s;--dl:-9.1s;--sway:-11px"></span>
    <span class="sf-dot" style="--x:32%;--s:7px;--o:0.82;--d:10.4s;--dl:-4.0s;--sway:14px"></span>
    <span class="sf-flake" style="--x:36%;--s:10px;--o:0.8;--d:12.2s;--dl:-7.8s;--sway:-15px">❄</span>
    <span class="sf-dot" style="--x:40%;--s:8px;--o:0.85;--d:9.4s;--dl:-5.5s;--sway:-13px"></span>
    <span class="sf-flake" style="--x:44%;--s:12px;--o:0.88;--d:10.2s;--dl:-1.5s;--sway:16px">❄</span>
    <span class="sf-dust" style="--x:48%;--s:6px;--o:0.66;--d:13.4s;--dl:-8.4s;--sway:-12px"></span>
    <span class="sf-dot" style="--x:52%;--s:8px;--o:0.88;--d:8.8s;--dl:-3.7s;--sway:15px"></span>
    <span class="sf-flake" style="--x:56%;--s:13px;--o:0.9;--d:8.6s;--dl:-2.4s;--sway:18px">❄</span>
    <span class="sf-dust" style="--x:60%;--s:5px;--o:0.64;--d:13.2s;--dl:-9.6s;--sway:-12px"></span>
    <span class="sf-dot" style="--x:64%;--s:8px;--o:0.86;--d:9.6s;--dl:-4.3s;--sway:14px"></span>
    <span class="sf-flake" style="--x:68%;--s:10px;--o:0.8;--d:11.8s;--dl:-7.1s;--sway:-15px">❄</span>
    <span class="sf-dot" style="--x:72%;--s:8px;--o:0.88;--d:9.0s;--dl:-6.0s;--sway:-14px"></span>
    <span class="sf-flake" style="--x:76%;--s:13px;--o:0.9;--d:9.4s;--dl:-3.2s;--sway:17px">❄</span>
    <span class="sf-dust" style="--x:80%;--s:6px;--o:0.68;--d:12.8s;--dl:-8.8s;--sway:-10px"></span>
    <span class="sf-dot" style="--x:84%;--s:7px;--o:0.82;--d:10.6s;--dl:-0.5s;--sway:13px"></span>
    <span class="sf-flake" style="--x:88%;--s:12px;--o:0.86;--d:10.0s;--dl:-5.2s;--sway:-16px">❄</span>
    <span class="sf-dot" style="--x:92%;--s:8px;--o:0.86;--d:9.2s;--dl:-7.5s;--sway:-14px"></span>
    <span class="sf-flake" style="--x:95%;--s:11px;--o:0.84;--d:11.4s;--dl:-4.6s;--sway:15px">❄</span>
    <span class="sf-dust" style="--x:15%;--s:5px;--o:0.62;--d:14.2s;--dl:-2.0s;--sway:11px"></span>
    <span class="sf-dust" style="--x:50%;--s:5px;--o:0.62;--d:14.0s;--dl:-0.9s;--sway:10px"></span>
  </div>

  <!-- Полупрозрачный океанический пейзаж, хищник и новогодняя ёлка с подарком в углу -->
  <svg class="ocean-watermark" viewBox="0 0 360 210" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M0 165 Q60 148 120 164 T240 162 T360 166 L360 210 L0 210 Z" fill="#00D4FF" fill-opacity="0.35"/>
    <path d="M0 182 Q75 168 150 182 T300 180 T360 184 L360 210 L0 210 Z" fill="#38BDF8" fill-opacity="0.25"/>
    <path d="M26 116 C74 82, 134 68, 186 74 L214 22 C222 50, 232 68, 248 78 C282 84, 310 94, 336 106 C302 118, 270 120, 236 116 L258 148 C230 134, 210 124, 190 118 C138 120, 88 128, 46 154 L62 122 L26 116 Z" fill="#00D4FF"/>
    <!-- Заснеженная ёлочка и подарок в правом нижнем углу -->
    <polygon points="312,118 292,152 332,152" fill="#22C55E" fill-opacity="0.55"/>
    <polygon points="312,134 286,172 338,172" fill="#16A34A" fill-opacity="0.55"/>
    <polygon points="312,118 303,134 321,134" fill="#FFFFFF" fill-opacity="0.7"/>
    <rect x="266" y="156" width="20" height="16" rx="2" fill="#FF1E38" fill-opacity="0.7"/>
    <rect x="274" y="156" width="4" height="16" fill="#FFD166" fill-opacity="0.85"/>
    <rect x="266" y="162" width="20" height="4" fill="#FFD166" fill-opacity="0.85"/>
  </svg>

  <div class="toast" id="toast">Готово</div>

  <div class="app-shell">
    <!-- PANORAMIC WINTER HEADER: COZY WINTER OCEAN -->
    <header class="topbar">
      <!-- Изогнутая новогодняя гирлянда с 12 светящимися лампочками -->
      <svg class="ny-garland" viewBox="0 0 500 24" preserveAspectRatio="none" fill="none" aria-hidden="true">
        <path d="M0 3 Q50 15 100 6 T200 8 T300 7 T400 8 T500 3" stroke="#1E3F54" stroke-width="1.5"/>
        <g class="ny-bulb"><circle cx="20" cy="8" r="6.5" fill="#FFD166" fill-opacity="0.34"/><circle cx="20" cy="8" r="3.4" fill="#FFD166"/></g>
        <g class="ny-bulb b2"><circle cx="62" cy="10" r="6.5" fill="#FF2A55" fill-opacity="0.34"/><circle cx="62" cy="10" r="3.4" fill="#FF2A55"/></g>
        <g class="ny-bulb b3"><circle cx="104" cy="7" r="6.5" fill="#00F5D4" fill-opacity="0.34"/><circle cx="104" cy="7" r="3.4" fill="#00F5D4"/></g>
        <g class="ny-bulb b4"><circle cx="146" cy="9" r="6.5" fill="#38BDF8" fill-opacity="0.34"/><circle cx="146" cy="9" r="3.4" fill="#38BDF8"/></g>
        <g class="ny-bulb"><circle cx="188" cy="8" r="6.5" fill="#FFD166" fill-opacity="0.34"/><circle cx="188" cy="8" r="3.4" fill="#FFD166"/></g>
        <g class="ny-bulb b2"><circle cx="230" cy="10" r="6.5" fill="#FF2A55" fill-opacity="0.34"/><circle cx="230" cy="10" r="3.4" fill="#FF2A55"/></g>
        <g class="ny-bulb b3"><circle cx="272" cy="8" r="6.5" fill="#00F5D4" fill-opacity="0.34"/><circle cx="272" cy="8" r="3.4" fill="#00F5D4"/></g>
        <g class="ny-bulb b4"><circle cx="314" cy="9" r="6.5" fill="#38BDF8" fill-opacity="0.34"/><circle cx="314" cy="9" r="3.4" fill="#38BDF8"/></g>
        <g class="ny-bulb"><circle cx="356" cy="8" r="6.5" fill="#FFD166" fill-opacity="0.34"/><circle cx="356" cy="8" r="3.4" fill="#FFD166"/></g>
        <g class="ny-bulb b2"><circle cx="398" cy="9" r="6.5" fill="#FF2A55" fill-opacity="0.34"/><circle cx="398" cy="9" r="3.4" fill="#FF2A55"/></g>
        <g class="ny-bulb b3"><circle cx="440" cy="8" r="6.5" fill="#00F5D4" fill-opacity="0.34"/><circle cx="440" cy="8" r="3.4" fill="#00F5D4"/></g>
        <g class="ny-bulb b4"><circle cx="480" cy="6" r="6.5" fill="#38BDF8" fill-opacity="0.34"/><circle cx="480" cy="6" r="3.4" fill="#38BDF8"/></g>
      </svg>

      <svg class="ocean-panorama" viewBox="0 0 500 96" preserveAspectRatio="none" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="skyGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#020813"/>
            <stop offset="58%" stop-color="#071E30"/>
            <stop offset="100%" stop-color="#041524"/>
          </linearGradient>
          <linearGradient id="aurora1" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#00F5D4" stop-opacity="0"/>
            <stop offset="28%" stop-color="#00F5D4" stop-opacity="0.26"/>
            <stop offset="62%" stop-color="#10B981" stop-opacity="0.22"/>
            <stop offset="88%" stop-color="#38BDF8" stop-opacity="0.24"/>
            <stop offset="100%" stop-color="#38BDF8" stop-opacity="0"/>
          </linearGradient>
          <linearGradient id="aurora2" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#38BDF8" stop-opacity="0"/>
            <stop offset="45%" stop-color="#00F5D4" stop-opacity="0.20"/>
            <stop offset="85%" stop-color="#38BDF8" stop-opacity="0.18"/>
            <stop offset="100%" stop-color="#00F5D4" stop-opacity="0"/>
          </linearGradient>
        </defs>
        <rect width="500" height="96" fill="url(#skyGrad)"/>
        <!-- Переливающееся изумрудно-бирюзовое северное сияние -->
        <path d="M120 20 Q210 2 310 18 T495 10 L495 30 Q370 22 270 32 T120 30 Z" fill="url(#aurora1)"/>
        <path d="M180 12 Q290 0 390 16 T500 12 L500 24 Q390 18 280 26 T180 22 Z" fill="url(#aurora2)"/>
        <!-- Лёгкие звёзды -->
        <circle cx="152" cy="14" r="1" fill="#E0F2FE" fill-opacity="0.75"/>
        <circle cx="242" cy="11" r="1.2" fill="#BAE6FD" fill-opacity="0.8"/>
        <circle cx="332" cy="15" r="1" fill="#FFFFFF" fill-opacity="0.7"/>
        <circle cx="422" cy="12" r="1.1" fill="#FFD166" fill-opacity="0.75"/>
        <!-- Заснеженный дальний берег, силуэты елей и уютный домик/маяк с тёплым светом -->
        <path d="M190 54 Q260 44 340 50 T500 46 L500 58 L190 58 Z" fill="#0B2A40" fill-opacity="0.75"/>
        <path d="M210 51 L216 37 L222 51 Z M224 52 L231 35 L238 52 Z M448 49 L455 34 L462 49 Z M464 50 L472 32 L480 50 Z" fill="#0E3B43" fill-opacity="0.86"/>
        <path d="M213 44 L216 37 L219 44 Z M228 43 L231 35 L234 43 Z M452 41 L455 34 L458 41 Z M469 40 L472 32 L475 40 Z" fill="#E0F2FE" fill-opacity="0.8"/>
        <rect x="424" y="42" width="15" height="9" rx="1" fill="#0A2133"/>
        <polygon points="422,42 431.5,36 441,42" fill="#E0F2FE" fill-opacity="0.86"/>
        <rect x="427" y="45" width="3.5" height="3.5" rx="0.5" fill="#FFD166"/>
        <rect x="433" y="45" width="3.5" height="3.5" rx="0.5" fill="#FDE68A"/>
        <circle cx="431.5" cy="46.5" r="8" fill="#FFD166" fill-opacity="0.16"/>
        <!-- Мягкие океанские волны и тёплые отблески гирлянды на воде -->
        <path d="M0 54 Q70 48 140 54 T280 52 T420 55 T500 51 L500 96 L0 96 Z" fill="#04192A" fill-opacity="0.9"/>
        <path d="M0 58 Q75 53 150 58 T300 57 T450 59 T500 56" stroke="#38BDF8" stroke-opacity="0.34" stroke-width="1.1"/>
        <line x1="426" y1="62" x2="437" y2="62" stroke="#FFD166" stroke-opacity="0.45" stroke-width="1.3" stroke-linecap="round"/>
        <line x1="428" y1="66" x2="435" y2="66" stroke="#FFD166" stroke-opacity="0.28" stroke-width="1.1" stroke-linecap="round"/>
        <line x1="184" y1="63" x2="196" y2="63" stroke="#FFD166" stroke-opacity="0.22" stroke-width="1" stroke-linecap="round"/>
        <!-- Силуэт океанического хищника в глубине -->
        <path d="M276 74 C298 63, 326 58, 352 60 L366 45 C370 54, 375 60, 383 64 C398 66, 412 70, 424 75 C408 80, 392 81, 376 79 L386 88 C372 83, 362 80, 352 78 C326 79, 302 83, 282 91 L290 78 Z" fill="#020A12" fill-opacity="0.88" stroke="#38BDF8" stroke-opacity="0.3" stroke-width="0.9"/>
      </svg>

      <div class="brand-row">
        <div class="apex-emblem" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 32 32" fill="none">
            <path d="M4 24 C10 20, 14 11, 20 5 C19 13, 21 19, 28 23 C21 22, 13 23, 4 24 Z" fill="#00D4FF" fill-opacity="0.18" stroke="#00D4FF" stroke-width="2" stroke-linejoin="round"/>
            <path d="M5 27 Q16 24 27 27" stroke="#38BDF8" stroke-width="1.5" stroke-linecap="round"/>
          </svg>
        </div>
        <div>
          <div class="brand-date" id="headerDate">УФА • --:--:--</div>
          <div class="status-line">
            <span class="sonar-wrap" id="netSonar">
              <span class="sonar-ring"></span>
              <span class="sonar-ring r2"></span>
              <span class="pulse-dot"></span>
            </span>
            <span class="candy-loader sm" id="headerCandyLoader" style="display:none;" aria-hidden="true"></span>
            <span id="netStatus">Синхронизация...</span>
          </div>
        </div>
      </div>
      <div class="topbar-actions">
        <button class="icon-btn" id="btnRefresh" onclick="fetchData(true)" aria-label="Обновить данные">
          <span class="candy-loader" aria-hidden="true"></span>
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
            <polyline points="21 3 21 9 15 9"/>
          </svg>
        </button>
      </div>
    </header>

    <!-- TAB 1: ГЛАВНАЯ -->
    <section class="view-panel active" id="viewHome">
      <!-- Автобус 165 -->
      <div class="card">
        <svg class="speed-lines" viewBox="0 0 160 64" fill="none" aria-hidden="true">
          <line x1="28" y1="12" x2="156" y2="12" stroke="#00D4FF" stroke-width="2.5" stroke-dasharray="34 10"/>
          <line x1="56" y1="26" x2="156" y2="26" stroke="#00D4FF" stroke-width="2" stroke-opacity="0.7" stroke-dasharray="22 8"/>
          <line x1="88" y1="40" x2="156" y2="40" stroke="#00D4FF" stroke-width="1.5" stroke-opacity="0.45"/>
        </svg>
        <div class="card-head">
          <span class="card-label">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><rect x="4" y="3" width="16" height="15" rx="3"/><path d="M4 11h16"/><circle cx="8.5" cy="15" r="1"/><circle cx="15.5" cy="15" r="1"/><path d="M6 18v2M18 18v2"/></svg>
            АВТОБУС №165
          </span>
          <span class="chip crimson" id="busBadgeHome">UTC+5</span>
        </div>
        <div class="route-banner">⚡ ДЕТСКАЯ БИБЛИОТЕКА → ДОРОГИНО</div>

        <div class="bus-hero">
          <div>
            <div class="bus-caption" id="busCaptionHome">Ближайший рейс</div>
            <div class="bus-next-time" id="busNextTimeHome">--:--</div>
          </div>
          <div class="bus-countdown-pill" id="busCountdownHome">загрузка...</div>
        </div>

        <div class="progress-wrap">
          <div class="turbo-bar-outer">
            <div class="turbo-track">
              <div class="turbo-fill" id="busProgressHome">
                <div class="turbo-plasma"></div>
                <div class="turbo-tip"></div>
              </div>
            </div>
          </div>
          <div class="progress-meta">
            <span id="busPrevLabelHome">Пред. --:--</span>
            <span id="busNextLabelHome">Детская библ. --:--</span>
          </div>
        </div>

        <div class="bus-upcoming-row" id="busUpcomingHome"></div>

        <div class="btn-row-3">
          <button class="btn" onclick="openSheet('sheetBuses')">Все рейсы</button>
          <button class="btn" onclick="openBusEditor()">Редактировать</button>
          <button class="btn primary" id="btnSyncBusHome" onclick="requestBusSync()">Синхр. 2ГИС</button>
        </div>
      </div>

      <!-- Карта Алга (баланс + 1 широкая кнопка Обновить Алгу) -->
      <div class="card">
        <div class="alga-gills" aria-hidden="true"><span></span><span></span><span></span></div>
        <div class="card-head" style="padding-right:34px;margin-bottom:8px;">
          <span class="card-label">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <rect x="3" y="9" width="18" height="12" rx="2.5" fill="#FF1736" fill-opacity="0.22" stroke="#FF2A55" stroke-width="1.8"/>
              <path d="M3 13h18M12 9v12" stroke="#FFD166" stroke-width="2"/>
              <path d="M12 9C10 5 6 5 6 7.5C6 9 9 9 12 9ZM12 9C14 5 18 5 18 7.5C18 9 15 9 12 9Z" fill="#FF2A55" stroke="#FFD166" stroke-width="1.1"/>
            </svg>
            КАРТА «АЛГА» __ALGA_MASK__
          </span>
        </div>
        <div style="display:flex;align-items:baseline;justify-content:space-between;gap:8px;margin-bottom:12px;">
          <div style="font-size:28px;font-weight:900;letter-spacing:-0.8px;color:#fff;font-variant-numeric:tabular-nums;" id="algaBalanceVal">— ₽</div>
          <div style="font-size:12px;color:var(--muted);font-weight:600;" id="algaBalanceMeta">ожидает синхр.</div>
        </div>
        <a class="btn primary" id="btnSyncAlga" style="width:100%" href="https://alga-card.ru/balance/#autosync" target="_blank" rel="noopener" onclick="onAlgaSyncClick(this)">Обновить Алгу</a>
      </div>

      <!-- Расписание (Авто | Сегодня | Завтра | Неделя) -->
      <div class="card">
        <div class="sched-head">
          <span class="card-label">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <polygon points="12,2 6,11 18,11" fill="#16A34A"/>
              <polygon points="12,8 4.5,18 19.5,18" fill="#15803D"/>
              <polygon points="12,2 9.2,6.5 14.8,6.5" fill="#F0F9FF"/>
              <rect x="10.6" y="18" width="2.8" height="3.5" rx="0.8" fill="#92400E"/>
              <circle cx="10" cy="10" r="1.1" fill="#FFD166"/>
              <circle cx="14" cy="13.5" r="1.1" fill="#FF2A55"/>
              <circle cx="9.5" cy="15.5" r="1.1" fill="#38BDF8"/>
            </svg>
            РАСПИСАНИЕ
          </span>
          <div class="seg">
            <button id="segAuto" class="active" onclick="setDayMode('auto')">Авто</button>
            <button id="segToday" onclick="setDayMode('today')">Сегодня</button>
            <button id="segTomorrow" onclick="setDayMode('tomorrow')">Завтра</button>
            <button id="segWeek" onclick="setDayMode('week')">Неделя</button>
          </div>
        </div>

        <div class="week-strip" id="weekStrip"></div>

        <div class="day-banner">
          <div class="day-label" id="schedDayLabel">Загрузка...</div>
          <span class="chip crimson" id="schedCountChip">—</span>
        </div>

        <div id="breakBannerSlot"></div>

        <div id="lessonsList">
          <div class="init-loader-box">
            <span class="candy-loader lg" aria-hidden="true"></span>
            <span>Загрузка расписания...</span>
          </div>
        </div>
      </div>

      <div class="footer-meta" id="footerUpdated">Последнее обновление: --:--:--</div>
      <div style="text-align:center;margin-top:8px;">
        <a href="/extension-v1.8.zip" style="font-size:11.5px;color:var(--muted);text-decoration:underline;">Скачать расширение Ufa Sync v1.8 (.zip)</a>
      </div>
    </section>

    <!-- TAB 2: ОЦЕНКИ -->
    <section class="view-panel" id="viewGrades">
      <div class="card">
        <div class="card-head">
          <span class="card-label">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
            ОБЩАЯ УСПЕВАЕМОСТЬ
          </span>
          <span class="chip crimson" id="gradesCountBadge">0 предм.</span>
        </div>
        <div class="gpa-hero">
          <div>
            <div style="font-size:11.5px;color:var(--muted);font-weight:700;text-transform:uppercase;margin-bottom:3px;">Средний балл</div>
            <div class="gpa-big" id="overallAvg">—</div>
          </div>
          <div class="gpa-stats" id="gpaStats"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <span class="card-label">ПРЕДМЕТЫ И ОЦЕНКИ</span>
          <span class="chip">ЭлЖур</span>
        </div>
        <div id="gradesListBody">
          <div class="skeleton"></div>
          <div class="skeleton"></div>
        </div>
      </div>
    </section>

    <!-- TAB 3: АВТОБУС 165 -->
    <section class="view-panel" id="viewBus">
      <div class="card">
        <svg class="speed-lines" viewBox="0 0 160 64" fill="none" aria-hidden="true">
          <line x1="28" y1="12" x2="156" y2="12" stroke="#00D4FF" stroke-width="2.5" stroke-dasharray="34 10"/>
          <line x1="56" y1="26" x2="156" y2="26" stroke="#00D4FF" stroke-width="2" stroke-opacity="0.7" stroke-dasharray="22 8"/>
        </svg>
        <div class="card-head">
          <span class="card-label">АВТОБУС №165</span>
          <span class="chip crimson" id="busBadgeTab">UTC+5</span>
        </div>
        <div class="route-banner">⚡ ДЕТСКАЯ БИБЛИОТЕКА → ДОРОГИНО</div>

        <div class="bus-hero">
          <div>
            <div class="bus-caption" id="busCaptionTab">Ближайший рейс</div>
            <div class="bus-next-time" id="busNextTimeTab">--:--</div>
          </div>
          <div class="bus-countdown-pill" id="busCountdownTab">загрузка...</div>
        </div>

        <div class="progress-wrap">
          <div class="turbo-bar-outer">
            <div class="turbo-track">
              <div class="turbo-fill" id="busProgressTab">
                <div class="turbo-plasma"></div>
                <div class="turbo-tip"></div>
              </div>
            </div>
          </div>
          <div class="progress-meta">
            <span id="busPrevLabelTab">Пред. --:--</span>
            <span id="busNextLabelTab">Детская библ. --:--</span>
          </div>
        </div>

        <div class="bus-upcoming-row" id="busUpcomingTab"></div>

        <div class="btn-row" style="margin-bottom:8px;">
          <button class="btn primary" id="btnSyncBusTab" onclick="requestBusSync()">Синхр. 2ГИС ⚡</button>
          <button class="btn" onclick="openBusEditor()">Редактировать рейсы</button>
        </div>
        <a class="btn" style="width:100%" href="__BUS_2GIS_URL__" target="_blank" rel="noopener">Открыть остановку в 2ГИС ↗</a>
      </div>

      <div class="card">
        <div class="card-head">
          <span class="card-label">ОТПРАВЛЕНИЕ: ДЕТСКАЯ БИБЛИОТЕКА</span>
          <span class="chip" id="busSourceChip">→ Дорогино</span>
        </div>
        <div class="bus-grid" id="busGridTab"></div>
      </div>
    </section>
  </div>

  <!-- BOTTOM NAVIGATION -->
  <nav class="bottom-nav" aria-label="Навигация">
    <button class="nav-item active" id="navHome" onclick="switchTab('home')">
      <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"/></svg>
      <span>Главная</span>
    </button>
    <button class="nav-item" id="navGrades" onclick="switchTab('grades')">
      <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20V10"/><path d="M18 20V4"/><path d="M6 20v-4"/></svg>
      <span>Оценки</span>
    </button>
    <button class="nav-item" id="navBus" onclick="switchTab('bus')">
      <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="16" height="15" rx="3"/><path d="M4 11h16"/><circle cx="8.5" cy="15" r="1"/><circle cx="15.5" cy="15" r="1"/><path d="M6 18v2M18 18v2"/></svg>
      <span>Автобус 165</span>
    </button>
  </nav>

  <!-- BOTTOM SHEET: ВСЕ РЕЙСЫ 165 -->
  <div class="sheet-backdrop" id="sheetBuses" onclick="closeSheetBg(event, 'sheetBuses')">
    <div class="sheet">
      <div class="sheet-handle"></div>
      <div class="sheet-head">
        <span>🚌 ДЕТСКАЯ БИБЛИОТЕКА → ДОРОГИНО</span>
        <button class="sheet-close" onclick="closeSheet('sheetBuses')">✕</button>
      </div>
      <div class="sheet-body">
        <div class="bus-grid" id="busGridSheet" style="margin-bottom:14px;"></div>
        <a class="btn primary" style="width:100%" href="__BUS_2GIS_URL__" target="_blank" rel="noopener">
          Остановка «Детская библиотека» в 2ГИС ↗
        </a>
      </div>
    </div>
  </div>

  <!-- BOTTOM SHEET: РУЧНОЙ РЕДАКТОР РЕЙСОВ №165 -->
  <div class="sheet-backdrop" id="sheetBusEditor" onclick="closeSheetBg(event, 'sheetBusEditor')">
    <div class="sheet">
      <div class="sheet-handle"></div>
      <div class="sheet-head">
        <span>✏️ РЕДАКТОР РЕЙСОВ №165</span>
        <button class="sheet-close" onclick="closeSheet('sheetBusEditor')">✕</button>
      </div>
      <div class="sheet-body">
        <label class="editor-label" for="busEditWeekdays">Будни (Пн–Пт) — через пробел или запятую</label>
        <textarea class="editor-textarea" id="busEditWeekdays" placeholder="07:15 07:45 08:20 09:00 ..."></textarea>

        <label class="editor-label" for="busEditWeekends">Выходные (Сб–Вс) — через пробел или запятую</label>
        <textarea class="editor-textarea" id="busEditWeekends" placeholder="07:30 08:15 09:00 ... (если пусто — как в будни)"></textarea>

        <div class="btn-row">
          <button class="btn" onclick="closeSheet('sheetBusEditor')">Отмена</button>
          <button class="btn primary" id="btnSaveBusManual" onclick="saveManualBusSchedule()">Сохранить график</button>
        </div>
      </div>
    </div>
  </div>

  <script>
    const ALGA_CARD_NUMBER = __ALGA_CARD_JSON__;
    const BUS_STATION_ID = "2393323281055814";
    const BUS_PLATFORM_ID = "2393220201841489";
    const BUS_STOP_OFFSET_MIN = 0;
    const WEEKDAYS_FULL = ["Воскресенье", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"];
    const WEEKDAYS_SHORT = ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
    const STORAGE_KEY = "ufa_widget_cache_v16";

    let appData = null;
    let dayMode = "auto";
    let selectedWeekIso = null;
    let toastTimer = null;
    let clientBusSyncAttempted = false;
    let busSyncPending = false;
    let busSyncTimeoutId = null;

    // Кэшированные ключи состояния для 60 FPS (без перерисовки innerHTML каждую секунду)
    let lastBusStructKey = "";
    let lastSchedStructKey = "";
    let activeLessonMeta = null; // { startSec, endSec }
    let activeBreakMeta = null;  // { startRefSec, nextStartSec }

    function getUfaNow() {
      const now = new Date();
      const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
      return new Date(utcMs + 5 * 3600000);
    }

    function formatIsoDate(d) {
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    }

    function addMinutesHhmm(hhmm, deltaMin) {
      const parts = String(hhmm || "").split(":").map(Number);
      if (parts.length !== 2 || isNaN(parts[0]) || isNaN(parts[1])) return hhmm;
      const total = (parts[0] * 60 + parts[1] + deltaMin) % 1440;
      return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
    }

    function normalizeLessonTimes(startT, endT) {
      const s = String(startT || "").trim();
      let e = String(endT || "").trim();
      if (s && s !== "00:00" && (!e || e === s || e === "00:00")) {
        e = addMinutesHhmm(s, 45);
      }
      return [s, e];
    }

    function formatMinutesRu(mins) {
      if (mins <= 0) return "сейчас";
      if (mins < 60) return `через ${mins} мин`;
      const h = Math.floor(mins / 60);
      const r = mins % 60;
      return r === 0 ? `через ${h} ч` : `через ${h} ч ${r} мин`;
    }

    function formatCountdownSec(totalSec) {
      const s = Math.max(0, Math.floor(totalSec));
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      const sec = s % 60;
      const secStr = String(sec).padStart(2, "0");
      if (h > 0) return `${h} ч ${String(m).padStart(2, "0")} мин ${secStr} сек`;
      if (m > 0) return `${m} мин ${secStr} сек`;
      return `${sec} сек`;
    }

    function pluralRu(n, one, few, many) {
      const abs = Math.abs(n) % 100;
      const n1 = abs % 10;
      if (abs > 10 && abs < 20) return many;
      if (n1 > 1 && n1 < 5) return few;
      if (n1 === 1) return one;
      return many;
    }

    // 1 запись в ЭлЖуре = 1 урок (45 мин), 1 пара = 2 урока
    function formatPairsAndLessons(lessonsCount) {
      if (!lessonsCount || lessonsCount <= 0) return "нет уроков";
      const pairs = lessonsCount / 2;
      const pairsStr = Number.isInteger(pairs) ? String(pairs) : String(pairs);
      const pWord = Number.isInteger(pairs)
        ? pluralRu(pairs, "пара", "пары", "пар")
        : "пары";
      const lWord = pluralRu(lessonsCount, "урок", "урока", "уроков");
      return `${pairsStr} ${pWord} / ${lessonsCount} ${lWord}`;
    }

    function cleanSubjectJs(raw) {
      let s = String(raw || "").replace(/\s+/g, " ").trim();
      const rePrefix = /^\s*(?:(?:№\s*)?\d{1,2}\s*[.)]\s*|[\(\[]?\d{1,2}[:.]\d{2}\s*(?:[-–—−]\s*\d{1,2}[:.]\d{2})?[\)\]]?\s*(?:[-–—−:·•|]\s*)?)+/;
      s = s.replace(rePrefix, "").replace(rePrefix, "").replace(/^[-–—−:·•|]+\s*/, "").trim();
      return s || String(raw || "");
    }

    function escapeHtml(str) {
      return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function showToast(message) {
      const el = document.getElementById("toast");
      el.textContent = message;
      el.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
    }

    function switchTab(tab) {
      const map = { home: ["viewHome", "navHome"], grades: ["viewGrades", "navGrades"], bus: ["viewBus", "navBus"] };
      for (const [k, [vId, nId]] of Object.entries(map)) {
        document.getElementById(vId).classList.toggle("active", k === tab);
        document.getElementById(nId).classList.toggle("active", k === tab);
      }
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function openSheet(id) { document.getElementById(id).classList.add("open"); }
    function closeSheet(id) { document.getElementById(id).classList.remove("open"); }
    function closeSheetBg(e, id) { if (e.target.id === id) closeSheet(id); }

    /* ==================== КАРТА АЛГА ==================== */
    let algaBtnTimer = null;
    function onAlgaSyncClick(btn) {
      if (!btn) return;
      btn.innerHTML = '<span class="candy-loader sm" aria-hidden="true"></span> Обновление Алги...';
      clearTimeout(algaBtnTimer);
      algaBtnTimer = setTimeout(() => {
        btn.textContent = "Обновить Алгу";
        fetchData(false);
      }, 6500);
    }
    window.addEventListener("focus", () => {
      const btn = document.getElementById("btnSyncAlga");
      if (btn && btn.querySelector(".candy-loader")) {
        btn.textContent = "Обновить Алгу";
        fetchData(false);
      }
    });
    function copyAlgaNumber() {
      if (!ALGA_CARD_NUMBER) { showToast("Номер карты не задан в ENV"); return; }
      const done = () => showToast("Номер скопирован");
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(ALGA_CARD_NUMBER).then(done).catch(() => fallbackCopy(ALGA_CARD_NUMBER, done));
      } else {
        fallbackCopy(ALGA_CARD_NUMBER, done);
      }
    }

    function fallbackCopy(text, cb) {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        cb();
      } catch (e) {
        showToast("Карта: " + ALGA_CARD_NUMBER);
      }
    }

    /* ==================== АВТОБУС №165 (РЕАЛЬНОЕ РАСПИСАНИЕ + 60 FPS + CLIENT SYNC) ==================== */
    function getActiveBusInfo(ufa) {
      const busObj = (appData && appData.bus_165) || {};
      const dow = ufa.getDay(); // 0=Вс, 6=Сб
      const isWeekend = (dow === 0 || dow === 6);
      const wd = Array.isArray(busObj.weekdays) ? busObj.weekdays : [];
      const we = Array.isArray(busObj.weekends) ? busObj.weekends : [];
      const times = isWeekend ? (we.length ? we : wd) : (wd.length ? wd : we);
      const dayTypeLabel = isWeekend ? "Выходные" : "Будни";
      const srcShort = busObj.source === "2gis"
        ? "2ГИС"
        : busObj.source === "bustime"
          ? "Bustime"
          : busObj.source === "ufatransport"
            ? "UfaTransport"
            : busObj.source === "manual_edit"
              ? "Свой график"
              : (busObj.source === "client_sync" || busObj.source === "2gis_extension")
                ? "Синхр."
                : busObj.source === "default_real"
                  ? "2ГИС"
                  : "Авто";
      return { times, isWeekend, dayTypeLabel, srcShort, busObj };
    }

    function computeBusState(ufa, times) {
      const nowTotalSec = ufa.getHours() * 3600 + ufa.getMinutes() * 60 + ufa.getSeconds();
      let nextIdx = -1;
      for (let i = 0; i < times.length; i++) {
        const [bh, bm] = times[i].split(":").map(Number);
        if (bh * 3600 + bm * 60 >= nowTotalSec) {
          nextIdx = i;
          break;
        }
      }
      return { nowTotalSec, nextIdx };
    }

    function renderBusStructure(times, nextIdx, nowTotalSec, info) {
      const badgeHome = document.getElementById("busBadgeHome");
      const badgeTab = document.getElementById("busBadgeTab");
      const srcChip = document.getElementById("busSourceChip");
      if (badgeHome) badgeHome.textContent = times.length ? `${info.dayTypeLabel} • ${info.srcShort}` : "Синхронизация...";
      if (badgeTab) badgeTab.textContent = times.length ? `${times.length} рейсов • ${info.dayTypeLabel}` : "Загрузка...";
      if (srcChip) srcChip.textContent = info.busObj.updated_at ? `${info.srcShort} • ${info.busObj.updated_at}` : "→ Дорогино";

      if (!times.length) {
        for (const suffix of ["Home", "Tab"]) {
          document.getElementById(`busCaption${suffix}`).textContent = "Расписание маршрута №165";
          document.getElementById(`busNextTime${suffix}`).textContent = "--:--";
          document.getElementById(`busPrevLabel${suffix}`).textContent = "Ост. Детская библиотека";
          document.getElementById(`busNextLabel${suffix}`).textContent = "Ожидание данных...";
          document.getElementById(`busUpcoming${suffix}`).innerHTML =
            `<div class="bus-mini-chip" style="grid-column:1/-1;justify-content:center;color:var(--muted);font-size:12.5px;">Загружаем расписание из 2ГИС / Bustime...</div>`;
        }
        const emptyGrid = `<div class="empty-state" style="grid-column:1/-1;padding:12px;">Расписание загружается... Нажмите обновить, если сервер не ответил.</div>`;
        document.getElementById("busGridSheet").innerHTML = emptyGrid;
        document.getElementById("busGridTab").innerHTML = emptyGrid;
        return;
      }

      let nextTimeText = times[0];
      let captionText = "Первый рейс завтра";
      let prevLabel = "Сегодня завершено";
      let nextLabel = `Детская библ. ${times[0]}`;
      let upcomingHtml = `<div class="bus-mini-chip" style="grid-column:1/-1;justify-content:center;color:var(--muted);font-size:12.5px;">На сегодня все рейсы выполнены</div>`;

      if (nextIdx !== -1) {
        const nextTime = times[nextIdx];
        nextTimeText = nextTime;
        captionText = `Ближайший рейс (${info.dayTypeLabel.toLowerCase()})`;
        prevLabel = nextIdx > 0 ? `Пред. ${times[nextIdx - 1]}` : "Первый рейс дня";
        nextLabel = `Детская библ. ${nextTime}`;

        const nextTwo = [];
        for (let j = nextIdx + 1; j < Math.min(times.length, nextIdx + 3); j++) {
          const [bh, bm] = times[j].split(":").map(Number);
          const mins = Math.ceil((bh * 3600 + bm * 60 - nowTotalSec) / 60);
          nextTwo.push({ time: times[j], mins });
        }
        upcomingHtml = nextTwo.length > 0
          ? nextTwo.map(x => `<div class="bus-mini-chip"><span class="bus-mini-time">${x.time}</span><span class="bus-mini-in">${formatMinutesRu(x.mins)}</span></div>`).join("")
          : `<div class="bus-mini-chip" style="grid-column:1/-1;justify-content:center;color:#ff7b80;font-size:12.5px;">Последний рейс на сегодня</div>`;
      }

      for (const suffix of ["Home", "Tab"]) {
        document.getElementById(`busCaption${suffix}`).textContent = captionText;
        document.getElementById(`busNextTime${suffix}`).textContent = nextTimeText;
        document.getElementById(`busPrevLabel${suffix}`).textContent = prevLabel;
        document.getElementById(`busNextLabel${suffix}`).textContent = nextLabel;
        document.getElementById(`busUpcoming${suffix}`).innerHTML = upcomingHtml;
      }

      const nextBusStr = nextIdx !== -1 ? times[nextIdx] : null;
      const gridHtml = times.map(t => {
        const [bh, bm] = t.split(":").map(Number);
        const busSec = bh * 3600 + bm * 60;
        let cls = "bus-cell";
        if (t === nextBusStr) cls += " next";
        else if (busSec < nowTotalSec) cls += " past";
        return `<div class="${cls}">${t}</div>`;
      }).join("");
      document.getElementById("busGridSheet").innerHTML = gridHtml;
      document.getElementById("busGridTab").innerHTML = gridHtml;
    }

    function tickBusFast(ufa) {
      const info = getActiveBusInfo(ufa);
      const times = info.times;
      const { nowTotalSec, nextIdx } = computeBusState(ufa, times);
      const minBucket = Math.floor(nowTotalSec / 60);
      const structKey = `${times.length}|${info.isWeekend ? 1 : 0}|${info.busObj.updated_ts || 0}|${nextIdx}|${minBucket}`;
      if (structKey !== lastBusStructKey) {
        lastBusStructKey = structKey;
        renderBusStructure(times, nextIdx, nowTotalSec, info);
      }

      let cdText = times.length ? "рейсы завершены" : "ожидание...";
      let cdClass = "bus-countdown-pill done";
      let pct = 0;
      let turboFast = false;

      if (times.length && nextIdx !== -1) {
        const [nh, nm] = times[nextIdx].split(":").map(Number);
        const nextSec = nh * 3600 + nm * 60;
        const diffSec = Math.max(0, nextSec - nowTotalSec);
        cdText = diffSec <= 0 ? "отправляется" : formatCountdownSec(diffSec);
        turboFast = diffSec < 300;
        cdClass = turboFast ? "bus-countdown-pill soon" : "bus-countdown-pill";

        let prevSec = nextSec - 30 * 60;
        if (nextIdx > 0) {
          const [ph, pm] = times[nextIdx - 1].split(":").map(Number);
          prevSec = ph * 3600 + pm * 60;
        }
        const span = Math.max(60, nextSec - prevSec);
        const elapsed = Math.max(0, Math.min(span, nowTotalSec - prevSec));
        pct = Math.max(2, Math.min(100, (elapsed / span) * 100));
      }

      const pctStr = `${pct.toFixed(1)}%`;
      for (const suffix of ["Home", "Tab"]) {
        const cdEl = document.getElementById(`busCountdown${suffix}`);
        if (cdEl.textContent !== cdText) cdEl.textContent = cdText;
        if (cdEl.className !== cdClass) cdEl.className = cdClass;

        const barEl = document.getElementById(`busProgress${suffix}`);
        barEl.style.width = pctStr;
        barEl.classList.toggle("turbo-fast", turboFast);
      }
    }

    function normalizeClientTimes(rawList, offsetMin = 0) {
      const set = new Set();
      for (const item of rawList) {
        const m = String(item || "").match(/\b([01]?\d|2[0-3]):([0-5]\d)\b/);
        if (!m) continue;
        let tot = parseInt(m[1], 10) * 60 + parseInt(m[2], 10) + offsetMin;
        tot = ((tot % 1440) + 1440) % 1440;
        if (tot >= 300 && tot <= 1435) set.add(tot);
      }
      return Array.from(set).sort((a, b) => a - b).map(t =>
        `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`
      );
    }

    function setBusSyncButtonsState(syncing) {
      const homeBtn = document.getElementById("btnSyncBusHome");
      const tabBtn = document.getElementById("btnSyncBusTab");
      const hdrCandy = document.getElementById("headerCandyLoader");
      const spinHtml = '<span class="candy-loader sm" aria-hidden="true"></span> Синхронизация...';
      if (homeBtn) {
        homeBtn.innerHTML = syncing ? spinHtml : "Синхр. 2ГИС";
        homeBtn.disabled = syncing;
      }
      if (tabBtn) {
        tabBtn.innerHTML = syncing ? spinHtml : "Синхр. 2ГИС ⚡";
        tabBtn.disabled = syncing;
      }
      if (hdrCandy) hdrCandy.style.display = syncing ? "inline-block" : "none";
    }

    function openBusEditor() {
      const busObj = (appData && appData.bus_165) || {};
      const wd = Array.isArray(busObj.weekdays) ? busObj.weekdays : [];
      const we = Array.isArray(busObj.weekends) ? busObj.weekends : [];
      document.getElementById("busEditWeekdays").value = wd.join(" ");
      document.getElementById("busEditWeekends").value = we.join(" ");
      openSheet("sheetBusEditor");
    }

    async function saveManualBusSchedule() {
      const wdRaw = document.getElementById("busEditWeekdays").value || "";
      const weRaw = document.getElementById("busEditWeekends").value || "";
      const wdMatches = wdRaw.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
      const weMatches = weRaw.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
      const wd = normalizeClientTimes(wdMatches, 0);
      const we = weMatches.length >= 4 ? normalizeClientTimes(weMatches, 0) : wd;

      if (wd.length < 4) {
        showToast("Укажите минимум 4 рейса в формате ЧЧ:ММ");
        return;
      }

      const btn = document.getElementById("btnSaveBusManual");
      if (btn) { btn.disabled = true; btn.textContent = "Сохранение..."; }
      try {
        const res = await fetch("/api/bus/sync", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify({ weekdays: wd, weekends: we, source: "manual_edit" })
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
        if (!appData) appData = { eljur: { schedule: {}, grades: [] } };
        appData.bus_165 = data.bus_165;
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(appData)); } catch (e) {}
        lastBusStructKey = "";
        tickBusFast(getUfaNow());
        closeSheet("sheetBusEditor");
        showToast(`График сохранён (будни: ${wd.length}, вых: ${we.length})`);
      } catch (err) {
        showToast("Ошибка сохранения: " + (err.message || "сбой"));
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = "Сохранить график"; }
      }
    }

    function requestBusSync() {
      if (busSyncPending) return;
      busSyncPending = true;
      setBusSyncButtonsState(true);
      window.postMessage({ type: "UFA_SYNC_BUS_165" }, "*");

      clearTimeout(busSyncTimeoutId);
      busSyncTimeoutId = setTimeout(() => {
        if (!busSyncPending) return;
        busSyncPending = false;
        setBusSyncButtonsState(false);
        showToast("Установите/обновите расширение v1.8.0");
      }, 28000);
    }

    window.addEventListener("message", (event) => {
      if (event.source !== window || !event.data || event.data.type !== "UFA_SYNC_BUS_165_DONE") {
        return;
      }
      clearTimeout(busSyncTimeoutId);
      busSyncPending = false;
      setBusSyncButtonsState(false);

      if (event.data.ok) {
        if (event.data.bus_165) {
          if (!appData) appData = { eljur: { schedule: {}, grades: [] } };
          appData.bus_165 = event.data.bus_165;
          try { localStorage.setItem(STORAGE_KEY, JSON.stringify(appData)); } catch (e) {}
          lastBusStructKey = "";
          tickBusFast(getUfaNow());
        } else {
          fetchData(false);
        }
        const syncedCnt = event.data.synced_count || event.data.count || 0;
        const totalCnt = (event.data.bus_165 && event.data.bus_165.weekdays && event.data.bus_165.weekdays.length) || syncedCnt;
        if (event.data.merged && syncedCnt) {
          showToast(`2ГИС синхр. (${syncedCnt} ближ. → всего ${totalCnt})`);
        } else {
          showToast(totalCnt ? `Рейсы №165 обновлены (${totalCnt})` : "Рейсы №165 синхронизированы");
        }
      } else {
        showToast(event.data.error || "Ошибка синхронизации №165");
      }
    });

    async function tryClientBusSync() {
      if (clientBusSyncAttempted) return;
      clientBusSyncAttempted = true;
      // Клиентский фоллбэк (с российского IP телефона): пробуем получить расписание и отправить на /api/bus/sync
      const endpoints = [
        { url: "https://bustime.ru/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN },
        { url: "https://ru.busti.me/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN },
        { url: `https://2gis.ru/ufa/station/${BUS_STATION_ID}`, offset: 0 }
      ];
      for (const ep of endpoints) {
        try {
          const ctrl = new AbortController();
          const tid = setTimeout(() => ctrl.abort(), 7000);
          const res = await fetch(ep.url, { mode: "cors", signal: ctrl.signal });
          clearTimeout(tid);
          if (!res.ok) continue;
          const text = await res.text();
          const matches = text.match(/\b(?:[01]\d|2[0-3]):[0-5]\d\b/g) || [];
          const normalized = normalizeClientTimes(matches, ep.offset);
          if (normalized.length >= 6) {
            const syncResp = await fetch("/api/bus/sync", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              credentials: "same-origin",
              body: JSON.stringify({
                weekdays: normalized,
                weekends: normalized,
                source: "client_sync"
              })
            });
            if (syncResp.ok) {
              const payload = await syncResp.json();
              if (payload && payload.bus_165 && appData) {
                appData.bus_165 = payload.bus_165;
                localStorage.setItem(STORAGE_KEY, JSON.stringify(appData));
                lastBusStructKey = "";
                tickBusFast(getUfaNow());
                showToast("Расписание 165 синхронизировано");
              }
              return;
            }
          }
        } catch (e) {
          // CORS или таймаут — пробуем следующий источник
        }
      }
    }

    /* ==================== РАСПИСАНИЕ (НЕДЕЛЯ + 60 FPS ТАЙМЕР) ==================== */
    function getSchoolWeekDays(ufa) {
      // Возвращает 6 дней (Пн–Сб) текущей учебной недели (если воскресенье — следующей недели)
      const dow = ufa.getDay(); // 0=Вс, 1=Пн..6=Сб
      const diffToMon = dow === 0 ? 1 : (1 - dow);
      const monday = new Date(ufa.getFullYear(), ufa.getMonth(), ufa.getDate() + diffToMon);
      const days = [];
      for (let i = 0; i < 6; i++) {
        const d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
        days.push({
          iso: formatIsoDate(d),
          wdShort: WEEKDAYS_SHORT[d.getDay()],
          ddmm: `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}`
        });
      }
      return days;
    }

    function renderWeekStrip(ufa) {
      const stripEl = document.getElementById("weekStrip");
      const show = dayMode === "week";
      stripEl.classList.toggle("visible", show);
      if (!show) return;

      const todayIso = formatIsoDate(ufa);
      const days = getSchoolWeekDays(ufa);
      if (!selectedWeekIso || !days.some(d => d.iso === selectedWeekIso)) {
        const matchToday = days.find(d => d.iso === todayIso);
        selectedWeekIso = matchToday ? matchToday.iso : days[0].iso;
      }

      stripEl.innerHTML = days.map(d => {
        let cls = "week-day-btn";
        if (d.iso === todayIso) cls += " today";
        if (d.iso === selectedWeekIso) cls += " active";
        return `
          <button class="${cls}" onclick="selectWeekDay('${d.iso}')">
            <span class="wd-name">${d.wdShort}</span>
            <span class="wd-date">${d.ddmm}</span>
          </button>
        `;
      }).join("");
    }

    function selectWeekDay(iso) {
      selectedWeekIso = iso;
      lastSchedStructKey = "";
      const ufa = getUfaNow();
      renderWeekStrip(ufa);
      renderScheduleStructure(ufa, true);
    }

    function setDayMode(mode) {
      dayMode = mode;
      document.getElementById("segAuto").classList.toggle("active", mode === "auto");
      document.getElementById("segToday").classList.toggle("active", mode === "today");
      document.getElementById("segTomorrow").classList.toggle("active", mode === "tomorrow");
      document.getElementById("segWeek").classList.toggle("active", mode === "week");
      lastSchedStructKey = "";
      const ufa = getUfaNow();
      renderWeekStrip(ufa);
      renderScheduleStructure(ufa, true);
    }

    function selectScheduleDay(schedule, ufa) {
      const todayIso = formatIsoDate(ufa);
      const tomIso = formatIsoDate(new Date(ufa.getTime() + 86400000));
      const labelFor = (iso) => {
        const [y, m, d] = iso.split("-").map(Number);
        const dt = new Date(y, m - 1, d);
        const wd = WEEKDAYS_SHORT[dt.getDay()];
        const ddmm = `${String(d).padStart(2, "0")}.${String(m).padStart(2, "0")}`;
        if (iso === todayIso) return `Сегодня • ${wd}, ${ddmm}`;
        if (iso === tomIso) return `Завтра • ${wd}, ${ddmm}`;
        return `${WEEKDAYS_FULL[dt.getDay()]} • ${ddmm}`;
      };

      if (dayMode === "week") {
        const days = getSchoolWeekDays(ufa);
        const iso = (selectedWeekIso && days.some(d => d.iso === selectedWeekIso))
          ? selectedWeekIso
          : (days.find(d => d.iso === todayIso)?.iso || days[0].iso);
        selectedWeekIso = iso;
        return { dateIso: iso, lessons: schedule[iso] || [], label: labelFor(iso) };
      }
      if (dayMode === "today") return { dateIso: todayIso, lessons: schedule[todayIso] || [], label: labelFor(todayIso) };
      if (dayMode === "tomorrow") return { dateIso: tomIso, lessons: schedule[tomIso] || [], label: labelFor(tomIso) };

      const todayLessons = schedule[todayIso] || [];
      if (todayLessons.length > 0) {
        const last = todayLessons[todayLessons.length - 1];
        const [, normEnd] = normalizeLessonTimes(last.start, last.end);
        const [eh, em] = normEnd.split(":").map(Number);
        if (!isNaN(eh) && ufa.getHours() * 60 + ufa.getMinutes() <= eh * 60 + em) {
          return { dateIso: todayIso, lessons: todayLessons, label: labelFor(todayIso) };
        }
      }
      const futureKeys = Object.keys(schedule).filter(k => k > todayIso && (schedule[k] || []).length > 0).sort();
      if (futureKeys.length > 0) return { dateIso: futureKeys[0], lessons: schedule[futureKeys[0]], label: labelFor(futureKeys[0]) };
      if (todayLessons.length > 0) return { dateIso: todayIso, lessons: todayLessons, label: labelFor(todayIso) };
      return { dateIso: tomIso, lessons: schedule[tomIso] || [], label: labelFor(tomIso) };
    }

    function markClass(val) {
      const d = String(val || "").trim()[0];
      return ["5", "4", "3", "2"].includes(d) ? `mark-pill mark-${d}` : "mark-pill";
    }

    function avgColorClass(val) {
      if (val >= 4.5) return "avg-green";
      if (val >= 3.5) return "avg-blue";
      if (val >= 2.5) return "avg-amber";
      return "avg-red";
    }

    function computeScheduleStateKey(sel, isToday, nowTotalSec) {
      if (!sel.lessons.length) return `${sel.dateIso}|empty`;
      if (!isToday) return `${sel.dateIso}|other|${sel.lessons.length}`;
      const states = sel.lessons.map(les => {
        const [s, e] = normalizeLessonTimes(les.start, les.end);
        const [sh, sm] = s.split(":").map(Number);
        const [eh, em] = e.split(":").map(Number);
        if (isNaN(sh) || isNaN(eh)) return "f";
        const sSec = sh * 3600 + sm * 60, eSec = eh * 3600 + em * 60;
        if (nowTotalSec > eSec) return "p";
        if (nowTotalSec >= sSec && nowTotalSec <= eSec) return "c";
        return "f";
      }).join("");
      return `${sel.dateIso}|${states}`;
    }

    function renderScheduleStructure(ufa, animate = false) {
      if (!appData) return;
      const todayIso = formatIsoDate(ufa);
      const nowTotalSec = ufa.getHours() * 3600 + ufa.getMinutes() * 60 + ufa.getSeconds();
      const schedule = (appData.eljur && appData.eljur.schedule) || {};
      const sel = selectScheduleDay(schedule, ufa);
      const isToday = sel.dateIso === todayIso;

      const structKey = computeScheduleStateKey(sel, isToday, nowTotalSec);
      if (!animate && structKey === lastSchedStructKey) return;
      lastSchedStructKey = structKey;

      // Без дубля скобок в заголовке — количество только в красном бейдже!
      document.getElementById("schedDayLabel").textContent = sel.label;
      document.getElementById("schedCountChip").textContent = formatPairsAndLessons(sel.lessons.length);

      activeLessonMeta = null;
      activeBreakMeta = null;

      const breakSlot = document.getElementById("breakBannerSlot");
      const listEl = document.getElementById("lessonsList");
      if (!sel.lessons || sel.lessons.length === 0) {
        breakSlot.innerHTML = "";
        listEl.innerHTML = `<div class="empty-state lessons-anim">На выбранный день занятий нет — режим хищника на паузе 🦈</div>`;
        return;
      }

      // Проверяем перемену / время до начала первого урока
      let breakHtml = "";
      if (isToday) {
        let inLesson = false;
        let prevEndSec = null;
        let nextStartSec = null;
        let nextSubj = "";
        for (const les of sel.lessons) {
          const [s, e] = normalizeLessonTimes(les.start, les.end);
          const [sh, sm] = s.split(":").map(Number);
          const [eh, em] = e.split(":").map(Number);
          if (isNaN(sh) || isNaN(eh)) continue;
          const sSec = sh * 3600 + sm * 60, eSec = eh * 3600 + em * 60;
          if (nowTotalSec >= sSec && nowTotalSec <= eSec) { inLesson = true; break; }
          if (nowTotalSec > eSec) prevEndSec = eSec;
          if (nowTotalSec < sSec && nextStartSec === null) {
            nextStartSec = sSec;
            nextSubj = cleanSubjectJs(les.subject);
          }
        }
        if (!inLesson && nextStartSec !== null) {
          const leftSec = nextStartSec - nowTotalSec;
          if (prevEndSec !== null || leftSec <= 5400) {
            const startRefSec = prevEndSec !== null ? prevEndSec : nextStartSec - 3600;
            activeBreakMeta = { startRefSec, nextStartSec };
            const titleTxt = prevEndSec !== null ? `Перемена • далее: ${escapeHtml(nextSubj)}` : `До начала: ${escapeHtml(nextSubj)}`;
            breakHtml = `
              <div class="break-banner">
                <div class="break-top">
                  <span class="break-title">${titleTxt}</span>
                  <span class="break-timer" id="breakTimer">${formatCountdownSec(leftSec)}</span>
                </div>
                <div class="turbo-bar-outer">
                  <div class="turbo-track">
                    <div class="turbo-fill" id="breakFill">
                      <div class="turbo-plasma"></div>
                      <div class="turbo-tip"></div>
                    </div>
                  </div>
                </div>
              </div>
            `;
          }
        }
      }
      breakSlot.innerHTML = breakHtml;

      const animCls = animate ? " lessons-anim" : "";
      listEl.innerHTML = `<div class="${animCls}">` + sel.lessons.map((les, idx) => {
        const [startNorm, endNorm] = normalizeLessonTimes(les.start, les.end);
        let state = "future", progressHtml = "", liveBadgeHtml = "";
        if (isToday) {
          const [sh, sm] = startNorm.split(":").map(Number);
          const [eh, em] = endNorm.split(":").map(Number);
          if (!isNaN(sh) && !isNaN(eh)) {
            const sSec = sh * 3600 + sm * 60, eSec = eh * 3600 + em * 60;
            if (nowTotalSec > eSec) state = "past";
            else if (nowTotalSec >= sSec && nowTotalSec <= eSec) {
              state = "current";
              activeLessonMeta = { startSec: sSec, endSec: eSec };
              liveBadgeHtml = `<span class="lesson-live-badge" id="activeLessonTimer">${formatCountdownSec(eSec - nowTotalSec)}</span>`;
              progressHtml = `
                <div class="turbo-bar-outer">
                  <div class="turbo-track">
                    <div class="turbo-fill" id="activeLessonFill">
                      <div class="turbo-plasma"></div>
                      <div class="turbo-tip"></div>
                    </div>
                  </div>
                </div>
              `;
            }
          }
        }
        const marksHtml = (les.marks && les.marks.length)
          ? `<div class="lesson-marks">${les.marks.map(m => `<span class="${markClass(m)}">${escapeHtml(m)}</span>`).join("")}</div>`
          : "";
        return `
          <div class="lesson-card ${state}">
            <div class="lesson-main">
              <div class="lesson-info">
                <div class="lesson-meta">
                  <span class="lesson-num">${idx + 1}</span>
                  <span class="lesson-time">${escapeHtml(startNorm)}–${escapeHtml(endNorm)}</span>
                  ${liveBadgeHtml}
                </div>
                <div class="lesson-subj">${escapeHtml(cleanSubjectJs(les.subject))}</div>
              </div>
              ${marksHtml}
            </div>
            ${progressHtml}
          </div>
        `;
      }).join("") + `</div>`;

      tickScheduleFast(ufa);
    }

    function tickScheduleFast(ufa) {
      if (!appData) return;
      const nowTotalSec = ufa.getHours() * 3600 + ufa.getMinutes() * 60 + ufa.getSeconds();

      // Проверяем, не сменилась ли текущая пара/перемена (перерисовка только в момент смены статуса)
      const schedule = (appData.eljur && appData.eljur.schedule) || {};
      const sel = selectScheduleDay(schedule, ufa);
      const isToday = sel.dateIso === formatIsoDate(ufa);
      const keyNow = computeScheduleStateKey(sel, isToday, nowTotalSec);
      if (keyNow !== lastSchedStructKey) {
        renderScheduleStructure(ufa, false);
        return;
      }

      if (activeLessonMeta) {
        const leftSec = Math.max(0, activeLessonMeta.endSec - nowTotalSec);
        const span = Math.max(60, activeLessonMeta.endSec - activeLessonMeta.startSec);
        const pct = Math.min(100, Math.max(2, ((nowTotalSec - activeLessonMeta.startSec) / span) * 100));
        const pctStr = `${pct.toFixed(1)}%`;
        const timerEl = document.getElementById("activeLessonTimer");
        const fillEl = document.getElementById("activeLessonFill");
        if (timerEl) timerEl.textContent = formatCountdownSec(leftSec);
        if (fillEl) {
          fillEl.style.width = pctStr;
          fillEl.classList.toggle("turbo-fast", leftSec < 300);
        }
      }

      if (activeBreakMeta) {
        const leftSec = Math.max(0, activeBreakMeta.nextStartSec - nowTotalSec);
        const span = Math.max(60, activeBreakMeta.nextStartSec - activeBreakMeta.startRefSec);
        const pct = Math.min(100, Math.max(2, ((nowTotalSec - activeBreakMeta.startRefSec) / span) * 100));
        const pctStr = `${pct.toFixed(1)}%`;
        const timerEl = document.getElementById("breakTimer");
        const fillEl = document.getElementById("breakFill");
        if (timerEl) timerEl.textContent = formatCountdownSec(leftSec);
        if (fillEl) {
          fillEl.style.width = pctStr;
          fillEl.classList.toggle("turbo-fast", leftSec < 300);
        }
      }
    }

    function renderGrades() {
      if (!appData) return;
      const grades = (appData.eljur && appData.eljur.grades) || [];
      document.getElementById("gradesCountBadge").textContent = `${grades.length} предм.`;
      const avgs = grades.map(g => g.avg).filter(v => typeof v === "number");
      const overallEl = document.getElementById("overallAvg");
      if (avgs.length) {
        const overall = avgs.reduce((a, b) => a + b, 0) / avgs.length;
        overallEl.textContent = overall.toFixed(2);
        overallEl.className = `gpa-big ${overall >= 4.5 ? "gpa-green" : overall >= 3.5 ? "gpa-blue" : overall >= 2.5 ? "gpa-amber" : "gpa-red"}`;
      } else {
        overallEl.textContent = "—";
        overallEl.className = "gpa-big";
      }

      let c5 = 0, c4 = 0, c3 = 0;
      for (const g of grades) for (const m of (g.marks || [])) {
        if (m[0] === "5") c5++; else if (m[0] === "4") c4++; else if (m[0] === "3") c3++;
      }
      document.getElementById("gpaStats").innerHTML = `
        <div class="stat-box"><div class="stat-val" style="color:#4ade80">${c5}</div><div class="stat-lbl">пятёрок</div></div>
        <div class="stat-box"><div class="stat-val" style="color:#60a5fa">${c4}</div><div class="stat-lbl">четвёрок</div></div>
        <div class="stat-box"><div class="stat-val" style="color:var(--amber)">${c3}</div><div class="stat-lbl">троек</div></div>
      `;

      const bodyEl = document.getElementById("gradesListBody");
      if (!grades.length) {
        bodyEl.innerHTML = `<div class="empty-state">Оценки пока не загружены из ЭлЖура</div>`;
        return;
      }
      bodyEl.innerHTML = grades.map(g => {
        const avgNum = typeof g.avg === "number" ? g.avg : null;
        const cCls = avgNum !== null ? avgColorClass(avgNum) : "avg-blue";
        const pct = avgNum !== null ? Math.min(100, Math.max(8, Math.round((avgNum / 5) * 100))) : 0;
        const avgBadge = avgNum !== null ? `<span class="sg-avg ${cCls}">${avgNum.toFixed(2)}</span>` : `<span class="chip">—</span>`;
        const finalBadge = g.final ? `<span class="chip crimson">Итог: ${escapeHtml(g.final)}</span>` : "";
        const chipsHtml = (g.marks && g.marks.length)
          ? g.marks.map(m => `<span class="${markClass(m)}">${escapeHtml(m)}</span>`).join("")
          : `<span style="color:var(--muted);font-size:12px;">нет оценок</span>`;
        return `
          <div class="subject-grade-card">
            <div class="sg-top">
              <span class="sg-name">${escapeHtml(cleanSubjectJs(g.subject))}</span>
              <div class="sg-badges">${finalBadge}${avgBadge}</div>
            </div>
            ${avgNum !== null ? `<div class="sg-bar"><div class="sg-bar-fill ${cCls}" style="width:${pct}%"></div></div>` : ""}
            <div class="sg-chips">${chipsHtml}</div>
          </div>
        `;
      }).join("");
    }

    function renderServerData() {
      if (!appData) return;
      const ufa = getUfaNow();
      lastBusStructKey = "";
      lastSchedStructKey = "";
      tickBusFast(ufa);
      renderWeekStrip(ufa);
      renderScheduleStructure(ufa, false);
      renderGrades();
      if (appData.bus_165 && (appData.bus_165.needs_client_sync || !(appData.bus_165.weekdays && appData.bus_165.weekdays.length))) {
        tryClientBusSync();
      }
      const algaObj = appData.alga || {};
      const algaValEl = document.getElementById("algaBalanceVal");
      const algaMetaEl = document.getElementById("algaBalanceMeta");
      if (algaValEl) algaValEl.textContent = algaObj.balance ? algaObj.balance : "— ₽";
      if (algaMetaEl) algaMetaEl.textContent = algaObj.updated_at ? `обновлено в ${algaObj.updated_at}` : "ожидает синхр.";
      const updTime = appData.updated_at || "--:--:--";
      const updDate = appData.updated_date ? ` (${appData.updated_date})` : "";
      document.getElementById("footerUpdated").textContent = `Последнее обновление: ${updTime}${updDate}`;
    }

    function tickAll1s() {
      const ufa = getUfaNow();
      const hh = String(ufa.getHours()).padStart(2, "0");
      const mm = String(ufa.getMinutes()).padStart(2, "0");
      const ss = String(ufa.getSeconds()).padStart(2, "0");
      const dd = String(ufa.getDate()).padStart(2, "0");
      const mo = String(ufa.getMonth() + 1).padStart(2, "0");
      document.getElementById("headerDate").textContent = `${WEEKDAYS_SHORT[ufa.getDay()]}, ${dd}.${mo} • ${hh}:${mm}:${ss}`;

      tickBusFast(ufa);
      tickScheduleFast(ufa);
    }

    async function fetchData(force = false) {
      const btn = document.getElementById("btnRefresh");
      const sonar = document.getElementById("netSonar");
      const status = document.getElementById("netStatus");
      const hdrCandy = document.getElementById("headerCandyLoader");
      btn.classList.add("loading");
      if (hdrCandy) hdrCandy.style.display = "inline-block";
      try {
        const resp = await fetch(`/api/data?force=${force ? 1 : 0}`, { cache: "no-store", credentials: "same-origin" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        appData = data;
        localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
        sonar.classList.remove("offline", "cached");
        if (data.eljur_cached) {
          sonar.classList.add("cached");
          status.textContent = `Кэш сервера • ${data.updated_at || ""}`;
        } else {
          status.textContent = `Онлайн • ${data.updated_at || ""}`;
        }
        renderServerData();
        if (force) showToast("Данные обновлены");
      } catch (err) {
        sonar.classList.remove("cached");
        sonar.classList.add("offline");
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) {
          if (!appData) appData = JSON.parse(saved);
          renderServerData();
          status.textContent = `Офлайн • от ${appData.updated_at || "--:--"}`;
        } else {
          status.textContent = "Нет связи с сервером";
          document.getElementById("lessonsList").innerHTML = `<div class="empty-state">Нет связи с сервером. Нажмите обновить, когда появится интернет.</div>`;
        }
      } finally {
        btn.classList.remove("loading");
        if (hdrCandy && !busSyncPending) hdrCandy.style.display = "none";
      }
    }

    if ("serviceWorker" in navigator) {
      window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
    }

    try {
      const cachedRaw = localStorage.getItem(STORAGE_KEY);
      if (cachedRaw) { appData = JSON.parse(cachedRaw); renderServerData(); }
    } catch (e) {}

    tickAll1s();
    setInterval(tickAll1s, 1000);
    fetchData(false);
  </script>
</body>
</html>
"""


def render_index_html() -> str:
    return (
        INDEX_HTML_TEMPLATE
        .replace("__ALGA_MASK__", ALGA_CARD_MASK)
        .replace("__ALGA_CARD_JSON__", json.dumps(ALGA_CARD_NUMBER))
        .replace("__BUS_2GIS_URL__", BUS_165_2GIS_STOP_URL)
    )


ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#092133"/>
      <stop offset="100%" stop-color="#040D14"/>
    </linearGradient>
    <linearGradient id="ocean" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#00D4FF"/>
      <stop offset="100%" stop-color="#004E7C"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="116" fill="url(#bg)"/>
  <rect x="28" y="28" width="456" height="456" rx="92" fill="none" stroke="url(#ocean)" stroke-width="14"/>
  <path d="M128 192 C192 152, 232 96, 276 58 C268 118, 286 156, 360 192 Z" fill="#00D4FF" fill-opacity="0.22" stroke="#00D4FF" stroke-width="8" stroke-linejoin="round"/>
  <text x="256" y="330" text-anchor="middle" fill="#EEF9FF" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif" font-size="148" font-weight="900" letter-spacing="-4">165</text>
  <text x="256" y="408" text-anchor="middle" fill="#00D4FF" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif" font-size="38" font-weight="900" letter-spacing="4">WINTER OCEAN</text>
</svg>
"""

SW_JS = """const CACHE_NAME = "ufa-pwa-v16";
const APP_SHELL = ["/ufa", "/", "/manifest.json", "/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (url.pathname === "/extension.zip" || url.pathname === "/extension-v1.2.zip" || url.pathname === "/extension-v1.3.zip" || url.pathname === "/extension-v1.4.zip" || url.pathname === "/extension-v1.5.zip" || url.pathname === "/extension-v1.6.zip" || url.pathname === "/extension-v1.7.zip" || url.pathname === "/extension-v1.8.zip") return;

  if (url.pathname === "/api/data") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  event.respondWith(
    caches.match(req).then((cached) => {
      const networkFetch = fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
          }
          return res;
        })
        .catch(() => cached);
      return cached || networkFetch;
    })
  );
});
"""


# ==============================================================================
# АВТОРИЗАЦИЯ И HTTP-ОБРАБОТЧИКИ
# ==============================================================================


def _is_authorized(request: web.Request) -> bool:
    if request.path.rstrip("/") == f"/{SECRET_SLUG}":
        return True
    if request.cookies.get(COOKIE_NAME) == "1":
        return True
    q_key = request.query.get("key", "")
    if q_key == SECRET_SLUG:
        return True
    if LEGACY_KEY and q_key and secrets.compare_digest(q_key, LEGACY_KEY):
        return True
    return False


async def handle_app(request: web.Request) -> web.Response:
    if not _is_authorized(request):
        return web.Response(
            text=f"403 Forbidden: откройте http://{SERVER_IP}:{SERVER_PORT}/{SECRET_SLUG}",
            status=403,
        )
    resp = web.Response(
        text=render_index_html(),
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-cache"},
    )
    resp.set_cookie(COOKIE_NAME, "1", max_age=COOKIE_MAX_AGE, path="/", samesite="Lax")
    return resp


async def handle_api_data(request: web.Request) -> web.Response:
    if not _is_authorized(request):
        return web.json_response({"error": "Forbidden"}, status=403)
    force = request.query.get("force") == "1"
    data = await refresh_all_data(force=force)
    resp = web.json_response(data, headers={"Cache-Control": "no-store"})
    resp.set_cookie(COOKIE_NAME, "1", max_age=COOKIE_MAX_AGE, path="/", samesite="Lax")
    return resp


CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With",
}


async def handle_api_options(request: web.Request) -> web.Response:
    return web.Response(status=204, headers=CORS_HEADERS)


async def handle_api_alga_sync(request: web.Request) -> web.Response:
    """Принимает {"balance": "..."} от браузерного расширения и сохраняет в alga_balance.json (вне app/)."""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400, headers=CORS_HEADERS)

    raw_bal = str((body or {}).get("balance") or "").strip() if isinstance(body, dict) else ""
    if not raw_bal or len(raw_bal) > 40:
        return web.json_response({"ok": False, "error": "Поле balance обязательно"}, status=400, headers=CORS_HEADERS)

    dt = now_ufa()
    alga_state = {
        "balance": raw_bal,
        "updated_ts": dt.timestamp(),
        "updated_at": dt.strftime("%H:%M"),
        "updated_date": dt.strftime("%d.%m.%Y"),
    }
    save_json(ALGA_BALANCE_FILE, alga_state)
    logger.info("[ALGA] Синхронизирован баланс: %s", raw_bal)
    return web.json_response({"ok": True, "alga": alga_state}, headers=CORS_HEADERS)


async def handle_api_bus_sync(request: web.Request) -> web.Response:
    """Принимает расписание №165 от расширения/клиента и сохраняет в bus_165_custom.json (вне app/)."""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400, headers=CORS_HEADERS)

    raw_wd = body.get("weekdays") if isinstance(body, dict) else None
    raw_we = body.get("weekends") if isinstance(body, dict) else None
    if not isinstance(raw_wd, list):
        raw_wd = body.get("times") if isinstance(body, dict) and isinstance(body.get("times"), list) else []
    if not isinstance(raw_we, list):
        raw_we = raw_wd

    src_name = str(body.get("source") or "client_sync") if isinstance(body, dict) else "client_sync"
    if src_name not in ("client_sync", "2gis_extension", "manual_edit"):
        src_name = "client_sync"

    wd = _normalize_hhmm_list(raw_wd, offset_min=0)
    we = _normalize_hhmm_list(raw_we, offset_min=0) or wd
    if len(wd) < 4:
        return web.json_response(
            {"ok": False, "error": "Недостаточно валидных рейсов HH:MM"},
            status=400,
            headers=CORS_HEADERS,
        )

    merged_mode = False
    incoming_count = len(wd)
    async with BUS_LOCK:
        if src_name != "manual_edit" and len(wd) < 24:
            existing_custom = load_custom_bus_165()
            base_wd = (
                existing_custom.get("weekdays")
                if existing_custom and _is_valid_bus_schedule(existing_custom.get("weekdays"))
                else list(DEFAULT_BUS_165_WEEKDAYS)
            )
            base_we = (
                existing_custom.get("weekends")
                if existing_custom and _is_valid_bus_schedule(existing_custom.get("weekends"))
                else list(DEFAULT_BUS_165_WEEKENDS)
            )
            wd = _merge_bus_schedule(base_wd, wd)
            we = _merge_bus_schedule(base_we, we)
            merged_mode = True

        dt = now_ufa()
        bus_state = {
            "weekdays": wd,
            "weekends": we,
            "source": src_name,
            "source_label": _bus_source_label(src_name),
            "updated_ts": dt.timestamp(),
            "updated_at": dt.strftime("%H:%M"),
            "updated_date": dt.strftime("%d.%m.%Y"),
            "stop_name": "Детская библиотека",
            "stop_address": "ул. Первомайская, Уфа",
            "station_id": BUS_165_STATION_ID,
            "station_url": BUS_165_2GIS_STOP_URL,
            "needs_client_sync": False,
            "error": None,
        }
        save_json(BUS_CUSTOM_FILE, bus_state)
        cache = load_json(CACHE_FILE, {})
        cache["bus_165"] = bus_state
        save_json(CACHE_FILE, cache)

    logger.info(
        "[BUS-165] Сохранено расписание в %s (merged=%s, incoming=%d, total_wd=%d, total_we=%d)",
        BUS_CUSTOM_FILE.name,
        merged_mode,
        incoming_count,
        len(wd),
        len(we),
    )
    return web.json_response(
        {"ok": True, "merged": merged_mode, "synced_count": incoming_count, "bus_165": bus_state},
        headers=CORS_HEADERS,
    )


async def handle_extension_zip(request: web.Request) -> web.Response:
    """На лету упаковывает browser_extension/ в ZIP-архив для скачивания в один клик."""
    if not EXTENSION_DIR.is_dir():
        return web.Response(text="Папка browser_extension не найдена", status=404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(EXTENSION_DIR.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(EXTENSION_DIR)
                zf.write(file_path, arcname=str(rel))
    return web.Response(
        body=buf.getvalue(),
        content_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="extension-v1.8.zip"',
            "Cache-Control": "no-store, no-cache",
        },
    )


async def handle_webhook_update(request: web.Request) -> web.Response:
    """Секретный эндпоинт для мгновенного пулла и рестарта: /webhook/update?key=..."""
    if not UPDATE_WEBHOOK_KEY:
        return web.json_response(
            {"ok": False, "error": "UPDATE_WEBHOOK_KEY не задан в переменных окружения"},
            status=503,
        )
    provided_key = (
        request.query.get("key")
        or request.headers.get("X-Update-Key")
        or ""
    ).strip()
    if not provided_key or not secrets.compare_digest(provided_key, UPDATE_WEBHOOK_KEY):
        return web.json_response({"ok": False, "error": "Forbidden"}, status=403)

    if BOOTSTRAP_MODE:
        asyncio.create_task(_graceful_restart(request.app, delay=0.6, exit_code=42))
        return web.json_response({
            "ok": True,
            "updated": True,
            "mode": "bootstrap",
            "restarting": True,
            "message": "Запущено обновление через загрузчик GitHub API",
        })

    try:
        result = await check_and_apply_update(request.app, trigger="webhook")
        return web.json_response(result)
    except Exception as exc:
        logger.error("[AUTO-UPDATE] Ошибка webhook-обновления: %s", exc)
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_manifest(request: web.Request) -> web.Response:
    manifest = {
        "name": "Уфа 165 • Cozy Winter Ocean",
        "short_name": "Уфа 165",
        "start_url": f"/{SECRET_SLUG}",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#040D14",
        "theme_color": "#040D14",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    }
    return web.json_response(manifest)


async def handle_icon(request: web.Request) -> web.Response:
    return web.Response(
        text=ICON_SVG,
        content_type="image/svg+xml",
        charset="utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def handle_sw(request: web.Request) -> web.Response:
    return web.Response(
        text=SW_JS,
        content_type="application/javascript",
        charset="utf-8",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache",
        },
    )


async def on_startup(app: web.Application) -> None:
    _cleanup_broken_bus_files()
    app["bg_task"] = asyncio.create_task(background_updater())
    app["auto_update_task"] = asyncio.create_task(auto_updater(app))
    logger.info("=" * 60)
    logger.info("PWA-СЕРВЕР v16 (COZY WINTER OCEAN + FLUFFY SNOW + EXTENSION v1.8.0) ЗАПУЩЕН!")
    logger.info("Откройте в браузере: http://%s:%s/%s", SERVER_IP, SERVER_PORT, SECRET_SLUG)
    logger.info("=" * 60)


async def on_cleanup(app: web.Application) -> None:
    for key in ("bg_task", "auto_update_task"):
        task = app.get(key)
        if task and not task.done():
            task.cancel()


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", handle_app)
    app.router.add_get(f"/{SECRET_SLUG}", handle_app)
    app.router.add_get(f"/{SECRET_SLUG}/", handle_app)
    app.router.add_get("/api/data", handle_api_data)
    app.router.add_options("/api/alga/sync", handle_api_options)
    app.router.add_post("/api/alga/sync", handle_api_alga_sync)
    app.router.add_options("/api/bus/sync", handle_api_options)
    app.router.add_post("/api/bus/sync", handle_api_bus_sync)
    app.router.add_get("/extension-v1.8.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.7.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.6.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.5.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.4.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.3.zip", handle_extension_zip)
    app.router.add_get("/extension-v1.2.zip", handle_extension_zip)
    app.router.add_get("/extension.zip", handle_extension_zip)
    app.router.add_get("/webhook/update", handle_webhook_update)
    app.router.add_post("/webhook/update", handle_webhook_update)
    app.router.add_get("/manifest.json", handle_manifest)
    app.router.add_get("/icon.svg", handle_icon)
    app.router.add_get("/sw.js", handle_sw)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host=SERVER_HOST, port=SERVER_PORT)
