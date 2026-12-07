from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.dialects.mysql import CHAR, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from . import Base


class User(Base):
    """平台账号，第三方账号可以没有本地密码。"""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(CHAR(36, charset="ascii", collation="ascii_bin"), primary_key=True)
    email: Mapped[str] = mapped_column(VARCHAR(254, charset="utf8mb4", collation="utf8mb4_bin"), unique=True)
    password_hash: Mapped[str | None] = mapped_column(VARCHAR(255, charset="ascii"))


class ExternalIdentity(Base):
    """第三方身份与平台账号的关联。"""

    __tablename__ = "external_identities"
    __table_args__ = (UniqueConstraint("provider", "user_id"),)

    provider: Mapped[str] = mapped_column(VARCHAR(32, charset="ascii", collation="ascii_bin"), primary_key=True)
    subject: Mapped[str] = mapped_column(VARCHAR(255, charset="ascii", collation="ascii_bin"), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        CHAR(36, charset="ascii", collation="ascii_bin"), ForeignKey("users.id", ondelete="CASCADE"),
    )
