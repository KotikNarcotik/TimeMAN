"""Account preferences, delivery rules and task events for 0.2.1."""
import json
from datetime import datetime, timedelta
from flask import request, session, has_request_context

EVENTS = dict(assign='Назначение и снятие', change='Изменение срока', invite='Приглашения',
 role='Изменение роли', remove='Исключение из проекта', mention='Упоминания',
 comment='Комментарии', reply='Ответы', unlock='Разблокировка', branch='Завершение ветки',
 deadline='Скоро дедлайн', overdue='Просроченные задачи', reminder='Напоминания')
BACKGROUNDS = ['Северное сияние','Волны','Туманность','Океан','Закат','Минимализм','Космос','Технологии']
COLORS = ['#6366f1','#2563eb','#008891','#16835d','#c45c12','#d54155','#be438b','#596478']
WIDGETS = dict(late='Просроченные',day='Сегодня',pins='Закреплённые',soon='Ближайшие сроки',
 reminders='Напоминания',week='Неделя')
FIELDS = dict(counts='Скрыть счётчики задач в проектах',compact='Компактные карточки',motion='Отключить анимации',clock='Скрыть часы',
 stats='Скрыть статистику',people='Скрыть участников на карточках',tags='Скрыть метки на карточках')
DEFAULTS = dict(theme='local',bg=0,accent=0,intensity=100,glass=65,tone=0,name='',off=[],mute=[],
 quiet=False,start='23:00',end='08:00',dnd=False,hide=[],widgets=[],private=False)

def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS tickets(
        id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, category TEXT NOT NULL, subject TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'waiting', updated TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS ticket_posts(
        id INTEGER PRIMARY KEY, ticket INTEGER NOT NULL, uid INTEGER NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS ticket_thread ON ticket_posts(ticket,id)")
    c.execute("CREATE INDEX IF NOT EXISTS user_tickets ON tickets(uid,updated)")
    c.execute("""CREATE TRIGGER IF NOT EXISTS clean_tickets AFTER DELETE ON users BEGIN
        DELETE FROM ticket_posts WHERE ticket IN (SELECT id FROM tickets WHERE uid=OLD.id);
        DELETE FROM tickets WHERE uid=OLD.id; END""")
    c.execute("CREATE INDEX IF NOT EXISTS project_open_tasks ON tasks(project_id,is_deleted,status)")

    for table,cols in {
        'users':{'prefs':"TEXT DEFAULT '{}'",'joined':'TEXT','focus_count':'INTEGER DEFAULT 0'},
        'tasks':{'gantt_start':'TEXT','team_pin':'INTEGER DEFAULT 0','completed':'TEXT'},
        'notifications':{'kind':"TEXT DEFAULT 'reminder'",'target':"TEXT DEFAULT ''",'web':'INTEGER DEFAULT 1',
                         'event_key':'TEXT','amount':'INTEGER DEFAULT 1','pid':'INTEGER'}
    }.items():
        existing={r[1] for r in c.execute('PRAGMA table_info('+table+')')}
        for k,t in cols.items():
            if k not in existing:c.execute(f'ALTER TABLE {table} ADD COLUMN {k} {t}')
    for sql in [
        'CREATE TABLE IF NOT EXISTS pins(uid INTEGER,tid INTEGER,PRIMARY KEY(uid,tid))',
        'CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY AUTOINCREMENT,tid INTEGER,uid INTEGER,body TEXT,parent INTEGER,created TEXT,edited INTEGER DEFAULT 0)',
        'CREATE INDEX IF NOT EXISTS by_thread ON comments(tid,id)',
        'CREATE INDEX IF NOT EXISTS pin_task ON pins(tid)',
        'CREATE INDEX IF NOT EXISTS notice_user ON notifications(user_id,id)',
        'CREATE INDEX IF NOT EXISTS upcoming ON tasks(due_date,is_deleted,status)',
        'CREATE UNIQUE INDEX IF NOT EXISTS event_once ON notifications(user_id,event_key)',
        """CREATE TRIGGER IF NOT EXISTS unpin_done AFTER UPDATE OF status ON tasks WHEN NEW.status='done' BEGIN
           DELETE FROM pins WHERE tid=NEW.id; UPDATE tasks SET team_pin=0 WHERE id=NEW.id; END""",
        """CREATE TRIGGER IF NOT EXISTS detach_project AFTER UPDATE OF project_id ON tasks WHEN NEW.project_id IS NOT OLD.project_id BEGIN
           DELETE FROM pins WHERE tid=NEW.id; DELETE FROM comments WHERE tid=NEW.id; UPDATE tasks SET team_pin=0 WHERE id=NEW.id; END""",
        """CREATE TRIGGER IF NOT EXISTS clean_discussion AFTER DELETE ON tasks BEGIN
           DELETE FROM pins WHERE tid=OLD.id; DELETE FROM comments WHERE tid=OLD.id; END""",
        """CREATE TRIGGER IF NOT EXISTS clean_author AFTER DELETE ON users BEGIN
           DELETE FROM pins WHERE uid=OLD.id; DELETE FROM comments WHERE uid=OLD.id; END"""
    ]: c.execute(sql)

def prefs(row):
    return {**DEFAULTS,**json.loads(row['prefs'] or '{}')} if row else DEFAULTS.copy()

def settings():
    f=request.form
    result=DEFAULTS.copy()
    for k,n in [('accent',7),('bg',7),('intensity',100),('glass',95),('tone',2)]:
        result[k]=min(n,max(0,f.get(k,DEFAULTS[k],type=int)))
    for k in ('start','end'):
        try:result[k]=datetime.strptime(f.get(k,''),'%H:%M').strftime('%H:%M')
        except ValueError:pass
    if f.get('theme') in ('local','light','dark','system'):result['theme']=f['theme']
    for k in ('quiet','private','dnd'):result[k]=k in f
    result.update(name=f.get('display_name','').strip()[:36],mute=f.getlist('mute',type=int),
        hide=f.getlist('hide'),widgets=[k for k in WIDGETS if k not in f.getlist('widget')],
        off=[k+ch for k in EVENTS for ch in ('web','tg') if k+ch not in f])
    return json.dumps(result)

def silent(p,now):
    t=now.strftime('%H:%M')
    a,b=p['start'],p['end']
    return p['dnd'] or (p['quiet'] and (a<=t<b if a<b else t>=a or t<b))

def notify(c,uid,kind,text,now,pid=None,tid=None,target='',key=None,automatic=False):
    if not automatic and has_request_context() and session.get('user_id')==uid:return
    row=c.execute('SELECT prefs FROM users WHERE id=?',(uid,)).fetchone()
    if not row:return
    p=prefs(row)
    if pid in p['mute']:return
    web=kind+'web' not in p['off']
    tg=kind+'tg' not in p['off']
    if not web and not tg:return
    target=target or (f'/task/{tid}' if tid else '')
    if kind=='comment':
        recent=c.execute("""SELECT id FROM notifications WHERE user_id=? AND kind='comment' AND target=?
            AND is_read=0 AND created_at>? ORDER BY id DESC LIMIT 1""",(uid,target,(datetime.fromisoformat(now)-timedelta(minutes=3)).isoformat())).fetchone()
        if recent:
            c.execute('UPDATE notifications SET amount=amount+1,created_at=? WHERE id=?',(now,recent[0]))
            return
    c.execute("""INSERT OR IGNORE INTO notifications(user_id,message,created_at,kind,target,web,telegram_reminder,event_key,pid)
        VALUES(?,?,?,?,?,?,?,?,?)""",(uid,text,now,kind,target,web,tg,key,pid))

def recipients(c,tid):
    ids={r[0] for r in c.execute('SELECT user_id FROM task_assignees WHERE task_id=?',(tid,))}
    if not ids:
        owner=c.execute("""SELECT CASE WHEN p.project_type='team' THEN p.user_id ELSE t.user_id END
                           FROM tasks t LEFT JOIN projects p ON t.project_id=p.id WHERE t.id=?""",(tid,)).fetchone()
        if owner:ids.add(owner[0])
    return ids

def deadlines(c,now,uid=None):
    today=now.date()
    limit=(today+timedelta(days=3)).isoformat()
    query="""SELECT t.id,t.title,t.project_id,t.due_date,t.due_time,u.id AS uid,u.deadline_notify_hours
      FROM tasks t LEFT JOIN projects p ON t.project_id=p.id LEFT JOIN task_assignees a ON a.task_id=t.id
      JOIN users u ON u.id=coalesce(a.user_id,CASE WHEN p.project_type='team' THEN p.user_id ELSE t.user_id END)
      WHERE t.is_deleted=0 AND t.status!='done' AND coalesce(p.archived,0)=0 AND t.due_date BETWEEN ? AND ?"""
    params=[(today-timedelta(days=1)).isoformat(),limit]
    if uid:query+=' AND u.id=?';params.append(uid)
    for r in c.execute(query,params):
        try:due=datetime.fromisoformat(r['due_date']+'T'+(r['due_time'] or '23:59'))
        except ValueError:continue
        if now<due-timedelta(hours=r['deadline_notify_hours'] or 1):continue
        event='overdue' if now>=due else 'deadline'
        key=f"{event}-{r['id']}-{due}"
        if c.execute('SELECT 1 FROM notifications WHERE user_id=? AND event_key=?',(r['uid'],key)).fetchone():continue
        title=('Просрочено' if event=='overdue' else 'Скоро срок')+' · '+r['title']+due.strftime(' · %d.%m %H:%M')
        notify(c,r['uid'],event,title,now.isoformat(),r['project_id'],r['id'],key=key,automatic=True)
    c.commit()

def decorate(c,tasks,uid):
    pins={r[0] for r in c.execute('SELECT tid FROM pins WHERE uid=?',(uid,))}
    for t in tasks:
        t['pinned']=t['id'] in pins
    tasks.sort(key=lambda t:(not t['pinned'],not t['team_pin']))

def dashboard(c,uid,tasks,now):
    date=now.date().isoformat()
    eligible=[t for t in tasks if t['project_type']!='team' or t['mine']]
    pending=sorted((t for t in eligible if t['status']!='done'),key=lambda t:(t['due_date'] or '9999',t['due_time'] or '23:59'))
    done=[t for t in eligible if t['status']=='done' and t['completed']==date]
    day=[t for t in pending if t['due_date']==date and not t['is_overdue']]
    return dict(day=day+done,late=[t for t in pending if t['is_overdue']],done=len(done),date=now.strftime('%d.%m.%Y'),
        pins=[t for t in pending if t['pinned'] or t['team_pin']],
        soon=[t for t in pending if (t['due_date'] or '')>date][:6],
        reminders=c.execute("""SELECT message,remind_at FROM notifications WHERE user_id=? AND remind_at>=?
            ORDER BY remind_at LIMIT 6""",(uid,now.isoformat())).fetchall(),
        week=[(d.strftime('%d.%m'),sum(t['completed']==d.isoformat() and t['status']=='done' for t in eligible))
              for d in [now.date()-timedelta(days=i) for i in reversed(range(7))]])
