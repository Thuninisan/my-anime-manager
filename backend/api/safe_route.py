"""避免校验错误回显敏感字段。"""

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import IntegrityError


class SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                response = await handler(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except RequestValidationError as err:
                raise HTTPException(
                    422, "请检查参数 " + str(err.errors()[0]["loc"][-1])
                ) from None
            except IntegrityError:
                raise HTTPException(409, "账号已绑定或数据已变更") from None

        return handle
