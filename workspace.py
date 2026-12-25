"""Private profile and team interactions."""
from contextlib import closing
from flask import abort, request, session, redirect, flash, url_for, jsonify, render_template, g
import db, updates, workflow, time, json

def install(app, api):
    @app.after_request
    def static_cache(response):
        if request.endpoint=='static' and response.status_code==200:
            response.cache_control.max_age=604800 if request.args.get('v') else 3600
            response.cache_control.public=True
        return response

    @app.context_processor
    def preferences():
        if 'prefs' not in g:
            g.prefs=updates.DEFAULTS.copy()
            if session.get('user_id'):
                with closing(db.get_db_connection()) as c:
                    g.prefs=updates.prefs(c.execute('SELECT prefs FROM users WHERE id=?',(session['user_id'],)).fetchone())
        return dict(pref=g.prefs,options=updates,timeline_today=api.app_now().date().isoformat())

    @app.post('/me/theme')
    @app.post('/me/focus')
    def account_event():
        uid=session.get('user_id')
        if not uid:abort(401)
        with closing(db.get_db_connection()) as c:
            if request.path.endswith('/focus'):
                c.execute('UPDATE users SET focus_count=focus_count+1 WHERE id=?',(uid,))
            else:
                mode=request.form.get('theme')
                if mode not in ('dark','light'):abort(400)
                c.execute("UPDATE users SET prefs=json_set(prefs,'$.theme',?) WHERE id=?",(mode,uid))
            c.commit()
        return jsonify(success=True)

    @app.get('/me')
    def profile():
        uid=session.get('user_id')
        if not uid:return redirect('/login')
        with closing(db.get_db_connection()) as c:
            user=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
            sql,args=api.accessible_tasks_query(uid)
            done=c.execute(f"""SELECT count(*) FROM tasks t WHERE id IN ({sql}) AND status='done'
                AND (user_id=? OR EXISTS(SELECT 1 FROM task_assignees WHERE task_id=t.id AND user_id=?))""",(*args,uid,uid)).fetchone()[0]
            teams=c.execute('SELECT count(*) FROM project_members WHERE user_id=?',(uid,)).fetchone()[0]
            mins=c.execute("""SELECT coalesce(sum((julianday(coalesce(ended_at,?))-julianday(started_at))*1440),0)
                FROM sessions WHERE user_id=?""",(api.app_now().isoformat(),uid)).fetchone()[0]
            return render_template('profile.html',person=user,teams=teams,done=done,minutes=int(mins))

    @app.get('/task/<int:tid>/quick/<action>')
    def quick_task(tid,action):
        uid=session.get('user_id')
        if not uid:abort(401)
        with closing(db.get_db_connection()) as c:
            t=api.get_accessible_task(c,tid,uid)
            if not t:abort(404)
            people,chosen,projects=[],set(),[]
            if action=='people':
                if t['project_type']!='team' or not api.can_assign_in_project(c,t['project_id'],uid):abort(403)
                people=list(api.roster(c,t['project_id']).values())
                chosen={r[0] for r in c.execute('SELECT user_id FROM task_assignees WHERE task_id=?',(tid,))}
            elif action in ('date','move'):
                if not api.can_edit_task(c,t,uid):abort(403)
                if action=='move':
                    sql,params=api.accessible_projects_query(uid)
                    projects=[p for p in c.execute(sql,params) if api.can_create_in_project(c,p['id'],uid)]
            else:abort(404)
            return render_template('quick.html',task=t,action=action,people=people,chosen=chosen,projects=projects)

    @app.post('/task/<int:tid>/pin')
    def pin(tid):
        uid=session.get('user_id')
        if not uid:abort(401)
        with closing(db.get_db_connection()) as c:
            c.execute('BEGIN IMMEDIATE')
            t=api.get_accessible_task(c,tid,uid)
            if not t or t['status']=='done':abort(403)
            if request.form.get('scope')=='team':
                if t['project_type']!='team' or not api.can_edit_task(c,t,uid):abort(403)
                c.execute('UPDATE tasks SET team_pin=1-team_pin WHERE id=?',(tid,))
            elif not c.execute('DELETE FROM pins WHERE tid=? AND uid=?',(tid,uid)).rowcount:
                c.execute('INSERT INTO pins VALUES(?,?)',(uid,tid))
            c.commit()
        return jsonify(success=True)

    @app.post('/task/<int:tid>/comments')
    def comment(tid):
        uid=session.get('user_id')
        if not uid:abort(401)
        back=url_for('task_detail',task_id=tid,_anchor='discussion')
        with closing(db.get_db_connection()) as c:
            c.execute('BEGIN IMMEDIATE')
            task=api.get_accessible_task(c,tid,uid)
            if not task or task['project_type']!='team':abort(403)
            pid=task['project_id']
            project=api.get_project_access(c,pid,uid)
            if not project or project['archived']:abort(403)
            owner=project['role']=='owner'
            f=request.form
            cid=f.get('id',type=int)
            parent=f.get('parent',type=int)
            body=f.get('body','').strip()
            if cid:
                old=c.execute('SELECT * FROM comments WHERE id=? AND tid=? AND uid=?',(cid,tid,uid)).fetchone()
                if not old:abort(403)
                if f.get('delete'):
                    if not owner and not project['own_delete']:abort(403)
                    c.execute('DELETE FROM comments WHERE id=?',(cid,))
                    c.commit()
                    return redirect(back)
            if not workflow.can_post(project) or not owner and project['muted_until']>time.time():abort(403)
            if not body or len(body)>1200:abort(400)
            if cid:
                c.execute('UPDATE comments SET body=?,edited=1 WHERE id=?',(body,cid))
            else:
                now=int(time.time())
                if not owner and project['last_post']+project['slow']>now:
                    flash('В чате действует пауза. Попробуй чуть позже.')
                    return redirect(back)
                people=api.roster(c,pid)
                members={p['id'] for p in people.values()}
                recipients={u:'comment' for u in (updates.recipients(c,tid)|{task['user_id']}) & members}
                if parent:
                    prev=c.execute('SELECT uid FROM comments WHERE id=? AND tid=?',(parent,tid)).fetchone()
                    if not prev:abort(400)
                    if prev[0] in members:recipients[prev[0]]='reply'
                if project['allow_mentions']:
                    for match in api.MENTION.finditer(body):
                        name=match[1].lower()
                        if name in people:recipients[people[name]['id']]='mention'
                cid=c.execute('INSERT INTO comments(tid,uid,body,parent,created) VALUES(?,?,?,?,?)',
                    (tid,uid,body,parent,api.app_now().strftime('%d.%m.%Y %H:%M'))).lastrowid
                c.execute('UPDATE project_members SET last_post=? WHERE project_id=? AND user_id=?',(now,pid,uid))
                for u,k in recipients.items():
                    target=f'/task/{tid}#discussion' if k=='comment' else f'/task/{tid}#comment-{cid}'
                    text={'comment':'Комментарий','reply':'Ответ','mention':'Упоминание'}[k]+' · '+task['title']
                    updates.notify(c,u,k,text,api.app_now().isoformat(),pid,tid,target=target)
            c.commit()
        return redirect(back)
