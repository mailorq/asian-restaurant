import sys

from django.http import JsonResponse
from psycopg_pool import PoolTimeout


def _pool_exhausted(exc: BaseException | None) -> bool:
    # django re raises the pool's PoolTimeout as its own OperationalError
    while exc is not None:
        if isinstance(exc, PoolTimeout):
            return True
        exc = exc.__cause__
    return False


def server_error(request):
    if _pool_exhausted(sys.exc_info()[1]):
        response = JsonResponse(
            {"code": "unavailable", "detail": "Помощник временно недоступен"}, status=503
        )
        response["Retry-After"] = "1"
        return response
    return JsonResponse({"code": "error", "detail": "Не получилось ответить"}, status=500)
