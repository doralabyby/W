import asyncio
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
from typing import Any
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

# Автобус №165 (Детская библиотека -> Дорогино, строго UTC+5)
BUS_165_SCHEDULE = [
    "07:33", "08:03", "08:28", "08:53", "09:18", "09:43",
    "10:08", "10:38", "11:08", "11:38", "12:08", "12:38",
    "13:08", "13:33", "14:03", "14:33", "15:03", "15:33",
    "16:03", "16:33", "16:58", "17:18", "17:38", "17:58",
    "18:18", "18:38", "18:58", "19:23", "19:48", "20:18",
    "20:48", "21:23",
]
BUS_165_2GIS_URL = "https://2gis.ru/ufa/route/2393143076755373"

# Карта «Алга» (только ручной учёт, номер из ENV)
ALGA_CARD_NUMBER = os.getenv("ALGA_CARD_NUMBER", "").strip()
ALGA_CARD_MASK = (
    f"•••• {ALGA_CARD_NUMBER[-4:]}" if len(ALGA_CARD_NUMBER) >= 4 else "•••• ----"
)
ALGA_BALANCE_URL = "https://alga-card.ru/balance/"

# Автообновление из GitHub
GIT_REMOTE = os.getenv("GIT_REMOTE", "origin").strip() or "origin"
GIT_BRANCH = os.getenv("GIT_BRANCH", "main").strip() or "main"
AUTO_UPDATE_INTERVAL = max(15, int(os.getenv("AUTO_UPDATE_INTERVAL", "45")))
UPDATE_WEBHOOK_KEY = os.getenv("UPDATE_WEBHOOK_KEY", "").strip()

# Локальные файлы состояния (вне папки app/ при запуске через загрузчик)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR.parent if BOOTSTRAP_MODE else BASE_DIR
CONFIG_FILE = DATA_DIR / "config.json"
CACHE_FILE = DATA_DIR / "cache.json"
ALGA_STATE_FILE = DATA_DIR / "alga_state.json"

ELJUR_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=7)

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
    1: ("08:30", "10:05"),
    2: ("10:15", "11:50"),
    3: ("12:20", "13:55"),
    4: ("14:05", "15:40"),
    5: ("15:50", "17:25"),
    6: ("17:35", "19:10"),
    7: ("19:20", "20:55"),
}

# Регулярка для очистки дублирующегося времени/номера пары в начале названия предмета
LEADING_TIME_OR_NUM_RE = re.compile(
    r"^\s*(?:"
    r"(?:№\s*)?\d{1,2}\s*[.)]\s*"
    r"|"
    r"[\(\[]?\d{1,2}[:.]\d{2}\s*(?:[-–—−]\s*\d{1,2}[:.]\d{2})?[\)\]]?\s*(?:[-–—−:·•|]\s*)?"
    r")+"
)
TIME_RANGE_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*[-–—−]\s*(\d{1,2})[:.](\d{2})\b")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("ufa_pwa")

REFRESH_LOCK = asyncio.Lock()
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


def load_alga_state() -> dict[str, Any]:
    raw = load_json(ALGA_STATE_FILE, {})
    if not isinstance(raw, dict):
        raw = {}
    bal = raw.get("balance")
    fare = raw.get("fare", 34)
    try:
        bal = round(float(bal), 2) if bal is not None else None
    except (TypeError, ValueError):
        bal = None
    try:
        fare = round(float(fare), 2)
        if fare <= 0:
            fare = 34
    except (TypeError, ValueError):
        fare = 34
    return {
        "balance": bal,
        "fare": fare,
        "updated_at": raw.get("updated_at"),
        "updated_ts": float(raw.get("updated_ts") or 0),
    }


def save_alga_state_file(balance: float | None, fare: float, updated_at: str | None = None) -> dict[str, Any]:
    dt = now_ufa()
    state = {
        "balance": round(float(balance), 2) if balance is not None else None,
        "fare": round(float(fare), 2) if fare and float(fare) > 0 else 34,
        "updated_at": updated_at or dt.strftime("%H:%M"),
        "updated_ts": dt.timestamp(),
    }
    save_json(ALGA_STATE_FILE, state)
    return state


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
# ПАРСИНГ ЭЛЖУР (РАСПИСАНИЕ И ОЦЕНКИ)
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
                num_el = node.select_one(
                    ".dnevnik-lesson__number, .schedule__number, .lesson-num"
                )
                num_match = re.search(
                    r"\b([1-8])\b",
                    num_el.get_text(strip=True) if num_el else "",
                )
                pair_num = int(num_match.group(1)) if num_match else idx
                start_t, end_t = DEFAULT_BELLS.get(pair_num, ("00:00", "00:00"))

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

    def _add_grade_entry(subject_raw: str, marks: list[str], avg_val: float | None, final_val: str | None = None) -> None:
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

    # 1. Классические HTML-таблицы ЭлЖура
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

    # 2. Фоллбэк для div-сетки оценок (новый интерфейс ЭлЖура)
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
# ОБНОВЛЕНИЕ И КЭШИРОВАНИЕ ДАННЫХ (БЕЗ АВТОЗАГРУЗКИ АЛГИ)
# ==============================================================================


def _sanitize_cached_schedule(eljur_data: dict[str, Any]) -> dict[str, Any]:
    """Очищает названия предметов даже в старом cache.json при чтении."""
    sched = eljur_data.get("schedule")
    if isinstance(sched, dict):
        for lessons in sched.values():
            if isinstance(lessons, list):
                for les in lessons:
                    if isinstance(les, dict) and "subject" in les:
                        les["subject"] = clean_subject_name(les["subject"])
    return eljur_data


async def refresh_all_data(force: bool = False) -> dict[str, Any]:
    async with REFRESH_LOCK:
        cache = load_json(CACHE_FILE, {})
        dt = now_ufa()
        alga_state = load_alga_state()

        if not force and cache.get("updated_ts"):
            if (dt.timestamp() - float(cache["updated_ts"])) < 180:
                eljur_cached_data = _sanitize_cached_schedule(
                    cache.get("eljur") or {"schedule": {}, "grades": []}
                )
                return {
                    "eljur": eljur_cached_data,
                    "eljur_cached": bool(cache.get("eljur_error")),
                    "eljur_error": cache.get("eljur_error"),
                    "alga_state": alga_state,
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
            "eljur_cached": eljur_cached,
            "eljur_error": eljur_error,
            "alga_state": alga_state,
            "updated_at": updated_at,
            "updated_date": updated_date,
        }


async def background_updater() -> None:
    while True:
        try:
            await refresh_all_data(force=True)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Ошибка фонового обновления: %s", exc)
        await asyncio.sleep(600)


# ==============================================================================
# HTML / PWA ИНТЕРФЕЙС (v5 — CRIMSON APEX × SHARK TURBO)
# ==============================================================================

INDEX_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover" />
  <meta name="theme-color" content="#090708" />
  <meta name="mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <title>Уфа 165 • Crimson Apex</title>
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" type="image/svg+xml" href="/icon.svg" />
  <link rel="apple-touch-icon" href="/icon.svg" />
  <style>
    :root {
      --bg: #090708;
      --card: #120E10;
      --card-elevated: #1A1316;
      --border: rgba(255, 30, 39, 0.35);
      --border-soft: rgba(255, 30, 39, 0.18);
      --crimson: #FF1E27;
      --crimson-dark: #6B000D;
      --crimson-glow: rgba(255, 30, 39, 0.42);
      --crimson-soft: rgba(255, 30, 39, 0.15);
      --text: #F8F5F6;
      --text-soft: #D6C7CB;
      --muted: #937E84;
      --green: #22C55E;
      --green-soft: rgba(34, 197, 94, 0.16);
      --blue: #38BDF8;
      --blue-soft: rgba(56, 189, 248, 0.16);
      --amber: #FBBF24;
      --amber-soft: rgba(251, 191, 36, 0.16);
      --nav-height: 74px;
    }

    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }

    html, body {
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
        radial-gradient(circle at 10% 0%, rgba(255, 30, 39, 0.15) 0%, transparent 40%),
        radial-gradient(circle at 92% 16%, rgba(107, 0, 13, 0.22) 0%, transparent 42%),
        repeating-linear-gradient(
          -45deg,
          rgba(255, 255, 255, 0.014) 0px,
          rgba(255, 255, 255, 0.014) 2px,
          transparent 2px,
          transparent 8px
        );
      background-attachment: fixed;
    }

    /* Водяной знак акулы на фоне */
    .shark-watermark {
      position: fixed;
      right: -34px;
      bottom: 84px;
      width: 310px;
      height: 180px;
      opacity: 0.055;
      pointer-events: none;
      z-index: 0;
      filter: drop-shadow(0 0 18px rgba(255, 30, 39, 0.35));
    }

    .app-shell {
      position: relative;
      z-index: 1;
      max-width: 520px;
      margin: 0 auto;
      padding: calc(14px + env(safe-area-inset-top, 0px)) 14px calc(var(--nav-height) + 26px + env(safe-area-inset-bottom, 0px));
    }

    /* TOPBAR */
    .topbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 16px;
      padding: 2px;
    }

    .brand-row {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .shark-emblem {
      width: 40px;
      height: 40px;
      border-radius: 6px 14px 6px 14px;
      background: linear-gradient(145deg, rgba(255, 30, 39, 0.2), rgba(18, 14, 16, 0.95));
      border: 1px solid var(--border);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 0 18px -4px var(--crimson-glow);
    }

    .shark-emblem svg {
      filter: drop-shadow(0 0 6px rgba(255, 30, 39, 0.85));
    }

    .brand-date {
      font-size: 19px;
      font-weight: 900;
      letter-spacing: -0.4px;
      color: #fff;
      font-variant-numeric: tabular-nums;
      text-transform: uppercase;
    }

    .status-line {
      margin-top: 2px;
      display: flex;
      align-items: center;
      gap: 7px;
      font-size: 11.5px;
      color: var(--muted);
      font-weight: 600;
    }

    .pulse-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--crimson);
      box-shadow: 0 0 10px var(--crimson);
      flex-shrink: 0;
    }
    .pulse-dot.cached { background: var(--amber); box-shadow: 0 0 10px var(--amber); }
    .pulse-dot.offline { background: #64748b; box-shadow: none; }

    .icon-btn {
      width: 42px;
      height: 42px;
      border-radius: 6px 14px 6px 14px;
      border: 1px solid var(--border);
      background: linear-gradient(145deg, rgba(255, 30, 39, 0.14), rgba(18, 14, 16, 0.95));
      color: #fff;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      transition: transform 0.14s ease, box-shadow 0.2s;
      flex-shrink: 0;
    }
    .icon-btn:active { transform: scale(0.92); box-shadow: 0 0 16px var(--crimson-glow); }
    .icon-btn.loading svg { animation: spin 0.75s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* CARDS — SHARK FIN CHAMFERED STYLE */
    .card {
      position: relative;
      background: linear-gradient(160deg, #181114 0%, var(--card) 58%, #0E0A0C 100%);
      border: 1px solid var(--border);
      border-radius: 6px 22px 6px 22px;
      padding: 16px;
      margin-bottom: 14px;
      box-shadow: 0 14px 32px -18px rgba(0, 0, 0, 0.9), inset 0 1px 0 rgba(255, 30, 39, 0.16);
      overflow: hidden;
    }

    .card::before {
      content: "";
      position: absolute;
      top: 0;
      left: 0;
      width: 72px;
      height: 2px;
      background: linear-gradient(90deg, var(--crimson), transparent);
      pointer-events: none;
    }

    /* Полосы скорости в карточке автобуса 165 */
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

    /* Три красные «жаберные» насечки в углу карточки Алга */
    .alga-gills {
      position: absolute;
      top: 10px;
      right: 12px;
      display: flex;
      gap: 4px;
      pointer-events: none;
      opacity: 0.85;
    }
    .alga-gills span {
      display: block;
      width: 3px;
      height: 18px;
      background: linear-gradient(180deg, var(--crimson), var(--crimson-dark));
      transform: skewX(-24deg);
      border-radius: 2px;
      box-shadow: 0 0 8px rgba(255, 30, 39, 0.65);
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
    .card-label svg { color: var(--crimson); flex-shrink: 0; }

    .chip {
      font-size: 11px;
      font-weight: 800;
      padding: 4px 10px;
      border-radius: 4px 10px 4px 10px;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.1);
      color: var(--text-soft);
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }
    .chip.crimson {
      background: var(--crimson-soft);
      border-color: rgba(255, 30, 39, 0.45);
      color: #ff6b72;
    }

    /* TURBO ANIMATED RED PROGRESS BAR (LEFT -> RIGHT) */
    .turbo-track {
      position: relative;
      height: 9px;
      border-radius: 3px 8px 3px 8px;
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(255, 30, 39, 0.22);
      overflow: hidden;
    }

    .turbo-fill {
      position: relative;
      height: 100%;
      width: 0%;
      border-radius: 2px 7px 2px 7px;
      background: linear-gradient(90deg, #6B000D 0%, #B80018 55%, #FF1E27 100%);
      box-shadow: 0 0 16px rgba(255, 30, 39, 0.65);
      transition: width 0.5s linear;
      overflow: hidden;
    }

    /* Бегущие слева направо диагональные турбо-штрихи */
    .turbo-fill::before {
      content: "";
      position: absolute;
      inset: 0;
      background-image: repeating-linear-gradient(
        -55deg,
        rgba(255, 255, 255, 0.0) 0px,
        rgba(255, 255, 255, 0.0) 7px,
        rgba(255, 190, 194, 0.36) 7px,
        rgba(255, 190, 194, 0.36) 13px
      );
      background-size: 26px 26px;
      animation: turboStripes 1.35s linear infinite;
    }

    /* Плазменный импульс слева направо + яркий блик на кончике */
    .turbo-plasma {
      position: absolute;
      inset: 0;
      background: linear-gradient(
        90deg,
        transparent 0%,
        rgba(255, 120, 128, 0.15) 35%,
        rgba(255, 255, 255, 0.68) 50%,
        rgba(255, 120, 128, 0.15) 65%,
        transparent 100%
      );
      transform: translateX(-100%);
      animation: plasmaSweep 1.8s ease-in-out infinite;
    }

    .turbo-tip {
      position: absolute;
      top: 0;
      right: 0;
      width: 6px;
      height: 100%;
      background: #fff;
      box-shadow: 0 0 10px 2px #FF1E27, 0 0 4px #fff;
      border-radius: 0 4px 4px 0;
    }

    .turbo-fill.turbo-fast {
      box-shadow: 0 0 22px rgba(255, 30, 39, 0.95);
    }
    .turbo-fill.turbo-fast::before {
      animation-duration: 0.45s;
    }
    .turbo-fill.turbo-fast .turbo-plasma {
      animation-duration: 0.72s;
    }

    @keyframes turboStripes {
      0% { background-position: 0 0; }
      100% { background-position: 26px 0; }
    }

    @keyframes plasmaSweep {
      0% { transform: translateX(-110%); }
      100% { transform: translateX(120%); }
    }

    /* BUS 165 */
    .route-banner {
      font-size: 11px;
      font-weight: 900;
      letter-spacing: 1px;
      color: var(--crimson);
      text-transform: uppercase;
      margin-bottom: 8px;
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .bus-hero {
      position: relative;
      z-index: 2;
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 12px;
    }

    .bus-caption { font-size: 11.5px; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; }

    .bus-next-time {
      font-size: 46px;
      font-weight: 900;
      letter-spacing: -1.8px;
      line-height: 0.95;
      color: #fff;
      font-variant-numeric: tabular-nums;
      text-shadow: 0 0 24px rgba(255, 30, 39, 0.28);
    }

    .bus-countdown-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 9px 13px;
      border-radius: 5px 14px 5px 14px;
      background: linear-gradient(135deg, rgba(255, 30, 39, 0.24), rgba(107, 0, 13, 0.45));
      border: 1px solid rgba(255, 30, 39, 0.55);
      color: #fff;
      font-size: 15px;
      font-weight: 900;
      font-variant-numeric: tabular-nums;
      box-shadow: 0 0 22px -6px rgba(255, 30, 39, 0.75);
      white-space: nowrap;
    }

    .bus-countdown-pill.soon {
      background: linear-gradient(135deg, #FF1E27, #990012);
      border-color: #ff6b72;
      box-shadow: 0 0 24px -2px rgba(255, 30, 39, 0.95);
      animation: urgentPulse 1.1s ease-in-out infinite;
    }

    .bus-countdown-pill.done {
      background: rgba(255, 255, 255, 0.05);
      border-color: rgba(255, 255, 255, 0.12);
      color: var(--muted);
      box-shadow: none;
    }

    @keyframes urgentPulse {
      0%, 100% { transform: scale(1); }
      50% { transform: scale(1.03); }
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
      border-radius: 5px 12px 5px 12px;
      padding: 9px 11px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-variant-numeric: tabular-nums;
    }
    .bus-mini-time { font-size: 16px; font-weight: 900; color: #fff; }
    .bus-mini-in { font-size: 11.5px; color: #ff7b80; font-weight: 700; }

    .btn-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 10px 12px;
      border-radius: 5px 13px 5px 13px;
      border: 1px solid var(--border);
      background: var(--card-elevated);
      color: var(--text);
      text-decoration: none;
      font-size: 13px;
      font-weight: 800;
      cursor: pointer;
      transition: transform 0.12s ease, box-shadow 0.2s;
    }
    .btn:active { transform: scale(0.96); }
    .btn.primary {
      background: linear-gradient(135deg, #FF1E27 0%, #8C0010 100%);
      border-color: rgba(255, 110, 116, 0.65);
      color: #fff;
      box-shadow: 0 6px 20px -8px rgba(255, 30, 39, 0.85);
    }

    /* ALGA */
    .alga-top {
      position: relative;
      z-index: 2;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 12px;
    }

    .alga-balance-btn {
      background: transparent;
      border: none;
      padding: 2px 4px;
      margin: -2px -4px;
      border-radius: 10px;
      color: #fff;
      text-align: left;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .alga-balance-btn:active { background: rgba(255, 30, 39, 0.1); }
    .alga-amount {
      font-size: 34px;
      font-weight: 900;
      letter-spacing: -1px;
      font-variant-numeric: tabular-nums;
      line-height: 1;
    }
    .alga-edit-hint { font-size: 11px; color: var(--muted); font-weight: 600; }

    .alga-quick-col {
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 6px;
    }
    .alga-tariff-link {
      background: transparent;
      border: none;
      color: var(--muted);
      font-size: 11px;
      font-weight: 700;
      padding: 2px 4px;
      cursor: pointer;
      text-decoration: underline;
      text-decoration-color: rgba(255, 30, 39, 0.45);
      text-underline-offset: 2px;
    }

    /* SCHEDULE */
    .seg {
      display: inline-flex;
      background: #090708;
      border: 1px solid var(--border-soft);
      padding: 3px;
      border-radius: 6px 12px 6px 12px;
      gap: 2px;
    }
    .seg button {
      background: transparent;
      border: none;
      color: var(--muted);
      font-size: 11.5px;
      font-weight: 800;
      padding: 6px 9px;
      border-radius: 4px 9px 4px 9px;
      cursor: pointer;
    }
    .seg button.active {
      background: linear-gradient(135deg, #FF1E27, #8A0010);
      color: #fff;
      box-shadow: 0 4px 12px -4px rgba(255, 30, 39, 0.85);
    }

    .day-banner {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 11px;
      flex-wrap: wrap;
    }
    .day-label { font-size: 15px; font-weight: 800; color: #fff; }

    /* Плашка перемены / до начала пары */
    .break-banner {
      background: linear-gradient(135deg, rgba(255, 30, 39, 0.14), rgba(26, 19, 22, 0.92));
      border: 1px solid rgba(255, 30, 39, 0.42);
      border-radius: 5px 14px 5px 14px;
      padding: 11px 12px;
      margin-bottom: 10px;
    }
    .break-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 7px;
    }
    .break-title {
      font-size: 12px;
      font-weight: 800;
      color: var(--text-soft);
      text-transform: uppercase;
      letter-spacing: 0.4px;
    }
    .break-timer {
      font-size: 13.5px;
      font-weight: 900;
      color: #ff6b72;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }

    .lesson-card {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding: 12px 13px;
      border-radius: 5px 14px 5px 14px;
      background: var(--card-elevated);
      border: 1px solid rgba(255, 255, 255, 0.07);
      margin-bottom: 8px;
    }
    .lesson-card:last-child { margin-bottom: 0; }
    .lesson-card.past { opacity: 0.42; }
    .lesson-card.past .lesson-subj {
      text-decoration: line-through;
      text-decoration-color: rgba(255, 30, 39, 0.55);
    }
    .lesson-card.current {
      background: linear-gradient(145deg, rgba(255, 30, 39, 0.16), #171013);
      border-color: rgba(255, 30, 39, 0.65);
      box-shadow: 0 0 24px -10px rgba(255, 30, 39, 0.65);
    }

    .lesson-main { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .lesson-info { min-width: 0; flex: 1; }
    .lesson-meta { display: flex; align-items: center; gap: 7px; margin-bottom: 3px; }
    .lesson-num {
      width: 21px;
      height: 21px;
      border-radius: 4px 8px 4px 8px;
      background: rgba(255, 255, 255, 0.08);
      color: var(--muted);
      font-size: 11px;
      font-weight: 900;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      font-variant-numeric: tabular-nums;
    }
    .lesson-card.current .lesson-num { background: var(--crimson); color: #fff; }
    .lesson-time { font-size: 12px; font-weight: 800; color: var(--muted); font-variant-numeric: tabular-nums; }
    .lesson-card.current .lesson-time { color: #ff8085; }
    .lesson-live-badge {
      font-size: 11px;
      font-weight: 900;
      color: #fff;
      background: linear-gradient(135deg, #FF1E27, #8A0010);
      padding: 2px 8px;
      border-radius: 4px 8px 4px 8px;
      margin-left: auto;
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      box-shadow: 0 0 12px -2px rgba(255, 30, 39, 0.75);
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
    .mark-4 { background: var(--blue-soft); color: #60a5fa; border: 1px solid rgba(56, 189, 248, 0.35); }
    .mark-3 { background: var(--amber-soft); color: #fbbf24; border: 1px solid rgba(251, 191, 36, 0.35); }
    .mark-2 { background: var(--crimson-soft); color: #ff5c63; border: 1px solid rgba(255, 30, 39, 0.45); }

    /* GRADES VIEW */
    .gpa-hero { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
    .gpa-big { font-size: 48px; font-weight: 900; letter-spacing: -1.8px; line-height: 1; font-variant-numeric: tabular-nums; }
    .gpa-green { color: #4ade80; }
    .gpa-blue { color: #60a5fa; }
    .gpa-amber { color: var(--amber); }
    .gpa-red { color: var(--crimson); }
    .gpa-stats { display: flex; gap: 7px; flex-wrap: wrap; justify-content: flex-end; }
    .stat-box {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 5px 12px 5px 12px;
      padding: 8px 10px;
      text-align: center;
      min-width: 56px;
    }
    .stat-val { font-size: 17px; font-weight: 900; font-variant-numeric: tabular-nums; }
    .stat-lbl { font-size: 10px; color: var(--muted); font-weight: 700; text-transform: uppercase; }

    .subject-grade-card {
      background: var(--card-elevated);
      border: 1px solid var(--border-soft);
      border-radius: 5px 14px 5px 14px;
      padding: 13px;
      margin-bottom: 9px;
    }
    .subject-grade-card:last-child { margin-bottom: 0; }
    .sg-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
    .sg-name { font-size: 14.5px; font-weight: 800; color: var(--text); }
    .sg-badges { display: flex; align-items: center; gap: 6px; }
    .sg-avg { font-size: 13px; font-weight: 900; padding: 3px 9px; border-radius: 4px 9px 4px 9px; font-variant-numeric: tabular-nums; white-space: nowrap; }
    .sg-avg.avg-green { background: var(--green-soft); color: #4ade80; }
    .sg-avg.avg-blue { background: var(--blue-soft); color: #60a5fa; }
    .sg-avg.avg-amber { background: var(--amber-soft); color: var(--amber); }
    .sg-avg.avg-red { background: var(--crimson-soft); color: #ff5c63; }
    .sg-bar { height: 5px; border-radius: 999px; background: rgba(255, 255, 255, 0.06); overflow: hidden; margin-bottom: 9px; }
    .sg-bar-fill { height: 100%; border-radius: 999px; }
    .sg-bar-fill.avg-green { background: linear-gradient(90deg, #16a34a, #4ade80); }
    .sg-bar-fill.avg-blue { background: linear-gradient(90deg, #2563eb, #38bdf8); }
    .sg-bar-fill.avg-amber { background: linear-gradient(90deg, #d97706, #fbbf24); }
    .sg-bar-fill.avg-red { background: linear-gradient(90deg, #6B000D, #FF1E27); }
    .sg-chips { display: flex; flex-wrap: wrap; gap: 6px; }

    /* BUS GRID */
    .bus-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
    .bus-cell {
      text-align: center; padding: 10px 4px; border-radius: 5px 11px 5px 11px;
      background: var(--card-elevated); border: 1px solid rgba(255, 255, 255, 0.07);
      font-size: 14px; font-weight: 800; font-variant-numeric: tabular-nums; color: var(--text);
    }
    .bus-cell.past { opacity: 0.32; text-decoration: line-through; }
    .bus-cell.next {
      background: linear-gradient(135deg, rgba(255, 30, 39, 0.28), rgba(107, 0, 13, 0.55));
      border-color: var(--crimson);
      color: #fff;
      box-shadow: 0 0 18px -4px rgba(255, 30, 39, 0.85);
    }

    /* TABS & BOTTOM NAV */
    .view-panel { display: none; animation: fadeSlide 0.2s ease; }
    .view-panel.active { display: block; }
    @keyframes fadeSlide { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: translateY(0); } }

    .bottom-nav {
      position: fixed; left: 50%; bottom: calc(10px + env(safe-area-inset-bottom, 0px)); transform: translateX(-50%);
      width: calc(100% - 24px); max-width: 496px;
      background: rgba(18, 14, 16, 0.94);
      border: 1px solid var(--border);
      border-radius: 8px 22px 8px 22px;
      padding: 6px;
      display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px;
      backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.85), 0 0 24px -12px rgba(255, 30, 39, 0.55);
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
      background: linear-gradient(135deg, rgba(255, 30, 39, 0.26), rgba(107, 0, 13, 0.45));
      color: #fff;
      box-shadow: inset 0 0 0 1px rgba(255, 30, 39, 0.45);
    }
    .nav-item.active svg { color: var(--crimson); filter: drop-shadow(0 0 6px rgba(255, 30, 39, 0.8)); }

    /* BOTTOM SHEET */
    .sheet-backdrop {
      position: fixed; inset: 0; background: rgba(5, 3, 4, 0.82); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px);
      opacity: 0; pointer-events: none; transition: opacity 0.24s ease; display: flex; align-items: flex-end; justify-content: center;
      z-index: 100; padding: 0 8px calc(8px + env(safe-area-inset-bottom, 0px));
    }
    .sheet-backdrop.open { opacity: 1; pointer-events: auto; }
    .sheet {
      width: 100%; max-width: 520px; max-height: 84vh; background: var(--card); border: 1px solid var(--border);
      border-radius: 10px 26px 10px 26px; display: flex; flex-direction: column; overflow: hidden;
      transform: translateY(105%); transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1);
      box-shadow: 0 -18px 50px rgba(0, 0, 0, 0.85);
    }
    .sheet-backdrop.open .sheet { transform: translateY(0); }
    .sheet-handle { width: 42px; height: 4px; border-radius: 999px; background: rgba(255, 30, 39, 0.5); margin: 10px auto 4px; flex-shrink: 0; }
    .sheet-head { padding: 8px 18px 14px; border-bottom: 1px solid var(--border-soft); display: flex; justify-content: space-between; align-items: center; font-size: 15px; font-weight: 900; text-transform: uppercase; letter-spacing: 0.4px; }
    .sheet-close { width: 32px; height: 32px; border-radius: 50%; border: 1px solid var(--border); background: var(--card-elevated); color: var(--text); font-size: 15px; cursor: pointer; }
    .sheet-body { padding: 16px 18px 20px; overflow-y: auto; }

    .input-group { margin-bottom: 14px; }
    .input-label { display: block; font-size: 12px; font-weight: 800; color: var(--muted); margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.4px; }
    .num-input { width: 100%; padding: 13px 14px; border-radius: 5px 14px 5px 14px; border: 1px solid var(--border); background: #090708; color: #fff; font-size: 22px; font-weight: 900; font-variant-numeric: tabular-nums; outline: none; }
    .num-input:focus { border-color: var(--crimson); box-shadow: 0 0 0 3px rgba(255, 30, 39, 0.22); }
    .quick-presets { display: flex; gap: 7px; flex-wrap: wrap; margin-top: 8px; }
    .preset-btn { background: var(--card-elevated); border: 1px solid var(--border-soft); color: var(--text-soft); border-radius: 4px 9px 4px 9px; padding: 6px 10px; font-size: 12px; font-weight: 800; cursor: pointer; }

    .skeleton { height: 58px; border-radius: 5px 14px 5px 14px; background: linear-gradient(90deg, rgba(255,30,39,0.05) 25%, rgba(255,30,39,0.13) 50%, rgba(255,30,39,0.05) 75%); background-size: 200% 100%; animation: shimmer 1.2s infinite; margin-bottom: 8px; }
    @keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }

    .toast {
      position: fixed; top: calc(16px + env(safe-area-inset-top, 0px)); left: 50%; transform: translate(-50%, -140%);
      background: #140D10; border: 1px solid var(--crimson); color: #fff;
      padding: 10px 16px; border-radius: 5px 14px 5px 14px; font-size: 13px; font-weight: 800;
      display: flex; align-items: center; gap: 10px; box-shadow: 0 12px 32px rgba(0, 0, 0, 0.8), 0 0 20px -6px rgba(255, 30, 39, 0.7);
      z-index: 200; transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1); max-width: calc(100% - 28px);
    }
    .toast.show { transform: translate(-50%, 0); }
    .toast-undo { background: var(--crimson-soft); border: 1px solid var(--crimson); color: #ff7b80; border-radius: 4px 8px 4px 8px; padding: 4px 9px; font-size: 12px; font-weight: 800; cursor: pointer; }
    .footer-meta { text-align: center; font-size: 11px; color: var(--muted); margin-top: 8px; font-variant-numeric: tabular-nums; font-weight: 600; }
    .empty-state { text-align: center; padding: 20px 10px; color: var(--muted); font-size: 13.5px; font-weight: 600; }
  </style>
</head>
<body>
  <!-- Полупрозрачный водяной знак акулы на фоне -->
  <svg class="shark-watermark" viewBox="0 0 320 180" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M18 112 C62 84, 118 68, 166 72 L192 22 C200 48, 210 66, 224 76 C256 80, 282 90, 306 102 C276 112, 246 116, 214 114 L236 144 C210 132, 192 122, 174 116 C126 118, 78 124, 38 148 L52 118 L18 112 Z" fill="#FF1E27"/>
  </svg>

  <div class="toast" id="toast">
    <span id="toastText">Готово</span>
    <button class="toast-undo" id="toastUndo" style="display:none" onclick="undoAlgaDeduct()">Отменить</button>
  </div>

  <div class="app-shell">
    <!-- TOP BAR -->
    <header class="topbar">
      <div class="brand-row">
        <div class="shark-emblem" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 32 32" fill="none">
            <path d="M4 25 C10 21, 14 12, 20 5 C19 13, 21 19, 28 24 C21 23, 13 24, 4 25 Z" stroke="#FF1E27" stroke-width="2.2" stroke-linejoin="round"/>
            <path d="M9 21 L14 18" stroke="#FF1E27" stroke-width="1.6" stroke-linecap="round"/>
          </svg>
        </div>
        <div>
          <div class="brand-date" id="headerDate">УФА • --:--:--</div>
          <div class="status-line">
            <span class="pulse-dot" id="netDot"></span>
            <span id="netStatus">Синхронизация...</span>
          </div>
        </div>
      </div>
      <button class="icon-btn" id="btnRefresh" onclick="fetchData(true)" aria-label="Обновить данные">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
          <polyline points="21 3 21 9 15 9"/>
        </svg>
      </button>
    </header>

    <!-- TAB 1: ГЛАВНАЯ -->
    <section class="view-panel active" id="viewHome">
      <!-- Автобус 165 -->
      <div class="card">
        <svg class="speed-lines" viewBox="0 0 160 64" fill="none" aria-hidden="true">
          <line x1="28" y1="12" x2="156" y2="12" stroke="#FF1E27" stroke-width="2.5" stroke-dasharray="34 10"/>
          <line x1="56" y1="26" x2="156" y2="26" stroke="#FF1E27" stroke-width="2" stroke-opacity="0.7" stroke-dasharray="22 8"/>
          <line x1="88" y1="40" x2="156" y2="40" stroke="#FF1E27" stroke-width="1.5" stroke-opacity="0.45"/>
        </svg>
        <div class="card-head">
          <span class="card-label">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><rect x="4" y="3" width="16" height="15" rx="3"/><path d="M4 11h16"/><circle cx="8.5" cy="15" r="1"/><circle cx="15.5" cy="15" r="1"/><path d="M6 18v2M18 18v2"/></svg>
            АВТОБУС №165
          </span>
          <span class="chip crimson">UTC+5</span>
        </div>
        <div class="route-banner">⚡ ДЕТСКАЯ БИБЛИОТЕКА → ДОРОГИНО</div>

        <div class="bus-hero">
          <div>
            <div class="bus-caption" id="busCaptionHome">Ближайший рейс</div>
            <div class="bus-next-time" id="busNextTimeHome">--:--</div>
          </div>
          <div class="bus-countdown-pill" id="busCountdownHome">расчёт...</div>
        </div>

        <div class="progress-wrap">
          <div class="turbo-track">
            <div class="turbo-fill" id="busProgressHome">
              <div class="turbo-plasma"></div>
              <div class="turbo-tip"></div>
            </div>
          </div>
          <div class="progress-meta">
            <span id="busPrevLabelHome">Пред. --:--</span>
            <span id="busNextLabelHome">Детская библ. --:--</span>
          </div>
        </div>

        <div class="bus-upcoming-row" id="busUpcomingHome"></div>

        <div class="btn-row">
          <button class="btn primary" onclick="openSheet('sheetBuses')">Все рейсы</button>
          <a class="btn" href="https://2gis.ru/ufa/route/2393143076755373" target="_blank" rel="noopener">2ГИС маршрут ↗</a>
        </div>
      </div>

      <!-- Карта Алга (только ручной ввод) -->
      <div class="card">
        <div class="alga-gills" aria-hidden="true"><span></span><span></span><span></span></div>
        <div class="card-head" style="padding-right:34px;">
          <span class="card-label">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><rect x="2" y="5" width="20" height="14" rx="3"/><path d="M2 10h20"/></svg>
            КАРТА «АЛГА» __ALGA_MASK__
          </span>
          <span class="chip">Ручной учёт</span>
        </div>
        <div class="alga-top">
          <button class="alga-balance-btn" onclick="openAlgaEditor()" title="Нажмите, чтобы ввести баланс вручную">
            <span class="alga-amount" id="algaBalance">— ₽</span>
            <span class="alga-edit-hint" id="algaHint">✎ Нажмите на сумму для ввода</span>
          </button>
          <div class="alga-quick-col">
            <button class="btn primary" id="btnDeductTrip" onclick="deductAlgaTrip()">−34 ₽</button>
            <button class="alga-tariff-link" id="btnChangeTariff" onclick="openAlgaEditor(true)">Тариф: 34 ₽</button>
          </div>
        </div>
        <div class="btn-row">
          <button class="btn" onclick="copyAlgaNumber()">📋 Скопировать номер</button>
          <a class="btn" href="https://alga-card.ru/balance/" target="_blank" rel="noopener">Открыть сайт ↗</a>
        </div>
      </div>

      <!-- Расписание -->
      <div class="card">
        <div class="card-head">
          <span class="card-label">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>
            РАСПИСАНИЕ
          </span>
          <div class="seg">
            <button id="segAuto" class="active" onclick="setDayMode('auto')">Авто</button>
            <button id="segToday" onclick="setDayMode('today')">Сегодня</button>
            <button id="segTomorrow" onclick="setDayMode('tomorrow')">Завтра</button>
          </div>
        </div>

        <div class="day-banner">
          <div class="day-label" id="schedDayLabel">Загрузка...</div>
          <span class="chip crimson" id="schedCountChip">—</span>
        </div>

        <div id="breakBannerSlot"></div>

        <div id="lessonsList">
          <div class="skeleton"></div>
          <div class="skeleton"></div>
          <div class="skeleton"></div>
        </div>
      </div>

      <div class="footer-meta" id="footerUpdated">Последнее обновление: --:--:--</div>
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
          <line x1="28" y1="12" x2="156" y2="12" stroke="#FF1E27" stroke-width="2.5" stroke-dasharray="34 10"/>
          <line x1="56" y1="26" x2="156" y2="26" stroke="#FF1E27" stroke-width="2" stroke-opacity="0.7" stroke-dasharray="22 8"/>
        </svg>
        <div class="card-head">
          <span class="card-label">АВТОБУС №165</span>
          <span class="chip crimson">32 рейса • UTC+5</span>
        </div>
        <div class="route-banner">⚡ ДЕТСКАЯ БИБЛИОТЕКА → ДОРОГИНО</div>

        <div class="bus-hero">
          <div>
            <div class="bus-caption" id="busCaptionTab">Ближайший рейс</div>
            <div class="bus-next-time" id="busNextTimeTab">--:--</div>
          </div>
          <div class="bus-countdown-pill" id="busCountdownTab">расчёт...</div>
        </div>

        <div class="progress-wrap">
          <div class="turbo-track">
            <div class="turbo-fill" id="busProgressTab">
              <div class="turbo-plasma"></div>
              <div class="turbo-tip"></div>
            </div>
          </div>
          <div class="progress-meta">
            <span id="busPrevLabelTab">Пред. --:--</span>
            <span id="busNextLabelTab">Детская библ. --:--</span>
          </div>
        </div>

        <div class="bus-upcoming-row" id="busUpcomingTab"></div>

        <a class="btn primary" style="width:100%" href="https://2gis.ru/ufa/route/2393143076755373" target="_blank" rel="noopener">
          Открыть маршрут №165 в 2ГИС ↗
        </a>
      </div>

      <div class="card">
        <div class="card-head">
          <span class="card-label">ОТПРАВЛЕНИЕ: ДЕТСКАЯ БИБЛИОТЕКА</span>
          <span class="chip">→ Дорогино</span>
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
        <a class="btn primary" style="width:100%" href="https://2gis.ru/ufa/route/2393143076755373" target="_blank" rel="noopener">
          Открыть маршрут в 2ГИС ↗
        </a>
      </div>
    </div>
  </div>

  <!-- BOTTOM SHEET: РЕДАКТОР БАЛАНСА И ТАРИФА АЛГА -->
  <div class="sheet-backdrop" id="sheetAlga" onclick="closeSheetBg(event, 'sheetAlga')">
    <div class="sheet">
      <div class="sheet-handle"></div>
      <div class="sheet-head">
        <span>💳 КАРТА «АЛГА» __ALGA_MASK__</span>
        <button class="sheet-close" onclick="closeSheet('sheetAlga')">✕</button>
      </div>
      <div class="sheet-body">
        <div class="input-group">
          <label class="input-label" for="inputAlgaBalance">Текущий остаток (₽)</label>
          <input class="num-input" id="inputAlgaBalance" type="number" step="0.01" inputmode="decimal" placeholder="Например: 340" />
          <div class="quick-presets">
            <button class="preset-btn" type="button" onclick="addAlgaPreset(100)">+100 ₽</button>
            <button class="preset-btn" type="button" onclick="addAlgaPreset(300)">+300 ₽</button>
            <button class="preset-btn" type="button" onclick="addAlgaPreset(500)">+500 ₽</button>
            <button class="preset-btn" type="button" onclick="addAlgaPreset(1000)">+1000 ₽</button>
          </div>
        </div>
        <div class="input-group">
          <label class="input-label" for="inputAlgaFare">Стоимость одной поездки (₽)</label>
          <input class="num-input" id="inputAlgaFare" type="number" step="1" inputmode="decimal" placeholder="34" />
          <div class="quick-presets">
            <button class="preset-btn" type="button" onclick="setFarePreset(34)">34 ₽</button>
            <button class="preset-btn" type="button" onclick="setFarePreset(41)">41 ₽</button>
            <button class="preset-btn" type="button" onclick="setFarePreset(45)">45 ₽</button>
          </div>
        </div>
        <button class="btn primary" style="width:100%;padding:13px;" onclick="saveAlgaManual()">Сохранить</button>
      </div>
    </div>
  </div>

  <script>
    // Расписание отправления автобуса №165 от остановки «Детская библиотека» в сторону Дорогино (UTC+5)
    const BUS_165 = [
      "07:33", "08:03", "08:28", "08:53", "09:18", "09:43",
      "10:08", "10:38", "11:08", "11:38", "12:08", "12:38",
      "13:08", "13:33", "14:03", "14:33", "15:03", "15:33",
      "16:03", "16:33", "16:58", "17:18", "17:38", "17:58",
      "18:18", "18:38", "18:58", "19:23", "19:48", "20:18",
      "20:48", "21:23"
    ];
    const ALGA_CARD_NUMBER = __ALGA_CARD_JSON__;
    const WEEKDAYS_FULL = ["Воскресенье", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"];
    const WEEKDAYS_SHORT = ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
    const STORAGE_KEY = "ufa_widget_cache_v5";
    const ALGA_STORAGE_KEY = "ufa_alga_state_v5";

    let appData = null;
    let dayMode = "auto";
    let toastTimer = null;
    let lastUndoBalance = null;
    let lastGridMinuteKey = "";

    function loadLocalAlgaState() {
      try {
        const raw = localStorage.getItem(ALGA_STORAGE_KEY);
        if (raw) {
          const parsed = JSON.parse(raw);
          return {
            balance: typeof parsed.balance === "number" ? parsed.balance : null,
            fare: typeof parsed.fare === "number" && parsed.fare > 0 ? parsed.fare : 34,
            updatedAt: parsed.updatedAt || null,
            updatedTs: Number(parsed.updatedTs || 0)
          };
        }
      } catch (e) {}
      return { balance: null, fare: 34, updatedAt: null, updatedTs: 0 };
    }

    function saveLocalAlgaState(state) {
      try { localStorage.setItem(ALGA_STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
    }

    let algaState = loadLocalAlgaState();

    async function persistAlgaToServer(state) {
      try {
        await fetch("/api/alga", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            balance: state.balance,
            fare: state.fare,
            updated_at: state.updatedAt
          })
        });
      } catch (e) {}
    }

    function mergeServerAlgaState(srv) {
      if (!srv || typeof srv !== "object") return;
      const srvTs = Number(srv.updated_ts || 0);
      const srvHasBal = typeof srv.balance === "number" && !isNaN(srv.balance);
      if (srvHasBal && (algaState.balance === null || srvTs > algaState.updatedTs)) {
        algaState.balance = srv.balance;
        if (typeof srv.fare === "number" && srv.fare > 0) algaState.fare = srv.fare;
        algaState.updatedAt = srv.updated_at || algaState.updatedAt;
        algaState.updatedTs = srvTs;
        saveLocalAlgaState(algaState);
      } else if (algaState.balance !== null && !srvHasBal) {
        persistAlgaToServer(algaState);
      }
    }

    function getUfaNow() {
      const now = new Date();
      const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
      return new Date(utcMs + 5 * 3600000);
    }

    function formatIsoDate(d) {
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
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

    function formatPairsAndLessons(pairsCount) {
      if (!pairsCount || pairsCount <= 0) return "нет пар";
      const lessonsCount = pairsCount * 2;
      const pWord = pluralRu(pairsCount, "пара", "пары", "пар");
      const lWord = pluralRu(lessonsCount, "урок", "урока", "уроков");
      return `${pairsCount} ${pWord} / ${lessonsCount} ${lWord}`;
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

    function showToast(message, allowUndo = false) {
      const el = document.getElementById("toast");
      document.getElementById("toastText").textContent = message;
      document.getElementById("toastUndo").style.display = allowUndo ? "inline-block" : "none";
      el.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove("show"), allowUndo ? 4500 : 2400);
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

    /* ==================== АВТОБУС №165 (ДЕТСКАЯ БИБЛИОТЕКА -> ДОРОГИНО) ==================== */
    function renderBusAndClock() {
      const ufa = getUfaNow();
      const hh = String(ufa.getHours()).padStart(2, "0");
      const mm = String(ufa.getMinutes()).padStart(2, "0");
      const ss = String(ufa.getSeconds()).padStart(2, "0");
      const dd = String(ufa.getDate()).padStart(2, "0");
      const mo = String(ufa.getMonth() + 1).padStart(2, "0");
      document.getElementById("headerDate").textContent = `${WEEKDAYS_SHORT[ufa.getDay()]}, ${dd}.${mo} • ${hh}:${mm}:${ss}`;

      const nowTotalSec = ufa.getHours() * 3600 + ufa.getMinutes() * 60 + ufa.getSeconds();
      const upcoming = [];
      let nextIdx = -1;

      for (let i = 0; i < BUS_165.length; i++) {
        const t = BUS_165[i];
        const [bh, bm] = t.split(":").map(Number);
        const busSec = bh * 3600 + bm * 60;
        if (busSec >= nowTotalSec) {
          upcoming.push({ time: t, diffSec: busSec - nowTotalSec, mins: Math.ceil((busSec - nowTotalSec) / 60), sec: busSec });
          if (nextIdx === -1) nextIdx = i;
        }
      }

      let nextTimeText = BUS_165[0];
      let captionText = "Первый рейс завтра";
      let cdText = "рейсы завершены";
      let cdClass = "bus-countdown-pill done";
      let progressPct = 0;
      let prevLabel = "Сегодня завершено";
      let nextLabel = `Детская библ. ${BUS_165[0]}`;
      let turboFast = false;
      let upcomingHtml = `<div class="bus-mini-chip" style="grid-column:1/-1;justify-content:center;color:var(--muted);font-size:12.5px;">На сегодня все рейсы выполнены</div>`;

      if (upcoming.length > 0) {
        const first = upcoming[0];
        nextTimeText = first.time;
        captionText = "Ближайший рейс";
        cdText = first.diffSec <= 0 ? "отправляется" : formatCountdownSec(first.diffSec);
        turboFast = first.diffSec < 300;
        cdClass = turboFast ? "bus-countdown-pill soon" : "bus-countdown-pill";

        let prevSec = first.sec - 30 * 60;
        let prevTimeStr = "—";
        if (nextIdx > 0) {
          prevTimeStr = BUS_165[nextIdx - 1];
          const [ph, pm] = prevTimeStr.split(":").map(Number);
          prevSec = ph * 3600 + pm * 60;
        }
        const span = Math.max(60, first.sec - prevSec);
        const elapsed = Math.max(0, Math.min(span, nowTotalSec - prevSec));
        progressPct = Math.max(2, Math.min(100, (elapsed / span) * 100));
        prevLabel = nextIdx > 0 ? `Пред. ${prevTimeStr}` : "Первый рейс дня";
        nextLabel = `Детская библ. ${first.time}`;

        const nextTwo = upcoming.slice(1, 3);
        upcomingHtml = nextTwo.length > 0
          ? nextTwo.map(x => `<div class="bus-mini-chip"><span class="bus-mini-time">${x.time}</span><span class="bus-mini-in">${formatMinutesRu(x.mins)}</span></div>`).join("")
          : `<div class="bus-mini-chip" style="grid-column:1/-1;justify-content:center;color:#ff7b80;font-size:12.5px;">Последний рейс на сегодня</div>`;
      }

      for (const suffix of ["Home", "Tab"]) {
        document.getElementById(`busCaption${suffix}`).textContent = captionText;
        document.getElementById(`busNextTime${suffix}`).textContent = nextTimeText;
        const cdEl = document.getElementById(`busCountdown${suffix}`);
        cdEl.textContent = cdText;
        cdEl.className = cdClass;
        const barEl = document.getElementById(`busProgress${suffix}`);
        barEl.style.width = `${progressPct.toFixed(1)}%`;
        barEl.classList.toggle("turbo-fast", turboFast);
        document.getElementById(`busPrevLabel${suffix}`).textContent = prevLabel;
        document.getElementById(`busNextLabel${suffix}`).textContent = nextLabel;
        document.getElementById(`busUpcoming${suffix}`).innerHTML = upcomingHtml;
      }

      const minuteKey = `${hh}:${mm}`;
      if (minuteKey !== lastGridMinuteKey) {
        lastGridMinuteKey = minuteKey;
        const nextBusStr = nextIdx !== -1 ? BUS_165[nextIdx] : null;
        const gridHtml = BUS_165.map(t => {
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

      if (appData) renderScheduleOnly();
    }

    /* ==================== КАРТА АЛГА (ТОЛЬКО РУЧНОЙ УЧЁТ) ==================== */
    function renderAlga() {
      const balEl = document.getElementById("algaBalance");
      const hintEl = document.getElementById("algaHint");
      document.getElementById("btnDeductTrip").textContent = `−${algaState.fare} ₽`;
      document.getElementById("btnChangeTariff").textContent = `Тариф: ${algaState.fare} ₽`;

      if (typeof algaState.balance === "number" && !isNaN(algaState.balance)) {
        balEl.textContent = Number.isInteger(algaState.balance)
          ? `${algaState.balance} ₽`
          : `${algaState.balance.toFixed(2)} ₽`;
        hintEl.textContent = algaState.updatedAt
          ? `✎ Обновлено вручную в ${algaState.updatedAt}`
          : "✎ Нажмите на сумму для изменения";
      } else {
        balEl.textContent = "— ₽";
        hintEl.textContent = "✎ Нажмите на сумму, чтобы задать остаток";
      }
    }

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

    function openAlgaEditor(focusFare = false) {
      const balInput = document.getElementById("inputAlgaBalance");
      const fareInput = document.getElementById("inputAlgaFare");
      balInput.value = algaState.balance !== null ? String(algaState.balance) : "";
      fareInput.value = String(algaState.fare);
      openSheet("sheetAlga");
      setTimeout(() => (focusFare ? fareInput : balInput).focus(), 220);
    }

    function addAlgaPreset(amount) {
      const inp = document.getElementById("inputAlgaBalance");
      const cur = parseFloat(inp.value.replace(",", ".")) || 0;
      inp.value = (cur + amount).toFixed(2).replace(/\.00$/, "");
    }

    function setFarePreset(fare) { document.getElementById("inputAlgaFare").value = String(fare); }

    function saveAlgaManual() {
      const balRaw = document.getElementById("inputAlgaBalance").value.replace(",", ".").trim();
      const fareRaw = document.getElementById("inputAlgaFare").value.replace(",", ".").trim();
      const fareNum = parseFloat(fareRaw);
      if (!isNaN(fareNum) && fareNum > 0) algaState.fare = Math.round(fareNum * 100) / 100;
      if (balRaw !== "") {
        const balNum = parseFloat(balRaw);
        if (!isNaN(balNum)) {
          const ufa = getUfaNow();
          algaState.balance = Math.round(balNum * 100) / 100;
          algaState.updatedAt = `${String(ufa.getHours()).padStart(2, "0")}:${String(ufa.getMinutes()).padStart(2, "0")}`;
          algaState.updatedTs = Date.now() / 1000;
        }
      }
      saveLocalAlgaState(algaState);
      persistAlgaToServer(algaState);
      renderAlga();
      closeSheet("sheetAlga");
      showToast("Баланс сохранён");
    }

    function deductAlgaTrip() {
      if (algaState.balance === null) { openAlgaEditor(false); showToast("Сначала введите текущий остаток"); return; }
      lastUndoBalance = algaState.balance;
      const nextVal = Math.round((algaState.balance - algaState.fare) * 100) / 100;
      const ufa = getUfaNow();
      algaState.balance = nextVal;
      algaState.updatedAt = `${String(ufa.getHours()).padStart(2, "0")}:${String(ufa.getMinutes()).padStart(2, "0")}`;
      algaState.updatedTs = Date.now() / 1000;
      saveLocalAlgaState(algaState);
      persistAlgaToServer(algaState);
      renderAlga();
      const fmt = Number.isInteger(nextVal) ? nextVal : nextVal.toFixed(2);
      showToast(`Списано ${algaState.fare} ₽ • Остаток: ${fmt} ₽`, true);
    }

    function undoAlgaDeduct() {
      if (lastUndoBalance === null) return;
      algaState.balance = lastUndoBalance;
      algaState.updatedTs = Date.now() / 1000;
      lastUndoBalance = null;
      saveLocalAlgaState(algaState);
      persistAlgaToServer(algaState);
      renderAlga();
      showToast("Списание отменено");
    }

    /* ==================== РАСПИСАНИЕ (ПАРЫ / УРОКИ + СЕКУНДЫ) ==================== */
    function setDayMode(mode) {
      dayMode = mode;
      document.getElementById("segAuto").classList.toggle("active", mode === "auto");
      document.getElementById("segToday").classList.toggle("active", mode === "today");
      document.getElementById("segTomorrow").classList.toggle("active", mode === "tomorrow");
      renderScheduleOnly();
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
      if (dayMode === "today") return { dateIso: todayIso, lessons: schedule[todayIso] || [], label: labelFor(todayIso) };
      if (dayMode === "tomorrow") return { dateIso: tomIso, lessons: schedule[tomIso] || [], label: labelFor(tomIso) };

      const todayLessons = schedule[todayIso] || [];
      if (todayLessons.length > 0) {
        const [eh, em] = todayLessons[todayLessons.length - 1].end.split(":").map(Number);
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

    function renderScheduleOnly() {
      if (!appData) return;
      const ufa = getUfaNow();
      const todayIso = formatIsoDate(ufa);
      const nowTotalSec = ufa.getHours() * 3600 + ufa.getMinutes() * 60 + ufa.getSeconds();
      const schedule = (appData.eljur && appData.eljur.schedule) || {};
      const sel = selectScheduleDay(schedule, ufa);
      const isToday = sel.dateIso === todayIso;

      const countFormatted = formatPairsAndLessons(sel.lessons.length);
      document.getElementById("schedDayLabel").textContent = sel.lessons.length
        ? `${sel.label} (${countFormatted})`
        : sel.label;
      document.getElementById("schedCountChip").textContent = countFormatted;

      const breakSlot = document.getElementById("breakBannerSlot");
      const listEl = document.getElementById("lessonsList");
      if (!sel.lessons || sel.lessons.length === 0) {
        breakSlot.innerHTML = "";
        listEl.innerHTML = `<div class="empty-state">На выбранный день занятий нет — режим хищника на паузе 🦈</div>`;
        return;
      }

      // Проверяем перемену или время до первой пары (если выбран сегодняшний день)
      let breakHtml = "";
      if (isToday) {
        let inLesson = false;
        let prevEndSec = null;
        let nextStartSec = null;
        let nextSubj = "";
        for (const les of sel.lessons) {
          const [sh, sm] = les.start.split(":").map(Number);
          const [eh, em] = les.end.split(":").map(Number);
          if (isNaN(sh) || isNaN(eh)) continue;
          const sSec = sh * 3600 + sm * 60;
          const eSec = eh * 3600 + em * 60;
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
            const startRef = prevEndSec !== null ? prevEndSec : nextStartSec - 3600;
            const span = Math.max(60, nextStartSec - startRef);
            const pct = Math.max(2, Math.min(100, ((nowTotalSec - startRef) / span) * 100));
            const fastCls = leftSec < 300 ? " turbo-fast" : "";
            const titleTxt = prevEndSec !== null ? `Перемена • далее: ${escapeHtml(nextSubj)}` : `До начала: ${escapeHtml(nextSubj)}`;
            breakHtml = `
              <div class="break-banner">
                <div class="break-top">
                  <span class="break-title">${titleTxt}</span>
                  <span class="break-timer">${formatCountdownSec(leftSec)}</span>
                </div>
                <div class="turbo-track">
                  <div class="turbo-fill${fastCls}" style="width:${pct.toFixed(1)}%">
                    <div class="turbo-plasma"></div>
                    <div class="turbo-tip"></div>
                  </div>
                </div>
              </div>
            `;
          }
        }
      }
      breakSlot.innerHTML = breakHtml;

      listEl.innerHTML = sel.lessons.map((les, idx) => {
        let state = "future", progressHtml = "", liveBadgeHtml = "";
        if (isToday) {
          const [sh, sm] = les.start.split(":").map(Number);
          const [eh, em] = les.end.split(":").map(Number);
          if (!isNaN(sh) && !isNaN(eh)) {
            const sSec = sh * 3600 + sm * 60, eSec = eh * 3600 + em * 60;
            if (nowTotalSec > eSec) state = "past";
            else if (nowTotalSec >= sSec && nowTotalSec <= eSec) {
              state = "current";
              const leftSec = Math.max(0, eSec - nowTotalSec);
              const pct = Math.min(100, Math.max(2, ((nowTotalSec - sSec) / Math.max(60, eSec - sSec)) * 100));
              const fastCls = leftSec < 300 ? " turbo-fast" : "";
              liveBadgeHtml = `<span class="lesson-live-badge">${formatCountdownSec(leftSec)}</span>`;
              progressHtml = `
                <div class="turbo-track">
                  <div class="turbo-fill${fastCls}" style="width:${pct.toFixed(1)}%">
                    <div class="turbo-plasma"></div>
                    <div class="turbo-tip"></div>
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
                  <span class="lesson-time">${escapeHtml(les.start)}–${escapeHtml(les.end)}</span>
                  ${liveBadgeHtml}
                </div>
                <div class="lesson-subj">${escapeHtml(cleanSubjectJs(les.subject))}</div>
              </div>
              ${marksHtml}
            </div>
            ${progressHtml}
          </div>
        `;
      }).join("");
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
      if (appData.alga_state) mergeServerAlgaState(appData.alga_state);
      renderAlga();
      renderScheduleOnly();
      renderGrades();
      const updTime = appData.updated_at || "--:--:--";
      const updDate = appData.updated_date ? ` (${appData.updated_date})` : "";
      document.getElementById("footerUpdated").textContent = `Последнее обновление: ${updTime}${updDate}`;
    }

    async function fetchData(force = false) {
      const btn = document.getElementById("btnRefresh");
      const dot = document.getElementById("netDot");
      const status = document.getElementById("netStatus");
      btn.classList.add("loading");
      try {
        const resp = await fetch(`/api/data?force=${force ? 1 : 0}`, { cache: "no-store", credentials: "same-origin" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        appData = data;
        localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
        dot.classList.remove("offline", "cached");
        if (data.eljur_cached) {
          dot.classList.add("cached");
          status.textContent = `Кэш сервера • ${data.updated_at || ""}`;
        } else {
          status.textContent = `Онлайн • ${data.updated_at || ""}`;
        }
        renderServerData();
        if (force) showToast("Данные обновлены");
      } catch (err) {
        dot.classList.remove("cached");
        dot.classList.add("offline");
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
      }
    }

    if ("serviceWorker" in navigator) {
      window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
    }

    try {
      const cachedRaw = localStorage.getItem(STORAGE_KEY);
      if (cachedRaw) { appData = JSON.parse(cachedRaw); renderServerData(); }
      else { renderAlga(); }
    } catch (e) { renderAlga(); }

    renderBusAndClock();
    setInterval(renderBusAndClock, 1000);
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
    )


ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#1A1014"/>
      <stop offset="100%" stop-color="#090708"/>
    </linearGradient>
    <linearGradient id="crimson" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FF1E27"/>
      <stop offset="100%" stop-color="#6B000D"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="116" fill="url(#bg)"/>
  <rect x="28" y="28" width="456" height="456" rx="92" fill="none" stroke="url(#crimson)" stroke-width="14"/>
  <path d="M128 192 C192 152, 232 96, 276 58 C268 118, 286 156, 360 192 Z" fill="#FF1E27" fill-opacity="0.22" stroke="#FF1E27" stroke-width="8" stroke-linejoin="round"/>
  <text x="256" y="330" text-anchor="middle" fill="#F8F5F6" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif" font-size="148" font-weight="900" letter-spacing="-4">165</text>
  <text x="256" y="408" text-anchor="middle" fill="#FF1E27" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif" font-size="40" font-weight="900" letter-spacing="4">CRIMSON APEX</text>
</svg>
"""

SW_JS = """const CACHE_NAME = "ufa-pwa-v5";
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


async def handle_api_alga(request: web.Request) -> web.Response:
    """Сохраняет введённый вручную баланс и тариф карты «Алга» в alga_state.json вне папки app/."""
    if not _is_authorized(request):
        return web.json_response({"error": "Forbidden"}, status=403)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    current = load_alga_state()
    bal = body.get("balance", current["balance"])
    fare = body.get("fare", current["fare"])
    updated_at = body.get("updated_at") or now_ufa().strftime("%H:%M")
    saved = save_alga_state_file(bal, fare, updated_at=str(updated_at))
    return web.json_response({"ok": True, "alga_state": saved})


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
        "name": "Уфа 165 • Crimson Apex",
        "short_name": "Уфа 165",
        "start_url": f"/{SECRET_SLUG}",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#090708",
        "theme_color": "#090708",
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
    app["bg_task"] = asyncio.create_task(background_updater())
    app["auto_update_task"] = asyncio.create_task(auto_updater(app))
    logger.info("=" * 60)
    logger.info("PWA-СЕРВЕР v5 (CRIMSON APEX × SHARK TURBO) ЗАПУЩЕН!")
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
    app.router.add_post("/api/alga", handle_api_alga)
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
