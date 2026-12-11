from __future__ import annotations

import importlib.metadata
import inspect
import sys
import types


def _install_compat_shims() -> None:
    # патчим старые api: pkg_resources и inspect.getargspec убрали в новых python (3.12+)
    # rutermextract до сих пор их импортирует при import — без шима падает на старте
    if "pkg_resources" not in sys.modules:
        stub = types.ModuleType("pkg_resources")

        class _Dist:
            def __init__(self, dist: importlib.metadata.Distribution) -> None:
                self._dist = dist
                self.project_name = dist.metadata.get("Name", "")
                # pkg_resources хранил ключ в нижнем регистре с дефисами — повторяем формат
                self.key = self.project_name.lower().replace("_", "-")
                self.version = dist.version
                self.location = str(getattr(dist, "_path", ""))

            def as_requirement(self) -> str:
                return f"{self.project_name}=={self.version}"

        class _WorkingSet:
            # фейковый workingset: минимальный api, чтобы чужие библиотеки не упали на старте
            def __init__(self, entries: list[str] | None = None) -> None:
                self.entries = entries if entries is not None else sys.path
                self._dists = [_Dist(d) for d in importlib.metadata.distributions()]
                self.by_key = {d.key: d for d in self._dists if d.key}

            def __iter__(self):
                return iter(self._dists)

            def require(self, *requirements: str):
                return self._dists

            def iter_entry_points(
                self, group: str | None = None, name: str | None = None
            ):
                eps = importlib.metadata.entry_points()
                selected = eps.select(group=group) if group else eps
                for ep in selected:
                    if name is None or ep.name == name:
                        yield ep

        def _get_distribution(dist_name: str) -> _Dist:
            return _Dist(importlib.metadata.distribution(dist_name))

        ws = _WorkingSet()
        stub.WorkingSet = _WorkingSet  # type: ignore[attr-defined]
        stub.working_set = ws  # type: ignore[attr-defined]
        stub.get_distribution = _get_distribution  # type: ignore[attr-defined]
        stub.Distribution = _Dist  # type: ignore[attr-defined]
        sys.modules["pkg_resources"] = stub

    if not hasattr(inspect, "getargspec"):
        # getfullargspec возвращает больше полей — оборачиваем и отдаём старый формат
        def _getargspec(func: object) -> inspect.FullArgSpec:
            spec = inspect.getfullargspec(func)  # type: ignore[arg-type]
            return inspect.FullArgSpec(
                args=spec.args,
                varargs=spec.varargs,
                varkw=spec.varkw,
                defaults=spec.defaults,
                kwonlyargs=spec.kwonlyargs,
                kwonlydefaults=spec.kwonlydefaults,
                annotations=spec.annotations,
            )

        inspect.getargspec = _getargspec  # type: ignore[attr-defined]


# вызываем до импорта bs4/graphviz/rutermextract, иначе они упадут на старых api
_install_compat_shims()

# e402 отключаем вручную — импорты после кода, но так нужно из-за шима выше
import hashlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from collections import Counter  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import urljoin, urlparse  # noqa: E402

import bs4  # noqa: E402
import graphviz  # noqa: E402
import requests  # noqa: E402
from graphviz import Digraph  # noqa: E402

try:
    # опциональная зависимость: если rutermextract не встал, скрипт всё равно живёт
    from rutermextract import TermExtractor
except Exception:
    TermExtractor = None  # type: ignore[assignment,misc]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("met_graph")

# требование лабы — минимум 25 качественных ресурсов, иначе граф не зачёт
MIN_RESOURCES = 25

SEED_URLS: list[str] = [
    "https://ru.wikipedia.org/wiki/Чёрная_металлургия",
    "https://ru.wikipedia.org/wiki/Цветная_металлургия",
    "https://ru.wikipedia.org/wiki/Доменная_печь",
    "https://ru.wikipedia.org/wiki/Прокатный_стан",
    "https://ru.wikipedia.org/wiki/Металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Магнитогорский_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Новолипецкий_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Северсталь",
    "https://ru.wikipedia.org/wiki/Евраз",
    "https://ru.wikipedia.org/wiki/Металлоинвест",
    "https://ru.wikipedia.org/wiki/Норникель",
    "https://ru.wikipedia.org/wiki/Русал",
    "https://ru.wikipedia.org/wiki/Трубная_металлургическая_компания",
    "https://ru.wikipedia.org/wiki/Объединённая_металлургическая_компания",
    "https://ru.wikipedia.org/wiki/Череповецкий_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Нижнетагильский_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Западно-Сибирский_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Карагандинский_металлургический_комбинат",
    "https://ru.wikipedia.org/wiki/Белорусский_металлургический_завод",
    "https://ru.wikipedia.org/wiki/Плавка",
    "https://ru.wikipedia.org/wiki/Агломерация_(металлургия)",
    "https://ru.wikipedia.org/wiki/Ферросплавы",
    "https://ru.wikipedia.org/wiki/Обогащение_полезных_ископаемых",
    "https://ru.wikipedia.org/wiki/Металлургия_России",
    "https://ru.wikipedia.org/wiki/Карельский_окатыш",
    "https://ru.wikipedia.org/wiki/Северсталь-метиз",
    "https://www.prometall.info/analitika/kak_rossiyskie_metallurgi_zamenyayut_sap",
    "https://www.cnews.ru/news/line/2021-12-28_severstal_pereshla_na",
    "http://www.rudmet.com/news/4501",
]

# по этим маркерам решаем, что ссылка «в тему» — проверяем и url, и текст анкора
DOMAIN_KEYWORDS = (
    "металл",
    "сталь",
    "чугун",
    "прокат",
    "домн",
    "плавк",
    "руда",
    "кокс",
    "ферросплав",
    "алюмин",
    "медь",
    "никел",
    "комбинат",
    "шихт",
    "шлак",
    "слиток",
    "конвертер",
    "мартен",
    "окатыш",
    "литей",
)

# бинарники и офисные файлы — beautifulsoup из них ничего осмысленного не достанет
BAD_URL_EXTENSIONS = (
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
    ".rar",
    ".7z",
)

# страницы с такими заголовками — обычно мусорные заглушки, в отчёт их не берём
BAD_TITLE_PHRASES = (
    "без заголовка",
    "новости и пресс-релизы",
    "авиакомпания",
    "значения)",
)

# мусорные термины, которые просачиваются из pdf/навигации — выкидываем при очистке
NOISE_TERMS = {
    "endobj",
    "endstream",
    "stream",
    "obj",
    "дата обращения",
    "обращения",
    "архивировано",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
    "aluminum",
    "brent",
    "coffee",
    "corn",
    "ftse",
    "comp",
}

# свои стоп-слова — стандартный русский список + типичные «пустые» слова из вики
STOP_WORDS = {
    "который",
    "которые",
    "которая",
    "которое",
    "также",
    "более",
    "менее",
    "очень",
    "можно",
    "нужно",
    "быть",
    "были",
    "была",
    "было",
    "этот",
    "эта",
    "эти",
    "того",
    "том",
    "для",
    "при",
    "без",
    "над",
    "под",
    "из",
    "от",
    "до",
    "по",
    "со",
    "во",
    "или",
    "как",
    "что",
    "его",
    "её",
    "их",
    "год",
    "года",
    "году",
    "лет",
    "дата",
    "обращения",
    "архивировано",
}


@dataclass
class ResourceNode:
    # вершина графа = ресурс (url) с заголовком, текстом и терминами
    node_id: str
    url: str
    title: str
    text: str
    terms: list[str] = field(default_factory=list)


class MetallurgyGraphBuilder:
    def __init__(
        self,
        cache_dir: Path = Path(".cache_pages"),
        top_k_terms: int = 12,
        min_shared_terms: int = 2,
        max_edges_per_node: int = 3,
        request_delay: float = 1.6,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.top_k_terms = top_k_terms
        self.min_shared_terms = min_shared_terms
        self.max_edges_per_node = max_edges_per_node
        # не долбим википедию чаще раза в 1.2с — иначе быстро получим 429 и бан
        self.request_delay = max(request_delay, 1.2)

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "MetallurgyGraphLab/1.0 (student@university.ru)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            }
        )

        self.term_extractor = None
        if TermExtractor is not None:
            try:
                self.term_extractor = TermExtractor()
            except Exception as exc:
                logger.warning(
                    "TermExtractor недоступен (%s), используется резервный экстрактор",
                    exc,
                )

    def _cache_path(self, url: str) -> Path:
        # имя файла — sha256 от url: не тащим в имя /:?=& и не упираемся в лимит длины
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"{digest}.json"

    @staticmethod
    def _is_valid_url(url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        path_lower = parsed.path.lower()
        if any(path_lower.endswith(ext) for ext in BAD_URL_EXTENSIONS):
            return False
        # служебные страницы википедии — не ресурсы по теме, а инфраструктура
        if "файл:" in path_lower or "служебная:" in path_lower or "категория:" in path_lower:
            return False
        return True

    def fetch_html(self, url: str) -> str | None:
        if not self._is_valid_url(url):
            return None

        # если страница уже в кэше и не обрезана — второй раз в сеть не ходим
        cached = self._cache_path(url)
        if cached.exists():
            data = json.loads(cached.read_text(encoding="utf-8"))
            html = data.get("html")
            if isinstance(html, str) and len(html) > 200:
                return html

        for attempt in range(3):
            try:
                resp = self.session.get(url, timeout=15)
                if resp.status_code == 429:
                    # 429 = слишком много запросов — ждём с нарастающей паузой
                    wait_sec = 2.5 * (attempt + 1)
                    logger.warning("429 на %s, ждём %.1f сек...", url, wait_sec)
                    time.sleep(wait_sec)
                    continue
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "").lower()
                # pdf/бинарник под видом html — пропускаем, парсить нечего
                if "pdf" in content_type or "octet-stream" in content_type:
                    return None
                resp.encoding = resp.apparent_encoding or "utf-8"
                html = resp.text
                cached.write_text(
                    json.dumps({"url": url, "html": html}, ensure_ascii=False),
                    encoding="utf-8",
                )
                time.sleep(self.request_delay)
                return html
            except requests.RequestException as exc:
                if attempt == 2:
                    logger.warning("Не удалось загрузить %s: %s", url, exc)
                    return None
                time.sleep(1.5)
        return None

    @staticmethod
    def parse_title_and_text(html: str) -> tuple[str, str]:
        soup = bs4.BeautifulSoup(html, "html.parser")
        # выкидываем мусорные блоки: в nav/footer/aside/table почти нет полезного текста
        for tag in soup(
            [
                "script",
                "style",
                "noscript",
                "nav",
                "footer",
                "aside",
                "table",
                "form",
            ]
        ):
            tag.decompose()

        # h1 точнее title: в title часто приписан «— википедия» и прочий шум
        title_el = soup.find("h1") or soup.find("title")
        title = title_el.get_text(" ", strip=True) if title_el else "Без заголовка"
        title = re.sub(r"\s+", " ", title)[:120]

        # берём только смысловые блоки (p/li/h2/h3), а не get_text всего body — так чище
        container = soup.find("main") or soup.find("article") or soup.body or soup
        blocks = [
            el.get_text(" ", strip=True)
            for el in container.find_all(["p", "li", "h2", "h3"])
        ]
        clean_text = re.sub(r"\s+", " ", " ".join(blocks)).strip()
        return title, clean_text

    @classmethod
    def _is_quality_resource(cls, title: str, text: str) -> bool:
        # <400 символов — это почти наверняка заглушка, 404 или редирект
        if len(text) < 400:
            return False
        title_lower = title.lower()
        if any(bad in title_lower for bad in BAD_TITLE_PHRASES):
            return False
        # endobj/endstream — следы pdf, которые притворились html-страницей
        if "endobj" in text or "endstream" in text:
            return False
        return True

    @classmethod
    def extract_candidate_links(cls, base_url: str, html: str) -> list[str]:
        soup = bs4.BeautifulSoup(html, "html.parser")
        found: list[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            # якоря и mailto/javascript — не страницы, а действия
            if href.startswith("#") or href.startswith(("mailto:", "javascript:")):
                continue
            # urljoin — потому что в вики ссылки относительные (/wiki/...)
            full_url = urljoin(base_url, href).split("#")[0]
            if not cls._is_valid_url(full_url):
                continue
            anchor_text = a.get_text(" ", strip=True).lower()
            # проверяем и url, и текст анкора — одной проверки мало (бывает "тык")
            target_blob = f"{full_url.lower()} {anchor_text}"
            if any(kw in target_blob for kw in DOMAIN_KEYWORDS):
                found.append(full_url)
        return found

    @staticmethod
    def _clean_term(phrase: str) -> str | None:
        # срезаем пунктуацию по краям и нормализуем пробелы
        cleaned = re.sub(r"\s+", " ", phrase.lower()).strip(" ,.;:!?\"'()«»[]")
        if len(cleaned) < 3 or cleaned.isdigit():
            return None
        # если в строке нет ни одной буквы — это число/символы, не термин
        if not re.search(r"[а-яёa-z]", cleaned):
            return None
        if cleaned in NOISE_TERMS or cleaned in STOP_WORDS:
            return None
        # ловим случаи, когда шумное слово сидит внутри фразы типа "дата обращения"
        if any(noise in cleaned.split() for noise in NOISE_TERMS):
            return None
        return cleaned

    def _fallback_terms(self, text: str) -> list[str]:
        # резервный экстрактор на случай, если rutermextract недоступен
        words = [
            w
            for w in re.findall(r"[а-яёa-z]{4,}", text.lower())
            if w not in STOP_WORDS and w not in NOISE_TERMS
        ]
        counts = Counter(words)
        bigrams = Counter(
            f"{words[i]} {words[i + 1]}"
            for i in range(len(words) - 1)
            if words[i] != words[i + 1]
        )
        scored: list[tuple[float, str]] = []
        # биграммы весят в 1.5 раза больше — «доменная печь» информативнее «печь»
        for phrase, cnt in bigrams.items():
            if cnt >= 2:  # одиночные биграммы — почти всегда случайность
                scored.append((cnt * 1.5, phrase))
        for word, cnt in counts.items():
            scored.append((float(cnt), word))

        scored.sort(key=lambda item: (-item[0], item[1]))
        result: list[str] = []
        seen: set[str] = set()
        for _, raw_term in scored:
            term = self._clean_term(raw_term)
            if term and term not in seen:
                seen.add(term)
                result.append(term)
            if len(result) >= self.top_k_terms:
                break
        return result

    def extract_terms(self, text: str) -> list[str]:
        if not text:
            return []
        # rutermextract на длинных текстах тормозит нелинейно — режем до 18к символов
        sample = text[:18000]

        if self.term_extractor is not None:
            try:
                extracted = self.term_extractor(sample)
                ranked: list[tuple[float, str]] = []
                for term in extracted:
                    phrase = self._clean_term(term.normalized)
                    if not phrase:
                        continue
                    # многословные термины чуть поднимаем — они точнее одиночных слов
                    score = float(term.count) * (1.0 + 0.25 * (len(phrase.split()) - 1))
                    ranked.append((score, phrase))

                ranked.sort(key=lambda item: (-item[0], item[1]))
                unique_terms: list[str] = []
                seen: set[str] = set()
                for _, phrase in ranked:
                    if phrase not in seen:
                        seen.add(phrase)
                        unique_terms.append(phrase)
                    if len(unique_terms) >= self.top_k_terms:
                        break
                # <3 терминов — доверия мало, fallback обычно даёт больше сигнала
                if len(unique_terms) >= 3:
                    return unique_terms
            except Exception as exc:
                # упал один раз — отключаем насовсем, чтобы не мучить каждую страницу
                logger.warning("Сбой TermExtractor (%s), переключаемся на fallback", exc)
                self.term_extractor = None

        return self._fallback_terms(sample)

    def collect_resources(
        self,
        seed_urls: list[str],
        min_count: int = MIN_RESOURCES,
        max_total: int = 28,
    ) -> list[ResourceNode]:
        # bfs: сначала сиды, потом ссылки с них, потом ссылки с ссылок — пока не наберём минимум
        queue: list[str] = list(dict.fromkeys(seed_urls))  # dict.fromkeys — дедуп с сохранением порядка
        visited: set[str] = set()
        nodes: list[ResourceNode] = []

        while queue and len(nodes) < max_total:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)

            html = self.fetch_html(url)
            if not html:
                continue

            title, text = self.parse_title_and_text(html)
            if not self._is_quality_resource(title, text):
                logger.debug("Пропущен ресурс %s (%s)", title, url)
                continue

            terms = self.extract_terms(text)
            if not terms:
                continue

            node_id = f"res_{len(nodes) + 1:02d}"
            nodes.append(
                ResourceNode(
                    node_id=node_id,
                    url=url,
                    title=title,
                    text=text,
                    terms=terms,
                )
            )
            logger.info("[%d] %s | терминов: %d | %s", len(nodes), node_id, len(terms), title)

            # ходим по ссылкам только пока не набрали минимум — иначе можно ползти бесконечно
            # len(queue) < 150 — защита от разбухания очереди
            if len(nodes) < min_count and len(queue) < 150:
                for next_url in self.extract_candidate_links(url, html):
                    if next_url not in visited and next_url not in queue:
                        queue.append(next_url)

        if len(nodes) < min_count:
            raise RuntimeError(
                f"Собрано только {len(nodes)} ресурсов из требуемых минимум {min_count}"
            )
        return nodes

    @staticmethod
    def _escape_dot(value: str) -> str:
        # в dot кавычки и бэкслеши внутри строк надо экранировать, иначе syntax error
        return value.replace("\\", "\\\\").replace('"', '\\"')

    def build_dot(self, nodes: list[ResourceNode]) -> str:
        lines: list[str] = [
            "digraph MetallurgyResources {",
            '    graph [rankdir=LR, overlap=false, splines=true, fontname="Arial"];',
            '    node [shape=box, style="rounded,filled", fillcolor="#eef4fb", '
            'color="#2b5c8f", fontname="Arial", fontsize=10];',
            '    edge [color="#5a6b7c", fontname="Arial", fontsize=8];',
            "",
        ]

        # комментарии с терминами прямо в dot — удобно смотреть в исходнике
        for node in nodes:
            terms_preview = ", ".join(node.terms[:6])
            lines.append(
                f"    // {self._escape_dot(node.node_id)} ({self._escape_dot(node.title)}): "
                f"{self._escape_dot(terms_preview)}"
            )
        lines.append("")

        for node in nodes:
            # длинные заголовки режем — иначе вершины становятся огромными
            short_title = node.title if len(node.title) <= 38 else node.title[:35] + "..."
            label = f"{node.node_id}\\n{short_title}"
            lines.append(
                f'    "{self._escape_dot(node.node_id)}" '
                f'[label="{self._escape_dot(label)}", tooltip="{self._escape_dot(node.url)}"];'
            )
        lines.append("")

        term_sets = {n.node_id: set(n.terms) for n in nodes}
        edge_count = 0

        for src in nodes:
            candidates: list[tuple[int, str, list[str]]] = []
            for dst in nodes:
                if src.node_id == dst.node_id:
                    continue
                common = sorted(term_sets[src.node_id] & term_sets[dst.node_id])
                # ребро только если общих терминов хватает — иначе граф превращается в клику
                if len(common) >= self.min_shared_terms:
                    candidates.append((len(common), dst.node_id, common))

            # сортируем по числу общих терминов — самые сильные связи вперёд
            candidates.sort(key=lambda item: (-item[0], item[1]))
            # оставляем top-k рёбер с каждого узла, иначе получается каша даже для 25 вершин
            for _, dst_id, common in candidates[: self.max_edges_per_node]:
                edge_label = ", ".join(common[:3])
                lines.append(
                    f'    "{self._escape_dot(src.node_id)}" -> "{self._escape_dot(dst_id)}" '
                    f'[label="{self._escape_dot(edge_label)}", weight={len(common)}];'
                )
                edge_count += 1

        lines.append("}")
        logger.info("Сформирован DOT-граф: %d вершин, %d рёбер", len(nodes), edge_count)
        return "\n".join(lines) + "\n"

    def render_graph(
        self, dot_source: str, output_base: Path = Path("metallurgy_graph")
    ) -> Path:
        # два формата на выходе: .dot (читаемый исходник) и .png (для отчёта)
        dot_path = output_base.with_suffix(".dot")
        dot_path.write_text(dot_source, encoding="utf-8")
        logger.info("DOT-файл сохранён: %s", dot_path)

        try:
            _ = Digraph(comment="Metallurgy Information Resources")
            rendered = graphviz.Source(dot_source)
            rendered.render(filename=str(output_base), format="png", cleanup=True)
            logger.info("PNG-визуализация сохранена: %s.png", output_base)
        except Exception as exc:
            # graphviz может не стоять как системный пакет — тогда png не будет, но dot остаётся
            logger.warning(
                "Не удалось отрисовать PNG через graphviz (%s). "
                "DOT-файл готов, для рендера установите системный пакет graphviz",
                exc,
            )
        return dot_path


def main() -> None:
    # параметры из методички: 12 терминов на узел, >=2 общих терминов для ребра, до 3 рёбер с узла
    builder = MetallurgyGraphBuilder(
        top_k_terms=12,
        min_shared_terms=2,
        max_edges_per_node=3,
    )
    resources = builder.collect_resources(
        seed_urls=SEED_URLS,
        min_count=MIN_RESOURCES,
        max_total=28,
    )
    dot_code = builder.build_dot(resources)
    builder.render_graph(dot_code, output_base=Path("metallurgy_graph"))


if __name__ == "__main__":
    main()