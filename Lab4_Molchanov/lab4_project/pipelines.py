import hashlib
import logging
import re
import ftfy
from scrapy.exceptions import DropItem

logger = logging.getLogger(__name__)


class CleaningPipeline:
    # чистим текст от битых символов и лишних пробелов
    def process_item(self, item, spider):
        for field in ("title", "text", "store", "url"):
            val = item.get(field)
            if isinstance(val, str):
                # ftfy чинит кракозябры кодировки
                cleaned = ftfy.fix_text(val)
                cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
                item[field] = cleaned

        if isinstance(item.get("price"), str):
            item["price"] = ftfy.fix_text(item["price"]).strip().lower()

        return item


class DuplicationPipeline:
    # ищем дубликаты по хэшу url и заголовка
    def __init__(self):
        self.seen_hashes: set[str] = set()

    def process_item(self, item, spider):
        # склеиваем ключевые поля в одну строку
        key_str = f"{item.get('source_type', '')}|{item.get('url', '')}|{item.get('title', '')}"
        digest = hashlib.sha256(key_str.encode("utf-8")).hexdigest()

        if digest in self.seen_hashes:
            logger.debug("Дубликат отброшен: %s", item.get("title"))
            # DropItem выкидывает айтем из пайплайна
            raise DropItem(f"Duplicate item found: {item.get('title')}")

        self.seen_hashes.add(digest)
        return item


class ValidationPipeline:
    # проверяем что обязательные поля не пустые
    def process_item(self, item, spider):
        source_type = item.get("source_type")
        title = item.get("title")
        url = item.get("url")

        if not title or not url:
            raise DropItem(f"Missing title or url in item: {item}")

        # для новостей обязателен текст
        if source_type == "news":
            if not item.get("text"):
                raise DropItem(f"Missing news text for '{title}'")
        # для товаров обязательна цена
        elif source_type == "ecommerce":
            if item.get("price") in (None, ""):
                raise DropItem(f"Missing price for product '{title}'")

        return item