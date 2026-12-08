CREATE TABLE IF NOT EXISTS games (
    slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    title VARCHAR(100) NOT NULL,
    author VARCHAR(80) NOT NULL,
    description VARCHAR(500) NOT NULL,
    cover_url VARCHAR(255) NOT NULL,
    tags JSON NOT NULL,
    status ENUM('draft', 'published') NOT NULL,
    published_at DATETIME(6) NULL,
    entry_object_key VARCHAR(512) NULL,
    play_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    popularity BIGINT UNSIGNED NOT NULL DEFAULT 0,
    INDEX games_publication (status, published_at, slug)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS game_likes (
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PRIMARY KEY (game_slug, user_id),
    FOREIGN KEY (game_slug) REFERENCES games(slug),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS game_comments (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    content VARCHAR(500) NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX game_comments_feed (game_slug, id),
    FOREIGN KEY (game_slug) REFERENCES games(slug),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS game_interactions (
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    status ENUM('applied', 'failed') NOT NULL,
    PRIMARY KEY (user_id, id)
) ENGINE=InnoDB;

INSERT INTO games (slug, title, author, description, cover_url, tags, status, published_at)
VALUES
    ('library-night-watch', '图书馆夜巡', '星游工坊',
     '午夜闭馆后，阅览室传来翻书声，档案室门下却透着蓝光。沿着一条线索，找到夜巡的另一种结局。',
     '/library-cover.webp', JSON_ARRAY('互动剧情', '悬疑'), 'published', UTC_TIMESTAMP(6)),
    ('starport-courier', '星港快递', '星游工坊',
     '驾驶飞船穿过布满残骸的星港，在燃料耗尽前收齐五件货物。每一次转向都关系到配送结果。',
     '/starport-cover.webp', JSON_ARRAY('益智', '街机'), 'published', UTC_TIMESTAMP(6)),
    ('apex-coast', '赤湾竞速', '星游工坊',
     '在赤湾赛道上驾驶赛车，掌握入弯和加速时机，挑战自己的最快单圈。',
     '/discover-landscape.webp', JSON_ARRAY('竞速', '驾驶'), 'published', UTC_TIMESTAMP(6))
ON DUPLICATE KEY UPDATE slug = games.slug;

CREATE TABLE IF NOT EXISTS game_plays (
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PRIMARY KEY (game_slug, id),
    FOREIGN KEY (game_slug) REFERENCES games(slug)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS game_favorites (
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PRIMARY KEY (user_id, game_slug),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (game_slug) REFERENCES games(slug)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS game_heat_cooldowns (
    game_slug VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind ENUM('like', 'favorite') NOT NULL,
    awarded_at DATETIME(6) NOT NULL,
    PRIMARY KEY (game_slug, user_id, kind),
    FOREIGN KEY (game_slug) REFERENCES games(slug),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB;
