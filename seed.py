"""演示数据脚本。

用法：
    python seed.py demo      # 默认：测试集 4 门课 + 6 门扩展课（推荐）
    python seed.py test      # 只加载测试集 C201-C204
    python seed.py example   # 只加载示例集 C101-C104（zhen001 需自行注册）

数据取自原 course-selection/seed.py，保证与原项目演示时一致；
demo 模式额外补充 6 门不同星期的课程，让网页看起来更像真实课表。
"""
import datetime as dt
import sys

import common

WEEKDAY_MAP = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# demo 模式额外补充的课程：(代码, 名称, 星期, 开始, 结束, 地点, 学分, 容量)
EXTRA_COURSES = [
    ("C205", "Artificial Intelligence", "Mon", "14:00", "15:30", "Teaching Building 205", 3, 40),
    ("C206", "Software Engineering", "Tue", "09:00", "10:30", "Teaching Building 206", 3, 30),
    ("C207", "Computer Graphics", "Wed", "14:00", "15:30", "Teaching Building 207", 3, 25),
    ("C208", "Data Structures", "Thu", "09:00", "10:30", "Teaching Building 208", 3, 50),
    ("C209", "Machine Learning", "Thu", "14:00", "15:30", "Teaching Building 209", 3, 35),
    ("C210", "Human-Computer Interaction", "Fri", "10:00", "11:30", "Teaching Building 210", 3, 20),
]


def add_user(con, username, password, name, role, tel=None):
    cur = con.execute(
        "INSERT INTO users (username, password_hash, name, tel, role)"
        " VALUES (?, ?, ?, ?, ?)",
        (username, common.hash_password(password), name, tel, role),
    )
    return cur.lastrowid


def add_course(con, code, title, day, start, end, location, credits, capacity):
    cur = con.execute(
        """INSERT INTO courses (code, title, day_of_week, start_time, end_time,
                                location, credits, capacity)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (code, title, day, start, end, location, credits, capacity),
    )
    return cur.lastrowid


def add_application(con, student_id, course_id, status):
    cur = con.execute(
        "INSERT INTO applications (student_id, course_id, status)"
        " VALUES (?, ?, ?)",
        (student_id, course_id, status),
    )
    return cur.lastrowid


def course_id(con, code):
    return con.execute("SELECT course_id FROM courses WHERE code = ?",
                       (code,)).fetchone()[0]


def set_window(con, start=None, end=None):
    """选课窗口：默认 T-1 .. T+7，与原项目 seed.py 一致。"""
    today = dt.date.today()
    s = start or (today - dt.timedelta(days=1)).isoformat()
    e = end or (today + dt.timedelta(days=7)).isoformat()
    con.executemany(
        "INSERT OR REPLACE INTO app_config (key, value) VALUES (?, ?)",
        [("add_drop_start", s), ("add_drop_end", e)],
    )


def sync_confirmed_counts(con):
    """由申请记录重算 confirmed_count（种子数据绕过接口直接插入）。

    退课待审核的申请仍然占着座位，所以和已确认一起计数；
    这和服务端“退课先标记、同意后才减一”的规则一致。
    """
    con.execute(
        """UPDATE courses
           SET confirmed_count = (SELECT COUNT(*) FROM applications a
                                  WHERE a.course_id = courses.course_id
                                    AND a.status IN ('confirmed', 'drop_pending'))"""
    )


# ---------------------------------------------------------------- 两套数据集

def seed_example(con):
    """示例集：C101-C104；zhen001 不在种子里（C01 步骤自行注册）。"""
    add_user(con, "jia001", "Jia12345", "Laoshi Jia", "admin", "13900000002")

    add_course(con, "C101", "Database Systems", "Mon", "09:00", "10:30",
               "Teaching Building 101", 3, 2)
    add_course(con, "C102", "Cloud Computing", "Mon", "10:00", "11:30",
               "Teaching Building 102", 3, 3)
    add_course(con, "C103", "Computer Networks", "Tue", "14:00", "15:30",
               "Teaching Building 103", 3, 3)
    add_course(con, "C104", "Operating Systems", "Wed", "09:00", "10:30",
               "Teaching Building 104", 3, 1)

    s1 = add_user(con, "seedstu_wang", "Seed12345", "Wang Wei",
                  "student", "13700000001")
    s2 = add_user(con, "seedstu_li", "Seed12345", "Li Na",
                  "student", "13700000002")
    add_application(con, s1, course_id(con, "C101"), "confirmed")
    add_application(con, s2, course_id(con, "C104"), "confirmed")

    set_window(con)
    sync_confirmed_counts(con)
    con.commit()


def seed_test(con):
    """测试集：C201-C204，C201 两人已确认，C204 已满且有 A501 待审核。"""
    zhen = add_user(con, "zhen001", "Zhen12345", "Xuesheng Zhen",
                    "student", "13800000001")
    add_user(con, "jia001", "Jia12345", "Laoshi Jia", "admin", "13900000002")

    add_course(con, "C201", "Database Systems", "Mon", "09:00", "10:30",
               "Teaching Building 201", 3, 3)
    add_course(con, "C202", "Cloud Computing", "Mon", "10:00", "11:30",
               "Teaching Building 202", 3, 3)
    add_course(con, "C203", "Computer Networks", "Tue", "14:00", "15:30",
               "Teaching Building 203", 3, 3)
    add_course(con, "C204", "Operating Systems", "Wed", "09:00", "10:30",
               "Teaching Building 204", 3, 2)

    alice = add_user(con, "seedstu_alice", "Seed12345", "Alice Chen",
                     "student", "13700000003")
    bob = add_user(con, "seedstu_bob", "Seed12345", "Bob Huang",
                   "student", "13700000004")
    carol = add_user(con, "seedstu_carol", "Seed12345", "Carol Deng",
                     "student", "13700000005")
    dave = add_user(con, "seedstu_dave", "Seed12345", "Dave Fan",
                    "student", "13700000006")

    add_application(con, zhen, course_id(con, "C201"), "confirmed")
    add_application(con, alice, course_id(con, "C201"), "confirmed")
    add_application(con, bob, course_id(con, "C204"), "confirmed")
    add_application(con, carol, course_id(con, "C204"), "confirmed")
    # 另一名学生在 C204 满员之前提交、但还没有审核的申请：
    # 管理员看到它时会发现课程已满，正好演示“审批时再次校验容量”。
    add_application(con, dave, course_id(con, "C204"), "pending")

    set_window(con)
    sync_confirmed_counts(con)
    con.commit()


DEMO_STUDENTS = 24
DEMO_PASSWORD = "Demo12345"


def seed_demo_students(con):
    """给扩展课程补一些已确认的学生，让统计和名单页面有数据可看。

    同一份密码摘要复用给所有演示学生（密码都是 Demo12345），
    避免种子脚本为了 24 个账号跑 24 次 PBKDF2。
    """
    course_ids = {r["code"]: r["course_id"]
                  for r in con.execute("SELECT code, course_id FROM courses")}
    password_hash = common.hash_password(DEMO_PASSWORD)
    plans = {1: ("C205", "C208"), 2: ("C207",), 0: ("C205", "C209")}
    first_student_id = None
    for index in range(1, DEMO_STUDENTS + 1):
        cur = con.execute(
            "INSERT INTO users (username, password_hash, name, tel, role)"
            " VALUES (?, ?, ?, ?, 'student')",
            (f"demo{index:03d}", password_hash,
             f"Demo Student {index:02d}", f"1370000{index:04d}"),
        )
        student_id = cur.lastrowid
        if first_student_id is None:
            first_student_id = student_id
        for code in plans[index % 3]:
            con.execute(
                "INSERT INTO applications (student_id, course_id, status)"
                " VALUES (?, ?, 'confirmed')",
                (student_id, course_ids[code]),
            )

    # 再加一条可以正常审批的待审核申请，让“申请审批”页面有两种情况可看。
    cur = con.execute(
        "INSERT INTO users (username, password_hash, name, tel, role)"
        " VALUES (?, ?, ?, ?, 'student')",
        ("demo025", password_hash, "Pending Applicant", "13700000025"),
    )
    con.execute(
        "INSERT INTO applications (student_id, course_id, status)"
        " VALUES (?, ?, 'pending')",
        (cur.lastrowid, course_ids["C206"]),
    )
    # 以及一条学生已提交、等待管理员同意的退课申请（demo001 的 C208）。
    con.execute(
        "UPDATE applications SET status = 'drop_pending',"
        " drop_requested_at = datetime('now', 'localtime')"
        " WHERE student_id = ? AND course_id = ?",
        (first_student_id, course_ids["C208"]),
    )


def seed_demo(con):
    """演示用：测试集 + 6 门扩展课程 + 24 名已选课的学生。"""
    seed_test(con)
    for row in EXTRA_COURSES:
        add_course(con, *row)
    seed_demo_students(con)
    set_window(con)
    sync_confirmed_counts(con)
    con.commit()


SEEDS = {"demo": seed_demo, "test": seed_test, "example": seed_example}


def load(con, mode="demo"):
    if mode not in SEEDS:
        raise ValueError(f"unknown seed mode: {mode}")
    SEEDS[mode](con)
    sync_confirmed_counts(con)
    con.commit()


def ensure_seeded(con, mode="demo"):
    """数据库为空时自动灌入演示数据；返回是否写入。"""
    count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count:
        return False
    load(con, mode)
    return True


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "demo"
    if mode not in SEEDS:
        print("用法：python seed.py demo | test | example")
        sys.exit(1)
    try:
        con = common.reset_db()
    except PermissionError:
        sys.exit("数据库文件正被占用：请先关闭正在运行的 server.py（或启动窗口），再重新执行本脚本。")
    try:
        load(con, mode)
    finally:
        con.close()
    print(f"已重新生成数据库并载入 {mode} 数据集：{common.DB_PATH}")
    if mode == "example":
        print("管理员 jia001 / Jia12345；学生 zhen001 需要自行注册。")
    else:
        print("演示账号：学生 zhen001 / Zhen12345；管理员 jia001 / Jia12345。")


if __name__ == "__main__":
    main()
