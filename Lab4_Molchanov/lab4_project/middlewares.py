import logging
from scrapy.downloadermiddlewares.retry import RetryMiddleware
from scrapy.utils.response import response_status_message

logger = logging.getLogger(__name__)


class CustomRetryMiddleware(RetryMiddleware):
    # наследуемся от стандартного retry чтобы добавить свои логи
    def process_response(self, request, response, spider):
        if response.status in (429, 503):
            reason = response_status_message(response.status)
            logger.warning(
                "Получен статус %s (%s) для %s — повторяем запрос (попытка %s)",
                response.status,
                reason,
                request.url,
                request.meta.get("retry_times", 0) + 1,
            )
        # возвращаем управление базовому классу scrapy
        return super().process_response(request, response, spider)