'use strict';
const $ = id => document.getElementById(id);
let current = null, offset = 0, mode = 'new', generation = 0;
let searchSeq = 0, locked = false, loggedIn = false, last = '', timer;
const pending = new Map();
const stateText = {offline:'电脑离线', ready:'计算节点在线', paused:'已暂停', busy:'正在计算', unavailable:'模型不可用'};
const date = n => new Date(n*1000).toLocaleString('zh-CN', {hour12:false});
function notice(message='') {
  $('notice').textContent = message;
  $('notice').hidden = !message;
}
function element(tag, content, css='') {
  const el = document.createElement(tag);
  el.className = css;
  el.textContent = content;
  return el;
}
function gate() {
  loggedIn = false;
  generation++; searchSeq++;
  $('desk').hidden = true;
  $('gate').hidden = false;
  $('secret').value = '';
  current = null;
  $('editor').reset(); $('ask').reset(); $('query').value = '';
  for (const id of ['notes','answers','source','heading','stamp','archive']) $(id).replaceChildren();
  $('link').removeAttribute('href');
  pending.clear(); mode = 'new'; offset = 0; last = '';
}
async function api(path, data, method=data===undefined?'GET':'POST') {
  const res = await fetch(path, {method, headers:{'Content-Type':'application/json'},
    body:data===undefined?undefined:JSON.stringify(data), signal:AbortSignal.timeout(15000)});
  if (res.status===401) {
    if (loggedIn) { gate(); notice('会话已过期，请重新登录'); }
    throw Error('请检查个人访问密钥');
  }
  if (!res.ok) throw Object.assign(Error(({403:'请检查访问域名与服务配置',409:'内容或任务状态已改变，请重新打开笔记',
    404:'这条记录已不存在',422:'请检查输入长度、空白内容或链接格式',429:'尝试过于频繁，请稍后登录'})[res.status] || '服务暂不可用'),{status:res.status});
  return res.json();
}
async function action(fn) {
  if (locked) return;
  locked = true;
  notice();
  try { await fn(); }
  catch (e) { notice(e.name==='TypeError'||e.name==='TimeoutError'?'未能确认操作结果，请保留输入并重试。':e.message); }
  finally { locked = false; }
}
async function submit(path, payload) {
  const signature = JSON.stringify([path,payload]);
  if (!pending.has(signature)) pending.set(signature,crypto.randomUUID());
  const result = await api(path,{...payload,key:pending.get(signature)});
  pending.delete(signature);
  return result;
}
function dirty() {
  return (mode==='new'||mode==='edit') ?
    ['title','body','url','prompt'].some(id=>$(id).value!==(mode==='edit'?current[id]||'':'')) :
    Boolean($('question').value);
}
function leave() { return !dirty() || confirm('放弃尚未保存的输入？'); }
function view(value) {
  mode = value; generation++; last = '';
  $('editor').hidden = !['new','edit'].includes(mode);
  $('detail').hidden = mode!=='detail';
  $('history').hidden = mode!=='legacy';
  $('answers').replaceChildren();
  $('ask').reset();
  for (const el of $('notes').children) el.classList.toggle('active', el.dataset.id===current?.id);
}
function editor(edit=false) {
  if (!edit) current = null;
  view(edit?'edit':'new');
  $('editor').reset();
  if (edit) for (const key of ['title','body','url']) $(key).value = current[key];
  $('mode').textContent = edit?'编辑笔记 · 保留旧版原文与问答':'新建笔记';
  $('back').hidden = !edit;
  $('save').textContent = edit?'保存新版本':'保存笔记';
}
async function list() {
  const seq = ++searchSeq;
  const data = await api('/search',{q:$('query').value.slice(0,200),offset});
  if (seq!==searchSeq) return;
  $('desk').hidden = false; $('gate').hidden = true; loggedIn = true;
  $('node').textContent = stateText[data.node.state] || '状态未知';
  $('node').dataset.state = data.node.state;
  const nav = $('notes');
  nav.replaceChildren();
  for (const r of data.records) {
    const btn = element('button','',r.id===current?.id?'entry active':'entry');
    btn.dataset.id = r.id;
    btn.append(element('strong',r.title),element('small',r.preview),
      element('small',r.pending?r.pending+' 个问题待完成':date(r.updated),'meta'));
    btn.onclick = () => action(async()=>{ if (leave()) await openNote(r.id); });
    nav.append(btn);
  }
  if (!data.records.length) nav.append(element('p',$('query').value?'没有匹配的笔记':'保存的笔记会出现在这里','empty'));
  $('next').hidden = !data.more; $('prev').hidden = !offset;
}
function locate(quote) {
  const s = current.body, pos = s.indexOf(quote);
  if (pos<0) return;
  const hit = element('mark',quote);
  $('source').replaceChildren(s.slice(0,pos),hit,s.slice(pos+quote.length));
  hit.scrollIntoView({block:'center',behavior:'smooth'});
}
function render(tasks) {
  const key = JSON.stringify(tasks) + $('node').textContent;
  if (key===last) return;
  last = key;
  const answers = $('answers');
  answers.replaceChildren();
  for (const t of tasks) {
    const card = element('section','','answer');
    const state = {queued:'排队中 · '+$('node').textContent,running:'正在生成',done:'已完成',
      cancelled:'已取消', failed:'生成失败，可重新提问'}[t.status] || t.status;
    card.append(element('span',state+'   /   '+date(t.created),'caption'),element('h3',t.prompt));
    if (t.result) card.append(element('p',t.result));
    if (t.quote) {
      const source = element('button','查看原文  ↗  '+t.quote,'citation');
      source.onclick = ()=>locate(t.quote);
      card.append(source);
    }
    if (['running','queued'].includes(t.status)) {
      const cancel = element('button','取消任务');
      cancel.onclick = ()=>action(async()=>{
        await api('/tasks/'+t.id+'/cancel',{});
        await refresh();
      });
      card.append(cancel);
    } else if (current && t.status!=='done') {
      const retry = element('button','重新填写');
      retry.onclick = ()=>{ $('question').value = t.prompt; $('question').focus(); };
      card.append(retry);
    }
    answers.append(card);
  }
}
let revision=0;
async function loadRevision(number) {
  const gen=generation;
  const old=await api('/records/'+current.id+'/versions/'+number);
  if (gen!==generation) return;
  revision=number;
  $('olderVersion').disabled=number<=1;
  $('newerVersion').disabled=number>=current.version-1;
  $('archive').replaceChildren(element('span','第 '+number+' 版 · '+date(old.updated),'caption'),
    element('h3',old.title),element('p',old.body));
  if (old.url) $('archive').append(element('small',old.url));
  for (const t of old.tasks) {
    $('archive').append(element('h3',t.prompt),element('p',t.result || (t.status==='cancelled'?'任务已取消':'没有可用结果')));
    if (t.quote) $('archive').append(element('blockquote',t.quote));
  }
}
$('versions').ontoggle=()=>{
  if ($('versions').open && current) loadRevision(current.version-1).catch(e=>notice(e.message));
};
$('olderVersion').onclick=()=>action(()=>loadRevision(revision-1));
$('newerVersion').onclick=()=>action(()=>loadRevision(revision+1));
async function openNote(id) {
  const data = await api('/records/'+id);
  current = data; view('detail');
  $('versions').open=false;
  $('versions').hidden=data.version<2;
  $('archive').replaceChildren();
  $('heading').textContent=data.title; $('source').textContent=data.body;
  $('stamp').textContent='第 '+data.version+' 版 · '+date(data.updated);
  $('link').hidden=!data.url;
  if (data.url && /^https?:\/\//i.test(data.url)) $('link').href=data.url;
  else $('link').removeAttribute('href');
  render(data.tasks);
}
async function refresh() {
  const gen = generation;
  await list();
  if (gen!==generation || !loggedIn) return;
  if (mode==='detail') {
    const data = await api('/records/'+current.id).catch(e=>{
      if (e.status===404 && gen===generation) {
        editor(); notice('笔记已从其他设备删除'); return null;
      }
      throw e;
    });
    if (!data) return;
    if (gen!==generation || mode!=='detail') return;
    if (data.version!==current.version) { notice('原文已在其他设备更新，请重新打开'); return; }
    render(data.tasks);
  } else if (mode==='legacy') {
    const tasks = await api('/legacy?offset='+legacyOffset);
    if(gen===generation) {
      render(tasks);
      $('older').hidden=tasks.length<50; $('newer').hidden=!legacyOffset;
    }
  }
}
$('login').onsubmit = e=>{e.preventDefault(); action(async()=>{
  await api('/login',{token:$('secret').value});
  $('secret').value=''; editor(); await list();
});};
$('logout').onclick=()=>action(async()=>{ if (leave()) {await api('/logout',{}); gate();} });
$('new').onclick=()=>{ if (!locked && leave()) {editor(); $('title').focus();} };
$('edit').onclick=()=>{ if (!locked && leave()) editor(true); };
$('back').onclick=()=>action(async()=>{if(leave()) await openNote(current.id);});
$('remove').onclick=()=>action(async()=>{
  if (!confirm('删除全部版本的原文及其全部问题、排队任务和回答？在线数据无法撤销。')) return;
  await api('/records/'+current.id+'?version='+current.version,undefined,'DELETE');
  editor(); offset=0; await list();
});
$('editor').onsubmit=e=>{e.preventDefault();action(async()=>{
  const data = Object.fromEntries(['title','body','url','prompt'].map(k=>[k,$(k).value.trim()]));
  if (mode==='edit') {
    if (!confirm('保存新版本会停止旧版未完成的任务。已完成的问答可在历史版本中查看。继续？')) return;
    Object.assign(data,{record_id:current.id,version:current.version});
  }
  const result = await submit(mode==='edit'?'/records/replace':'/records',data);
  $('query').value=''; offset=0;
  await openNote(result.record_id); await list();
});};
$('ask').onsubmit=e=>{e.preventDefault();action(async()=>{
  await submit('/tasks',{record_id:current.id,version:current.version,prompt:$('question').value.trim()});
  $('question').value=''; await refresh();
});};
$('query').oninput=()=>{clearTimeout(timer);offset=0;timer=setTimeout(()=>list().catch(e=>notice(e.message)),250);};
$('prev').onclick=()=>action(async()=>{offset=Math.max(0,offset-50);await list();});
$('next').onclick=()=>action(async()=>{offset+=50;await list();});
let legacyOffset=0;
$('legacy').onclick=()=>action(async()=>{
  if (!leave()) return;
  current=null;legacyOffset=0;view('legacy');await refresh();
});
$('older').onclick=()=>action(async()=>{legacyOffset+=50;await refresh();});
$('newer').onclick=()=>action(async()=>{legacyOffset=Math.max(0,legacyOffset-50);await refresh();});
editor();
list().catch(e=>{gate();if(e.message!=='请检查个人访问密钥') notice('无法连接资料库，请检查网络');});
setInterval(()=>{
  if (loggedIn && !locked && !document.hidden) refresh().catch(e=>{
    if (!locked && loggedIn) notice('同步失败，当前内容可能已过时。请检查连接或重新打开笔记。');
  });
},6000);
