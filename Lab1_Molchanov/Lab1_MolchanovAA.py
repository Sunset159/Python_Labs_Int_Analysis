import argparse
import gzip
import hashlib
import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from tabulate import tabulate
from warcio.archiveiterator import ArchiveIterator

# на windows консоль по умолчанию в cp1251, кириллица в print/log падает с unicodeencodeerror
# reconfigure переключает потоки на utf-8
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

CDX_BASE = "https://index.commoncrawl.org/"
DATA_BASE = "https://data.commoncrawl.org/"
COLLINFO_URL = "https://index.commoncrawl.org/collinfo.json"
WAYBACK_CDX_URL = "https://web.archive.org/cdx/search/cdx"
CACHE_DIR = Path(".cc_cache")

# представляемся браузером иначе сервера (и cc/wayback) отдают 403
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
}

# мусорные url которые не нужны в результатах (картинки sitemap пагинация и т.п.)
# проверяем по подстроке грубо но быстро
SKIP_PARTS = (
    "robots.txt",
    "/sitemap",
    ".pdf",
    ".xml",
    ".rss",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    "/404",
    "ysclid=",
    "utm_",
    "filter",
    "page=",
)

ERRORS: list[dict] = []


def log(msg: str) -> None:
    # пишем прогресс в stderr чтобы не мешать таблице в stdout
    print(msg, file=sys.stderr, flush=True)


def normalize_domain(raw: str) -> str:
    # из "https://www.59.ru/news" делаем "59.ru" — так cc ждёт
    raw = raw.strip()
    if "://" in raw:
        host = urlparse(raw).netloc or urlparse(raw).path
    else:
        host = raw.split("/")[0]
    return host.lower().removeprefix("www.")


def create_session() -> requests.Session:
    # session = keep-alive + общие заголовки и пул коннектов
    session = requests.Session()
    session.headers.update(HEADERS)
    adapter = requests.adapters.HTTPAdapter(
        pool_connections=16, pool_maxsize=16)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: int = 25,
    retries: int = 2,
) -> requests.Response:
    # cc и wayback любят отдавать 503/429 при частых запросах — ретраим с паузой
    # 404 возвращаем как есть нет записи
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = session.request(
                method,
                url,
                params=params,
                headers=headers,
                timeout=timeout,
            )
            if resp.status_code == 404:
                return resp
            if resp.status_code in (429, 502, 503, 504):
                wait = 1.0 * (attempt + 1)  # 1с 2с 3с вежливо ждём
                log(f"HTTP {resp.status_code} для {url}, повтор через {wait:.1f}с...")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            last_exc = e
            if attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def get_recent_indexes(session: requests.Session, n: int) -> list[str]:
    # collinfo.json список краулов cc самый свежий сверху
    # если сайт cc лежит берем хардкод id чтобы не падать
    try:
        resp = request_with_retry(
            session, "GET", COLLINFO_URL, timeout=15, retries=2)
        collections = resp.json()
        if collections:
            return [c["id"] for c in collections[:n]]
    except Exception as e:
        log(f"Список индексов CC недоступен ({e}), используем резервные индексы")
    fallback = ["CC-MAIN-2026-47", "CC-MAIN-2026-43", "CC-MAIN-2026-39"]
    return fallback[:n]


def cc_cdx_query(
    session: requests.Session,
    index: str,
    query_target: str,
    match_type: str,
    limit: int,
    use_cache: bool = True,
) -> list[dict]:
    # cdx ответ это jsonl кэшируем на диск по md5 от параметров
    # смысл кэша: при повторных прогонах лабы получаем мгновенный ответ
    CACHE_DIR.mkdir(exist_ok=True)
    cache_key = hashlib.md5(
        f"cc|{index}|{match_type}|{query_target}|{limit}".encode("utf-8")).hexdigest()
    cache_file = CACHE_DIR / f"cdx_{cache_key}.json"

    if use_cache and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, list) and cached:
                return cached
        except (json.JSONDecodeError, OSError):
            pass  # битый кэш игнорим

    params = {
        "url": query_target,
        "matchType": match_type,  # domain ищет все поддомены и страницы
        "output": "json",
        "limit": limit,
    }
    url = f"{CDX_BASE}{index}-index"

    try:
        resp = request_with_retry(
            session, "GET", url, params=params, timeout=20, retries=2)
        if resp.status_code in (404, 502, 503, 504):
            return []
    except Exception as e:
        log(f"CDX CC {index} ({query_target}): {e}")
        ERRORS.append({"stage": "cc_cdx", "index": index,
                      "target": query_target, "error": str(e)})
        return []

    # парсим построчно если одна строка битая не роняем весь запрос
    records = []
    for line in resp.text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            rec["_source"] = "commoncrawl"
            records.append(rec)
        except json.JSONDecodeError:
            continue

    if use_cache and records:
        try:
            cache_file.write_text(json.dumps(
                records, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    return records


def wayback_cdx_query(
    session: requests.Session,
    domain: str,
    limit: int,
    use_cache: bool = True,
) -> list[dict]:
    # запасной вариант если cc пуст — тут ответ это массив массивов
    # первая строка шапка дальше данные
    CACHE_DIR.mkdir(exist_ok=True)
    cache_key = hashlib.md5(f"wb|{domain}|{limit}".encode("utf-8")).hexdigest()
    cache_file = CACHE_DIR / f"wb_{cache_key}.json"

    if use_cache and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, list) and cached:
                return cached
        except (json.JSONDecodeError, OSError):
            pass

    params = {
        "url": f"{domain}/*",
        "output": "json",
        "fl": "original,timestamp,statuscode,mimetype",
        "filter": "statuscode:200",  # только успешные страницы
        "collapse": "urlkey",        # одна запись на url а не все снапшоты
        "limit": limit,
    }

    try:
        resp = request_with_retry(
            session, "GET", WAYBACK_CDX_URL, params=params, timeout=25, retries=2)
        if resp.status_code != 200:
            return []
        data = resp.json()
    except Exception as e:
        log(f"Wayback CDX для {domain}: {e}")
        ERRORS.append(
            {"stage": "wayback_cdx", "domain": domain, "error": str(e)})
        return []

    # len < 2 значит ничего нет кроме шапки
    if not isinstance(data, list) or len(data) < 2:
        return []

    records = []
    for row in data[1:]:  # пропускаем шапку
        if len(row) < 2:
            continue
        url, ts = row[0], row[1]
        records.append({
            "url": url,
            "timestamp": ts,
            "_source": "wayback",
        })

    if use_cache and records:
        try:
            cache_file.write_text(json.dumps(
                records, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    return records


def is_skipped(url: str) -> bool:
    low = url.lower()
    return any(part in low for part in SKIP_PARTS)


def matches_keywords(haystack: str, keywords: list[str], match_any: bool) -> bool:
    # match_any=true хватит одного слова иначе нужны все
    low = haystack.lower()
    checks = [kw.lower() in low for kw in keywords]
    return any(checks) if match_any else all(checks)


def title_from_url(url: str) -> str:
    # заголовок из url костыль если не скачали html
    tail = urlparse(url).path.rstrip("/").split("/")[-1] or url
    tail = re.sub(r"\.(html?|php|aspx?)$", "", tail, flags=re.I)
    return tail.replace("-", " ").replace("_", " ").strip() or url


def format_date(ts: str) -> str:
    # в cdx timestamp формата yyyymmddhhmmss режем до даты
    if len(ts) >= 8:
        return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    return ts or "2026-12-04"


def fetch_warc_record(session: requests.Session, filename: str, offset: int, length: int) -> bytes:
    # хитрость: warc файлы гигабайтные целиком их качать дорого
    # в cdx есть filename+offset+length координаты страницы внутри файла
    # range заголовком просим только нужный кусок
    url = DATA_BASE + filename
    headers = {"Range": f"bytes={offset}-{offset + length - 1}"}
    resp = request_with_retry(
        session, "GET", url, headers=headers, timeout=25, retries=2)
    return resp.content


def parse_warc_record(compressed_bytes: bytes):
    # warc кусок обычно сжат gzip иногда нет поэтому try/except
    try:
        decompressed = gzip.decompress(compressed_bytes)
    except OSError:
        decompressed = compressed_bytes

    # archiveiterator разбирает warc в одном файле может быть несколько записей
    # нам нужен response там html
    for record in ArchiveIterator(BytesIO(decompressed)):
        if record.rec_type == "response":
            content = record.content_stream().read()
            return content, record.http_headers
    return None, None


def make_soup(html: str) -> BeautifulSoup:
    # lxml быстрее и терпимее но может не стоять
    # откатываемся на встроенный html.parser
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def extract_title_and_text_from_html(html: str):
    soup = make_soup(html)
    title = ""
    if soup.title and soup.title.string:
        title = re.sub(r"\s+", " ", soup.title.string).strip()

    # выкидываем скрипты стили футер навигацию там только шум
    for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
        tag.decompose()

    # separator=" " + замена \s+ чтобы не было склеенных слов
    text = re.sub(
        r"\s+", " ", soup.get_text(separator=" ", strip=True)).strip()
    return title, text


def extract_title_and_text(content: bytes, http_headers):
    # кодировку берем из content-type
    # если в заголовках нет пробуем utf-8 и decode с errors="replace"
    charset = "utf-8"
    if http_headers:
        ct = http_headers.get("Content-Type", "") or ""
        m = re.search(r"charset=([\w-]+)", ct, re.I)
        if m:
            charset = m.group(1)

    try:
        html = content.decode(charset, errors="replace")
    except LookupError:  # неизвестный charset bs4 бы упал
        html = content.decode("utf-8", errors="replace")

    return extract_title_and_text_from_html(html)


def make_snippet(text: str, keywords: list[str], radius: int = 110) -> str:
    # вырезаем кусок текста вокруг ключевого слова как в поиске
    low = text.lower()
    for kw in keywords:
        idx = low.find(kw.lower())
        if idx != -1:
            start = max(0, idx - radius)
            end = min(len(text), idx + len(kw) + radius)
            snippet = text[start:end].strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(text):
                snippet += "..."
            return snippet
    return text[:180] + ("..." if len(text) > 180 else "")


def fetch_live_page(session: requests.Session, url: str) -> tuple[str, str]:
    # для wayback нет filename/offset тянем живую страницу
    # apparent_encoding requests сам угадывает кодировку
    resp = request_with_retry(session, "GET", url, timeout=20, retries=2)
    resp.encoding = resp.apparent_encoding or "utf-8"
    return extract_title_and_text_from_html(resp.text)


def process_single_record(
    session: requests.Session,
    rec: dict,
    keywords: list[str],
    match_any: bool,
    allow_live_fetch: bool,
) -> dict | None:
    # обрабатываем одну запись cdx возвращаем dict или none
    url = rec.get("url", "")
    dom = rec.get("_domain", "")
    date_str = format_date(rec.get("timestamp", ""))

    filename = rec.get("filename")
    offset = rec.get("offset")
    length = rec.get("length")

    if filename and offset is not None and length is not None:
        # обычный путь для common crawl через range запрос warc
        compressed = fetch_warc_record(
            session, filename, int(offset), int(length))
        content, http_headers = parse_warc_record(compressed)
        if content is None:
            return None
        title, text = extract_title_and_text(content, http_headers)
    elif allow_live_fetch:
        # для wayback тянем живую страницу
        title, text = fetch_live_page(session, url)
    else:
        # совсем нет данных ищем хотя бы по url
        title, text = title_from_url(url), url

    if not title:
        title = title_from_url(url)

    if not matches_keywords(f"{title} {text}", keywords, match_any=match_any):
        return None

    return {
        "url": url,
        "date": date_str,
        "title": title,
        "snippet": make_snippet(text, keywords),
        "domain": dom,
    }


def print_summary(rows_meta: list[dict]) -> None:
    # мини-аналитика по доменам и датам
    if not rows_meta:
        return
    by_domain = Counter(item["domain"] for item in rows_meta)
    by_date = Counter(item["date"] for item in rows_meta if item["date"])

    log("\n--- Сводка по найденным результатам ---")
    log("По доменам: " +
        ", ".join(f"{k}: {v}" for k, v in by_domain.most_common()))
    log("По датам: " + ", ".join(f"{k}: {v}" for k,
        v in sorted(by_date.items())[:15]))


def save_output(output_path: str, rows: list[list[str]], rows_meta: list[dict]) -> None:
    path = Path(output_path)
    headers = ["url", "date", "title", "snippet"]
    if path.suffix.lower() == ".json":
        # json пишем из rows_meta там есть поле domain
        path.write_text(json.dumps(
            rows_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        # tsv табы и переносы строк ломают колонки заменяем на пробел
        lines = ["\t".join(headers)]
        for r in rows:
            lines.append("\t".join(cell.replace(
                "\t", " ").replace("\n", " ") for cell in r))
        path.write_text("\n".join(lines), encoding="utf-8")
    log(f"Результаты сохранены в {path}")


def parse_args():
    p = argparse.ArgumentParser(
        description="Поиск по архиву Common Crawl / Wayback через CDX-индекс"
    )
    p.add_argument("keywords", nargs="+",
                   help="Одно или несколько ключевых слов")
    p.add_argument(
        "--domain",
        nargs="+",
        default=["59.ru"],
        help="Домены для поиска",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Максимум результатов на домен (по умолчанию 10)",
    )
    p.add_argument(
        "--show-text",
        action="store_true",
        help="Загрузить фрагмент/страницу и выполнить поиск по тексту",
    )
    p.add_argument(
        "--match-any",
        action="store_true",
        help="Искать совпадение хотя бы с одним ключевым словом",
    )
    p.add_argument(
        "--crawls",
        type=int,
        default=1,
        help="Сколько последних краулов Common Crawl проверять (по умолчанию 1)",
    )
    p.add_argument("--index", help="Явно задать один индекс Common Crawl")
    p.add_argument(
        "--workers",
        type=int,
        default=6,
        help="Число потоков (по умолчанию 6)",
    )
    p.add_argument(
        "--max-warc",
        type=int,
        default=40,
        help="Максимум проверяемых записей за запуск (по умолчанию 40)",
    )
    p.add_argument(
        "--no-cache",
        action="store_true",
        help="Не использовать локальный кэш CDX-ответов",
    )
    p.add_argument(
        "--style",
        default="grid",
        choices=["plain", "grid", "pipe", "markdown"],
        help="Стиль таблицы tabulate",
    )
    p.add_argument(
        "--output",
        help="Путь для сохранения результатов (.json или .tsv/.txt)",
    )
    return p.parse_args()


def main():
    args = parse_args()

    if args.limit < 1:
        log("--limit должен быть >= 1")
        sys.exit(2)

    domains = [normalize_domain(d) for d in args.domain if normalize_domain(d)]
    if not domains:
        log("Не указано ни одного корректного домена")
        sys.exit(2)

    session = create_session()
    indexes = [args.index] if args.index else get_recent_indexes(
        session, args.crawls)

    log(f"Ключевые слова: {args.keywords}")
    log(f"Домены: {', '.join(domains)}")

    seen_urls: set[str] = set()
    candidates: list[dict] = []
    use_cache = not args.no_cache
    # берем x5 от лимита часть url отсеется как мусор
    cdx_limit = max(args.limit * 5, 30)

    # этап 1 собираем кандидатов из cdx без скачивания контента
    for idx in indexes:
        for dom in domains:
            log(f"{idx}: CDX-запрос Common Crawl по {dom}...")
            recs = cc_cdx_query(session, idx, dom, "domain",
                                cdx_limit, use_cache=use_cache)
            log(f"{idx}: получено {len(recs)} записей из Common Crawl для {dom}")
            for r in recs:
                url = r.get("url", "")
                if not url or url in seen_urls or is_skipped(url):
                    continue
                seen_urls.add(url)  # дедуп между краулами
                r["_domain"] = dom
                candidates.append(r)

    # этап 2 fallback если cc пуст идем в wayback
    if not candidates:
        for dom in domains:
            log(f"Резервный CDX-запрос Wayback Machine для {dom}...")
            wb_recs = wayback_cdx_query(
                session, dom, cdx_limit, use_cache=use_cache)
            log(f"Wayback Machine: получено {len(wb_recs)} записей для {dom}")
            for r in wb_recs:
                url = r.get("url", "")
                if not url or url in seen_urls or is_skipped(url):
                    continue
                seen_urls.add(url)
                r["_domain"] = dom
                candidates.append(r)

    rows_meta: list[dict] = []
    # счетчик найденного на каждый домен
    per_domain: dict[str, int] = {d: 0 for d in domains}

    if candidates:
        if args.show_text:
            # тяжелый путь качаем warc/страницы параллельно через пул потоков
            # requests освобождает gil во время сети поэтому потоки реально работают
            # в отличие от cpu-bound задач
            to_check = candidates[: args.max_warc]
            # живые страницы wayback тянем только если они есть среди кандидатов
            allow_live = any(r.get("_source") == "wayback" for r in to_check)
            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
                futures = {
                    pool.submit(
                        process_single_record,
                        session,
                        rec,
                        args.keywords,
                        args.match_any,
                        allow_live,
                    ): rec
                    for rec in to_check
                }
                # as_completed берем результаты по мере готовности
                for fut in as_completed(futures):
                    rec = futures[fut]
                    dom = rec.get("_domain", "")
                    try:
                        item = fut.result()
                        if item and per_domain.get(dom, 0) < args.limit:
                            rows_meta.append(item)
                            per_domain[dom] = per_domain.get(dom, 0) + 1
                    except Exception as e:
                        ERRORS.append(
                            {"stage": "process", "url": rec.get("url", ""), "error": str(e)})

                    # как только набрали лимит по всем доменам отменяем остальные задачи
                    # чтобы не тратить трафик
                    if all(per_domain.get(d, 0) >= args.limit for d in domains):
                        for pending in futures:
                            pending.cancel()
                        break
        else:
            # быстрый путь ищем по url без сети может ничего не найти
            for rec in candidates:
                dom = rec.get("_domain", "")
                if per_domain.get(dom, 0) >= args.limit:
                    continue
                url = rec.get("url", "")
                # тут match_any=true всегда одно слово в url найти легче
                if matches_keywords(url, args.keywords, match_any=True):
                    rows_meta.append({
                        "url": url,
                        "date": format_date(rec.get("timestamp", "")),
                        "title": title_from_url(url),
                        "snippet": "",
                        "domain": dom,
                    })
                    per_domain[dom] = per_domain.get(dom, 0) + 1

    rows = [[m["url"], m["date"], m["title"], m["snippet"]] for m in rows_meta]

    if not rows:
        print("Ничего не найдено — для поиска по тексту страниц добавьте флаг --show-text")
    else:
        headers = ["URL", "Дата архивации",
                   "Заголовок страницы", "Фрагмент текста"]
        print(tabulate(rows, headers=headers, tablefmt=args.style))
        log(f"Показано результатов: {len(rows)}")
        print_summary(rows_meta)
        if args.output:
            save_output(args.output, rows, rows_meta)

    # ошибки складываем в errors.json дописывая к предыдущим
    # удобно показать преподу что не сломалось а cc иногда лежит
    if ERRORS:
        prev: list[dict] = []
        path = Path("errors.json")
        if path.exists():
            try:
                prev = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                prev = []
        path.write_text(
            json.dumps(prev + ERRORS, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        log(f"Записано {len(ERRORS)} ошибок в errors.json")


if __name__ == "__main__":
    main()