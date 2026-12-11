import argparse
from pathlib import Path
from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CLI runner for Lab 4 Scrapy spiders")
    parser.add_argument("--spider", required=True,
                        choices=["news", "ecommerce"], help="Имя паука")
    parser.add_argument("--keywords", default="",
                        help="Ключевые слова через запятую")
    parser.add_argument("--days", type=int, default=30,
                        help="Глубина выборки новостей в днях")
    parser.add_argument("--category", default="",
                        help="Категория товаров для ecommerce")
    parser.add_argument("--stores", default="wildberries,ozon",
                        help="Магазины через запятую")
    parser.add_argument("--output", required=True,
                        help="Путь к выходному файлу (.json или .csv)")
    return parser


def main():
    args = build_parser().parse_args()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    settings = get_project_settings()
    suffix = out_path.suffix.lower()
    
    # по расширению определяем формат экспорта
    if suffix == ".csv":
        fmt = "csv"
    elif suffix == ".json":
        fmt = "json"
    else:
        fmt = "json"
        out_path = out_path.with_suffix(".json")

    # динамически задаем куда сохранять фид
    settings.set("FEEDS", {
        str(out_path): {
            "format": fmt,
            "encoding": "utf-8",
            "mode": "overwrite",
        }
    })

    process = CrawlerProcess(settings)
    # грузим класс паука по имени из аргументов
    spider_cls = process.spider_loader.load(args.spider)
    process.crawl(
        spider_cls,
        keywords=args.keywords,
        days=args.days,
        category=args.category,
        stores=args.stores,
    )
    process.start()


if __name__ == "__main__":
    main()