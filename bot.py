import datetime
import os
import re
import secrets
from threading import local
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
import telebot
from telebot import types


BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
SITE_URL = os.environ.get('SITE_URL', 'https://kotiknarcotik.pythonanywhere.com').rstrip('/')
BOT_API_SECRET = BOT_TOKEN
try:
    BOT_TIMEZONE = ZoneInfo(os.environ.get('APP_TIMEZONE', 'Europe/Moscow'))
except ZoneInfoNotFoundError:
    BOT_TIMEZONE = datetime.timezone(datetime.timedelta(hours=3), 'MSK')

if not BOT_TOKEN:
    raise RuntimeError('Set BOT_TOKEN in the environment before starting the bot.')

def parse_reminder_time(value):
    value = value.strip().lower()
    now = datetime.datetime.now(BOT_TIMEZONE)
    if value in {'через 10 минут', '10 минут'}:
        return (now + datetime.timedelta(minutes=10)).replace(second=0, microsecond=0)
    if value in {'через час', 'через 1 час', '1 час'}:
        return (now + datetime.timedelta(hours=1)).replace(second=0, microsecond=0)
    if value.startswith('сегодня '):
        clock = datetime.datetime.strptime(value.split(maxsplit=1)[1], '%H:%M').time()
        return datetime.datetime.combine(now.date(), clock, tzinfo=BOT_TIMEZONE)
    if value.startswith('завтра '):
        clock = datetime.datetime.strptime(value.split(maxsplit=1)[1], '%H:%M').time()
        return datetime.datetime.combine(now.date() + datetime.timedelta(days=1), clock, tzinfo=BOT_TIMEZONE)
    for date_format in ('%d.%m.%Y %H:%M', '%d/%m/%Y %H:%M', '%d.%m %H:%M', '%d/%m %H:%M'):
        try:
            parsed = datetime.datetime.strptime(value, date_format)
            if date_format in {'%d.%m %H:%M', '%d/%m %H:%M'}:
                parsed = parsed.replace(year=now.year)
                if parsed < now.replace(tzinfo=None):
                    parsed = parsed.replace(year=now.year + 1)
            return parsed.replace(tzinfo=BOT_TIMEZONE)
        except ValueError:
            continue
    raise ValueError('Введи «сегодня 18:30», «завтра 09:00» или дату «25.12.2026 18:30»')


bot = telebot.TeleBot(BOT_TOKEN, num_threads=6)
drafts = {}
locks = [threading.Lock() for _ in range(128)]
http = local()
MENU = [('➕ Добавить задачу','new'),('📋 Мои задачи','mine'),('📅 Сегодня','today'),
        ('🔔 Напоминания','reminders'),('📁 Проекты','projects'),('👤 Мой профиль','profile')]
PRIORITIES = ('Высокий','Обычный','Низкий')
STATUS = dict(todo='В планах',in_progress='В работе',review='На проверке',done='Готово')
HOME = ('⌂ Главное меню','home')


class MessageError(Exception):
    pass


def post_api(path, payload):
    if not hasattr(http,'session'):
        http.session=requests.Session()
    # Only retry reads. A timed-out write may already have reached the server.
    read_only=path.endswith(('/profile','/health','/due_notifications')) or (
        path.endswith('/manage') and payload.get('action') in
        ('task','projects','project','choose','today','mine','reminders','notice'))
    for attempt in range(2):
        try:
            response=http.session.post(SITE_URL+path,json=payload,timeout=(4,12),
                                       headers={'X-Bot-Secret':BOT_API_SECRET},allow_redirects=False)
            break
        except (requests.ConnectionError, requests.Timeout):
            if attempt or not read_only:
                raise
            time.sleep(.4)
    if response.status_code in (401,503):
        raise MessageError('Сайт не подтвердил подключение бота. Проверь настройки сервера.')
    data=response.json()
    if isinstance(data,dict) and (data.get('success') is False or data.get('error')):
        error=data.get('error','Не удалось выполнить действие')
        if error in ('User not linked','Missing data'):
            error='Сначала привяжи профиль через /start, затем пришли код из настроек сайта.'
        raise MessageError(error)
    response.raise_for_status()
    return data


def manage(uid,action,key=0,**params):
    return post_api('/api/bot/manage',dict(tg_id=uid,action=action,id=key,**params))


def keyboard(rows):
    kb=types.InlineKeyboardMarkup()
    for row in rows:
        buttons=[]
        for title,action in row:
            params={'url':SITE_URL+action} if action.startswith('/') else {'callback_data':action}
            buttons.append(types.InlineKeyboardButton(title,**params))
        kb.row(*buttons)
    return kb


def show(uid,mid,text,rows=(),back=None):
    rows=list(rows)
    if back:
        rows.append([('‹ Назад',back),HOME] if back!='home' else [HOME])
    kb=keyboard(rows) if rows else None
    if mid:
        try:
            return bot.edit_message_text(text,uid,mid,reply_markup=kb,disable_web_page_preview=True)
        except telebot.apihelper.ApiTelegramException as exc:
            if 'not modified' in exc.description.lower():
                return
            if exc.error_code!=400:
                raise
    return bot.send_message(uid,text,reply_markup=kb,disable_web_page_preview=True)


def short(text,limit=45):
    return text if len(text)<=limit else text[:limit-1]+'…'


def when(value):
    return datetime.datetime.fromisoformat(value).strftime('%d.%m.%Y · %H:%M')


def now():
    return datetime.datetime.now(BOT_TIMEZONE)


def home(uid,mid=None):
    drafts.pop(uid,None)
    show(uid,mid,'⏳ TimeMAN\n\nВыбери раздел или отправь название задачи для быстрого добавления.\n'
         'Например, #Учёба Подготовить доклад ~30м',[MENU[i:i+2] for i in range(0,len(MENU),2)])


def pages(uid,mid,kind,key=0,offset=0):
    data=manage(uid,kind,key,offset=offset)
    title=dict(mine='📋 Мои задачи',today='📅 Сегодня',project='📁 Задачи проекта',
               projects='📁 Проекты',choose='Выбери проект',reminders='🔔 Напоминания')[kind]
    rows=[]
    here=f'{kind}:{key}:{offset}'
    if kind=='project' and data.get('can_create'):
        rows.append([('＋ Добавить в проект',f'projectnew:{key}')])
    if kind=='reminders':
        rows.append([('＋ Новое напоминание','remind')])
    if kind=='choose':
        rows.append([('📥 Инбокс','pick:0')])
    for item in data['items']:
        i=item['id']
        if kind in ('projects','choose'):
            icon='👥' if item['project_type']=='team' else '●'
            rows.append([(icon+' '+short(item['name']),f'pick:{i}' if kind=='choose' else f'project:{i}:0')])
        elif kind=='reminders':
            rows.append([(when(item['remind_at'])+' · '+short(item['message'],30),f'notice:{i}:{offset}')])
        else:
            due=item['due_date']
            prefix=(due[8:10]+'.'+due[5:7]+' '+(item['due_time'] or '')+' · ') if due else ''
            rows.append([(prefix+short(item['title']),f'view:{i}:{here}')])
    if not data['items'] and kind!='choose':
        title+='\n\n'+('Пока нет напоминаний.' if kind=='reminders' else 'Здесь пока пусто.')
    nav=[]
    if offset:nav.append(('‹ Назад по списку',f'{kind}:{key}:{offset-7}'))
    if data['more']:nav.append(('Дальше ›',f'{kind}:{key}:{offset+7}'))
    if nav:rows.append(nav)
    if kind in ('mine','today'):rows.append([MENU[0]])
    show(uid,mid,title,rows,'projects' if kind=='project' else 'new' if kind=='choose' else 'home')


def card(uid,mid,key,back='mine',data=None):
    data=data or manage(uid,'task',key)
    date=datetime.date.fromisoformat(data['date']).strftime('%d.%m.%Y') if data['date'] else 'Без срока'
    people=', '.join('@'+n for n in data['people'])
    text=(f"📌 {short(data['title'],800)}\n\n📁 {data['project']}\n"
          f"◷ {date} {data['time'] or ''}\n{STATUS[data['status']]} · {data['priority']} приоритет")
    if people:text+='\n👥 '+short(people,400)
    rows=[]
    if data['editable']:
        if data['status']!='done':rows.append([('✅ Выполнить',f'done:{key}')])
        rows.extend([[('Название',f'rename:{key}'),('Приоритет',f'priority:{key}')],
                     [('📅 Изменить срок',f'date:{key}')]])
    rows.append([('Открыть на сайте',f'/task/{key}')])
    show(uid,mid,text,rows,back)


def priority(uid,mid,key):
    rows=[[(v,f'rank:{key}:{i}') for i,v in enumerate(PRIORITIES)]]
    show(uid,mid,'Выбери приоритет',rows,f'view:{key}' if key else 'choose')


def dates(uid,mid,state):
    token=state['token']
    state['step']='date'
    rows=[]
    if state['kind']!='reminder':rows.append([('Без срока',f'when:{token}:none')])
    rows.extend([[('Через 10 мин',f'when:{token}:10'),('Через час',f'when:{token}:60')],
                 [('Сегодня',f'when:{token}:0d'),('Завтра',f'when:{token}:1d'),('Послезавтра',f'when:{token}:2d')]])
    back={'reminder':'remind','new':'priority:0','edit':'view:'+str(state.get('id',0))}[state['kind']]
    show(uid,mid,'🗓 Когда напомнить?' if state['kind']=='reminder' else '🗓 Когда срок задачи?',
         rows+[[('Ввести дату и время',f'when:{token}:custom')]],back)


def finish(uid,mid,state,due):
    if due and due<=now():
        raise MessageError('Это время уже прошло. Укажи будущую дату или время.')
    value=due.isoformat(timespec='minutes') if due else ''
    kind=state['kind']
    if kind=='edit':
        result=manage(uid,'edit',state['id'],field='due',value=value)
        drafts.pop(uid,None)
        return card(uid,mid,state['id'],data=result)
    if kind=='reminder':
        post_api('/api/bot/add_reminder',dict(tg_id=uid,text=state['text'],time=value))
        drafts.pop(uid,None)
        return show(uid,mid,'🔔 Напоминание создано\n'+when(value),[[MENU[3]]],'home')
    result=post_api('/api/bot/add_task',dict(tg_id=uid,text=state['text'],due=value,
                    project_id=state.get('project'),priority=state.get('priority','Обычный')))
    drafts.pop(uid,None)
    text='✅ Задача создана\n'+short(result['title'],900)
    if due:text+='\n'+when(value)
    if result.get('estimated_min'):text+=f" · {result['estimated_min']} мин"
    rows=[[('Открыть задачу','view:'+str(result['id']))]] if result.get('id') else []
    show(uid,mid,text,rows,'home')


def checked(uid,token):
    state=drafts.get(uid)
    if not state or state['token']!=token:
        raise MessageError('Эта кнопка устарела. Начни заново через /menu.')
    return state


def new_draft(uid,kind,step,**values):
    drafts[uid]=dict(kind=kind,step=step,token=secrets.token_hex(4),**values)
    return drafts[uid]


def route(uid,mid,action):
    parts=action.split(':')
    name=parts[0]
    state=drafts.get(uid)
    if name=='home':return home(uid,mid)
    if name not in ('pick','choose','when','clock','dates','priority','rank'):
        drafts.pop(uid,None)
    if name in ('mine','today','project','projects','reminders','choose'):
        if name=='choose' and not (state and state.get('text') and state['kind']=='new'):
            return route(uid,mid,'new')
        return pages(uid,mid,name,int(parts[1]) if len(parts)>1 else 0,int(parts[2]) if len(parts)>2 else 0)
    if name=='projectnew':
        new_draft(uid,'new','text',project=int(parts[1]))
        return show(uid,mid,'➕ Введи название задачи для этого проекта',[],f'project:{parts[1]}:0')
    if name=='profile':
        d=post_api('/api/bot/profile',{'tg_id':uid})
        text='👤 Мой профиль\n\n'+('Привязан аккаунт @'+d['username'] if d['linked'] else
             'Открой настройки сайта → Telegram и отправь /start, затем код')
        return show(uid,mid,text,[[('Мой профиль на сайте','/me')]],'home')
    if name in ('settings','toggle'):
        return home(uid,mid)
    if name in ('new','remind'):
        task=name=='new'
        new_draft(uid,'new' if task else 'reminder','text')
        return show(uid,mid,'➕ Введи название задачи' if task else
                    '🔔 О чём напомнить?\nМожно сразу со временем, например «Учёба / завтра 09:00».',[], 'home' if task else 'reminders')
    if name in ('when','clock','dates'):
        state=checked(uid,parts[1])
        if name=='dates':return dates(uid,mid,state)
        value=parts[2]
        if name=='clock':
            return finish(uid,mid,state,datetime.datetime.combine(state['day'],datetime.time(int(value)),BOT_TIMEZONE))
        if value=='custom':
            state['step']='date'
            return show(uid,mid,'Введи «завтра 09:30» или дату и время в формате ДД.ММ.ГГГГ ЧЧ:ММ.',[], 'dates:'+parts[1])
        if value.endswith('d'):
            day=now().date()+datetime.timedelta(days=int(value[:-1]))
            state.update(step='clock',day=day)
            hours=[(f'{h:02d}:00',f"clock:{state['token']}:{h}") for h in (8,9,10,12,14,16,18,19,20,21,22,23)
                   if day>now().date() or h>now().hour]
            return show(uid,mid,day.strftime('%d.%m.%Y')+' · Выбери время или напиши его, например 17:45.',
                        [hours[i:i+3] for i in range(0,len(hours),3)],'dates:'+parts[1])
        return finish(uid,mid,state,None if value=='none' else now()+datetime.timedelta(minutes=int(value)))
    key=int(parts[1])
    if name=='view':return card(uid,mid,key,':'.join(parts[2:]) or 'mine')
    if name=='done':
        manage(uid,'done',key)
        return show(uid,mid,'✅ Задача выполнена',[[('Открыть задачу',f'view:{key}')]],'home')
    if name=='rename':
        new_draft(uid,'edit','rename',id=key)
        return show(uid,mid,'Введи новое название задачи',[],f'view:{key}')
    if name=='date':
        return dates(uid,mid,new_draft(uid,'edit','date',id=key))
    if name=='pick' or (name in ('priority','rank') and not key):
        if not state or state['kind']!='new' or not state.get('text'):
            raise MessageError('Сначала введи название новой задачи.')
        if name=='pick':
            state.update(project=key,step='priority')
            return priority(uid,mid,0)
    if name=='priority':return priority(uid,mid,key)
    if name=='rank':
        value=PRIORITIES[int(parts[2])]
        if key:
            return card(uid,mid,key,data=manage(uid,'edit',key,field='priority',value=value))
        state['priority']=value
        return dates(uid,mid,state)
    if name=='notice':
        n=manage(uid,'notice',key)
        return show(uid,mid,'🔔 '+when(n['time'])+'\n'+n['message'],[[('Отменить напоминание',f'dismiss:{key}')]],'reminders:0:'+parts[2])
    if name=='dismiss':
        manage(uid,'dismiss',key)
        return show(uid,mid,'Напоминание закрыто.',[[MENU[3]]],'home')
    if name=='later':
        return show(uid,None,'Когда напомнить снова?',[
            [('10 мин',f'delay:{key}:10'),('30 мин',f'delay:{key}:30'),('1 час',f'delay:{key}:60')],
            [('3 часа',f'delay:{key}:180'),('Завтра',f'delay:{key}:1440')]],'home')
    if name=='delay':
        r=manage(uid,'snooze',key,delay=int(parts[2]))
        return show(uid,mid,'⏰ Напомню снова · '+when(r['time']),[], 'home')
    raise MessageError('Меню обновилось. Открой /menu.')


def welcome(uid,greeting):
    kb=types.ReplyKeyboardMarkup(resize_keyboard=True)
    for i in range(0,len(MENU),2):
        kb.row(*(label for label,_ in MENU[i:i+2]))
    drafts.pop(uid,None)
    return bot.send_message(uid,greeting,reply_markup=kb)


def link_code(uid,value):
    code=value.strip().upper()
    if not re.fullmatch('[A-Z0-9]{8}',code):
        raise MessageError('Код состоит из 8 латинских букв и цифр. Проверь его и отправь ещё раз.')
    linked=post_api('/api/bot/link',dict(code=code,tg_id=uid))
    return welcome(uid,'✅ Привязан аккаунт @'+linked['username'])


def handle_text(uid,text):
    if not text:return
    if len(text)>500:
        raise MessageError('Сократи сообщение до 500 символов.')
    command=text.split()[0].split('@')[0]
    if text.replace('\ufe0f','')=='⚙ Настройки':
        command='/start'
        text='/start'
    if command=='/start':
        drafts.pop(uid,None)
        parts=text.split(maxsplit=1)
        if len(parts)==2:
            new_draft(uid,'link','code')
            return link_code(uid,parts[1])
        profile=post_api('/api/bot/profile',{'tg_id':uid})
        if profile.get('linked'):
            return welcome(uid,'⏳ TimeMAN · @'+profile['username']+' · Выбери действие ниже.')
        new_draft(uid,'link','code')
        return bot.send_message(uid,'⏳ Привяжи аккаунт TimeMAN\n\nОткрой настройки сайта → Telegram и пришли сюда код из 8 символов отдельным сообщением.',reply_markup=types.ReplyKeyboardRemove())
    if command in ('/cancel','/menu'):return home(uid)
    for label,action in MENU+[('⏰ Напоминание','remind')]:
        if text.replace('\ufe0f','')==label.replace('\ufe0f',''):
            return route(uid,None,action)
    if text.startswith('/'):return home(uid)
    state=drafts.get(uid)
    if not state:return finish(uid,None,{'kind':'new','text':text},None)
    step=state['step']
    if step=='code':return link_code(uid,text)
    if step=='rename':
        key=state['id']
        r=manage(uid,'edit',key,field='title',value=text)
        drafts.pop(uid,None)
        return card(uid,None,key,data=r)
    if step=='text':
        if state['kind']=='new':
            state.update(text=text,step='choose')
            if state.get('project') or text.startswith('#'):
                return priority(uid,None,0)
            return pages(uid,None,'choose')
        sep='|' if '|' in text else ' / ' if ' / ' in text else None
        if sep:
            body,stamp=text.rsplit(sep,1)
            if not body.strip():raise MessageError('Введи текст напоминания')
            state.update(text=body.strip(),step='date')
            return finish(uid,None,state,parse_reminder_time(stamp))
        state['text']=text
        return dates(uid,None,state)
    if step in ('choose','priority'):
        return pages(uid,None,'choose') if step=='choose' else priority(uid,None,0)
    if step=='clock' and re.fullmatch(r'\d{1,2}:\d{2}',text):
        text=state['day'].strftime('%d.%m.%Y ')+text
    return finish(uid,None,state,parse_reminder_time(text))


def run(uid,fn):
    with locks[uid%len(locks)]:
        try:
            fn()
            return
        except MessageError as exc:
            text=str(exc)
        except (requests.RequestException,telebot.apihelper.ApiException):
            text='Связь прервалась. Проверь список перед повторной отправкой.'
        except (ValueError,KeyError,IndexError):
            text='Проверь данные. Для даты используй ДД.ММ.ГГГГ ЧЧ:ММ. Вернуться в меню — /menu.'
        try:show(uid,None,text,[], 'home')
        except telebot.apihelper.ApiException:pass


@bot.message_handler(content_types=['text'],chat_types=['private'])
def receive(message):
    run(message.chat.id,lambda:handle_text(message.chat.id,message.text.strip()))


@bot.callback_query_handler(func=lambda call: True)
def callback(call):
    if not call.message or call.message.chat.type!='private' or call.from_user.id!=call.message.chat.id:return
    try:bot.answer_callback_query(call.id)
    except (requests.RequestException,telebot.apihelper.ApiException):pass
    action={'menu:task':'new','menu:profile':'profile','menu:reminder':'remind'}.get(call.data,call.data)
    if action.startswith(('task:','reminder:')):action='home'
    run(call.from_user.id,lambda:route(call.from_user.id,call.message.message_id,action))


def deliver(n):
    key=n['id']
    match=re.fullmatch(r'/task/(\d+)(?:#.*)?',n.get('target') or '')
    rows=[]
    actions=[]
    if match and n.get('can_finish'):
        actions.append(('✅ Выполнить','done:'+match[1]))
    elif n.get('kind')=='reminder':
        actions.append(('✓ Готово',f'dismiss:{key}'))
    actions.append(('⏰ Отложить',f'later:{key}'))
    rows.append(actions)
    target=n.get('target') or '/'
    if not target.startswith('/') or target.startswith('//'):target='/'
    rows.append([('Открыть на сайте',target),HOME])
    heading='🔔 TimeMAN' if not n['remind_at'] else '⏰ '+when(n['remind_at'])
    show(n['telegram_id'],None,heading+'\n\n'+short(n['message'],3400),rows)


def deliver_due_reminders():
    sent=set()
    retry={}
    while True:
        try:
            batch=post_api('/api/bot/due_notifications',{})
            if not isinstance(batch,list):raise MessageError('Неверный формат очереди')
            retry={key:until for key,until in retry.items() if until>time.monotonic()}
            for n in batch:
                key=(n['id'],n['remind_at'],n['telegram_id'])
                if retry.get(key,0)>time.monotonic():continue
                try:
                    if key not in sent:
                        deliver(n)
                        sent.add(key)
                    post_api('/api/bot/mark_notification_sent',dict(
                        tg_id=n['telegram_id'],notification_id=n['id'],expected=n['remind_at']))
                    sent.discard(key)
                    retry.pop(key,None)
                except Exception as exc:
                    retry[key]=time.monotonic()+60
                    print('Повтор доставки или подтверждения',n['id'],type(exc).__name__)
        except Exception as exc:
            print('Очередь временно недоступна:',type(exc).__name__)
        time.sleep(20)


if __name__=='__main__':
    print('TimeMAN 0.2.3 ·',SITE_URL)
    try:
        post_api('/api/bot/health',{})
        print('Сайт доступен')
    except (requests.RequestException,ValueError,MessageError):
        print('Проверь SITE_URL и BOT_TOKEN. Повтор подключения автоматический.')
    threading.Thread(target=deliver_due_reminders,daemon=True,name='telegram-reminders').start()
    bot.infinity_polling(timeout=25,long_polling_timeout=20)
