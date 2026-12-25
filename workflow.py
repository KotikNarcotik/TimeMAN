import updates
from collections import defaultdict
from graphlib import TopologicalSorter, CycleError

GROUPS = {
    'Задачи': {'can_create_tasks':'Создавать и редактировать', 'can_assign_tasks':'Назначать ответственных',
               'can_delete_tasks':'Удалять задачи', 'can_structure':'Управлять ветками и зависимостями'},
    'Команда': {'can_invite_members':'Приглашать участников', 'can_remove_members':'Удалять участников'},
    'Модерация': {'can_mute':'Ограничивать отправку сообщений'},
    'Проект': {'can_manage_labels':'Управлять тегами проекта'}
}
RIGHTS = tuple(k for group in GROUPS.values() for k in group)
PRESETS = {'Наблюдатель': [], 'Исполнитель':['can_create_tasks'],
           'Модератор':['can_create_tasks','can_invite_members','can_remove_members','can_mute'],
           'Руководитель':list(RIGHTS)}


def migrate(conn):
    flag = 'INTEGER NOT NULL DEFAULT 0'
    fields = {
        'projects': {'branches':flag, 'dependencies':flag, 'chat_mode':"TEXT NOT NULL DEFAULT 'all'",
                     'allow_mentions':'INTEGER DEFAULT 1', 'own_delete':'INTEGER DEFAULT 1', 'slow':flag},
        'project_roles': {'can_structure':flag},
        'project_members': {'can_structure':flag, 'last_post':flag},
        'tasks': {'parent_id':'INTEGER'}
    }
    for table, additions in fields.items():
        existing = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        for k, kind in additions.items():
            if k not in existing:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {k} {kind}')
    conn.execute('''CREATE TABLE IF NOT EXISTS task_edges (
                    task_id INTEGER, required_id INTEGER, PRIMARY KEY(task_id,required_id))''')
    conn.execute('CREATE INDEX IF NOT EXISTS edge_reverse ON task_edges(required_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS task_parent ON tasks(parent_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS checks_by_task ON subtasks(task_id,is_done)')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clear_links AFTER DELETE ON tasks BEGIN
                    DELETE FROM task_edges WHERE task_id=OLD.id OR required_id=OLD.id;
                    UPDATE tasks SET parent_id=NULL WHERE parent_id=OLD.id; END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS move_links AFTER UPDATE OF project_id ON tasks
                    WHEN NEW.project_id IS NOT OLD.project_id BEGIN
                    DELETE FROM task_edges WHERE task_id=OLD.id OR required_id=OLD.id;
                    UPDATE tasks SET parent_id=NULL WHERE parent_id=OLD.id OR id=OLD.id; END''')


def can_post(project):
    return not project['archived'] and (project['role']=='owner' or project['chat_mode']=='all'
            or (project['chat_mode']=='roles' and project['can_post_messages']))


class Graph:
    def __init__(self, conn, pid):
        self.pid = pid
        self.nodes = {}
        self.children = defaultdict(list)
        self.needs = defaultdict(list)
        self.blocks = defaultdict(list)
        self.parent = {}
        self.branches = self.dependencies = False
        if not pid:
            return
        flags = conn.execute('SELECT branches,dependencies FROM projects WHERE id=?',(pid,)).fetchone()
        if not flags or not any(flags):
            return
        self.branches, self.dependencies = flags
        self.nodes = {r['id']:dict(r) for r in conn.execute('''SELECT id,title,status,parent_id,user_id,due_date,
                    EXISTS(SELECT 1 FROM subtasks WHERE task_id=t.id AND is_done=0) AS unchecked
                    FROM tasks t WHERE project_id=? AND is_deleted=0 ORDER BY id''',(pid,))}
        if self.branches:
            for i,t in self.nodes.items():
                if t['parent_id'] in self.nodes:
                    self.parent[i] = t['parent_id']
                    self.children[t['parent_id']].append(i)
        if self.dependencies:
            for a,b in conn.execute('''SELECT task_id,required_id FROM task_edges JOIN tasks ON id=task_id
                                       WHERE project_id=?''',(pid,)):
                if a in self.nodes and b in self.nodes:
                    self.needs[a].append(b)
                    self.blocks[b].append(a)

    def pending(self, i):
        return [b for b in self.needs.get(i,()) if self.nodes[b]['status'] != 'done']

    def locked(self, i):
        return self.nodes.get(i,{}).get('status') == 'todo' and bool(self.pending(i))

    def descendants(self, i):
        for child in self.children.get(i,()):
            yield child
            yield from self.descendants(child)

    def info(self, i):
        children = self.children.get(i,[])
        return dict(locked=self.locked(i), reasons=[self.nodes[j]['title'] for j in self.pending(i)],
                    branch_total=len(children), branch_done=sum(self.nodes[j]['status']=='done' for j in children),
                    parent=self.parent.get(i))

    def reconcile(self, conn, now, log):
        after = Graph(conn,self.pid)
        if not after.nodes:
            return
        order = TopologicalSorter({i:after.children[i]+after.needs[i] for i in after.nodes}).static_order()
        for i in order:
            node = after.nodes[i]
            if after.children[i]:
                complete = not node['unchecked'] and all(after.nodes[c]['status']=='done' for c in after.children[i])
                status = node['status']
                if complete and not after.locked(i):
                    status = 'done'
                elif not complete and status == 'done':
                    status = 'todo'
                if status != node['status']:
                    conn.execute('UPDATE tasks SET status=?,completed=? WHERE id=?',(status,now[:10] if status=='done' else None,i))
                    node['status'] = status
                    if status=='done':
                        conn.execute('UPDATE sessions SET ended_at=? WHERE task_id=? AND ended_at IS NULL',(now,i))
                        for uid in updates.recipients(conn,i):
                            updates.notify(conn,uid,'branch','Ветка завершена · '+node['title'],now,self.pid,i,automatic=True)
            if self.locked(i) and not after.pending(i) and node['status']!='done':
                for uid in updates.recipients(conn,i):
                    updates.notify(conn,uid,'unlock','Задача разблокирована · '+node['title'],now,self.pid,i,automatic=True)

    def candidates(self,me,action):
        # A new outgoing edge must not point back to an ancestor or successor.
        excluded=set()
        todo=[me]
        while todo:
            i=todo.pop()
            if i in excluded: continue
            excluded.add(i)
            todo.extend(self.blocks[i])
            if i in self.parent: todo.append(self.parent[i])
        for i,node in self.nodes.items():
            if i in excluded: continue
            if action=='attach':
                if node['parent_id'] or (self.children[i] and (me in self.parent or any(self.children[j] for j in self.children[i]))): continue
            elif i in self.needs[me] or (self.nodes[me]['status']!='todo' and node['status']!='done'): continue
            yield node


def validate(conn, pid):
    # Include dormant links so enabling a feature cannot introduce a cycle.
    parents = dict(conn.execute('SELECT id,parent_id FROM tasks WHERE project_id=?',(pid,)))
    graph = TopologicalSorter()
    for i,p in parents.items():
        if p is not None:
            graph.add(p,i)
            if parents.get(parents.get(p)) is not None:
                raise ValueError('В ветке может быть не более трёх уровней')
    for a,b in conn.execute('SELECT task_id,required_id FROM task_edges JOIN tasks ON id=task_id WHERE project_id=?',(pid,)):
        graph.add(a,b)
    try:
        graph.prepare()
    except CycleError:
        raise ValueError('Эта связь создаст замкнутый круг')

