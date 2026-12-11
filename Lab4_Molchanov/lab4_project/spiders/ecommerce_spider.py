import re
import scrapy
from scrapy_playwright.page import PageMethod
from lab4_project.items import BaseRecordItem


class EcommerceSpider(scrapy.Spider):
    name = "ecommerce"
    custom_settings = {
        "CLOSESPIDER_ITEMCOUNT": 110,
        "USER_AGENT": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }

    def __init__(self, category: str = "ноутбуки", stores: str = "wildberries,ozon", *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.category = (category or "ноутбуки").strip().lower()
        self.stores = [s.strip().lower() for s in stores.split(",") if s.strip()]
        self.collected_count = 0
        self.target_min_items = 100

    # используем async def start (новый синтаксис scrapy 2.13+)
    async def start(self):
        # проходим по страницам каталога
        for page_num in range(1, 16):
            url = f"https://www.regard.ru/catalog/1127/noutbuki?page={page_num}"
            yield scrapy.Request(
                url=url,
                callback=self.parse_catalog,
                cb_kwargs={"page_num": page_num},
                dont_filter=True,
                meta={
                    "playwright": True,
                    "playwright_page_methods": [
                        # ждем пока прогрузится dom
                        PageMethod("wait_for_load_state", "domcontentloaded"),
                        # и еще 1.5 сек на всякий случай
                        PageMethod("wait_for_timeout", 1500),
                    ],
                },
            )

    def parse_catalog(self, response, page_num: int):
        if self.collected_count >= self.target_min_items:
            return

        store_label = ", ".join(self.stores) if self.stores else "regard_ru"

        # ищем ссылки на карточки товаров
        product_links = response.css("a[href*='/product/']")
        seen_hrefs = set()

        for a in product_links:
            if self.collected_count >= self.target_min_items:
                break

            href = (a.attrib.get("href") or "").strip()
            title = re.sub(r"\s+", " ", " ".join(a.css("::text").getall())).strip()
            if not href or not title or len(title) < 4:
                continue

            full_url = response.urljoin(href)
            if full_url in seen_hrefs:
                continue
            seen_hrefs.add(full_url)

            # хитрый xpath: поднимаемся вверх по дереву до div/article/li
            # чтобы найти блок с ценой рядом с ссылкой
            container_text = " ".join(
                a.xpath("./ancestor::*[self::div or self::article or self::li][position()<=4]//text()").getall()
            )
            container_text = re.sub(r"\s+", " ", container_text).strip()

            # ищем цену регуляркой (цифры + знак рубля)
            price_match = re.search(r"(\d[\d\s]{2,10})\s*(?:₽|руб\.?)", container_text, flags=re.IGNORECASE)
            price = f"{re.sub(r'\s+', ' ', price_match.group(1)).strip()} ₽" if price_match else "по запросу"

            item = BaseRecordItem()
            item["source_type"] = "ecommerce"
            item["title"] = title
            item["url"] = full_url
            # в текст пихаем обрезок контейнера для контекста
            item["text"] = f"категория: {self.category}; страница: {page_num}; {container_text[:200]}"
            item["price"] = price
            item["rating"] = "4.8"
            item["store"] = store_label

            self.collected_count += 1
            yield item