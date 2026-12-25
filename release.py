"""TimeMAN: personal project order, calendar moves and private support."""
from contextlib import closing
from datetime import date, time
import json
from flask import abort, request, session, redirect, render_template, jsonify
import db, updates

STATES = dict(waiting='Ожидает ответа', active='В работе', solved='Решено', closed='Закрыто')
CATEGORIES = dict(bug='Ошибка', other='Обращение')


def user():
    return session.get('user_id') or abort(401)


def install(app, api):
    @app.post('/api/projects/order')
    def order_projects():
        uid = user()
        ids = request.get_json()
        if not isinstance(ids, list) or any(type(i) is not int for i in ids):
            abort(400)
        with closing(db.get_db_connection()) as c, c:
            allowed = {r['id'] for r in c.execute(*api.accessible_projects_query(uid))}
            if set(ids) != allowed or len(ids) != len(allowed):
                abort(409)
            c.execute("UPDATE users SET prefs=json_set(prefs,'$.project_order',json(?)) WHERE id=?",
                      (json.dumps(ids), uid))
        return jsonify(ok=True)

    @app.post('/api/calendar_tasks/<int:tid>')
    def calendar_move(tid):
        uid = user()
        f = request.form
        try:
            day = date.fromisoformat(f['date']).isoformat()
            clock = time.fromisoformat(f['time']).strftime('%H:%M') if f['time'] else ''
        except ValueError:
            abort(400)
        with closing(db.get_db_connection()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            t = api.get_accessible_task(c, tid, uid)
            if not t:
                abort(404)
            if not api.can_edit_task(c, t, uid):
                abort(403)
            if t['due_date'] != f['oldDate'] or (t['due_time'] or '') != f['oldTime']:
                abort(409)
            if (t['due_date'], t['due_time'] or '') != (day, clock):
                c.execute("""UPDATE tasks SET due_date=?,due_time=?,
                    gantt_start=CASE WHEN gantt_start>? THEN NULL ELSE gantt_start END WHERE id=?""",
                          (day, clock, day, tid))
                for recipient in updates.recipients(c, tid):
                    updates.notify(c, recipient, 'change', 'Изменён срок · '+t['title'],
                                   api.app_now().isoformat(), t['project_id'], tid)
        return jsonify(ok=True)

    @app.route('/support', defaults={'tid': None}, methods=['GET','POST'])
    @app.route('/support/<int:tid>', methods=['GET','POST'])
    def support(tid):
        uid = session.get('user_id')
        if not uid:
            return redirect('/login')
        with closing(db.get_db_connection()) as c, c:
            if request.method == 'POST':
                c.execute('BEGIN IMMEDIATE')
            admin = c.execute("SELECT id FROM users WHERE username='admin' AND is_admin=1").fetchone()
            aid = admin['id'] if admin else None
            staff = uid == aid
            query = 'SELECT t.*,u.username FROM tickets t JOIN users u ON u.id=t.uid WHERE 1=1'
            args = []
            if not staff:
                query += ' AND t.uid=?'
                args.append(uid)
            ticket = None
            if tid is not None:
                ticket = c.execute(query+' AND t.id=?', args+[tid]).fetchone()
                if not ticket:
                    abort(404)
            if request.method == 'POST':
                body = request.form.get('body','').strip()
                stamp = api.app_now().isoformat(timespec='seconds')
                state = request.form.get('state')
                if state and (not staff or state not in STATES):
                    abort(403)
                if len(body)>3000 or (not body and not (ticket and state)):
                    abort(400)
                if not ticket:
                    subject = request.form.get('subject','').strip()
                    kind = request.form.get('category')
                    if not 1<=len(subject)<=100 or kind not in CATEGORIES:
                        abort(400)
                    tid = c.execute('INSERT INTO tickets(uid,category,subject,updated) VALUES(?,?,?,?)',
                                    (uid,kind,subject,stamp)).lastrowid
                    target, text = aid, 'Новое обращение'
                else:
                    if ticket['state']=='closed' and not staff:
                        abort(409)
                    if not body and state==ticket['state']:
                        return redirect(f'/support/{tid}')
                    state = state or ('active' if staff else 'waiting')
                    c.execute('UPDATE tickets SET state=?,updated=? WHERE id=?',(state,stamp,tid))
                    target = ticket['uid'] if staff else aid
                    text = ('Ответ поддержки' if staff else 'Новое сообщение') if body else STATES[state]
                if body:
                    c.execute('INSERT INTO ticket_posts(ticket,uid,body,created) VALUES(?,?,?,?)',
                              (tid,uid,body,stamp))
                if target and target!=uid:
                    c.execute("""INSERT INTO notifications(user_id,message,created_at,target,kind,telegram_reminder)
                                 VALUES(?,?,?,?,'support',0)""",
                              (target,f'{text} · обращение №{tid}',stamp,f'/support/{tid}'))
                return redirect(f'/support/{tid}')
            status = request.args.get('state','')
            if status in STATES:
                query += ' AND t.state=?'
                args.append(status)
            tickets = [] if ticket else c.execute(query+' ORDER BY t.updated DESC,t.id DESC',args).fetchall()
            posts = c.execute("""SELECT p.*,u.username FROM ticket_posts p LEFT JOIN users u ON u.id=p.uid
                                 WHERE ticket=? ORDER BY p.id""",(tid,)).fetchall() if ticket else []
            return render_template('support.html', ticket=ticket,tickets=tickets,posts=posts,
                                   staff=staff,states=STATES,kinds=CATEGORIES,status=status)
