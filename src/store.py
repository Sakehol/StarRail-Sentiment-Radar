# -*- coding: utf-8 -*-
"""SQLite 存储层。

为什么用 SQLite 而不是 JSON：
1. 幂等 —— 重跑只补增量，不重复采集（PRIMARY KEY + INSERT OR IGNORE）。
2. 可查询 —— 分析阶段直接 SQL 聚合，不用把全量数据读进内存。
3. 断点续采 —— 采集中断后重跑不会白干。
"""
import sqlite3
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    post_id      TEXT PRIMARY KEY,
    version      TEXT,            -- 归属版本窗口 4.7 / 4.6
    forum_id     INTEGER,
    subject      TEXT,            -- 标题
    content_raw  TEXT,            -- HTML 原文
    content_text TEXT,            -- 去标签纯文本
    created_at   TEXT,            -- ISO 时间
    author_id    TEXT,            -- 恒为空：不采集用户 uid，保留列以免破坏兼容
    view_num     INTEGER DEFAULT 0,
    like_num     INTEGER DEFAULT 0,
    reply_num    INTEGER DEFAULT 0,  -- 帖子总回复数（热度权重）
    is_good      INTEGER DEFAULT 0,
    collected_at TEXT
);

CREATE TABLE IF NOT EXISTS comments (
    comment_id   TEXT PRIMARY KEY,
    post_id      TEXT,
    version      TEXT,
    content_text TEXT,
    created_at   TEXT,
    author_id    TEXT,            -- 恒为空：同上
    floor        INTEGER DEFAULT 0,
    FOREIGN KEY (post_id) REFERENCES posts(post_id)
);

CREATE TABLE IF NOT EXISTS bili_videos (
    bvid      TEXT PRIMARY KEY,
    version   TEXT,
    title     TEXT,
    play      INTEGER DEFAULT 0,
    danmaku   INTEGER DEFAULT 0,
    review    INTEGER DEFAULT 0,
    pubdate   TEXT,
    author    TEXT
);

CREATE TABLE IF NOT EXISTS labels (
    item_id    TEXT PRIMARY KEY,  -- post:<id> 或 comment:<id>
    version    TEXT,
    text_hash  TEXT,
    sentiment  TEXT,
    theme      TEXT,
    intensity  INTEGER,
    has_demand INTEGER,           -- 是否含可执行诉求
    demand     TEXT,              -- 一句话诉求归纳
    demand_llm TEXT,              -- LLM 原始抽取
    method     TEXT,              -- rule:v1 / llm:v2 ...
    is_gold    INTEGER DEFAULT 0, -- 是否金标集成员
    gold_sentiment TEXT,          -- 人工复核后的标签
    gold_theme     TEXT
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT,
    provider   TEXT,
    model      TEXT,
    stage      TEXT,
    n_items    INTEGER,
    prompt_tokens     INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    ok         INTEGER,
    err        TEXT
);

CREATE TABLE IF NOT EXISTS eval_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT,
    version_tag TEXT,             -- v1.0 / v2.0 ...
    task       TEXT,              -- sentiment / theme
    n          INTEGER,
    accuracy   REAL,
    macro_f1   REAL,
    detail     TEXT               -- JSON: 每类 P/R/F1 + 混淆矩阵
);

CREATE INDEX IF NOT EXISTS idx_posts_version ON posts(version);
CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id);
CREATE INDEX IF NOT EXISTS idx_labels_version ON labels(version);
CREATE INDEX IF NOT EXISTS idx_posts_reply ON posts(reply_num DESC);
"""


@contextmanager
def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path=None):
    with connect(path) as c:
        c.executescript(SCHEMA)
    return path or DB_PATH


def upsert_post(conn, row: dict):
    cols = ["post_id", "version", "forum_id", "subject", "content_raw", "content_text",
            "created_at", "author_id", "view_num", "like_num", "reply_num", "is_good",
            "collected_at"]
    vals = [row.get(k) for k in cols]
    ph = ",".join("?" * len(cols))
    conn.execute(f"INSERT OR REPLACE INTO posts ({','.join(cols)}) VALUES ({ph})", vals)


def upsert_comment(conn, row: dict):
    cols = ["comment_id", "post_id", "version", "content_text", "created_at",
            "author_id", "floor"]
    vals = [row.get(k) for k in cols]
    ph = ",".join("?" * len(cols))
    conn.execute(f"INSERT OR IGNORE INTO comments ({','.join(cols)}) VALUES ({ph})", vals)


def upsert_video(conn, row: dict):
    cols = ["bvid", "version", "title", "play", "danmaku", "review", "pubdate", "author"]
    vals = [row.get(k) for k in cols]
    ph = ",".join("?" * len(cols))
    conn.execute(f"INSERT OR REPLACE INTO bili_videos ({','.join(cols)}) VALUES ({ph})", vals)


def log_llm(conn, provider, model, stage, n_items, ptok, ctok, ok, err=""):
    from datetime import datetime
    conn.execute(
        "INSERT INTO llm_calls (ts,provider,model,stage,n_items,prompt_tokens,"
        "completion_tokens,ok,err) VALUES (?,?,?,?,?,?,?,?,?)",
        (datetime.now().isoformat(timespec="seconds"), provider, model, stage,
         n_items, ptok, ctok, 1 if ok else 0, err[:300]),
    )


def stats(conn):
    q = lambda s: conn.execute(s).fetchone()[0]
    return {
        "posts_47": q("SELECT COUNT(*) FROM posts WHERE version='4.7'"),
        "posts_46": q("SELECT COUNT(*) FROM posts WHERE version='4.6'"),
        "comments_47": q("SELECT COUNT(*) FROM comments WHERE version='4.7'"),
        "comments_46": q("SELECT COUNT(*) FROM comments WHERE version='4.6'"),
        "videos": q("SELECT COUNT(*) FROM bili_videos"),
        "labels": q("SELECT COUNT(*) FROM labels"),
        "llm_calls": q("SELECT COUNT(*) FROM llm_calls"),
    }
