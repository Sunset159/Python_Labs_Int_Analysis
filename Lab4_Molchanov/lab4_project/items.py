import scrapy

class BaseRecordItem(scrapy.Item):
    # общая модель для новостей и товаров
    source_type = scrapy.Field()   # news или ecommerce
    title = scrapy.Field()         # заголовок или название товара
    url = scrapy.Field()           # ссылка на элемент
    text = scrapy.Field()          # текст статьи или описание
    price = scrapy.Field()         # цена (для товаров)
    rating = scrapy.Field()        # рейтинг (для товаров)
    store = scrapy.Field()         # магазин или источник
    published_at = scrapy.Field()  # дата публикации (для новостей)
    matched_keywords = scrapy.Field() # какие слова совпали