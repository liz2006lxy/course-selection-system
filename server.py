"""选课系统 · 网页版服务端（只用 Python 标准库）。

以原 course-selection/server.py 为蓝本：表结构、密码哈希、业务规则和
非平凡 SQL 都沿用原实现，只是把 Flask + PostgreSQL 换成标准库
http.server + SQLite，并直接给 static/ 下的单页面前端提供 JSON 接口。

运行：  python server.py   ->  http://127.0.0.1:8000

服务端负责的规则（与数据库约束互为兜底）：
  * 用户名 / 课程代码唯一                      （UNIQUE）
  * 每个 (学生, 课程) 最多一条进行中的申请      （部分唯一索引）
  * 容量不可超卖                                （CHECK + 带条件的 UPDATE）
  * 上课时间冲突在“申请”和“审批”两处都检查      （自连接查询）
  * 选课 / 退课只在时间窗口内允许
  * 退课同样要管理员同意：学生提交退课申请（drop_pending），
    管理员同意后才释放座位，驳回则恢复为已确认
  * 登录用 PBKDF2 摘要比对，绝不保存或比较明文密码
"""
import datetime as dt
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import common
import seed

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
APP_STATUSES = ("pending", "confirmed", "rejected", "dropped", "drop_pending")
STATUS_ZH = {
    "pending": "待审核",
    "confirmed": "已确认",
    "rejected": "已拒绝",
    "dropped": "已退课",
    "drop_pending": "退课待审核",
}

# 会话表：token -> user_id。与原项目一样放在内存里，重启服务端即全部登出。
SESSIONS = {}


# ------------------------------------------------------------------ 工具函数

@contextmanager
def tx(con):
    """显式事务：成功提交，任何异常回滚。

    BEGIN IMMEDIATE 会立刻取得写锁，同一个学生并发提交的两条申请会被
    串行化，配合下面的“先查后写”就不会出现两次都通过的竞态。
    """
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.rollback()
        raise
    con.commit()


class Reject(Exception):
    """业务规则拒绝：回滚当前事务，并返回指定状态码的错误信息。"""

    def __init__(self, message, status=409, **extra):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra


def rows(con, sql, params=()):
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def row(con, sql, params=()):
    found = con.execute(sql, params).fetchone()
    return dict(found) if found is not None else None


def window_info(con):
    """选课窗口：返回起止日期和今天是否开放。"""
    config = {r["key"]: r["value"] for r in rows(con, "SELECT key, value FROM app_config")}
    start = config.get("add_drop_start")
    end = config.get("add_drop_end")
    today = dt.date.today().isoformat()
    is_open = True if not start or not end else start <= today <= end
    return {"start": start, "end": end, "today": today, "open": is_open}


def find_conflicts(con, student_id, course_id):
    """原项目的主查询：该学生已选课程中与目标课程时间重叠的记录。

    两个每周时段冲突 <=> 同一天，且各自都在对方结束之前开始：
        c2.start_time < c1.end_time AND c2.end_time > c1.start_time
    严格不等号：前后紧挨着的两节课不算冲突。

    退课待审核的课仍然占着座位和课表，所以也算进行中。
    """
    return rows(
        con,
        """
        SELECT a.application_id, a.status,
               c2.code, c2.title, c2.day_of_week, c2.start_time, c2.end_time
        FROM applications a
        JOIN courses c1 ON c1.course_id = ?
        JOIN courses c2 ON c2.course_id = a.course_id
        WHERE a.student_id = ?
          AND a.status IN ('pending', 'confirmed', 'drop_pending')
          AND a.course_id <> ?
          AND c2.day_of_week = c1.day_of_week
          AND c2.start_time < c1.end_time
          AND c2.end_time   > c1.start_time
        ORDER BY c2.day_of_week, c2.start_time
        """,
        (course_id, student_id, course_id),
    )


def _hhmm(value):
    return (
        isinstance(value, str)
        and len(value) == 5
        and value[2] == ":"
        and value[:2].isdecimal()
        and value[3:].isdecimal()
        and 0 <= int(value[:2]) <= 23
        and 0 <= int(value[3:]) <= 59
    )


def _positive_int(value):
    """只接受正整数（2.5 这样的浮点数直接拒绝，不静默截断）。"""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value > 0
    return isinstance(value, str) and value.strip().isdecimal() and int(value) > 0


def course_payload_errors(d):
    """校验一门课程的完整字段，返回错误说明列表。"""
    errors = []
    for field in ("code", "title", "location"):
        if not isinstance(d.get(field), str) or not d[field].strip():
            errors.append(f"{field} 不能为空")
    if d.get("day_of_week") not in DAYS:
        errors.append("day_of_week 必须是 Mon..Sun")
    if not _hhmm(d.get("start_time")):
        errors.append("start_time 必须是 HH:MM（24 小时制）")
    if not _hhmm(d.get("end_time")):
        errors.append("end_time 必须是 HH:MM（24 小时制）")
    if _hhmm(d.get("start_time")) and _hhmm(d.get("end_time")) \
            and d["start_time"] >= d["end_time"]:
        errors.append("开始时间必须早于结束时间")
    for field in ("credits", "capacity"):
        if not _positive_int(d.get(field)):
            errors.append(f"{field} 必须是正整数")
    return errors


# ------------------------------------------------------------------ 接口上下文

class Ctx:
    """一次 API 调用的上下文。"""

    def __init__(self, params, query, body, token):
        self.params = params
        self.query = query
        self.body = body or {}
        self.token = token
        self.con = None
        self.user = None

    def q(self, name, default=""):
        values = self.query.get(name)
        return values[0] if values else default


def current_user(con, token):
    if not token:
        return None
    user_id = SESSIONS.get(token)
    if user_id is None:
        return None
    return row(con, "SELECT * FROM users WHERE user_id = ?", (user_id,))


def require(ctx, role=None):
    if ctx.user is None:
        raise Reject("登录状态已失效，请重新登录。", 401)
    if role is not None and ctx.user["role"] != role:
        raise Reject("当前账号没有执行该操作的权限。", 403)
    return ctx.user


def conflict_message(conflict):
    return "与 {}（{}）时间冲突：{} {}–{}。".format(
        conflict["code"],
        STATUS_ZH.get(conflict["status"], conflict["status"]),
        conflict["day_of_week"],
        conflict["start_time"],
        conflict["end_time"],
    )


# ------------------------------------------------------------------ 账号

def register(ctx):
    d = ctx.body
    username = str(d.get("username", "")).strip()
    password = str(d.get("password", ""))
    name = str(d.get("name", "")).strip()
    if not username or not password or not name:
        raise Reject("用户名、密码和姓名都必须填写。", 400)
    if not re.fullmatch(r"[A-Za-z0-9_]{3,40}", username):
        raise Reject("用户名只能是 3–40 位字母、数字或下划线。", 400)
    if len(password) < 6:
        raise Reject("密码至少需要 6 个字符。", 400)
    if len(name) > 60:
        raise Reject("姓名过长。", 400)
    try:
        cur = ctx.con.execute(
            "INSERT INTO users (username, password_hash, name, role)"
            " VALUES (?, ?, ?, 'student')",
            (username, common.hash_password(password), name),
        )
    except sqlite3.IntegrityError:
        raise Reject(f"用户名 {username} 已被占用。", 409)
    return 201, {"message": f"账号 {username} 创建成功，可以登录了。",
                 "user_id": cur.lastrowid}


def login(ctx):
    username = str(ctx.body.get("username", "")).strip()
    password = str(ctx.body.get("password", ""))
    user = row(ctx.con, "SELECT * FROM users WHERE username = ?", (username,))
    if user is None or not common.verify_password(password, user["password_hash"]):
        raise Reject("用户名或密码不正确。", 401)
    token = secrets.token_hex(16)
    SESSIONS[token] = user["user_id"]
    return {
        "message": f"欢迎回来，{user['name']}。",
        "token": token,
        "role": user["role"],
        "username": user["username"],
        "name": user["name"],
    }


def logout(ctx):
    SESSIONS.pop(ctx.token, None)
    return {"message": "已退出登录。"}


def me(ctx):
    user = require(ctx)
    return {
        "username": user["username"],
        "name": user["name"],
        "tel": user["tel"],
        "role": user["role"],
    }


def update_profile(ctx):
    user = require(ctx)
    tel = str(ctx.body.get("tel", "")).strip()
    if not tel:
        raise Reject("请填写联系电话。", 400)
    if len(tel) > 30:
        raise Reject("联系电话过长。", 400)
    ctx.con.execute("UPDATE users SET tel = ? WHERE user_id = ?",
                    (tel, user["user_id"]))
    return {"message": "联系方式已保存。", "tel": tel}


def meta(ctx):
    return {
        "days": list(DAYS),
        "statuses": list(APP_STATUSES),
        "window": window_info(ctx.con),
        "today": dt.date.today().isoformat(),
    }


# ------------------------------------------------------------------ 课程

def list_courses(ctx):
    day = ctx.q("day").strip().capitalize()
    if day and day not in DAYS:
        raise Reject("day 必须是 Mon..Sun 之一。", 400)
    sql = """SELECT course_id, code, title, day_of_week, start_time, end_time,
                    location, credits, capacity, confirmed_count,
                    capacity - confirmed_count AS vacant
             FROM courses"""
    params = []
    if day:
        sql += " WHERE day_of_week = ?"
        params.append(day)
    sql += " ORDER BY code"
    return {"courses": rows(ctx.con, sql, params)}


def course_details(ctx):
    code = ctx.params["code"]
    course = row(ctx.con, "SELECT * FROM courses WHERE code = ?", (code,))
    if course is None:
        raise Reject(f"课程 {code} 不存在。", 404)
    counts = {r["status"]: r["n"] for r in rows(
        ctx.con,
        "SELECT status, COUNT(*) AS n FROM applications"
        " WHERE course_id = ? GROUP BY status",
        (course["course_id"],),
    )}
    return {"course": {k: v for k, v in course.items() if k != "course_id"},
            "applications": counts}


# ------------------------------------------------------------------ 学生端

def apply_course(ctx):
    user = require(ctx, "student")
    code = str(ctx.body.get("course", "")).strip()
    if not code:
        raise Reject("请提供课程代码。", 400)
    con = ctx.con

    try:
        with tx(con):
            if not window_info(con)["open"]:
                raise Reject("当前不在选课时间窗口内。", 409)

            course = row(con, "SELECT * FROM courses WHERE code = ?", (code,))
            if course is None:
                raise Reject(f"课程 {code} 不存在。", 404)

            # 已有进行中的申请：直接告诉学生是哪一条，不再新建。
            existing = row(
                con,
                """SELECT application_id, status FROM applications
                   WHERE student_id = ? AND course_id = ?
                     AND status IN ('pending', 'confirmed', 'drop_pending')""",
                (user["user_id"], course["course_id"]),
            )
            if existing is not None:
                raise Reject(
                    "你已经申请过 {}（申请 A{}，{}）。".format(
                        code, existing["application_id"],
                        STATUS_ZH.get(existing["status"], existing["status"])),
                    409,
                    application_id=existing["application_id"],
                    status=existing["status"],
                )

            # 课程已满：不再生成任何可操作的申请。
            if course["confirmed_count"] >= course["capacity"]:
                raise Reject(
                    "课程 {} 已满（{}/{}）。".format(
                        code, course["confirmed_count"], course["capacity"]),
                    409,
                )

            conflicts = find_conflicts(con, user["user_id"], course["course_id"])
            if conflicts:
                raise Reject(conflict_message(conflicts[0]), 409, conflicts=conflicts)

            cur = con.execute(
                "INSERT INTO applications (student_id, course_id) VALUES (?, ?)",
                (user["user_id"], course["course_id"]),
            )
            app_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise Reject("该课程已有进行中的申请。", 409)

    return 201, {
        "message": f"申请成功（A{app_id}），等待教务管理员审核。",
        "application_id": app_id,
        "status": "pending",
    }


def my_applications(ctx):
    user = require(ctx, "student")
    status = ctx.q("status", "all")
    if status not in ("all",) + APP_STATUSES:
        raise Reject("status 只能是 all/pending/confirmed/rejected/dropped/drop_pending。",
                     400)
    sql = """SELECT a.application_id, a.status, a.created_at, a.decided_at,
                    a.drop_requested_at,
                    c.code, c.title, c.day_of_week, c.start_time, c.end_time,
                    c.location, c.credits
             FROM applications a JOIN courses c ON c.course_id = a.course_id
             WHERE a.student_id = ?"""
    params = [user["user_id"]]
    if status != "all":
        sql += " AND a.status = ?"
        params.append(status)
    sql += " ORDER BY a.application_id"
    return {"applications": rows(ctx.con, sql, params)}


def drop_course(ctx):
    """学生申请退课：只打标记，等管理员同意后才真正释放座位。"""
    user = require(ctx, "student")
    code = str(ctx.body.get("course", "")).strip()
    if not code:
        raise Reject("请提供课程代码。", 400)
    con = ctx.con

    with tx(con):
        if not window_info(con)["open"]:
            raise Reject("当前不在选课时间窗口内。", 409)

        selected = row(
            con,
            """SELECT a.application_id, a.status, a.course_id
               FROM applications a JOIN courses c ON c.course_id = a.course_id
               WHERE a.student_id = ? AND c.code = ?
                 AND a.status IN ('confirmed', 'drop_pending')""",
            (user["user_id"], code),
        )
        if selected is None:
            raise Reject(f"没有找到已确认的 {code} 选课记录。", 404)
        if selected["status"] == "drop_pending":
            raise Reject(f"{code} 的退课申请已提交，正在等待管理员审核。", 409)

        cur = con.execute(
            "UPDATE applications SET status = 'drop_pending',"
            " drop_requested_at = datetime('now', 'localtime')"
            " WHERE application_id = ? AND status = 'confirmed'",
            (selected["application_id"],),
        )
        if cur.rowcount != 1:
            raise Reject("选课状态已变化，请刷新后重试。", 409)

    return {
        "message": f"已提交 {code} 的退课申请，等待教务管理员审核。",
        "application_id": selected["application_id"],
        "status": "drop_pending",
    }


# ------------------------------------------------------------------ 管理员端

def admin_add_course(ctx):
    require(ctx, "admin")
    d = ctx.body
    problems = course_payload_errors(d)
    if problems:
        raise Reject("课程信息不合法：" + "；".join(problems) + "。", 400)
    try:
        ctx.con.execute(
            """INSERT INTO courses (code, title, day_of_week, start_time,
                                    end_time, location, credits, capacity)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (d["code"].strip(), d["title"].strip(), d["day_of_week"],
             d["start_time"], d["end_time"], str(d["location"]).strip(),
             int(d["credits"]), int(d["capacity"])),
        )
    except sqlite3.IntegrityError:
        raise Reject(f"课程代码 {d['code']} 已存在。", 409)
    return 201, {"message": f"课程 {d['code']} 已创建。"}


def admin_update_course(ctx):
    require(ctx, "admin")
    code = ctx.params["code"]
    con = ctx.con
    course = row(con, "SELECT * FROM courses WHERE code = ?", (code,))
    if course is None:
        raise Reject(f"课程 {code} 不存在。", 404)

    d = ctx.body
    fields = {k: d[k] for k in ("title", "day_of_week", "start_time",
                                "end_time", "location", "credits", "capacity")
              if k in d}
    if not fields:
        raise Reject("没有需要修改的字段。", 400)

    merged = dict(course)
    merged.update(fields)
    problems = course_payload_errors(merged)
    if problems:
        raise Reject("课程信息不合法：" + "；".join(problems) + "。", 400)
    if int(merged["capacity"]) < int(course["confirmed_count"]):
        raise Reject(
            "容量不能小于已确认人数（{}）。".format(course["confirmed_count"]), 409)

    convert = {
        "title": lambda v: str(v).strip(),
        "day_of_week": str,
        "start_time": str,
        "end_time": str,
        "location": lambda v: str(v).strip(),
        "credits": int,
        "capacity": int,
    }
    sets = ", ".join(f"{key} = ?" for key in fields)
    try:
        con.execute(
            f"UPDATE courses SET {sets} WHERE course_id = ?",
            [convert[key](fields[key]) for key in fields] + [course["course_id"]],
        )
    except sqlite3.IntegrityError:
        raise Reject("修改违反了数据库约束。", 409)
    return {"message": f"课程 {code} 已更新。"}


def admin_delete_course(ctx):
    require(ctx, "admin")
    code = ctx.params["code"]
    con = ctx.con
    with tx(con):
        course = row(con, "SELECT * FROM courses WHERE code = ?", (code,))
        if course is None:
            raise Reject(f"课程 {code} 不存在。", 404)
        used = con.execute(
            "SELECT COUNT(*) FROM applications WHERE course_id = ?",
            (course["course_id"],),
        ).fetchone()[0]
        if used:
            raise Reject(f"课程 {code} 还有 {used} 条申请记录，不能删除。", 409)
        cur = con.execute("DELETE FROM courses WHERE course_id = ?",
                          (course["course_id"],))
        if cur.rowcount != 1:
            raise Reject("课程已被其他操作删除，请刷新后重试。", 409)
    return {"message": f"课程 {code} 已删除。"}


def admin_applications(ctx):
    require(ctx, "admin")
    status = ctx.q("status", "todo")
    if status not in ("all", "todo") + APP_STATUSES:
        raise Reject("status 只能是 all/todo/pending/confirmed/rejected/dropped/drop_pending。",
                     400)
    course_code = ctx.q("course").strip()
    sql = """SELECT a.application_id, u.username, u.name AS student_name,
                    c.code AS course_code, c.title, c.day_of_week,
                    c.start_time, c.end_time, a.status, a.created_at,
                    a.decided_at, a.drop_requested_at
             FROM applications a
             JOIN users u   ON u.user_id = a.student_id
             JOIN courses c ON c.course_id = a.course_id
             WHERE 1 = 1"""
    params = []
    if status == "todo":
        # 待处理 = 新的选课申请 + 学生提交的退课申请
        sql += " AND a.status IN ('pending', 'drop_pending')"
    elif status != "all":
        sql += " AND a.status = ?"
        params.append(status)
    if course_code:
        sql += " AND c.code = ?"
        params.append(course_code)
    sql += " ORDER BY a.application_id"
    return {"applications": rows(ctx.con, sql, params)}


def admin_approve(ctx):
    """管理员同意：选课申请 -> 已确认；退课申请 -> 已退课并释放座位。"""
    require(ctx, "admin")
    app_id = int(ctx.params["app_id"])
    con = ctx.con

    with tx(con):
        application = row(
            con,
            """SELECT a.*, c.code AS course_code, c.capacity, c.confirmed_count
               FROM applications a JOIN courses c ON c.course_id = a.course_id
               WHERE a.application_id = ?""",
            (app_id,),
        )
        if application is None:
            raise Reject(f"申请 A{app_id} 不存在。", 404)
        if application["status"] not in ("pending", "drop_pending"):
            raise Reject(
                "申请 A{} 已经处理过了（{}）。".format(
                    app_id, STATUS_ZH.get(application["status"], application["status"])),
                409,
            )

        if application["status"] == "pending":
            # 审批前再查一次时间冲突：学生申请之后可能又有别的课被确认。
            conflicts = find_conflicts(con, application["student_id"],
                                       application["course_id"])
            if conflicts:
                raise Reject(conflict_message(conflicts[0]), 409, conflicts=conflicts)

            # 带条件的 UPDATE 抢座位：课程刚好满员时影响 0 行，整笔回滚。
            cur = con.execute(
                "UPDATE courses SET confirmed_count = confirmed_count + 1"
                " WHERE course_id = ? AND confirmed_count < capacity",
                (application["course_id"],),
            )
            if cur.rowcount != 1:
                raise Reject(
                    "课程 {} 已满（{}/{}）。".format(
                        application["course_code"],
                        application["confirmed_count"],
                        application["capacity"]),
                    409,
                )
            cur = con.execute(
                "UPDATE applications SET status = 'confirmed',"
                " decided_at = datetime('now', 'localtime')"
                " WHERE application_id = ? AND status = 'pending'",
                (app_id,),
            )
            if cur.rowcount != 1:
                raise Reject("申请状态已被其他操作改变，请刷新。", 409)
            message = f"已通过申请 A{app_id}（{application['course_code']}）。"
        else:
            # 退课申请：释放座位，并把申请标记为已退课。
            cur = con.execute(
                "UPDATE courses SET confirmed_count = confirmed_count - 1"
                " WHERE course_id = ? AND confirmed_count > 0",
                (application["course_id"],),
            )
            if cur.rowcount != 1:
                raise Reject(
                    f"课程 {application['course_code']} 的已确认人数已变化，请刷新后重试。",
                    409)
            cur = con.execute(
                "UPDATE applications SET status = 'dropped',"
                " decided_at = datetime('now', 'localtime'), drop_requested_at = NULL"
                " WHERE application_id = ? AND status = 'drop_pending'",
                (app_id,),
            )
            if cur.rowcount != 1:
                raise Reject("申请状态已被其他操作改变，请刷新。", 409)
            message = (f"已同意 A{app_id} 的退课申请"
                       f"（{application['course_code']}），座位已释放。")

    return {"message": message}


def admin_reject(ctx):
    """管理员拒绝：选课申请 -> 已拒绝；退课申请 -> 恢复为已确认。"""
    require(ctx, "admin")
    app_id = int(ctx.params["app_id"])
    con = ctx.con
    with tx(con):
        application = row(
            con,
            """SELECT a.*, c.code AS course_code
               FROM applications a JOIN courses c ON c.course_id = a.course_id
               WHERE a.application_id = ?""",
            (app_id,),
        )
        if application is None:
            raise Reject(f"申请 A{app_id} 不存在。", 404)
        if application["status"] not in ("pending", "drop_pending"):
            raise Reject(
                "申请 A{} 已经处理过了（{}）。".format(
                    app_id, STATUS_ZH.get(application["status"], application["status"])),
                409,
            )

        if application["status"] == "pending":
            cur = con.execute(
                "UPDATE applications SET status = 'rejected',"
                " decided_at = datetime('now', 'localtime')"
                " WHERE application_id = ? AND status = 'pending'",
                (app_id,),
            )
            if cur.rowcount != 1:
                raise Reject(f"申请 A{app_id} 已经处理过了。", 409)
            message = f"已拒绝申请 A{app_id}（{application['course_code']}）。"
        else:
            cur = con.execute(
                "UPDATE applications SET status = 'confirmed', drop_requested_at = NULL"
                " WHERE application_id = ? AND status = 'drop_pending'",
                (app_id,),
            )
            if cur.rowcount != 1:
                raise Reject(f"申请 A{app_id} 已经处理过了。", 409)
            message = (f"已驳回 A{app_id} 的退课申请"
                       f"（{application['course_code']}），课程保持已确认。")
    return {"message": message}


def admin_registrations(ctx):
    require(ctx, "admin")
    course_code = ctx.q("course").strip()
    status = ctx.q("status", "confirmed")
    if not course_code:
        raise Reject("请提供课程代码。", 400)
    if status not in ("all",) + APP_STATUSES:
        raise Reject("status 只能是 all/pending/confirmed/rejected/dropped/drop_pending。",
                     400)
    sql = """SELECT a.application_id, u.username, u.name AS student_name,
                    u.tel, c.code AS course_code, a.status,
                    a.created_at, a.decided_at, a.drop_requested_at
             FROM applications a
             JOIN users u   ON u.user_id = a.student_id
             JOIN courses c ON c.course_id = a.course_id
             WHERE c.code = ?"""
    params = [course_code]
    if status != "all":
        sql += " AND a.status = ?"
        params.append(status)
    sql += " ORDER BY a.application_id"
    result = rows(ctx.con, sql, params)
    if not result:
        exists = ctx.con.execute(
            "SELECT 1 FROM courses WHERE code = ?", (course_code,)
        ).fetchone()
        if exists is None:
            raise Reject(f"课程 {course_code} 不存在。", 404)
    return {"applications": result}


def admin_statistics(ctx):
    require(ctx, "admin")
    return {"statistics": rows(
        ctx.con,
        """SELECT c.code, c.title, c.day_of_week, c.start_time, c.end_time,
                  c.capacity, c.confirmed_count,
                  c.capacity - c.confirmed_count AS vacant,
                  (SELECT COUNT(*) FROM applications a
                    WHERE a.course_id = c.course_id
                      AND a.status IN ('pending', 'drop_pending')) AS pending_count
           FROM courses c
           ORDER BY c.code""",
    )}


def admin_update_window(ctx):
    """维护选课 / 退课时间窗口（app_config 里的两个 ISO 日期）。"""
    require(ctx, "admin")
    start = str(ctx.body.get("start", "")).strip()
    end = str(ctx.body.get("end", "")).strip()
    for value in (start, end):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise Reject("日期格式必须是 YYYY-MM-DD。", 400)
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            raise Reject(f"日期 {value} 不存在。", 400)
    if start > end:
        raise Reject("开始日期不能晚于结束日期。", 400)

    con = ctx.con
    with tx(con):
        con.execute(
            "INSERT OR REPLACE INTO app_config (key, value)"
            " VALUES ('add_drop_start', ?)", (start,))
        con.execute(
            "INSERT OR REPLACE INTO app_config (key, value)"
            " VALUES ('add_drop_end', ?)", (end,))
    return {"message": f"选课窗口已更新为 {start} 至 {end}。",
            "window": window_info(con)}


# ------------------------------------------------------------------ 路由

_ROUTE_SPECS = [
    ("POST", r"^/api/register\Z", register),
    ("POST", r"^/api/login\Z", login),
    ("POST", r"^/api/logout\Z", logout),
    ("GET", r"^/api/me\Z", me),
    ("PUT", r"^/api/profile\Z", update_profile),
    ("GET", r"^/api/meta\Z", meta),
    ("GET", r"^/api/courses\Z", list_courses),
    ("GET", r"^/api/courses/(?P<code>[^/]+)\Z", course_details),
    ("POST", r"^/api/applications\Z", apply_course),
    ("GET", r"^/api/applications\Z", my_applications),
    ("POST", r"^/api/drop\Z", drop_course),
    ("POST", r"^/api/admin/courses\Z", admin_add_course),
    ("PUT", r"^/api/admin/courses/(?P<code>[^/]+)\Z", admin_update_course),
    ("DELETE", r"^/api/admin/courses/(?P<code>[^/]+)\Z", admin_delete_course),
    ("GET", r"^/api/admin/applications\Z", admin_applications),
    ("POST", r"^/api/admin/applications/(?P<app_id>\d+)/approve\Z", admin_approve),
    ("POST", r"^/api/admin/applications/(?P<app_id>\d+)/reject\Z", admin_reject),
    ("GET", r"^/api/admin/registrations\Z", admin_registrations),
    ("GET", r"^/api/admin/statistics\Z", admin_statistics),
    ("PUT", r"^/api/admin/window\Z", admin_update_window),
]

ROUTES = [(method, re.compile(pattern), handler)
          for method, pattern, handler in _ROUTE_SPECS]


def dispatch(method, path, query, body, token):
    """把一次请求交给对应处理函数，返回 (HTTP 状态码, JSON 内容)。"""
    for route_method, pattern, handler in ROUTES:
        if route_method != method:
            continue
        match = pattern.match(path)
        if match is None:
            continue

        ctx = Ctx(match.groupdict(), query, body, token)
        con = common.connect()
        ctx.con = con
        try:
            ctx.user = current_user(con, token)
            result = handler(ctx)
            if isinstance(result, tuple):
                return result
            return 200, result
        except Reject as exc:
            payload = {"error": exc.message}
            payload.update(exc.extra)
            return exc.status, payload
        except sqlite3.Error:
            traceback.print_exc()
            return 500, {"error": "数据库操作失败，本次修改已回滚。"}
        finally:
            con.close()

    return 404, {"error": "接口不存在。"}


# ------------------------------------------------------------------ HTTP 层

class BodyError(Exception):
    """请求体不合法（大小 / JSON 格式 / 不是对象）。"""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "CourseSelectionWeb/1.0"

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PUT(self):
        self.handle_request("PUT")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def handle_request(self, method):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        if path.startswith("/api/"):
            try:
                body = self.read_json()
            except BodyError as exc:
                self.send_json(exc.status, {"error": exc.message})
                return
            token = self.headers.get("X-Auth-Token", "") or ""
            try:
                status, payload = dispatch(method, path, query, body, token)
            except Exception:                      # 兜底：任何异常都返回 JSON
                traceback.print_exc()
                status, payload = 500, {"error": "服务器内部错误。"}
            self.send_json(status, payload)
            return

        if method != "GET":
            self.send_json(405, {"error": "不支持的请求方法。"})
            return
        self.serve_static(path)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 1024 * 1024:
            raise BodyError(413, "请求体过大。")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BodyError(400, "请求体必须是合法的 JSON。")
        if not isinstance(data, dict):
            raise BodyError(400, "请求体必须是 JSON 对象。")
        return data

    def send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def serve_static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        root = os.path.realpath(STATIC_DIR)
        target = os.path.realpath(os.path.join(STATIC_DIR, path.lstrip("/")))
        if not (target == root or target.startswith(root + os.sep)) \
                or not os.path.isfile(target):
            self.send_json(404, {"error": "文件不存在。"})
            return
        content_type = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
                "application/javascript", "application/json", "image/svg+xml"):
            content_type += "; charset=utf-8"
        with open(target, "rb") as handle:
            data = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))


# ------------------------------------------------------------------ 启动

def prepare_database():
    """首次运行时自动建库并灌入演示数据。"""
    try:
        con = common.init_db()
        try:
            created = seed.ensure_seeded(con)
        finally:
            con.close()
    except sqlite3.Error as exc:
        sys.exit(f"无法初始化数据库：{exc}\n"
                 f"请确认 {common.DATA_DIR} 可写；也可以删除 data/app.db 后重试。")
    if created:
        print(f"已初始化演示数据库：{common.DB_PATH}")


def main():
    try:
        port = int(os.environ.get("PORT", "8000"))
    except ValueError:
        sys.exit('PORT 环境变量的值不是数字。示例：set PORT=8001 && python server.py')
    prepare_database()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        sys.exit(f"端口 {port} 无法使用（{exc}）。\n"
                 f"可以换一个端口：set PORT=8001 && python server.py")
    print(f"选课系统已启动：http://127.0.0.1:{port}  （Ctrl+C 停止）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
