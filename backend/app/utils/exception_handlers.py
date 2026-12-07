from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import InterfaceError, OperationalError

from ..core.auth_config import AUTH_PATH
from ..services.exceptions import AuthenticationRequired, ServiceError


async def request_validation_error_handler(request: Request, error: RequestValidationError) -> JSONResponse:
    """将请求校验错误映射为现有的中文响应。"""
    detail = ("邮箱格式无效或密码长度不符合要求。" if request.url.path.startswith(AUTH_PATH)
              else "请求内容格式或长度无效。")
    return JSONResponse({"detail": detail}, status_code=422)


async def storage_error_handler(request: Request, error: Exception) -> JSONResponse:
    """将 Redis 和 MySQL 的连接故障映射为服务不可用。"""
    service = "登录服务" if request.url.path.startswith(AUTH_PATH) else "作品服务"
    return JSONResponse({"detail": f"{service}暂时不可用，请稍后重试。"}, status_code=503)


async def service_error_handler(request: Request, error: ServiceError) -> JSONResponse:
    """序列化业务错误，并为缺少有效会话的响应附上认证挑战。"""
    headers = {"WWW-Authenticate": "Bearer"} if isinstance(error, AuthenticationRequired) else None
    return JSONResponse({"detail": str(error)}, status_code=error.status, headers=headers)



def register_exception_handlers(app: FastAPI) -> None:
    """注册请求校验、业务异常和存储异常的统一响应。"""
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    app.add_exception_handler(ServiceError, service_error_handler)
    app.add_exception_handler(RedisError, storage_error_handler)
    app.add_exception_handler(OperationalError, storage_error_handler)
    app.add_exception_handler(InterfaceError, storage_error_handler)
