import os

import requests
import telebot
from telebot import types


BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
SITE_URL = os.environ.get('SITE_URL', 'https://kotiknarcotik.pythonanywhere.com').rstrip('/')

if not BOT_TOKEN:
    raise RuntimeError('Set BOT_TOKEN in the environment before starting the bot.')

bot = telebot.TeleBot(BOT_TOKEN)
pending_task = set()


def main_keyboard():
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True)
    keyboard.row('➕ Добавить задачу', '👤 Мой профиль')
    return keyboard


def post_api(path, payload):
    response = requests.post(f'{SITE_URL}{path}', json=payload, timeout=10)
    response.raise_for_status()
    return response.json()


@bot.message_handler(commands=['start'])
def start(message):
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) > 1:
        try:
            data = post_api('/api/bot/link', {'code': parts[1], 'tg_id': message.from_user.id})
            if data.get('success'):
                bot.reply_to(message,
                             f"✅ Telegram привязан к аккаунту «{data['username']}».\n"
                             "Чтобы добавить задачу, нажми кнопку ниже или отправь текст напрямую.\n"
                             "Пример: #Учеба Написать план ~30м",
                             reply_markup=main_keyboard())
            else:
                bot.reply_to(message, f"❌ {data.get('error', 'Не удалось привязать аккаунт')}" )
        except requests.RequestException:
            bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.')
        return

    bot.reply_to(message,
                 'Привет! Привяжи аккаунт командой /start КОД_ИЗ_НАСТРОЕК_САЙТА.\n'
                 'После привязки здесь можно создавать задачи и проверять аккаунт.',
                 reply_markup=main_keyboard())


@bot.message_handler(func=lambda message: message.text == '👤 Мой профиль')
def show_profile(message):
    try:
        data = post_api('/api/bot/profile', {'tg_id': message.from_user.id})
        if data.get('linked'):
            bot.reply_to(message, f"✅ Бот привязан к профилю сайта: «{data['username']}».",
                         reply_markup=main_keyboard())
        else:
            bot.reply_to(message, 'Аккаунт пока не привязан. Открой настройки сайта и выполни /start КОД.',
                         reply_markup=main_keyboard())
    except requests.RequestException:
        bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.',
                     reply_markup=main_keyboard())


@bot.message_handler(func=lambda message: message.text == '➕ Добавить задачу')
def request_task(message):
    pending_task.add(message.from_user.id)
    bot.reply_to(message,
                 'Напиши задачу одним сообщением. Можно указать проект через #ИмяПроекта, '
                 'а примерное время в конце через ~30м, ~2ч или ~1д.',
                 reply_markup=main_keyboard())


@bot.message_handler(content_types=['text'])
def add_task(message):
    text = (message.text or '').strip()
    if not text:
        return
    pending_task.discard(message.from_user.id)
    try:
        data = post_api('/api/bot/add_task', {'tg_id': message.from_user.id, 'text': text})
        if data.get('success'):
            estimate = data.get('estimated_min', 0)
            suffix = f" · оценка {estimate} мин" if estimate else ''
            bot.reply_to(message, f"✅ Задача добавлена: {data['title']}{suffix}",
                         reply_markup=main_keyboard())
        else:
            bot.reply_to(message, f"❌ {data.get('error', 'Не удалось добавить задачу')}",
                         reply_markup=main_keyboard())
    except requests.RequestException:
        bot.reply_to(message, '❌ Не удалось связаться с сайтом. Попробуй позже.',
                     reply_markup=main_keyboard())


if __name__ == '__main__':
    print('Бот запущен...')
    bot.infinity_polling()
