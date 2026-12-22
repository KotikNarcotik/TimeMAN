import datetime
import os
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

bot = telebot.TeleBot(BOT_TOKEN)
pending_task = {}
pending_reminder = {}


def main_keyboard():
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True)
    keyboard.row('➕ Добавить задачу', '👤 Мой профиль')
    keyboard.row('⏰ Напоминание')
    return keyboard


def normalize_button_text(value):
    """Ignore whitespace and emoji presentation selectors in Telegram button text."""
    return ''.join((value or '').split()).replace('\ufe0e', '').replace('\ufe0f', '')


def menu_buttons():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.row(
        types.InlineKeyboardButton('➕ Добавить задачу', callback_data='menu:task'),
        types.InlineKeyboardButton('👤 Мой профиль', callback_data='menu:profile'),
    )
    keyboard.row(types.InlineKeyboardButton('⏰ Напоминание', callback_data='menu:reminder'))
    return keyboard


def post_api(path, payload):
    response = requests.post(
        f'{SITE_URL}{path}', json=payload, timeout=15,
        headers={'X-Bot-Secret': BOT_API_SECRET},
    )
    try:
        data = response.json()
    except ValueError:
        response.raise_for_status()
        raise
    response.raise_for_status()
    if isinstance(data, dict) and data.get('success') is False:
        return data
    return data


def profile_text(tg_id):
    data = post_api('/api/bot/profile', {'tg_id': tg_id})
    if data.get('linked'):
        return f"✅ Бот привязан к профилю сайта: «{data['username']}»."
    return 'Аккаунт пока не привязан. Открой настройки сайта и выполни /start КОД.'


def prompt_for_task(chat_id):
    pending_task[chat_id] = {'step': 'title'}
    pending_reminder.pop(chat_id, None)
    bot.send_message(
        chat_id,
        'Напиши задачу одним сообщением. Можно указать проект через #ИмяПроекта, '
        'а примерное время в конце через ~30м, ~2ч или ~1д.\n'
        'Например: #Учеба Написать план ~30м\n\n'
        'Отмена: /cancel',
        reply_markup=main_keyboard(),
    )


def prompt_for_reminder(chat_id):
    pending_reminder[chat_id] = {'step': 'text'}
    pending_task.pop(chat_id, None)
    bot.send_message(
        chat_id,
        'Что нужно напомнить? Пришли текст одним сообщением.\n'
        'Потом выберешь готовое время или введёшь дату и время. Отмена: /cancel',
        parse_mode='HTML',
        reply_markup=main_keyboard(),
    )


def reminder_time_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.row(
        types.InlineKeyboardButton('Через 10 минут', callback_data='reminder:10m'),
        types.InlineKeyboardButton('Через час', callback_data='reminder:1h'),
    )
    keyboard.row(
        types.InlineKeyboardButton('Сегодня 18:00', callback_data='reminder:today18'),
        types.InlineKeyboardButton('Завтра 09:00', callback_data='reminder:tomorrow09'),
    )
    return keyboard


def task_deadline_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.row(
        types.InlineKeyboardButton('Без дедлайна', callback_data='task:skip'),
        types.InlineKeyboardButton('Сегодня 18:00', callback_data='task:today18'),
    )
    keyboard.row(types.InlineKeyboardButton('Завтра 09:00', callback_data='task:tomorrow09'))
    return keyboard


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


def save_reminder(chat_id, tg_id, remind_at):
    state = pending_reminder.get(chat_id)
    if not state or not state.get('text'):
        return
    if state.get('saving'):
        return
    state['saving'] = True
    remind_at = remind_at.astimezone(BOT_TIMEZONE)
    try:
        data = post_api('/api/bot/add_reminder', {
            'tg_id': tg_id,
            'text': state['text'],
            'time': remind_at.isoformat(timespec='minutes'),
        })
        if data.get('success'):
            pending_reminder.pop(chat_id, None)
            bot.send_message(chat_id, f"✅ Напоминание сохранено на {remind_at.strftime('%d.%m.%Y в %H:%M')}.",
                             reply_markup=main_keyboard())
        else:
            state['saving'] = False
            bot.send_message(chat_id, f"❌ {data.get('error', 'Не удалось создать напоминание')}. Введи другое время или /cancel.")
    except (requests.RequestException, ValueError, RuntimeError) as error:
        state['saving'] = False
        print(f'Reminder request failed: {error}')
        bot.send_message(chat_id, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())


def save_task(chat_id, tg_id, due_at=None):
    state = pending_task.get(chat_id)
    if not state or not state.get('text'):
        return
    if state.get('saving'):
        return
    state['saving'] = True
    payload = {'tg_id': tg_id, 'text': state['text']}
    if due_at:
        payload['due'] = due_at.astimezone(BOT_TIMEZONE).isoformat(timespec='minutes')
    try:
        data = post_api('/api/bot/add_task', payload)
        if data.get('success'):
            pending_task.pop(chat_id, None)
            estimate = data.get('estimated_min', 0)
            suffix = f' · оценка {estimate} мин' if estimate else ''
            deadline = f" · срок {due_at.strftime('%d.%m.%Y %H:%M')}" if due_at else ''
            bot.send_message(chat_id, f"✅ Задача добавлена: {data['title']}{suffix}{deadline}", reply_markup=main_keyboard())
        else:
            state['saving'] = False
            bot.send_message(chat_id, f"❌ {data.get('error', 'Не удалось добавить задачу')}. Попробуй ещё раз или /cancel.")
    except (requests.RequestException, ValueError, RuntimeError) as error:
        state['saving'] = False
        print(f'Task request failed: {error}')
        bot.send_message(chat_id, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())


def show_profile(chat_id, tg_id):
    try:
        bot.send_chat_action(chat_id, 'typing')
        bot.send_message(chat_id, profile_text(tg_id), reply_markup=main_keyboard())
    except (requests.RequestException, ValueError) as error:
        print(f'Profile request failed: {error}')
        bot.send_message(chat_id, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())


def deliver_due_reminders():
    while True:
        try:
            notifications = post_api('/api/bot/due_notifications', {})
            if not isinstance(notifications, list):
                raise RuntimeError(notifications.get('error', 'Invalid notification response'))
            for notification in notifications:
                try:
                    if notification.get('remind_at'):
                        scheduled_at = datetime.datetime.fromisoformat(notification['remind_at'])
                        notification_text = (
                            f"⏰ Напоминание · {scheduled_at.strftime('%d.%m.%Y %H:%M')}\n"
                            f"{notification['message']}"
                        )
                    else:
                        notification_text = f"🔔 Уведомление TimeMAN\n{notification['message']}"
                    bot.send_message(notification['telegram_id'], notification_text)
                    acknowledged = post_api('/api/bot/mark_notification_sent', {
                        'tg_id': notification['telegram_id'],
                        'notification_id': notification['id'],
                    })
                    if not acknowledged.get('success'):
                        print(f"Could not acknowledge notification {notification.get('id')}: {acknowledged}")
                except (KeyError, ValueError, telebot.apihelper.ApiException, requests.RequestException) as error:
                    print(f"Could not deliver notification {notification.get('id')}: {error}")
        except (requests.RequestException, ValueError, RuntimeError) as error:
            print(f'Reminder polling failed: {error}')
        time.sleep(20)


@bot.message_handler(commands=['start'])
def start(message):
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) > 1:
        try:
            data = post_api('/api/bot/link', {'code': parts[1], 'tg_id': message.from_user.id})
            if data.get('success'):
                bot.reply_to(
                    message,
                    f"✅ Telegram привязан к аккаунту «{data['username']}».\n"
                    'Выбери действие кнопкой ниже или отправь текст задачи.',
                    reply_markup=main_keyboard(),
                )
                bot.send_message(message.chat.id, 'Меню TimeMAN:', reply_markup=menu_buttons())
            else:
                bot.reply_to(message, f"❌ {data.get('error', 'Не удалось привязать аккаунт')}",
                             reply_markup=main_keyboard())
        except (requests.RequestException, ValueError) as error:
            print(f'Telegram linking failed: {error}')
            bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())
        return

    bot.reply_to(
        message,
        'Привет! Привяжи аккаунт командой /start КОД_ИЗ_НАСТРОЕК_САЙТА.\n'
        'После привязки здесь можно создавать задачи, проверять профиль и ставить напоминания.',
        reply_markup=main_keyboard(),
    )
    bot.send_message(message.chat.id, 'Меню TimeMAN:', reply_markup=menu_buttons())


@bot.message_handler(commands=['cancel'])
def cancel(message):
    pending_task.pop(message.chat.id, None)
    pending_reminder.pop(message.chat.id, None)
    bot.reply_to(message, 'Действие отменено.', reply_markup=main_keyboard())


@bot.message_handler(func=lambda message: normalize_button_text(message.text) == normalize_button_text('👤 Мой профиль'))
def show_profile_button(message):
    show_profile(message.chat.id, message.from_user.id)


@bot.message_handler(func=lambda message: normalize_button_text(message.text) == normalize_button_text('➕ Добавить задачу'))
def add_task_button(message):
    prompt_for_task(message.chat.id)


@bot.message_handler(func=lambda message: normalize_button_text(message.text) == normalize_button_text('⏰ Напоминание'))
def reminder_button(message):
    prompt_for_reminder(message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data in {'menu:task', 'menu:profile', 'menu:reminder'})
def menu_callback(call):
    bot.answer_callback_query(call.id, text='Открываю…')
    if call.data == 'menu:task':
        prompt_for_task(call.message.chat.id)
    elif call.data == 'menu:reminder':
        prompt_for_reminder(call.message.chat.id)
    else:
        show_profile(call.message.chat.id, call.from_user.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith('reminder:'))
def reminder_time_callback(call):
    bot.answer_callback_query(call.id, text='Сохраняю напоминание…')
    chat_id = call.message.chat.id
    state = pending_reminder.get(chat_id)
    if not state or not state.get('text'):
        bot.send_message(chat_id, 'Сначала нажми «⏰ Напоминание» и введи текст.')
        return
    value = {
        'reminder:10m': 'через 10 минут',
        'reminder:1h': 'через час',
        'reminder:today18': 'сегодня 18:00',
        'reminder:tomorrow09': 'завтра 09:00',
    }.get(call.data)
    if not value:
        return
    try:
        save_reminder(chat_id, call.from_user.id, parse_reminder_time(value))
    except ValueError as error:
        bot.send_message(chat_id, f'❌ {error}')


@bot.callback_query_handler(func=lambda call: call.data.startswith('task:'))
def task_deadline_callback(call):
    bot.answer_callback_query(call.id, text='Сохраняю задачу…')
    chat_id = call.message.chat.id
    value = call.data.split(':', 1)[1]
    if value == 'skip':
        save_task(chat_id, call.from_user.id)
        return
    time_value = {'today18': 'сегодня 18:00', 'tomorrow09': 'завтра 09:00'}.get(value)
    if not time_value:
        return
    try:
        save_task(chat_id, call.from_user.id, parse_reminder_time(time_value))
    except ValueError as error:
        bot.send_message(chat_id, f'❌ {error}')


@bot.message_handler(content_types=['text'])
def handle_text(message):
    text = (message.text or '').strip()
    if not text:
        return

    task_state = pending_task.get(message.chat.id)
    if task_state:
        if task_state.get('step') == 'title':
            task_state['text'] = text
            task_state['step'] = 'deadline'
            bot.send_message(
                message.chat.id,
                'Когда срок задачи? Можно выбрать вариант ниже или ввести «сегодня 18:30», '
                '«завтра 09:00» или дату «25.12.2026 18:30».',
                reply_markup=task_deadline_keyboard(),
            )
            return
        try:
            save_task(message.chat.id, message.from_user.id, parse_reminder_time(text))
        except ValueError as error:
            bot.reply_to(message, f'❌ {error}. Попробуй ещё раз или нажми /cancel.')
        return

    reminder_state = pending_reminder.get(message.chat.id)
    if reminder_state:
        if reminder_state.get('step') == 'text':
            separator = '|' if '|' in text else (' / ' if ' / ' in text else None)
            if separator:
                reminder_text, time_text = text.rsplit(separator, 1)
                try:
                    reminder_state['text'] = reminder_text.strip()
                    if not reminder_state['text']:
                        raise ValueError('Сначала введи текст напоминания')
                    save_reminder(message.chat.id, message.from_user.id, parse_reminder_time(time_text))
                except ValueError as error:
                    bot.reply_to(message, f'❌ {error}. Попробуй ещё раз или нажми /cancel.')
                return
            reminder_state['text'] = text
            reminder_state['step'] = 'time'
            bot.send_message(
                message.chat.id,
                'Когда прислать напоминание? Нажми быстрый вариант или введи время, например '
                '<code>сегодня 18:30</code>, <code>завтра 09:00</code>, '
                '<code>25.12.2026 18:30</code> или <code>25/12/2026 18:30</code>.',
                parse_mode='HTML', reply_markup=reminder_time_keyboard(),
            )
            return
        try:
            bot.send_chat_action(message.chat.id, 'typing')
            # Keep the old one-message form working for existing users.
            separator = '|' if '|' in text else (' / ' if ' / ' in text else None)
            if separator:
                reminder_text, time_text = text.rsplit(separator, 1)
                reminder_state['text'] = reminder_text.strip()
            else:
                time_text = text
            if not reminder_state.get('text'):
                raise ValueError('Сначала введи текст напоминания')
            save_reminder(message.chat.id, message.from_user.id, parse_reminder_time(time_text))
        except ValueError as error:
            bot.reply_to(message, f'❌ {error}. Попробуй ещё раз или нажми /cancel.')
        return

    try:
        bot.send_chat_action(message.chat.id, 'typing')
        data = post_api('/api/bot/add_task', {'tg_id': message.from_user.id, 'text': text})
        if data.get('success'):
            estimate = data.get('estimated_min', 0)
            suffix = f' · оценка {estimate} мин' if estimate else ''
            bot.reply_to(message, f"✅ Задача добавлена: {data['title']}{suffix}", reply_markup=main_keyboard())
        else:
            bot.reply_to(message, f"❌ {data.get('error', 'Не удалось добавить задачу')}", reply_markup=main_keyboard())
    except (requests.RequestException, ValueError) as error:
        print(f'Task request failed: {error}')
        bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())


if __name__ == '__main__':
    print(f'Бот запущен. Сайт: {SITE_URL}')
    try:
        health = post_api('/api/bot/health', {})
        print('Связь с сайтом и API уведомлений настроена.' if health.get('success') else
              f"Проверка API сайта вернула ошибку: {health.get('error', health)}")
    except requests.RequestException as error:
        print(f'Проверка API сайта не прошла: {error}. Проверь BOT_TOKEN в WSGI-конфигурации сайта.')
    threading.Thread(target=deliver_due_reminders, daemon=True, name='telegram-reminders').start()
    bot.infinity_polling(timeout=30, long_polling_timeout=30)
