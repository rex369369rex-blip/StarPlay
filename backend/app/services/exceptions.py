class ServiceError(Exception):
    """业务错误，由 API 层转换为 HTTP 响应。"""

    def __init__(self, status: int, detail: str):
        """记录调用方可见的状态与说明。"""
        super().__init__(detail)
        self.status = status


class AuthenticationRequired(ServiceError):
    """访问受保护资源时缺少有效会话。"""

    def __init__(self):
        """提供既有的登录提示和状态码。"""
        super().__init__(401, "请登录后继续。")
