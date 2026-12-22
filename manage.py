"""Offline maintenance. Never imported by the web app."""
import argparse
import datetime
import getpass
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import tempfile

import db

path = db.DATABASE_PATH


def reset_once(source):
    source = Path(source).resolve(strict=True)
    if source != path and path.exists():
        raise SystemExit(f'Уже есть база {path}. Сброс отменён.')
    if source != path and db.LEGACY.exists() and source != db.LEGACY:
        raise SystemExit('Обнаружено несколько баз. Уточните DATABASE_PATH.')
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri()+'?mode=rw', uri=True)) as conn:
        conn.execute('PRAGMA secure_delete=ON')
        conn.execute('BEGIN EXCLUSIVE')
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = set('users projects tasks sessions labels task_labels subtasks notifications project_members project_roles project_messages project_invitations project_message_reads task_assignees mentions team_events'.split())
        if not {'users','tasks','projects','task_labels','sessions'} <= tables or tables - expected - {'sqlite_sequence','sqlite_stat1'}:
            raise SystemExit('Неизвестная структура или сброс уже выполнен.')
        if 'tg_link_code' not in {r[1] for r in conn.execute('PRAGMA table_info(users)')}:
            raise SystemExit('Не найдена схема TimeMAN.')
        for name in sorted(tables & expected):
            conn.execute(f'DELETE FROM "{name}"')
        conn.execute('CREATE TABLE installation (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        conn.execute("INSERT INTO installation VALUES ('reset','done')")
        conn.commit()
        conn.execute('VACUUM')
    if source != path:
        source.rename(path)
    db.init_db()
    print('Сброс завершён.', path)


def backup():
    folder = path.parent / 'backups'
    folder.mkdir(exist_ok=True)
    destination = folder / f'timeman-{datetime.date.today()}.db'
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        with closing(db.get_db_connection()) as live, closing(sqlite3.connect(tmp)) as copy:
            live.execute("SELECT value FROM installation WHERE key='generation'")
            live.backup(copy, pages=128)
            if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('Ошибка проверки копии')
        os.replace(tmp, destination)
        for old in sorted(folder.glob('timeman-????-??-??.db'))[:-7]:
            old.unlink()
        print(destination)
    finally:
        tmp.unlink(missing_ok=True)


def local_backups():
    import time
    import logging
    while True:
        try:
            today = path.parent / 'backups' / f'timeman-{datetime.date.today()}.db'
            if not today.exists():
                with closing(db.get_db_connection()) as conn:
                    populated = conn.execute('SELECT 1 FROM users LIMIT 1').fetchone()
                if populated:
                    backup()
        except (OSError, sqlite3.Error, RuntimeError):
            logging.exception('Не удалось создать копию базы TimeMAN')
        time.sleep(3600)


def admin():
    from werkzeug.security import generate_password_hash
    password = getpass.getpass('Пароль admin (8–64 символа): ')
    if not 8 <= len(password) <= 64:
        raise SystemExit('Нужно от 8 до 64 символов.')
    with closing(db.get_db_connection()) as conn:
        if conn.execute("SELECT 1 FROM users WHERE username='admin' COLLATE NOCASE").fetchone():
            raise SystemExit('admin уже зарегистрирован.')
        conn.execute("INSERT INTO users(username,password_hash,is_admin) VALUES ('admin',?,1)",
                     (generate_password_hash(password),))
        conn.commit()
    print('Аккаунт admin создан.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['reset-once', 'backup', 'admin', 'init'])
    parser.add_argument('--erase', type=Path)
    args = parser.parse_args()
    if args.action == 'reset-once':
        if not args.erase:
            parser.error('Укажите --erase и путь к старой базе TimeMAN')
        reset_once(args.erase)
    elif args.action == 'init':
        if db.LEGACY.exists():
            raise SystemExit('В папке проекта уже есть база. Уточните DATABASE_PATH.')
        db.init_db(create=True)
    elif args.action == 'backup':
        backup()
    else:
        admin()
