import os
from functools import cache

from sqlalchemy import URL, Engine, create_engine


@cache
def get_db_engine() -> Engine:
    """为当前 API 或 Worker 进程创建 MySQL 连接池。"""
    url = URL.create(
        "mysql+pymysql",
        username=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        host=os.getenv("MYSQL_HOST", "mysql"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=os.environ["MYSQL_DATABASE"],
        query={"charset": "utf8mb4"},
    )
    return create_engine(url, pool_pre_ping=True, connect_args={
        "connect_timeout": 5, "read_timeout": 5, "write_timeout": 5,
    })
