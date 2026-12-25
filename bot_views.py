"""Private Telegram endpoints. Every operation resolves the current account."""
from contextlib import closing
from datetime import timedelta
from flask import request, jsonify
import db
import updates

PAGE = 7


def fail(message):
    return jsonify(success=False, error=message)


def page(c, sql, args, offset, **extra):
    rows = c.execute(sql + ' LIMIT ? OFFSET ?', [*args, PAGE+1, offset]).fetchall()
    return jsonify(success=True, items=[dict(r) for r in rows[:PAGE]], more=len(rows)>PAGE, **extra)


def install(app, api):
    @app.post('/api/bot/manage')
    def bot_manage():
        allowed, error = api.bot_api_allowed()
        if not allowed:
            return error
        data = request.get_json(silent=True) or {}
        tg = data.get('tg_id')
        action = data.get('action')
        key = data.get('id', 0)
        offset = data.get('offset', 0)
        if any(type(n) is not int or n<0 or n>=2**63 for n in (tg,key,offset)) or not tg:
            return fail('Некорректный запрос')
        with closing(db.get_db_connection()) as c, c:
            if action in ('snooze','dismiss','edit'):
                c.execute('BEGIN IMMEDIATE')
            user = c.execute('SELECT * FROM users WHERE telegram_id=?',(tg,)).fetchone()
            if not user:
                return fail('Открой настройки сайта → Telegram и отправь /start КОД')
            uid = user['id']
            now = api.app_now()
            stamp = now.isoformat(timespec='minutes')
            if action in ('projects','choose'):
                sql,args = api.accessible_projects_query(uid)
                if action=='choose':
                    sql += """ AND (p.user_id=? OR EXISTS(SELECT 1 FROM project_members pm
                              WHERE pm.project_id=p.id AND pm.user_id=? AND pm.can_create_tasks=1))"""
                    args += [uid,uid]
                return page(c,'SELECT id,name,project_type FROM ('+sql+') ORDER BY project_type,name,id',args,offset)
            if action in ('mine','today','project'):
                scope,args = api.accessible_tasks_query(uid)
                sql = f"""SELECT id,title,status,due_date,due_time FROM tasks
                    WHERE id IN ({scope}) AND status!='done' AND NOT EXISTS
                    (SELECT 1 FROM projects p WHERE p.id=tasks.project_id AND p.archived=1)"""
                if action=='project':
                    sql += ' AND project_id=?'
                    args.append(key)
                else:
                    sql += """ AND (user_id=? OR assignee_id=? OR EXISTS (SELECT 1 FROM task_assignees
                            WHERE task_id=tasks.id AND user_id=?))"""
                    args += [uid]*3
                    if action=='today':
                        sql += ' AND due_date=?'
                        args.append(stamp[:10])
                writable = action=='project' and key>0 and api.can_create_in_project(c,key,uid)
                return page(c,sql+" ORDER BY coalesce(nullif(due_date,''),'9999'),due_time,id",
                            args,offset,can_create=writable)
            if action=='reminders':
                return page(c,"""SELECT id,message,remind_at FROM notifications WHERE user_id=?
                    AND remind_at>? AND (web=1 OR telegram_reminder=1) ORDER BY remind_at,id""",[uid,stamp],offset)
            if action in ('notice','snooze','dismiss'):
                n=c.execute('SELECT * FROM notifications WHERE id=? AND user_id=?',(key,uid)).fetchone()
                if not n:
                    return fail('Уведомление не найдено')
                if action=='notice':
                    return jsonify(success=True,message=n['message'],time=n['remind_at'])
                if not n['web'] and not n['telegram_reminder']:
                    return fail('Напоминание уже закрыто')
                if action=='dismiss':
                    c.execute('UPDATE notifications SET web=0,is_read=1,telegram_reminder=0,telegram_sent=1 WHERE id=?',(key,))
                    return jsonify(success=True)
                delay=data.get('delay')
                if delay not in (10,30,60,180,1440):
                    return fail('Выбери интервал')
                if n['remind_at'] and n['remind_at']>stamp:
                    return fail('Уже назначено на '+n['remind_at'].replace('T',' '))
                due=(now+timedelta(minutes=delay)).isoformat(timespec='minutes')
                c.execute('UPDATE notifications SET remind_at=?,is_read=0,telegram_sent=0 WHERE id=?',(due,key))
                return jsonify(success=True,time=due)
            if action=='done':
                return api.move_for_user(key,'done',uid,tg)
            if action not in ('task','edit'):
                return fail('Неизвестная команда')
            task=api.get_accessible_task(c,key,uid)
            if not task:
                return fail('Задача недоступна')
            project=api.get_project_access(c,task['project_id'],uid) if task['project_id'] else None
            if project and project['archived']:
                return fail('Проект в архиве')
            editable=api.can_edit_task(c,task,uid)
            if action=='edit':
                if not editable:
                    return fail('Нет прав на редактирование')
                field=data.get('field')
                value=data.get('value','')
                if not isinstance(value,str):
                    return fail('Неверное значение')
                if field=='title' and 1<=len(value.strip())<=500:
                    c.execute('UPDATE tasks SET title=? WHERE id=?',(value.strip(),key))
                elif field=='priority' and value in ('Высокий','Обычный','Низкий'):
                    c.execute('UPDATE tasks SET priority=? WHERE id=?',(value,key))
                elif field=='due':
                    day=clock=''
                    if value:
                        try:
                            due=api.parse_app_datetime(value)
                        except ValueError:
                            return fail('Проверь дату')
                        if due<=now:
                            return fail('Укажи будущий срок')
                        day,clock=due.date().isoformat(),due.strftime('%H:%M')
                    c.execute("""UPDATE tasks SET due_date=?,due_time=?,
                         gantt_start=CASE WHEN gantt_start>? THEN NULL ELSE gantt_start END WHERE id=?""",
                         (day,clock,day,key))
                    if (day,clock)!=(task['due_date'],task['due_time']):
                        for other in set(updates.recipients(c,key))-{uid}:
                            updates.notify(c,other,'change','Изменён срок · '+task['title'],stamp,task['project_id'],key)
                else:
                    return fail('Проверь значение поля')
                task=api.get_accessible_task(c,key,uid)
            names=[r[0] for r in c.execute("""SELECT username FROM users JOIN task_assignees
                      ON users.id=task_assignees.user_id WHERE task_id=?""",(key,))]
            return jsonify(success=True, editable=editable, title=task['title'],priority=task['priority'],
                           status=task['status'],project=project['name'] if project else 'Инбокс',
                           people=names,date=task['due_date'],time=task['due_time'])
