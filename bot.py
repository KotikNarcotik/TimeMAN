import datetime
import os
import threading
import time

import requests
import telebot
from telebot import types


BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
SITE_URL = os.environ.get('SITE_URL', 'https://kotiknarcotik.pythonanywhere.com').rstrip('/')
BOT_API_SECRET = BOT_TOKEN

if not BOT_TOKEN:
    raise RuntimeError('Set BOT_TOKEN in the environment before starting the bot.')

bot = telebot.TeleBot(BOT_TOKEN)
pending_task = set()
pending_reminder = set()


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
    if not response.ok and not isinstance(data, dict):
        response.raise_for_status()
    return data


def profile_text(tg_id):
    data = post_api('/api/bot/profile', {'tg_id': tg_id})
    if data.get('linked'):
        return f"✅ Бот привязан к профилю сайта: «{data['username']}»."
    return 'Аккаунт пока не привязан. Открой настройки сайта и выполни /start КОД.'


def prompt_for_task(chat_id):
    pending_task.add(chat_id)
    pending_reminder.discard(chat_id)
    bot.send_message(
        chat_id,
        'Напиши задачу одним сообщением. Можно указать проект через #ИмяПроекта, '
        'а примерное время в конце через ~30м, ~2ч или ~1д.\n'
        'Например: #Учеба Написать план ~30м\n\n'
        'Отмена: /cancel',
        reply_markup=main_keyboard(),
    )


def prompt_for_reminder(chat_id):
    pending_reminder.add(chat_id)
    pending_task.discard(chat_id)
    bot.send_message(
        chat_id,
        'Пришли текст напоминания и время в одном сообщении:\n'
        '<code>Текст напоминания | ДД.ММ.ГГГГ ЧЧ:ММ</code>\n'
        'Например: <code>Позвонить Саше | 25.12.2026 18:30</code>\n'
        'Время указывается по часовому поясу сайта. Отмена: /cancel',
        parse_mode='HTML',
        reply_markup=main_keyboard(),
    )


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
    pending_task.discard(message.chat.id)
    pending_reminder.discard(message.chat.id)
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


@bot.message_handler(content_types=['text'])
def handle_text(message):
    text = (message.text or '').strip()
    if not text:
        return

    if message.chat.id in pending_reminder:
        pending_reminder.discard(message.chat.id)
        try:
            bot.send_chat_action(message.chat.id, 'typing')
            reminder_text, separator, time_text = text.rpartition('|')
            if not separator or not reminder_text.strip():
                raise ValueError('Ожидается формат: текст | ДД.ММ.ГГГГ ЧЧ:ММ')
            remind_at = datetime.datetime.strptime(time_text.strip(), '%d.%m.%Y %H:%M')
            data = post_api('/api/bot/add_reminder', {
                'tg_id': message.from_user.id,
                'text': reminder_text.strip(),
                'time': remind_at.isoformat(timespec='minutes'),
            })
            if data.get('success'):
                bot.reply_to(message, f"✅ Напоминание сохранено на {remind_at.strftime('%d.%m.%Y в %H:%M')}.",
                             reply_markup=main_keyboard())
            else:
                bot.reply_to(message, f"❌ {data.get('error', 'Не удалось создать напоминание')}",
                             reply_markup=main_keyboard())
        except ValueError as error:
            bot.reply_to(message, f'❌ {error}. Нажми «⏰ Напоминание» и попробуй ещё раз.',
                         reply_markup=main_keyboard())
        except requests.RequestException as error:
            print(f'Reminder request failed: {error}')
            bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.', reply_markup=main_keyboard())
        return

    pending_task.discard(message.chat.id)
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
    threading.Thread(target=deliver_due_reminders, daemon=True, name='telegram-reminders').start()
    bot.infinity_polling(timeout=30, long_polling_timeout=30)
