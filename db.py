"""SQLite 数据层：博主管理 + 视频存储 + 快照追踪"""
import sqlite3
import json
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(__file__).parent / "data" / "douyin_monitor.db"


def get_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    """初始化数据库表"""
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS creators (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            sec_uid     TEXT NOT NULL UNIQUE,
            platform    TEXT DEFAULT 'douyin',
            enabled     INTEGER DEFAULT 1,
            added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_fetched_at TIMESTAMP,
            nickname    TEXT,
            avatar_url  TEXT,
            follower_count INTEGER DEFAULT 0,
            following_count INTEGER DEFAULT 0,
            total_likes INTEGER DEFAULT 0,
            bio         TEXT,
            douyin_id   TEXT
        );

        CREATE TABLE IF NOT EXISTS videos (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            creator_id  INTEGER NOT NULL REFERENCES creators(id),
            video_id    TEXT NOT NULL,
            title       TEXT,
            cover_url   TEXT,
            video_url   TEXT,
            duration_ms INTEGER,
            create_time INTEGER,
            hashtags    TEXT DEFAULT '[]',
            first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(creator_id, video_id)
        );

        CREATE TABLE IF NOT EXISTS comments (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id        INTEGER NOT NULL REFERENCES videos(id),
            comment_id      TEXT NOT NULL,
            text            TEXT,
            digg_count      INTEGER DEFAULT 0,
            reply_count     INTEGER DEFAULT 0,
            user_name       TEXT,
            ip_label        TEXT,
            create_time     INTEGER,
            first_seen      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_seen       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(video_id, comment_id)
        );

        CREATE TABLE IF NOT EXISTS snapshots (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id    INTEGER NOT NULL REFERENCES videos(id),
            like_count  INTEGER DEFAULT 0,
            comment_count INTEGER DEFAULT 0,
            share_count INTEGER DEFAULT 0,
            view_count  INTEGER DEFAULT 0,
            fetched_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS transcripts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id    INTEGER NOT NULL UNIQUE REFERENCES videos(id),
            full_text   TEXT,
            segments    TEXT DEFAULT '[]',
            language    TEXT DEFAULT 'zh',
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS topic_results (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            topic       TEXT NOT NULL,
            author_name TEXT,
            author_sec_uid TEXT,
            author_douyin_id TEXT,
            video_id    TEXT NOT NULL UNIQUE,
            title       TEXT,
            video_url   TEXT,
            create_time INTEGER,
            view_count  INTEGER DEFAULT 0,
            like_count  INTEGER DEFAULT 0,
            comment_count INTEGER DEFAULT 0,
            fetched_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS single_video_results (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            input_url   TEXT,
            input_order INTEGER,
            author_name TEXT,
            author_douyin_id TEXT,
            video_id    TEXT NOT NULL UNIQUE,
            title       TEXT,
            video_url   TEXT,
            create_time INTEGER,
            view_count  INTEGER DEFAULT 0,
            like_count  INTEGER DEFAULT 0,
            comment_count INTEGER DEFAULT 0,
            share_count INTEGER DEFAULT 0,
            fetched_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_snapshots_video_time
            ON snapshots(video_id, fetched_at);

        CREATE INDEX IF NOT EXISTS idx_videos_creator
            ON videos(creator_id);
        CREATE INDEX IF NOT EXISTS idx_topic_results_time
            ON topic_results(create_time DESC);
        CREATE INDEX IF NOT EXISTS idx_single_video_results_time
            ON single_video_results(create_time DESC);
        """)

    # Migration: add columns that may not exist in older DBs
    _migrate_columns()


def _migrate_columns():
    """为旧数据库补充新增列"""
    new_cols = [
        ("nickname", "TEXT"),
        ("avatar_url", "TEXT"),
        ("follower_count", "INTEGER DEFAULT 0"),
        ("following_count", "INTEGER DEFAULT 0"),
        ("total_likes", "INTEGER DEFAULT 0"),
        ("bio", "TEXT"),
        ("douyin_id", "TEXT"),
    ]
    with get_db() as db:
        existing = {r["name"] for r in db.execute("PRAGMA table_info(creators)").fetchall()}
        for col, col_type in new_cols:
            if col not in existing:
                db.execute(f"ALTER TABLE creators ADD COLUMN {col} {col_type}")
        topic_existing = {r["name"] for r in db.execute("PRAGMA table_info(topic_results)").fetchall()}
        if "video_url" not in topic_existing:
            db.execute("ALTER TABLE topic_results ADD COLUMN video_url TEXT")
        if "author_douyin_id" not in topic_existing:
            db.execute("ALTER TABLE topic_results ADD COLUMN author_douyin_id TEXT")
        single_existing = {r["name"] for r in db.execute("PRAGMA table_info(single_video_results)").fetchall()}
        if "author_douyin_id" not in single_existing:
            db.execute("ALTER TABLE single_video_results ADD COLUMN author_douyin_id TEXT")
        if "input_order" not in single_existing:
            db.execute("ALTER TABLE single_video_results ADD COLUMN input_order INTEGER")
        if "comment_count" not in single_existing:
            db.execute("ALTER TABLE single_video_results ADD COLUMN comment_count INTEGER DEFAULT 0")
        db.execute("CREATE INDEX IF NOT EXISTS idx_single_video_results_input_order ON single_video_results(input_order ASC)")


# ─── Creator CRUD ─────────────────────────────────────────────

def add_creator(name: str, sec_uid: str, platform: str = "douyin") -> int:
    with get_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO creators (name, sec_uid, platform) VALUES (?, ?, ?)",
            (name, sec_uid, platform)
        )
        db.commit()
        row = db.execute("SELECT id FROM creators WHERE sec_uid = ?", (sec_uid,)).fetchone()
        return row["id"] if row else 0


def remove_creator(identifier: str):
    with get_db() as db:
        db.execute(
            "DELETE FROM creators WHERE id = ? OR name = ? OR sec_uid = ?",
            (identifier, identifier, identifier)
        )
        db.commit()


def list_creators() -> list[dict]:
    with get_db() as db:
        rows = db.execute("""
            SELECT id, name, sec_uid, platform, enabled, added_at, last_fetched_at,
                   nickname, avatar_url, follower_count, following_count, total_likes, bio, douyin_id
            FROM creators ORDER BY id
        """).fetchall()
        return [dict(r) for r in rows]


def get_creator(identifier: str) -> dict | None:
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM creators WHERE id = ? OR name = ? OR sec_uid = ?",
            (identifier, identifier, identifier)
        ).fetchone()
        return dict(row) if row else None


def rename_creator(creator_id: int, new_name: str) -> bool:
    """重命名博主，返回是否成功"""
    with get_db() as db:
        cur = db.execute("UPDATE creators SET name = ? WHERE id = ?", (new_name, creator_id))
        db.commit()
        return cur.rowcount > 0


def update_creator_profile(creator_id: int, profile: dict):
    """部分作品只附带昵称。缺失字段保留上次读取值，首次读取不采用旧库默认的 0。"""
    with get_db() as db:
        db.execute("""
            UPDATE creators SET
                nickname = COALESCE(NULLIF(?, ''), nickname),
                avatar_url = COALESCE(NULLIF(?, ''), avatar_url),
                follower_count = COALESCE(?, CASE WHEN nickname <> '' THEN follower_count END),
                following_count = COALESCE(?, CASE WHEN nickname <> '' THEN following_count END),
                total_likes = COALESCE(?, CASE WHEN nickname <> '' THEN total_likes END),
                bio = COALESCE(?, bio),
                douyin_id = COALESCE(NULLIF(?, ''), douyin_id)
            WHERE id = ?
        """, (
            profile.get("nickname"),
            profile.get("avatar_url"),
            profile.get("follower_count"),
            profile.get("following_count"),
            profile.get("total_likes"),
            profile.get("bio"),
            profile.get("douyin_id"),
            creator_id,
        ))
        db.commit()


def update_last_fetched(creator_id: int):
    with get_db() as db:
        db.execute(
            "UPDATE creators SET last_fetched_at = ? WHERE id = ?",
            (datetime.now().isoformat(), creator_id)
        )
        db.commit()


def ingest_crawl_results(creator_id: int, videos: list[dict], profile: dict | None) -> int:
    """将爬虫结果写入数据库（去重入库 + 快照 + 主页信息 + 时间戳），返回入库数"""
    for vdict in videos:
        db_id = upsert_video(creator_id, vdict)
        add_snapshot(db_id, vdict)
    if profile:
        update_creator_profile(creator_id, profile)
    update_last_fetched(creator_id)
    return len(videos)


def clear_extraction_results() -> int:
    """清空作品、快照、评论、转录结果，但保留已添加的作者主页资料。"""
    with get_db() as db:
        count = db.execute("SELECT COUNT(*) AS count FROM videos").fetchone()["count"]
        # 外键未配置级联删除，必须按依赖从子表往上删除。
        db.execute("DELETE FROM transcripts")
        db.execute("DELETE FROM comments")
        db.execute("DELETE FROM snapshots")
        db.execute("DELETE FROM videos")
        db.commit()
        return int(count)


def clear_creator_list() -> dict[str, int]:
    """清空作者主页列表及其关联的作品结果，不影响话题提取结果。"""
    with get_db() as db:
        creator_count = int(db.execute("SELECT COUNT(*) AS count FROM creators").fetchone()["count"])
        video_count = int(db.execute("SELECT COUNT(*) AS count FROM videos").fetchone()["count"])
        # 外键未配置级联删除，按依赖从子表往上删除，避免留下无主数据。
        db.execute("DELETE FROM transcripts")
        db.execute("DELETE FROM comments")
        db.execute("DELETE FROM snapshots")
        db.execute("DELETE FROM videos")
        db.execute("DELETE FROM creators")
        db.commit()
        return {"creators": creator_count, "videos": video_count}


# ─── Topic extraction ────────────────────────────────────────

def clear_topic_results() -> int:
    """清空话题提取结果，不影响作者作品和作者资料。"""
    with get_db() as db:
        count = db.execute("SELECT COUNT(*) AS count FROM topic_results").fetchone()["count"]
        db.execute("DELETE FROM topic_results")
        db.commit()
        return int(count)


def upsert_topic_result(topic: str, video: dict) -> int:
    """保存一条话题作品；同一轮中重复出现的作品仅保留一次。"""
    with get_db() as db:
        row = db.execute("""
            INSERT INTO topic_results
                (topic, author_name, author_sec_uid, author_douyin_id, video_id, title, video_url, create_time,
                 view_count, like_count, comment_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                topic=excluded.topic, author_name=excluded.author_name,
                author_sec_uid=excluded.author_sec_uid, author_douyin_id=excluded.author_douyin_id,
                title=excluded.title,
                video_url=excluded.video_url,
                create_time=excluded.create_time, view_count=excluded.view_count,
                like_count=excluded.like_count, comment_count=excluded.comment_count,
                fetched_at=CURRENT_TIMESTAMP
            RETURNING id
        """, (
            topic, video.get("author_name", ""), video.get("author_sec_uid", ""), video.get("author_douyin_id", ""),
            video["video_id"], video.get("title", ""), video.get("video_url", ""), video.get("create_time", 0),
            video.get("view_count", 0), video.get("like_count", 0), video.get("comment_count", 0),
        )).fetchone()
        db.commit()
        return row["id"]


def list_topic_results() -> list[dict]:
    with get_db() as db:
        rows = db.execute("""
            SELECT topic, author_name, author_sec_uid, author_douyin_id, video_id, title, video_url, create_time,
                   view_count, like_count, comment_count
            FROM topic_results
            ORDER BY create_time DESC, id DESC
        """).fetchall()
        return [dict(row) for row in rows]


# ─── Single-video extraction ─────────────────────────────────

def clear_single_video_results() -> int:
    """清空单作品提取结果，不影响作者或话题结果。"""
    with get_db() as db:
        count = db.execute("SELECT COUNT(*) AS count FROM single_video_results").fetchone()["count"]
        db.execute("DELETE FROM single_video_results")
        db.commit()
        return int(count)


def upsert_single_video_result(input_url: str, video: dict, input_order: int) -> int:
    """保存一条单作品结果；同一作品重复输入时保留最先给出的顺序。"""
    with get_db() as db:
        row = db.execute("""
            INSERT INTO single_video_results
                (input_url, input_order, author_name, author_douyin_id, video_id, title, video_url, create_time,
                 view_count, like_count, comment_count, share_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                input_url=excluded.input_url, author_name=excluded.author_name,
                author_douyin_id=excluded.author_douyin_id,
                input_order=MIN(COALESCE(single_video_results.input_order, excluded.input_order), excluded.input_order),
                title=excluded.title, video_url=excluded.video_url,
                create_time=excluded.create_time, view_count=excluded.view_count,
                like_count=excluded.like_count, comment_count=excluded.comment_count,
                share_count=excluded.share_count,
                fetched_at=CURRENT_TIMESTAMP
            RETURNING id
        """, (
            input_url, input_order, video.get("author_name", ""), video.get("author_douyin_id", ""), video["video_id"],
            video.get("title", ""), video.get("video_url", ""), video.get("create_time", 0),
            video.get("view_count", 0), video.get("like_count", 0), video.get("comment_count", 0), video.get("share_count", 0),
        )).fetchone()
        db.commit()
        return row["id"]


def list_single_video_results() -> list[dict]:
    with get_db() as db:
        rows = db.execute("""
            SELECT id, input_url, input_order, author_name, author_douyin_id, video_id, title, video_url, create_time,
                   view_count, like_count, comment_count, share_count
            FROM single_video_results
            ORDER BY CASE WHEN input_order IS NULL THEN 1 ELSE 0 END, input_order ASC, id ASC
        """).fetchall()
        return [dict(row) for row in rows]


# ─── Video + Snapshot ─────────────────────────────────────────

def upsert_video(creator_id: int, video: dict) -> int:
    """插入或更新视频（幂等），返回 videos 表的 id"""
    hashtags_json = json.dumps(video["hashtags"], ensure_ascii=False)
    with get_db() as db:
        row = db.execute("""
            INSERT INTO videos
                (creator_id, video_id, title, cover_url, video_url, duration_ms, create_time, hashtags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(creator_id, video_id)
            DO UPDATE SET title=excluded.title, cover_url=excluded.cover_url,
                          video_url=excluded.video_url, duration_ms=excluded.duration_ms,
                          hashtags=excluded.hashtags
            RETURNING id
        """, (
            creator_id,
            video["video_id"],
            video["title"],
            video["cover_url"],
            video["video_url"],
            video["duration_ms"],
            video["create_time"],
            hashtags_json,
        )).fetchone()
        db.commit()
        return row["id"]


def add_snapshot(video_db_id: int, video: dict):
    """记录一次互动数据快照"""
    with get_db() as db:
        db.execute("""
            INSERT INTO snapshots (video_id, like_count, comment_count, share_count, view_count)
            VALUES (?, ?, ?, ?, ?)
        """, (
            video_db_id,
            video["like_count"],
            video["comment_count"],
            video["share_count"],
            video["view_count"],
        ))
        db.commit()


def get_trend(creator_id: int, limit: int = 10) -> list[dict]:
    """获取博主视频的最新互动变化趋势"""
    with get_db() as db:
        rows = db.execute("""
            SELECT v.title, v.video_id as platform_vid,
                   s1.like_count, s1.comment_count, s1.share_count, s1.fetched_at as latest,
                   s2.like_count as prev_likes, s2.fetched_at as prev_time
            FROM videos v
            JOIN snapshots s1 ON s1.video_id = v.id
            LEFT JOIN snapshots s2 ON s2.video_id = v.id
                AND s2.id = (SELECT id FROM snapshots WHERE video_id = v.id AND id < s1.id ORDER BY id DESC LIMIT 1)
            WHERE v.creator_id = ?
              AND s1.id = (SELECT id FROM snapshots WHERE video_id = v.id ORDER BY id DESC LIMIT 1)
            ORDER BY s1.like_count DESC
            LIMIT ?
        """, (creator_id, limit)).fetchall()
        return [dict(r) for r in rows]


def get_stats(creator_id: int) -> dict:
    """获取博主汇总统计"""
    with get_db() as db:
        row = db.execute("""
            SELECT
                COUNT(DISTINCT v.id) as total_videos,
                COUNT(DISTINCT s.id) as total_snapshots,
                COALESCE(SUM(v.duration_ms) / 1000, 0) as total_duration_sec,
                COALESCE(MAX(s.like_count), 0) as max_likes,
                COALESCE(MAX(s.comment_count), 0) as max_comments
            FROM creators c
            LEFT JOIN videos v ON v.creator_id = c.id
            LEFT JOIN snapshots s ON s.video_id = v.id
            WHERE c.id = ?
        """, (creator_id,)).fetchone()
        return dict(row) if row else {}


def get_all_stats() -> dict[int, dict]:
    """批量获取所有博主的汇总统计（一次查询）"""
    with get_db() as db:
        rows = db.execute("""
            SELECT c.id,
                COUNT(DISTINCT v.id) as total_videos,
                COUNT(DISTINCT s.id) as total_snapshots,
                COALESCE(SUM(v.duration_ms) / 1000, 0) as total_duration_sec,
                COALESCE(MAX(s.like_count), 0) as max_likes,
                COALESCE(MAX(s.comment_count), 0) as max_comments
            FROM creators c
            LEFT JOIN videos v ON v.creator_id = c.id
            LEFT JOIN snapshots s ON s.video_id = v.id
            GROUP BY c.id
        """).fetchall()
        return {r["id"]: dict(r) for r in rows}


def get_batch_transcripts(video_ids: list[int]) -> dict[int, str]:
    """批量获取多个视频的转录文本"""
    if not video_ids:
        return {}
    placeholders = ",".join("?" * len(video_ids))
    with get_db() as db:
        rows = db.execute(
            f"SELECT video_id, full_text FROM transcripts WHERE video_id IN ({placeholders})",
            video_ids,
        ).fetchall()
        return {r["video_id"]: r["full_text"] or "" for r in rows}


def get_today_videos(limit: int = 20) -> list[dict]:
    """获取今日首次发现的视频（按点赞排序）"""
    from datetime import date
    today = date.today().isoformat()
    with get_db() as db:
        rows = db.execute("""
            SELECT v.id, v.video_id as vid, v.title, v.cover_url,
                   v.create_time, v.duration_ms,
                   s.like_count, s.comment_count, s.share_count,
                   c.name as creator_name, c.id as cid
            FROM videos v
            JOIN snapshots s ON s.video_id = v.id
            JOIN creators c ON c.id = v.creator_id
            WHERE date(v.first_seen_at) = ?
              AND s.id = (
                  SELECT id FROM snapshots WHERE video_id = v.id ORDER BY id DESC LIMIT 1
              )
            ORDER BY s.like_count DESC
            LIMIT ?
        """, (today, limit)).fetchall()
        return [dict(r) for r in rows]


def get_today_summary() -> dict:
    """获取今日汇总：新增视频数、新增点赞、新增评论"""
    from datetime import date
    today = date.today().isoformat()
    with get_db() as db:
        row = db.execute("""
            SELECT
                COUNT(DISTINCT v.id) as today_videos,
                COALESCE(SUM(s.like_count), 0) as today_likes,
                COALESCE(SUM(s.comment_count), 0) as today_comments
            FROM videos v
            JOIN snapshots s ON s.video_id = v.id
            WHERE date(v.first_seen_at) = ?
              AND s.id = (
                  SELECT id FROM snapshots WHERE video_id = v.id ORDER BY id DESC LIMIT 1
              )
        """, (today,)).fetchone()
        return dict(row) if row else {}


# ─── Transcript ─────────────────────────────────────────────

def save_transcript(video_db_id: int, full_text: str, segments: list[dict]) -> int:
    """保存转录结果，返回 transcript id"""
    with get_db() as db:
        db.execute("""
            INSERT OR REPLACE INTO transcripts (video_id, full_text, segments)
            VALUES (?, ?, ?)
        """, (video_db_id, full_text, json.dumps(segments, ensure_ascii=False)))
        db.commit()
        row = db.execute(
            "SELECT id FROM transcripts WHERE video_id = ?", (video_db_id,)
        ).fetchone()
        return row["id"] if row else 0


def get_transcript(video_db_id: int) -> dict | None:
    """获取视频的转录文本"""
    with get_db() as db:
        row = db.execute(
            "SELECT full_text, segments, language, created_at FROM transcripts WHERE video_id = ?",
            (video_db_id,)
        ).fetchone()
        if row:
            d = dict(row)
            d["segments"] = json.loads(d["segments"]) if d["segments"] else []
            return d
        return None


# ─── Comments ────────────────────────────────────────────

def upsert_comment(video_db_id: int, comment: dict) -> int:
    """插入或更新一条评论。返回评论 id。"""
    with get_db() as db:
        db.execute("""
            INSERT INTO comments (video_id, comment_id, text, digg_count, reply_count,
                                  user_name, ip_label, create_time, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(video_id, comment_id) DO UPDATE SET
                text        = COALESCE(excluded.text, comments.text),
                digg_count  = excluded.digg_count,
                reply_count = excluded.reply_count,
                user_name   = COALESCE(excluded.user_name, comments.user_name),
                ip_label    = COALESCE(excluded.ip_label, comments.ip_label),
                last_seen   = CURRENT_TIMESTAMP
        """, (
            video_db_id,
            comment["comment_id"],
            comment.get("text"),
            comment.get("digg_count", 0),
            comment.get("reply_count", 0),
            comment.get("user_name"),
            comment.get("ip_label"),
            comment.get("create_time"),
        ))
        db.commit()
        row = db.execute(
            "SELECT id FROM comments WHERE video_id = ? AND comment_id = ?",
            (video_db_id, comment["comment_id"]),
        ).fetchone()
        return row["id"] if row else 0


def list_comments(video_db_id: int, order_by: str = "digg_count DESC", limit: int = 200) -> list[dict]:
    """查询指定视频的评论列表。"""
    with get_db() as db:
        rows = db.execute(f"""
            SELECT id, comment_id, text, digg_count, reply_count,
                   user_name, ip_label, create_time, first_seen, last_seen
            FROM comments
            WHERE video_id = ?
            ORDER BY {order_by}
            LIMIT ?
        """, (video_db_id, limit)).fetchall()
        return [dict(r) for r in rows]


def get_comment_count(video_db_id: int) -> int:
    """获取指定视频的评论数。"""
    with get_db() as db:
        row = db.execute(
            "SELECT COUNT(*) AS cnt FROM comments WHERE video_id = ?",
            (video_db_id,),
        ).fetchone()
        return row["cnt"] if row else 0


def delete_absent_comments(video_db_id: int, active_comment_ids: list[str]):
    """删除不再出现在 API 中的评论（已被作者删除）。"""
    if not active_comment_ids:
        return
    with get_db() as db:
        placeholders = ",".join("?" for _ in active_comment_ids)
        db.execute(f"""
            DELETE FROM comments
            WHERE video_id = ? AND comment_id NOT IN ({placeholders})
        """, (video_db_id, *active_comment_ids))
        db.commit()
