import sqlite3
import json
import os
from datetime import timedelta, date, datetime, time as dtime
from flask import Flask, render_template, request, redirect, url_for, flash
from scheduler import generate_schedule, DAYS_CN

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'paiban-secret-change-me')
app.jinja_env.globals['timedelta'] = timedelta

DEADLINE_WEEKDAY = 4   # 周五（0=周一）
DEADLINE_HOUR    = 12  # 12:00


# ── 数据库 ────────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(os.environ.get('DB_PATH', 'schedule.db'))
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS employees (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                name   TEXT    NOT NULL UNIQUE,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS shift_requests (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                week_start   TEXT    NOT NULL,
                employee_id  INTEGER NOT NULL,
                days_off     TEXT    NOT NULL DEFAULT '[]',
                notes        TEXT,
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(week_start, employee_id)
            );
            CREATE TABLE IF NOT EXISTS duty_schedule (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                week_start  TEXT    NOT NULL,
                day         INTEGER NOT NULL,
                employee_id INTEGER,
                UNIQUE(week_start, day)
            );
            CREATE TABLE IF NOT EXISTS schedule_meta (
                week_start     TEXT PRIMARY KEY,
                two_day_person INTEGER,
                conflicts      TEXT DEFAULT '[]',
                suggestions    TEXT DEFAULT '[]',
                generated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        ''')
        db.commit()


# ── 工具函数 ──────────────────────────────────────────────────────────────────

def next_monday():
    today = date.today()
    gap = (7 - today.weekday()) % 7 or 7
    return today + timedelta(days=gap)


def this_monday():
    today = date.today()
    return today - timedelta(days=today.weekday())


def week_label(mon: date) -> str:
    end = mon + timedelta(days=6)
    return f'{mon.month}月{mon.day}日 – {end.month}月{end.day}日'


def get_deadline() -> datetime:
    """本周五12:00：本周内收集下周申请的截止时间"""
    friday = this_monday() + timedelta(days=DEADLINE_WEEKDAY)
    return datetime.combine(friday, dtime(DEADLINE_HOUR, 0))


def get_past_weeks(db, n=3) -> list:
    """获取最近 n 周每人工作天数"""
    today_mon = this_monday()
    result = []
    for i in range(1, n + 1):
        mon = today_mon - timedelta(weeks=i)
        rows = db.execute(
            'SELECT employee_id, COUNT(*) as cnt FROM duty_schedule '
            'WHERE week_start=? AND employee_id IS NOT NULL '
            'GROUP BY employee_id',
            (mon.isoformat(),)
        ).fetchall()
        result.append({r['employee_id']: r['cnt'] for r in rows})
    return result


# ── 主页（员工端）─────────────────────────────────────────────────────────────

@app.route('/')
def index():
    now      = datetime.now()
    today    = date.today()
    cur_mon  = this_monday()
    nxt_mon  = next_monday()
    deadline = get_deadline()
    deadline_passed = now > deadline
    days_left = max((deadline.date() - today).days, 0)

    with get_db() as db:
        employees = db.execute(
            'SELECT * FROM employees WHERE active=1 ORDER BY name'
        ).fetchall()

        cur_rows = db.execute(
            'SELECT ds.day, e.name, e.id as emp_id '
            'FROM duty_schedule ds '
            'JOIN employees e ON ds.employee_id=e.id '
            'WHERE ds.week_start=? ORDER BY ds.day',
            (cur_mon.isoformat(),)
        ).fetchall()
        cur_schedule = {r['day']: dict(r) for r in cur_rows}

        cur_meta = db.execute(
            'SELECT * FROM schedule_meta WHERE week_start=?',
            (cur_mon.isoformat(),)
        ).fetchone()

        nxt_reqs_raw = db.execute(
            'SELECT sr.*, e.name FROM shift_requests sr '
            'JOIN employees e ON sr.employee_id=e.id WHERE sr.week_start=?',
            (nxt_mon.isoformat(),)
        ).fetchall()
        nxt_reqs = []
        for r in nxt_reqs_raw:
            d = dict(r)
            d['days_off_names'] = [DAYS_CN[i] for i in json.loads(d['days_off'])]
            nxt_reqs.append(d)

        nxt_rows = db.execute(
            'SELECT ds.day, e.name '
            'FROM duty_schedule ds '
            'JOIN employees e ON ds.employee_id=e.id '
            'WHERE ds.week_start=? ORDER BY ds.day',
            (nxt_mon.isoformat(),)
        ).fetchall()
        nxt_schedule = {r['day']: r['name'] for r in nxt_rows}

        nxt_meta = db.execute(
            'SELECT * FROM schedule_meta WHERE week_start=?',
            (nxt_mon.isoformat(),)
        ).fetchone()

    return render_template('index.html',
        today=today, now=now,
        cur_mon=cur_mon, nxt_mon=nxt_mon,
        cur_label=week_label(cur_mon),
        nxt_label=week_label(nxt_mon),
        cur_schedule=cur_schedule,
        cur_conflicts=json.loads(cur_meta['conflicts']) if cur_meta else [],
        nxt_schedule=nxt_schedule,
        nxt_meta=nxt_meta,
        nxt_conflicts=json.loads(nxt_meta['conflicts']) if nxt_meta else [],
        employees=employees,
        nxt_reqs=nxt_reqs,
        days_cn=DAYS_CN,
        deadline=deadline,
        deadline_passed=deadline_passed,
        days_left=days_left,
        total_emp=len(employees),
    )


# ── 提交申请 ──────────────────────────────────────────────────────────────────

@app.route('/submit', methods=['POST'])
def submit():
    eid   = request.form.get('employee_id')
    week  = request.form.get('week_start', next_monday().isoformat())
    doff  = json.dumps([int(d) for d in request.form.getlist('days_off')])
    notes = request.form.get('notes', '')
    if not eid:
        flash('请先选择你的名字', 'danger')
        return redirect(url_for('index'))
    with get_db() as db:
        db.execute('''
            INSERT INTO shift_requests (week_start, employee_id, days_off, notes)
            VALUES (?,?,?,?)
            ON CONFLICT(week_start, employee_id) DO UPDATE SET
                days_off=excluded.days_off, notes=excluded.notes,
                submitted_at=CURRENT_TIMESTAMP
        ''', (week, eid, doff, notes))
        db.commit()
    flash('申请已提交！', 'success')
    return redirect(url_for('index'))


# ── 管理员页 ──────────────────────────────────────────────────────────────────

@app.route('/admin')
def admin():
    nxt   = next_monday()
    today = date.today()

    with get_db() as db:
        employees     = db.execute('SELECT * FROM employees WHERE active=1 ORDER BY name').fetchall()
        all_employees = db.execute('SELECT * FROM employees ORDER BY active DESC, name').fetchall()

        reqs_raw = db.execute(
            'SELECT sr.*, e.name FROM shift_requests sr '
            'JOIN employees e ON sr.employee_id=e.id WHERE sr.week_start=? ORDER BY e.name',
            (nxt.isoformat(),)
        ).fetchall()
        reqs = []
        for r in reqs_raw:
            d = dict(r)
            off = json.loads(d['days_off'])
            d['days_off_names'] = [DAYS_CN[i] for i in off]
            d['days_off_list']  = off
            reqs.append(d)

        nxt_rows = db.execute(
            'SELECT ds.day, e.name, e.id as emp_id '
            'FROM duty_schedule ds '
            'JOIN employees e ON ds.employee_id=e.id '
            'WHERE ds.week_start=? ORDER BY ds.day',
            (nxt.isoformat(),)
        ).fetchall()
        nxt_schedule = {r['day']: dict(r) for r in nxt_rows}

        meta = db.execute(
            'SELECT * FROM schedule_meta WHERE week_start=?',
            (nxt.isoformat(),)
        ).fetchone()

        past_weeks  = get_past_weeks(db, n=3)
        past_counts = {}
        for week_data in past_weeks:
            for eid, cnt in week_data.items():
                past_counts[eid] = past_counts.get(eid, 0) + cnt
        for e in employees:
            past_counts.setdefault(e['id'], 0)

        cur_rows = db.execute(
            'SELECT employee_id, COUNT(*) as cnt FROM duty_schedule '
            'WHERE week_start=? AND employee_id IS NOT NULL GROUP BY employee_id',
            (this_monday().isoformat(),)
        ).fetchall()
        cur_counts = {r['employee_id']: r['cnt'] for r in cur_rows}

        nxt_day_rows = db.execute(
            'SELECT employee_id, COUNT(*) as cnt FROM duty_schedule '
            'WHERE week_start=? AND employee_id IS NOT NULL GROUP BY employee_id',
            (nxt.isoformat(),)
        ).fetchall()
        nxt_counts = {r['employee_id']: r['cnt'] for r in nxt_day_rows}

    return render_template('admin.html',
        employees=employees,
        all_employees=all_employees,
        reqs=reqs,
        nxt=nxt, nxt_label=week_label(nxt),
        nxt_schedule=nxt_schedule,
        meta=meta,
        conflicts=json.loads(meta['conflicts']) if meta else [],
        suggestions=json.loads(meta['suggestions']) if meta else [],
        days_cn=DAYS_CN,
        today=today,
        past_counts=past_counts,
        cur_counts=cur_counts,
        nxt_counts=nxt_counts,
        total_emp=len(employees),
    )


@app.route('/admin/generate', methods=['POST'])
def gen_schedule():
    week_start = request.form.get('week_start', next_monday().isoformat())
    try:
        date.fromisoformat(week_start)
    except ValueError:
        flash('日期格式错误', 'danger')
        return redirect(url_for('admin'))

    with get_db() as db:
        employees  = [dict(r) for r in db.execute('SELECT * FROM employees WHERE active=1')]
        reqs_raw   = db.execute('SELECT * FROM shift_requests WHERE week_start=?', (week_start,)).fetchall()
        requests   = {
            r['employee_id']: {'days_off': json.loads(r['days_off']), 'notes': r['notes'] or ''}
            for r in reqs_raw
        }
        past_weeks = get_past_weeks(db, n=3)

    result = generate_schedule(employees, requests, past_weeks)

    with get_db() as db:
        db.execute('DELETE FROM duty_schedule WHERE week_start=?', (week_start,))
        for d, eid in result['assignment'].items():
            db.execute(
                'INSERT INTO duty_schedule (week_start, day, employee_id) VALUES (?,?,?)',
                (week_start, d, eid)
            )
        db.execute('''
            INSERT INTO schedule_meta (week_start, two_day_person, conflicts, suggestions)
            VALUES (?,?,?,?)
            ON CONFLICT(week_start) DO UPDATE SET
                two_day_person=excluded.two_day_person,
                conflicts=excluded.conflicts,
                suggestions=excluded.suggestions,
                generated_at=CURRENT_TIMESTAMP
        ''', (
            week_start,
            result['two_day_person_id'],
            json.dumps(result['conflicts'],   ensure_ascii=False),
            json.dumps(result['suggestions'], ensure_ascii=False),
        ))
        db.commit()

    n = len(result['conflicts'])
    flash(f'排班已生成，发现 {n} 个冲突，请查看详情。' if n else '排班生成成功！', 'warning' if n else 'success')
    return redirect(url_for('admin'))


@app.route('/admin/override', methods=['POST'])
def override_schedule():
    week_start = request.form.get('week_start')
    day        = int(request.form.get('day'))
    eid_raw    = request.form.get('employee_id') or None
    eid        = int(eid_raw) if eid_raw else None
    with get_db() as db:
        if eid:
            db.execute(
                'INSERT INTO duty_schedule (week_start, day, employee_id) VALUES (?,?,?) '
                'ON CONFLICT(week_start, day) DO UPDATE SET employee_id=excluded.employee_id',
                (week_start, day, eid)
            )
        else:
            db.execute(
                'UPDATE duty_schedule SET employee_id=NULL WHERE week_start=? AND day=?',
                (week_start, day)
            )
        db.commit()
    flash(f'{DAYS_CN[day]} 排班已更新', 'success')
    return redirect(url_for('admin'))


# ── 删除排班 ──────────────────────────────────────────────────────────────────

@app.route('/admin/delete-schedule', methods=['POST'])
def delete_schedule():
    week_start = request.form.get('week_start')
    with get_db() as db:
        db.execute('DELETE FROM duty_schedule WHERE week_start=?', (week_start,))
        db.execute('DELETE FROM schedule_meta WHERE week_start=?', (week_start,))
        db.commit()
    flash('排班已删除', 'success')
    return redirect(url_for('admin'))


# ── 人员管理 ──────────────────────────────────────────────────────────────────

@app.route('/admin/employee/add', methods=['POST'])
def add_employee():
    name = request.form.get('name', '').strip()
    if not name:
        flash('请填写姓名', 'danger')
        return redirect(url_for('admin'))
    with get_db() as db:
        try:
            db.execute('INSERT INTO employees (name) VALUES (?)', (name,))
            db.commit()
            flash(f'已添加：{name}', 'success')
        except sqlite3.IntegrityError:
            flash(f'「{name}」已存在', 'danger')
    return redirect(url_for('admin'))


@app.route('/admin/employee/<int:eid>/update', methods=['POST'])
def update_employee(eid):
    name   = request.form.get('name', '').strip()
    active = 1 if request.form.get('active') else 0
    with get_db() as db:
        db.execute('UPDATE employees SET name=?, active=? WHERE id=?', (name, active, eid))
        db.commit()
    flash('已更新', 'success')
    return redirect(url_for('admin'))


# ── 录入/编辑任意一周排班 ─────────────────────────────────────────────────────

@app.route('/admin/edit-week')
def edit_week():
    """手动录入/编辑任意一周的排班（用于补录历史数据）"""
    week_start = request.args.get('week')
    if not week_start:
        # 默认本周
        week_start = this_monday().isoformat()
    try:
        mon = date.fromisoformat(week_start)
    except ValueError:
        mon = this_monday() - timedelta(weeks=1)
        week_start = mon.isoformat()

    with get_db() as db:
        employees = db.execute('SELECT * FROM employees WHERE active=1 ORDER BY name').fetchall()
        rows = db.execute(
            'SELECT ds.day, e.id as emp_id, e.name '
            'FROM duty_schedule ds '
            'JOIN employees e ON ds.employee_id=e.id '
            'WHERE ds.week_start=? ORDER BY ds.day',
            (week_start,)
        ).fetchall()
    existing = {r['day']: dict(r) for r in rows}

    # 生成最近16周供选择（含本周）
    today_mon = this_monday()
    week_options = []
    for i in range(0, 17):
        m = today_mon - timedelta(weeks=i)
        week_options.append({'value': m.isoformat(), 'label': week_label(m)})

    return render_template('edit_week.html',
        week_start=week_start,
        mon=mon,
        label=week_label(mon),
        employees=employees,
        existing=existing,
        days_cn=DAYS_CN,
        dates=[mon + timedelta(days=i) for i in range(7)],
        week_options=week_options,
    )


@app.route('/admin/edit-week/save', methods=['POST'])
def save_week():
    """保存手动录入的排班"""
    week_start = request.form.get('week_start')
    try:
        date.fromisoformat(week_start)
    except (ValueError, TypeError):
        flash('日期格式错误', 'danger')
        return redirect(url_for('edit_week'))

    with get_db() as db:
        db.execute('DELETE FROM duty_schedule WHERE week_start=?', (week_start,))
        for d in range(7):
            eid_raw = request.form.get(f'day_{d}') or None
            eid = int(eid_raw) if eid_raw else None
            if eid:
                db.execute(
                    'INSERT INTO duty_schedule (week_start, day, employee_id) VALUES (?,?,?)',
                    (week_start, d, eid)
                )
        db.commit()
    flash(f'{week_label(date.fromisoformat(week_start))} 排班已保存', 'success')
    return redirect(url_for('edit_week', week=week_start))


# ── 导出 Excel ────────────────────────────────────────────────────────────────

@app.route('/history/export')
def export_history():
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from flask import send_file

    with get_db() as db:
        weeks = db.execute(
            'SELECT DISTINCT week_start FROM duty_schedule '
            'WHERE employee_id IS NOT NULL ORDER BY week_start'
        ).fetchall()

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '历史排班'

        # 样式
        header_font   = Font(bold=True, color='FFFFFF', size=11)
        header_fill   = PatternFill('solid', fgColor='1A3BDB')
        center        = Alignment(horizontal='center', vertical='center')
        thin          = Side(style='thin', color='CDD5E4')
        border        = Border(left=thin, right=thin, top=thin, bottom=thin)

        # 表头：周次 + 周一~周日
        headers = ['周次', '周一', '周二', '周三', '周四', '周五', '周六', '周日']
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.font      = header_font
            cell.fill      = header_fill
            cell.alignment = center
            cell.border    = border

        # 数据行
        for row_idx, w in enumerate(weeks, 2):
            mon = date.fromisoformat(w['week_start'])
            end = mon + timedelta(days=6)
            label = f'{mon.month}.{mon.day}—{end.month}.{end.day}'

            rows = db.execute(
                'SELECT ds.day, e.name FROM duty_schedule ds '
                'JOIN employees e ON ds.employee_id=e.id '
                'WHERE ds.week_start=? ORDER BY ds.day',
                (w['week_start'],)
            ).fetchall()
            schedule = {r['day']: r['name'] for r in rows}

            row_data = [label] + [schedule.get(d, '') for d in range(7)]
            for col, val in enumerate(row_data, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.alignment = center
                cell.border    = border
                if row_idx % 2 == 0:
                    cell.fill = PatternFill('solid', fgColor='F0F4FF')

        # 列宽
        ws.column_dimensions['A'].width = 18
        for col in 'BCDEFGH':
            ws.column_dimensions[col].width = 12
        ws.row_dimensions[1].height = 22

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f'排班历史_{date.today().isoformat()}.xlsx'
    return send_file(buf,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True,
                     download_name=filename)


# ── 历史排班 ──────────────────────────────────────────────────────────────────

@app.route('/history')
def history():
    with get_db() as db:
        weeks = db.execute(
            'SELECT week_start, COUNT(*) as cnt FROM duty_schedule '
            'WHERE employee_id IS NOT NULL GROUP BY week_start ORDER BY week_start DESC'
        ).fetchall()
    cur = this_monday()
    history_list = []
    for w in weeks:
        mon = date.fromisoformat(w['week_start'])
        history_list.append({
            'week_start' : w['week_start'],
            'label'      : week_label(mon),
            'cnt'        : w['cnt'],
            'is_current' : mon == cur,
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
            'SELECT ds.day, e.name FROM duty_schedule ds '
            'JOIN employees e ON ds.employee_id=e.id '
            'WHERE ds.week_start=? ORDER BY ds.day',
            (week_start,)
        ).fetchall()
        meta = db.execute(
            'SELECT * FROM schedule_meta WHERE week_start=?', (week_start,)
        ).fetchone()
    schedule  = {r['day']: r['name'] for r in rows}
    conflicts = json.loads(meta['conflicts']) if meta else []
    return render_template('schedule_detail.html',
        mon=mon, label=week_label(mon),
        schedule=schedule, conflicts=conflicts,
        days_cn=DAYS_CN,
        dates=[mon + timedelta(days=i) for i in range(7)],
        has_data=len(rows) > 0,
    )


init_db()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    print(f'\n  排班系统已启动 → http://localhost:{port}\n')
    app.run(debug=False, host='0.0.0.0', port=port)
