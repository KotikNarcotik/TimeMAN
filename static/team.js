(() => {
    let activeForm = null;
    let overlay = null;

    function createDialog() {
        overlay = document.createElement('div');
        overlay.className = 'team-confirm-overlay';
        overlay.innerHTML = '<section class="team-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="team-confirm-title"><span class="team-confirm-icon"><i class="ph ph-warning-circle"></i></span><h2 id="team-confirm-title">Подтверди действие</h2><p class="team-confirm-message"></p><div class="team-confirm-actions"><button class="btn-secondary team-confirm-cancel" type="button">Отмена</button><button class="btn-danger team-confirm-ok" type="button">Продолжить</button></div></section>';
        document.body.appendChild(overlay);
        overlay.addEventListener('click', event => {
            if (event.target === overlay) closeDialog();
        });
        overlay.querySelector('.team-confirm-cancel').addEventListener('click', closeDialog);
        overlay.querySelector('.team-confirm-ok').addEventListener('click', () => {
            if (!activeForm) return closeDialog();
            const form = activeForm;
            activeForm = null;
            form.dataset.confirmed = 'true';
            closeDialog();
            form.requestSubmit();
        });
    }

    function closeDialog() {
        if (overlay) {
            const closing = overlay;
            closing.inert = true;
            closing.classList.add('closing');
            const motion = closing.getAnimations?.({subtree:true}) || [];
            Promise.allSettled(motion.map(effect => effect.finished)).then(() => closing.remove());
        }
        overlay = null;
        activeForm = null;
    }

    document.addEventListener('submit', event => {
        const form = event.target.closest('form[data-confirm-message]');
        if (!form || form.dataset.confirmed === 'true') {
            if (form) delete form.dataset.confirmed;
            return;
        }
        event.preventDefault();
        activeForm = form;
        if (!overlay) createDialog();
        overlay.querySelector('.team-confirm-message').textContent = form.dataset.confirmMessage || 'Продолжить?';
        overlay.querySelector('.team-confirm-ok').focus();
    }, true);

    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && overlay) { event.stopImmediatePropagation(); closeDialog(); }
    }, true);

    document.querySelectorAll('[data-people]').forEach(picker => {
        const input = picker.querySelector('input[type=search]');
        const menu = picker.querySelector('.people-options');
        const rows = [...menu.querySelectorAll('label')];
        const chips = picker.querySelector('.people-selected');
        function close() {
            menu.hidden = true;
            input.setAttribute('aria-expanded', 'false');
            input.value = '';
        }
        function show() {
            const query = input.value.trim().replace(/^@/, '').toLowerCase();
            rows.forEach(row => row.hidden = !row.textContent.toLowerCase().includes(query));
            menu.querySelector('small').hidden = rows.some(row => !row.hidden);
            menu.hidden = false;
            input.setAttribute('aria-expanded', 'true');
        }
        function render() {
            chips.replaceChildren();
            for (const row of rows) {
                const check = row.querySelector('input');
                if (!check.checked) continue;
                const chip = document.createElement('button');
                chip.type = 'button';
                chip.textContent = row.textContent.trim() + ' ×';
                chip.onclick = () => { check.checked = false; render(); };
                chips.append(chip);
            }
            input.placeholder = chips.childElementCount ? 'Добавить ещё' : 'Назначить ответственного';
        }
        input.onfocus = input.onclick = input.oninput = show;
        menu.onchange = () => { render(); input.value = ''; input.focus(); show(); };
        picker.onkeydown = event => {
            if (event.key === 'Escape') close();
            if (event.target !== input) return;
            if (event.key === 'Enter' || event.key === 'ArrowDown') {
                event.preventDefault();
                show();
                const first = menu.querySelector('label:not([hidden]) input');
                if (event.key === 'Enter' && input.value.trim()) first?.click();
                else first?.focus();
            }
        };
        document.addEventListener('pointerdown', event => { if (!picker.contains(event.target)) close(); });
        picker.addEventListener('focusout', event => { if (event.relatedTarget && !picker.contains(event.relatedTarget)) close(); });
        render();
    });

    document.querySelectorAll('[data-tag]').forEach(button => {
        button.onclick = async () => {
            const add = button.getAttribute('aria-pressed') !== 'true';
            const action = add ? 'add_label_to_task' : 'remove_label_from_task';
            const status = document.getElementById('tag-status');
            button.disabled = true;
            try {
                const result = await fetch('/api/' + action + '/' + button.dataset.task + '/' + button.dataset.tag, {method:'POST'});
                if (!result.ok || !(await result.json()).success) throw new Error();
                button.setAttribute('aria-pressed', String(add));
                status.textContent = 'Теги сохранены';
            } catch {
                status.textContent = 'Не удалось сохранить тег. Обнови страницу и проверь права.';
            } finally { button.disabled = false; }
        };
    });

    const tabs = document.querySelector('.settings-tabs');
    if (tabs) {
        function updateTabs() {
            const id = ['#members','#team-labels','#stats'].includes(location.hash) ? location.hash : '#project';
            for (const link of tabs.children) link.setAttribute('aria-current', link.hash === id ? 'page' : 'false');
            document.querySelectorAll('[data-pane]').forEach(pane => pane.hidden = '#' + pane.id !== id);
            window.scrollTo(0,0);
        }
        updateTabs();
        window.addEventListener('hashchange', updateTabs);
        tabs.onclick = event => {
            const link = event.target.closest('a');
            if (!link) return;
            event.preventDefault();
            history.replaceState(null, '', link.hash);
            updateTabs();
        };
    }

    window.tmSelect = select => {
        if(select.hidden)return;
        const wrap = document.createElement('div');
        wrap.className = 'tm-select';
        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'tm-trigger';
        trigger.setAttribute('aria-haspopup','listbox');
        const menu = document.createElement('div');
        menu.className = 'tm-menu';
        menu.setAttribute('role','listbox');
        select.before(wrap);
        wrap.append(trigger, menu);
        select.hidden = true;
        select.oninvalid = e => { e.preventDefault(); open(); };
        const items = [...select.options].map(option => {
            const item = document.createElement('button');
            item.type = 'button';
            item.setAttribute('role','option');
            item.textContent = option.text;
            item.disabled = option.disabled || (select.required && !option.value);
            item.onclick = () => {
                select.value = option.value;
                select.dispatchEvent(new Event('input',{bubbles:true}));
                select.dispatchEvent(new Event('change', {bubbles:true}));
                close();
                trigger.focus();
            };
            menu.append(item);
            return item;
        });
        function close() {
            menu.hidden = true;
            trigger.textContent = select.selectedOptions[0]?.text || 'Выбрать';
            trigger.setAttribute('aria-expanded','false');
            items.forEach((item,i) => item.setAttribute('aria-selected', String(i === select.selectedIndex)));
        }
        function open() {
            menu.classList.toggle('above', window.innerHeight - trigger.getBoundingClientRect().bottom < 245 && trigger.getBoundingClientRect().top > 245);
            menu.hidden = false;
            trigger.setAttribute('aria-expanded','true');
            const selected = items[select.selectedIndex];
            (selected && !selected.disabled ? selected : items.find(item => !item.disabled))?.focus();
        }
        trigger.onclick = () => menu.hidden ? open() : close();
        wrap.onkeydown = event => {
            if (event.key === 'Escape' && !menu.hidden) { event.stopPropagation(); close(); trigger.focus(); }
            if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
            event.preventDefault();
            if (menu.hidden) return open();
            const enabled = items.filter(item => !item.disabled);
            enabled[enabled.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1)]?.focus();
        };
        wrap.onfocusout = e => { if (!wrap.contains(e.relatedTarget)) close(); };
        document.addEventListener('click', e => { if (!wrap.contains(e.target) && !menu.hidden) close(); });
        select.addEventListener('change',close);
        select.form?.addEventListener('reset',()=>queueMicrotask(close));
        close();
    };
    document.querySelectorAll('.team-workspace select, .prefs-scroll select').forEach(window.tmSelect);


    document.querySelectorAll('.team-label-color-select').forEach(select => {
        const trigger = select.querySelector('.team-label-color-trigger');
        const preview = select.querySelector('.color-trigger-circle');
        const hidden = select.querySelector('input[name="label_color"]');
        trigger?.addEventListener('click', event => {
            event.stopPropagation();
            document.querySelectorAll('.custom-select.open').forEach(open => open !== select && open.classList.remove('open'));
            select.classList.toggle('open');
        });
        select.querySelectorAll('.color-swatch').forEach(swatch => swatch.addEventListener('click', event => {
            event.stopPropagation();
            select.querySelectorAll('.color-swatch').forEach(item => item.classList.remove('active'));
            swatch.classList.add('active');
            preview.style.backgroundColor = swatch.dataset.color;
            hidden.value = swatch.dataset.color;
            select.classList.remove('open');
        }));
    });
    document.addEventListener('click', event => {
        document.querySelectorAll('.team-label-color-select.open').forEach(select => {
            if (!select.contains(event.target)) select.classList.remove('open');
        });
    });

    const inboxButton = document.getElementById('team-inbox-btn');
    const inboxOverlay = document.getElementById('team-inbox-overlay');
    const inboxList = document.getElementById('team-inbox-list');
    const inboxBadge = document.getElementById('team-inbox-badge');
    const renderInbox = async () => {
        if (!inboxBadge || !inboxList) return;
        try {
            const response = await fetch('/api/team_messages');
            if (!response.ok) return;
            const data = await response.json();
            const unread = Number(data.unread_count || 0);
            inboxBadge.textContent = data.ping ? '@' : unread > 99 ? '99+' : String(unread);
            inboxBadge.style.display = unread ? 'flex' : 'none';
            inboxList.replaceChildren();
            if (!data.messages.length) {
                const empty = document.createElement('div');
                empty.className = 'team-inbox-empty';
                empty.innerHTML = '<i class="ph ph-chat-centered-dots"></i><strong>Сообщений пока нет</strong><span>Здесь появятся сообщения из твоих командных проектов.</span>';
                inboxList.appendChild(empty);
                return;
            }
            data.messages.forEach(message => {
                const link = document.createElement('a');
                link.className = `team-inbox-message${message.is_read ? '' : ' is-unread'}`;
                if (message.mentioned) link.classList.add('mentioned');
                link.href = '#chat-' + message.project_id;
                const avatar = document.createElement('span');
                avatar.className = 'team-inbox-avatar';
                avatar.textContent = (message.username || '?').slice(0, 1).toLocaleUpperCase('ru');
                const body = document.createElement('span');
                body.className = 'team-inbox-message-body';
                const meta = document.createElement('span');
                meta.className = 'team-inbox-message-meta';
                const sender = document.createElement('strong');
                sender.textContent = message.username;
                const project = document.createElement('span');
                project.textContent = message.project_name;
                meta.append(sender, project);
                const text = document.createElement('span');
                text.className = 'team-inbox-message-text';
                text.textContent = message.body;
                const time = document.createElement('time');
                time.textContent = new Date(message.created_at).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
                body.append(meta, text, time);
                link.append(avatar, body);
                link.onclick = event => { event.preventDefault(); selectChat(String(message.project_id)); };
                inboxList.appendChild(link);
            });
        } catch (_) {}
    };
    if (!inboxButton || !inboxOverlay) return;
    const thread = document.getElementById('chat-thread');
    const feed = thread.querySelector('.team-message-list');
    const composer = thread.querySelector('form');
    const status = thread.querySelector('small');
    const mark = document.getElementById('team-inbox-mark-all');
    const chats = [...document.querySelectorAll('[data-chat]')];
    const drafts = new Map();
    let current = '', before = null, version = 0, pending = false;
    const menu = document.getElementById('mention-menu');
    const editor = composer.elements.body;
    const pins = document.getElementById('chat-pins');
    const preview = document.getElementById('reply-preview');
    const replyTo = composer.elements.reply_to;
    let lastPage='';
    function resetQuote(){
        replyTo.value='';
        preview.hidden=true;
        preview.textContent='';
    }
    preview.onclick=resetQuote;
    function showPins(page){
        pins.hidden=!page.pins.length;
        pins.querySelector('summary').textContent='Закреплённые · '+page.pins.length;
        const list=pins.querySelector('div');
        list.replaceChildren();
        for(const pin of page.pins){
            const entry=document.createElement('p');
            entry.textContent=pin.username+' · '+pin.body;
            if(page.owner){
                const b=document.createElement('button');
                b.type='button';
                b.dataset.pinMessage=pin.id;
                b.textContent='Открепить';
                entry.append(b);
            }
            list.append(entry);
        }
    }
    thread.addEventListener('click',async e=>{
        const reply=e.target.closest('[data-reply]');
        if(reply && !composer.hidden){
            const message=reply.closest('article');
            replyTo.value=reply.dataset.reply;
            preview.textContent='↩ '+message.querySelector('strong').textContent+' · '+message.querySelector('p').textContent.slice(0,75)+'   ×';
            preview.hidden=false;
            editor.focus();
        }
        const pin=e.target.closest('[data-pin-message]');
        if(!pin)return;
        const id=current;
        pin.disabled=true;
        try{
            const r=await fetch('/team/'+id+'/messages/'+pin.dataset.pinMessage+'/pin',{method:'POST'});
            if(!r.ok)throw Error();
            if(current===id){
                version++;
                pending=false;
                lastPage='';
                loadMessages();
            }
        }catch{
            if(id===current)status.textContent='Не удалось изменить закрепление';
        }finally{pin.disabled=false}
    });
    let people = [], countdown;
    function suggest() {
        menu.replaceChildren();
        const end = editor.selectionStart;
        const match = editor.value.slice(0,end).match(/(?:^|[^a-zA-Z0-9_@])@([a-zA-Z0-9_]*)$/);
        menu.hidden = true;
        if (!match) return;
        const names = people.filter(name => name.toLowerCase().startsWith(match[1].toLowerCase()));
        for (const name of names.slice(0,10)) {
            const item = document.createElement('button');
            item.type = 'button';
            item.textContent = '@' + name;
            item.onclick = () => {
                if (editor.value.length + name.length - match[1].length + 1 > editor.maxLength) {
                    status.textContent = 'Для упоминания не хватает места в сообщении';
                    return;
                }
                editor.setRangeText('@' + name + ' ', end-match[1].length-1, end, 'end');
                editor.focus();
                menu.hidden = true;
            };
            menu.append(item);
        }
        menu.hidden = !menu.childElementCount;
    }
    editor.oninput = editor.onclick = suggest;
    editor.onkeydown = event => {
        if (menu.hidden) return;
        if (event.key === 'Escape') { event.stopPropagation(); menu.hidden = true; }
        if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); menu.firstElementChild.click(); }
    };
    document.addEventListener('pointerdown', e => {
        if (editor !== e.target && !menu.contains(e.target)) menu.hidden = true;
    });
    function updateMute(seconds, allowed) {
        clearInterval(countdown);
        composer.hidden = !allowed || seconds > 0;
        status.textContent = allowed ? '' : 'Только просмотр';
        if (!seconds) return;
        menu.hidden = true;
        const until = Date.now() + seconds*1000;
        function tick() {
            const left = Math.ceil((until-Date.now())/1000);
            if (left <= 0) {
                clearInterval(countdown);
                status.textContent = allowed ? '' : 'Только просмотр';
                composer.hidden = !allowed;
                return;
            }
            status.textContent = 'Отправка ограничена ещё на ' + Math.floor(left/60) + ' мин ' + left%60 + ' сек';
        }
        tick();
        countdown = setInterval(tick, 1000);
    }
    async function loadMessages(older = false) {
        if (!current || pending || (older && !before)) return;
        const token = version;
        pending = true;
        try {
            const url = '/team/' + current + '/history' + (older ? '?before=' + before : '');
            const response = await fetch(url);
            if (!response.ok) throw new Error();
            const page = await response.json();
            if (version !== token || !inboxOverlay.classList.contains('is-open')) return;
            people = page.people;
            updateMute(page.muted, page.can_post);
            if(!older)showPins(page);
            if (!older && lastPage===page.html && page.ids.length && feed.lastElementChild?.dataset.message === String(page.ids[0])
                && page.ids.every(id => feed.querySelector('[data-message="' + id + '"]'))) {
                renderInbox();
                return;
            }

            if (older) {
                const height = feed.scrollHeight;
                feed.insertAdjacentHTML('afterbegin', page.html);
                feed.scrollTop += feed.scrollHeight - height;
            } else {
                lastPage=page.html;
                feed.innerHTML = page.html || '<div class="team-empty">Сообщений пока нет</div>';
                feed.scrollTop = feed.scrollHeight;
            }
            before = page.before;
            if (page.ids.length && inboxOverlay.classList.contains('is-open')) {
                const seen = new URLSearchParams();
                page.ids.forEach(id => seen.append('seen', id));
                await fetch('/api/team_messages/read_all', {method:'POST', body:seen});
                renderInbox();
            }
        } catch {
            if (version === token) status.textContent = 'Не удалось загрузить чат. Открой его ещё раз.';
        } finally { if (version === token) pending = false; }
    }
    function selectChat(id) {
        if (current) drafts.set(current, composer.elements.body.value);
        current = id;
        lastPage='';pins.hidden=true;pins.open=false;resetQuote();
        clearInterval(countdown);
        menu.hidden = true;
        people = [];
        version++;
        before = null;
        pending = false;
        for (const tab of chats) {
            tab.setAttribute('aria-pressed', String(tab.dataset.chat === id));
            if (tab.dataset.chat === id) tab.scrollIntoView({block:'nearest',inline:'nearest'});
        }
        inboxList.hidden = mark.hidden = Boolean(id);
        thread.hidden = !id;
        composer.hidden = true;
        composer.elements.body.value = drafts.get(id) || '';
        status.textContent = '';
        feed.textContent = 'Загрузка…';
        document.getElementById('team-inbox-title').textContent = id ? chats.find(tab => tab.dataset.chat === id).textContent : 'Сообщения';
        if (id) loadMessages();
        else renderInbox();
    }
    chats.forEach(tab => tab.onclick = () => selectChat(tab.dataset.chat));
    feed.onscroll = () => { if (feed.scrollTop < 35) loadMessages(true); };
    thread.addEventListener('submit', async event => {
        if (event.defaultPrevented) return;
        event.preventDefault();
        const form = event.target;
        const sending = form === composer;
        if (sending && !composer.elements.body.value.trim()) return;
        const id = current;
        const button = form.querySelector('button');
        const body = new FormData(form);
        button.disabled = true;
        try {
            const result = await fetch(sending ? '/team/' + id + '/messages' : form.action,
                {method:'POST', body, headers:{Accept:'application/json'}});
            const reply = await result.json();
            if (reply.muted && id === current) return updateMute(reply.muted, true);
            if (!result.ok || !reply.success) throw new Error();
            if (current !== id) { if (sending) drafts.delete(id); return; }
            if (sending && composer.elements.body.value === body.get('body')) {composer.reset();resetQuote()}
            version++;
            pending = false;
            loadMessages();
        } catch { if (current === id) status.textContent = 'Изменение не сохранено. Проверь доступ к чату.'; }
        finally { button.disabled = false; }
    });
    function openInbox(id) {
            inboxOverlay.classList.add('is-open');
            selectChat(id);
            inboxOverlay.setAttribute('aria-hidden', 'false');
            chats.find(tab => tab.dataset.chat === id)?.focus();
    }
    {
        inboxButton.addEventListener('click', () => openInbox(chats.find(tab => tab.hasAttribute('data-current'))?.dataset.chat || ''));
        const initial = location.hash.replace('#chat-', '');
        if (initial && chats.some(tab => tab.dataset.chat === initial)) {
            openInbox(initial);
            history.replaceState(null, '', location.pathname + location.search);
        }
        document.getElementById('team-inbox-close')?.addEventListener('click', () => {
            inboxOverlay.classList.remove('is-open');
            inboxOverlay.setAttribute('aria-hidden', 'true');
        });
        inboxOverlay.addEventListener('click', event => {
            if (event.target === inboxOverlay) {
                inboxOverlay.classList.remove('is-open');
                inboxOverlay.setAttribute('aria-hidden', 'true');
            }
        });
        document.getElementById('team-inbox-mark-all')?.addEventListener('click', async () => {
            await fetch('/api/team_messages/read_all', { method: 'POST' });
            renderInbox();
        });
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape') {
                inboxOverlay.classList.remove('is-open');
                inboxOverlay.setAttribute('aria-hidden', 'true');
            }
        });
        renderInbox();
        window.setInterval(() => {
            if (document.hidden || !chats.length) return;
            if (current && inboxOverlay.classList.contains('is-open') && feed.scrollHeight - feed.scrollTop - feed.clientHeight < 24) loadMessages();
            else renderInbox();
        }, 30000);
    }
})();

document.querySelectorAll('[data-preset]').forEach(button => {
    button.onclick = () => {
        button.form.querySelectorAll('[data-preset]').forEach(b => b.setAttribute('aria-pressed',String(b===button)));
        const rights = JSON.parse(button.dataset.preset);
        button.form.querySelectorAll('[type=checkbox]').forEach(box => box.checked = rights.includes(box.name));
        button.form.querySelector('details').open = true;
        const name = button.form.elements.role_name;
        if (!name.value || name.value === name.dataset.suggested) {
            name.value = name.dataset.suggested = button.textContent.trim();
        }
    };
});

document.querySelectorAll('.board-options').forEach(panel => {
    const key = panel.dataset.pref;
    const board = document.querySelector('.kanban-board');
    board.classList.add('flow-board');
    const modes = panel.querySelectorAll('[data-flat]');
    function setMode(flat) {
        board.classList.toggle('flat', flat);
        modes.forEach(b => b.setAttribute('aria-pressed', String(flat === (b.dataset.flat === '1'))));
    }
    modes.forEach(b => b.onclick = () => {
        localStorage.setItem(key + 'flat', b.dataset.flat);
        setMode(b.dataset.flat === '1');
    });
    setMode(modes.length > 0 && localStorage.getItem(key + 'flat') === '1');
    panel.querySelectorAll('input').forEach(input => {
        input.checked = localStorage.getItem(key + input.name) === '1';
        board.classList.toggle(input.name, input.checked);
        input.onchange = () => {
            localStorage.setItem(key + input.name, input.checked ? '1' : '0');
            board.classList.toggle(input.name, input.checked);
        };
    });
    board.querySelectorAll('[data-branch]').forEach(tree => {
        const saved = key + '-' + tree.dataset.branch;
        tree.open = localStorage.getItem(saved) !== '0';
        tree.ontoggle = () => localStorage.setItem(saved, tree.open ? '1' : '0');
    });
});

document.querySelectorAll('[data-complete]').forEach(button => {
    button.onclick = async () => {
        button.disabled = true;
        try {
            const response = await fetch('/api/move_task/' + button.dataset.complete + '/' + button.dataset.status, {method:'POST'});
            if (response.ok) location.reload();
            else alert((await response.json()).error);
        } catch { alert('Не удалось изменить статус. Проверь подключение.'); }
        finally { button.disabled = false; }
    };
});

document.querySelectorAll('.team-role-create').forEach(form => {
    form.addEventListener('change', e => {
        if (e.target.type === 'checkbox') form.querySelectorAll('[data-preset]').forEach(b => b.setAttribute('aria-pressed','false'));
    });
});
document.querySelectorAll('.sidebar .nav-item').forEach(link => {
    link.title ||= link.textContent.trim();
});
