import os
import sqlite3

from pathlib import Path

LEGACY = Path(__file__).resolve().with_name('tracker.db')
DATABASE_PATH = Path(os.environ.get('DATABASE_PATH') or LEGACY.parent.parent / 'TimeMAN-data' / 'tracker.db').expanduser().resolve()


def get_db_connection():
    if not DATABASE_PATH.is_file() or not DATABASE_PATH.stat().st_size:
        raise RuntimeError(f'База TimeMAN не найдена: {DATABASE_PATH}. Проверьте DATABASE_PATH.')
    conn = sqlite3.connect(DATABASE_PATH.as_uri() + '?mode=rw', uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db(create=False):
    if create:
        DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        DATABASE_PATH.touch(exist_ok=False)
        conn = sqlite3.connect(DATABASE_PATH)
    else:
        conn = get_db_connection()
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone():
            conn.close()
            raise RuntimeError('Выбранный файл не содержит базы TimeMAN')
    conn.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, is_admin INTEGER DEFAULT 0)')
    conn.execute('''CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL,
        color TEXT DEFAULT '#4a90e2', project_type TEXT NOT NULL DEFAULT 'personal',
        archived INTEGER NOT NULL DEFAULT 0, FOREIGN KEY(user_id) REFERENCES users(id))''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, project_id INTEGER,
            title TEXT NOT NULL, description TEXT DEFAULT '', priority TEXT DEFAULT 'Обычный',
            due_date TEXT DEFAULT '', due_time TEXT DEFAULT '', status TEXT DEFAULT 'todo', estimated_min INTEGER DEFAULT 0,
            manual_minutes INTEGER DEFAULT 0, is_deleted INTEGER DEFAULT 0, recurrence TEXT DEFAULT 'none',
            assignee_id INTEGER,
            FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(project_id) REFERENCES projects(id)
        )
    ''')
    conn.execute('CREATE TABLE IF NOT EXISTS subtasks (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, title TEXT NOT NULL, is_done INTEGER DEFAULT 0, FOREIGN KEY(task_id) REFERENCES tasks(id))')
    conn.execute('CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, user_id INTEGER, FOREIGN KEY(task_id) REFERENCES tasks(id), FOREIGN KEY(user_id) REFERENCES users(id))')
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

    conn.execute('''CREATE TABLE IF NOT EXISTS project_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        role TEXT NOT NULL DEFAULT 'member',
        can_create_tasks INTEGER NOT NULL DEFAULT 1,
        can_assign_tasks INTEGER NOT NULL DEFAULT 0,
        can_delete_tasks INTEGER NOT NULL DEFAULT 0,
        can_invite_members INTEGER NOT NULL DEFAULT 0,
        can_post_messages INTEGER NOT NULL DEFAULT 0,
        can_remove_members INTEGER NOT NULL DEFAULT 0,
        can_manage_labels INTEGER NOT NULL DEFAULT 0,
        role_name TEXT NOT NULL DEFAULT 'Наблюдатель',
        joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(project_id, user_id),
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS project_invitations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        invited_user_id INTEGER NOT NULL,
        invited_by INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(project_id, invited_user_id),
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY(invited_user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(invited_by) REFERENCES users(id) ON DELETE CASCADE
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS project_roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        can_create_tasks INTEGER NOT NULL DEFAULT 0,
        can_assign_tasks INTEGER NOT NULL DEFAULT 0,
        can_delete_tasks INTEGER NOT NULL DEFAULT 0,
        can_invite_members INTEGER NOT NULL DEFAULT 0,
        can_post_messages INTEGER NOT NULL DEFAULT 0,
        can_remove_members INTEGER NOT NULL DEFAULT 0,
        can_manage_labels INTEGER NOT NULL DEFAULT 0,
        is_default INTEGER NOT NULL DEFAULT 0,
        UNIQUE(project_id, name),
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS project_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS project_message_reads (
        message_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        read_at TEXT NOT NULL,
        PRIMARY KEY(message_id, user_id),
        FOREIGN KEY(message_id) REFERENCES project_messages(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')
    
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
    try: conn.execute("ALTER TABLE projects ADD COLUMN project_type TEXT NOT NULL DEFAULT 'personal'")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE tasks ADD COLUMN assignee_id INTEGER")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE tasks ADD COLUMN due_time TEXT DEFAULT ''")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE sessions ADD COLUMN user_id INTEGER")
    except sqlite3.OperationalError: pass
    for column, definition in (
        ('can_delete_tasks', 'INTEGER NOT NULL DEFAULT 0'),
        ('can_invite_members', 'INTEGER NOT NULL DEFAULT 0'),
        ('can_post_messages', 'INTEGER NOT NULL DEFAULT 0'),
        ('can_remove_members', 'INTEGER NOT NULL DEFAULT 0'),
        ('can_manage_labels', 'INTEGER NOT NULL DEFAULT 0'),
        ('role_name', "TEXT NOT NULL DEFAULT 'Участник'"),
    ):
        try: conn.execute(f'ALTER TABLE project_members ADD COLUMN {column} {definition}')
        except sqlite3.OperationalError: pass
    for column in ('can_remove_members', 'can_manage_labels'):
        try: conn.execute(f'ALTER TABLE project_roles ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0')
        except sqlite3.OperationalError: pass
    try: conn.execute('ALTER TABLE labels ADD COLUMN project_id INTEGER')
    except sqlite3.OperationalError: pass

    # ДЛЯ БОТА
    try: conn.execute("ALTER TABLE users ADD COLUMN telegram_id INTEGER DEFAULT NULL")
    except sqlite3.OperationalError: pass
    try: conn.execute("ALTER TABLE users ADD COLUMN tg_link_code TEXT DEFAULT NULL")
    except sqlite3.OperationalError: pass

    # Existing users own their old projects; seed owner memberships for team projects.
    conn.execute('''INSERT OR IGNORE INTO project_members
                    (project_id, user_id, role, can_create_tasks, can_assign_tasks)
                    SELECT id, user_id, 'owner', 1, 1 FROM projects WHERE project_type = 'team' ''')
    conn.execute('''INSERT OR IGNORE INTO project_roles (project_id, name, is_default)
                    SELECT id, 'Наблюдатель', 1 FROM projects WHERE project_type = 'team' ''')
    conn.execute('''INSERT OR IGNORE INTO project_roles
                    (project_id, name, can_create_tasks, can_assign_tasks, can_delete_tasks,
                     can_invite_members, can_post_messages, can_remove_members, can_manage_labels, is_default)
                    SELECT project_id, role_name, can_create_tasks, can_assign_tasks, can_delete_tasks,
                           can_invite_members, can_post_messages, can_remove_members, can_manage_labels, 0
                    FROM project_members WHERE role != 'owner' AND role_name = 'Участник' ''')
    conn.execute('''UPDATE project_members SET role_name = 'Владелец', can_delete_tasks = 1,
                     can_invite_members = 1, can_post_messages = 1,
                     can_remove_members = 1, can_manage_labels = 1
                     WHERE role = 'owner' ''')
    conn.execute('''UPDATE sessions SET user_id = (
                        SELECT tasks.user_id FROM tasks WHERE tasks.id = sessions.task_id
                    ) WHERE user_id IS NULL''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_project_members_user ON project_members(user_id, project_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_task_project_visible ON tasks(project_id, is_deleted, status)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_notifications_telegram_queue ON notifications(telegram_reminder, telegram_sent, remind_at)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_project_messages_feed ON project_messages(project_id, created_at)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_project_message_reads_user ON project_message_reads(user_id, message_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_labels_project ON labels(project_id, name)')

    conn.execute('''CREATE TABLE IF NOT EXISTS task_assignees (
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        PRIMARY KEY(task_id, user_id))''')
    conn.execute('''INSERT OR IGNORE INTO task_assignees
                    SELECT t.id, t.assignee_id FROM tasks t JOIN project_members pm
                    ON pm.project_id=t.project_id AND pm.user_id=t.assignee_id''')
    # SQLite foreign keys may be disabled on older installations.
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clear_task_assignments AFTER DELETE ON tasks
                    BEGIN DELETE FROM task_assignees WHERE task_id=OLD.id; END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clear_member_assignments AFTER DELETE ON project_members
                    BEGIN
                      DELETE FROM task_assignees WHERE user_id=OLD.user_id
                        AND task_id IN (SELECT id FROM tasks WHERE project_id=OLD.project_id);
                      UPDATE tasks SET assignee_id=NULL WHERE project_id=OLD.project_id AND assignee_id=OLD.user_id;
                    END''')
    for table in ('project_roles', 'project_members'):
        fields = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        if 'can_mute' not in fields:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN can_mute INTEGER NOT NULL DEFAULT 0')
        if table == 'project_members' and 'muted_until' not in fields:
            conn.execute('ALTER TABLE project_members ADD COLUMN muted_until INTEGER NOT NULL DEFAULT 0')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS unique_login ON users(username COLLATE NOCASE)')
    conn.execute('''CREATE TABLE IF NOT EXISTS team_events (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, actor TEXT NOT NULL,
        action TEXT NOT NULL, created TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS events_project ON team_events(project_id,id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS mentions (
        message_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(message_id,user_id))''')
    conn.execute('CREATE INDEX IF NOT EXISTS mentions_user ON mentions(user_id,message_id)')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clear_message AFTER DELETE ON project_messages BEGIN
        DELETE FROM mentions WHERE message_id=OLD.id;
        DELETE FROM project_message_reads WHERE message_id=OLD.id; END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clear_project_events AFTER DELETE ON projects BEGIN
        DELETE FROM team_events WHERE project_id=OLD.id; END''')
    conn.execute('CREATE TABLE IF NOT EXISTS installation (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute("INSERT OR IGNORE INTO installation VALUES ('generation',hex(randomblob(16)))")
    import updates
    updates.migrate(conn)
    from workflow import migrate
    migrate(conn)
    conn.commit()
    conn.close()
