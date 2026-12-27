import updates
from contextlib import closing
from flask import g, abort
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
import bleach
import db
import workflow
import datetime
import os
import re
import string
import secrets
import hmac
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import time
from markupsafe import Markup, escape

app = Flask(__name__)
app.config['APP_TIMEZONE'] = os.environ.get('APP_TIMEZONE', 'Europe/Moscow')
app.config['BOT_API_SECRET'] = os.environ.get('BOT_TOKEN', '').strip()

ALLOWED_STATUSES = {'todo', 'in_progress', 'review', 'done'}
TEAM_COLOR_PALETTE = [
    '#6366f1', '#8b5cf6', '#a855f7', '#ec4899', '#ef4444', '#f97316',
    '#f59e0b', '#84cc16', '#22c55e', '#14b8a6', '#06b6d4', '#3b82f6',
]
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
    conn = db.get_db_connection()
    conn.execute("INSERT OR IGNORE INTO installation VALUES ('session_key', ?)", (secrets.token_hex(32),))
    conn.commit()
    app.secret_key = os.environ.get('SECRET_KEY') or conn.execute("SELECT value FROM installation WHERE key='session_key'").fetchone()[0]
    generation = conn.execute("SELECT value FROM installation WHERE key='generation'").fetchone()[0]
    conn.close()
    app.config['SESSION_COOKIE_NAME'] = 'timeman_' + generation
    app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(days=30)
    app.config['SESSION_REFRESH_EACH_REQUEST'] = True


def log_team(conn, pid, action, actor=None):
    if action.startswith(('Создание задачи','Изменение задачи','Статус ·','Ответственные','Добавление тега','Удаление тега','В корзину','Восстановление ·','Удаление сообщения','Перенос из проекта','Удаление задачи')): return
    conn.execute('''INSERT INTO team_events(project_id,actor,action,created)
                    SELECT id,?,?,? FROM projects WHERE id=? AND project_type='team' ''',
                 (actor or session['username'], action, app_now().strftime('%d.%m.%Y %H:%M'), pid))


def nick(conn, uid):
    row = conn.execute('SELECT username FROM users WHERE id=?', (uid,)).fetchone()
    return row[0] if row else '—'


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
            total_seconds += int((app_now() - start).total_seconds())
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

def sync_due_date_notifications(conn,user_id=None):
    updates.deadlines(conn,app_now(),user_id)


def bot_api_allowed():
    configured_secret = app.config['BOT_API_SECRET']
    if not configured_secret:
        return False, (jsonify({"success": False, "error": "Telegram reminder delivery is not configured"}), 503)
    supplied_secret = request.headers.get('X-Bot-Secret', '')
    if not hmac.compare_digest(configured_secret, supplied_secret):
        return False, (jsonify({"success": False, "error": "Unauthorized"}), 401)
    return True, None

@app.route('/api/bot/health', methods=['POST'])
def bot_health():
    allowed, error = bot_api_allowed()
    if not allowed: return error
    return jsonify({"success": True, "notifications": True})

def get_project_access(conn, project_id, user_id):
    if not project_id:
        return None
    project = conn.execute('''SELECT p.*, pm.role, pm.role_name, pm.can_create_tasks,
                                     pm.can_assign_tasks, pm.can_delete_tasks,
                                     pm.can_invite_members, pm.can_post_messages,
                                     pm.can_remove_members, pm.can_manage_labels, pm.can_mute, pm.can_structure, pm.last_post, pm.muted_until
                             FROM projects p LEFT JOIN project_members pm
                               ON pm.project_id = p.id AND pm.user_id = ?
                             WHERE p.id = ?''', (user_id, project_id)).fetchone()
    if not project:
        return None
    result = dict(project)
    if project['project_type'] == 'personal':
        if project['user_id'] != user_id:
            return None
        result.update(role='owner', can_create_tasks=1, can_assign_tasks=1,
                      can_delete_tasks=1, can_invite_members=1, can_post_messages=1,
                      can_remove_members=1, can_manage_labels=1)
        return result
    if not project['role']:
        return None
    return result

def can_create_in_project(conn, project_id, user_id):
    if not project_id:
        return True
    access = get_project_access(conn, project_id, user_id)
    return bool(access and not access['archived'] and
                (access['role'] == 'owner' or access['can_create_tasks']))

def can_assign_in_project(conn, project_id, user_id):
    access = get_project_access(conn, project_id, user_id)
    return bool(access and not access['archived'] and
                (access['role'] == 'owner' or access['can_assign_tasks']))

def get_accessible_task(conn, task_id, user_id, include_deleted=False):
    deleted_clause = '' if include_deleted else 'AND t.is_deleted = 0'
    return conn.execute(f'''SELECT t.*, p.project_type, p.user_id AS project_owner_id,
                           pm.role AS member_role, pm.can_delete_tasks, pm.can_invite_members,
                           pm.can_post_messages, creator.username AS creator_name,
                                  assignee.username AS assignee_name
                           FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
                           LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = ?
                           LEFT JOIN users creator ON creator.id = t.user_id
                           LEFT JOIN users assignee ON assignee.id = t.assignee_id
                           WHERE t.id = ? {deleted_clause} AND (
                             (t.project_id IS NULL AND t.user_id = ?) OR
                             (p.project_type = 'personal' AND p.user_id = ?) OR
                             (p.project_type = 'team' AND pm.user_id IS NOT NULL)
                           )''', (user_id, task_id, user_id, user_id)).fetchone()

def can_manage_task(conn, task, user_id):
    if task['project_type'] == 'team':
        return task['member_role'] == 'owner' or bool(task['can_delete_tasks'])
    return task['user_id'] == user_id

def can_edit_task(conn, task, user_id):
    if task['project_type'] == 'team':
        access = get_project_access(conn, task['project_id'], user_id)
        if not access or access['archived']:
            return False
        if task['member_role'] == 'owner':
            return True
        return bool(access['can_create_tasks'])
    return task['user_id'] == user_id

def requested_assignees(conn, project_id):
    values = [v for v in request.form.getlist('assignee_id') if v]
    if not values:
        return []
    if not can_assign_in_project(conn, project_id, session['user_id']):
        return None
    members = {str(row[0]): row[0] for row in conn.execute(
        'SELECT user_id FROM project_members WHERE project_id=?', (project_id,))}
    if any(v not in members for v in values):
        return None
    return list(dict.fromkeys(members[v] for v in values))


def set_assignees(conn, task_id, ids):
    before={r[0] for r in conn.execute('SELECT user_id FROM task_assignees WHERE task_id=?',(task_id,))}
    task=conn.execute('SELECT title,project_id FROM tasks WHERE id=?',(task_id,)).fetchone()
    for recipient in before.symmetric_difference(ids):
        added=recipient in ids
        updates.notify(conn,recipient,'assign',('Вас назначили · ' if added else 'Назначение снято · ')+task['title'],
                       app_now().isoformat(),task['project_id'],task_id,target='' if added else '/')
    conn.execute('DELETE FROM task_assignees WHERE task_id=?', (task_id,))
    conn.executemany('INSERT INTO task_assignees VALUES (?,?)', [(task_id, uid) for uid in ids])
    conn.execute('UPDATE tasks SET assignee_id=? WHERE id=?', (ids[0] if ids else None, task_id))


def visible_labels(conn, project):
    personal = conn.execute('SELECT * FROM labels WHERE project_id IS NULL AND user_id=? ORDER BY name',
                            (session['user_id'],)).fetchall()
    shared = []
    if project and project['project_type'] == 'team':
        shared = conn.execute('SELECT * FROM labels WHERE project_id=? ORDER BY name', (project['id'],)).fetchall()
    return personal, shared


def accessible_projects_query(user_id, include_archived=False):
    archived = '' if include_archived else 'p.archived = 0 AND '
    sql = f'''SELECT p.* FROM projects p
              WHERE {archived}(
                (p.project_type = 'personal' AND p.user_id = ?) OR
                (p.project_type = 'team' AND EXISTS (
                    SELECT 1 FROM project_members pm WHERE pm.project_id = p.id AND pm.user_id = ?
                ))
              )'''
    return sql, [user_id, user_id]

def accessible_tasks_query(user_id, include_deleted=False):
    deleted_clause = '' if include_deleted else 't.is_deleted = 0 AND '
    sql = '''SELECT t.id FROM tasks t
             LEFT JOIN projects p ON p.id = t.project_id
             LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = ?
             WHERE {deleted_clause}(
               (t.project_id IS NULL AND t.user_id = ?) OR
               (p.project_type = 'personal' AND p.user_id = ?) OR
               (p.project_type = 'team' AND pm.user_id IS NOT NULL)
             )'''.format(deleted_clause=deleted_clause)
    return sql, [user_id, user_id, user_id]

def login_error(name):
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{2,23}', name):
        return 'Логин должен начинаться с латинской буквы. Допустимы 3–24 латинские буквы, цифры и _'
    if name.lower() == 'admin':
        return 'Этот логин зарезервирован'
    return ''


@app.get('/api/login_available')
def login_available():
    name = request.args.get('name', '')
    error = login_error(name)
    if not error:
        conn = db.get_db_connection()
        if conn.execute('SELECT 1 FROM users WHERE username=? COLLATE NOCASE', (name,)).fetchone():
            error = 'Логин занят'
        conn.close()
    return jsonify(available=not error, error=error)


@app.route("/register", methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('username', '')
        password = request.form.get('password', '')
        error = login_error(name)
        if error:
            flash(error)
        elif not 8 <= len(password) <= 64:
            flash('Пароль должен содержать от 8 до 64 символов')
        else:
            conn = db.get_db_connection()
            try:
                conn.execute('INSERT INTO users (username,password_hash,joined) VALUES (?,?,CURRENT_DATE)',
                             (name, generate_password_hash(password)))
                conn.commit()
                return redirect(url_for('login'))
            except db.sqlite3.IntegrityError:
                flash('Логин занят')
            finally:
                conn.close()
    return render_template('register.html')


@app.route("/login", methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username, password = request.form['username'], request.form['password']
        conn = db.get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ? COLLATE NOCASE', (username,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password_hash'], password):
            joining=session.get('joining')
            session.clear()
            session.permanent = True
            session['user_id'], session['username'], session['is_admin'] = user['id'], user['username'], user['is_admin']
            if joining: return redirect(url_for('join_team',code=joining))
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
    if new_password and not 8 <= len(new_password) <= 64:
        conn.close()
        flash('Пароль должен содержать от 8 до 64 символов')
        return redirect(request.referrer or url_for('index'))
    if new_password:
        conn.execute('UPDATE users SET password_hash = ? WHERE id = ?', (generate_password_hash(new_password), session['user_id']))
    if 'prefs_form' in request.form:
        conn.execute("UPDATE users SET prefs=json_set(?, '$.project_order', json(coalesce(json_extract(prefs,'$.project_order'),'[]'))) WHERE id=?",(updates.settings(),session['user_id']))
    default_view = request.form.get('default_view', 'board')
    if default_view not in ('today','board','list','calendar','gantt'): default_view='board'
    sound_enabled = 1 if request.form.get('sound_enabled') else 0
    sound_volume = int(request.form.get('sound_volume', 50))
    deadline_hours = int(request.form.get('deadline_notify_hours', 1))
    conn.execute('UPDATE users SET default_view=?, sound_enabled=?, sound_volume=?, deadline_notify_hours=? WHERE id=?', 
                 (default_view, sound_enabled, sound_volume, deadline_hours, session['user_id']))
    conn.commit(); conn.close()
    flash('Настройки сохранены')
    return redirect(request.referrer or url_for('index'))

@app.route("/delete_account")
def delete_account():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('DELETE FROM subtasks WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM sessions WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM task_labels WHERE task_id IN (SELECT id FROM tasks WHERE user_id=?)', (session['user_id'],))
    conn.execute('DELETE FROM tasks WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM sessions WHERE user_id = ?', (session['user_id'],))
    # Transfer owned team projects to an existing member before removing the account.
    owned_teams = conn.execute("SELECT id FROM projects WHERE user_id = ? AND project_type = 'team'",
                               (session['user_id'],)).fetchall()
    for team in owned_teams:
        successor = conn.execute('''SELECT user_id FROM project_members
                                    WHERE project_id = ? AND user_id != ?
                                    ORDER BY joined_at, user_id LIMIT 1''',
                                 (team['id'], session['user_id'])).fetchone()
        if successor:
            conn.execute('UPDATE projects SET user_id = ? WHERE id = ?', (successor['user_id'], team['id']))
            conn.execute("UPDATE project_members SET role = 'member', can_assign_tasks = 0 WHERE project_id = ? AND role = 'owner'",
                         (team['id'],))
            conn.execute("""UPDATE project_members SET role = 'owner', role_name = 'Владелец',
                            can_create_tasks = 1, can_assign_tasks = 1, can_delete_tasks = 1,
                            can_invite_members = 1, can_post_messages = 1,
                            can_remove_members = 1, can_manage_labels = 1
                            WHERE project_id = ? AND user_id = ?""",
                         (team['id'], successor['user_id']))
        else:
            conn.execute('DELETE FROM subtasks WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (team['id'],))
            conn.execute('DELETE FROM sessions WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (team['id'],))
            conn.execute('DELETE FROM task_labels WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (team['id'],))
            conn.execute('DELETE FROM tasks WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM project_messages WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM project_roles WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM labels WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM project_invitations WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM project_members WHERE project_id = ?', (team['id'],))
            conn.execute('DELETE FROM projects WHERE id = ?', (team['id'],))
    conn.execute("DELETE FROM projects WHERE user_id = ? AND project_type = 'personal'", (session['user_id'],))
    conn.execute('DELETE FROM project_invitations WHERE invited_user_id = ? OR invited_by = ?',
                 (session['user_id'], session['user_id']))
    conn.execute('DELETE FROM project_members WHERE user_id = ?', (session['user_id'],))
    conn.execute('''UPDATE labels SET user_id=(SELECT user_id FROM projects WHERE id=labels.project_id)
                    WHERE project_id IS NOT NULL AND user_id=? AND project_id IN (SELECT id FROM projects)''',
                 (session['user_id'],))
    conn.execute('DELETE FROM task_labels WHERE label_id IN (SELECT id FROM labels WHERE user_id = ?)',
                 (session['user_id'],))
    conn.execute('DELETE FROM labels WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM notifications WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM project_messages WHERE user_id=?', (session['user_id'],))
    conn.execute('DELETE FROM project_message_reads WHERE user_id=?', (session['user_id'],))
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
    allowed, error = bot_api_allowed()
    if not allowed: return error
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
    allowed, error = bot_api_allowed()
    if not allowed: return error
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
    allowed, error = bot_api_allowed()
    if not allowed: return error
    data = request.get_json(silent=True) or {}
    tg_id = data.get('tg_id')
    text = data.get('text', '')
    text = text.strip() if isinstance(text, str) else ''
    if not tg_id or not text: return jsonify({"success": False, "error": "Missing data"})
    due_date = ''
    due_time = ''
    due_value = data.get('due')
    if due_value:
        try:
            parsed_due = parse_app_datetime(due_value)
            if parsed_due < app_now():
                return jsonify({"success": False, "error": "Срок задачи должен быть в будущем"})
            due_date = parsed_due.date().isoformat()
            due_time = parsed_due.strftime('%H:%M')
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Некорректная дата и время срока"}), 400
    
    conn = db.get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE telegram_id = ?', (tg_id,)).fetchone()
    if not user:
        conn.close()
        return jsonify({"success": False, "error": "User not linked"})
        
    project_id = None
    if len(text)>500:
        conn.close()
        return jsonify(success=False,error='Сократи название до 500 символов')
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
    
    priority = data.get('priority','Обычный')
    if priority not in ('Высокий','Обычный','Низкий'):
        conn.close()
        return jsonify(success=False,error='Некорректный приоритет')
    if data.get('project_id'):
        project_id = data['project_id']
        if type(project_id) is not int or not can_create_in_project(conn, project_id, user['id']):
            conn.close()
            return jsonify(success=False,error='Нет прав создавать задачи в этом проекте'),403
    elif title.startswith('#'):
        parts = title.split(' ', 1)
        project_name = parts[0][1:] 
        title = parts[1] if len(parts) > 1 else "Без названия"
        project = conn.execute('''SELECT p.* FROM projects p LEFT JOIN project_members pm
                                  ON pm.project_id = p.id AND pm.user_id = ?
                                  WHERE p.name = ? AND p.archived = 0 AND
                                    ((p.project_type = 'personal' AND p.user_id = ?) OR
                                     (p.project_type = 'team' AND pm.user_id IS NOT NULL))''',
                               (user['id'], project_name, user['id'])).fetchone()
        if project:
            if not can_create_in_project(conn, project['id'], user['id']):
                conn.close()
                return jsonify({"success": False, "error": "Нет прав создавать задачи в этом проекте"}), 403
            project_id = project['id']
        else:
            conn.close()
            return jsonify({"success": False, "error": f"Проект '{project_name}' не найден"})
    else:
        inbox = conn.execute("SELECT * FROM projects WHERE user_id = ? AND name = 'Инбокс' AND project_type = 'personal'", (user['id'],)).fetchone()
        if inbox:
            project_id = inbox['id']
        else:
            cur = conn.execute('INSERT INTO projects (user_id, name, color, branches) VALUES (?, "Инбокс", "#64748b", 1)', (user['id'],))
            project_id = cur.lastrowid
            
    if not title:
        conn.close()
        return jsonify({"success": False, "error": "У задачи должен быть заголовок"})
    inserted = conn.execute('''INSERT INTO tasks (user_id, project_id, title, priority, estimated_min, due_date, due_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?)''',
                 (user['id'], project_id, title, priority, estimated_min, due_date, due_time))
    log_team(conn, project_id, 'Создание задачи через Telegram · ' + title, nick(conn, user['id']))
    conn.commit(); conn.close()
    return jsonify({"success": True, "title": title, "estimated_min": estimated_min, "id": inserted.lastrowid})

# --- API УВЕДОМЛЕНИЙ ---
@app.route("/api/notifications")
def api_notifications():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    now = app_now().isoformat(timespec='minutes')
    uid=session['user_id']
    sync_due_date_notifications(conn,uid)
    prefs=updates.prefs(conn.execute('SELECT prefs FROM users WHERE id=?',(uid,)).fetchone())
    quiet=updates.silent(prefs,app_now())
    rows=conn.execute('''SELECT * FROM notifications WHERE user_id=? AND web=1
        AND (remind_at IS NULL OR remind_at<=?) ORDER BY coalesce(remind_at,created_at) DESC,id DESC LIMIT 50''',(uid,now))
    data=[dict(r,quiet=quiet) for r in rows if r['kind']+'web' not in prefs['off'] and r['pid'] not in prefs['mute']]
    conn.close()
    return jsonify(data)


@app.post('/api/notices/<int:nid>/hide')
def hide_notice(nid):
    with closing(db.get_db_connection()) as c:
        c.execute('UPDATE notifications SET web=0 WHERE user_id=? AND (?=0 OR id=?) AND (remind_at IS NULL OR remind_at<=?)',
                  (session.get('user_id'),nid,nid,app_now().isoformat(timespec='minutes')))
        c.commit()
    return jsonify(success=True)

@app.route("/api/mark_notifications_read", methods=['POST'])
def mark_notifications_read():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    conn.execute('UPDATE notifications SET is_read = 1 WHERE user_id = ? AND (remind_at IS NULL OR remind_at<=?)', (session['user_id'],app_now().isoformat(timespec='minutes')))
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
    allowed, error = bot_api_allowed()
    if not allowed: return error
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
    def allowed(raw,kind,pid):
        p=updates.prefs({'prefs':raw})
        return not updates.silent(p,app_now()) and kind+'tg' not in p['off'] and pid not in p['mute']
    conn.create_function('delivery',3,allowed)
    due = conn.execute('''SELECT n.id, n.message, n.remind_at, n.created_at, n.target, n.kind, u.telegram_id, u.id AS recipient
                          FROM notifications n JOIN users u ON u.id = n.user_id
                          WHERE n.telegram_reminder = 1 AND n.telegram_sent = 0
                            AND (n.remind_at IS NULL OR n.remind_at <= ?)
                            AND u.telegram_id IS NOT NULL AND delivery(u.prefs,n.kind,n.pid)
                          ORDER BY COALESCE(n.remind_at, n.created_at) LIMIT 50''',
                       (app_now().isoformat(timespec='minutes'),)).fetchall()
    result=[]
    permissions={}
    for row in due:
        item=dict(row)
        target=re.fullmatch(r'/task/(\d+)(?:#.*)?',item.get('target') or '')
        if target:
            uid=item.pop('recipient')
            tid=int(target[1])
            if (uid,tid) not in permissions:
                task=get_accessible_task(conn,tid,uid)
                permissions[uid,tid]=(
                    bool(task),bool(task and task['status']!='done' and can_edit_task(conn,task,uid)))
            visible,item['can_finish']=permissions[uid,tid]
            if not visible:
                conn.execute('UPDATE notifications SET telegram_sent=1 WHERE id=?',(item['id'],))
                continue
        else:
            item.pop('recipient')
        result.append(item)
    conn.commit()
    conn.close()
    return jsonify(result)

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
                          WHERE id = ? AND telegram_reminder = 1 AND (? OR remind_at IS ?) AND user_id =
                            (SELECT id FROM users WHERE telegram_id = ?)''',
                       (notification_id, 'expected' not in data, data.get('expected'), tg_id))
    conn.commit(); conn.close()
    return jsonify({"success": cur.rowcount > 0})

@app.route("/api/search_tasks")
def api_search_tasks():
    if 'user_id' not in session: return jsonify([])
    q = request.args.get('q', '').strip()
    if not q: return jsonify([])
    conn = db.get_db_connection()
    scope_sql, scope_params = accessible_tasks_query(session['user_id'])
    tasks = conn.execute(f'''SELECT t.id,t.title,t.status,t.due_date,t.due_time,p.name AS project
        FROM tasks t LEFT JOIN projects p ON p.id=t.project_id
        WHERE t.id IN ({scope_sql}) AND t.title LIKE ? LIMIT 10''',
                         [*scope_params, f'%{q}%']).fetchall()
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
    projects_sql, projects_params = accessible_projects_query(session['user_id'])
    projects = conn.execute(projects_sql + ' ORDER BY p.project_type, p.name', projects_params).fetchall()
    personal_exists = any(p['project_type']=='personal' for p in projects)
    if not personal_exists:
        conn.execute("INSERT INTO projects (user_id, name, color, project_type, branches) VALUES (?, 'Личное', '#3b82f6', 'personal', 1)",
                     (session['user_id'],))
        conn.commit()
        projects = conn.execute(projects_sql + ' ORDER BY p.project_type, p.name', projects_params).fetchall()

    projects=[dict(p) for p in projects]
    g.prefs=updates.prefs(user)
    saved_order=g.prefs.get('project_order',[])
    positions={pid:n for n,pid in enumerate(saved_order)}
    projects.sort(key=lambda p:positions.get(p['id'],len(positions)))
    if 'counts' not in g.prefs['hide']:
        counts=dict(conn.execute(f'''SELECT project_id,count(*) FROM tasks
            WHERE project_id IN (SELECT id FROM ({projects_sql})) AND is_deleted=0 AND status!='done'
            GROUP BY project_id''',projects_params))
        for p in projects:p['pending_count']=counts.get(p['id'],0)

    current_project = get_project_access(conn, project_id, session['user_id']) if project_id else None
    if current_project and current_project['archived']:
        current_project = None
    if current_view=='tree' and not (current_project and current_project['branches']):
        current_view='board'
    assignee = request.args.get('responsible',type=int)
    if not current_project or current_project['project_type']!='team':
        assignee=None
    labels, team_labels = visible_labels(conn, current_project)
    current_label = next((l for l in labels + team_labels if l['id'] == label_id), None)
    if label_id and not current_label:
        label_id = None
    task_scope_sql, scope_params = accessible_tasks_query(session['user_id'])
    task_scope_sql += ' AND t.project_id = ?' if project_id and current_project else ''
    task_params = list(scope_params)
    if project_id:
        if current_project:
            task_params.append(project_id)
        else:
            project_id = None
            task_scope_sql, task_params = accessible_tasks_query(session['user_id'])
    if label_id:
        task_scope_sql += ' AND t.id IN (SELECT task_id FROM task_labels WHERE label_id = ?)'
        task_params.append(label_id)
    if search_query:
        task_scope_sql += ' AND (t.title LIKE ? OR t.description LIKE ?)'
        task_params.extend([f'%{search_query}%', f'%{search_query}%'])
    if assignee is not None:
        task_scope_sql, task_params = filter_responsible(task_scope_sql, task_params, assignee)
    visible_task_sql = f'''SELECT t.id FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
                           LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = ?
                           WHERE t.id IN ({task_scope_sql})'''
    visible_task_params = [session['user_id'], *task_params]
    task_query_params = [session['user_id'], *task_params]
    tasks = conn.execute(f'''SELECT t.*, (SELECT count(*) FROM comments WHERE tid=t.id) AS comments,
                                    EXISTS(SELECT 1 FROM task_assignees WHERE task_id=t.id AND user_id=pm.user_id) AS mine,
                                    p.project_type, creator.username AS creator_name, assignee.username AS assignee_name,
                                    pm.role AS member_role, pm.can_assign_tasks AS may_assign, pm.can_delete_tasks, pm.can_create_tasks,
                                    pm.can_manage_labels
                             FROM tasks t LEFT JOIN users creator ON creator.id = t.user_id
                             LEFT JOIN projects p ON p.id = t.project_id
                             LEFT JOIN users assignee ON assignee.id = t.assignee_id
                             LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = ?
                             WHERE t.id IN ({task_scope_sql}) ORDER BY t.id DESC''', task_query_params).fetchall()
    all_sessions = conn.execute(f'''SELECT s.* FROM sessions s
                                   JOIN ({visible_task_sql}) visible_tasks ON visible_tasks.id = s.task_id''',
                                visible_task_params).fetchall()
    assignments = {}
    for row in conn.execute(f'''SELECT a.task_id, u.username FROM task_assignees a
                                JOIN users u ON u.id=a.user_id
                                JOIN ({visible_task_sql}) v ON v.id=a.task_id ORDER BY u.username''',
                            visible_task_params):
        assignments.setdefault(row['task_id'], []).append(row['username'])
    all_subtasks = conn.execute(f'''SELECT s.* FROM subtasks s
                                    JOIN ({visible_task_sql}) visible_tasks ON visible_tasks.id = s.task_id''',
                                visible_task_params).fetchall()
    all_task_labels = conn.execute(f'''SELECT tl.task_id, l.* FROM task_labels tl
                                      JOIN labels l ON tl.label_id = l.id
                                      JOIN tasks tagged_task ON tagged_task.id = tl.task_id
                                      LEFT JOIN projects tagged_project ON tagged_project.id = tagged_task.project_id
                                      JOIN ({visible_task_sql}) visible_tasks ON visible_tasks.id = tl.task_id
                                      WHERE (tagged_project.project_type = 'team' AND l.project_id = tagged_project.id)
                                         OR (l.user_id = ? AND l.project_id IS NULL)''',
                                   [*visible_task_params, session['user_id']]).fetchall()

    subtasks_dict = {}
    for s in all_subtasks: subtasks_dict.setdefault(s['task_id'], []).append(s)
    labels_dict = {}
    for l in all_task_labels: labels_dict.setdefault(l['task_id'], []).append(l)

    # Build these aggregates in one pass instead of rescanning every timer
    # session and issuing a subtask query once for each task on the board.
    timer_totals = {}
    user_active_tasks = set()
    timer_now = app_now()
    for timer_session in all_sessions:
        start = datetime.datetime.fromisoformat(timer_session['started_at'])
        task_total, task_active = timer_totals.get(timer_session['task_id'], (0, False))
        if timer_session['ended_at']:
            end = datetime.datetime.fromisoformat(timer_session['ended_at'])
            task_total += int((end - start).total_seconds())
        else:
            task_total += int((timer_now - start).total_seconds())
            task_active = True
            if timer_session['user_id'] == session['user_id']:
                user_active_tasks.add(timer_session['task_id'])
        timer_totals[timer_session['task_id']] = (task_total, task_active)
    
    processed_tasks = []
    stats = {'total': len(tasks), 'in_progress': 0, 'done': 0, 'overdue': 0}
    today = app_now().date().isoformat()
    for task in tasks:
        total_seconds, is_active = timer_totals.get(task['id'], (0, False))
        task_subtasks = subtasks_dict.get(task['id'], [])
        progress = (int(sum(1 for subtask in task_subtasks if subtask['is_done']) / len(task_subtasks) * 100)
                    if task_subtasks else None)
        is_overdue = False
        if task['due_date'] and task['status'] != 'done' and (task['due_date'] < today or task['due_date']==today and task['due_time'] and task['due_time']<=app_now().strftime('%H:%M')): is_overdue = True
        if task['status'] == 'in_progress': stats['in_progress'] += 1
        if task['status'] == 'done': stats['done'] += 1
        if is_overdue: stats['overdue'] += 1
            
        processed_tasks.append({
            'comments':task['comments'],'mine':task['mine'],'completed':task['completed'],'team_pin':task['team_pin'],
            'can_assign':task['project_type']=='team' and (task['member_role']=='owner' or task['may_assign']),
            'id': task['id'], 'title': task['title'], 'estimated_min': task['estimated_min'],
            'project_id': task['project_id'], 'priority': task['priority'], 'due_date': task['due_date'],
            'due_time': task['due_time'],
            'is_overdue': is_overdue, 'total_seconds': total_seconds, 'is_active': is_active,
            'manual_minutes': task['manual_minutes'],
            'status': task['status'], 'description': task['description'],
            'labels': labels_dict.get(task['id'], []), 'subtasks': task_subtasks,
            'progress': progress, 'creator_name': task['creator_name'],
            'assignees': assignments.get(task['id'], []),
            'project_type': task['project_type'],
            'can_manage': (task['project_type'] == 'team' and
                           (task['member_role'] == 'owner' or bool(task['can_delete_tasks']))) or
                          (task['project_type'] != 'team' and task['user_id'] == session['user_id']),
            'can_edit': (task['project_type'] == 'team' and
                         (task['member_role'] == 'owner' or bool(task['can_create_tasks']))) or
                        (task['project_type'] != 'team' and task['user_id'] == session['user_id']),
            'can_manage_labels': (task['project_type'] == 'team' and
                                  (task['member_role'] == 'owner' or bool(task['can_manage_labels']))),
            'is_user_active': task['id'] in user_active_tasks
        })

    updates.decorate(conn,processed_tasks,session['user_id'])
    home=updates.dashboard(conn,session['user_id'],processed_tasks,app_now()) if current_view=='today' else None
    graphs = {}
    enabled = {p['id'] for p in projects if p['branches'] or p['dependencies']}
    visible = {t['id']:t for t in processed_tasks}
    for t in processed_tasks:
        pid = t['project_id']
        if pid not in enabled: continue
        if pid not in graphs: graphs[pid] = workflow.Graph(conn,pid)
        graph = graphs[pid]
        t.update(graph.info(t['id']))
        if current_view=='tree':
            t['needs'] = [j for j in graph.needs[t['id']] if j in visible]
            t['linked'] = bool(graph.blocks[t['id']] or graph.needs[t['id']])
        t['parent_title'] = graph.nodes[t['parent']]['title'] if t['parent'] else None
        t['nested'] = t['parent'] in visible
        t['children'] = [visible[c] for c in graph.children[t['id']] if c in visible]
    project_access = current_project
    project_members = []
    if project_access and project_access['project_type'] == 'team':
        project_members = conn.execute('''SELECT u.id, u.username, pm.role, pm.can_create_tasks,
                                                pm.can_assign_tasks
                                         FROM project_members pm JOIN users u ON u.id = pm.user_id
                                         WHERE pm.project_id = ? ORDER BY pm.role = 'owner' DESC, u.username''',
                                       (project_id,)).fetchall()
    pending_invites = conn.execute('''SELECT COUNT(*) FROM project_invitations
                                      WHERE invited_user_id = ? AND status = 'pending' ''',
                                   (session['user_id'],)).fetchone()[0]
    conn.close()
    
    board = {'todo': [], 'in_progress': [], 'review': [], 'done': []}
    for t in processed_tasks:
        board[t['status'] if t['status'] in ALLOWED_STATUSES else 'todo'].append(t)

    return render_template('index.html', walk_tasks=workflow.walk_tasks, home=home, board=board, all_tasks=processed_tasks, projects=projects, 
                           current_project=current_project, current_label=current_label, current_view=current_view, 
                           search_query=search_query, all_labels=labels, team_labels=team_labels, stats=stats, user_settings=user,
                           project_access=project_access, project_members=project_members, responsible=assignee,
                           pending_invites=pending_invites, team_color_palette=TEAM_COLOR_PALETTE)

@app.route("/trash")
def trash():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    scope_sql, scope_params = accessible_tasks_query(session['user_id'], include_deleted=True)
    tasks = conn.execute(f'''SELECT t.*, creator.username AS creator_name, p.project_type,
                                    CASE WHEN (p.project_type = 'team' AND (pm.role = 'owner' OR pm.can_delete_tasks = 1))
                                         OR ((p.project_type IS NULL OR p.project_type != 'team') AND t.user_id = ?)
                                         THEN 1 ELSE 0 END AS can_manage,
                                    pm.role AS member_role
                             FROM tasks t LEFT JOIN users creator ON creator.id = t.user_id
                             LEFT JOIN projects p ON p.id = t.project_id
                             LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = ?
                             WHERE t.is_deleted = 1 AND t.id IN ({scope_sql}) ORDER BY t.id DESC''',
                         [session['user_id'], session['user_id'], *scope_params]).fetchall()
    conn.close()
    return render_template('trash.html', tasks=tasks)

@app.route("/add_project", methods=['POST'])
def add_project():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('INSERT INTO projects (user_id, name, color, branches) VALUES (?, ?, ?, 1)', 
                 (session['user_id'], request.form['project_name'], request.form.get('project_color', '#3b82f6')))
    conn.commit(); conn.close()
    return redirect(url_for('index'))

@app.route('/teams/new', methods=['GET', 'POST'])
def create_team_project():
    if 'user_id' not in session: return redirect(url_for('login'))
    if request.method == 'POST':
        name = request.form.get('project_name', '').strip()
        if not name:
            flash('Укажи название командного проекта')
            return redirect(url_for('create_team_project'))
        conn = db.get_db_connection()
        color = request.form.get('project_color', TEAM_COLOR_PALETTE[0])
        if color not in TEAM_COLOR_PALETTE:
            color = TEAM_COLOR_PALETTE[0]
        cur = conn.execute('''INSERT INTO projects (user_id, name, color, project_type, branches)
                              VALUES (?, ?, ?, 'team', 1)''',
                           (session['user_id'], name, color))
        conn.execute('''INSERT INTO project_members
                        (project_id, user_id, role, can_create_tasks, can_assign_tasks,
                         can_delete_tasks, can_invite_members, can_post_messages,
                         can_remove_members, can_manage_labels, role_name)
                        VALUES (?, ?, 'owner', 1, 1, 1, 1, 1, 1, 1, 'Владелец')''',
                     (cur.lastrowid, session['user_id']))
        conn.execute("INSERT INTO project_roles (project_id, name, is_default) VALUES (?, 'Наблюдатель', 1)",
                     (cur.lastrowid,))
        log_team(conn, cur.lastrowid, "Проект создан")
        conn.commit(); conn.close()
        return redirect(url_for('team_project', project_id=cur.lastrowid))
    return render_template('team_new.html', team_color_palette=TEAM_COLOR_PALETTE)

def team_stats(conn, pid):
    period = request.args.get('period','all')
    if period not in ('7','30','all'):
        period = 'all'
    now = app_now()
    start = '' if period=='all' else (now.date()-datetime.timedelta(days=int(period)-1)).isoformat()
    rows = conn.execute("""SELECT u.id, u.username,
            count(CASE WHEN t.status='todo' THEN 1 END) AS todo,
            count(CASE WHEN t.status IN ('in_progress','review') THEN 1 END) AS active,
            count(CASE WHEN t.status='done' AND coalesce(t.completed,'')>=? THEN 1 END) AS done,
            count(CASE WHEN t.status!='done' AND t.due_date!='' AND
                t.due_date||'T'||coalesce(nullif(t.due_time,''),'23:59')<? THEN 1 END) AS late,
            sum(CASE WHEN t.status!='done' THEN coalesce(t.estimated_min,0) ELSE 0 END) AS minutes
        FROM project_members m JOIN users u ON u.id=m.user_id
        LEFT JOIN task_assignees a ON a.user_id=m.user_id
        LEFT JOIN tasks t ON t.id=a.task_id AND t.project_id=m.project_id AND t.is_deleted=0
        WHERE m.project_id=? GROUP BY u.id ORDER BY u.username COLLATE NOCASE""",
        (start,now.isoformat(timespec='minutes'),pid)).fetchall()
    return rows,period


def may_invite(p):
    return p and p['project_type']=='team' and not p['archived'] and (p['role']=='owner' or p['can_invite_members'])


@app.post('/team/<int:pid>/link')
def invitation_link(pid):
    uid=session.get('user_id')
    if not uid: abort(401)
    with closing(db.get_db_connection()) as c:
        c.execute('BEGIN IMMEDIATE')
        if not may_invite(get_project_access(c,pid,uid)): abort(403)
        code = secrets.token_urlsafe(24) if request.form.get('action')=='create' else None
        c.execute('UPDATE projects SET join_code=?,join_until=?,join_author=? WHERE id=?',
                  (code,int(time.time())+604800 if code else 0,uid,pid))
        c.commit()
    return redirect(url_for('team_project',project_id=pid,_anchor='members'))


@app.route('/join/<code>',methods=['GET','POST'])
def join_team(code):
    with closing(db.get_db_connection()) as c:
        if request.method=='POST': c.execute('BEGIN IMMEDIATE')
        p=c.execute('SELECT id,name,join_author FROM projects WHERE join_code=? AND join_until>?',
                    (code,int(time.time()))).fetchone()
        if not p or not may_invite(get_project_access(c,p['id'],p['join_author'])):
            return render_template('join.html',project=None),410
        if not session.get('user_id'):
            session['joining']=code
            return redirect(url_for('login'))
        uid,pid=session['user_id'],p['id']
        if get_project_access(c,pid,uid):
            return redirect(url_for('index',project_id=pid))
        if request.method=='GET':
            return render_template('join.html',project=p)
        c.execute("""INSERT INTO project_members (project_id,user_id,role,role_name,can_create_tasks,
            can_assign_tasks,can_delete_tasks,can_invite_members,can_post_messages,can_remove_members,
            can_manage_labels,can_structure,can_mute) VALUES (?,?,'member','Наблюдатель',0,0,0,0,0,0,0,0,0)""",(pid,uid))
        sync_chat_roles(c,pid)
        c.execute("UPDATE project_invitations SET status='accepted' WHERE project_id=? AND invited_user_id=? AND status='pending'",(pid,uid))
        log_team(c,pid,'Вступление по ссылке')
        c.commit()
    return redirect(url_for('index',project_id=pid))


@app.post('/team/<int:pid>/messages/<int:mid>/pin')
def pin_message(pid,mid):
    if not session.get('user_id'): abort(401)
    with closing(db.get_db_connection()) as c:
        c.execute('BEGIN IMMEDIATE')
        p=get_project_access(c,pid,session['user_id'])
        if not p or p['archived'] or p['project_type']!='team' or p['role']!='owner': abort(403)
        if not c.execute('UPDATE project_messages SET pinned=1-pinned WHERE id=? AND project_id=?',(mid,pid)).rowcount:
            abort(404)
        c.commit()
    return jsonify(success=True)


@app.route('/team/<int:project_id>')
def team_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team':
        conn.close()
        return 'Командный проект не найден', 404
    members = conn.execute('''SELECT u.id, u.username, pm.role, pm.role_name,
                                    pm.can_create_tasks, pm.can_assign_tasks, pm.can_delete_tasks,
                                    pm.can_invite_members, pm.can_post_messages,
                                    pm.can_remove_members, pm.can_manage_labels, pm.can_mute, pm.can_structure, pm.last_post, pm.muted_until, pm.joined_at
                             FROM project_members pm JOIN users u ON u.id = pm.user_id
                             WHERE pm.project_id = ? ORDER BY pm.role = 'owner' DESC, u.username''',
                           (project_id,)).fetchall()
    invitations = conn.execute('''SELECT i.id, u.username, i.created_at FROM project_invitations i
                                  JOIN users u ON u.id = i.invited_user_id
                                  WHERE i.project_id = ? AND i.status = 'pending'
                                  ORDER BY i.created_at DESC''', (project_id,)).fetchall()
    roles = conn.execute('''SELECT * FROM project_roles WHERE project_id = ? ORDER BY is_default DESC, name''',
                         (project_id,)).fetchall()
    team_labels = conn.execute('SELECT * FROM labels WHERE project_id = ? ORDER BY name', (project_id,)).fetchall()
    events = conn.execute('''SELECT * FROM team_events WHERE project_id=? AND
        (action LIKE '%роль%' OR action LIKE '%роли%' OR action LIKE 'Роль %' OR action LIKE 'Мут%'
        OR action LIKE 'Исключение%' OR action LIKE 'Вступление%' OR action LIKE 'Передача%'
        OR action LIKE 'Выход%' OR action LIKE 'Архивация%' OR action LIKE 'Восстановление проекта%'
        OR action LIKE 'Изменены настройки%' OR action LIKE 'Настройки проекта%' OR action LIKE 'Проект создан%'
        OR action LIKE 'Запуск до%' OR action LIKE 'Приглашение для%') ORDER BY id DESC LIMIT 100''',
                          (project_id,)).fetchall()
    workload, period = team_stats(conn,project_id)
    conn.close()
    return render_template('team_project.html', workload=workload, period=period, project=access, members=members, events=events, now=int(time.time()),
                           invitations=invitations, roles=roles, groups=workflow.GROUPS, presets=workflow.PRESETS, palette=TEAM_COLOR_PALETTE, team_labels=team_labels,
                           is_owner=access['role'] == 'owner', can_invite=bool(access['can_invite_members']),
                           can_post_messages=workflow.can_post(access),
                           can_remove_members=bool(access['can_remove_members'] or access['role'] == 'owner'),
                           can_manage_labels=bool(access['can_manage_labels'] or access['role'] == 'owner'))

@app.post('/team/<int:project_id>/member/<int:uid>/mute')
def mute_member(project_id, uid):
    if 'user_id' not in session: return redirect(url_for('login'))
    minutes = request.form.get('duration', type=int)
    if minutes == -1:
        minutes = request.form.get('custom', type=int)
        if not minutes or minutes < 1: return 'Укажи длительность', 400
    if minutes is None or not 0 <= minutes <= 525600: return 'Некорректное время', 400
    conn = db.get_db_connection()
    conn.execute('BEGIN IMMEDIATE')
    access = get_project_access(conn, project_id, session['user_id'])
    target = get_project_access(conn, project_id, uid)
    if (not access or access['project_type'] != 'team' or access['archived'] or not target
            or uid == session['user_id'] or target['role'] == 'owner'
            or not (access['role'] == 'owner' or access['can_mute'])):
        conn.close(); return 'Недостаточно прав', 403
    until = int(time.time()) + minutes * 60 if minutes else 0
    conn.execute('UPDATE project_members SET muted_until=? WHERE project_id=? AND user_id=?',
                 (until, project_id, uid))
    name = nick(conn, uid)
    log_team(conn, project_id, f'Мут для @{name} на {minutes} мин' if minutes else f'Мут снят с @{name}')
    conn.commit(); conn.close()
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))


MENTION = re.compile(r'(?<![\w@])@([A-Za-z][A-Za-z0-9_]{2,23})(?!\w)')


def roster(conn, pid):
    return {r['username'].lower(): dict(r) for r in conn.execute(
        'SELECT u.username,u.id FROM users u JOIN project_members m ON m.user_id=u.id WHERE m.project_id=?', (pid,))}


def highlight(body, people):
    parts, last = [], 0
    for match in MENTION.finditer(body):
        if match[1].lower() in people:
            parts.extend([escape(body[last:match.start()]), Markup('<strong class="mention">{}</strong>').format(match[0])])
            last = match.end()
    return Markup('').join(parts + [escape(body[last:])])


@app.get('/team/<int:project_id>/history')
def team_history(project_id):
    if 'user_id' not in session: return '', 401
    before = request.args.get('before', type=int)
    if before is None: before = 9223372036854775807
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team':
        conn.close(); return '', 403
    rows = conn.execute('''SELECT m.*, u.username, q.body AS quote, author.username AS quoted_user FROM project_messages m
                           LEFT JOIN project_messages q ON q.id=m.reply_to AND q.project_id=m.project_id
                           LEFT JOIN users author ON author.id=q.user_id
                           JOIN users u ON u.id=m.user_id WHERE m.project_id=? AND m.id<?
                           ORDER BY m.id DESC LIMIT 50''', (project_id, before)).fetchall()
    people = roster(conn, project_id) if access['allow_mentions'] else {}
    mentioned = {r[0] for r in conn.execute('''SELECT m.id FROM project_messages m JOIN mentions x
                    ON x.message_id=m.id WHERE x.user_id=? AND m.project_id=? AND m.id<? ORDER BY m.id DESC LIMIT 50''',
                    (session['user_id'], project_id, before))}
    rows = [dict(row, formatted=highlight(row['body'], people), mentioned=row['id'] in mentioned) for row in rows]
    remaining = max(0, max(access['muted_until'], access['last_post'] + access['slow']) - int(time.time())) if access['role'] != 'owner' else 0
    pins = [dict(r) for r in conn.execute('''SELECT m.id,m.body,u.username FROM project_messages m
             JOIN users u ON u.id=m.user_id WHERE project_id=? AND pinned=1 ORDER BY m.id DESC''',(project_id,))]
    conn.close()
    html = render_template('team_messages.html', messages=rows[::-1], project=access, can_reply=workflow.can_post(access),
                           is_owner=access['role'] == 'owner')
    return jsonify(html=html, pins=pins, owner=access['role']=='owner', muted=remaining, people=[p['username'] for p in people.values()], can_post=workflow.can_post(access),
                   ids=[row['id'] for row in rows], before=rows[-1]['id'] if len(rows) == 50 else None)


@app.route('/api/team_messages')
def api_team_messages():
    if 'user_id' not in session:
        return jsonify({"messages": [], "unread_count": 0}), 401
    user_id = session['user_id']
    conn = db.get_db_connection()
    unread_count = conn.execute('''SELECT COUNT(*) FROM project_messages m
                                   JOIN project_members pm ON pm.project_id = m.project_id AND pm.user_id = ?
                                   WHERE m.user_id != ? AND m.project_id IN (SELECT id FROM projects WHERE archived=0) AND NOT EXISTS (
                                       SELECT 1 FROM project_message_reads r
                                       WHERE r.message_id = m.id AND r.user_id = ?
                                   )''', (user_id, user_id, user_id)).fetchone()[0]
    messages = conn.execute('''SELECT m.id, m.project_id, p.name AS project_name, m.user_id,
                                      u.username, m.body, m.created_at,
                                      EXISTS(SELECT 1 FROM mentions x WHERE x.message_id=m.id AND x.user_id=pm.user_id) AS mentioned,
                                      CASE WHEN r.message_id IS NULL THEN 0 ELSE 1 END AS is_read
                               FROM project_messages m
                               JOIN projects p ON p.id = m.project_id
                               JOIN project_members pm ON pm.project_id = m.project_id AND pm.user_id = ?
                               JOIN users u ON u.id = m.user_id
                               LEFT JOIN project_message_reads r ON r.message_id = m.id AND r.user_id = ?
                               WHERE m.user_id != ? AND p.archived=0
                               ORDER BY m.id DESC LIMIT 50''',
                            (user_id, user_id, user_id)).fetchall()
    ping = conn.execute('''SELECT 1 FROM mentions x JOIN project_messages m ON m.id=x.message_id
                           JOIN project_members pm ON pm.project_id=m.project_id AND pm.user_id=x.user_id
                           JOIN projects p ON p.id=m.project_id AND p.archived=0
                           WHERE x.user_id=? AND m.user_id!=x.user_id AND NOT EXISTS
                           (SELECT 1 FROM project_message_reads r WHERE r.message_id=x.message_id AND r.user_id=x.user_id)
                           LIMIT 1''',(user_id,)).fetchone()
    conn.close()
    return jsonify({"messages": [dict(row) for row in messages], "unread_count": unread_count, "ping": bool(ping)})

@app.route('/api/team_messages/<int:message_id>/read', methods=['POST'])
def read_team_message(message_id):
    if 'user_id' not in session:
        return jsonify({"success": False}), 401
    conn = db.get_db_connection()
    visible = conn.execute('''SELECT m.id FROM project_messages m JOIN project_members pm
                              ON pm.project_id = m.project_id AND pm.user_id = ?
                              WHERE m.id = ? AND m.user_id != ?''',
                           (session['user_id'], message_id, session['user_id'])).fetchone()
    if not visible:
        conn.close()
        return jsonify({"success": False}), 404
    conn.execute('INSERT OR IGNORE INTO project_message_reads (message_id, user_id, read_at) VALUES (?, ?, ?)',
                 (message_id, session['user_id'], app_now().isoformat(timespec='minutes')))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route('/api/team_messages/read_all', methods=['POST'])
def read_all_team_messages():
    if 'user_id' not in session:
        return jsonify({"success": False}), 401
    user_id = session['user_id']
    conn = db.get_db_connection()
    ids = request.form.getlist('seen', type=int)[:50]
    if 'seen' in request.form and not ids:
        conn.close(); return jsonify(success=False), 400
    condition = ' AND m.id IN (' + ','.join('?' for _ in ids) + ')' if ids else ''
    conn.execute('''INSERT OR IGNORE INTO project_message_reads (message_id, user_id, read_at)
                    SELECT m.id, ?, ? FROM project_messages m
                    JOIN project_members pm ON pm.project_id = m.project_id AND pm.user_id = ?
                    WHERE m.user_id != ? AND m.project_id IN (SELECT id FROM projects WHERE archived=0)''' + condition,
                 (user_id, app_now().isoformat(timespec='minutes'), user_id, user_id, *ids))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route('/team/<int:project_id>/invite', methods=['POST'])
def invite_to_team(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or not (access['role'] == 'owner' or access['can_invite_members']):
        conn.close()
        return 'Нет прав приглашать участников', 403
    username = request.form.get('username', '').strip()
    invitee = conn.execute('SELECT id FROM users WHERE username = ? COLLATE NOCASE', (username,)).fetchone()
    if not invitee:
        conn.close(); flash('Пользователь с таким логином не найден')
        return redirect(url_for('team_project', project_id=project_id, _anchor='members'))
    if conn.execute('SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?',
                    (project_id, invitee['id'])).fetchone():
        conn.close(); flash('Этот пользователь уже в команде')
        return redirect(url_for('team_project', project_id=project_id, _anchor='members'))
    conn.execute('''INSERT INTO project_invitations (project_id, invited_user_id, invited_by, status)
                    VALUES (?, ?, ?, 'pending')
                    ON CONFLICT(project_id, invited_user_id) DO UPDATE SET
                      invited_by = excluded.invited_by, status = 'pending', created_at = CURRENT_TIMESTAMP''',
                 (project_id, invitee['id'], session['user_id']))
    updates.notify(conn,invitee['id'],'invite','Приглашение · '+access['name'],app_now().isoformat(),project_id,target='/team-invitations')
    log_team(conn, project_id, f"Приглашение для @{username}")
    conn.commit(); conn.close()
    flash(f'Приглашение отправлено пользователю {username}')
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))

@app.route('/team-invitations')
def team_invitations():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    invitations = conn.execute('''SELECT i.id, i.created_at, p.name AS project_name,
                                         p.color, u.username AS inviter_name
                                  FROM project_invitations i
                                  JOIN projects p ON p.id = i.project_id
                                  JOIN users u ON u.id = i.invited_by
                                  WHERE i.invited_user_id = ? AND i.status = 'pending'
                                  ORDER BY i.created_at DESC''', (session['user_id'],)).fetchall()
    conn.close()
    return render_template('team_invitations.html', invitations=invitations)

@app.route('/team-invitations/<int:invitation_id>/<string:action>', methods=['POST'])
def answer_team_invitation(invitation_id, action):
    if 'user_id' not in session: return redirect(url_for('login'))
    if action not in {'accept', 'decline'}: return 'Некорректный ответ', 400
    conn = db.get_db_connection()
    invite = conn.execute('''SELECT i.*, p.name FROM project_invitations i
                             JOIN projects p ON p.id = i.project_id
                             WHERE i.id = ? AND i.invited_user_id = ? AND i.status = 'pending' ''',
                          (invitation_id, session['user_id'])).fetchone()
    if not invite:
        conn.close(); return 'Приглашение не найдено', 404
    if action == 'accept':
        conn.execute('''INSERT OR IGNORE INTO project_members
                        (project_id, user_id, role, role_name, can_create_tasks, can_assign_tasks,
                         can_delete_tasks, can_invite_members, can_post_messages)
                        VALUES (?, ?, 'member', 'Наблюдатель', 0, 0, 0, 0, 0)''',
                     (invite['project_id'], session['user_id']))
    if action == 'accept': sync_chat_roles(conn, invite['project_id'])
    conn.execute('UPDATE project_invitations SET status = ? WHERE id = ?',
                 ('accepted' if action == 'accept' else 'declined', invitation_id))
    log_team(conn, invite['project_id'], 'Вступление в команду' if action == 'accept' else 'Приглашение отклонено')
    conn.commit(); conn.close()
    flash('Ты присоединился к команде' if action == 'accept' else 'Приглашение отклонено')
    return redirect(url_for('index'))

@app.route('/team/<int:project_id>/member/<int:member_id>/permissions', methods=['POST'])
def update_team_member_permissions(project_id, member_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or access['role'] != 'owner':
        conn.close(); return 'Только владелец может менять права', 403
    role = conn.execute('SELECT * FROM project_roles WHERE id = ? AND project_id = ?',
                        (request.form.get('role_id', type=int), project_id)).fetchone()
    if not role:
        conn.close(); flash('Выбранная роль не найдена')
        return redirect(url_for('team_project', project_id=project_id, _anchor='members'))
    updated = conn.execute('''UPDATE project_members SET role_name = ?, can_create_tasks = ?, can_assign_tasks = ?,
                    can_delete_tasks = ?, can_invite_members = ?, can_post_messages = ?,
                    can_remove_members = ?, can_manage_labels = ?, can_mute = ?, can_structure = ?
                    WHERE project_id = ? AND user_id = ? AND role != 'owner' ''',
                 (role['name'], role['can_create_tasks'], role['can_assign_tasks'],
                  role['can_delete_tasks'], role['can_invite_members'], role['can_post_messages'],
                  role['can_remove_members'], role['can_manage_labels'], role['can_mute'], role['can_structure'],
                  project_id, member_id))
    if not updated.rowcount:
        conn.close(); return 'Участник не найден', 404
    updates.notify(conn,member_id,'role','Новая роль · '+role['name']+' · '+access['name'],app_now().isoformat(),project_id,target=f'/team/{project_id}')
    log_team(conn, project_id, f"Роль @{nick(conn, member_id)} → {role['name']}")
    conn.commit(); conn.close()
    flash('Права участника обновлены')
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))

def sync_chat_roles(conn,pid):
    conn.execute('''UPDATE project_members SET can_post_messages=EXISTS(
        SELECT 1 FROM project_roles WHERE project_id=? AND name=project_members.role_name AND can_post_messages=1)
        WHERE project_id=? AND role!='owner' ''',(pid,pid))


@app.route('/project/<int:pid>/options', methods=['GET','POST'])
def project_options(pid):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    try:
        if request.method=='POST': conn.execute('BEGIN IMMEDIATE')
        p = get_project_access(conn,pid,session['user_id'])
        if not p or p['role']!='owner' or p['archived']: return 'Нет доступа',403
        team = p['project_type']=='team'
        if request.method=='GET':
            if team: return redirect(url_for('team_project',project_id=pid))
            return render_template('personal_options.html',project=p)
        f = request.form
        if team and f.get('section')=='chat':
            mode, slow = f.get('mode'), f.get('slow',type=int)
            if mode not in ('all','roles','owner') or slow not in (0,10,30,60): return 'Проверь настройки',400
            conn.execute('UPDATE projects SET chat_mode=?,slow=?,allow_mentions=?,own_delete=? WHERE id=?',
                         (mode,slow,'allow_mentions' in f,'own_delete' in f,pid))
            if mode=='roles':
                ids = f.getlist('roles',type=int)
                if not ids:
                    flash('Выбери хотя бы одну роль')
                    return redirect(url_for('team_project',project_id=pid))
                conn.execute('UPDATE project_roles SET can_post_messages=0 WHERE project_id=?',(pid,))
                conn.executemany('UPDATE project_roles SET can_post_messages=1 WHERE project_id=? AND id=?',[(pid,i) for i in ids])
                sync_chat_roles(conn,pid)
            log_team(conn,pid,'Изменены настройки чата')
        elif f.get('section')=='structure':
            before = workflow.Graph(conn,pid)
            conn.execute('UPDATE projects SET branches=?,dependencies=? WHERE id=?',
                         ('branches' in f,'dependencies' in f,pid))
            before.reconcile(conn,app_now().isoformat(),log_team)
            log_team(conn,pid,'Изменены настройки веток и зависимостей')
        else: return 'Неизвестный раздел',400
        conn.commit()
        flash('Настройки сохранены')
        return redirect(url_for('team_project',project_id=pid) if team else url_for('index',project_id=pid))
    finally:
        conn.close()


@app.route('/team/<int:project_id>/roles', methods=['POST'])
def create_team_role(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or access['role'] != 'owner':
        conn.close(); return 'Только владелец может создавать роли', 403
    name = request.form.get('role_name', '').strip()
    if not name or len(name) > 40:
        conn.close(); flash('Название роли должно содержать от 1 до 40 символов')
        return redirect(url_for('team_project', project_id=project_id, _anchor='members'))
    rid = request.form.get('id', type=int)
    roles = conn.execute('SELECT * FROM project_roles WHERE project_id=?',(project_id,)).fetchall()
    old = next((r for r in roles if r['id']==rid),None)
    if rid and (not old or old['is_default']):
        conn.close(); return 'Роль недоступна',403
    if name.casefold()=='владелец' or any(r['id']!=rid and r['name'].casefold()==name.casefold() for r in roles):
        flash('Это имя роли уже занято')
    else:
        rights = workflow.RIGHTS
        values = [int(k in request.form) for k in rights]
        if not (access['branches'] or access['dependencies']):
            values[rights.index('can_structure')] = old['can_structure'] if old else 0
        fields = ','.join(k+'=?' for k in rights)
        if old:
            conn.execute(f'UPDATE project_roles SET name=?,{fields} WHERE id=?',(name,*values,rid))
            conn.execute(f"UPDATE project_members SET role_name=?,{fields} WHERE project_id=? AND role_name=? AND role!='owner'",
                         (name,*values,project_id,old['name']))
        else:
            conn.execute(f"INSERT INTO project_roles(project_id,name,{','.join(rights)}) VALUES (?,?{',?'*len(rights)})",
                         (project_id,name,*values))
        log_team(conn,project_id,('Изменение' if old else 'Создание')+' роли · '+name)
        conn.commit(); flash('Роль сохранена')
    conn.close()
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))

@app.route('/team/<int:project_id>/roles/<int:role_id>/delete', methods=['POST'])
def delete_team_role(project_id, role_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    role = conn.execute('SELECT * FROM project_roles WHERE id = ? AND project_id = ?',
                        (role_id, project_id)).fetchone()
    if not access or access['role'] != 'owner' or not role or role['is_default']:
        conn.close(); return 'Недостаточно прав', 403
    default_role = conn.execute('SELECT * FROM project_roles WHERE project_id = ? AND is_default = 1',
                                (project_id,)).fetchone()
    conn.execute('''UPDATE project_members SET role_name = ?, can_create_tasks = ?, can_assign_tasks = ?,
                    can_delete_tasks = ?, can_invite_members = ?, can_post_messages = ?,
                    can_remove_members = ?, can_manage_labels = ?, can_mute = ?, can_structure = ?
                    WHERE project_id = ? AND role_name = ? AND role != 'owner' ''',
                 (default_role['name'], default_role['can_create_tasks'], default_role['can_assign_tasks'],
                  default_role['can_delete_tasks'], default_role['can_invite_members'],
                  default_role['can_post_messages'], default_role['can_remove_members'],
                  default_role['can_manage_labels'], default_role['can_mute'], 0, project_id, role['name']))
    conn.execute('DELETE FROM project_roles WHERE id = ?', (role_id,))
    log_team(conn, project_id, f"Удаление роли «{role['name']}»")
    conn.commit(); conn.close()
    flash('Роль удалена; назначенным участникам выданы права роли по умолчанию')
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))

@app.route('/team/<int:project_id>/rename', methods=['POST'])
def rename_team_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    name = request.form.get('project_name', '').strip()
    if not name or len(name) > 80:
        flash('Название должно содержать от 1 до 80 символов')
        return redirect(url_for('team_project', project_id=project_id))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or access['role'] != 'owner':
        conn.close(); return 'Только владелец может переименовать проект', 403
    color = request.form.get('project_color')
    if 'summary' in request.form:
        conn.execute('UPDATE projects SET summary=? WHERE id=?',(request.form['summary'].strip()[:1000],project_id))
    conn.execute('UPDATE projects SET name=?, color=? WHERE id=?',
                 (name, color if color in TEAM_COLOR_PALETTE else access['color'], project_id))
    log_team(conn, project_id, f"Настройки проекта «{name}» обновлены")
    conn.commit(); conn.close()
    flash('Настройки проекта сохранены')
    return redirect(url_for('team_project', project_id=project_id))

@app.route('/team/<int:project_id>/messages', methods=['POST'])
def post_team_message(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    body = request.form.get('body', '').strip()
    conn = db.get_db_connection()
    conn.execute('BEGIN IMMEDIATE')
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team':
        conn.close(); return 'Командный проект не найден', 404
    if not workflow.can_post(access):
        conn.close(); return 'Нет прав отправлять сообщения', 403
    if access['role'] != 'owner' and access['muted_until'] > time.time():
        conn.close(); return jsonify(success=False, muted=access['muted_until']-int(time.time())), 403
    if not body or len(body) > 1200:
        conn.close(); return jsonify(success=False), 400
    now = int(time.time())
    wait = access['last_post'] + access['slow'] - now
    if access['role'] != 'owner' and wait > 0:
        conn.close(); return jsonify(success=False, muted=wait), 429
    conn.execute('UPDATE project_members SET last_post=? WHERE project_id=? AND user_id=?',
                 (now,project_id,session['user_id']))
    reply_id=request.form.get('reply_to',type=int)
    if reply_id is not None and not conn.execute('SELECT 1 FROM project_messages WHERE project_id=? AND id=?',
                                                  (project_id,reply_id)).fetchone():
        conn.close()
        return jsonify(success=False),400
    sent = conn.execute('INSERT INTO project_messages (project_id, user_id, body, created_at,reply_to) VALUES (?, ?, ?, ?, ?)',
                 (project_id, session['user_id'], body, app_now().isoformat(timespec='minutes'),reply_id))
    names = {m[1].lower() for m in MENTION.finditer(body)}
    if names:
        people = roster(conn, project_id) if access['allow_mentions'] else {}
        for n in names & people.keys():
            updates.notify(conn,people[n]['id'],'mention','Упоминание в чате · '+access['name'],app_now().isoformat(),project_id,target=f'/?project_id={project_id}#chat-{project_id}')
        conn.executemany('INSERT INTO mentions VALUES (?,?)',
                         [(sent.lastrowid,people[n]['id']) for n in names if n in people])
    conn.commit(); conn.close()
    if request.accept_mimetypes.best == 'application/json': return jsonify(success=True)
    return redirect(url_for('index', project_id=project_id, _anchor=f'chat-{project_id}'))

@app.route('/team/<int:project_id>/task/<int:task_id>/assign', methods=['POST'])
def assign_team_task(project_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not access or access['project_type'] != 'team' or not task or task['project_id'] != project_id:
        conn.close(); return 'Командная задача не найдена', 404
    if access['archived'] or not (access['role'] == 'owner' or access['can_assign_tasks']):
        conn.close(); return 'Нет прав назначать ответственных', 403
    ids = requested_assignees(conn, project_id)
    if ids is None:
        conn.close(); return 'Выбери участников проекта', 400
    set_assignees(conn, task_id, ids)
    log_team(conn, project_id, f"Ответственные · {task['title']} → " + (', '.join(nick(conn,u) for u in ids) or 'никто'))
    conn.commit(); conn.close()
    flash('Ответственный обновлён')
    if request.form.get('quick'):return redirect(request.referrer or url_for('index'))
    return redirect(url_for('task_detail', task_id=task_id))

@app.route('/team/<int:project_id>/messages/<int:message_id>/delete', methods=['POST'])
def delete_team_message(project_id, message_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    message = conn.execute('SELECT * FROM project_messages WHERE id = ? AND project_id = ?',
                           (message_id, project_id)).fetchone()
    if not access or not message or not (access['role'] == 'owner' or (access['own_delete'] and message['user_id'] == session['user_id'])):
        conn.close(); return 'Недостаточно прав', 403
    conn.execute('DELETE FROM project_message_reads WHERE message_id=?', (message_id,))
    conn.execute('DELETE FROM project_messages WHERE id = ?', (message_id,))
    log_team(conn, project_id, 'Удаление сообщения · @' + nick(conn, message['user_id']))
    conn.commit(); conn.close()
    if request.accept_mimetypes.best == 'application/json': return jsonify(success=True)
    return redirect(url_for('index', project_id=project_id, _anchor=f'chat-{project_id}'))

@app.route('/team/<int:project_id>/labels', methods=['POST'])
def create_team_label(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    name = request.form.get('label_name', '').strip()
    color = request.form.get('label_color', '#6366f1')
    if not name or len(name) > 30 or not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        flash('Укажи название метки (до 30 символов) и корректный цвет')
        return redirect(url_for('team_project', project_id=project_id) + '#team-labels')
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or not (access['role'] == 'owner' or access['can_manage_labels']):
        conn.close(); return 'Нет прав управлять метками проекта', 403
    exists = conn.execute('SELECT 1 FROM labels WHERE project_id = ? AND lower(name) = lower(?)',
                          (project_id, name)).fetchone()
    if exists:
        conn.close(); flash('Метка с таким названием уже есть')
        return redirect(url_for('team_project', project_id=project_id) + '#team-labels')
    conn.execute('INSERT INTO labels (user_id, name, color, project_id) VALUES (?, ?, ?, ?)',
                 (session['user_id'], name, color, project_id))
    log_team(conn, project_id, f"Добавление тега «{name}»")
    conn.commit(); conn.close()
    flash('Командная метка создана')
    return redirect(url_for('team_project', project_id=project_id) + '#team-labels')

@app.route('/team/<int:project_id>/labels/<int:label_id>/delete', methods=['POST'])
def delete_team_label(project_id, label_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or not (access['role'] == 'owner' or access['can_manage_labels']):
        conn.close(); return 'Нет прав управлять метками проекта', 403
    conn.execute('''DELETE FROM task_labels WHERE label_id = ? AND label_id IN
                    (SELECT id FROM labels WHERE id = ? AND project_id = ?)''',
                 (label_id, label_id, project_id))
    conn.execute('DELETE FROM labels WHERE id = ? AND project_id = ?', (label_id, project_id))
    log_team(conn, project_id, "Удаление тега проекта")
    conn.commit(); conn.close()
    return redirect(url_for('team_project', project_id=project_id) + '#team-labels')

@app.route('/team/<int:project_id>/member/<int:member_id>/remove', methods=['POST'])
def remove_team_member(project_id, member_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if (not access or access['project_type'] != 'team' or member_id == session['user_id'] or
            not (access['role'] == 'owner' or access['can_remove_members'])):
        conn.close(); return 'Недостаточно прав', 403
    target = conn.execute('SELECT role FROM project_members WHERE project_id = ? AND user_id = ?',
                          (project_id, member_id)).fetchone()
    if not target or target['role'] == 'owner':
        conn.close(); return 'Нельзя удалить владельца проекта', 403
    now = app_now().isoformat()
    conn.execute('''UPDATE sessions SET ended_at = ? WHERE user_id = ? AND ended_at IS NULL
                    AND task_id IN (SELECT id FROM tasks WHERE project_id = ?)''',
                 (now, member_id, project_id))
    conn.execute('UPDATE tasks SET assignee_id = NULL WHERE project_id = ? AND assignee_id = ?',
                 (project_id, member_id))
    conn.execute("DELETE FROM project_members WHERE project_id = ? AND user_id = ? AND role != 'owner'",
                 (project_id, member_id))
    conn.execute("DELETE FROM project_invitations WHERE project_id = ? AND invited_user_id = ?",
                 (project_id, member_id))
    updates.notify(conn,member_id,'remove','Вы исключены · '+access['name'],app_now().isoformat(),project_id,target='/')
    log_team(conn, project_id, f"Исключение @{nick(conn, member_id)}")
    conn.commit(); conn.close()
    return redirect(url_for('team_project', project_id=project_id, _anchor='members'))

@app.route('/team/<int:project_id>/leave', methods=['POST'])
def leave_team_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team':
        conn.close(); return 'Командный проект не найден', 404
    member_id = session['user_id']
    if access['role'] == 'owner':
        new_owner = request.form.get('new_owner_id', type=int)
        successor = conn.execute("SELECT user_id FROM project_members WHERE project_id = ? AND user_id = ? AND role != 'owner'",
                                  (project_id, new_owner)).fetchone() if new_owner else None
        if not successor:
            conn.close(); flash('Сначала выбери участника, которому передать владение')
            return redirect(url_for('team_project', project_id=project_id))
        conn.execute('UPDATE projects SET user_id = ? WHERE id = ?', (new_owner, project_id))
        conn.execute('''UPDATE project_members SET role = 'owner', role_name = 'Владелец',
                        can_create_tasks = 1, can_assign_tasks = 1, can_delete_tasks = 1,
                        can_invite_members = 1, can_post_messages = 1,
                        can_remove_members = 1, can_manage_labels = 1
                        WHERE project_id = ? AND user_id = ?''', (project_id, new_owner))
    now = app_now().isoformat()
    conn.execute('''UPDATE sessions SET ended_at = ? WHERE user_id = ? AND ended_at IS NULL
                    AND task_id IN (SELECT id FROM tasks WHERE project_id = ?)''',
                 (now, member_id, project_id))
    conn.execute('UPDATE tasks SET assignee_id = NULL WHERE project_id = ? AND assignee_id = ?',
                 (project_id, member_id))
    conn.execute('DELETE FROM project_members WHERE project_id = ? AND user_id = ?', (project_id, member_id))
    conn.execute('DELETE FROM project_invitations WHERE project_id = ? AND invited_user_id = ?',
                 (project_id, member_id))
    log_team(conn, project_id, f"Передача проекта @{nick(conn, new_owner)} и выход" if access['role']=='owner' else 'Выход из команды')
    conn.commit(); conn.close()
    flash('Владение передано, ты вышел из проекта' if access['role'] == 'owner' else 'Ты вышел из проекта')
    return redirect(url_for('index'))

@app.route('/team-archive')
def team_archive():
    if 'user_id' not in session: return redirect(url_for('login'))
    projects_sql, params = accessible_projects_query(session['user_id'], include_archived=True)
    conn = db.get_db_connection()
    archived = conn.execute(projects_sql + " AND p.project_type = 'team' AND p.archived = 1 ORDER BY p.name", params).fetchall()
    conn.close()
    return render_template('team_archive.html', projects=archived)

@app.route('/team/<int:project_id>/archive', methods=['POST'])
def archive_team_project(project_id):
    return set_team_project_archived(project_id, True)

@app.route('/team/<int:project_id>/restore', methods=['POST'])
def restore_team_project(project_id):
    return set_team_project_archived(project_id, False)

@app.route('/team/<int:project_id>/delete', methods=['POST'])
def delete_team_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or access['role'] != 'owner' or not access['archived']:
        conn.close(); return 'Удалить можно только архивный проект, которым ты владеешь', 403
    conn.execute('DELETE FROM subtasks WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (project_id,))
    conn.execute('DELETE FROM sessions WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (project_id,))
    conn.execute('DELETE FROM task_labels WHERE task_id IN (SELECT id FROM tasks WHERE project_id = ?)', (project_id,))
    conn.execute('DELETE FROM tasks WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM project_messages WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM project_roles WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM labels WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM project_invitations WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM project_members WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM projects WHERE id = ?', (project_id,))
    conn.commit(); conn.close()
    flash('Командный проект и его задачи удалены')
    return redirect(url_for('team_archive'))

def set_team_project_archived(project_id, archived):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    access = get_project_access(conn, project_id, session['user_id'])
    if not access or access['project_type'] != 'team' or access['role'] != 'owner':
        conn.close(); return 'Только владелец может менять архив проекта', 403
    conn.execute('UPDATE projects SET archived = ? WHERE id = ?', (int(archived), project_id))
    log_team(conn, project_id, "Архивация" if archived else "Восстановление проекта")
    conn.commit(); conn.close()
    return redirect(url_for('team_archive' if archived else 'team_project', **({} if archived else {'project_id': project_id})))

@app.route("/delete_project/<int:project_id>")
def delete_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    project = get_project_access(conn, project_id, session['user_id'])
    if not project or project['project_type'] != 'personal':
        conn.close()
        return "Командные проекты отправляются в архив, личный проект не найден", 404
    conn.execute('UPDATE tasks SET project_id = NULL WHERE project_id = ? AND user_id = ?',
                 (project_id, session['user_id']))
    conn.execute('DELETE FROM projects WHERE id = ? AND user_id = ?', (project_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('index'))

@app.route("/rename_project/<int:project_id>", methods=['POST'])
def rename_project(project_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    name = request.form.get('project_name', '').strip()
    from_options = request.form.get('from_options') == '1'
    if from_options and not 1 <= len(name) <= 80:
        flash('Введи название от 1 до 80 символов')
        return redirect(url_for('project_options', pid=project_id))
    if not name:
        return jsonify({"success": False, "error": "Введите название проекта"}), 400
    conn = db.get_db_connection()
    project = get_project_access(conn, project_id, session['user_id'])
    if not project or project['role'] != 'owner':
        conn.close()
        return jsonify({"success": False, "error": "Только владелец может переименовать этот проект"}), 403
    cur = conn.execute('UPDATE projects SET name = ? WHERE id = ?', (name, project_id))
    renamed = cur.rowcount > 0
    conn.commit(); conn.close()
    if not renamed:
        return jsonify({"success": False, "error": "Проект не найден"}), 404
    if from_options:
        flash('Название проекта сохранено')
        return redirect(url_for('project_options', pid=project_id))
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
    conn.execute('''DELETE FROM task_labels WHERE label_id=? AND label_id IN
                    (SELECT id FROM labels WHERE user_id=? AND project_id IS NULL)''',
                 (label_id, session['user_id']))
    conn.execute('DELETE FROM labels WHERE id=? AND user_id=? AND project_id IS NULL',
                 (label_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/add_task", methods=['POST'])
def add_task():
    if 'user_id' not in session: return redirect(url_for('login'))
    project_id = request.form.get('project_id', type=int) or None
    est_val = int(request.form.get('estimate', 0))
    est_unit = request.form.get('time_unit', 'min')
    est_min = parse_time_to_minutes(est_val, est_unit)

    conn = db.get_db_connection()
    if project_id:
        if not can_create_in_project(conn, project_id, session['user_id']):
            conn.close()
            return "Нет прав создавать задачи в этом проекте", 403
    ids = requested_assignees(conn, project_id)
    if ids is None:
        conn.close(); return 'Проверь права и состав команды', 403
    due_date = request.form.get('due_date', '')
    due_time = request.form.get('due_time', '') if due_date else ''
    created = conn.execute('''INSERT INTO tasks (user_id, project_id, title, priority, due_date, due_time, estimated_min, assignee_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                 (session['user_id'], project_id, request.form['title'], 
                  request.form.get('priority', 'Обычный'), due_date, due_time, est_min, None))
    if ids:
        set_assignees(conn, created.lastrowid, ids)
    log_team(conn, project_id, 'Создание задачи · ' + request.form['title'])
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

def structure_access(p):
    return bool(p and not p['archived'] and (p['role']=='owner' or p['can_structure']))


@app.post('/task/<int:task_id>/links')
def task_links(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    uid = session['user_id']
    conn = db.get_db_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        task = get_accessible_task(conn,task_id,uid)
        if not task: return 'Нет задачи',404
        pid = task['project_id']
        p = get_project_access(conn,pid,uid)
        if not structure_access(p): return 'Недостаточно прав',403
        g = workflow.Graph(conn,pid)
        action = request.form.get('action')
        target = request.form.get('target',type=int)
        if action=='override' and p['role']=='owner' and g.locked(task_id):
            conn.execute("UPDATE tasks SET status='in_progress' WHERE id=?",(task_id,))
            event = 'Запуск до выполнения зависимостей'
        elif action=='create' and g.branches and can_create_in_project(conn,pid,uid):
            title = request.form.get('title','').strip()
            if not title or len(title)>200: raise ValueError('Укажи название до 200 символов')
            conn.execute("INSERT INTO tasks(user_id,project_id,title,priority,parent_id) VALUES (?,?,?,'Обычный',?)",
                         (uid,pid,title,task_id))
            event = 'Добавлена задача «'+title+'»'
        elif target not in g.nodes or target==task_id:
            raise ValueError('Выбери другую задачу этого проекта')
        elif action=='move' and g.branches:
            if g.parent.get(target,0)!=request.form.get('old',type=int):
                raise ValueError('Ветка изменилась. Обнови страницу')
            conn.execute('UPDATE tasks SET parent_id=? WHERE id=?',(task_id,target))
            event = 'Перенос между ветками'
        elif action=='attach' and g.branches:
            if g.nodes[target]['parent_id']: raise ValueError('Сначала отдели задачу от её ветки')
            conn.execute('UPDATE tasks SET parent_id=? WHERE id=?',(task_id,target))
            event = 'Добавлена в ветку · '+g.nodes[target]['title']
        elif action=='detach' and g.parent.get(target)==task_id:
            conn.execute('UPDATE tasks SET parent_id=NULL WHERE id=?',(target,))
            event = 'Отделена от ветки · '+g.nodes[target]['title']
        elif action=='require' and g.dependencies:
            if task['status']!='todo' and g.nodes[target]['status']!='done':
                raise ValueError('Сначала верни задачу в планы')
            conn.execute('INSERT OR IGNORE INTO task_edges VALUES (?,?)',(task_id,target))
            event = 'Добавлена зависимость · '+g.nodes[target]['title']
        elif action=='remove' and target in g.needs[task_id]:
            conn.execute('DELETE FROM task_edges WHERE task_id=? AND required_id=?',(task_id,target))
            event = 'Удалена зависимость · '+g.nodes[target]['title']
        else: return 'Действие недоступно',403
        workflow.validate(conn,pid)
        if action=='override': log_team(conn,pid,event+' · '+task['title'])
        g.reconcile(conn,app_now().isoformat(),log_team)
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        flash(str(exc))
    finally:
        conn.close()
    if request.form.get('tree'):
        return redirect(url_for('index',view='tree',project_id=pid))
    return redirect(url_for('task_detail',task_id=task_id,_anchor='links'))


@app.route("/task/<int:task_id>")
def task_detail(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task:
        conn.close()
        return "Задача не найдена", 404
    can_edit = can_edit_task(conn, task, session['user_id'])
    
    subtasks = conn.execute('SELECT * FROM subtasks WHERE task_id = ?', (task_id,)).fetchall()
    sessions = conn.execute('SELECT * FROM sessions WHERE task_id = ? ORDER BY started_at DESC', (task_id,)).fetchall()
    projects_sql, projects_params = accessible_projects_query(session['user_id'])
    projects = conn.execute(projects_sql + ' ORDER BY p.project_type, p.name', projects_params).fetchall()
    team_members = []
    project_access = get_project_access(conn, task['project_id'], session['user_id']) if task['project_id'] else None
    if project_access and project_access['project_type'] == 'team':
        team_members = conn.execute('''SELECT u.id, u.username FROM project_members pm
                                       JOIN users u ON u.id = pm.user_id
                                       WHERE pm.project_id = ? ORDER BY u.username''',
                                    (task['project_id'],)).fetchall()
    graph = workflow.Graph(conn,task['project_id'])
    all_labels, team_labels = visible_labels(conn, project_access)
    task_label_ids = {row[0] for row in conn.execute('SELECT label_id FROM task_labels WHERE task_id=?', (task_id,))}
    assigned = {row[0] for row in conn.execute('SELECT user_id FROM task_assignees WHERE task_id=?', (task_id,))}
    discussion=[]
    if team_members:
        people=roster(conn,task['project_id']) if project_access['allow_mentions'] else {}
        for r in conn.execute('''SELECT c.*,u.username,p.body AS quote FROM comments c JOIN users u ON u.id=c.uid
            LEFT JOIN comments p ON p.id=c.parent AND p.tid=c.tid WHERE c.tid=? ORDER BY c.id''',(task_id,)):
            discussion.append(dict(r,formatted=highlight(r['body'],people)))
    conn.close()

    total_seconds, _ = get_task_seconds(task_id, sessions)
    is_active = any(s['ended_at'] is None and s['user_id'] == session['user_id'] for s in sessions)
    return render_template('task_detail.html', task=task, discussion=discussion, can_comment=bool(team_members and workflow.can_post(project_access) and (project_access['role']=='owner' or project_access['muted_until']<=time.time())), graph=graph, structure=structure_access(project_access), safe_description=clean_description(task['description']), spent_str=f"{total_seconds // 60} мин {total_seconds % 60} сек",
                           is_active=is_active, subtasks=subtasks, projects=projects, sessions=sessions,
                           assigned=assigned, all_labels=all_labels, team_labels=team_labels, task_label_ids=task_label_ids,
                           project_access=project_access, team_members=team_members,
                           can_assign=bool(project_access and (project_access['role'] == 'owner' or project_access['can_assign_tasks'])),
                           can_edit=can_edit)

@app.route("/update_task/<int:task_id>", methods=['POST'])
def update_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    est_val = int(request.form.get('estimate', 0))
    est_unit = request.form.get('time_unit', 'min')
    est_min = parse_time_to_minutes(est_val, est_unit)
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task:
        conn.close()
        return "Задача не найдена", 404
    if not can_edit_task(conn, task, session['user_id']):
        conn.close(); return "У вас только права на просмотр этой задачи", 403
    quick=request.form.get('quick')
    project_id = task['project_id'] if quick=='date' else request.form.get('project_id', type=int) or None
    destination = get_project_access(conn, project_id, session['user_id']) if project_id else None
    if project_id and not destination:
        conn.close(); return "Проект не найден", 404
    if destination and destination['archived']:
        conn.close(); return "Нельзя переносить задачу в архивный проект", 400
    if task['project_type'] == 'team' and project_id != task['project_id'] and not can_manage_task(conn, task, session['user_id']):
        conn.close(); return "Только создатель задачи или владелец команды может перенести её", 403
    if project_id and project_id != task['project_id'] and not can_create_in_project(conn, project_id, session['user_id']):
        conn.close(); return "Нет прав создавать задачи в выбранном проекте", 403
    if project_id != task['project_id']:
        linked = conn.execute('''SELECT 1 FROM tasks WHERE parent_id=? OR (id=? AND parent_id IS NOT NULL)
                                 UNION ALL SELECT 1 FROM task_edges WHERE task_id=? OR required_id=? LIMIT 1''',
                              (task_id,)*4).fetchone()
        if linked:
            conn.close(); flash('Перед переносом отдели задачу от ветки и убери зависимости')
            return redirect(url_for('task_detail',task_id=task_id))
        if conn.execute('SELECT 1 FROM comments WHERE tid=?',(task_id,)).fetchone():
            conn.close(); flash('Нельзя перенести обсуждение в другой проект. Задача осталась на месте.')
            return redirect(url_for('task_detail',task_id=task_id))
        log_team(conn, task['project_id'], 'Перенос из проекта · ' + task['title'])
        set_assignees(conn, task_id, [])
        conn.execute('''DELETE FROM task_labels WHERE task_id=? AND label_id IN
                        (SELECT id FROM labels WHERE project_id IS NOT NULL)''', (task_id,))
    if quick=='move':
        conn.execute('UPDATE tasks SET project_id=? WHERE id=?',(project_id,task_id))
    elif quick=='date':
        date=request.form.get('due_date','')
        clock=request.form.get('due_time','') if date else ''
        try:
            if date: datetime.date.fromisoformat(date)
            if clock: datetime.time.fromisoformat(clock)
        except ValueError:
            conn.close(); abort(400)
        conn.execute('UPDATE tasks SET due_date=?,due_time=? WHERE id=?',(date,clock,task_id))
    else:
        conn.execute('''UPDATE tasks SET title=?, description=?, project_id=?, priority=?, due_date=?, due_time=?, estimated_min=?, recurrence=?
                        WHERE id=?''',
                     (request.form['title'], clean_description(request.form.get('description', '')), project_id,
                      request.form['priority'], request.form.get('due_date', ''),
                      request.form.get('due_time', '') if request.form.get('due_date') else '', est_min,
                      request.form.get('recurrence', 'none'), task_id))
    if quick!='move' and task['gantt_start'] and task['gantt_start']>request.form.get('due_date',''):
        conn.execute('UPDATE tasks SET gantt_start=NULL WHERE id=?',(task_id,))
    if quick!='move' and (task['due_date'] or '',task['due_time'] or '')!=(request.form.get('due_date',''),request.form.get('due_time','')):
        for uid in updates.recipients(conn,task_id):
            updates.notify(conn,uid,'change','Изменён срок · '+request.form.get('title',task['title']),app_now().isoformat(),project_id,task_id)
    conn.commit(); conn.close()
    if quick:return redirect(request.referrer or url_for('index'))
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/api/move_task/<int:task_id>/<string:new_status>", methods=['POST'])
def api_move_task(task_id, new_status):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    if new_status not in ALLOWED_STATUSES:
        return jsonify({"error": "Некорректный статус"}), 400
    return move_for_user(task_id, new_status, session['user_id'])


def move_for_user(task_id, new_status, uid, telegram_id=None):
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    if telegram_id is not None and not conn.execute('SELECT 1 FROM users WHERE id=? AND telegram_id=?',(uid,telegram_id)).fetchone():
        conn.close()
        return jsonify(error='Изменилась привязка профиля'),403
    task = get_accessible_task(conn, task_id, uid)
    if not task:
        conn.close()
        return jsonify({"error": "Задача не найдена"}), 404
    if not can_edit_task(conn, task, uid):
        conn.close(); return jsonify({"error": "Недостаточно прав"}), 403
    graph = workflow.Graph(conn,task['project_id'])
    if graph.locked(task_id) and new_status!='todo':
        conn.close(); return jsonify(error='Сначала выполни зависимости'),409
    if graph.children.get(task_id) and new_status=='done' and (
            graph.nodes[task_id]['unchecked'] or any(graph.nodes[c]['status']!='done' for c in graph.children[task_id])):
        conn.close(); return jsonify(error='Сначала заверши дочерние задачи и отметь все пункты чек-листа'),409
    if task['status']!=new_status:
        conn.execute('UPDATE tasks SET status=?,completed=? WHERE id=?',(new_status,app_now().date().isoformat() if new_status=='done' else None,task_id))
    if new_status == 'done' and task['recurrence'] != 'none' and task['status'] != 'done':
        new_date = app_now().date()
        if task['due_date']: new_date = datetime.datetime.strptime(task['due_date'], '%Y-%m-%d').date()
        if task['recurrence'] == 'daily': new_date += datetime.timedelta(days=1)
        elif task['recurrence'] == 'weekly': new_date += datetime.timedelta(weeks=1)
        elif task['recurrence'] == 'monthly': new_date += datetime.timedelta(days=30)
        repeated = conn.execute('''INSERT INTO tasks (user_id, project_id, title, description, priority, due_date, due_time,
                        status, estimated_min, recurrence, assignee_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'todo', ?, ?, ?)''',
                     (task['user_id'], task['project_id'], task['title'], task['description'], task['priority'],
                      new_date.isoformat(), task['due_time'], task['estimated_min'], task['recurrence'], task['assignee_id']))
        conn.execute('INSERT INTO task_assignees SELECT ?, user_id FROM task_assignees WHERE task_id=?',
                     (repeated.lastrowid, task_id))
    log_team(conn, task['project_id'], f"Статус · {task['title']} → " + {'todo':'В планах','in_progress':'В работе','review':'На проверке','done':'Готово'}[new_status])
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/api/calendar_tasks")
def api_calendar_tasks():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    scope_sql, params = accessible_tasks_query(session['user_id'])
    sql=f'''SELECT t.id,t.title,t.due_date,t.due_time,t.status,t.priority,p.color,p.name,
        (p.project_type IS NULL OR p.project_type='personal' OR m.role='owner' OR m.can_create_tasks=1) AS editable
        FROM tasks t LEFT JOIN projects p ON t.project_id=p.id
        LEFT JOIN project_members m ON m.project_id=p.id AND m.user_id=?
        WHERE t.due_date!='' AND t.id IN ({scope_sql}) AND coalesce(p.archived,0)=0'''
    sql,params=filter_responsible(sql,params,request.args.get('responsible',type=int))
    params.insert(0,session['user_id'])
    if pid:=request.args.get('project_id',type=int):
        sql+=' AND t.project_id=?'
        params.append(pid)
    for key,op in [('start','>='),('end','<')]:
        if value:=request.args.get(key):
            sql+=' AND t.due_date '+op+' ?'
            params.append(value[:10])
    tasks=conn.execute(sql,params).fetchall()
    conn.close()
    now=app_now().isoformat(timespec='minutes')
    return jsonify([dict(id=t['id'],title=t['title'],start=t['due_date']+('T'+t['due_time'] if t['due_time'] else ''),
        editable=bool(t['editable']),durationEditable=False,backgroundColor=t['color'] or '#6366f1',
        project=t['name'] or 'Инбокс',status=t['status'],priority=t['priority'],clock=t['due_time'] or '',
        overdue=t['status']!='done' and t['due_date']+'T'+(t['due_time'] or '24:00')<=now) for t in tasks])

def filter_responsible(sql,params,uid):
    if uid==0:
        return sql+' AND NOT EXISTS(SELECT 1 FROM task_assignees a WHERE a.task_id=t.id)',params
    if uid is not None:
        return sql+' AND EXISTS(SELECT 1 FROM task_assignees a WHERE a.task_id=t.id AND a.user_id=?)', [*params,uid]
    return sql,params


@app.route("/api/gantt_tasks")
def api_gantt_tasks():
    if 'user_id' not in session: return jsonify([])
    conn = db.get_db_connection()
    scope_sql, params = accessible_tasks_query(session['user_id'])
    query = f"""SELECT t.*,p.project_type,pm.role AS member_role FROM tasks t
                LEFT JOIN projects p ON t.project_id=p.id
                LEFT JOIN project_members pm ON pm.project_id=t.project_id AND pm.user_id=?
                WHERE t.due_date!='' AND t.id IN ({scope_sql}) AND coalesce(p.archived,0)=0"""
    query,params=filter_responsible(query,params,request.args.get('responsible',type=int))
    params.insert(0,session['user_id'])
    pid = request.args.get('project_id',type=int)
    if pid:
        query += ' AND t.project_id=?'
        params.append(pid)
    tasks = {r['id']:r for r in conn.execute(query+' ORDER BY t.due_date,t.id',params)}
    graphs = {p:workflow.Graph(conn,p) for p in {t['project_id'] for t in tasks.values()}}
    gantt_tasks = []
    editable = {}
    today = app_now().date().isoformat()
    stack = [(i,0) for i,t in reversed(list(tasks.items()))
             if graphs[t['project_id']].parent.get(i) not in tasks]
    while stack:
        i,level = stack.pop()
        t = tasks[i]
        pid = t['project_id']
        if pid not in editable:
            editable[pid] = can_edit_task(conn,t,session['user_id'])
        g = graphs[pid]
        info = g.info(i)
        progress = {'done':100,'in_progress':50,'review':80}.get(t['status'],0)
        if info['branch_total']: progress = info['percent']
        parent = g.parent.get(i)
        gantt_tasks.append(dict(id=i,name=t['title'],level=level,parent=parent,finished=t['status']=='done',
            parentName=g.nodes[parent]['title'] if parent else '',editable=editable[pid],
            start=min(t['gantt_start'] or today,t['due_date']),end=t['due_date'],progress=progress,
            dependencies=[r for r in g.needs[i] if r in tasks],locked=info['locked'],
            total=info['leaf_total'],done=info['leaf_done']))
        stack.extend((child,level+1) for child in reversed(g.children[i]) if child in tasks)
    conn.close()
    return jsonify(gantt_tasks)

@app.post('/api/gantt_tasks/<int:tid>')
def gantt_dates(tid):
    uid=session.get('user_id')
    if not uid: abort(401)
    try:
        start=datetime.date.fromisoformat(request.form['start'])
        end=datetime.date.fromisoformat(request.form['end'])
    except ValueError:
        abort(400)
    if start>end: abort(400)
    from contextlib import closing
    with closing(db.get_db_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        task=get_accessible_task(conn,tid,uid)
        if not task: abort(404)
        if not can_edit_task(conn,task,uid): abort(403)
        if task['due_date']!=request.form.get('oldEnd') or min(task['gantt_start'] or app_now().date().isoformat(),task['due_date'])!=request.form.get('oldStart'):
            abort(409)
        conn.execute('UPDATE tasks SET gantt_start=?,due_date=? WHERE id=?',(start.isoformat(),end.isoformat(),tid))
        if end.isoformat()!=task['due_date']:
            for recipient in updates.recipients(conn,tid):
                updates.notify(conn,recipient,'change','Изменён срок · '+task['title'],app_now().isoformat(),task['project_id'],tid)
    return jsonify(ok=True)

@app.route("/api/add_label_to_task/<int:task_id>/<int:label_id>", methods=['POST'])
def api_add_label_to_task(task_id, label_id):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    return change_task_label(conn, task_id, label_id, True)


@app.route("/api/remove_label_from_task/<int:task_id>/<int:label_id>", methods=['POST'])
def api_remove_label_from_task(task_id, label_id):
    if 'user_id' not in session: return jsonify(success=False), 401
    return change_task_label(db.get_db_connection(), task_id, label_id, False)


def change_task_label(conn, task_id, label_id, attach):
    uid = session['user_id']
    task = get_accessible_task(conn, task_id, uid)
    label = conn.execute('SELECT * FROM labels WHERE id=?', (label_id,)).fetchone()
    if not task or not label:
        conn.close(); return jsonify(success=False), 404
    access = get_project_access(conn, task['project_id'], uid)
    if label['project_id'] is None:
        allowed = label['user_id'] == uid
    else:
        allowed = (access and access['project_type'] == 'team' and label['project_id'] == task['project_id']
                   and (access['role'] == 'owner' or access['can_manage_labels']))
    if not allowed or (access and access['archived']):
        conn.close(); return jsonify(success=False), 403
    if attach:
        conn.execute('INSERT OR IGNORE INTO task_labels (task_id,label_id) VALUES (?,?)', (task_id,label_id))
    else:
        conn.execute('DELETE FROM task_labels WHERE task_id=? AND label_id=?', (task_id,label_id))
    conn.commit(); conn.close()
    return jsonify(success=True)


@app.route("/delete/<int:task_id>", methods=["GET","POST"])
def delete_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task or not can_manage_task(conn, task, session['user_id']):
        conn.close(); return "Нет прав удалить задачу", 403
    graph = workflow.Graph(conn,task['project_id'])
    children = list(graph.descendants(task_id))
    if children:
        choice = request.form.get('choice')
        if choice not in ('branch','single'):
            conn.close()
            return render_template('delete_branch.html',task=task,count=len(children))
        if choice=='branch':
            conn.executemany('UPDATE tasks SET is_deleted=1 WHERE id=?',[(c,) for c in children])
        else:
            conn.execute('UPDATE tasks SET parent_id=NULL WHERE parent_id=?',(task_id,))
    conn.execute('UPDATE tasks SET is_deleted = 1 WHERE id = ?', (task_id,))
    log_team(conn, task['project_id'], 'В корзину · ' + task['title'])
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return redirect(url_for('index',project_id=task['project_id']) if children else request.referrer or url_for('index'))

@app.route("/restore/<int:task_id>")
def restore_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'], include_deleted=True)
    if not task or not can_manage_task(conn, task, session['user_id']):
        conn.close(); return "Нет прав восстановить задачу", 403
    graph = workflow.Graph(conn,task['project_id'])
    conn.execute('UPDATE tasks SET is_deleted = 0 WHERE id = ?', (task_id,))
    log_team(conn, task['project_id'], 'Восстановление · ' + task['title'])
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return redirect(url_for('trash'))

@app.route("/permanent_delete/<int:task_id>")
def permanent_delete(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    task = get_accessible_task(conn, task_id, session['user_id'], include_deleted=True)
    if not task or not can_manage_task(conn, task, session['user_id']):
        conn.close()
        return "Задача не найдена", 404
    conn.execute('DELETE FROM subtasks WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM sessions WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM task_labels WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
    log_team(conn, task['project_id'], 'Удаление задачи · ' + task['title'])
    conn.commit(); conn.close()
    return redirect(url_for('trash'))

@app.route("/add_subtask/<int:task_id>", methods=['POST'])
def add_subtask(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task:
        conn.close()
        return "Задача не найдена", 404
    if not can_edit_task(conn, task, session['user_id']):
        conn.close(); return "Недостаточно прав", 403
    graph = workflow.Graph(conn,task['project_id'])
    conn.execute('INSERT INTO subtasks (task_id, title) VALUES (?, ?)', (task_id, request.form['subtask_title']))
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/toggle_subtask/<int:subtask_id>/<int:task_id>")
def toggle_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task or not can_edit_task(conn,task,session['user_id']):
        conn.close(); return 'Недостаточно прав',403
    graph = workflow.Graph(conn,task['project_id'])
    conn.execute('UPDATE subtasks SET is_done = 1 - is_done WHERE id = ? AND task_id = ?',
                     (subtask_id, task_id))
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/delete_subtask/<int:subtask_id>/<int:task_id>")
def delete_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task or not can_edit_task(conn,task,session['user_id']):
        conn.close(); return 'Недостаточно прав',403
    graph = workflow.Graph(conn,task['project_id'])
    conn.execute('DELETE FROM subtasks WHERE id = ? AND task_id = ?', (subtask_id, task_id))
    graph.reconcile(conn,app_now().isoformat(),log_team)
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/add_manual_time/<int:task_id>", methods=['POST'])
def add_manual_time(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task:
        conn.close(); return "Задача не найдена", 404
    if not can_edit_task(conn, task, session['user_id']):
        conn.close(); return "Недостаточно прав", 403
    val = max(0, int(request.form.get('minutes', 0)))
    unit = request.form.get('manual_time_unit', 'min')
    mins = parse_time_to_minutes(val, unit)
    conn.execute('UPDATE tasks SET manual_minutes = manual_minutes + ? WHERE id = ?', (mins, task_id))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/start/<int:task_id>")
def start_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("BEGIN IMMEDIATE")
    task = get_accessible_task(conn, task_id, session['user_id'])
    if not task:
        conn.close()
        return "Задача не найдена", 404
    if not can_edit_task(conn, task, session['user_id']):
        conn.close(); return "Недостаточно прав", 403
    graph = workflow.Graph(conn,task['project_id'])
    if graph.locked(task_id):
        conn.close(); flash('Сначала выполни зависимости')
        return redirect(url_for('task_detail',task_id=task_id))
    now = app_now().isoformat()
    conn.execute('UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL AND user_id = ?', (now, session['user_id']))
    conn.execute("INSERT INTO sessions (task_id, started_at, user_id) VALUES (?, ?, ?)", (task_id, now, session['user_id']))
    conn.execute("UPDATE tasks SET status = 'in_progress' WHERE id = ? AND status = 'todo'", (task_id,))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/stop")
def stop_task():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL AND user_id = ?',
                 (app_now().isoformat(), session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/report")
def report():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    scope_sql, scope_params = accessible_tasks_query(session['user_id'])
    tasks = conn.execute(f'SELECT * FROM tasks WHERE id IN ({scope_sql})', scope_params).fetchall()
    projects_sql, projects_params = accessible_projects_query(session['user_id'], include_archived=True)
    projects = conn.execute(projects_sql, projects_params).fetchall()
    all_sessions = conn.execute(f'''SELECT s.* FROM sessions s
                                   JOIN ({scope_sql}) visible_tasks ON visible_tasks.id = s.task_id''',
                                scope_params).fetchall()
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
    current_user = conn.execute("SELECT is_admin FROM users WHERE username='admin' AND id = ?", (session.get('user_id'),)).fetchone()
    if not current_user or not current_user['is_admin']:
        conn.close()
        return "Доступ запрещен", 403
    users = conn.execute('SELECT id, username, is_admin, (SELECT COUNT(*) FROM tasks WHERE tasks.user_id = users.id AND is_deleted=0) as task_count FROM users').fetchall()
    total_users = len(users)
    total_tasks = conn.execute('SELECT COUNT(*) FROM tasks WHERE is_deleted = 0').fetchone()[0]
    conn.close()
    return render_template('admin.html', users=users, total_users=total_users, total_tasks=total_tasks)

import sys, workspace, release, bot_views
bot_views.install(app, sys.modules[__name__])
release.install(app, sys.modules[__name__])
workspace.install(app, sys.modules[__name__])

if __name__ == "__main__":
    if os.environ.get('WERKZEUG_RUN_MAIN') == 'true':
        from threading import Thread
        from manage import local_backups
        Thread(target=local_backups, daemon=True).start()
    app.run(debug=True, threaded=True)
