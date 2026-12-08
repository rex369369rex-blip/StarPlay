CREATE TABLE IF NOT EXISTS generation_tasks (
    id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    idea VARCHAR(2000) NOT NULL,
    status ENUM('pending', 'generating', 'preview_ready', 'published', 'failed') NOT NULL,
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NULL UNIQUE,
    error VARCHAR(255) NULL,
    created_at DATETIME(6) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (game_slug) REFERENCES games(slug)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS generation_events (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    task_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    event_key VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    actor VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    payload JSON NOT NULL,
    created_at DATETIME(6) NOT NULL,
    UNIQUE KEY generation_event_once (task_id, event_key),
    INDEX generation_event_stream (task_id, id),
    FOREIGN KEY (task_id) REFERENCES generation_tasks(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS game_versions (
    task_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    version BIGINT UNSIGNED NOT NULL,
    title VARCHAR(100) NOT NULL,
    description VARCHAR(500) NOT NULL,
    cover_url VARCHAR(255) NOT NULL,
    tags JSON NOT NULL,
    entry_object_key VARCHAR(512) NOT NULL,
    published_object_key VARCHAR(512) NULL,
    published_at DATETIME(6) NULL,
    INDEX game_versions_work (game_slug, version, task_id),
    FOREIGN KEY (task_id) REFERENCES generation_tasks(id),
    FOREIGN KEY (game_slug) REFERENCES games(slug)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
