import os
import urllib.request

# Создаем папки
os.makedirs('static/vendor', exist_ok=True)
os.makedirs('static/vendor/fonts', exist_ok=True)

files = {
    # Основные
    'sortable.min.js': 'https://cdn.jsdelivr.net/npm/sortablejs@latest/Sortable.min.js',
    'fullcalendar.min.js': 'https://cdn.jsdelivr.net/npm/fullcalendar@6.1.10/index.global.min.js',
    'chart.js': 'https://cdn.jsdelivr.net/npm/chart.js',
    
    # Иконки
    'phosphor.css': 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/style.css',
    'fonts/Phosphor.woff2': 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/Phosphor.woff2',
    'fonts/Phosphor.woff': 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/Phosphor.woff',

    # Резервные ссылки (cdnjs) для тех, что не скачались
    'frappe-gantt.css': 'https://cdnjs.cloudflare.com/ajax/libs/frappe-gantt/0.6.1/frappe-gantt.css',
    'frappe-gantt.min.js': 'https://cdnjs.cloudflare.com/ajax/libs/frappe-gantt/0.6.1/frappe-gantt.min.js',
    'quill.snow.css': 'https://cdnjs.cloudflare.com/ajax/libs/quill/1.3.7/quill.snow.min.css',
    'quill.js': 'https://cdnjs.cloudflare.com/ajax/libs/quill/1.3.7/quill.min.js',
}

print("Скачиваем библиотеки...")
for filename, url in files.items():
    filepath = os.path.join('static/vendor', filename)
    try:
        print(f"Загрузка {filename}...")
        urllib.request.urlretrieve(url, filepath)
    except Exception as e:
        print(f"Ошибка при скачивании {filename}: {e}")

print("Готово! Все файлы скачаны локально.")