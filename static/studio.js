'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const button = (label, action, id = '', primary = false) =>
  `<button data-action="${action}" data-id="${id}" class="${primary ? 'primary' : ''}">${label}</button>`;
const tag = text => `<span class="tag">${esc(text)}</span>`;
const storeKey = 'refire.studio.1';
const db = JSON.parse(localStorage.getItem(storeKey) || 'null') ||
  {notes:'', history:[], cards:[], audio:true, preview:false, current:null};
db.pending ??= [];
if (db.current) db.current.session ??= jobId();
for (const job of db.pending) job.session ??= job.id;
let connection;
const day = 86400000;
const due = () => db.cards.filter(c => c.due <= Date.now()).sort((a,b) => a.due-b.due);
const when = t => new Date(t).toLocaleDateString('es-ES',{day:'numeric',month:'short',year:'numeric'});
let catalog = [], offset = 0, filter = '', busy = false, recorder, timer, player, playback = 0;
const route = () => location.hash.slice(1) || 'home';
function notice(text = '') {
  $('status').hidden = !text;
  $('status').textContent = text;
}
function save() {
  try { localStorage.setItem(storeKey, JSON.stringify(db)); }
  catch { notice('Sin espacio local. Exporta tus datos desde Preferencias antes de cerrar.'); }
}
async function request(action, data) {
  const raw = data instanceof Blob;
  if (['reply','scene','help'].includes(action)) data.model=db.model;
  const response = await fetch('/api/coach/' + action, {
    method:'POST', headers:{'X-Refire':'studio','Content-Type':raw ? data.type : 'application/json'},
    body:raw ? data : JSON.stringify(data), signal:AbortSignal.timeout(250000)
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.detail || 'No se pudo completar la petición.');
  return result;
}
function silence() {
  playback++;
  player?.pause();
  window.speechSynthesis?.cancel();
}
async function speak(text) {
  silence();
  const token = playback;
  try {
    const {wav} = await request('voice',{text});
    if (token !== playback) return;
    player = new Audio('data:audio/wav;base64,' + wav);
    await player.play();
  } catch {
    if (token !== playback) return;
    const voice = window.speechSynthesis?.getVoices().find(v => v.localService && v.lang.startsWith('en'));
    if (!voice) return notice('Audio no disponible. Pulsa Escuchar para reintentar o continúa por escrito.');
    const msg = new SpeechSynthesisUtterance(text);
    msg.voice = voice;
    speechSynthesis.speak(msg);
  }
}
function go(name) {
  if (route() === name) render();
  else location.hash = name;
}
function banner(scene, i) {
  const paths = Array.from({length:36},(_,j) =>
    `<path d="M-12 ${155+j} C90 ${175+j*3} 110 ${-130+j*6} 204 ${120+j*3} S310 ${310-j*8} 430 ${105+j*3}"/>`).join('');
  return `<div class="hero"><svg class="wave" viewBox="0 0 400 320" fill="none" stroke="#7554cc" stroke-width="1.45" aria-hidden="true">${paths}</svg>
    <article>${tag(scene.kind + (scene.kind==='Rápidas' ? '  /  Breve' : '  /  8–12 turnos orientativos'))}<h2>${esc(scene.title)}</h2><p>${esc(scene.goal)}</p>
    <div class="actions">${button('▶ &nbsp; Empezar','start',i,true)}${button('Otra escena ↻','shuffle')}</div></article></div>`;
}
function home() {
  const recommended = db.history.length && db.history.length % 5 === 0
    ? catalog.findIndex(scene=>scene.kind==='Evaluación') + Math.floor(db.history.length/5-1)%3
    : db.history.length * 5;
  const i = (recommended + offset) % catalog.length;
  const next = due()[0];
  return `<div class="row"><h1>¿Hablamos en inglés?</h1>${button('Hablar con Sam','tutor')}</div>
    <p class="sub">${db.history.length ? 'Tu próximo objetivo · ' + esc(db.history[0].focus) : 'Sam, tu profesor · Empieza con una conversación corta o cuéntame qué quieres practicar.'}</p>
    ${db.current ? '<div class="card row">Tienes una conversación en curso.'+button('Continuar','resume')+'</div>' : ''}
    ${next ? '<div class="row card">Tienes '+due().length+' expresiones para repasar.'+button('Recuperar de memoria','recall',db.cards.indexOf(next),true)+'</div>' : ''}
    ${db.history.length ? button('Practicar el último objetivo →','transfer',db.history[0].time) : ''}
    ${banner(catalog[i],i)}
    <h2>Entrena a tu ritmo</h2><div class="grid">
    ${[['Entrevista','Defiende tu experiencia en una entrevista.'],['Reformular','Di lo mismo con otras palabras.'],['Rápidas','Improvisa una respuesta breve.']].map(([k,p]) =>
    `<article class="card">${tag(k)}<p>${p}</p><div class="actions">${button('Ver escenas →','filter',k)}</div></article>`).join('')}</div>`;
}
function practice() {
  const types = [...new Set(catalog.map(s=>s.kind))];
  return `<h1>Practicar</h1><p>Elige una escena o prepara una situación propia con Sam.</p>
    <div class="card"><label for="topic">¿Qué te gustaría ensayar?</label>
    <input id="topic" maxlength="850" placeholder="Negociar el alcance de un proyecto con un cliente">
    <div class="actions">${button('Crear escena','custom','',true)}${button('Charlar con Sam','tutor')}</div></div>
    <label for="filter">Tipo de práctica</label><select id="filter"><option value="">Todas las escenas</option>
    ${types.map(k=>`<option ${k===filter?'selected':''}>${esc(k)}</option>`).join('')}</select>
    <div class="grid">${catalog.map((s,i)=>filter && filter!==s.kind ? '' :
      `<article class="card">${tag(s.kind)}<h3>${esc(s.title)}</h3><p>${esc(s.goal)}</p>
      <div class="actions">${button('Empezar →','start',i)}</div></article>`).join('')}</div>`;
}
function chat() {
  const s = db.current;
  if (!s) return home();
  return `<div class="narrow">${tag(s.kind + '  /  ' + Math.floor(s.lines.length/2) + ' turnos')}
    <a class="sub" href="#settings">${esc(modelLabel(db.model))} · Cambiar modelo</a>
    <h2>${esc(s.title)}</h2><p>${esc(s.goal)}</p>
    <div class="dialogue" id="log" aria-live="polite">${s.lines.map((l,i)=>
      `<div class="bubble ${i%2?'mine':''}"><small>${i%2?'Tú':s.tutor?'Sam':'Interlocutor'}</small><p lang="en">${esc(l)}</p>
      ${i%2?'':button('Escuchar','listen',i)}
      ${s.metrics?.[i] ? '<small> '+esc(modelLabel(s.metrics[i].model))+' · '+(s.metrics[i].ms/1000).toFixed(2)+' s de modelo</small>' : ''}</div>`).join('')}</div>
    <div class="card"><textarea id="draft" maxlength="3900" aria-label="Tu intervención" placeholder="Habla o escribe en inglés…">${esc(s.draft)}</textarea>
    <div class="actions">${button('● Grabar','mic','',true)}${button('Enviar','send')}${button('Silenciar','stop')}</div>
    <small>${db.preview?'Revisa la transcripción antes de enviar.':'Pulsa de nuevo para enviar la grabación.'} · Enter para enviar</small>
    <details><summary>Me he quedado en blanco</summary>
    <p>${esc(s.hint)}</p><input id="question" maxlength="500" placeholder="¿Cómo digo «aplazar»?" aria-label="Pregunta a Sam">
    ${button('Pedir ayuda a Sam','help')}<p id="clue"></p></details></div>
    <div class="actions">${s.lines.length>1 ? (s.target && !s.aids ? button('Terminar · Lo recordé','finish','yes',true)+button('Terminar · Necesito repasar','finish') : button('Terminar','finish','',true)) + button('Deshacer último turno','undo'):''}
    ${button('Descartar','discard')}</div></div>`;
}
function review(r) {
  return `<article class="card">${tag(when(r.time)+' · '+r.turns+' turnos · '+r.aids+' ayudas')}
    <h3>${esc(r.title)}</h3>${r.model?tag(modelLabel(r.model)):""}<p>${esc(r.strength)}</p>
    ${r.items.map((c,i)=>`<div class="card"><small>Dijiste</small><p>${esc(c.said)}</p>
    <details><summary>Intenta reformularlo y después compara</summary><p><strong>${esc(c.better)}</strong></p><p>${esc(c.why)}</p>
    ${button('Guardar «'+esc(c.phrase)+'»','keep',r.time+'-'+i)}</details></div>`).join('')}
    ${r.dialogue ? '<details><summary>Ver conversación</summary>'+r.dialogue.map((line,i)=>'<p><b>'+(i%2?'Tú':'Interlocutor')+'</b> · '+esc(line)+'</p>').join('')+'</details>' : ''}
    <p><b>Próximo objetivo</b> · ${esc(r.focus)}</p><p>${esc(r.next)}</p>
    <div class="actions">${button('Segundo intento','retry',r.time,true)}${button('Nueva situación','transfer',r.time)}</div></article>`;
}
function library() {
  return `<h1>Mi inglés</h1><p>${due().length} repasos pendientes · Recupera cada expresión antes de mirar la respuesta.</p>
    <div class="card"><input id="phrase" maxlength="150" aria-label="Expresión" placeholder="Expresión en inglés">
    <input id="cue" maxlength="500" aria-label="Pista" placeholder="Una situación o pista para recordarla">${button('Añadir','add')}</div>
    ${db.cards.map((c,i)=>`<article class="card">${tag(c.due<=Date.now()?'Para hoy':'Repaso · '+when(c.due))}
    <h3>${esc(c.phrase)}</h3><p>${esc(c.cue)}</p><small>${c.level} aciertos consecutivos sin pista · ${c.uses} usos detectados en otras escenas</small>
    <div class="actions">${button('Practicar','recall',i)}${button('Editar','edit',i)}${button('Eliminar','remove',i)}</div></article>`).join('')}`;
}
function progress() {
  const stats = [[db.history.length,'Conversaciones'],[db.history.reduce((n,r)=>n+r.turns,0),'Turnos completados'],[db.cards.length,'Expresiones guardadas']];
  const recent = db.history.slice(0,7).reverse();
  const graph = recent.map(r=>`<div class="trend"><small>${tag(r.kind || 'Práctica')}${when(r.time)}</small>
    <div><meter min="0" max="${Math.max(...recent.map(x=>x.turns))}" value="${r.turns}"></meter>
    <small>${r.turns} turnos · ${r.aids} ayudas</small></div></div>`).join('');
  return `<h1>Progreso</h1><div class="grid">${stats.map(([n,t])=>`<div class="card"><span class="num">${n}</span>${t}</div>`).join('')}</div>
    ${graph ? '<details><summary>Últimas sesiones</summary>'+graph+'</details>' : ''}
    <div class="row"><h2>Revisiones de Sam</h2>${button('Evaluación oral','filter','Evaluación')}</div>
    <p class="sub">Compara tus respuestas en situaciones similares. Las sugerencias se basan en el texto y no certifican tu nivel.</p>
    ${db.pending.map(pendingCard).join('')}
    ${db.history.map(review).join('') || (db.pending.length ? '' : '<p>Termina una conversación para ver tu primera revisión.</p>')}`;
}
function settings() {
  return `<div class="narrow"><h1>Preferencias</h1><div class="card">
    <label for="model">Modelo de conversación · ${esc(connection.provider)}</label>
    ${connection.default ? `<select id="model">${Object.entries(connection.models).map(([id,name])=>
      `<option value="${esc(id)}" ${id===db.model?'selected':''}>${esc(name)}</option>`).join('')}</select>
    <small>Se aplica desde el siguiente turno. Cada respuesta indica el tiempo del modelo, sin transcripción ni voz.</small>`
    : '<small>Sin conexión directa. Configura OPENCODE_GO_API_KEY y reinicia Refire.</small>'}
    <p class="sub">Análisis y reintentos · ${esc(modelLabel(connection.review_model))} mediante OpenCode Go.</p>
    <label for="notes">Lo que quieres que Sam recuerde</label>
    <textarea id="notes" maxlength="950" placeholder="Mi trabajo, mis objetivos, mis intereses…">${esc(db.notes)}</textarea>
    <label><input id="auto" type="checkbox" ${db.audio?'checked':''}> Leer las respuestas en voz alta</label>
    <label><input id="preview" type="checkbox" ${db.preview?'checked':''}> Revisar la transcripción antes de enviarla</label>
    ${button('Guardar','settings','',true)}</div>
    <p>Este navegador guarda tu conversación en curso, las revisiones y las expresiones. El audio se procesa localmente. El texto se envía al modelo configurado. Sam recibe tus notas y objetivos recientes.</p>
    <p>La grabación termina automáticamente a los 90 segundos. Puedes encadenar tantos turnos como quieras. Para pedir una pista en español, escribe en el desplegable de ayuda.</p>
    <div class="actions">${button('Exportar datos','export')}${button('Borrar datos del profesor','clear')}</div></div>`;
}
function render() {
  const page = route();
  if (page==='progress' && db.unread) {db.unread=false;save();}
  updateBadge();
  const pages = {home,practice,library,progress,settings,chat};
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+page));
  $('view').innerHTML = '<fieldset id="panel">'+(Object.hasOwn(pages,page)?pages[page]:home)()+'</fieldset>';
  $('panel').disabled = busy;
  if ($('log')) $('log').scrollTop = $('log').scrollHeight;
  if ($('filter')) $('filter').onchange = e=>{filter=e.target.value;render();};
  if ($('draft')) {
    $('draft').oninput = e=>{db.current.draft=e.target.value;save();};
    $('draft').onkeydown = e=>{
      if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('panel').querySelector('[data-action=send]').click();
      }
    };
  }
}
function begin(scene) {
  if (db.current && !confirm('¿Descartar la conversación en curso?')) return;
  db.current = {...scene, session:jobId(), lines:[scene.opener], aids:0, draft:''};
  save();
  go('chat');
  if (db.audio) speak(scene.opener);
}
function tutor(opener, goal='Habla de lo que quieras o pide un ejercicio.', extra={}) {
  begin({title:'Sam',kind:'Profesor',tutor:true,goal,opener,...extra});
}
async function custom(topic) {
  if (!topic.trim()) throw Error('Escribe una situación.');
  const scene = await request('scene',{topic:topic.slice(0,1200)});
  if (['practice','progress','home'].includes(route())) begin({...scene,kind:'Personalizada'});
}
function addCard(phrase,cue) {
  if (!phrase || !cue) throw Error('Escribe la expresión y la pista.');
  if (db.cards.some(c=>c.phrase.toLowerCase()===phrase.toLowerCase())) throw Error('Ya está en Mi inglés.');
  db.cards.push({phrase,cue,level:0,uses:0,due:Date.now()});
  save();
  go('library');
}
function grade(card, ok) {
  card.level = ok ? card.level+1 : 0;
  card.due = Date.now() + (ok ? day*[1,3,7,14,30][Math.min(4,card.level-1)] : 600000);
}
async function send(s) {
  const line = s.draft.trim();
  if (line.length>4000) throw Error('Acorta la respuesta a 4000 caracteres.');
  if (!line) throw Error('Graba o escribe una respuesta.');
  const lines = [...s.lines,line];
  const notes = [db.notes, s.target && 'Prompt for this phrase without revealing it: '+s.target,
    ...db.history.slice(0,3).map(r=>r.title+' — '+r.focus),
    ...due().slice(0,3).map(c=>'Elicit indirectly: '+c.phrase)]
    .filter(Boolean).join('\n').slice(0,3000) || 'First conversation';
  const reply = await request('reply',{session:s.session,kind:s.target?'Repaso':s.kind,lines,role:s.role,tutor:s.tutor,notes:s.tutor?notes:undefined});
  if (reply.text.length>4000) throw Error('Respuesta demasiado larga. Intenta reformular la pregunta.');
  s.lines.push(line,reply.text);
  s.metrics ??= {};
  s.metrics[s.lines.length-1]={ms:reply.ms,model:reply.model};
  s.draft='';
  save();
  render();
  if (route()==='chat' && db.audio) speak(reply.text);
}
function jobId() {
  return crypto.randomUUID().replaceAll('-','');
}
function modelLabel(model) {
  return model ? (connection.models[model] || model) : connection.provider;
}
function updateBadge() {
  const count = db.pending.length;
  const failed = db.pending.filter(j=>j.error).length;
  $('jobs').textContent = failed ? ' · '+failed+' con error' :
    count ? ' · '+count+' en curso' : db.unread ? ' · ✓' : '';
}
function pendingCard(job) {
  return `<article class="card" id="pending-${job.id}">
    ${tag(job.error ? 'Revisión pendiente' : job.state==='running' ? 'Analizando…' : 'En cola…')}
    <h3>${esc(job.title)}</h3><p>${esc(job.error || 'Sesión guardada. Puedes seguir practicando mientras Sam la revisa.')}</p>
    <small>${esc(modelLabel(job.model))} · ${job.turns} turnos</small>
    <div class="actions">${job.error ? button('Reintentar con '+esc(modelLabel(connection.review_model)),'reanalyze',job.id) : ''}
    <a class="button" href="#practice">Seguir practicando →</a></div>
    <details><summary>Ver conversación</summary>${job.dialogue.map(esc).join('<br>')}</details></article>`;
}
function refreshJob(job) {
  save();
  updateBadge();
  const el=$('pending-'+job.id);
  if (el) el.outerHTML=pendingCard(job);
}
const subscriptions = new Set();
function watch(job) {
  if (subscriptions.size>=3) {
    setTimeout(()=>watch(job),1000);
    return;
  }
  const source=new EventSource('/api/coach/reviews/'+job.id);
  subscriptions.add(source);
  source.onmessage=({data})=>{
    const event=JSON.parse(data);
    job.state=event.state;
    if (['queued','running'].includes(event.state)) return refreshJob(job);
    source.close();
    subscriptions.delete(source);
    if (event.state!=='done') {
      job.error=event.detail || 'El servidor ya no conserva el resultado. Puedes volver a solicitarlo.';
      return refreshJob(job);
    }
    db.pending=db.pending.filter(j=>j!==job);
    db.history.push({...job,...event.result});
    db.history.sort((a,b)=>b.time-a.time);
    db.unread=route()!=='progress';
    save();
    updateBadge();
    if (!db.unread) render();
  };
  source.onerror=()=>{
    if (source.readyState===EventSource.CLOSED) {
      subscriptions.delete(source);
      setTimeout(()=>watch(job),3000);
    }
  };
}
async function submitReview(job) {
  try {
    await request('reviews',{id:job.id,session:job.session,lines:job.dialogue,goal:job.goal});
    job.accepted=true;
    save();
    watch(job);
  } catch (e) {
    setTimeout(()=>{
      job.error=e.message;
      refreshJob(job);
    },250);
  }
}
function finish(s, remembered=false) {
  if (!s || s.lines.length<3) return;
  const words = s.lines.filter((_,i)=>i%2).join('\n').toLowerCase();
  for (const card of db.cards) {
    if (card.phrase===s.target) grade(card,!s.aids && remembered);
    else if (!s.tutor && !s.aids && words.includes(card.phrase.toLowerCase())) card.uses++;
  }
  const job={id:jobId(),session:s.session,model:connection.review_model,goal:s.goal,dialogue:s.lines,kind:s.kind,
    time:Date.now(),turns:Math.floor(s.lines.length/2),title:s.title,aids:s.aids};
  db.pending.unshift(job);
  db.current=null;
  save();
  go('progress');
  void submitReview(job);
}
function endRecording(cancel=false) {
  if (!recorder) return;
  clearTimeout(timer);
  if (cancel) recorder.onstop=null;
  recorder.stop();
  recorder.stream.getTracks().forEach(t=>t.stop());
  recorder=null;
}
async function mic(s) {
  if (recorder) return endRecording();
  if (!navigator.mediaDevices || !window.MediaRecorder) throw Error('Micrófono no disponible. Usa localhost o escribe tu respuesta.');
  const stream = await navigator.mediaDevices.getUserMedia({audio:true});
  if (route()!=='chat') {stream.getTracks().forEach(t=>t.stop());return;}
  try {
    const chunks=[];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = e=>chunks.push(e.data);
    recorder.onstop = ()=>run(async()=>{
      render();
      const {text} = await request('listen',new Blob(chunks,{type:chunks[0]?.type || 'audio/webm'}));
      s.draft = [s.draft,text].filter(Boolean).join(' ');
      save();
      render();
      if (!db.preview && route()==='chat') await send(s);
    },'Transcribiendo tu voz…');
    recorder.start();
    timer=setTimeout(()=>endRecording(),90000);
    $('panel').querySelectorAll('button,textarea').forEach(el=>{
      if (el.dataset.action==='mic') {
        el.classList.add('recording');
        el.textContent='■ Terminar grabación';
      } else el.disabled=true;
    });
  } catch (e) {
    stream.getTracks().forEach(t=>t.stop());
    recorder=null;
    throw e;
  }
}
async function act(action,id) {
  const s=db.current, c=db.cards[id], [time,index]=id.split('-');
  const r=db.history.find(item=>item.time===Number(time));
  switch(action) {
    case 'start': return begin(catalog[id]);
    case 'shuffle': offset++;return render();
    case 'resume': return go('chat');
    case 'filter': filter=id;return go('practice');
    case 'custom': return custom($('topic').value);
    case 'tutor': return tutor(db.history.length ?
      "Good to see you! Want to pick up where we left off or talk about something new?" :
      "Hey, I'm Sam. What's one situation at work where you'd like to feel more confident speaking English?",
      db.history[0]?.focus);
    case 'send': return send(s);
    case 'mic': return mic(s);
    case 'listen': return speak(s.lines[id]);
    case 'stop': return silence();
    case 'undo': s.draft=s.lines.splice(-2)[0];break;
    case 'discard':
      if (s.lines.length>1 && !confirm('¿Descartar sin guardar una revisión?')) return;
      db.current=null;save();return go('home');
    case 'help': {
      const answer=await request('help',{session:s.session,lines:s.lines,question:$('question').value.trim() || 'Give me a useful phrase.'});
      save();
      if ($('clue')) $('clue').textContent=answer.text;
      return;
    }
    case 'finish': return finish(s,id==='yes');
    case 'reanalyze': {
      const job=db.pending.find(j=>j.id===id);
      if (!job?.error) return;
      if (job.accepted || job.model!==connection.review_model) job.id=jobId();
      Object.assign(job,{model:connection.review_model,error:null,accepted:false,state:'queued'});
      save();render();
      void submitReview(job);
      return;
    }
    case 'retry': return tutor(r.next,r.focus);
    case 'transfer': return custom('New context to practise '+r.focus+' Target: '+r.items.map(i=>i.phrase).join(', '));
    case 'keep': return addCard(r.items[index].phrase,r.items[index].cue);
    case 'add': return addCard($('phrase').value.trim(),$('cue').value.trim());
    case 'recall': return tutor(c.cue,'Recupera la expresión de memoria. Al terminar podrás comprobarla.',{target:c.phrase,hint:c.phrase});
    case 'edit': {
      const phrase=prompt('Expresión',c.phrase)?.trim();
      const cue=phrase && prompt('Situación',c.cue)?.trim();
      if (cue) Object.assign(c,{phrase,cue});
      break;
    }
    case 'remove': if (confirm('¿Eliminar esta expresión?')) db.cards.splice(id,1);break;
    case 'settings':
      if ($('model')) db.model=$('model').value;
      db.notes=$('notes').value.trim();db.audio=$('auto').checked;db.preview=$('preview').checked;
      save();return go('home');
    case 'export': {
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([JSON.stringify(db,null,2)],{type:'application/json'}));
      link.download='refire.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);return;
    }
    case 'clear':
      if (confirm('¿Borrar todo el historial, preferencias y expresiones del profesor en este navegador?')) {
        localStorage.removeItem(storeKey);location.reload();
      }
      return;
  }
  save();render();
}
async function run(fn,message='Preparando…') {
  if (busy) return;
  busy=true;
  $('panel').disabled=true;
  notice();
  const delay=setTimeout(()=>notice(message),450);
  try {
    await fn();
    if ($('status').textContent===message) notice();
  } catch (e) {
    notice(e.name==='NotAllowedError'?'Permite el micrófono o escribe tu respuesta.':e.message);
  } finally {
    clearTimeout(delay);
    busy=false;
    $('panel').disabled=false;
  }
}
$('view').onclick = e=>{
  const b=e.target.closest('button');
  if (!b) return;
  silence();
  run(()=>act(b.dataset.action,b.dataset.id),'Un momento, Sam está preparando la respuesta…');
};
$('view').addEventListener('toggle', e=>{
  if (e.target.open && route()==='chat' && db.current && db.current.lastAid!==db.current.lines.length) {
    db.current.lastAid=db.current.lines.length;
    db.current.aids++;
    save();
  }
},true);
window.onhashchange=()=>{
  endRecording(true);
  if (route()!=='chat') silence();
  if (!busy) notice();
  render();
  window.scrollTo(0,0);
};
window.onpagehide=()=>{
  endRecording(true);
  silence();
  for (const source of subscriptions) source.close();
  subscriptions.clear();
};
window.onpageshow=e=>{if (e.persisted) location.reload();};
Promise.all([fetch('scenes.json').then(r=>r.json()),request('models',{})]).then(([data,models])=>{
    connection=models;
    if (!Object.hasOwn(models.models,db.model)) db.model=models.default;
    catalog=data;
    render();
    for (const job of db.pending) {
      if (!job.error) job.accepted ? watch(job) : void submitReview(job);
    }
  })
  .catch(()=>notice('No se pudieron cargar las escenas. Recarga la página.'));
