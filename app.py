from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
import db
import datetime
import os

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'super_secret_key_123')

with app.app_context():
    db.init_db()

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

@app.route("/register", methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username, password = request.form['username'], request.form['password']
        conn = db.get_db_connection()
        if conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone():
            flash('Пользователь уже существует!')
        else:
            count = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            is_admin = 1 if count == 0 else 0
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
            return redirect(url_for('index'))
        flash('Неверное имя пользователя или пароль')
    return render_template('login.html')

@app.route("/logout")
def logout():
    session.clear(); return redirect(url_for('login'))

@app.route("/")
def index():
    if 'user_id' not in session: return redirect(url_for('login'))
    project_id = request.args.get('project_id', type=int)
    label_id = request.args.get('label_id', type=int)
    current_view = request.args.get('view', 'board')
    search_query = request.args.get('q', '').strip()
    
    conn = db.get_db_connection()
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
    all_sessions = conn.execute('SELECT * FROM sessions').fetchall()
    labels = conn.execute('SELECT * FROM labels WHERE user_id = ?', (session['user_id'],)).fetchall()
    
    all_subtasks = conn.execute('SELECT s.* FROM subtasks s JOIN tasks t ON s.task_id = t.id WHERE t.user_id = ?', (session['user_id'],)).fetchall()
    all_task_labels = conn.execute('SELECT tl.task_id, l.* FROM task_labels tl JOIN labels l ON tl.label_id = l.id JOIN tasks t ON tl.task_id = t.id WHERE t.user_id = ?', (session['user_id'],)).fetchall()
    
    subtasks_dict = {}
    for s in all_subtasks: subtasks_dict.setdefault(s['task_id'], []).append(s)
    labels_dict = {}
    for l in all_task_labels: labels_dict.setdefault(l['task_id'], []).append(l)
    
    processed_tasks = []
    stats = {'total': len(tasks), 'in_progress': 0, 'done': 0, 'overdue': 0}
    
    for task in tasks:
        total_seconds, is_active = get_task_seconds(task['id'], all_sessions)
        is_overdue = False
        if task['due_date'] and task['status'] != 'done' and task['due_date'] < datetime.date.today().isoformat(): is_overdue = True
            
        if task['status'] == 'in_progress': stats['in_progress'] += 1
        if task['status'] == 'done': stats['done'] += 1
        if is_overdue: stats['overdue'] += 1
            
        processed_tasks.append({
            'id': task['id'], 'title': task['title'], 'estimated_min': task['estimated_min'],
            'project_id': task['project_id'], 'priority': task['priority'], 'due_date': task['due_date'],
            'is_overdue': is_overdue, 'total_seconds': total_seconds, 'is_active': is_active,
            'manual_minutes': task['manual_minutes'], 'progress': get_task_progress(task['id'], conn),
            'status': task['status'], 'description': task['description'], 
            'labels': labels_dict.get(task['id'], []), 'subtasks': subtasks_dict.get(task['id'], [])
        })
    conn.close()
    
    board = {'todo': [], 'in_progress': [], 'review': [], 'done': []}
    for t in processed_tasks: board[t['status']].append(t)

    return render_template('index.html', board=board, all_tasks=processed_tasks, projects=projects, 
                           current_project=current_project, current_label=current_label, current_view=current_view, 
                           search_query=search_query, all_labels=labels, stats=stats)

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
    conn.execute('UPDATE tasks SET project_id = NULL WHERE project_id = ?', (project_id,))
    conn.execute('DELETE FROM projects WHERE id = ? AND user_id = ?', (project_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('index'))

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
    conn.execute('DELETE FROM task_labels WHERE label_id = ?', (label_id,))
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
    if not task: return "Задача не найдена", 404
    
    subtasks = conn.execute('SELECT * FROM subtasks WHERE task_id = ?', (task_id,)).fetchall()
    sessions = conn.execute('SELECT * FROM sessions WHERE task_id = ? ORDER BY started_at DESC', (task_id,)).fetchall()
    projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
    all_labels = conn.execute('SELECT * FROM labels WHERE user_id = ?', (session['user_id'],)).fetchall()
    task_labels = conn.execute('SELECT label_id FROM task_labels WHERE task_id = ?', (task_id,)).fetchall()
    task_label_ids = [l['label_id'] for l in task_labels]
    conn.close()
    
    total_seconds, is_active = get_task_seconds(task_id, sessions)
    return render_template('task_detail.html', task=task, spent_str=f"{total_seconds // 60} мин {total_seconds % 60} сек", 
                           is_active=is_active, subtasks=subtasks, projects=projects, sessions=sessions,
                           all_labels=all_labels, task_label_ids=task_label_ids)

@app.route("/update_task/<int:task_id>", methods=['POST'])
def update_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    
    est_val = int(request.form.get('estimate', 0))
    est_unit = request.form.get('time_unit', 'min')
    est_min = parse_time_to_minutes(est_val, est_unit)

    conn = db.get_db_connection()
    conn.execute('''UPDATE tasks SET title=?, description=?, project_id=?, priority=?, due_date=?, estimated_min=?, recurrence=? 
                    WHERE id=? AND user_id=?''', 
                 (request.form['title'], request.form['description'], request.form['project_id'], 
                  request.form['priority'], request.form['due_date'], est_min, 
                  request.form.get('recurrence', 'none'), task_id, session['user_id']))
                  
    conn.execute('DELETE FROM task_labels WHERE task_id = ?', (task_id,))
    for lbl_id in request.form.getlist('labels'):
        conn.execute('INSERT INTO task_labels (task_id, label_id) VALUES (?, ?)', (task_id, lbl_id))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/api/move_task/<int:task_id>/<string:new_status>", methods=['POST'])
def api_move_task(task_id, new_status):
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    conn = db.get_db_connection()
    task = conn.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
    conn.execute('UPDATE tasks SET status = ? WHERE id = ? AND user_id = ?', (new_status, task_id, session['user_id']))
    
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
    conn.execute('DELETE FROM task_labels WHERE task_id = ? AND label_id = ?', (task_id, label_id))
    conn.commit(); conn.close()
    return jsonify({"success": True})

@app.route("/delete/<int:task_id>")
def delete_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('UPDATE tasks SET is_deleted = 1 WHERE id = ? AND user_id = ?', (task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/api/bulk_delete", methods=['POST'])
def bulk_delete():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json()
    task_ids = data.get('task_ids', [])
    if task_ids:
        conn = db.get_db_connection()
        placeholders = ','.join('?' * len(task_ids))
        conn.execute(f'UPDATE tasks SET is_deleted = 1 WHERE id IN ({placeholders}) AND user_id = ?', (*task_ids, session['user_id']))
        conn.commit(); conn.close()
    return jsonify({"success": True})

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
    conn.execute('DELETE FROM subtasks WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM sessions WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM task_labels WHERE task_id = ?', (task_id,))
    conn.execute('DELETE FROM tasks WHERE id = ? AND user_id = ?', (task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('trash'))

@app.route("/add_subtask/<int:task_id>", methods=['POST'])
def add_subtask(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('INSERT INTO subtasks (task_id, title) VALUES (?, ?)', (task_id, request.form['subtask_title']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/toggle_subtask/<int:subtask_id>/<int:task_id>")
def toggle_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('UPDATE subtasks SET is_done = 1 - is_done WHERE id = ?', (subtask_id,))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/delete_subtask/<int:subtask_id>/<int:task_id>")
def delete_subtask(subtask_id, task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute('DELETE FROM subtasks WHERE id = ?', (subtask_id,))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/add_manual_time/<int:task_id>", methods=['POST'])
def add_manual_time(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    
    val = int(request.form.get('minutes', 0))
    unit = request.form.get('time_unit', 'min')
    mins = parse_time_to_minutes(val, unit)
    
    conn = db.get_db_connection()
    conn.execute('UPDATE tasks SET manual_minutes = manual_minutes + ? WHERE id = ? AND user_id = ?', (mins, task_id, session['user_id']))
    conn.commit(); conn.close()
    return redirect(url_for('task_detail', task_id=task_id))

@app.route("/start/<int:task_id>")
def start_task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    now = datetime.datetime.now().isoformat()
    conn.execute("UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL", (now,))
    conn.execute("INSERT INTO sessions (task_id, started_at) VALUES (?, ?)", (task_id, now))
    conn.execute("UPDATE tasks SET status = 'in_progress' WHERE id = ? AND status = 'todo'", (task_id,))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/stop")
def stop_task():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    conn.execute("UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL", (datetime.datetime.now().isoformat(),))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route("/report")
def report():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = db.get_db_connection()
    tasks = conn.execute('SELECT * FROM tasks WHERE user_id = ? AND is_deleted = 0', (session['user_id'],)).fetchall()
    projects = conn.execute('SELECT * FROM projects WHERE user_id = ?', (session['user_id'],)).fetchall()
    all_sessions = conn.execute('SELECT * FROM sessions').fetchall()
    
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
    if not session.get('is_admin'): return "Доступ запрещен", 403
    conn = db.get_db_connection()
    users = conn.execute('SELECT id, username, is_admin, (SELECT COUNT(*) FROM tasks WHERE tasks.user_id = users.id AND is_deleted=0) as task_count FROM users').fetchall()
    total_users = len(users)
    total_tasks = conn.execute('SELECT COUNT(*) FROM tasks WHERE is_deleted = 0').fetchone()[0]
    conn.close()
    return render_template('admin.html', users=users, total_users=total_users, total_tasks=total_tasks)

if __name__ == "__main__":
    app.run(debug=True, threaded=True)