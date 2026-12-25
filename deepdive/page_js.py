"""Scripts that run inside the page. SEE numbers everything that can be used; nothing here presses anything."""
HEAD = r"""[...document.querySelectorAll('h1,h2,[role=heading][aria-level="1"],[role=heading][aria-level="2"]')].filter(e=>{const b=e.getBoundingClientRect();return b.width>1&&b.height>1&&b.bottom>0&&b.top<innerHeight&&getComputedStyle(e).visibility!=='hidden'}).map(e=>e.innerText.replace(/\s+/g,' ').trim().slice(0,80)).filter(x=>x.length>1)"""

SEE = r"""((find)=>{
const W=window.__dd||(window.__dd={n:0,ids:new WeakMap(),el:{}});
const out=[],seen=new Set(),vis=(e,w)=>{const r=e.getBoundingClientRect(),s=w.getComputedStyle(e);return r.width>2&&r.height>2&&s.visibility!=='hidden'&&s.display!=='none'&&+s.opacity>.05};
const clean=s=>(s||'').replace(/\s+/g,' ').trim();
const bare=l=>{const c=l.cloneNode(true);c.querySelectorAll('select,option,input,textarea,button').forEach(x=>x.remove());return clean(c.textContent)};
const near=e=>{const id=e.id&&e.ownerDocument.querySelector('label[for="'+CSS.escape(e.id)+'"]');if(id)return bare(id);const l=e.closest('label');if(l&&bare(l))return bare(l);if(e.placeholder)return clean(e.placeholder);
 let p=e.previousElementSibling;if(p&&clean(p.innerText).length<40&&clean(p.innerText))return clean(p.innerText);const c=e.closest('td');if(c&&c.previousElementSibling)return clean(c.previousElementSibling.innerText).slice(0,40);
 p=e.parentElement&&e.parentElement.previousElementSibling;return p&&clean(p.innerText).length<40?clean(p.innerText):''};
const name=e=>{const t=e.tagName,by=e.getAttribute('aria-labelledby');let s=e.getAttribute('aria-label')||(by&&by.split(/\s+/).map(i=>(e.ownerDocument.getElementById(i)||{}).innerText||'').join(' '));
 if(!s&&/^(INPUT|SELECT|TEXTAREA)$/.test(t)&&!/^(button|submit|reset)$/.test(e.type))s=near(e)||e.placeholder||e.name;
 if(!s&&t==='INPUT')s=e.value;if(!s)s=clean(e.innerText)||clean((e.querySelector&&e.querySelector('img[alt]:not([alt=""])')||{}).alt)||e.alt||e.title||(e.querySelector&&e.querySelector('svg title')||{}).textContent||e.id||String(e.className.baseVal===undefined?e.className:'').split(' ')[0];return clean(s).slice(0,90)};
const kind=e=>{const r=e.getAttribute('role'),t=e.tagName;if(r)return r;if(t==='A')return 'link';if(t==='INPUT')return {checkbox:'checkbox',radio:'radio',button:'button',submit:'button',reset:'button',file:'file',range:'slider'}[e.type]||'field';
 if(t==='TEXTAREA'||e.isContentEditable||e.__ddcaret)return 'field';if(t==='SELECT')return 'list';if(t==='CANVAS')return 'canvas';return 'button'};
const roles=/^(button|link|menuitem|menuitemcheckbox|menuitemradio|tab|option|checkbox|radio|switch|textbox|combobox|listbox|slider|treeitem|gridcell|spinbutton|searchbox)$/;
const walk=(root,w,ox,oy)=>{const all=root.querySelectorAll('*');const buf=[...root.querySelectorAll('iframe')].some(f=>{try{return f.offsetHeight<=2&&f.contentDocument.body.isContentEditable}catch(_){return false}});for(const e of all){
 if(e.shadowRoot)walk(e.shadowRoot,w,ox,oy);
 if(e.tagName==='IFRAME'){try{const d=e.contentDocument,r=e.getBoundingClientRect();if(d&&d.body&&vis(e,w))walk(d,e.contentWindow,ox+r.left+e.clientLeft,oy+r.top+e.clientTop)}catch(_){}continue}
 const t=e.tagName,r0=e.getAttribute('role');let hit=/^(A|BUTTON|INPUT|SELECT|TEXTAREA|SUMMARY|CANVAS)$/.test(t)||(r0&&roles.test(r0))||e.isContentEditable&&!(e.parentElement&&e.parentElement.isContentEditable)||e.hasAttribute('onclick')||typeof e.onclick==='function'||e.draggable&&t!=='IMG';
 if(!hit&&w.getComputedStyle(e).cursor==='pointer'&&!(e.parentElement&&w.getComputedStyle(e.parentElement).cursor==='pointer'))hit=!e.querySelector('a,button,input,select');
 if(!hit&&!e.children.length&&clean(e.textContent)&&w.getComputedStyle(e).cursor==='pointer'){const p=e.parentElement,k=p?[...p.children].filter(c=>c.tagName===t&&c!==e):[];hit=k.length>0&&!p.closest('a,button')&&!/^(SPAN|B|I|EM|STRONG|SMALL|TD)$/.test(t)}
 const caret=!hit&&buf&&!e.isContentEditable&&!!clean(e.innerText)&&w.getComputedStyle(e).cursor==='text'&&!(e.parentElement&&w.getComputedStyle(e.parentElement).cursor==='text');if(caret)hit=e.__ddcaret=true;
 if(!hit||t==='A'&&!e.href&&!e.onclick&&!r0&&w.getComputedStyle(e).cursor!=='pointer'||t==='INPUT'&&e.type==='hidden'||!vis(e,w)&&!(t==='INPUT'&&e.type==='file'))continue;
 const up=e.parentElement&&e.parentElement.closest('a,button,[role=button],[role=link],[role=tab],[role=menuitem],[role=option]');if(up&&!/^(INPUT|SELECT|TEXTAREA)$/.test(t)&&seen.has(up))continue;
 seen.add(e);let id=W.ids.get(e);if(!id){id=++W.n;W.ids.set(e,id)}W.el[id]=e;
 const r=e.getBoundingClientRect(),y=r.top+oy,k=kind(e);let st=[];
 if(e.disabled||e.getAttribute('aria-disabled')==='true')st.push('disabled');
 if(e.checked||e.getAttribute('aria-checked')==='true')st.push('checked');if(e.getAttribute('aria-selected')==='true'||e.getAttribute('aria-current')&&e.getAttribute('aria-current')!=='false')st.push('selected');
 if(e.getAttribute('aria-expanded')==='true')st.push('open');if(e===e.ownerDocument.activeElement&&e!==document.body)st.push('focus');
 let v='';if(k==='list'&&t==='SELECT')v=clean((e.selectedOptions[0]||{}).text)+' of {'+[...e.options].slice(0,25).map(o=>clean(o.text)).join(' | ')+'}';else if(/^(field|textbox|searchbox|combobox|spinbutton|slider)$/.test(k))v=e.type==='password'?(e.value?'****':''):clean(e.value===undefined?e.innerText:e.value).slice(0,120);
 if(caret&&(/placeholder/i.test(String(e.className))||e.querySelector('[class*=placeholder]')))v='';const cc=t==='LABEL'&&e.control;let kk=k;if(cc&&/^(radio|checkbox)$/.test(cc.type)){kk=cc.type;if(cc.checked)st.push('checked')}
 const nm=name(e);(W.sig||(W.sig={}))[id]=[kk,nm,location.href];
 out.push({id,k:kk,n:nm,v,st,on:y+r.height>0&&y<innerHeight&&r.left+ox<innerWidth&&r.left+ox+r.width>0,y:Math.round(y+scrollY),x:Math.round(r.left+ox),w:Math.round(r.width),hh:Math.round(r.height),vy:Math.round(y)})}};
walk(document,window,0,0);
const same={};for(const o of out)if(o.k==='link'&&o.n&&o.n.length<=8)(same[o.n]||(same[o.n]=[])).push(o);
for(const g of Object.values(same))if(g.length>1){const E=g.map(o=>W.el[o.id]);g.forEach((o,i)=>{
 for(let p=E[i].parentElement,d=0;p&&d<5&&!E.some((x,j)=>j!==i&&p.contains(x));p=p.parentElement,d++){const h=p.querySelector('h1,h2,h3,h4,h5,h6,strong,dt'),s=[h&&h.innerText,...(p.innerText||'').split('\n'),...[...p.querySelectorAll('img[alt]')].map(x=>x.alt)].map(clean).find(x=>x&&x!==o.n&&x.length>1);
  if(s){o.n+=' ('+s.slice(0,24)+')';if(W.sig[o.id])W.sig[o.id][1]=o.n;break}}})}
const num=e=>{let id=W.ids.get(e);if(!id){id=++W.n;W.ids.set(e,id)}W.el[id]=e;return id},docs=[document];document.querySelectorAll('iframe').forEach(f=>{try{if(f.contentDocument&&f.contentDocument.body&&f.offsetHeight>50)docs.push(f.contentDocument)}catch(_){}});
const big=[],pics=[];for(const d of docs){const go=e=>{const q=d.defaultView.getComputedStyle(e),z=e.getBoundingClientRect();if(q.display==='none'||q.visibility==='hidden'||+q.opacity<=.05)return;const n=(e.innerText||'').length;if(n<250)return;if((z.width<=2||z.height<=2)&&(e===d.body||q.overflowY==='visible'))return[...e.children].forEach(go);if(z.width<=2||z.height<=2)return;const k=[...e.children].filter(c=>(c.innerText||'').length>=n*.85);if(k.length)return k.forEach(go);
 const a=[...e.querySelectorAll('a')].reduce((s,x)=>s+(x.innerText||'').length,0);const sub=[...e.children].filter(c=>(c.innerText||'').length>=250);
 const roll=e!==d.body&&/auto|scroll/.test(q.overflowY)&&e.scrollHeight>e.clientHeight+20;if(a<n*.5&&(roll||e.children.length<3||sub.length<2||sub.length<e.children.length*.5))big.push({e,n});sub.forEach(go)};go(d.body);
 d.querySelectorAll('img,video').forEach(i=>{const r=i.getBoundingClientRect();if(r.width>=150&&r.height>=80&&vis(i,d.defaultView))pics.push({i,r})})}
const more=find?[]:[...big.sort((a,b)=>b.n-a.n).slice(0,5).map(b=>'['+num(b.e)+'] text '+b.n+' chars: '+clean(b.e.innerText).slice(0,60)+'…'),...pics.sort((a,b)=>b.r.width*b.r.height-a.r.width*a.r.height).slice(0,5).map(p=>'['+num(p.i)+'] picture '+Math.round(p.r.width)+'x'+Math.round(p.r.height)+' '+clean(p.i.alt||p.i.title).slice(0,50))];
let L=out;if(find){const q=find.toLowerCase().split(/\s+/);const f=out.filter(o=>q.every(w=>(o.n+' '+o.v+' '+o.k).toLowerCase().includes(w)));if(f.length)L=f}
const err=[...document.querySelectorAll('[role=alert],[role=status],[role=dialog],[aria-invalid=true],.error,.toast')].filter(e=>vis(e,window)).map(e=>clean(e.innerText).slice(0,200)).filter(Boolean);
return {url:location.href,title:document.title,more,items:L,total:out.length,note:[...new Set(err)].slice(0,4),h:Math.round(document.documentElement.scrollHeight),top:Math.round(scrollY),view:innerHeight,ready:document.readyState}})"""

SPOT = r"""((id)=>{const e=(window.__dd||{el:{}}).el[id];if(!e||!e.isConnected)return null;e.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
let r=e.getBoundingClientRect(),w=e.ownerDocument.defaultView,x=r.left+r.width/2,y=r.top+r.height/2;const q=e.getClientRects();if(q.length>1&&q[0].width>2){r=q[0];x=r.left+r.width/2;y=r.top+r.height/2}
let h=e.getRootNode().elementFromPoint(x,y),cover='';if(h&&h!==e&&!e.contains(h)&&!h.contains(e)&&!(h.closest('label')&&h.closest('label').control===e))cover=(h.innerText||h.id||h.className||h.tagName).toString().replace(/\s+/g,' ').trim().slice(0,60)||h.tagName;
while(w!==top&&w.frameElement){const f=w.frameElement,b=f.getBoundingClientRect();x+=b.left+f.clientLeft;y+=b.top+f.clientTop;w=w.parent}
const al=e.closest('a[href]'),go=al&&!/^(https?|javascript|about|blob|data|file):/.test(al.protocol)?al.getAttribute('href'):'';
return {x,y,cover,go,tag:e.tagName,type:e.type||'',off:!!e.disabled,caret:!!e.__ddcaret,edit:e.isContentEditable||/^(INPUT|TEXTAREA)$/.test(e.tagName)}})"""

QUIET = r"""(ms=>new Promise(ok=>{let t=setTimeout(ok,ms);const o=new MutationObserver(()=>{clearTimeout(t);t=setTimeout(done,ms)}),done=()=>{o.disconnect();ok()};
o.observe(document,{subtree:true,childList:true,attributes:true,characterData:true});setTimeout(done,700)}))"""

READ = r"""((find)=>{const b=document.querySelector('article,main,[role=main]');let t=(b&&b.innerText.length>400?b:document.body).innerText;
for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(d&&d.body&&f.offsetHeight>50)t+='\n[inner frame] '+d.body.innerText}catch(_){}}
t=t.replace(/[ \t]+/g,' ').replace(/\n\s*\n+/g,'\n').trim();if(!find)return t;const q=find.toLowerCase(),L=t.split('\n'),k=[];L.forEach((x,i)=>{if(x.toLowerCase().includes(q))for(let j=Math.max(0,i-2);j<=Math.min(L.length-1,i+4);j++)k.push(j)});
return [...new Set(k)].map(i=>L[i]).join('\n')||'(those words are not on the page)'})"""

WRITING = r"""(()=>{const f=d=>[...d.querySelectorAll('textarea,[contenteditable]:not([contenteditable=false])')].some(e=>!/combobox|searchbox/.test(e.getAttribute('role')||'')&&(e.value===undefined?e.innerText.trim().length>1:e.value!==e.defaultValue&&e.value.trim().length>1))||[...d.querySelectorAll('iframe')].some(i=>{try{return i.contentDocument?f(i.contentDocument):false}catch(_){return false}});return f(document)})()"""

