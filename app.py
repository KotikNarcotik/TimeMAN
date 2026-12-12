from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
import bleach
import db
import datetime
import os
import re
import string
import secrets
import hmac
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'super_secret_key_123')
app.config['ADMIN_USERNAME'] = os.environ.get('ADMIN_USERNAME', '').strip()
app.config['APP_TIMEZONE'] = os.environ.get('APP_TIMEZONE', 'Europe/Moscow')
app.config['BOT_API_SECRET'] = os.environ.get('BOT_TOKEN', '').strip()

ALLOWED_STATUSES = {'todo', 'in_progress', 'review', 'done'}
DESCRIPTION_TAGS = {
    'p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'ol', 'ul', 'li',
    'h1', 'h2', 'h3', 'blockquote', 'pre', 'code', 'a', 'span'
}
DESCRIPTION_ATTRIBUTES = {'a': ['href', 'target', 'rel'], '*': ['class']}

def clean_description(value):
    return bleach.clean(value or '', tags=DESCRIPTION_TAGS, attributes=DESCRIPTION_ATTRIBUTES,
                        protocols={'http', 'https', 'mailto'}, strip=True)

with app.app_context():
    db.init_db()
    if app.config['ADMIN_USERNAME']:
        conn = db.get_db_connection()
        conn.execute('UPDATE users SET is_admin = 0')
        conn.execute('UPDATE users SET is_admin = 1 WHERE username = ?', (app.config['ADMIN_USERNAME'],))
        conn.commit()
        conn.close()

def get_task_seconds(task_id, sessions):
    total_seconds = 0
    is_active = False
    for s in sessions:
        if s['task_id'] != task_id: continue
        start = datetime.datetime.fromisoformat(s['started_at'])
        if s['ended_at']:
            end = datetime.datetime.fromisoformat(s['ended_at'])
            total_seconds += int((end - start).total_seconds())
        else:
            is_active = True
            total_seconds += int((datetime.datetime.now() - start).total_seconds())
    return total_seconds, is_active

def get_task_progress(task_id, conn):
    subtasks = conn.execute('SELECT is_done FROM subtasks WHERE task_id = ?', (task_id,)).fetchall()
    if not subtasks: return None
    done = sum(1 for s in subtasks if s['is_done'])
    return int((done / len(subtasks)) * 100)

def parse_time_to_minutes(value, unit):
    if unit == 'hour': return value * 60
    if unit == 'day': return value * 1440
    return value

def app_now():
    """Return the app's local wall clock as a naive datetime for SQLite fields."""
    return datetime.datetime.now(app_timezone()).replace(tzinfo=None)

def app_timezone():
    try:
        return ZoneInfo(app.config['APP_TIMEZONE'])
    except ZoneInfoNotFoundError:
        # Windows Python often has no bundled IANA database. Moscow currently uses UTC+3.
        if app.config['APP_TIMEZONE'] == 'Europe/Moscow':
            return datetime.timezone(datetime.timedelta(hours=3), 'MSK')
        raise

def parse_app_datetime(value):
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(app_timezone()).replace(tzinfo=None)
    return parsed

def sync_due_date_notifications(conn, user_id=None):
    """Create today's deadline notifications even when only the bot is polling."""
    today = app_now().date().isoformat()
    query = '''SELECT user_id, title FROM tasks
               WHERE due_date = ? AND status != 'done' AND is_deleted = 0'''
    params = [today]
    if user_id is not None:
        query += ' AND user_id = ?'
        params.append(user_id)
    for task in conn.execute(query, params).fetchall():
        message = f"Срок задачи '{task['title']}' истекает сегодня!"
        exists = conn.execute('''SELECT 1 FROM notifications
                                 WHERE user_id = ? AND message = ? AND created_at LIKE ?''',
                              (task['user_id'], message, today + '%')).fetchone()
        if not exists:
            conn.execute('''INSERT INTO notifications
                            (user_id, message, created_at, telegram_reminder, telegram_sent)
                            VALUES (?, ?, ?, 1, 0)''',
                         (task['user_id'], message, app_now().isoformat(timespec='minutes')))
        else:
            # A browser may have created this notice before the bot was enabled.
            conn.execute('''UPDATE notifications SET telegram_reminder = 1
                            WHERE user_id = ? AND message = ? AND created_at LIKE ?
                              AND telegram_sent = 0''',
                         (task['user_id'], message, today + '%'))
    conn.commit()

def bot_api_allowed():
    configured_secret = app.config['BOT_API_SECRET']
    if not configured_secret:
        return False, (jsonify({"success": False, "error": "Telegram reminder delivery is not configured"}), 503)
    supplied_secret = request.headers.get('X-Bot-Secret', '')
    if not hmac.compare_digest(configured_secret, supplied_secret):
        return False, (jsonify({"success": False, "error": "Unauthorized"}), 401)
    return True, None

@app.route("/register", methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username, password = request.form['username'], request.form['password']
        conn = db.get_db_connection()
        if conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone():
            flash('Пользователь уже существует!')
        else:
            is_admin = int(bool(app.config['ADMIN_USERNAME']) and username.strip() == app.config['ADMIN_USERNAME'])
            conn.execute('INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)', (username, generate_password_hash(password), is_admin))
            conn.commit(); conn.close()
            return redirect(url_for('login'))
    return render_template('register.html')

@app.route("/login", methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username, password = request.form['username'], request.form['password']
        conn = db.get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password_hash'], password):
            session['user_id'], session['username'], session['is_admin'] = user['id'], user['username'], user['is_admin']
            return redirect(url_for('index', view=user['default_view']))
        flash('Неверное имя пользователя или пароль')
    return render_template('login.html')

@app.route("/logout")
def logout():
    session.clear(); return redirect(url_for('login'))

@app.route("/update_settings", methods=['POST'])
def update_settings():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    new_password = request.form.get('new_password')
    if new_password and len(new_password) > 0:
        conn.execute('UPDATE users SET password_hash = ? WHERE id = ?', (generate_password_hash(new_password), session['user_id']))
    default_view = request.form.get('default_view', 'board')
    sound_enabled = 1 if request.form.get('sound_enabled') else 0
    sound_volume = int(request.form.get('sound_volume', 50))
    deadline_hours = int(request.form.get('deadline_notify_hours', 1))
    conn.execute('UPDATE users SET default_view=?, sound_enabled=?, sound_volume=?, deadline_notify_hours=? WHERE id=?', 
                 (default_view, sound_enabled, sound_volume, deadline_hours, session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/delete_account")
def delete_account():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('DELETE FROM subtasks WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM sessions WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM task_labels WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM tasks WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM projects WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM labels WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM notifications WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM users WHERE id=?', (session['user_id'],))
    conn.commit(); conn.close()
    session.clear()
    return redirect(url_for('login'))

# --- API ДЛЯ БОТА ---
@app.route("/api/generate_tg_code")
def generate_tg_code():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))
    conn = db.get_db_connection()
    conn.execute('UPDATE users SET tg_link_code = ? WHERE id = ?', (code, session['user_id']))
    conn.commit(); conn.close()
    return jsonify({"code": code})

@app.route("/api/bot/link", methods=['POST'])
def bot_link():
    data = request.get_json(silent=True) or {}
    code = data.get('code')
    tg_id = data.get('tg_id')
    if not code or not tg_id: return jsonify({"success": False, "error": "Missing data"})
    conn = db.get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE tg_link_code = ?', (code,)).fetchone()
    if user:
        already_linked = conn.execute('SELECT id FROM users WHERE telegram_id = ? AND id != ?',
                                      (tg_id, user['id'])).fetchone()
        if already_linked:
            conn.close()
            return jsonify({"success": False, "error": "Этот Telegram уже привязан к другому профилю"})
        conn.execute('UPDATE users SET telegram_id = ?, tg_link_code = NULL WHERE id = ?', (tg_id, user['id']))
        conn.commit(); conn.close()
        return jsonify({"success": True, "username": user['username']})
    conn.close()
    return jsonify({"success": False, "error": "Неверный код"})

@app.route("/api/bot/profile", methods=['POST'])
def bot_profile():
    data = request.get_json(silent=True) or {}
    tg_id = data.get('tg_id')
    if not tg_id:
        return jsonify({"success": False, "error": "Не передан Telegram ID"}), 400
    conn = db.get_db_connection()
    user = conn.execute('SELECT username FROM users WHERE telegram_id = ?', (tg_id,)).fetchone()
    conn.close()
    if not user:
        return jsonify({"success": True, "linked": False})
    return jsonify({"success": True, "linked": True, "username": user['username']})

@app.route("/api/bot/add_task", methods=['POST'])
def bot_add_task():
    data = request.get_json(silent=True) or {}
    tg_id = data.get('tg_id')
    text = data.get('text', '')
    text = text.strip() if isinstance(text, str) else ''
    if not tg_id or not text: return jsonify({"success": False, "error": "Missing data"})
    
    conn = db.get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE telegram_id = ?', (tg_id,)).fetchone()
    if not user:
        conn.close()
        return jsonify({"success": False, "error": "User not linked"})
        
    project_id = None
    title = text

    estimate_match = re.search(r'\s+~(\d+)\s*(мин|м|minutes?|m|ч|час(?:а|ов)?|h|hours?|д|дн|days?)\s*$', title, re.IGNORECASE)
    estimated_min = 0
    if estimate_match:
        amount = int(estimate_match.group(1))
        unit = estimate_match.group(2).lower()
        if unit in {'ч', 'час', 'часа', 'часов', 'h', 'hour', 'hours'}:
            estimated_min = amount * 60
        elif unit in {'д', 'дн', 'day', 'days'}:
            estimated_min = amount * 1440
        else:
            estimated_min = amount
        if amount <= 0 or estimated_min > 10080:
            conn.close()
            return jsonify({"success": False, "error": "Время должно быть от 1 минуты до 7 дней"})
        title = title[:estimate_match.start()].strip()
    
    if title.startswith('#'):
        parts = title.split(' ', 1)
        project_name = parts[0][1:] 
        title = parts[1] if len(parts) > 1 else "Без названия"
        project = conn.execute('SELECT * FROM projects WHERE user_id = ? AND name = ?', (user['id'], project_name)).fetchone()
        if project:
            project_id = project['id']
        else:
            conn.close()
            return jsonify({"success": False, "error": f"Проект '{project_name}' не найден"})
    else:
        inbox = conn.execute('SELECT * FROM projects WHERE user_id = ? AND name = "Инбокс"', (user['id'],)).fetchone()
        if inbox:
            project_id = inbox['id']
        else:
            cur = conn.execute('INSERT INTO projects (user_id, name, color) VALUES (?, "Инбокс", "#64748b")', (user['id'],))
            project_id = cur.lastrowid
            
    if not title:
        conn.close()
        return jsonify({"success": False, "error": "У задачи должен быть заголовок"})
    conn.execute('INSERT INTO tasks (user_id, project_id, title, priority, estimated_min) VALUES (?, ?, ?, ?, ?)',
                 (user['id'], project_id, title, 'Обычный', estimated_min))
    conn.commit(); conn.close()
    return jsonify({"success": True, "title": title, "estimated_min": estimated_min})

# --- API УВЕДОМЛЕНИЙ ---
@app.route("/api/notifications")
def api_notifications():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    now = app_now().isoformat(timespec='minutes')
    notifs = conn.execute('SELECT * FROM notifications WHERE user_id = ? AND (remind_at IS NULL OR remind_at <= ?) ORDER BY id DESC LIMIT 20', (session['user_id'], now)).fetchall()
    conn.close()
    return jsonify([dict(ix) for ix in notifs])

@app.route("/api/mark_notifications_read", methods=['POST'])
def mark_notifications_read():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    conn.execute('UPDATE notifications SET is_read = 1 WHERE user_id = ?', (session['user_id'],))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/api/add_reminder", methods=['POST'])
def api_add_reminder():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    text = data.get('text', '').strip() if isinstance(data.get('text'), str) else ''
    remind_time = data.get('time', '')
    if not text or not remind_time:
        return jsonify({"success": False, "error": "Укажи текст и время напоминания"}), 400
    try:
        remind_at = parse_app_datetime(remind_time)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Некорректная дата и время"}), 400
    if remind_at <= app_now():
        return jsonify({"success": False, "error": "Время напоминания должно быть в будущем"}), 400
    if len(text) > 500:
        return jsonify({"success": False, "error": "Текст должен быть не длиннее 500 символов"}), 400
    conn = db.get_db_connection()
    conn.execute('''INSERT INTO notifications
                    (user_id, message, created_at, remind_at, telegram_reminder, telegram_sent)
                    VALUES (?, ?, ?, ?, 1, 0)''',
                 (session['user_id'], text, app_now().isoformat(timespec='minutes'), remind_at.isoformat(timespec='minutes')))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/api/bot/add_reminder", methods=['POST'])
def bot_add_reminder():
    data = request.get_json(silent=True) or {}
    tg_id = data.get('tg_id')
    text = data.get('text', '').strip() if isinstance(data.get('text'), str) else ''
    remind_value = data.get('time')
    if not tg_id or not text or not remind_value:
        return jsonify({"success": False, "error": "Укажи текст и время напоминания"}), 400
    if len(text) > 500:
        return jsonify({"success": False, "error": "Текст должен быть не длиннее 500 символов"}), 400
    try:
        remind_at = parse_app_datetime(remind_value)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Некорректная дата и время"}), 400
    if remind_at <= app_now():
        return jsonify({"success": False, "error": "Время напоминания должно быть в будущем"}), 400
    conn = db.get_db_connection()
    user = conn.execute('SELECT id FROM users WHERE telegram_id = ?', (tg_id,)).fetchone()
    if not user:
        conn.close()
        return jsonify({"success": False, "error": "Сначала привяжи Telegram к профилю сайта"}), 403
    conn.execute('''INSERT INTO notifications
                    (user_id, message, created_at, remind_at, telegram_reminder, telegram_sent)
                    VALUES (?, ?, ?, ?, 1, 0)''',
                 (user['id'], text, app_now().isoformat(timespec='minutes'), remind_at.isoformat(timespec='minutes')))
    conn.commit(); conn.close()
    return jsonify({"success": True, "remind_at": remind_at.isoformat(timespec='minutes')})

@app.route("/api/bot/due_notifications", methods=['POST'])
@app.route("/api/bot/due_reminders", methods=['POST'])
def bot_due_notifications():
    allowed, error = bot_api_allowed()
    if not allowed:
        return error
    conn = db.get_db_connection()
    sync_due_date_notifications(conn)
    due = conn.execute('''SELECT n.id, n.message, n.remind_at, n.created_at, u.telegram_id
                          FROM notifications n JOIN users u ON u.id = n.user_id
                          WHERE n.telegram_reminder = 1 AND n.telegram_sent = 0
                            AND (n.remind_at IS NULL OR n.remind_at <= ?)
                            AND u.telegram_id IS NOT NULL
                          ORDER BY COALESCE(n.remind_at, n.created_at) LIMIT 50''',
                       (app_now().isoformat(timespec='minutes'),)).fetchall()
    conn.close()
    return jsonify([dict(row) for row in due])

@app.route("/api/bot/mark_notification_sent", methods=['POST'])
@app.route("/api/bot/mark_reminder_sent", methods=['POST'])
def bot_mark_notification_sent():
    allowed, error = bot_api_allowed()
    if not allowed:
        return error
    data = request.get_json(silent=True) or {}
    tg_id = data.get('tg_id')
    notification_id = data.get('notification_id', data.get('reminder_id'))
    if not tg_id or not notification_id:
        return jsonify({"success": False, "error": "Missing data"}), 400
    conn = db.get_db_connection()
    cur = conn.execute('''UPDATE notifications SET telegram_sent = 1
                          WHERE id = ? AND telegram_reminder = 1 AND user_id =
                            (SELECT id FROM users WHERE telegram_id = ?)''',
                       (notification_id, tg_id))
    conn.commit(); conn.close()
    return jsonify({"success": cur.rowcount > 0})

@app.route("/api/search_tasks")
def api_search_tasks():
    if 'user_id' not in session: return jsonify([])
    q = request.args.get('q', '').strip()
    if not q: return jsonify([])
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT id, title FROM tasks WHERE user_id = ? AND is_deleted = 0 AND title LIKE ? LIMIT 10', (session['user_id'], f'%{q}%')).fetchall()
    conn.close()
    return jsonify([dict(ix) for ix in tasks])

@app.route("/")
def index():
    if 'user_id' not in session: return redirect(url_for('login'))
    project_id = request.args.get('project_id', type=int)
    label_id = request.args.get('label_id', type=int)
    current_view = request.args.get('view', 'board')
    search_query = request.args.get('q', '').strip()
    
    conn = db.get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
    
    sync_due_date_notifications(conn, session['user_id'])

    projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
    if not projects:
        conn.execute("INSERT INTO projects (user_id, name, color) VALUES (?, 'Личное', '#3b82f6')", (session['user_id'],))
        conn.commit()
        projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
        
    current_project = conn.execute('SELECT * FROM projects WHERE id = ? AND user_id = ?', (project_id, session['user_id'])).fetchone() if project_id else None
    current_label = conn.execute('SELECT * FROM labels WHERE id = ? AND user_id = ?', (label_id, session['user_id'])).fetchone() if label_id else None
    
    query = 'SELECT * FROM tasks WHERE user_id = ? AND is_deleted = 0'
    params = [session['user_id']]
    
    if project_id:
        query += ' AND project_id = ?'; params.append(project_id)
    if label_id:
        query += ' AND id IN (SELECT task_id FROM task_labels WHERE label_id = ?)'; params.append(label_id)
    if search_query:
        query += ' AND (title LIKE ? OR description LIKE ?)'; params.extend([f'%{search_query}%', f'%{search_query}%'])
    query += ' ORDER BY id DESC'
    
    tasks = conn.execute(query, params).fetchall()
    session_task_query = 'SELECT id FROM tasks WHERE user_id = ? AND is_deleted = 0'
    session_params = [session['user_id']]
    if project_id:
        session_task_query += ' AND project_id = ?'
        session_params.append(project_id)
    if label_id:
        session_task_query += ' AND id IN (SELECT task_id FROM task_labels WHERE label_id = ?)'
        session_params.append(label_id)
    if search_query:
        session_task_query += ' AND (title LIKE ? OR description LIKE ?)'
        session_params.extend([f'%{search_query}%', f'%{search_query}%'])
    all_sessions = conn.execute(f'''SELECT s.* FROM sessions s
                                   JOIN ({session_task_query}) visible_tasks ON visible_tasks.id = s.task_id''',
                                session_params).fetchall()
    labels = conn.execute('SELECT * FROM labels WHERE user_id = ?', (session['user_id'],)).fetchall()
    all_subtasks = conn.execute(f'''SELECT s.* FROM subtasks s
                                    JOIN ({session_task_query}) visible_tasks ON visible_tasks.id = s.task_id''',
                                session_params).fetchall()
    all_task_labels = conn.execute(f'''SELECT tl.task_id, l.* FROM task_labels tl
                                      JOIN labels l ON tl.label_id = l.id
                                      JOIN ({session_task_query}) visible_tasks ON visible_tasks.id = tl.task_id
                                      WHERE l.user_id = ?''',
                                   [*session_params, session['user_id']]).fetchall()
    
    subtasks_dict = {}
    for s in all_subtasks: subtasks_dict.setdefault(s['task_id'], []).append(s)
    labels_dict = {}
    for l in all_task_labels: labels_dict.setdefault(l['task_id'], []).append(l)

    # Build these aggregates in one pass instead of rescanning every timer
    # session and issuing a subtask query once for each task on the board.
    timer_totals = {}
    timer_now = datetime.datetime.now()
    for timer_session in all_sessions:
        start = datetime.datetime.fromisoformat(timer_session['started_at'])
        task_total, task_active = timer_totals.get(timer_session['task_id'], (0, False))
        if timer_session['ended_at']:
            end = datetime.datetime.fromisoformat(timer_session['ended_at'])
            task_total += int((end - start).total_seconds())
        else:
            task_total += int((timer_now - start).total_seconds())
            task_active = True
        timer_totals[timer_session['task_id']] = (task_total, task_active)
    
    processed_tasks = []
    stats = {'total': len(tasks), 'in_progress': 0, 'done': 0, 'overdue': 0}
    
    for task in tasks:
        total_seconds, is_active = timer_totals.get(task['id'], (0, False))
        task_subtasks = subtasks_dict.get(task['id'], [])
        progress = (int(sum(1 for subtask in task_subtasks if subtask['is_done']) / len(task_subtasks) * 100)
                    if task_subtasks else None)
        is_overdue = False
        if task['due_date'] and task['status'] != 'done' and task['due_date'] < today: is_overdue = True
        if task['status'] == 'in_progress': stats['in_progress'] += 1
        if task['status'] == 'done': stats['done'] += 1
        if is_overdue: stats['overdue'] += 1
            
        processed_tasks.append({
            'id': task['id'], 'title': task['title'], 'estimated_min': task['estimated_min'],
            'project_id': task['project_id'], 'priority': task['priority'], 'due_date': task['due_date'],
            'is_overdue': is_overdue, 'total_seconds': total_seconds, 'is_active': is_active,
            'manual_minutes': task['manual_minutes'],
            'status': task['status'], 'description': task['description'],
            'labels': labels_dict.get(task['id'], []), 'subtasks': task_subtasks,
            'progress': progress
        })
    conn.close()
    
    board = {'todo': [], 'in_progress': [], 'review': [], 'done': []}
    for t in processed_tasks:
        board[t['status'] if t['status'] in ALLOWED_STATUSES else 'todo'].append(t)

    return render_template('index.html', board=board, all_tasks=processed_tasks, projects=projects, 
                           current_project=current_project, current_label=current_label, current_view=current_view, 
                           search_query=search_query, all_labels=labels, stats=stats, user_settings=user)

@app.route("/trash")
def trash():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT * FROM tasks WHERE user_id = ? AND is_deleted = 1', (session['user_id'],)).fetchall()
    conn.close()
    return render_template('trash.html', tasks=tasks)

@app.route("/add_project", methods=['POST'])
def add_project():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('INSERT INTO projects (user_id, name, color) VALUES (?, ?, ?)', 
                 (session['user_id'], request.form['project_name'], request.form.get('project_color', '#3b82f6')))
    conn.commit(); conn.close()
    return redirect(url_for('index'))

@app.route("/delete_project/<int:project_id>")
def delete_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    project = conn.execute('SELECT id FROM projects WHERE id = ? AND user_id = ?',
                           (project_id, session['user_id'])).fetchone()
    if not project:
        conn.close()
        return "Проект не найден", 404
    conn.execute('UPDATE tasks SET project_id = NULL WHERE project_id = ? AND user_id = ?',
                 (project_id, session['user_id']))
    conn.execute('DELETE FROM projects WHERE id = ? AND user_id = ?', (project_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('index'))

@app.route("/rename_project/<int:project_id>", methods=['POST'])
def rename_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    name = request.form.get('project_name', '').strip()
    if not name:
        return jsonify({"success": False, "error": "Введите название проекта"}), 400
    conn = db.get_db_connection()
    cur = conn.execute('UPDATE projects SET name = ? WHERE id = ? AND user_id = ?',
                       (name, project_id, session['user_id']))
    renamed = cur.rowcount > 0
    conn.commit(); conn.close()
    if not renamed:
        return jsonify({"success": False, "error": "Проект не найден"}), 404
    return jsonify({"success": True, "name": name})

@app.route("/add_label", methods=['POST'])
def add_label():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('INSERT INTO labels (user_id, name, color) VALUES (?, ?, ?)', 
                 (session['user_id'], request.form['label_name'], request.form.get('label_color', '#ef4444')))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/delete_label/<int:label_id>")
def delete_label(label_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('DELETE FROM task_labels WHERE label_id = ? AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)',
                 (label_id, session['user_id']))
    conn.execute('DELETE FROM labels WHERE id = ? AND user_id = ?', (label_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/add_task", methods=['POST'])
def add_task():
    if 'user_id' not in session: return redirect(url_for('login'))
    project_id = request.form.get('project_id') or None
    est_val = int(request.form.get('estimate', 0))
    est_unit = request.form.get('time_unit', 'min')
    est_min = parse_time_to_minutes(est_val, est_unit)

    conn = db.get_db_connection()
    if project_id:
        project = conn.execute('SELECT 1 FROM projects WHERE id = ? AND user_id = ?',
                               (project_id, session['user_id'])).fetchone()
        if not project:
            conn.close()
            return "Проект не найден", 404
    conn.execute('''INSERT INTO tasks (user_id, project_id, title, priority, due_date, estimated_min) 
                    VALUES (?, ?, ?, ?, ?, ?)''', 
                 (session['user_id'], project_id, request.form['title'], 
                  request.form.get('priority', 'Обычный'), request.form.get('due_date', ''), est_min))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/task/<int:task_id>")
def task_detail(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    task = conn.execute('SELECT * FROM tasks WHERE id = ? AND user_id = ?', (task_id, session['user_id'])).fetchone()
    if not task:
        conn.close()
        return "Задача не найдена", 404
    
    subtasks = conn.execute('SELECT * FROM subtasks WHERE task_id = ?', (task_id,)).fetchall()
    sessions = conn.execute('SELECT * FROM sessions WHERE task_id = ? ORDER BY started_at DESC', (task_id,)).fetchall()
    projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
    all_labels = conn.execute('SELECT * FROM labels WHERE user_id = ?', (session['user_id'],)).fetchall()
    task_labels = conn.execute('SELECT label_id FROM task_labels WHERE task_id = ?', (task_id,)).fetchall()
    task_label_ids = [l['label_id'] for l in task_labels]
    conn.close()
    
    total_seconds, is_active = get_task_seconds(task_id, sessions)
    return render_template('task_detail.html', task=task, safe_description=clean_description(task['description']), spent_str=f"{total_seconds // 60} мин {total_seconds % 60} сек",
                           is_active=is_active, subtasks=subtasks, projects=projects, sessions=sessions,
                           all_labels=all_labels, task_label_ids=task_label_ids)

@app.route("/update_task/<int:task_id>", methods=['POST'])
def update_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    est_val = int(request.form.get('estimate', 0))
    est_unit = request.form.get('time_unit', 'min')
    est_min = parse_time_to_minutes(est_val, est_unit)
    conn = db.get_db_connection()
    task = conn.execute('SELECT id FROM tasks WHERE id = ? AND user_id = ?',
                        (task_id, session['user_id'])).fetchone()
    if not task:
        conn.close()
        return "Задача не найдена", 404
    project_id = request.form.get('project_id') or None
    if project_id and not conn.execute('SELECT 1 FROM projects WHERE id = ? AND user_id = ?',
                                      (project_id, session['user_id'])).fetchone():
        conn.close()
        return "Проект не найден", 404
    label_ids = set(request.form.getlist('labels'))
    if label_ids:
        placeholders = ','.join('?' for _ in label_ids)
        owned_labels = conn.execute(f'SELECT id FROM labels WHERE user_id = ? AND id IN ({placeholders})',
                                    [session['user_id'], *label_ids]).fetchall()
        if len(owned_labels) != len(label_ids):
            conn.close()
            return "Тег не найден", 404
    conn.execute('''UPDATE tasks SET title=?, description=?, project_id=?, priority=?, due_date=?, estimated_min=?, recurrence=? 
                    WHERE id=? AND user_id=?''', 
                 (request.form['title'], clean_description(request.form.get('description', '')), project_id,
                  request.form['priority'], request.form['due_date'], est_min, 
                  request.form.get('recurrence', 'none'), task_id, session['user_id']))
    conn.execute('DELETE FROM task_labels WHERE task_id = ?', (task_id,))
    for lbl_id in label_ids:
        conn.execute('INSERT INTO task_labels (task_id, label_id) VALUES (?, ?)', (task_id, lbl_id))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/api/move_task/<int:task_id>/<string:new_status>", methods=['POST'])
def api_move_task(task_id, new_status):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    if new_status not in ALLOWED_STATUSES:
        return jsonify({"error": "Некорректный статус"}), 400
    conn = db.get_db_connection()
    task = conn.execute('SELECT * FROM tasks WHERE id = ? AND user_id = ?',
                        (task_id, session['user_id'])).fetchone()
    if not task:
        conn.close()
        return jsonify({"error": "Задача не найдена"}), 404
    conn.execute('UPDATE tasks SET status = ? WHERE id = ? AND user_id = ?',
                 (new_status, task_id, session['user_id']))
    if new_status == 'done' and task['recurrence'] != 'none' and task['status'] != 'done':
        new_date = datetime.date.today()
        if task['due_date']: new_date = datetime.datetime.strptime(task['due_date'], '%Y-%m-%d').date()
        if task['recurrence'] == 'daily': new_date += datetime.timedelta(days=1)
        elif task['recurrence'] == 'weekly': new_date += datetime.timedelta(weeks=1)
        elif task['recurrence'] == 'monthly': new_date += datetime.timedelta(days=30)
        conn.execute('''INSERT INTO tasks (user_id, project_id, title, description, priority, due_date, status, estimated_min, recurrence) 
                        VALUES (?, ?, ?, ?, ?, ?, 'todo', ?, ?)''',
                     (task['user_id'], task['project_id'], task['title'], task['description'], task['priority'], new_date.isoformat(), task['estimated_min'], task['recurrence']))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/api/calendar_tasks")
def api_calendar_tasks():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT id, title, due_date, status FROM tasks WHERE user_id = ? AND due_date != "" AND is_deleted = 0', (session['user_id'],)).fetchall()
    conn.close()
    events = [{'id': t['id'], 'title': t['title'], 'start': t['due_date'], 'backgroundColor': '#10b981' if t['status']=='done' else '#f59e0b' if t['status']=='in_progress' else '#3b82f6', 'url': f'/task/{t["id"]}'} for t in tasks]
    return jsonify(events)

@app.route("/api/gantt_tasks")
def api_gantt_tasks():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT id, title, due_date, status FROM tasks WHERE user_id = ? AND due_date != "" AND is_deleted = 0', (session['user_id'],)).fetchall()
    conn.close()
    gantt_tasks = []
    for t in tasks:
        progress = 100 if t['status'] == 'done' else 50 if t['status'] == 'in_progress' else 0
        start_date = datetime.date.today().isoformat()
        if t['due_date'] < start_date: start_date = t['due_date']
        gantt_tasks.append({'id': str(t['id']), 'name': t['title'], 'start': start_date, 'end': t['due_date'], 'progress': progress})
    return jsonify(gantt_tasks)

@app.route("/api/add_label_to_task/<int:task_id>/<int:label_id>", methods=['POST'])
def api_add_label_to_task(task_id, label_id):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    owns_task = conn.execute('SELECT 1 FROM tasks WHERE id = ? AND user_id = ?',
                             (task_id, session['user_id'])).fetchone()
    owns_label = conn.execute('SELECT 1 FROM labels WHERE id = ? AND user_id = ?',
                              (label_id, session['user_id'])).fetchone()
    if not owns_task or not owns_label:
        conn.close()
        return jsonify({"error": "Задача или тег не найдены"}), 404
    exists = conn.execute('SELECT 1 FROM task_labels WHERE task_id = ? AND label_id = ?', (task_id, label_id)).fetchone()
    if not exists:
        conn.execute('INSERT INTO task_labels (task_id, label_id) VALUES (?, ?)', (task_id, label_id))
        conn.commit()
    conn.close()
    return jsonify({"success": True})

@app.route("/api/remove_label_from_task/<int:task_id>/<int:label_id>", methods=['POST'])
def api_remove_label_from_task(task_id, label_id):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    conn.execute('''DELETE FROM task_labels WHERE task_id = ? AND label_id = ?
                    AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)
                    AND label_id IN (SELECT id FROM labels WHERE user_id = ?)''',
                 (task_id, label_id, session['user_id'], session['user_id']))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/delete/<int:task_id>")
def delete_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('UPDATE tasks SET is_deleted = 1 WHERE id = ? AND user_id = ?', (task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/restore/<int:task_id>")
def restore_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('UPDATE tasks SET is_deleted = 0 WHERE id = ? AND user_id = ?', (task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('trash'))

@app.route("/permanent_delete/<int:task_id>")
def permanent_delete(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    owned_task = conn.execute('SELECT 1 FROM tasks WHERE id = ? AND user_id = ?',
                              (task_id, session['user_id'])).fetchone()
    if not owned_task:
        conn.close()
        return "Задача не найдена", 404
    conn.execute('DELETE FROM subtasks WHERE task_id = ? AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)',
                 (task_id, session['user_id']))
    conn.execute('DELETE FROM sessions WHERE task_id = ? AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)',
                 (task_id, session['user_id']))
    conn.execute('DELETE FROM task_labels WHERE task_id = ? AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)',
                 (task_id, session['user_id']))
    conn.execute('DELETE FROM tasks WHERE id = ? AND user_id = ?', (task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('trash'))

@app.route("/add_subtask/<int:task_id>", methods=['POST'])
def add_subtask(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    if not conn.execute('SELECT 1 FROM tasks WHERE id = ? AND user_id = ?',
                        (task_id, session['user_id'])).fetchone():
        conn.close()
        return "Задача не найдена", 404
    conn.execute('INSERT INTO subtasks (task_id, title) VALUES (?, ?)', (task_id, request.form['subtask_title']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/toggle_subtask/<int:subtask_id>/<int:task_id>")
def toggle_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('''UPDATE subtasks SET is_done = 1 - is_done WHERE id = ? AND task_id = ?
                    AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)''',
                 (subtask_id, task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/delete_subtask/<int:subtask_id>/<int:task_id>")
def delete_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('''DELETE FROM subtasks WHERE id = ? AND task_id = ?
                    AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)''',
                 (subtask_id, task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/add_manual_time/<int:task_id>", methods=['POST'])
def add_manual_time(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    val = int(request.form.get('minutes', 0))
    unit = request.form.get('manual_time_unit', 'min')
    mins = parse_time_to_minutes(val, unit)
    conn = db.get_db_connection()
    conn.execute('UPDATE tasks SET manual_minutes = manual_minutes + ? WHERE id = ? AND user_id = ?', (mins, task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/start/<int:task_id>")
def start_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    task = conn.execute('SELECT 1 FROM tasks WHERE id = ? AND user_id = ? AND is_deleted = 0',
                        (task_id, session['user_id'])).fetchone()
    if not task:
        conn.close()
        return "Задача не найдена", 404
    now = datetime.datetime.now().isoformat()
    conn.execute('''UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL
                    AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)''', (now, session['user_id']))
    conn.execute("INSERT INTO sessions (task_id, started_at) VALUES (?, ?)", (task_id, now))
    conn.execute("UPDATE tasks SET status = 'in_progress' WHERE id = ? AND status = 'todo'", (task_id,))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/stop")
def stop_task():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('''UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL
                    AND task_id IN (SELECT id FROM tasks WHERE user_id = ?)''',
                 (datetime.datetime.now().isoformat(), session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/report")
def report():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT * FROM tasks WHERE user_id = ? AND is_deleted = 0', (session['user_id'],)).fetchall()
    projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
    all_sessions = conn.execute('''SELECT s.* FROM sessions s JOIN tasks t ON s.task_id = t.id
                                   WHERE t.user_id = ?''', (session['user_id'],)).fetchall()
    report_data, project_stats = [], {}
    total_est_all, total_spent_all = 0, 0
    for task in tasks:
        total_seconds, _ = get_task_seconds(task['id'], all_sessions)
        spent_min = (total_seconds // 60) + task['manual_minutes']
        total_est_all += task['estimated_min']
        total_spent_all += spent_min
        p_name = next((p['name'] for p in projects if p['id'] == task['project_id']), 'Без проекта')
        project_stats[p_name] = project_stats.get(p_name, 0) + spent_min
        efficiency = f"{int((task['estimated_min'] / spent_min) * 100)}%" if spent_min > 0 and task['estimated_min'] > 0 else "—"
        report_data.append({'title': task['title'], 'estimated_min': task['estimated_min'], 'spent_min': spent_min, 'efficiency': efficiency})
    conn.close()
    return render_template('report.html', report_data=report_data, total_est=total_est_all, total_spent=total_spent_all, project_stats=project_stats)

@app.route("/admin")
def admin_panel():
    conn = db.get_db_connection()
    current_user = conn.execute('SELECT is_admin FROM users WHERE id = ?', (session.get('user_id'),)).fetchone()
    if not current_user or not current_user['is_admin']:
        conn.close()
        return "Доступ запрещен", 403
    users = conn.execute('SELECT id, username, is_admin, (SELECT COUNT(*) FROM tasks WHERE tasks.user_id = users.id AND is_deleted=0) as task_count FROM users').fetchall()
    total_users = len(users)
    total_tasks = conn.execute('SELECT COUNT(*) FROM tasks WHERE is_deleted = 0').fetchone()[0]
    conn.close()
    return render_template('admin.html', users=users, total_users=total_users, total_tasks=total_tasks)

if __name__ == "__main__":
    app.run(debug=True, threaded=True)
