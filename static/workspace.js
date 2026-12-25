(() => {
 const config=JSON.parse(document.getElementById('tm-config').textContent);
 const root=document.documentElement;
 const $=(s,p=document)=>p.querySelector(s);
 const all=(s,p=document)=>[...p.querySelectorAll(s)];
 const media=matchMedia('(prefers-color-scheme:dark)');
 const pref=config.prefs;
 window.tmPref=pref;
 function look(p) {
    const dark=p.theme==='system'?media.matches:(p.theme==='local'?localStorage.theme:p.theme)==='dark';
    root.classList.toggle('dark-theme',dark);
    root.dataset.scene=p.bg;
    root.toggleAttribute('data-accent',p.accent!==0);
    root.dataset.hide=p.hide.join(' ');
    root.style.setProperty('--scene-opacity',p.intensity/100);
    root.style.setProperty('--glass-bg','rgb('+(dark?'15 25 52':'255 255 255')+' / '+p.glass+'%)');
    if(p.accent)root.style.setProperty('--accent',config.colors[p.accent]);else root.style.removeProperty('--accent');
    root.style.setProperty('--ink-accent',dark?'color-mix(in srgb,var(--accent) 54%,white)':'var(--accent)');
    if(typeof window.updateThemeIcon==='function' && $('#theme-toggle')) window.updateThemeIcon();
 }
 if(config.uid) look(pref);
 media.addEventListener('change',()=>{if(pref.theme==='system')look(pref)});
 const prefix='tm:'+config.uid+':';
 const page=location.pathname+location.search;
 const store=sessionStorage;
 function savePosition(){
    const nodes=all('.main-content,.kanban-board,.kanban-list,.sidebar-projects,.fc-scroller');
    store.setItem(prefix+page,JSON.stringify({x:scrollX,y:scrollY,nodes:nodes.map(n=>[n.scrollLeft,n.scrollTop])}));
 }
 window.addEventListener('pagehide',savePosition);
 document.addEventListener('DOMContentLoaded',()=>{
    all('.team-alert').forEach(note=>{
        if(!note.textContent.includes('Настройки сохранены'))return;
        note.setAttribute('role','status');
        note.classList.add('save-toast');
        setTimeout(()=>{note.style.opacity='0';setTimeout(()=>note.remove(),220)},2700);
    });
    const dashboard=location.pathname==='/';
    if(dashboard) store.setItem(prefix+'return',page);
    const back=store.getItem(prefix+'return');
    if(back && /^\/(?:\?|$)/.test(back))all('.team-back').forEach(a=>a.href=back);
    const pos=JSON.parse(store.getItem(prefix+page)||'null');
    if(pos && !location.hash)requestAnimationFrame(()=>{
        window.scrollTo(pos.x,pos.y);
        all('.main-content,.kanban-board,.kanban-list,.sidebar-projects,.fc-scroller').forEach((n,i)=>n.scrollTo(...(pos.nodes[i]||[0,0])));
    });
    if(window.calendar){
        const dateKey=prefix+page+':calendar';
        const prev=JSON.parse(store.getItem(dateKey)||'null');
        if(prev) window.calendar.changeView(prev.view==='timeGridWeek'?'dayGridWeek':prev.view,prev.date);
        window.calendar.on('datesSet',()=>store.setItem(dateKey,JSON.stringify({date:calendar.getDate().getTime(),view:calendar.view.type})));
    }
    if(!$('#prefs-form') && config.uid)$('#theme-toggle')?.addEventListener('click',()=>{
        pref.theme=root.classList.contains('dark-theme')?'dark':'light';
        look(pref);
        fetch('/me/theme',{method:'POST',body:new URLSearchParams({theme:pref.theme}),keepalive:true});
    });
    all('.custom-select').forEach(box=>{
        const trigger=$('.custom-select-trigger',box);
        const items=all('.custom-select-option',box);
        if(!trigger||!items.length||box.inert)return;
        trigger.tabIndex=0;
        trigger.setAttribute('role','button');
        trigger.setAttribute('aria-haspopup','listbox');
        $('.custom-select-options',box).setAttribute('role','listbox');
        items.forEach(item=>{item.tabIndex=-1;item.setAttribute('role','option')});
        function syncMenu(){
            const open=box.classList.contains('open');
            trigger.setAttribute('aria-expanded',String(open));
            for(const item of items)item.setAttribute('aria-selected',String(item.classList.contains('selected')));
            if(open){
                const menu=$('.custom-select-options',box);
                const r=trigger.getBoundingClientRect();
                box.classList.toggle('drop-above',innerHeight-r.bottom<menu.offsetHeight+10 && r.top>menu.offsetHeight+10);
                const selected=$('.selected',menu);
                if(selected)menu.scrollTop=selected.offsetTop-8;
            }
        }
        new MutationObserver(syncMenu).observe(box,{attributes:true,attributeFilter:['class']});
        syncMenu();
        box.addEventListener('keydown',e=>{
            const opened=box.classList.contains('open');
            if(e.key==='Escape'||e.key==='Tab'){
                box.classList.remove('open');
                if(opened&&e.key==='Escape'){e.stopPropagation();trigger.focus()}
                return;
            }
            if(!['Enter',' ','ArrowDown','ArrowUp'].includes(e.key))return;
            e.preventDefault();
            const idx=items.indexOf(e.target);
            if(idx>=0&&(e.key==='Enter'||e.key===' ')){
                items[idx].click();trigger.focus();return;
            }
            if(!opened)trigger.click();
            const next=idx<0?items.find(item=>item.classList.contains('selected'))||items[0]:items[(idx+(e.key==='ArrowDown'?1:-1)+items.length)%items.length];
            next.focus();
        });
    });
    const listRows=all('[data-list-id]');
    const selectAll=$('#select-all');
    if(selectAll){
        const visibleBoxes=()=>listRows.filter(row=>!row.hidden).map(row=>$('.task-checkbox',row));
        function syncSelection(){
            const boxes=visibleBoxes(),selected=boxes.filter(b=>b.checked).length;
            selectAll.checked=selected>0&&selected===boxes.length;
            selectAll.indeterminate=selected>0&&selected<boxes.length;
        }
        selectAll.onchange=()=>visibleBoxes().forEach(b=>b.checked=selectAll.checked);
        function updateTree(){
            let foldedAt=Infinity;
            for(const row of listRows){
                const depth=Number(row.dataset.depth);
                row.hidden=depth>foldedAt;
                if(row.hidden){
                    $('.task-checkbox',row).checked=false;
                    continue;
                }
                foldedAt=$('.tree-fold[aria-expanded=false]',row)?depth:Infinity;
            }
            syncSelection();
        }
        for(const row of listRows){
            $('.task-checkbox',row).onchange=syncSelection;
            const fold=$('.tree-fold',row);
            if(!fold)continue;
            const key=prefix+'branch:'+row.dataset.listId;
            function expand(value){
                fold.setAttribute('aria-expanded',String(value));
                fold.title=value?'Свернуть ветку':'Раскрыть ветку';
            }
            expand(store.getItem(key)!=='closed');
            fold.onclick=()=>{
                const open=fold.getAttribute('aria-expanded')==='false';
                expand(open);
                if(open)store.removeItem(key);else store.setItem(key,'closed');
                updateTree();
            };
        }
        updateTree();
    }
    const form=$('#prefs-form');
    if(form){
        const f=form.elements;
        all('.notify-group',form).forEach(group=>{
            const trigger=$('button',group),items=$('.event-options',group);
            trigger.onclick=()=>{
                items.hidden=!items.hidden;
                trigger.setAttribute('aria-expanded',String(!items.hidden));
            };
            for(const master of all('[data-channel]',group)){
                const children=all('[data-event='+master.dataset.channel+']',items);
                const sync=()=>{
                    const n=children.filter(box=>box.checked).length;
                    master.checked=n===children.length;
                    master.indeterminate=n>0&&n<children.length;
                };
                master.onchange=()=>{children.forEach(child=>child.checked=master.checked);sync()};
                children.forEach(child=>child.onchange=sync);
                form.addEventListener('reset',()=>queueMicrotask(sync));
                sync();
            }
        });
        function tab(id){
            all('[data-tab]').forEach(n=>n.setAttribute('aria-pressed',String(n.dataset.tab===id)));
            all('[data-section]').forEach(n=>n.hidden=n.dataset.section!==id);
            $('.prefs-scroll').scrollTop=0;
        }
        tab('1');
        all('[data-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.tab));
        $('[data-help]').onclick=()=>tab('7');
        $('[data-close-settings]').onclick=()=>$('#settings-modal').classList.remove('active');
        const preview=()=>look({...pref,bg:+f.bg.value,theme:f.theme.value,accent:+f.accent.value,
          intensity:+f.intensity.value,glass:+f.glass.value,hide:new FormData(form).getAll('hide')});
        form.addEventListener('input',preview);
        form.addEventListener('invalid',e=>tab(e.target.closest('[data-section]').dataset.section),true);
        new MutationObserver(()=>{
            if(!$('#settings-modal').classList.contains('active')){
                form.reset();
                look(pref);
            }
        }).observe($('#settings-modal'),{attributes:true,attributeFilter:['class']});
        $('[data-reset-look]').onclick=()=>{
            for(const k of ['theme','bg','accent','intensity','glass'])f[k].value=config.defaults[k];
            f.theme.dispatchEvent(new Event('change'));
            all('[name=hide]').forEach(n=>n.checked=false);
            preview();
        };
        $('[data-test-tone]').onclick=()=>window.playSound(f.sound_volume.valueAsNumber/100,true,+f.tone.value);
        $('#theme-toggle').addEventListener('click',()=>{
            pref.theme=root.classList.contains('dark-theme')?'dark':'light';
            f.theme.value=pref.theme;
            f.theme.dispatchEvent(new Event('change'));
            preview();
            all('option',f.theme).forEach(o=>o.defaultSelected=o.value===pref.theme);
            fetch('/me/theme',{method:'POST',body:new URLSearchParams({theme:pref.theme}),keepalive:true});
        });
        const clear=$('[data-clear-notices]');
        clear.onclick=()=>{
            if(clear.classList.contains('armed')){
                window.hideNotice(0); clear.classList.remove('armed');
                clear.innerHTML='<i class="ph ph-trash"></i>';return;
            }
            clear.classList.add('armed');clear.textContent='Очистить?';
            setTimeout(()=>{clear.classList.remove('armed');clear.innerHTML='<i class="ph ph-trash"></i>'},3000);
        };
    }
    let dirty=false;
    const editor=$('#task-edit-form');
    if(editor){
        editor.addEventListener('input',e=>{if(['title','estimate'].includes(e.target.name))dirty=true});
        editor.addEventListener('change',e=>{if(e.target.name==='due_date')dirty=true});
        window.quill?.on('text-change',(_,__,origin)=>{if(origin==='user')dirty=true});
        editor.addEventListener('submit',e=>{if(!e.submitter?.hasAttribute('formaction'))dirty=false});
        editor.addEventListener('click',e=>{if(e.target.closest('.custom-select-option')&&!e.target.closest('#select-manualunit'))dirty=true},true);
        window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue=''}});
        const destinations={'#assign-form':'[data-people] input[type=search]','#deadline-field':'.date-trigger','#project-field':'#project-field'};
        const dest=destinations[location.hash];
        if(dest)requestAnimationFrame(()=>{
            const n=$(dest); if(!n)return;
            const target=n.closest('.custom-select')||n;
            target.scrollIntoView({block:'center'});
            n.focus();
            if(dest==='.date-trigger')n.click();
            if(dest==='#project-field')$('.custom-select-trigger',target)?.click();
        });
    }
    all('.link-picker').forEach(box=>{
        const search=$('[type=search]',box),choice=$('[type=hidden]',box),menu=$('.tm-menu',box);
        const opts=all('button',menu);
        function render(){
            for(const b of opts)b.hidden=!b.dataset.name.toLowerCase().includes(search.value.trim().toLowerCase());
            $(':scope > small',menu).hidden=opts.some(b=>!b.hidden);
            menu.hidden=false;
        }
        search.onfocus=render;
        search.oninput=()=>{choice.value='';search.setCustomValidity('');render()};
        opts.forEach(b=>b.onclick=()=>{choice.value=b.dataset.choice;search.value=b.dataset.name;search.setCustomValidity('');menu.hidden=true});
        search.onkeydown=e=>{
            if(e.key==='Escape')menu.hidden=true;
            if(e.key==='Enter'&&!choice.value){e.preventDefault();opts.find(b=>!b.hidden)?.click()}
        };
        search.form.onsubmit=e=>{
            if(!choice.value){e.preventDefault();search.setCustomValidity('Выбери задачу из списка');search.reportValidity()}
        };
        document.addEventListener('click',e=>{if(!box.contains(e.target))menu.hidden=true});
    });
    const composer=$('#composer-task');
    if(composer){
        const mode=$('span',composer);
        composer.onreset=()=>mode.hidden=true;
        all('[data-reply],[data-edit]').forEach(b=>b.onclick=()=>{
            composer.reset();
            mode.hidden=false;
            $('b',mode).textContent=b.dataset.reply?'Ответ @'+b.dataset.user:'Редактирование';
            composer.elements.parent.value=b.dataset.reply||'';
            composer.elements.id.value=b.dataset.edit||'';
            if(b.dataset.edit)composer.elements.body.value=$('p',b.closest('article')).textContent;
            composer.elements.body.focus();
        });
    }
    const dialog=document.createElement('dialog');
    dialog.className='tm-action-dialog';
    document.body.append(dialog);
    let anchor;
    function place(){
        if(!anchor||!dialog.open)return;
        const r=anchor.getBoundingClientRect(),w=dialog.offsetWidth,h=dialog.offsetHeight;
        dialog.style.left=Math.max(8,Math.min(innerWidth-w-8,r.right-w))+'px';
        const top=r.bottom+6+h>innerHeight-8?r.top-h-6:r.bottom+6;
        dialog.style.top=Math.max(8,Math.min(innerHeight-h-8,top))+'px';
    }
    function unpin(){anchor=null;dialog.classList.remove('anchored');dialog.style.removeProperty('left');dialog.style.removeProperty('top')}
    dialog.addEventListener('close',unpin);
    window.addEventListener('resize',place);
    document.addEventListener('scroll',place,true);

    dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close()});
    document.addEventListener('click',async e=>{
        const inline=e.target.closest('[data-quick]');
        if(inline){
            e.preventDefault();
            try {
                const r=await fetch('/task/'+inline.dataset.id+'/quick/'+inline.dataset.quick);
                if(!r.ok || r.redirected) throw Error();
                const content=await r.text();
                if(!dialog.open)return;
                unpin();
                dialog.innerHTML=content;
                all('select',dialog).forEach(window.tmSelect);
            } catch {
                location.assign(inline.href);
                return;
            }
            const filter=$('input[type=search]',dialog);
            if(filter)filter.oninput=()=>all('label',dialog).forEach(l=>l.hidden=!l.textContent.toLowerCase().includes(filter.value.toLowerCase()));
            $('.flow-line .btn-secondary',dialog).onclick=()=>dialog.close();
            return;
        }
        const b=e.target.closest('[data-actions],[data-pin],[data-ask],a[onclick*="confirm("]');
        if(!b)return;
        e.preventDefault();e.stopPropagation();
        if(b.dataset.actions){
            dialog.replaceChildren($('template',b.parentNode).content.cloneNode(true));
            anchor=b;dialog.classList.add('anchored');
            dialog.showModal();place();
        }else if(b.dataset.pin){
            b.disabled=true;
            try{
                const r=await fetch('/task/'+b.dataset.pin+'/pin',{method:'POST',body:new URLSearchParams({scope:b.dataset.team?'team':'mine'})});
                if(!r.ok)throw Error();
                location.reload();
            }catch{b.disabled=false;alert('Не удалось изменить закрепление')}
        }else{
            unpin();
            const href=b.href;
            const question=b.dataset.ask||b.getAttribute('onclick').split("'")[1]||'Продолжить?';
            dialog.innerHTML='<section class="confirm-body"><h3></h3><div class="flow-line"><button class="btn-secondary">Отмена</button><button class="btn-danger">Подтвердить</button></div></section>';
            $('h3',dialog).textContent=question;
            $('.btn-secondary',dialog).onclick=()=>dialog.close();
            $('.btn-danger',dialog).onclick=()=>{dialog.close();location.assign(href)};
            if(!dialog.open)dialog.showModal();
        }
    },true);
 });
})();