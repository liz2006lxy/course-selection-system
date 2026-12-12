-- ============================================================
-- CSC3170 Course Selection System - SQLite schema（网页版）
-- 表结构、约束与索引均沿用原 course-selection/schema.sql，
-- 只把 PostgreSQL 的 IDENTITY / TIMESTAMPTZ / TIME 换成 SQLite 类型。
--
-- 设计要点：
--   * users         学生与管理员共用一张表，用 CHECK 约束区分角色。
--   * courses       课程目录；(day_of_week, start_time, end_time)
--                   支持“时间冲突”自连接查询；confirmed_count
--                   是维护型聚合列，由 CHECK 保证不超过容量。
--   * applications  申请是状态机：pending -> confirmed | rejected，
--                   confirmed -> drop_pending -> dropped | confirmed；
--                   退课也要管理员同意，历史记录保留，不物理删除。
--   * 部分唯一索引  保证每个 (学生, 课程) 最多只有一条“进行中”的申请；
--                   被拒绝 / 已退课的记录不再占用唯一性。
--   * 外键在每个连接上通过 PRAGMA foreign_keys = ON 开启。
-- ============================================================

CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,              -- pbkdf2$<salt>$<hex digest>
    name          TEXT    NOT NULL,
    tel           TEXT,
    role          TEXT    NOT NULL CHECK (role IN ('student', 'admin')),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS courses (
    course_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    code            TEXT    NOT NULL UNIQUE,     -- 业务主键，例如 'C201'
    title           TEXT    NOT NULL,
    day_of_week     TEXT    NOT NULL CHECK (day_of_week IN
                          ('Mon','Tue','Wed','Thu','Fri','Sat','Sun')),
    start_time      TEXT    NOT NULL,            -- 'HH:MM' 24 小时制
    end_time        TEXT    NOT NULL,
    location        TEXT    NOT NULL,
    credits         INTEGER NOT NULL CHECK (credits > 0),
    capacity        INTEGER NOT NULL CHECK (capacity > 0),
    confirmed_count INTEGER NOT NULL DEFAULT 0
                    CHECK (confirmed_count >= 0
                       AND confirmed_count <= capacity),
    CHECK (start_time < end_time)                -- 'HH:MM' 可直接按字符串比较
);

CREATE TABLE IF NOT EXISTS applications (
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
    drop_requested_at TEXT                       -- 学生提交退课申请的时间
);

-- 每个 (学生, 课程) 最多一条进行中（待审核 / 已确认 / 退课待审核）的申请。
-- 被拒绝和已退课的记录是历史，不占用唯一性。
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_application
    ON applications (student_id, course_id)
    WHERE status IN ('pending', 'confirmed', 'drop_pending');

-- 管理员按课程 + 状态查看申请。
CREATE INDEX IF NOT EXISTS idx_app_course_status
    ON applications (course_id, status);

-- 学生查看“我的选课”。
CREATE INDEX IF NOT EXISTS idx_app_student_status
    ON applications (student_id, status);

-- 时间冲突自连接查询。
CREATE INDEX IF NOT EXISTS idx_course_schedule
    ON courses (day_of_week, start_time, end_time);

-- 选课 / 退课时间窗口，值为 ISO 日期（YYYY-MM-DD）。
CREATE TABLE IF NOT EXISTS app_config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
