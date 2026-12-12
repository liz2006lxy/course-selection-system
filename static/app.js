'use strict';

/* 选课系统前端：原生 JavaScript，无构建步骤、无第三方库。
   页面结构与接口一一对应：
     /api/login  /api/register  /api/me  /api/profile
     /api/courses  /api/applications  /api/drop
     /api/admin/courses  /api/admin/applications
     /api/admin/registrations  /api/admin/statistics
*/

(function () {
  var DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  var DAY_LABEL = { Mon: '周一', Tue: '周二', Wed: '周三', Thu: '周四', Fri: '周五', Sat: '周六', Sun: '周日' };
  var STATUS = {
    pending: { label: '待审核', cls: 'badge-pending' },
    confirmed: { label: '已确认', cls: 'badge-confirmed' },
    drop_pending: { label: '退课待审核', cls: 'badge-drop' },
    rejected: { label: '已拒绝', cls: 'badge-rejected' },
    dropped: { label: '已退课', cls: 'badge-dropped' }
  };
  var ROSTER_STATUS_OPTIONS = [
    ['confirmed', '已确认'],
    ['pending', '待审核'],
    ['drop_pending', '退课待审核'],
    ['rejected', '已拒绝'],
    ['dropped', '已退课'],
    ['all', '全部状态']
  ];
  var REVIEW_STATUS_OPTIONS = [
    ['todo', '待处理'],
    ['pending', '待审核'],
    ['drop_pending', '退课待审核'],
    ['confirmed', '已确认'],
    ['rejected', '已拒绝'],
    ['dropped', '已退课'],
    ['all', '全部状态']
  ];

  var state = {
    token: loadToken(),
    me: null,
    meta: null,
    view: '',
    courses: [],
    mine: [],
    catalog: { q: '', day: '', onlyVacant: false },
    review: { status: 'todo', course: '' },
    roster: { course: '', status: 'confirmed' },
    courseForm: { open: false, code: null }
  };

  /* ------------------------------------------------------------ 基础工具 */

  function $(selector, root) {
    return (root || document).querySelector(selector);
  }

  function $$(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function loadToken() {
    try {
      return localStorage.getItem('cs.token') || '';
    } catch (err) {
      return '';
    }
  }

  function saveToken(token) {
    try {
      localStorage.setItem('cs.token', token);
    } catch (err) {
      /* 隐私模式下只是不记住登录状态 */
    }
  }

  function dropToken() {
    try {
      localStorage.removeItem('cs.token');
    } catch (err) {
      /* 同上 */
    }
  }

  function esc(value) {
    var text = (value === null || value === undefined) ? '' : String(value);
    return text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function makeError(message, status) {
    var error = new Error(message);
    error.status = status;
    return error;
  }

  async function api(path, options) {
    var opts = options || {};
    var headers = {};
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    if (state.token) {
      headers['X-Auth-Token'] = state.token;
    }
    var response;
    try {
      response = await fetch(path, {
        method: opts.method || 'GET',
        headers: headers,
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
        cache: 'no-store'
      });
    } catch (err) {
      throw makeError('无法连接服务器，请确认 server.py 正在运行。', 0);
    }
    var data = {};
    try {
      data = await response.json();
    } catch (err) {
      data = {};
    }
    if (!response.ok) {
      throw makeError(data.error || ('请求失败（HTTP ' + response.status + '）'), response.status);
    }
    return data;
  }

  var toastTimer = 0;

  function toast(message, kind) {
    var el = $('#toast');
    if (!el) return;
    el.textContent = (message === null || message === undefined || message === '')
      ? '操作完成。'
      : String(message);
    el.className = 'toast' + (kind === 'error' ? ' toast-error' : '');
    el.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      el.hidden = true;
    }, 3400);
  }

  function statCard(label, value) {
    return '<div class="card stat"><div class="label">' + esc(label) +
      '</div><div class="value">' + esc(value) + '</div></div>';
  }

  function emptyRow(cols, text) {
    return '<tr><td class="empty-cell" colspan="' + cols + '">' + esc(text) + '</td></tr>';
  }

  /* ------------------------------------------------------------ 确认弹窗 */

  var modalResolve = null;

  function confirmDialog(options) {
    return new Promise(function (resolve) {
      var opts = options || {};
      modalResolve = resolve;
      $('#modal-title').textContent = opts.title || '请确认';
      $('#modal-message').textContent = opts.message || '';
      var confirmBtn = $('#modal-confirm');
      confirmBtn.textContent = opts.confirmText || '确定';
      confirmBtn.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');
      $('#modal').hidden = false;
      document.body.classList.add('modal-open');
      confirmBtn.focus();
    });
  }

  function closeDialog(result) {
    var modal = $('#modal');
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    document.body.classList.remove('modal-open');
    var resolve = modalResolve;
    modalResolve = null;
    if (resolve) resolve(Boolean(result));
  }

  function dayOptions(selected, withAll) {
    var html = withAll ? '<option value="">全部星期</option>' : '';
    DAYS.forEach(function (day) {
      html += '<option value="' + day + '"' + (day === selected ? ' selected' : '') + '>' +
        DAY_LABEL[day] + '</option>';
    });
    return html;
  }

  function statusOptions(selected, options) {
    return (options || ROSTER_STATUS_OPTIONS).map(function (item) {
      return '<option value="' + item[0] + '"' + (item[0] === selected ? ' selected' : '') + '>' +
        item[1] + '</option>';
    }).join('');
  }

  function courseOptions(selected, withAll) {
    var html = withAll ? '<option value="">全部课程</option>' : '';
    state.courses.forEach(function (course) {
      html += '<option value="' + esc(course.code) + '"' +
        (course.code === selected ? ' selected' : '') + '>' +
        esc(course.code) + ' · ' + esc(course.title) + '</option>';
    });
    return html;
  }

  function scheduleText(day, start, end) {
    var label = DAY_LABEL[day] || day || '';
    return esc(label) + ' ' + esc(start) + '–' + esc(end);
  }

  function windowPill() {
    var info = state.meta && state.meta.window;
    if (!info) return '';
    var range = (info.start && info.end)
      ? esc(info.start) + ' 至 ' + esc(info.end)
      : '未设置';
    return info.open
      ? '<span class="pill pill-open">选课进行中 · ' + range + '</span>'
      : '<span class="pill pill-closed">选课已结束 · ' + range + '</span>';
  }

  /* ------------------------------------------------------------ 登录 / 注册 */

  function setAuthMode(mode) {
    $$('.segmented .seg').forEach(function (button) {
      button.classList.toggle('is-active', button.dataset.mode === mode);
    });
    $('#login-form').hidden = mode !== 'login';
    $('#register-form').hidden = mode !== 'register';
    var loginError = $('#login-error');
    var registerError = $('#register-error');
    if (loginError) loginError.hidden = true;
    if (registerError) registerError.hidden = true;
  }

  function resetAuthForms() {
    var login = $('#login-form');
    var register = $('#register-form');
    if (login) login.reset();
    if (register) register.reset();
    var loginError = $('#login-error');
    var registerError = $('#register-error');
    if (loginError) loginError.hidden = true;
    if (registerError) registerError.hidden = true;
  }

  function showAuth() {
    resetAuthForms();
    $('#auth').hidden = false;
    $('#app').hidden = true;
  }

  function showApp() {
    $('#auth').hidden = true;
    $('#app').hidden = false;
  }

  function clearSession() {
    state.token = '';
    state.me = null;
    state.mine = [];
    dropToken();
  }

  var authBusy = false;

  async function handleLogin() {
    if (authBusy) return;
    var form = $('#login-form');
    var errorBox = $('#login-error');
    var username = form.elements.username.value.trim();
    var password = form.elements.password.value;
    errorBox.hidden = true;
    if (!username || !password) {
      errorBox.textContent = '请输入用户名和密码。';
      errorBox.hidden = false;
      return;
    }
    var button = form.querySelector('button[type="submit"]');
    authBusy = true;
    if (button) button.disabled = true;
    try {
      var data = await api('/api/login', {
        method: 'POST',
        body: { username: username, password: password }
      });
      state.token = data.token;
      saveToken(data.token);
      form.reset();
      await boot();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.hidden = false;
    } finally {
      authBusy = false;
      if (button) button.disabled = false;
    }
  }

  async function handleRegister() {
    if (authBusy) return;
    var form = $('#register-form');
    var errorBox = $('#register-error');
    var username = form.elements.username.value.trim();
    var name = form.elements.name.value.trim();
    var password = form.elements.password.value;
    errorBox.hidden = true;
    if (!username || !name || !password) {
      errorBox.textContent = '请填写用户名、姓名和密码。';
      errorBox.hidden = false;
      return;
    }
    var button = form.querySelector('button[type="submit"]');
    authBusy = true;
    if (button) button.disabled = true;
    try {
      await api('/api/register', {
        method: 'POST',
        body: { username: username, name: name, password: password }
      });
      var data = await api('/api/login', {
        method: 'POST',
        body: { username: username, password: password }
      });
      state.token = data.token;
      saveToken(data.token);
      resetAuthForms();
      toast('注册成功，已自动登录。');
      await boot();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.hidden = false;
    } finally {
      authBusy = false;
      if (button) button.disabled = false;
    }
  }

  /* ------------------------------------------------------------ 应用外壳 */

  function navItems() {
    if (!state.me) return [];
    if (state.me.role === 'admin') {
      return [
        { key: 'courses', label: '课程管理' },
        { key: 'review', label: '申请审批' },
        { key: 'stats', label: '选课统计' },
        { key: 'roster', label: '名单查询' },
        { key: 'profile', label: '个人信息' }
      ];
    }
    return [
      { key: 'courses', label: '选课' },
      { key: 'mine', label: '我的选课' },
      { key: 'profile', label: '个人信息' }
    ];
  }

  function renderNav() {
    $('#nav').innerHTML = navItems().map(function (item) {
      return '<button type="button" class="nav-item" data-view="' + item.key + '">' +
        item.label + '</button>';
    }).join('');
    markNav();
  }

  function markNav() {
    $$('#nav .nav-item').forEach(function (button) {
      button.classList.toggle('is-active', button.dataset.view === state.view);
    });
  }

  async function boot() {
    if (!state.token) {
      showAuth();
      return;
    }
    // 已有 token：先藏起登录页，避免恢复会话时闪一下登录表单。
    $('#auth').hidden = true;

    var me;
    try {
      me = await api('/api/me');
    } catch (err) {
      if (err.status === 401) {
        clearSession();
      } else {
        toast('加载失败：' + err.message, 'error');
      }
      showAuth();
      return;
    }

    var meta;
    try {
      meta = await api('/api/meta');
    } catch (err) {
      // 元数据失败不阻断登录：窗口状态未知时按“开放”显示，由服务端兜底校验。
      meta = {
        days: DAYS,
        statuses: ['pending', 'confirmed', 'drop_pending', 'rejected', 'dropped'],
        window: null
      };
    }

    state.me = me;
    state.meta = meta;
    showApp();
    $('#who').textContent = state.me.name + ' · ' +
      (state.me.role === 'admin' ? '管理员' : '学生');
    renderNav();
    var items = navItems();
    var known = items.some(function (item) { return item.key === state.view; });
    await go(known ? state.view : items[0].key);
  }

  var viewSeq = 0;

  function isStale(seq) {
    return seq !== viewSeq;
  }

  async function go(key) {
    state.view = key;
    markNav();
    var seq = ++viewSeq;
    var view = $('#view');
    view.innerHTML = '<div class="loading">加载中…</div>';
    try {
      if (key === 'courses') { await renderCourses(seq); return; }
      if (key === 'mine') { await renderMine(seq); return; }
      if (key === 'review') { await renderReview(seq); return; }
      if (key === 'stats') { await renderStats(seq); return; }
      if (key === 'roster') { await renderRoster(seq); return; }
      if (key === 'profile') { await renderProfile(seq); return; }
      view.innerHTML = '<p class="empty">页面不存在。</p>';
    } catch (err) {
      if (err.status === 401) {
        clearSession();
        showAuth();
        return;
      }
      if (isStale(seq)) return;
      view.innerHTML = '<p class="empty">' + esc(err.message) + '</p>';
    }
  }

  /* ------------------------------------------------------------ 学生：选课 */

  async function renderCourses(seq) {
    if (state.me.role === 'admin') {
      await renderAdminCourses(seq);
      return;
    }
    var results = await Promise.all([
      api('/api/courses'),
      api('/api/applications'),
      api('/api/meta')
    ]);
    if (isStale(seq)) return;
    state.courses = results[0].courses;
    state.mine = results[1].applications;
    state.meta = results[2];

    $('#view').innerHTML =
      '<div class="page-head">' +
        '<div><h2>选课</h2><p class="muted">浏览本学期课程，提交申请后由教务管理员审核。</p></div>' +
        windowPill() +
      '</div>' +
      '<div class="card toolbar">' +
        '<input id="catalog-q" class="input" type="search" placeholder="搜索课程代码、名称或地点" value="' + esc(state.catalog.q) + '">' +
        '<select id="catalog-day" class="input">' + dayOptions(state.catalog.day, true) + '</select>' +
        '<label class="check"><input id="catalog-vacant" type="checkbox"' +
          (state.catalog.onlyVacant ? ' checked' : '') + '> 只看有余量</label>' +
        '<span id="catalog-count" class="muted small"></span>' +
      '</div>' +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>代码</th><th>课程</th><th>上课时间</th>' +
          '<th class="num">学分</th><th class="num">已选 / 容量</th><th class="right">操作</th>' +
        '</tr></thead>' +
        '<tbody id="catalog-body"></tbody>' +
      '</table></div></div>';

    paintCatalogRows();
  }

  function activeApplicationMap() {
    var map = {};
    state.mine.forEach(function (application) {
      if (application.status === 'pending' ||
          application.status === 'confirmed' ||
          application.status === 'drop_pending') {
        map[application.code] = application;
      }
    });
    return map;
  }

  function filteredCourses() {
    var filter = state.catalog;
    var keyword = filter.q.trim().toLowerCase();
    return state.courses.filter(function (course) {
      if (filter.day && course.day_of_week !== filter.day) return false;
      if (filter.onlyVacant && course.vacant <= 0) return false;
      if (keyword) {
        var haystack = (course.code + ' ' + course.title + ' ' + course.location).toLowerCase();
        if (haystack.indexOf(keyword) === -1) return false;
      }
      return true;
    });
  }

  function paintCatalogRows() {
    var body = $('#catalog-body');
    if (!body) return;
    var list = filteredCourses();
    var active = activeApplicationMap();
    var windowOpen = !state.meta || !state.meta.window || state.meta.window.open;
    var rows = list.map(function (course) {
      var application = active[course.code];
      var action;
      if (application) {
        var status = STATUS[application.status] || { label: esc(application.status), cls: '' };
        action = '<span class="badge ' + status.cls + '">' + status.label + '</span>';
      } else if (course.vacant <= 0) {
        action = '<button class="btn btn-sm" type="button" disabled>已满</button>';
      } else if (!windowOpen) {
        action = '<button class="btn btn-sm" type="button" disabled title="当前不在选课时间窗口内">已关闭</button>';
      } else {
        action = '<button class="btn btn-primary btn-sm" type="button" data-action="apply" data-code="' +
          esc(course.code) + '">申请</button>';
      }
      return '<tr>' +
        '<td class="mono">' + esc(course.code) + '</td>' +
        '<td><div class="course-title">' + esc(course.title) + '</div>' +
          '<div class="muted small">' + esc(course.location) + '</div></td>' +
        '<td class="nowrap">' + scheduleText(course.day_of_week, course.start_time, course.end_time) + '</td>' +
        '<td class="num">' + esc(course.credits) + '</td>' +
        '<td class="num' + (course.vacant <= 0 ? ' text-full' : '') + '">' +
          esc(course.confirmed_count) + ' / ' + esc(course.capacity) + '</td>' +
        '<td class="right">' + action + '</td>' +
      '</tr>';
    });
    body.innerHTML = rows.length ? rows.join('') : emptyRow(6, '没有符合条件的课程。');
    var count = $('#catalog-count');
    if (count) count.textContent = '共 ' + list.length + ' 门课程';
  }

  /* ------------------------------------------------------------ 学生：我的选课 */

  async function renderMine(seq) {
    var results = await Promise.all([api('/api/applications'), api('/api/meta')]);
    if (isStale(seq)) return;
    state.mine = results[0].applications;
    state.meta = results[1];
    var windowOpen = !state.meta || !state.meta.window || state.meta.window.open;
    var countOf = function (status) {
      return state.mine.filter(function (item) { return item.status === status; }).length;
    };
    var rows = state.mine.map(function (application) {
      var status = STATUS[application.status] || { label: esc(application.status), cls: '' };
      var operation;
      if (application.status === 'drop_pending') {
        operation = '<span class="muted small">等待审核</span>';
      } else if (application.status !== 'confirmed') {
        operation = '<span class="muted">—</span>';
      } else if (windowOpen) {
        operation = '<button class="btn btn-danger-ghost btn-sm" type="button" data-action="drop" data-code="' +
          esc(application.code) + '">申请退课</button>';
      } else {
        operation = '<button class="btn btn-sm" type="button" disabled title="当前不在选课时间窗口内">已关闭</button>';
      }
      var statusCell = '<span class="badge ' + status.cls + '">' + status.label + '</span>';
      if (application.status === 'drop_pending' && application.drop_requested_at) {
        statusCell += '<div class="muted small">' + esc(application.drop_requested_at) + '</div>';
      }
      return '<tr>' +
        '<td class="mono">A' + esc(application.application_id) + '</td>' +
        '<td><div class="course-title">' + esc(application.code) + ' · ' + esc(application.title) + '</div>' +
          '<div class="muted small">' + esc(application.location) + '</div></td>' +
        '<td class="nowrap">' + scheduleText(application.day_of_week, application.start_time, application.end_time) + '</td>' +
        '<td class="num">' + esc(application.credits) + '</td>' +
        '<td>' + statusCell + '</td>' +
        '<td class="muted small nowrap">' + esc(application.created_at || '—') + '</td>' +
        '<td class="right">' + operation + '</td>' +
      '</tr>';
    });

    $('#view').innerHTML =
      '<div class="page-head"><div><h2>我的选课</h2>' +
        '<p class="muted">查看申请进度；退课需要提交申请，等教务管理员同意后才会生效。</p></div>' +
        windowPill() + '</div>' +
      '<div class="stat-grid">' +
        statCard('待审核', countOf('pending')) +
        statCard('已确认', countOf('confirmed')) +
        statCard('退课待审核', countOf('drop_pending')) +
        statCard('历史记录', countOf('rejected') + countOf('dropped')) +
      '</div>' +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>申请号</th><th>课程</th><th>上课时间</th><th class="num">学分</th>' +
          '<th>状态</th><th>申请时间</th><th class="right">操作</th>' +
        '</tr></thead>' +
        '<tbody>' + (rows.length ? rows.join('') : emptyRow(7, '你还没有提交任何选课申请。')) + '</tbody>' +
      '</table></div></div>';
  }

  /* ------------------------------------------------------------ 管理员：课程管理 */

  function courseFormHtml(code) {
    var course = null;
    if (code) {
      state.courses.forEach(function (item) {
        if (item.code === code) course = item;
      });
    }
    var value = function (key, fallback) {
      if (course && course[key] !== null && course[key] !== undefined) return esc(course[key]);
      return esc(fallback);
    };
    return '<form id="course-form" class="card form-grid">' +
      '<h3>' + (course ? '编辑课程 ' + esc(course.code) : '新增课程') + '</h3>' +
      '<label class="field"><span>课程代码</span>' +
        '<input name="code" value="' + value('code', '') + '"' + (course ? ' readonly' : '') +
        ' placeholder="例如 C211"></label>' +
      '<label class="field"><span>课程名称</span>' +
        '<input name="title" value="' + value('title', '') + '" placeholder="例如 Database Systems"></label>' +
      '<label class="field"><span>星期</span>' +
        '<select name="day_of_week">' + dayOptions(course ? course.day_of_week : 'Mon', false) + '</select></label>' +
      '<label class="field"><span>开始时间</span>' +
        '<input name="start_time" type="time" value="' + value('start_time', '09:00') + '"></label>' +
      '<label class="field"><span>结束时间</span>' +
        '<input name="end_time" type="time" value="' + value('end_time', '10:30') + '"></label>' +
      '<label class="field"><span>上课地点</span>' +
        '<input name="location" value="' + value('location', '') + '" placeholder="例如 Teaching Building 211"></label>' +
      '<label class="field"><span>学分</span>' +
        '<input name="credits" type="number" min="1" step="1" value="' + value('credits', 3) + '"></label>' +
      '<label class="field"><span>容量</span>' +
        '<input name="capacity" type="number" min="1" step="1" value="' + value('capacity', 30) + '"></label>' +
      '<div class="form-actions">' +
        '<button class="btn btn-primary" type="submit">' + (course ? '保存修改' : '创建课程') + '</button>' +
        '<button class="btn btn-ghost" type="button" data-action="cancel-course">取消</button>' +
      '</div>' +
    '</form>';
  }

  async function renderAdminCourses(seq) {
    var data = await api('/api/courses');
    if (isStale(seq)) return;
    state.courses = data.courses;
    // 表单指向的课程可能刚被删除：回到关闭状态，避免把新课程 PUT 到旧代码上。
    var formCourseExists = !state.courseForm.code || state.courses.some(function (course) {
      return course.code === state.courseForm.code;
    });
    if (!formCourseExists) {
      state.courseForm = { open: false, code: null };
    }

    var rows = state.courses.map(function (course) {
      return '<tr>' +
        '<td class="mono">' + esc(course.code) + '</td>' +
        '<td><div class="course-title">' + esc(course.title) + '</div>' +
          '<div class="muted small">' + esc(course.location) + '</div></td>' +
        '<td class="nowrap">' + scheduleText(course.day_of_week, course.start_time, course.end_time) + '</td>' +
        '<td class="num">' + esc(course.credits) + '</td>' +
        '<td class="num' + (course.vacant <= 0 ? ' text-full' : '') + '">' +
          esc(course.confirmed_count) + ' / ' + esc(course.capacity) + '</td>' +
        '<td class="right nowrap">' +
          '<button class="btn btn-sm" type="button" data-action="edit-course" data-code="' +
            esc(course.code) + '">编辑</button> ' +
          '<button class="btn btn-danger-ghost btn-sm" type="button" data-action="delete-course" data-code="' +
            esc(course.code) + '">删除</button>' +
        '</td>' +
      '</tr>';
    });

    $('#view').innerHTML =
      '<div class="page-head">' +
        '<div><h2>课程管理</h2><p class="muted">维护课程目录：新增、修改或删除课程。</p></div>' +
        '<button class="btn btn-primary" type="button" data-action="new-course">新增课程</button>' +
      '</div>' +
      (state.courseForm.open ? courseFormHtml(state.courseForm.code) : '') +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>代码</th><th>课程</th><th>上课时间</th>' +
          '<th class="num">学分</th><th class="num">已选 / 容量</th><th class="right">操作</th>' +
        '</tr></thead>' +
        '<tbody>' + (rows.length ? rows.join('') : emptyRow(6, '还没有课程，点击右上角“新增课程”。')) + '</tbody>' +
      '</table></div></div>';
  }

  /* ------------------------------------------------------------ 管理员：审批 */

  async function renderReview(seq) {
    var params = new URLSearchParams();
    params.set('status', state.review.status);
    if (state.review.course) params.set('course', state.review.course);

    var results = await Promise.all([
      api('/api/admin/applications?' + params.toString()),
      api('/api/courses')
    ]);
    if (isStale(seq)) return;
    state.courses = results[1].courses;
    var courseKnown = !state.review.course || state.courses.some(function (course) {
      return course.code === state.review.course;
    });
    if (!courseKnown) {
      state.review.course = '';
      await renderReview(seq);
      return;
    }
    var list = results[0].applications;

    var rows = list.map(function (application) {
      var status = STATUS[application.status] || { label: esc(application.status), cls: '' };
      var operation;
      if (application.status === 'pending') {
        operation = '<button class="btn btn-primary btn-sm" type="button" data-action="approve" data-id="' +
            esc(application.application_id) + '">通过</button> ' +
          '<button class="btn btn-danger-ghost btn-sm" type="button" data-action="reject" data-id="' +
            esc(application.application_id) + '">拒绝</button>';
      } else if (application.status === 'drop_pending') {
        operation = '<button class="btn btn-primary btn-sm" type="button" data-action="approve" data-id="' +
            esc(application.application_id) + '">同意退课</button> ' +
          '<button class="btn btn-danger-ghost btn-sm" type="button" data-action="reject" data-id="' +
            esc(application.application_id) + '">驳回</button>';
      } else {
        operation = '<span class="muted">—</span>';
      }
      var statusCell = '<span class="badge ' + status.cls + '">' + status.label + '</span>';
      if (application.status === 'drop_pending' && application.drop_requested_at) {
        statusCell += '<div class="muted small">' + esc(application.drop_requested_at) + '</div>';
      }
      return '<tr>' +
        '<td class="mono">A' + esc(application.application_id) + '</td>' +
        '<td><div>' + esc(application.student_name) + '</div>' +
          '<div class="muted small mono">' + esc(application.username) + '</div></td>' +
        '<td><div class="course-title">' + esc(application.course_code) + ' · ' + esc(application.title) + '</div></td>' +
        '<td class="nowrap">' + scheduleText(application.day_of_week, application.start_time, application.end_time) + '</td>' +
        '<td>' + statusCell + '</td>' +
        '<td class="muted small nowrap">' + esc(application.created_at || '—') + '</td>' +
        '<td class="right nowrap">' + operation + '</td>' +
      '</tr>';
    });

    $('#view').innerHTML =
      '<div class="page-head"><div><h2>申请审批</h2>' +
        '<p class="muted">处理选课申请和退课申请；通过选课时会再次校验容量与时间冲突。</p></div></div>' +
      '<div class="card toolbar">' +
        '<select id="review-status" class="input">' +
          statusOptions(state.review.status, REVIEW_STATUS_OPTIONS) + '</select>' +
        '<select id="review-course" class="input">' + courseOptions(state.review.course, true) + '</select>' +
        '<span class="muted small">共 ' + list.length + ' 条申请</span>' +
      '</div>' +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>申请号</th><th>学生</th><th>课程</th><th>上课时间</th>' +
          '<th>状态</th><th>提交时间</th><th class="right">操作</th>' +
        '</tr></thead>' +
        '<tbody>' + (rows.length ? rows.join('') : emptyRow(7, '当前筛选条件下没有申请。')) + '</tbody>' +
      '</table></div></div>';
  }

  /* ------------------------------------------------------------ 管理员：统计 */

  async function renderStats(seq) {
    var data = await api('/api/admin/statistics');
    if (isStale(seq)) return;
    var list = data.statistics || [];
    var totalCapacity = 0;
    var totalConfirmed = 0;
    var totalPending = 0;
    list.forEach(function (course) {
      totalCapacity += course.capacity;
      totalConfirmed += course.confirmed_count;
      totalPending += course.pending_count;
    });

    var rows = list.map(function (course) {
      var percent = course.capacity
        ? Math.round((course.confirmed_count / course.capacity) * 100)
        : 0;
      var full = course.vacant <= 0;
      return '<tr>' +
        '<td class="mono">' + esc(course.code) + '</td>' +
        '<td><div class="course-title">' + esc(course.title) + '</div>' +
          '<div class="muted small">' + scheduleText(course.day_of_week, course.start_time, course.end_time) + '</div></td>' +
        '<td class="num">' + esc(course.capacity) + '</td>' +
        '<td class="num">' + esc(course.confirmed_count) + '</td>' +
        '<td class="num' + (full ? ' text-full' : '') + '">' + esc(course.vacant) + '</td>' +
        '<td class="num">' + esc(course.pending_count) + '</td>' +
        '<td style="width:140px"><div class="bar"><span class="' + (full ? 'is-full' : '') +
          '" style="width:' + percent + '%"></span></div></td>' +
      '</tr>';
    });

    var windowStart = state.meta && state.meta.window ? (state.meta.window.start || '') : '';
    var windowEnd = state.meta && state.meta.window ? (state.meta.window.end || '') : '';

    $('#view').innerHTML =
      '<div class="page-head"><div><h2>选课统计</h2>' +
        '<p class="muted">每门课的容量、已确认人数、剩余座位和待审核申请数。</p></div></div>' +
      '<div class="stat-grid">' +
        statCard('开设课程', list.length) +
        statCard('总容量', totalCapacity) +
        statCard('已确认', totalConfirmed) +
        statCard('剩余座位', totalCapacity - totalConfirmed) +
        statCard('待审核', totalPending) +
      '</div>' +
      '<form id="window-form" class="card toolbar">' +
        '<span class="muted small">选课窗口</span>' +
        '<input id="window-start" name="start" type="date" class="input" value="' + esc(windowStart) + '">' +
        '<span class="muted small">至</span>' +
        '<input id="window-end" name="end" type="date" class="input" value="' + esc(windowEnd) + '">' +
        '<button class="btn btn-sm" type="submit">保存</button>' +
        windowPill() +
      '</form>' +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>代码</th><th>课程</th><th class="num">容量</th><th class="num">已确认</th>' +
          '<th class="num">空位</th><th class="num">待审核</th><th>占用率</th>' +
        '</tr></thead>' +
        '<tbody>' + (rows.length ? rows.join('') : emptyRow(7, '还没有课程数据。')) + '</tbody>' +
      '</table></div></div>';
  }

  /* ------------------------------------------------------------ 管理员：名单 */

  async function renderRoster(seq) {
    var courses = await api('/api/courses');
    if (isStale(seq)) return;
    state.courses = courses.courses;
    var rosterKnown = !state.roster.course || state.courses.some(function (course) {
      return course.code === state.roster.course;
    });
    if (!rosterKnown) {
      state.roster.course = state.courses.length ? state.courses[0].code : '';
    }
    if (!state.roster.course && state.courses.length) {
      state.roster.course = state.courses[0].code;
    }

    var list = [];
    var note = '';
    if (state.roster.course) {
      var params = new URLSearchParams();
      params.set('course', state.roster.course);
      params.set('status', state.roster.status);
      try {
        var data = await api('/api/admin/registrations?' + params.toString());
        if (isStale(seq)) return;
        list = data.applications;
      } catch (err) {
        if (err.status === 401) throw err;
        if (isStale(seq)) return;
        note = err.message;
      }
    } else {
      note = '还没有课程可选。';
    }

    var rows = list.map(function (item) {
      var status = STATUS[item.status] || { label: esc(item.status), cls: '' };
      return '<tr>' +
        '<td class="mono">A' + esc(item.application_id) + '</td>' +
        '<td><div>' + esc(item.student_name) + '</div>' +
          '<div class="muted small mono">' + esc(item.username) + '</div></td>' +
        '<td class="muted small">' + esc(item.tel || '—') + '</td>' +
        '<td><span class="badge ' + status.cls + '">' + status.label + '</span></td>' +
        '<td class="muted small nowrap">' + esc(item.created_at || '—') + '</td>' +
        '<td class="muted small nowrap">' + esc(item.drop_requested_at || '—') + '</td>' +
        '<td class="muted small nowrap">' + esc(item.decided_at || '—') + '</td>' +
      '</tr>';
    });

    $('#view').innerHTML =
      '<div class="page-head"><div><h2>名单查询</h2>' +
        '<p class="muted">按课程查看选课名单，可按申请状态筛选。</p></div></div>' +
      '<div class="card toolbar">' +
        '<select id="roster-course" class="input">' +
          (state.courses.length ? courseOptions(state.roster.course, false)
                                : '<option value="">暂无课程</option>') +
        '</select>' +
        '<select id="roster-status" class="input">' + statusOptions(state.roster.status) + '</select>' +
        '<span class="muted small">共 ' + list.length + ' 条记录</span>' +
      '</div>' +
      '<div class="card table-card"><div class="table-wrap"><table class="table">' +
        '<thead><tr>' +
          '<th>申请号</th><th>学生</th><th>联系电话</th><th>状态</th>' +
          '<th>提交时间</th><th>退课申请</th><th>处理时间</th>' +
        '</tr></thead>' +
        '<tbody>' + (rows.length ? rows.join('') : emptyRow(7, note || '该课程没有符合条件的记录。')) + '</tbody>' +
      '</table></div></div>';
  }

  /* ------------------------------------------------------------ 个人信息 */

  async function renderProfile(seq) {
    var me = await api('/api/me');
    if (isStale(seq)) return;
    state.me = me;
    $('#view').innerHTML =
      '<div class="page-head"><div><h2>个人信息</h2>' +
        '<p class="muted">查看账号信息，更新联系方式。</p></div></div>' +
      '<div class="grid-2">' +
        '<div class="card"><h3>账号</h3><dl class="kv">' +
          '<div><dt>用户名</dt><dd class="mono">' + esc(me.username) + '</dd></div>' +
          '<div><dt>姓名</dt><dd>' + esc(me.name) + '</dd></div>' +
          '<div><dt>身份</dt><dd>' + (me.role === 'admin' ? '管理员' : '学生') + '</dd></div>' +
        '</dl></div>' +
        '<form id="profile-form" class="card form">' +
          '<h3>联系方式</h3>' +
          '<label class="field"><span>联系电话</span>' +
            '<input name="tel" value="' + esc(me.tel || '') + '" placeholder="例如 13800000000"></label>' +
          '<div class="form-actions"><button class="btn btn-primary" type="submit">保存</button></div>' +
          '<p class="hint">联系方式仅用于学院通知，不会对学生公开。</p>' +
        '</form>' +
      '</div>';
  }

  /* ------------------------------------------------------------ 表单提交 */

  async function submitCourseForm(form) {
    var data = new FormData(form);
    var body = {
      code: String(data.get('code') || '').trim(),
      title: String(data.get('title') || '').trim(),
      day_of_week: String(data.get('day_of_week') || ''),
      start_time: String(data.get('start_time') || ''),
      end_time: String(data.get('end_time') || ''),
      location: String(data.get('location') || '').trim(),
      credits: Number(data.get('credits')),
      capacity: Number(data.get('capacity'))
    };
    var editing = state.courseForm.open && state.courseForm.code === body.code
      ? state.courseForm.code
      : null;
    try {
      if (editing) {
        await api('/api/admin/courses/' + encodeURIComponent(editing), {
          method: 'PUT',
          body: body
        });
      } else {
        await api('/api/admin/courses', { method: 'POST', body: body });
      }
      state.courseForm = { open: false, code: null };
      toast(editing ? '课程已更新。' : '课程已创建。');
      await go('courses');
    } catch (err) {
      if (err.status === 401) {
        clearSession();
        showAuth();
        return;
      }
      toast(err.message, 'error');
    }
  }

  async function submitProfileForm(form) {
    var data = new FormData(form);
    var tel = String(data.get('tel') || '').trim();
    if (!tel) {
      toast('请填写联系电话。', 'error');
      return;
    }
    try {
      var result = await api('/api/profile', { method: 'PUT', body: { tel: tel } });
      toast(result.message);
    } catch (err) {
      if (err.status === 401) {
        clearSession();
        showAuth();
        return;
      }
      toast(err.message, 'error');
    }
  }

  async function submitWindowForm(form) {
    var data = new FormData(form);
    var start = String(data.get('start') || '');
    var end = String(data.get('end') || '');
    if (!start || !end) {
      toast('请选择开始和结束日期。', 'error');
      return;
    }
    try {
      var result = await api('/api/admin/window', {
        method: 'PUT',
        body: { start: start, end: end }
      });
      if (state.meta) state.meta.window = result.window;
      toast(result.message);
      await go('stats');
    } catch (err) {
      if (err.status === 401) {
        clearSession();
        showAuth();
        return;
      }
      toast(err.message, 'error');
    }
  }

  /* ------------------------------------------------------------ 操作分发 */

  async function runAction(action, button) {
    var code = button.dataset.code || '';
    var id = button.dataset.id || '';
    button.disabled = true;
    try {
      if (action === 'apply') {
        var applied = await api('/api/applications', { method: 'POST', body: { course: code } });
        toast(applied.message);
        await go('courses');
        return;
      }
      if (action === 'drop') {
        var dropOk = await confirmDialog({
          title: '申请退课',
          message: '确定要退选 ' + code + ' 吗？提交后需要教务管理员同意，课程才会真正退掉。',
          confirmText: '提交退课申请',
          danger: true
        });
        if (!dropOk) {
          button.disabled = false;
          return;
        }
        var dropped = await api('/api/drop', { method: 'POST', body: { course: code } });
        toast(dropped.message);
        await go('mine');
        return;
      }
      if (action === 'approve' || action === 'reject') {
        var decided = await api('/api/admin/applications/' + id + '/' + action, { method: 'POST' });
        toast(decided.message);
        await go('review');
        return;
      }
      if (action === 'new-course') {
        state.courseForm = { open: true, code: null };
        await go('courses');
        return;
      }
      if (action === 'edit-course') {
        state.courseForm = { open: true, code: code };
        await go('courses');
        return;
      }
      if (action === 'cancel-course') {
        state.courseForm = { open: false, code: null };
        await go('courses');
        return;
      }
      if (action === 'delete-course') {
        var deleteOk = await confirmDialog({
          title: '删除课程',
          message: '确定删除课程 ' + code + ' 吗？已有申请记录的课程不能删除。',
          confirmText: '删除课程',
          danger: true
        });
        if (!deleteOk) {
          button.disabled = false;
          return;
        }
        var removed = await api('/api/admin/courses/' + encodeURIComponent(code), { method: 'DELETE' });
        if (state.courseForm.code === code) {
          state.courseForm = { open: false, code: null };
        }
        toast(removed.message);
        await go('courses');
        return;
      }
      button.disabled = false;
    } catch (err) {
      if (err.status === 401) {
        clearSession();
        showAuth();
        return;
      }
      toast(err.message, 'error');
      button.disabled = false;
    }
  }

  /* ------------------------------------------------------------ 事件绑定 */

  var segmented = $('.segmented');
  if (segmented) {
    segmented.addEventListener('click', function (event) {
      var button = event.target.closest('.seg');
      if (button) setAuthMode(button.dataset.mode);
    });
  }

  $('#login-form').addEventListener('submit', function (event) {
    event.preventDefault();
    handleLogin();
  });

  $('#register-form').addEventListener('submit', function (event) {
    event.preventDefault();
    handleRegister();
  });

  $('#nav').addEventListener('click', function (event) {
    var button = event.target.closest('[data-view]');
    if (button) go(button.dataset.view);
  });

  $('#logout').addEventListener('click', async function () {
    try {
      await api('/api/logout', { method: 'POST' });
    } catch (err) {
      /* 会话可能已经失效，直接清理本地状态 */
    }
    clearSession();
    showAuth();
    toast('已退出登录。');
  });

  $('#modal').addEventListener('click', function (event) {
    if (event.target.closest('[data-modal-close]')) closeDialog(false);
  });

  $('#modal-cancel').addEventListener('click', function () {
    closeDialog(false);
  });

  $('#modal-confirm').addEventListener('click', function () {
    closeDialog(true);
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeDialog(false);
  });

  $('#view').addEventListener('click', function (event) {
    var button = event.target.closest('[data-action]');
    if (!button || button.disabled) return;
    event.preventDefault();
    runAction(button.dataset.action, button);
  });

  $('#view').addEventListener('input', function (event) {
    if (event.target.id === 'catalog-q') {
      state.catalog.q = event.target.value;
      paintCatalogRows();
    }
  });

  $('#view').addEventListener('change', function (event) {
    var target = event.target;
    if (target.id === 'catalog-day') {
      state.catalog.day = target.value;
      paintCatalogRows();
      return;
    }
    if (target.id === 'catalog-vacant') {
      state.catalog.onlyVacant = target.checked;
      paintCatalogRows();
      return;
    }
    if (target.id === 'review-status') {
      state.review.status = target.value;
      go('review');
      return;
    }
    if (target.id === 'review-course') {
      state.review.course = target.value;
      go('review');
      return;
    }
    if (target.id === 'roster-course') {
      state.roster.course = target.value;
      go('roster');
      return;
    }
    if (target.id === 'roster-status') {
      state.roster.status = target.value;
      go('roster');
      return;
    }
  });

  $('#view').addEventListener('submit', function (event) {
    var form = event.target;
    if (form.id === 'course-form') {
      event.preventDefault();
      submitCourseForm(form);
      return;
    }
    if (form.id === 'profile-form') {
      event.preventDefault();
      submitProfileForm(form);
      return;
    }
    if (form.id === 'window-form') {
      event.preventDefault();
      submitWindowForm(form);
      return;
    }
  });

  setAuthMode('login');
  boot();
})();
