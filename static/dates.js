(() => {
    if (!window.HTMLDialogElement) return;
    const zone = document.currentScript.dataset.zone;
    const now = () => new Date(new Date().toLocaleString('sv-SE', {timeZone: zone}).replace(' ', 'T'));
    const pad = n => String(n).padStart(2, '0');
    const key = d => [d.getFullYear(), pad(d.getMonth()+1), pad(d.getDate())].join('-');
    const shift = (date, days) => new Date(date.getFullYear(), date.getMonth(), date.getDate()+days, 12);
    function caption(date, time) {
        const today = now();
        const label = date === key(today) ? 'Сегодня' : date === key(shift(today,1)) ? 'Завтра' :
            new Date(date+'T12:00').toLocaleDateString('ru', {day:'numeric', month:'short', year:date.slice(0,4) === String(today.getFullYear()) ? undefined : 'numeric'});
        return label + (time ? ', '+time : '');
    }
    const panel = document.createElement('dialog');
    panel.className = 'date-panel';
    panel.setAttribute('aria-labelledby','date-title');
    panel.innerHTML = `
      <form method="dialog">
        <header><strong id="date-title"></strong><button type="button" aria-label="Закрыть" data-close>×</button></header>
        <div class="date-shortcuts"><button type="button" data-days="0">Сегодня</button><button type="button" data-days="1">Завтра</button><button type="button" data-days="7">Через неделю</button></div>
        <header><button type="button" data-step="-1" aria-label="Предыдущий месяц">‹</button><b aria-live="polite"></b><button type="button" data-step="1" aria-label="Следующий месяц">›</button></header>
        <div class="date-days"></div>
        <label>Время <input type="time" step="60"></label>
        <small role="alert"></small>
        <footer><button type="button" data-clear>Сбросить</button><button class="btn-primary">Готово</button></footer>
      </form>`;
    document.body.append(panel);
    const get = selector => panel.querySelector(selector);
    const clock = get('input');
    let active, selected, month;
    function draw() {
        get('b').textContent = month.toLocaleDateString('ru', {month:'long',year:'numeric'});
        const grid = get('.date-days');
        grid.replaceChildren();
        const today = key(now());
        for (const name of ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']) {
            const day = document.createElement('span');
            day.textContent = name;
            grid.append(day);
        }
        for (let i=0; i<42; i++) {
            const date = shift(month, i-(month.getDay()+6)%7);
            const day = document.createElement('button');
            day.type = 'button';
            day.textContent = date.getDate();
            day.dataset.date = key(date);
            day.classList.toggle('outside',date.getMonth() !== month.getMonth());
            day.setAttribute('aria-label',date.toLocaleDateString('ru',{dateStyle:'long'}));
            day.setAttribute('aria-pressed',String(day.dataset.date === selected));
            if (day.dataset.date === today) day.setAttribute('aria-current','date');
            day.disabled = active.reminder && day.dataset.date < today;
            grid.append(day);
        }
        get('small').textContent = '';
    }
    function choose(date) {
        selected = date;
        month = new Date(date.slice(0,7)+'-01T12:00');
        draw();
    }
    panel.onclick = event => {
        event.stopPropagation();
        const button = event.target.closest('button');
        if (event.target === panel) panel.close();
        if (!button) return;
        const data = button.dataset;
        if ('close' in data) panel.close();
        if ('clear' in data) { active.save('',''); panel.close(); }
        if ('days' in data) choose(key(shift(now(),Number(data.days))));
        if (data.date) choose(data.date);
        if (data.step) { month.setMonth(month.getMonth()+Number(data.step)); draw(); }
    };
    panel.onkeydown = e => e.stopPropagation();
    get('form').onsubmit = e => {
        e.preventDefault();
        if (active.reminder && new Date(selected+'T'+clock.value) <= now()) {
            get('small').textContent = 'Выбери время в будущем';
            return;
        }
        active.save(selected, clock.value);
        panel.close();
    };
    document.querySelectorAll('input[name=due_date], #reminder-time').forEach(field => {
        const locked = field.disabled;
        const reminder = field.id === 'reminder-time';
        const time = field.form.querySelector('[name=due_time]');
        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.disabled = locked;
        trigger.className = 'date-trigger';
        trigger.setAttribute('aria-haspopup','dialog');
        trigger.innerHTML = '<i class="ph ph-calendar-blank"></i><span></span><i class="ph ph-caret-down"></i>';
        field.before(trigger);
        field.type = 'hidden';
        if (time) time.type = 'hidden';
        const values = () => reminder ? field.value.split('T') : [field.value, time.value];
        const refresh = () => {
            const [date, hour] = values();
            trigger.querySelector('span').textContent = date ? caption(date,hour) : reminder ? 'Дата и время' : 'Срок';
        };
        field.addEventListener('change', refresh);
        refresh();
        trigger.onclick = () => {
            const [date, hour] = values();
            active = {reminder, save(date,hour) {
                field.value = reminder && date ? date+'T'+hour : date;
                if (time) time.value = hour;
                field.dispatchEvent(new Event('change',{bubbles:true}));
                refresh();
            }};
            const suggested = now();
            suggested.setMinutes(suggested.getMinutes() + (reminder ? 30 : 0));
            get('strong').textContent = reminder ? 'Когда напомнить' : 'Срок задачи';
            clock.parentNode.firstChild.textContent = reminder ? 'Время' : 'Время (по желанию)';
            clock.required = reminder;
            clock.value = hour || (reminder ? pad(suggested.getHours())+':'+pad(suggested.getMinutes()) : '');
            choose(date || key(suggested));
            panel.showModal();
        };
    });
})();
