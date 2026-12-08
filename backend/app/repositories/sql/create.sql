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
