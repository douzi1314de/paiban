import sqlite3
import json
from datetime import timedelta, date
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from scheduler import generate_schedule

app = Flask(__name__)
import os
app.secret_key = os.environ.get('SECRET_KEY', 'schedule-app-change-me-in-prod')

# 让模板可以用 timedelta 和 json.loads
app.jinja_env.globals['timedelta'] = timedelta
app.jinja_env.filters['fromjson'] = json.loads

ROLES = ['策划', '采访', '数据', '制作', '开会']
DAYS_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
SHIFT_CN = {'morning': '早班', 'afternoon': '晚班', 'fullday': '全天'}


# ── 数据库 ─────────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect('schedule.db')
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS employees (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                name    TEXT    NOT NULL UNIQUE,
                roles   TEXT    NOT NULL DEFAULT '[]',
                active  INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS shift_requests (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                week_start      TEXT    NOT NULL,
                employee_id     INTEGER NOT NULL,
                days_off        TEXT    NOT NULL DEFAULT '[]',
                preferred_role  TEXT,
                notes           TEXT,
                submitted_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(week_start, employee_id)
            );
            CREATE TABLE IF NOT EXISTS schedule_entries (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                week_start  TEXT    NOT NULL,
                day         INTEGER NOT NULL,
                shift_type  TEXT    NOT NULL,
                employee_id INTEGER NOT NULL,
                role        TEXT    NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_config (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        ''')
        for k, v in [('people_per_morning','2'), ('people_per_afternoon','2'),
                     ('people_per_weekend','1'), ('min_planning_per_day','1')]:
            db.execute('INSERT OR IGNORE INTO app_config VALUES (?,?)', (k, v))
        db.commit()


# ── 工具 ───────────────────────────────────────────────────────────────────────

def next_monday():
    today = date.today()
    gap = (7 - today.weekday()) % 7 or 7
    return today + timedelta(days=gap)

def this_monday():
    today = date.today()
    return today - timedelta(days=today.weekday())

def week_label(mon: date):
    end = mon + timedelta(days=6)
    return f"{mon.month}月{mon.day}日 – {end.month}月{end.day}日"

def build_grid(entries):
    grid = {d: {'morning': [], 'afternoon': [], 'fullday': []} for d in range(7)}
    for e in entries:
        grid[e['day']][e['shift_type']].append(dict(e))
    return grid


# ── 主页 ───────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    cur = this_monday()
    nxt = next_monday()
    with get_db() as db:
        def get_grid(mon):
            rows = db.execute(
                'SELECT se.day, se.shift_type, se.role, e.name '
                'FROM schedule_entries se JOIN employees e ON se.employee_id=e.id '
                'WHERE se.week_start=? ORDER BY se.day, se.shift_type', (mon.isoformat(),)
            ).fetchall()
            return build_grid(rows)

        employees   = db.execute('SELECT * FROM employees WHERE active=1 ORDER BY name').fetchall()
        cur_grid    = get_grid(cur)
        nxt_grid    = get_grid(nxt)
        nxt_reqs    = db.execute(
            'SELECT sr.*, e.name FROM shift_requests sr '
            'JOIN employees e ON sr.employee_id=e.id WHERE sr.week_start=?',
            (nxt.isoformat(),)
        ).fetchall()

    return render_template('index.html',
        cur=cur, nxt=nxt,
        cur_label=week_label(cur), nxt_label=week_label(nxt),
        cur_grid=cur_grid, nxt_grid=nxt_grid,
        employees=employees, nxt_reqs=nxt_reqs,
        roles=ROLES, days_cn=DAYS_CN, shift_cn=SHIFT_CN,
        total_emp=len(employees),
    )


# ── 历史排班 ──────────────────────────────────────────────────────────────────

@app.route('/history')
def history():
    with get_db() as db:
        weeks = db.execute(
            'SELECT week_start, COUNT(*) as cnt '
            'FROM schedule_entries GROUP BY week_start ORDER BY week_start DESC'
        ).fetchall()
    history_list = []
    for w in weeks:
        mon = date.fromisoformat(w['week_start'])
        history_list.append({
            'week_start': w['week_start'],
            'label': week_label(mon),
            'cnt': w['cnt'],
            'is_current': mon == this_monday(),
        })
    return render_template('history.html', history=history_list)


@app.route('/schedule/<week_start>')
def schedule_view(week_start):
    try:
        mon = date.fromisoformat(week_start)
    except ValueError:
        return redirect(url_for('history'))
    with get_db() as db:
        rows = db.execute(
            'SELECT se.day, se.shift_type, se.role, e.name '
            'FROM schedule_entries se JOIN employees e ON se.employee_id=e.id '
            'WHERE se.week_start=? ORDER BY se.day, se.shift_type', (week_start,)
        ).fetchall()
    return render_template('schedule_detail.html',
        mon=mon, label=week_label(mon),
        grid=build_grid(rows),
        days_cn=DAYS_CN, shift_cn=SHIFT_CN,
        dates=[mon + timedelta(days=i) for i in range(7)],
        has_data=len(rows) > 0,
    )


# ── 提交申请 ──────────────────────────────────────────────────────────────────

@app.route('/submit', methods=['POST'])
def submit():
    eid   = request.form.get('employee_id')
    week  = request.form.get('week_start', next_monday().isoformat())
    doff  = json.dumps([int(d) for d in request.form.getlist('days_off')])
    role  = request.form.get('preferred_role', '')
    notes = request.form.get('notes', '')
    if not eid:
        flash('请先选择你的名字', 'danger')
        return redirect(url_for('index'))
    with get_db() as db:
        db.execute('''
            INSERT INTO shift_requests (week_start,employee_id,days_off,preferred_role,notes)
            VALUES (?,?,?,?,?)
            ON CONFLICT(week_start,employee_id) DO UPDATE SET
                days_off=excluded.days_off, preferred_role=excluded.preferred_role,
                notes=excluded.notes, submitted_at=CURRENT_TIMESTAMP
        ''', (week, eid, doff, role, notes))
        db.commit()
    flash('申请已提交！', 'success')
    return redirect(url_for('index'))


# ── 管理页 ────────────────────────────────────────────────────────────────────

@app.route('/admin')
def admin():
    nxt = next_monday()
    with get_db() as db:
        employees = db.execute('SELECT * FROM employees ORDER BY active DESC, name').fetchall()
        config    = {r['key']: r['value'] for r in db.execute('SELECT * FROM app_config')}
        # 下周申请列表
        reqs = db.execute(
            'SELECT sr.*, e.name FROM shift_requests sr '
            'JOIN employees e ON sr.employee_id=e.id WHERE sr.week_start=? ORDER BY e.name',
            (nxt.isoformat(),)
        ).fetchall()
        parsed_reqs = []
        for r in reqs:
            d = dict(r)
            d['days_off_names'] = [DAYS_CN[i] for i in json.loads(d['days_off'])]
            parsed_reqs.append(d)

    emps_with_roles = []
    for e in employees:
        d = dict(e)
        d['roles_list'] = json.loads(d['roles'])
        emps_with_roles.append(d)

    return render_template('admin.html',
        employees=emps_with_roles, config=config,
        roles=ROLES, nxt=nxt, nxt_label=week_label(nxt),
        reqs=parsed_reqs,
    )


@app.route('/admin/employee/add', methods=['POST'])
def add_employee():
    name  = request.form.get('name', '').strip()
    roles = json.dumps(request.form.getlist('roles'))
    if not name:
        flash('请填写姓名', 'danger')
        return redirect(url_for('admin'))
    with get_db() as db:
        try:
            db.execute('INSERT INTO employees (name,roles) VALUES (?,?)', (name, roles))
            db.commit()
            flash(f'已添加：{name}', 'success')
        except sqlite3.IntegrityError:
            flash(f'「{name}」已存在', 'danger')
    return redirect(url_for('admin'))


@app.route('/admin/employee/<int:eid>/update', methods=['POST'])
def update_employee(eid):
    name   = request.form.get('name', '').strip()
    roles  = json.dumps(request.form.getlist('roles'))
    active = 1 if request.form.get('active') else 0
    with get_db() as db:
        db.execute('UPDATE employees SET name=?,roles=?,active=? WHERE id=?',
                   (name, roles, active, eid))
        db.commit()
    flash('已更新', 'success')
    return redirect(url_for('admin'))


@app.route('/admin/config/update', methods=['POST'])
def update_config():
    with get_db() as db:
        for k in ['people_per_morning','people_per_afternoon','people_per_weekend','min_planning_per_day']:
            v = request.form.get(k, '')
            if v.isdigit():
                db.execute('UPDATE app_config SET value=? WHERE key=?', (v, k))
        db.commit()
    flash('配置已保存', 'success')
    return redirect(url_for('admin'))


@app.route('/admin/generate', methods=['POST'])
def gen_schedule():
    week_start = request.form.get('week_start', next_monday().isoformat())
    try:
        wdate = date.fromisoformat(week_start)
    except ValueError:
        flash('日期格式错误', 'danger')
        return redirect(url_for('admin'))

    with get_db() as db:
        emps = [dict(r) for r in db.execute('SELECT * FROM employees WHERE active=1')]
        for e in emps:
            e['roles'] = json.loads(e['roles'])
        reqs = {}
        for r in db.execute('SELECT * FROM shift_requests WHERE week_start=?', (week_start,)):
            reqs[r['employee_id']] = {
                'days_off': json.loads(r['days_off']),
                'preferred_role': r['preferred_role'],
            }
        config = {r['key']: int(r['value']) for r in db.execute('SELECT * FROM app_config')}

    entries = generate_schedule(wdate, emps, reqs, config)

    with get_db() as db:
        db.execute('DELETE FROM schedule_entries WHERE week_start=?', (week_start,))
        for e in entries:
            db.execute(
                'INSERT INTO schedule_entries (week_start,day,shift_type,employee_id,role) VALUES (?,?,?,?,?)',
                (week_start, e['day'], e['shift_type'], e['employee_id'], e['role'])
            )
        db.commit()

    flash(f'排班已生成！共 {len(entries)} 条', 'success')
    return redirect(url_for('admin'))


init_db()  # 启动时自动建表

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    print(f'\n✅ 排班系统已启动 → http://localhost:{port}\n')
    app.run(debug=False, host='0.0.0.0', port=port)
