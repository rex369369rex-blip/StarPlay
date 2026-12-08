from pathlib import Path

from ..core.db_config import get_db_engine


SQL_DIRECTORY = Path(__file__).with_name("sql")


def initialize_database() -> None:
    """执行现有建表、旧版账号列升级和幂等示例数据初始化。"""
    with get_db_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        lock = "CONCAT('starplay-games-', SHA1(DATABASE()))"
        if connection.exec_driver_sql(f"SELECT GET_LOCK({lock}, 30)").scalar_one() != 1:
            raise RuntimeError("Could not acquire the database initialization lock")
        try:
            for schema in ("users.sql", "external_identities.sql"):
                connection.exec_driver_sql((SQL_DIRECTORY / schema).read_text(encoding="utf-8"))
            nullable = connection.exec_driver_sql("""
                SELECT IS_NULLABLE FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'password_hash'
            """).scalar_one()
            if nullable == "NO":
                connection.exec_driver_sql("ALTER TABLE users MODIFY password_hash VARCHAR(255) CHARACTER SET ascii NULL")
            for statement in (SQL_DIRECTORY / "games.sql").read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    connection.exec_driver_sql(statement)
            columns = set(connection.exec_driver_sql("""
                SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'games'
            """).scalars())
            for name in ("play_count", "popularity"):
                if name not in columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE games ADD COLUMN {name} BIGINT UNSIGNED NOT NULL DEFAULT 0"
                    )
            if "entry_object_key" not in columns:
                connection.exec_driver_sql("ALTER TABLE games ADD COLUMN entry_object_key VARCHAR(512) NULL")
            if "version" not in columns:
                connection.exec_driver_sql("ALTER TABLE games ADD COLUMN version BIGINT UNSIGNED NOT NULL DEFAULT 1")
            connection.exec_driver_sql("""
                UPDATE games SET entry_object_key = CONCAT(slug, '/index.html')
                WHERE slug IN ('starport-courier', 'library-night-watch', 'apex-coast')
                  AND entry_object_key IS NULL
            """)
            for statement in (SQL_DIRECTORY / "create.sql").read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    connection.exec_driver_sql(statement)
            task_columns = set(connection.exec_driver_sql("""
                SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'generation_tasks'
            """).scalars())
            if "conversation_id" not in task_columns:
                connection.exec_driver_sql("""
                    ALTER TABLE generation_tasks ADD COLUMN conversation_id CHAR(36)
                    CHARACTER SET ascii COLLATE ascii_bin NULL,
                    ADD FOREIGN KEY (conversation_id) REFERENCES generation_tasks(id)
                """)
            connection.exec_driver_sql("""
                INSERT INTO game_versions (task_id, game_slug, version, title, description, cover_url, tags,
                                           entry_object_key, published_object_key, published_at)
                SELECT t.id, g.slug, g.version, g.title, g.description, g.cover_url, g.tags, g.entry_object_key,
                       CASE WHEN t.status = 'published' THEN g.entry_object_key END,
                       CASE WHEN t.status = 'published' THEN COALESCE(g.published_at, t.created_at) END
                FROM generation_tasks t INNER JOIN games g ON g.slug = t.game_slug
                LEFT JOIN game_versions v ON v.task_id = t.id
                WHERE v.task_id IS NULL AND g.entry_object_key IS NOT NULL
                  AND t.status IN ('preview_ready', 'published')
            """)
        finally:
            connection.exec_driver_sql(f"SELECT RELEASE_LOCK({lock})")
