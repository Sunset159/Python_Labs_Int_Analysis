BOT_NAME = "lab4_project"

SPIDER_MODULES = ["lab4_project.spiders"]
NEWSPIDER_MODULE = "lab4_project.spiders"

# robots выключаем чтобы не блокировало парсинг
ROBOTSTXT_OBEY = False
USER_AGENT = "Lab4ScrapyBot/1.0 (artemss10@mail.ru)"

# настраиваем playwright для рендера js
DOWNLOAD_HANDLERS = {
    "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
    "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
}
# twisted должен работать через asyncio чтобы playright завелся
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
PLAYWRIGHT_BROWSER_TYPE = "chromium"
# headless=true запускает браузер без окна
PLAYWRIGHT_LAUNCH_OPTIONS = {"headless": True}

# ретраи для 429 и 503
RETRY_ENABLED = True
RETRY_TIMES = 4
RETRY_HTTP_CODES = [429, 500, 502, 503, 504, 522, 524, 408]

# заменяем стандартный middleware на свой с логами
DOWNLOADER_MIDDLEWARES = {
    "scrapy.downloadermiddlewares.retry.RetryMiddleware": None,
    "lab4_project.middlewares.CustomRetryMiddleware": 550,
}

# порядок пайплайнов: очистка -> дедупликация -> валидация
ITEM_PIPELINES = {
    "lab4_project.pipelines.CleaningPipeline": 100,
    "lab4_project.pipelines.DuplicationPipeline": 200,
    "lab4_project.pipelines.ValidationPipeline": 300,
}

LOG_LEVEL = "INFO"
FEED_EXPORT_ENCODING = "utf-8"