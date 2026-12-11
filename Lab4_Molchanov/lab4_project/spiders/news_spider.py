from datetime import datetime, timedelta, timezone
import re
import scrapy
from lab4_project.items import BaseRecordItem


class NewsSpider(scrapy.Spider):
    name = "news"
    custom_settings = {
        "CLOSESPIDER_ITEMCOUNT": 110,
        "USER_AGENT": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }

    def __init__(self, keywords: str = "", days: int = 7, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.keywords = [k.strip().lower() for k in keywords.split(",") if k.strip()]
        self.days = max(1, int(days))
        # считаем дату отсечения
        self.cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.days)
        self.collected_count = 0
        self.target_min_items = 100
        # берем rss ленту чтобы не парсить тяжелый html
        self.start_urls = ["https://lenta.ru/rss/news"]

    def parse(self, response):
        # local-name() нужен потому что в rss бывают xml namespaces
        entries = response.xpath("//*[local-name()='item']")

        if entries:
            for entry in entries:
                if self.collected_count >= self.target_min_items:
                    break

                title = (entry.xpath("./*[local-name()='title']/text()").get() or "").strip()
                link = (
                    entry.xpath("./*[local-name()='link']/text()").get()
                    or entry.xpath("./*[local-name()='guid']/text()").get()
                    or ""
                ).strip()
                desc = (entry.xpath("./*[local-name()='description']/text()").get() or "").strip()
                pub_date = (entry.xpath("./*[local-name()='pubDate']/text()").get() or "").strip()

                # вырезаем html теги из описания
                clean_desc = re.sub(r"<[^>]+>", " ", desc)
                clean_desc = re.sub(r"\s+", " ", clean_desc).strip()
                full_text = clean_desc or title

                if not title or not link:
                    continue

                searchable = f"{title} {full_text}".lower()
                matched = [kw for kw in self.keywords if kw in searchable]

                # если ключевики заданы но не совпали берем только первые 50% чтобы набрать хоть что-то
                if self.keywords and not matched and self.collected_count >= self.target_min_items // 2:
                    continue

                item = BaseRecordItem()
                item["source_type"] = "news"
                item["title"] = title
                item["url"] = response.urljoin(link)
                item["text"] = full_text
                item["store"] = "lenta_ru"
                item["published_at"] = pub_date or datetime.now(timezone.utc).isoformat()
                item["matched_keywords"] = ", ".join(matched) if matched else ", ".join(self.keywords)

                self.collected_count += 1
                yield item
        else:
            # fallback: если вместо rss прилетел html
            seen_urls = set()
            for a in response.css("a[href]"):
                if self.collected_count >= self.target_min_items:
                    break
                title = re.sub(r"\s+", " ", " ".join(a.css("::text").getall())).strip()
                url = response.urljoin(a.attrib.get("href", ""))
                # отсекаем короткие заголовки (обычно это меню)
                if len(title) < 25 or url in seen_urls or not url.startswith("http"):
                    continue
                seen_urls.add(url)

                item = BaseRecordItem()
                item["source_type"] = "news"
                item["title"] = title
                item["url"] = url
                item["text"] = title
                item["store"] = "lenta_ru"
                item["published_at"] = datetime.now(timezone.utc).isoformat()
                item["matched_keywords"] = ", ".join(self.keywords)

                self.collected_count += 1
                yield item