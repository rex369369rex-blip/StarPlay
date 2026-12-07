from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.db_config import get_db_engine
from ..models.users import ExternalIdentity, User


def get_user_by_id(user_id: str) -> User | None:
    """按站内用户 ID 查找账号。"""
    with Session(get_db_engine()) as session:
        return session.get(User, user_id)


def get_user_by_email(email: str) -> User | None:
    """按规范化邮箱查找本地或第三方账号。"""
    with Session(get_db_engine()) as session:
        return session.scalar(select(User).where(User.email == email))


def is_duplicate_key(error: IntegrityError) -> bool:
    """识别 MySQL 的唯一键冲突，保留其他完整性错误。"""
    return error.orig.args[0] == 1062


def create_user(user_id: str, email: str, password_hash: str) -> bool:
    """保存邮箱账号，重复邮箱时返回失败。"""
    with Session(get_db_engine()) as session:
        try:
            with session.begin():
                session.add(User(id=user_id, email=email, password_hash=password_hash))
        except IntegrityError as error:
            if is_duplicate_key(error):
                return False
            raise
    return True


def get_or_create_google_user_id(subject: str, email: str, new_user_id: str) -> str | None:
    """读取已有绑定或原子创建账号和身份，并处理并发首登。"""
    key = ("google", subject)
    with Session(get_db_engine()) as session:
        try:
            with session.begin():
                identity = session.get(ExternalIdentity, key)
                if identity:
                    return identity.user_id
                session.add(User(id=new_user_id, email=email))
                session.flush()  # 先插入用户，以满足身份表的外键约束。
                session.add(ExternalIdentity(provider=key[0], subject=subject, user_id=new_user_id))
        except IntegrityError as error:
            if not is_duplicate_key(error):
                raise
            identity = session.get(ExternalIdentity, key)
            return identity.user_id if identity else None
    return new_user_id
