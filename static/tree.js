(()=>{
 const forest=document.querySelector('.forest');
 if(!forest)return;
 const $=(s,el=forest)=>el.querySelector(s), all=(s,el=forest)=>[...el.querySelectorAll(s)];
 const box=$('.tree-window'),world=$('.tree-world'),size=$('.tree-size'),svg=$('.tree-lines');
 const nodes=new Map(all('.twig').map(el=>[el.dataset.key,el]));
 const mobile=matchMedia('(max-width:700px)'),key=forest.dataset.pref;
 const hide=$('[data-finished]'),lines=$('[data-lines]'),pressed=b=>b?.getAttribute('aria-pressed')==='true';
 const card=n=>n.firstElementChild, title=n=>$('.node-title',card(n)).textContent;
 let focus=null,scale=1,frame;
 const edges=all('[data-needs]').flatMap(n=>n.dataset.needs.split(',').filter(Boolean).map(id=>[nodes.get(id),n]));
 function draw(){
    for(const p of all(':scope > path',svg))p.remove();
    const w=world.offsetWidth,h=world.offsetHeight;
    world.style.transform='scale('+scale+')';
    size.style.width=w*scale+'px';size.style.height=h*scale+'px';
    $('output').textContent=Math.round(scale*100)+'%';
    if(!pressed(lines))return;
    const origin=world.getBoundingClientRect();
    const rect=n=>{
        const r=card(n).getBoundingClientRect();
        return {x:(r.left-origin.left)/scale,y:(r.top-origin.top+r.height/2)/scale,w:r.width/scale};
    };
    for(const [a,b] of edges){
        if(!a?.offsetWidth||!b.offsetWidth)continue;
        const u=rect(a),v=rect(b),toRight=v.x>u.x+u.w;
        const x=u.x+u.w,y=u.y,end=toRight?v.x:v.x+v.w,mid=toRight?(x+end)/2:Math.max(x,end)+24;
        const p=document.createElementNS(svg.namespaceURI,'path');
        p.setAttribute('d','M'+x+' '+y+' C'+mid+' '+y+' '+mid+' '+v.y+' '+end+' '+v.y);
        p.setAttribute('marker-end','url(#arrow)');
        svg.append(p);
    }
 }
 function schedule(){cancelAnimationFrame(frame);frame=requestAnimationFrame(draw)}
 function render(){
    for(const n of nodes.values()){
        n.hidden=(pressed(hide)&&n.dataset.done==='True')||!!(focus&&!n.contains(focus)&&!focus.contains(n));
        n.classList.toggle('through',!!focus&&n!==focus&&n.contains(focus));
    }
    for(const ul of all('ul')){
        const visible=[...ul.children].filter(n=>!n.hidden);
        ul.hidden=!visible.length;
        if(ul.parentElement.matches('.twig')){
            const toggle=$('[data-fold]',card(ul.parentElement));
            if(toggle)toggle.hidden=ul.hidden;
        }
    }
    $('.tree-loose').hidden=$('.tree-loose ul').hidden;
    $('.tree-empty').hidden=!$('.roots').hidden||!$('.tree-loose').hidden;
    forest.classList.toggle('show-links',pressed(lines));
    schedule();
 }
 function fold(n,closed){
    n.classList.toggle('folded',closed);
    $('[data-fold]',card(n))?.setAttribute('aria-expanded',String(!closed));
    localStorage.setItem(key+'-'+n.dataset.key,closed?'0':'1');
 }
 function zoom(z){
    const x=(box.scrollLeft+box.clientWidth/2)/scale,y=(box.scrollTop+box.clientHeight/2)/scale;
    scale=Math.min(1.7,Math.max(.25,z));draw();
    box.scrollTo(x*scale-box.clientWidth/2,y*scale-box.clientHeight/2);
 }
 for(const b of all('[data-zoom]'))b.onclick=()=>zoom(scale+Number(b.dataset.zoom)*.1);
 $('[data-all]').onclick=()=>{
    focus=null;
    for(const n of nodes.values())if($('[data-fold]',card(n)))fold(n,false);
    render();
    scale=mobile.matches?1:Math.max(.25,Math.min(1,box.clientWidth/world.offsetWidth,box.clientHeight/world.offsetHeight));
    draw();box.scrollTo(0,0);
 };
 for(const [b,pref] of [[hide,'hide-done'],[lines,'links']]){
    if(!b)continue;
    b.setAttribute('aria-pressed',String(localStorage.getItem(key+pref)==='1'));
    b.onclick=()=>{
        localStorage.setItem(key+pref,pressed(b)?'0':'1');
        b.setAttribute('aria-pressed',String(!pressed(b)));render();
    };
 }
 const dialog=document.querySelector('.tree-dialog');
 function edit(n,create,dest){
    const form=$('form',dialog),f=form.elements,select=f.destination;
    $('h3',form).textContent=create?'Новая дочерняя задача':'Перенести задачу';
    $('p',form).textContent=title(n);
    f.namedItem('title').disabled=f.namedItem('title').hidden=!create;
    f.namedItem('title').value='';
    select.hidden=select.disabled=create;
    select.options[0].disabled=n.dataset.parent==='0';
    for(const opt of [...select.options].slice(1)){
        const candidate=nodes.get(opt.value);
        opt.disabled=n.contains(candidate)||opt.value===n.dataset.parent;
    }
    select.selectedIndex=[...select.options].findIndex(o=>!o.disabled);
    if(!create && select.selectedIndex<0){
        $('p',form).textContent='Нет доступных веток. Создай отдельную задачу или выбери другую ветку.';
    }
    if(dest)select.value=dest.dataset.key;
    $('button[type=submit]',form).disabled=!create&&select.selectedIndex<0;
    f.namedItem('old').value=n.dataset.parent;
    $('button[type=button]',form).onclick=()=>dialog.close();
    form.onsubmit=()=>{
        const parent=create?n.dataset.key:select.value||n.dataset.parent;
        f.namedItem('target').value=n.dataset.key;
        f.namedItem('action').value=create?'create':select.value?'move':'detach';
        if(create)localStorage.setItem(key+'-'+n.dataset.key,'1');
        else if(select.value)localStorage.setItem(key+'-'+select.value,'1');
        form.action='/task/'+parent+'/links';
    };
    dialog.showModal();
 }
 if(dialog)document.addEventListener('click',e=>{
    const action=e.target.closest('[data-tree-move],[data-tree-create]');
    if(!action)return;
    const n=nodes.get(action.dataset.treeMove||action.dataset.treeCreate);
    if(!n)return;
    action.closest('dialog')?.close();
    edit(n,!!action.dataset.treeCreate);
 });
 let drag=null;
 function light(n){
    for(const el of all('.trail,.needed'))el.classList.remove('trail','needed');
    if(!n)return;
    for(const id of n.dataset.needs.split(','))nodes.get(id)?.classList.add('needed');
    for(let p=n;p;p=nodes.get(p.dataset.parent))p.classList.add('trail');
 }
 for(const n of nodes.values()){
    const item=card(n),toggle=$('[data-fold]',item);
    if(toggle){
        if(localStorage.getItem(key+'-'+n.dataset.key)==='0')fold(n,true);
        toggle.onclick=()=>{fold(n,!n.classList.contains('folded'));render()};
        $('[data-zoom-branch]',item).onclick=()=>{
            focus=focus===n?null:n;fold(n,false);render();box.scrollTo(0,0);
        };
    }
    item.onpointerenter=()=>light(n);item.onpointerleave=()=>light(null);
    item.addEventListener('focusin',()=>light(n));
    item.addEventListener('focusout',()=>light(null));
    const add=$('[data-child]',item);
    if(add)add.onclick=()=>edit(n,true);
    if(dialog){
        item.draggable=!mobile.matches;
        item.ondragstart=e=>{if(e.target!==item){e.preventDefault();return}drag=n;e.dataTransfer.setData('text/plain',n.dataset.key)};
        item.ondragend=()=>drag=null;
        item.ondragover=e=>{if(drag&&!drag.contains(n)){e.preventDefault();item.classList.add('drop-here')}};
        item.ondragleave=()=>item.classList.remove('drop-here');
        item.ondrop=e=>{
            item.classList.remove('drop-here');
            e.preventDefault();
            if(drag&&!drag.contains(n)&&drag.dataset.parent!==n.dataset.key)edit(drag,false,n);
            drag=null;
        };
    }
 }
 box.onpointerdown=e=>{
    if(e.pointerType!=='mouse'||e.button!==0||e.target.closest('.tree-card'))return;
    const x=e.clientX+box.scrollLeft,y=e.clientY+box.scrollTop;
    box.setPointerCapture(e.pointerId);
    box.onpointermove=p=>{if(box.hasPointerCapture(p.pointerId))box.scrollTo(x-p.clientX,y-p.clientY)};
 };
 box.onwheel=e=>{
    if(!e.ctrlKey||mobile.matches)return;
    e.preventDefault();zoom(scale-Math.sign(e.deltaY)*.1);
 };
 mobile.onchange=()=>{scale=1;render()};
 new ResizeObserver(schedule).observe(world);
 render();
})();