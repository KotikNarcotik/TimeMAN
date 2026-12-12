import os
import sqlite3

DATABASE_PATH = os.environ.get(
    'DATABASE_PATH',
    os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tracker.db')
)

def get_db_connection():
    conn = sqlite3.connect(DATABASE_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    conn.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, is_admin INTEGER DEFAULT 0)')
    conn.execute('CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL, color TEXT DEFAULT "#4a90e2", FOREIGN KEY(user_id) REFERENCES users(id))')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, project_id INTEGER,
            title TEXT NOT NULL, description TEXT DEFAULT '', priority TEXT DEFAULT 'Обычный',
            due_date TEXT DEFAULT '', status TEXT DEFAULT 'todo', estimated_min INTEGER DEFAULT 0,
            manual_minutes INTEGER DEFAULT 0, is_deleted INTEGER DEFAULT 0, recurrence TEXT DEFAULT 'none',
            FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(project_id) REFERENCES projects(id)
        )
    ''')
    conn.execute('CREATE TABLE IF NOT EXISTS subtasks (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, title TEXT NOT NULL, is_done INTEGER DEFAULT 0, FOREIGN KEY(task_id) REFERENCES tasks(id))')
    conn.execute('CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, FOREIGN KEY(task_id) REFERENCES tasks(id))')
    conn.execute('CREATE TABLE IF NOT EXISTS labels (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL, color TEXT DEFAULT "#e5e7eb", FOREIGN KEY(user_id) REFERENCES users(id))')
    conn.execute('CREATE TABLE IF NOT EXISTS task_labels (task_id INTEGER NOT NULL, label_id INTEGER NOT NULL, PRIMARY KEY (task_id, label_id), FOREIGN KEY(task_id) REFERENCES tasks(id), FOREIGN KEY(label_id) REFERENCES labels(id))')
    
    conn.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            remind_at TEXT DEFAULT NULL, 
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    
    # БЕЗОПАСНАЯ МИГРАЦИЯ
    try: conn.execute("ALTER TABLE users ADD COLUMN default_view TEXT DEFAULT 'board'")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN sound_enabled INTEGER DEFAULT 1")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN sound_volume INTEGER DEFAULT 50")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN deadline_notify_hours INTEGER DEFAULT 1")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN auto_theme INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE notifications ADD COLUMN remind_at TEXT DEFAULT NULL")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE notifications ADD COLUMN telegram_reminder INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE notifications ADD COLUMN telegram_sent INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass

    # ДЛЯ БОТА
    try: conn.execute("ALTER TABLE users ADD COLUMN telegram_id INTEGER DEFAULT NULL")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN tg_link_code TEXT DEFAULT NULL")
    except sqlite3.OperationalError: pass

    conn.commit()
    conn.close()
