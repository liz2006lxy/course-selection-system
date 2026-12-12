# 选课系统 · 网页版（course-selection-web）

以 `../course-selection` 的代码为基础重做的选课系统网页版：保留原来的数据库设计、
业务规则和核心 SQL，把命令行客户端换成简约风格的单页面网页。

- **后端**：Python 标准库 `http.server` + `sqlite3`，零第三方依赖
- **前端**：原生 HTML / CSS / JavaScript，无构建步骤
- **风格**：留白、细边框、单一主色，桌面与手机都能用

## 运行

只需要装好 Python 3.10 及以上版本，**不需要 pip install 任何东西**。

```bash
cd course-selection-web
python server.py
```

然后打开 <http://127.0.0.1:8000>（Windows 也可以双击 `start.bat`）。
首次启动会自动建库并写入演示数据。

演示账号：

| 身份 | 用户名 | 密码 |
|---|---|---|
| 学生 | `zhen001` | `Zhen12345` |
| 教务管理员 | `jia001` | `Jia12345` |

`demo` 数据里还有 25 个演示学生 `demo001`–`demo025`，密码都是
`Demo12345`（`demo025` 有一条待审核的选课申请，`demo001` 有一条待审批的
退课申请），用来让审批、统计和名单页面有内容可看。也可以自己注册学生账号
（管理员账号只能由学校预置）。

## 功能

学生：

- 注册、登录；查看与修改个人信息（联系电话）
- 浏览课程目录，按星期筛选、按关键词搜索、只看有余量的课
- 提交选课申请；等待审核期间不能重复申请同一门课
- 查看申请进度（待审核 / 已确认 / 退课待审核 / 已拒绝 / 已退课）
- 申请退课：提交后由教务管理员同意才真正退掉（弹窗确认，不用浏览器默认对话框）

教务管理员：

- 课程目录维护：新增、修改、删除（已有申请记录的课程不能删除）
- 审批申请：“待处理”里同时处理选课申请和退课申请
  - 选课申请：通过 / 拒绝；通过时再次校验容量和时间冲突
  - 退课申请：同意退课（释放座位）/ 驳回（恢复为已确认）
- 选课统计：容量、已确认人数、空位、待审核数、占用率
- 维护选课 / 退课时间窗口（在“选课统计”页底部）
- 名单查询：按课程和状态查看选课名单

## 目录结构

```
course-selection-web/
├── server.py          # HTTP 服务 + JSON API + 业务规则
├── common.py          # SQLite 连接、建库、PBKDF2 密码哈希
├── schema.sql         # 表、CHECK 约束、部分唯一索引
├── seed.py            # 演示数据（demo / test / example）
├── start.bat          # Windows 一键启动
├── static/
│   ├── index.html     # 页面骨架
│   ├── style.css      # 简约样式
│   └── app.js         # 前端逻辑（原生 JS）
└── data/app.db        # 首次运行自动生成
```

## 与原始项目的对应关系

| 原项目 | 网页版 | 说明 |
|---|---|---|
| `server.py`（Flask + PostgreSQL） | `server.py`（http.server + SQLite） | 接口风格、业务规则、校验逻辑沿用原设计；退课改为需要管理员同意 |
| `client.py`（命令行） | `static/index.html` + `app.js` | 浏览器直接调用同一套 JSON 接口 |
| `common.py` | `common.py` | 连接与密码哈希改为 SQLite 实现，并负责旧库迁移 |
| `schema.sql` | `schema.sql` | 表、约束、索引沿用原设计，另加 `drop_pending` 退课审核状态 |
| `seed.py` | `seed.py` | 保留测试集 / 示例集，另加 6 门扩展课和演示学生 |

主要接口：`POST /api/register`、`POST /api/login`、`GET /api/courses`、
`POST /api/applications`、`POST /api/drop`、`GET /api/admin/applications`、
`POST /api/admin/applications/<id>/approve|reject`、`GET /api/admin/statistics`、
`PUT /api/admin/window` 等。

## 数据与业务规则

- 一门课占一个每周时段（星期 + 开始 + 结束）；同一天且时间区间有重叠即冲突，
  前后紧挨着不算冲突。申请和审批时都会检查。
- 每个学生对同一门课最多一条进行中的申请；被拒绝 / 已退课的记录留作历史，
  不影响之后重新申请。
- 申请不占座位，审批通过才占；`confirmed_count` 由带条件的 UPDATE 维护，
  `CHECK (confirmed_count <= capacity)` 兜底，不会超卖。
- 退课同样要审核：学生提交退课申请后状态变为 `drop_pending`，座位仍保留；
  管理员同意后才扣减 `confirmed_count` 并标记为 `dropped`，驳回则回到已确认。
- 申请和退课只在 `app_config` 配置的时间窗口内允许（默认今天前 1 天到后 7 天）；
  管理员可以在「选课统计」页直接修改窗口，不必重置数据。
- 密码以 `pbkdf2$<salt>$<digest>` 存储，登录时重新计算摘要比对。

## 常用命令

```bash
python server.py              # 启动（默认 8000 端口）
python seed.py demo           # 重置数据库并载入演示数据（推荐）
python seed.py test           # 只载入测试集 C201-C204
python seed.py example        # 只载入示例集 C101-C104
```

换端口：

```powershell
$env:PORT = 8001; python server.py     # PowerShell
set PORT=8001 && python server.py      # cmd
```

## 说明

- 会话保存在服务端内存里，重启服务端后需要重新登录。
- 演示数据只用于展示流程，课程名称和容量取自原项目的公开数据与扩展数据。
- 如果 8000 端口被占用，按上面的方法换一个端口即可。
