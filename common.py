"""共享工具：SQLite 连接、建库、密码哈希。

接口沿用原 course-selection/common.py（connect / init_db / reset_db /
hash_password / verify_password），实现改为 SQLite，且只使用 Python
标准库，不需要安装任何第三方包。
"""
import hashlib
import hmac
import os
import sqlite3
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "app.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

# 与原项目一致：PBKDF2-HMAC-SHA256，10 万次迭代。
PBKDF2_ITERATIONS = 100_000


def connect(db_path=None):
    """打开数据库连接。

    * 外键约束在 SQLite 里是“每连接”开关，所以每个连接都要打开；
    * isolation_level=None 表示自动提交，事务由调用方用 BEGIN/COMMIT
      显式控制（见 server.py 的 tx()）。
    """
    path = db_path or DB_PATH
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(path, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    try:
        con.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass
    return con


def init_db(db_path=None):
    """建表（IF NOT EXISTS，已有数据不受影响），返回连接。

    早期版本没有“退课待审核”，旧库在这里自动迁移一次。
    """
    con = connect(db_path)
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        script = f.read()
    con.executescript(script)
    if _migrate_applications(con):
        con.executescript(script)      # 迁移替换了表，索引需要重建
    return con


APPLICATIONS_REBUILD = """
BEGIN;

ALTER TABLE applications RENAME TO applications_old;

CREATE TABLE applications (
    application_id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id    INTEGER NOT NULL REFERENCES users(user_id)
                   ON DELETE CASCADE,
    course_id     INTEGER NOT NULL REFERENCES courses(course_id)
                   ON DELETE CASCADE,
    status        TEXT    NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','confirmed','rejected','dropped',
                                     'drop_pending')),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    decided_at    TEXT,
    drop_requested_at TEXT
);

INSERT INTO applications (application_id, student_id, course_id, status,
                          created_at, decided_at)
    SELECT application_id, student_id, course_id, status, created_at, decided_at
    FROM applications_old;

DROP TABLE applications_old;

COMMIT;
"""


def _migrate_applications(con):
    """给旧数据库的 applications 表加上退课待审核状态；返回是否迁移过。"""
    found = con.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'applications'"
    ).fetchone()
    if found is None or "drop_pending" in (found["sql"] or ""):
        return False
    con.execute("PRAGMA foreign_keys = OFF")
    try:
        con.executescript(APPLICATIONS_REBUILD)
    except BaseException:
        try:
            con.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        con.execute("PRAGMA foreign_keys = ON")
    return True


def reset_db(db_path=None):
    """删除数据库文件并重新建库（seed.py 使用）。"""
    path = db_path or DB_PATH
    for suffix in ("", "-wal", "-shm"):
        target = path + suffix
        if os.path.exists(target):
            os.remove(target)
    return init_db(path)


# ---------------- 密码哈希（PBKDF2-HMAC-SHA256） ----------------
# 存储格式：pbkdf2$<salt-hex>$<digest-hex>
# 登录时重新计算摘要再比较，明文密码既不存储也不直接比较。

def hash_password(password: str) -> str:
    salt = uuid.uuid4().hex
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS
    ).hex()
    return f"pbkdf2${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt, digest = stored.split("$")
    except (ValueError, AttributeError):
        return False
    if algo != "pbkdf2":
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS
    ).hex()
    return hmac.compare_digest(candidate, digest)
