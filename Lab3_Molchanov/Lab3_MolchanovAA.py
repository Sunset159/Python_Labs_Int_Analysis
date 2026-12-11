import json
import re
from collections import deque
from datetime import date
from hashlib import md5
from pathlib import Path
from urllib.parse import quote

import bs4
import requests

# обязательно указываем свой user-agent по правилам викимедиа
HEADERS = {
    "User-Agent": "Lab3WikimediaCollector/1.0 (artemss10@mail.ru)"
}

RU_WP_API = "https://ru.wikipedia.org/w/api.php"
EN_WP_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKTIONARY_API = "https://ru.wiktionary.org/w/api.php"


def api_get(url: str, params: dict) -> dict:
    # formatversion=2 делает pages списком, а не словарем с ключами-номерами
    base_params = {"format": "json", "formatversion": "2"}
    base_params.update(params)
    resp = requests.get(url, params=base_params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()

# Сбор данных о предметной области (Википедия, Викиданные, Викисловарь, Wikimedia Commons) + граф связей (DOT)


def search_wikipedia_titles(query: str, api_url: str = RU_WP_API, limit: int = 5) -> list[str]:
    # поиск сидов для bfs
    data = api_get(api_url, {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": limit,
    })
    return [item["title"] for item in data.get("query", {}).get("search", [])]


def get_wp_article_details(title: str, api_url: str = RU_WP_API, max_links: int = 25, max_images: int = 5) -> dict | None:
    # всё за один запрос: преамбула, ссылки, картинки, q-id
    # plnamespace=0 оставляет только обычные статьи
    data = api_get(api_url, {
        "action": "query",
        "titles": title,
        "prop": "extracts|links|images|pageprops|info",
        "exintro": True,
        "explaintext": True,
        "plnamespace": 0,
        "pllimit": max_links,
        "imlimit": max_images,
        "inprop": "url",
    })
    pages = data.get("query", {}).get("pages", [])
    if not pages:
        return None
    page = pages[0]
    if page.get("missing"):
        return None

    links = [lnk["title"] for lnk in page.get("links", []) if "title" in lnk]
    images = [img["title"] for img in page.get("images", []) if "title" in img]
    wikidata_id = page.get("pageprops", {}).get("wikibase_item")

    return {
        "title": page.get("title"),
        "url": page.get("fullurl"),
        "wikidata_id": wikidata_id,
        "summary": (page.get("extract") or "")[:1000],
        "hyperlinks": links,
        "images": images,
    }


def get_wikidata_entity(qid: str | None) -> dict | None:
    # метка, описание и связи из викиданных
    if not qid:
        return None
    data = api_get(WIKIDATA_API, {
        "action": "wbgetentities",
        "ids": qid,
        "languages": "ru|en",
        "props": "labels|descriptions|claims",
    })
    entity = data.get("entities", {}).get(qid)
    if not entity:
        return None

    # локализация: ru -> en -> qid
    label = (
        entity.get("labels", {}).get("ru", {}).get("value")
        or entity.get("labels", {}).get("en", {}).get("value")
        or qid
    )
    desc = (
        entity.get("descriptions", {}).get("ru", {}).get("value")
        or entity.get("descriptions", {}).get("en", {}).get("value")
        or ""
    )

    # ищем связи (p31, p279, p361, p527)
    related_qids = []
    for prop in ("P31", "P279", "P361", "P527"):
        for claim in entity.get("claims", {}).get(prop, []):
            mainsnak = claim.get("mainsnak", {})
            datavalue = mainsnak.get("datavalue", {})
            # берем только ссылки на другие q-элементы
            if datavalue.get("type") == "wikibase-entityid":
                rel_id = datavalue.get("value", {}).get("id")
                if rel_id and rel_id not in related_qids:
                    related_qids.append(rel_id)

    return {
        "id": qid,
        "label": label,
        "description": desc,
        "url": f"https://www.wikidata.org/wiki/{qid}",
        "related_entities": related_qids[:15],
    }


def get_wiktionary_entry(term: str) -> dict:
    # ищем термин в викисловаре
    # убираем уточнения в скобках
    clean_term = term.split(" (")[0].strip().lower()
    data = api_get(WIKTIONARY_API, {
        "action": "query",
        "titles": clean_term,
        "prop": "extracts",
        "explaintext": True,
    })
    pages = data.get("query", {}).get("pages", [])
    extract = ""
    found = False
    if pages and not pages[0].get("missing"):
        found = True
        extract = (pages[0].get("extract") or "")[:600]

    # quote для кириллицы в url
    return {
        "term": clean_term,
        "found": found,
        "url": f"https://ru.wiktionary.org/wiki/{quote(clean_term)}",
        "extract": extract,
    }


def search_commons_files(query: str, limit: int = 5) -> list[dict]:
    # поиск медиа на commons
    # srnamespace=6 ищет только файлы
    data = api_get(COMMONS_API, {
        "action": "query",
        "list": "search",
        "srnamespace": 6,
        "srsearch": query,
        "srlimit": limit,
    })
    results = []
    for item in data.get("query", {}).get("search", []):
        title = item["title"]
        # пробелы меняем на _
        results.append({
            "title": title,
            "url": f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'))}",
        })
    return results


def crawl_domain(domain_query: str, min_articles: int = 32, max_articles: int = 40) -> dict:
    # обход статей в ширину (bfs) от сидов
    seed_titles = search_wikipedia_titles(domain_query, RU_WP_API, limit=5)
    if not seed_titles:
        raise ValueError(
            f"По запросу '{domain_query}' ничего не найдено в Википедии.")

    # deque быстрее на popleft чем обычный список
    queue = deque(seed_titles)
    visited: set[str] = set()
    articles: dict[str, dict] = {}
    edges: list[tuple[str, str]] = []

    while queue and len(articles) < max_articles:
        title = queue.popleft()
        if title in visited:
            continue
        visited.add(title)

        details = get_wp_article_details(title, RU_WP_API)
        if not details:
            continue

        # дополняем из wikidata и wiktionary
        wd_info = get_wikidata_entity(details["wikidata_id"])
        wikt_info = get_wiktionary_entry(title)

        details["wikidata"] = wd_info
        details["wiktionary"] = wikt_info
        articles[title] = details

        # кидаем новые ссылки в очередь пока не набрали нужное количество
        for linked_title in details["hyperlinks"]:
            if len(articles) + len(queue) < max_articles * 2 and linked_title not in visited:
                queue.append(linked_title)

    # строим ребра только между уже собранными узлами чтобы не было висячих стрелок
    collected_set = set(articles.keys())
    for src, info in articles.items():
        for dst in info["hyperlinks"]:
            if dst in collected_set and src != dst:
                edges.append((src, dst))

    commons_media = search_commons_files(domain_query, limit=8)

    return {
        "domain_query": domain_query,
        "articles_count": len(articles),
        "edges_count": len(edges),
        "articles": list(articles.values()),
        "edges": [{"source": s, "target": t} for s, t in edges],
        "commons_media": commons_media,
    }


def export_dot_graph(dataset: dict, dot_path: str = "domain_graph.dot") -> str:
    # экспорт графа в формат dot
    lines = ["digraph DomainArticles {"]
    lines.append('    rankdir=LR;')
    lines.append(
        '    node [shape=box, style="rounded,filled", fillcolor="#EBF5FB", fontname="Arial"];')

    def esc(s: str) -> str:
        # экранируем кавычки
        return s.replace("\\", "\\\\").replace('"', '\\"')

    # sorted для порядка
    article_titles = {a["title"] for a in dataset["articles"]}
    for title in sorted(article_titles):
        lines.append(f'    "{esc(title)}";')

    # убираем дубли ребер
    seen_edges = set()
    for edge in dataset["edges"]:
        pair = (edge["source"], edge["target"])
        if pair not in seen_edges:
            seen_edges.add(pair)
            lines.append(f'    "{esc(pair[0])}" -> "{esc(pair[1])}";')

    lines.append("}")
    dot_content = "\n".join(lines)
    Path(dot_path).write_text(dot_content, encoding="utf-8")
    return dot_path

# Дополнительная функция: Picture of the Day (POTD) + описание


def download_picture_of_the_day(
    target_date: date | None = None,
    out_dir: str = "potd_output",
) -> tuple[Path, Path]:
    # скачиваем картинку дня и описание
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    date_iso = (target_date or date.today()).isoformat()
    template_title = f"Template:Potd/{date_iso}"

    # action=parse дает html и список картинок на странице
    parse_data = api_get(COMMONS_API, {
        "action": "parse",
        "page": template_title,
        "prop": "text|images",
    })
    parse_obj = parse_data.get("parse", {})
    html_text = parse_obj.get("text", "")
    images = parse_obj.get("images", [])

    if not images:
        raise RuntimeError(
            f"Не удалось найти изображение для {template_title} на Wikimedia Commons.")

    raw_filename = images[0]
    # пробелы меняем на подчеркивания
    clean_filename = raw_filename.replace(" ", "_")

    # вытаскиваем описание из html
    soup = bs4.BeautifulSoup(html_text, "html.parser")
    desc_div = soup.find("div", class_="description")
    if desc_div:
        description = desc_div.get_text(" ", strip=True)
    else:
        # fallback на весь текст
        description = soup.get_text(" ", strip=True)
    description = re.sub(r"\s+", " ", description).strip()

    # путь строится по md5 хэшу от имени файла
    # формат: /h[0]/h[0:2]/filename
    md5_hash = md5(clean_filename.encode("utf-8")).hexdigest()
    encoded_name = quote(clean_filename)
    image_url = (
        f"https://upload.wikimedia.org/wikipedia/commons/"
        f"{md5_hash[0]}/{md5_hash[0:2]}/{encoded_name}"
    )

    img_resp = requests.get(image_url, headers=HEADERS, timeout=30)
    img_resp.raise_for_status()

    img_file = out_path / clean_filename
    img_file.write_bytes(img_resp.content)

    # меняем расширение на txt
    txt_file = img_file.with_suffix(".txt")
    txt_file.write_text(
        f"Date: {date_iso}\nSource URL: {image_url}\n\nDescription:\n{description}\n",
        encoding="utf-8",
    )

    return img_file, txt_file


if __name__ == "__main__":
    domain = input("Введите предметную область (например, 'Квантовая механика'): ").strip(
    ) or "Квантовая механика"

    print(f"Собираю данные по теме: {domain}...")
    # 32 с запасом чтобы точно перекрыть требуемые 30
    dataset = crawl_domain(domain_query=domain,
                           min_articles=32, max_articles=35)

    json_path = Path("wikimedia_domain_data.json")
    json_path.write_text(json.dumps(
        dataset, ensure_ascii=False, indent=2), encoding="utf-8")
    dot_path = export_dot_graph(dataset, "domain_graph.dot")

    print(
        f"Готово! Собрано статей: {dataset['articles_count']}, связей в графе: {dataset['edges_count']}.")
    print(f"JSON сохранён: {json_path.resolve()}")
    print(f"DOT-граф сохранён: {Path(dot_path).resolve()}")

    print("Скачиваю Picture of the Day...")
    img_path, txt_path = download_picture_of_the_day()
    print(f"Картинка сохранена: {img_path.resolve()}")
    print(f"Описание сохранено: {txt_path.resolve()}")
