import os
import urllib.request

os.makedirs('static/vendor/fonts', exist_ok=True)

files = {
    'sortable.min.js': 'https://cdn.jsdelivr.net/npm/sortablejs@latest/Sortable.min.js',
    'fullcalendar.min.js': 'https://cdn.jsdelivr.net/npm/fullcalendar@6.1.10/index.global.min.js',
    'chart.js': 'https://cdn.jsdelivr.net/npm/chart.js',
    'quill.snow.css': 'https://cdn.jsdelivr.net/npm/quill@1.3.7/dist/quill.snow.css',
    'quill.js': 'https://cdn.jsdelivr.net/npm/quill@1.3.7/dist/quill.js',
    'frappe-gantt.css': 'https://cdn.jsdelivr.net/npm/frappe-gantt@0.6.1/dist/frappe-gantt.css',
    'frappe-gantt.min.js': 'https://cdn.jsdelivr.net/npm/frappe-gantt@0.6.1/dist/frappe-gantt.min.js',
    'fonts/Phosphor.woff2': 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/Phosphor.woff2',
    'fonts/Phosphor.woff': 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/Phosphor.woff',
}

print("Начинаем загрузку библиотек...")
for filename, url in files.items():
    filepath = os.path.join('static/vendor', filename)
    try:
        print(f"Загрузка {filename}...")
        urllib.request.urlretrieve(url, filepath)
    except Exception as e:
        print(f"Ошибка при скачивании {filename}: {e}")

# АВТОМАТИЧЕСКОЕ ИСПРАВЛЕНИЕ ПУТЕЙ В CSS ИКОНОК
print("Настройка стилей для иконок...")
css_url = 'https://unpkg.com/@phosphor-icons/web@2.1.1/src/regular/style.css'
css_path = 'static/vendor/phosphor.css'
try:
    with urllib.request.urlopen(css_url) as response:
        css_content = response.read().decode('utf-8')
        # Меняем относительные пути на абсолютные для Flask
        css_content = css_content.replace('url("fonts/', 'url("/static/vendor/fonts/')
        with open(css_path, 'w', encoding='utf-8') as f:
            f.write(css_content)
    print("Стили иконок успешно обновлены!")
except Exception as e:
    print(f"Ошибка CSS: {e}")

print("Готово! Все файлы скачаны и настроены.")