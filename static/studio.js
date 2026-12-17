'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const button = (label, action, id = '', primary = false) =>
  `<button data-action="${esc(action)}" data-id="${esc(id)}" class="${primary ? 'primary' : ''}">${label}</button>`;
const tag = text => `<span class="tag">${esc(text)}</span>`;
const storeKey = 'refire.studio.1';
const markerKey = 'refire.studio.migration.1';
let db = {notes:'', memories:[], history:[], cards:[], audio:true, preview:false, current:null, pending:[], evidence:[], recurring:null, progress:null, planner:null, oralReference:null, tutor:null};
let versions = {sessions:{}, reviews:{}, jobs:{}, cards:{}, preferences:0};
let serverState = null;
let connection;
let migration = null;
let corruptWarning = '';
let bootFailure = '';
let conflict = null;
let pendingRetry = null;
let booted = false;
let saveChain = Promise.resolve();
const day = 86400000;
const due = () => db.cards.filter(c => c.due <= Date.now()).sort((a,b) => a.due-b.due);
const when = t => new Date(t).toLocaleDateString('es-ES',{day:'numeric',month:'short',year:'numeric'});
let catalog = [], filter = '', busy = false, recorder, timer, player, playback = 0;
let voiceData = null;
let voiceLoading = false;
let voiceFailed = '';
let voiceTrace = null;
let voiceTraceMeta = null;
let lastVoiceLatency = null;
let draftTimer = null;
let editingEvidence = null;
let turnTarget = null;
let progressLoadedKey = null;
let progressLoading = null;
let progressFailedKey = null;
let nextLoadedKey = null;
let nextLoading = null;
let nextFailedKey = null;
let proposalIndex = 0;
let tutorLoadedKey = null;
let tutorLoading = null;
let tutorFailedKey = null;
let dueRefreshTimer = null;
let recall = {cardId:'', from:'', doc:null, draft:'', loading:null, loaded:null,
  failed:null, error:'', recorder:null, timer:null};
let oralInvitationDeferred = false;
let practiceState = {activity:'', task:'', doc:null, draft:'', loading:null, loaded:null,
  failed:null, error:'', recorder:null, timer:null, prepTimer:null, prepUntil:0,
  prepKey:'', prepRemaining:0, correcting:'', correctionDraft:'', showHelp:false};
const watched = new Set();
const route = () => location.hash.slice(1).split('?')[0] || 'home';
const hashParams = () => new URLSearchParams(location.hash.split('?')[1] || '');
function notice(text = '') {
  $('status').hidden = !text;
  $('status').textContent = text;
}
function digestText(text) {
  let a = 0x811c9dc5, b = 0x9e3779b9;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    a = Math.imul(a ^ code, 16777619);
    b = Math.imul(b + code + (b << 6) + (b >>> 2), 2246822519);
  }
  return (a >>> 0).toString(16).padStart(8, '0') + (b >>> 0).toString(16).padStart(8, '0');
}
function readLegacy() {
  let raw;
  try { raw = localStorage.getItem(storeKey); } catch { return null; }
  if (raw === null || raw === '') return null;
  const digest = digestText(raw);
  try {
    const data = JSON.parse(raw);
    if (data === null) return null;
    if (typeof data !== 'object' || Array.isArray(data)) throw Error('La copia local no es un objeto JSON.');
    return {raw, data, digest};
  } catch (error) {
    return {raw, digest, error: error.message || String(error)};
  }
}
function readMarker() {
  try {
    const raw = localStorage.getItem(markerKey);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}
function writeMarker(value) {
  try { localStorage.setItem(markerKey, JSON.stringify(value)); } catch { /* sin cuota */ }
}
function inventory(data) {
  const ok = data && typeof data === 'object' && !Array.isArray(data);
  const notes = ok && typeof data.notes === 'string' ? data.notes : '';
  const arr = value => ok && Array.isArray(value) ? value.length : 0;
  return {
    current: ok && data.current ? 1 : 0,
    history: arr(data?.history),
    pending: arr(data?.pending),
    cards: arr(data?.cards),
    notes: notes.length ? `${notes.length} caracteres` : 'vacías',
    audio: ok && typeof data.audio === 'boolean' ? data.audio : true,
    preview: ok && typeof data.preview === 'boolean' ? data.preview : false,
    model: ok && typeof data.model === 'string' ? data.model : ''
  };
}
function isEmptyState(state) {
  if (!state) return true;
  return !state.current && !(state.history?.length) && !(state.pending?.length)
    && !(state.cards?.length) && !Object.keys(state.preferences || {}).length;
}
async function fetchJson(url, options = {}) {
  let response;
  try {
    const requestOptions = {...options, headers:{'X-Refire':'studio', ...(options.headers || {})}};
    if (globalThis.AbortSignal?.timeout) requestOptions.signal = AbortSignal.timeout(30000);
    response = await fetch(url, requestOptions);
  } catch (cause) {
    const error = Error('No se pudo conectar con el servidor. Tu copia local se conserva.');
    error.network = true;
    error.cause = cause;
    throw error;
  }
  let payload = null;
  try { payload = await response.json(); } catch { /* cuerpo vacío o inválido */ }
  if (!response.ok) {
    const error = Error(payload?.detail || `No se pudo completar la petición (${response.status}).`);
    error.code = payload?.error;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  if (payload && payload.ok === false) {
    const error = Error(payload.detail || 'La petición no se completó.');
    error.code = payload.error;
    error.payload = payload;
    throw error;
  }
  return payload;
}
async function getServerState() {
  return fetchJson('/api/studio/state');
}
function enqueue(task) {
  const run = saveChain.then(task, task);
  saveChain = run.catch(() => {});
  return run;
}
function cancelDraftSave() {
  if (draftTimer) clearTimeout(draftTimer);
  draftTimer = null;
}
function sessionTurnsState(s) {
  const lines = s.lines || [];
  const base = s.createdAt || Date.now();
  return lines.map((content, index) => {
    const metric = s.metrics?.[index] || {};
    const meta = s.turnMeta?.[index] || {};
    const model = metric.model ?? meta.model ?? null;
    const ms = metric.ms ?? meta.ms ?? null;
    const created = Number.isFinite(meta.created_at) ? meta.created_at : base;
    const row = {author:index % 2 ? 'user' : 'assistant', content, model, ms, created_at:created};
    // La medición solo viaja en turnos grabados del alumno (índices impares).
    if (index % 2 && meta.speech && typeof meta.speech === 'object' && !Array.isArray(meta.speech)) {
      row.speech = meta.speech;
    }
    if (index % 2 === 0 && Array.isArray(meta.references) && meta.references.length) {
      row.references = meta.references;
    }
    if (index % 2 === 0 && meta.uncertainty && typeof meta.uncertainty === 'object') {
      row.uncertainty = meta.uncertainty;
    }
    return row;
  });
}
function toSessionState(s, status = 'open', extra = {}) {
  const out = {
    id: s.session || s.id, title: s.title || '', kind: s.kind || '', goal: s.goal || '',
    role: s.role || '', tutor: !!s.tutor, target: s.target || '', hint: s.hint || '',
    draft: s.draft || '', aids: Number.isFinite(s.aids) ? s.aids : 0, status,
    created_at: s.createdAt || Date.now(), updated_at: s.updatedAt || Date.now(),
    turns: sessionTurnsState(s)
  };
  if (s.clues && Object.keys(s.clues).length) out.clues = {...s.clues};
  return {...out, ...extra};
}
function toJobState(job, overrides = {}) {
  const now = Date.now();
  const state = overrides.state || job.state || (job.error ? 'failed' : 'queued');
  const errorDetail = overrides.error_detail !== undefined ? overrides.error_detail
    : (job.error ?? null);
  const errorCode = overrides.error_code !== undefined ? overrides.error_code
    : (errorDetail ? (job.error_code || 'review_failed') : null);
  const out = {
    id: job.id, review_id: job.reviewId || job.id, session_id: job.session,
    attempt: job.attempt || 1, kind: 'review', state, model: job.model || null,
    error_code: errorCode, error_detail: errorDetail,
    created_at: job.jobCreatedAt || job.createdAt || job.time || now, updated_at: now
  };
  const started = overrides.started_at !== undefined ? overrides.started_at : job.started_at;
  const finished = overrides.finished_at !== undefined ? overrides.finished_at : job.finished_at;
  if (started != null) out.started_at = started;
  if (finished != null) out.finished_at = finished;
  return out;
}
function toReviewState(job, status, extra = {}) {
  const now = Date.now();
  const errorDetail = extra.error_detail !== undefined ? extra.error_detail : (job.error ?? null);
  const errorCode = extra.error_code !== undefined ? extra.error_code
    : (errorDetail ? (job.error_code || 'review_failed') : null);
  const review = {
    id: job.reviewId || job.id, session_id: job.session, status,
    goal: job.goal || '', kind: job.kind || '', title: job.title || '',
    model: extra.model ?? job.model ?? null, turns_count: job.turns || 0,
    aids: job.aids || 0, strength: extra.strength ?? job.strength ?? '',
    focus: extra.focus ?? job.focus ?? '', next: extra.next ?? job.next ?? '',
    items: extra.items ?? job.items ?? [],
    error_code: status === 'failed' ? errorCode : null,
    error_detail: status === 'failed' ? errorDetail : null,
    created_at: job.createdAt || job.time || now, updated_at: now,
    job: toJobState(job, extra.job || {})
  };
  return review;
}
function toCardState(card) {
  const out = {
    id: card.id, phrase: card.phrase, cue: card.cue || '', level: card.level || 0,
    uses: card.uses || 0, due: card.due, created_at: card.createdAt || card.due || Date.now(),
    updated_at: Date.now()
  };
  if (Array.isArray(card.alternatives) && card.alternatives.length) out.alternatives = [...card.alternatives];
  return out;
}
function toPreferencesState() {
  return {notes: db.notes || '', memories: Array.isArray(db.memories) ? db.memories : [],
    audio: !!db.audio, preview: !!db.preview, model: db.model || ''};
}
function expectedFor(state) {
  const expected = {sessions:{}, reviews:{}, jobs:{}, cards:{}};
  const session = id => {
    if (id != null) expected.sessions[id] = versions.sessions?.[id] ?? 0;
  };
  if (state.current) session(state.current.id);
  for (const row of state.sessions || []) session(row.id);
  for (const review of [...(state.history || []), ...(state.pending || [])]) {
    if (review.id != null) expected.reviews[review.id] = versions.reviews?.[review.id] ?? 0;
    if (review.job?.id != null) expected.jobs[review.job.id] = versions.jobs?.[review.job.id] ?? 0;
  }
  for (const job of state.jobs || []) {
    if (job.id != null) expected.jobs[job.id] = versions.jobs?.[job.id] ?? 0;
  }
  for (const card of state.cards || []) {
    if (card.id != null) expected.cards[card.id] = versions.cards?.[card.id] ?? 0;
  }
  if (Object.hasOwn(state, 'preferences')) expected.preferences = versions.preferences ?? 0;
  return expected;
}
function updateLocalVersions() {
  if (db.current) db.current.version = versions.sessions?.[db.current.id] ?? db.current.version;
  for (const review of db.history) review.version = versions.reviews?.[review.reviewId || review.id] ?? review.version;
  for (const job of db.pending) {
    job.version = versions.reviews?.[job.reviewId] ?? job.version;
    job.jobVersion = versions.jobs?.[job.id] ?? job.jobVersion;
  }
  for (const card of db.cards) card.version = versions.cards?.[card.id] ?? card.version;
}
function ensureModel() {
  if (!connection) return;
  if (!Object.hasOwn(connection.models || {}, db.model)) db.model = connection.default;
}
function applyServer(payload) {
  serverState = payload.state || {};
  versions = payload.versions || {sessions:{}, reviews:{}, jobs:{}, cards:{}, preferences:0};
  const state = serverState;
  const prefs = state.preferences || {};
  const previousModel = db.model;
  db = {
    notes: typeof prefs.notes === 'string' ? prefs.notes : '',
    memories: Array.isArray(prefs.memories) ? prefs.memories : [],
    audio: typeof prefs.audio === 'boolean' ? prefs.audio : true,
    preview: typeof prefs.preview === 'boolean' ? prefs.preview : false,
    model: typeof prefs.model === 'string' && prefs.model ? prefs.model : (previousModel || ''),
    current: state.current ? sessionToLocal(state.current) : null,
    history: (state.history || []).map(reviewToLocal),
    pending: (state.pending || []).map(pendingToLocal),
    cards: (state.cards || []).map(cardToLocal),
    evidence: Array.isArray(state.evidence) ? state.evidence : [],
    recurring: payload.recurring && typeof payload.recurring === 'object' ? payload.recurring : null,
    progress: payload.progress && typeof payload.progress === 'object' ? payload.progress
      : (payload.evolution && typeof payload.evolution === 'object' ? payload.evolution : null),
    planner: payload.planner && typeof payload.planner === 'object' ? payload.planner
      : (payload.next && typeof payload.next === 'object' ? payload.next : null),
    oralReference: payload.oral_reference && typeof payload.oral_reference === 'object'
      ? payload.oral_reference : null,
    tutor: payload.tutor && typeof payload.tutor === 'object' ? payload.tutor : null,
    unread: false
  };
  progressLoadedKey = null;
  progressFailedKey = null;
  nextLoadedKey = null;
  nextFailedKey = null;
  proposalIndex = 0;
  tutorLoadedKey = db.tutor && db.tutor.session_id ? db.tutor.session_id : null;
  tutorFailedKey = null;
  oralInvitationDeferred = false;
  ensureModel();
}
function sessionToLocal(session) {
  const lines = [], metrics = {}, turnMeta = [];
  for (const [index, turn] of (session.turns || []).entries()) {
    lines.push(turn.content);
    if (turn.model != null || turn.ms != null) metrics[index] = {model:turn.model ?? null, ms:turn.ms ?? null};
    const meta = {created_at:turn.created_at, model:turn.model ?? null, ms:turn.ms ?? null};
    if (turn.speech && typeof turn.speech === 'object' && !Array.isArray(turn.speech)) meta.speech = turn.speech;
    if (Array.isArray(turn.references) && turn.references.length) meta.references = turn.references;
    if (turn.uncertainty && typeof turn.uncertainty === 'object') meta.uncertainty = turn.uncertainty;
    turnMeta.push(meta);
  }
  return {
    id: session.id, session: session.id, title: session.title || '', kind: session.kind || '',
    goal: session.goal || '', role: session.role || '', tutor: !!session.tutor,
    target: session.target || '', hint: session.hint || '', draft: session.draft || '',
    aids: session.aids || 0, clues: session.clues && typeof session.clues === 'object' ? {...session.clues} : {},
    lines, metrics, turnMeta, createdAt: session.created_at,
    updatedAt: session.updated_at, version: session.version
  };
}
function reviewToLocal(review) {
  return {
    id: review.id, reviewId: review.id, session: review.session_id,
    time: review.updated_at ?? review.created_at, createdAt: review.created_at,
    updatedAt: review.updated_at, version: review.version, turns: review.turns_count || 0,
    aids: review.aids || 0, title: review.title || '', model: review.model ?? null,
    strength: review.strength || '', focus: review.focus || '', next: review.next || '',
    items: Array.isArray(review.items) ? review.items : [],
    observations: Array.isArray(review.observations) ? review.observations : [],
    dialogue: Array.isArray(review.dialogue) ? review.dialogue : [],
    kind: review.kind || '', goal: review.goal || '', error: review.error_detail || null,
    error_code: review.error_code || null, job: review.job || null,
    links: review.links || review.transfer_links || null,
    transfer_links: review.transfer_links || review.links || null,
    attempts: Array.isArray(review.attempts) ? review.attempts : [],
    second_attempt: review.second_attempt || null,
    second_attempts: Array.isArray(review.second_attempts) ? review.second_attempts : [],
    transfer: review.transfer || null,
    transfers: Array.isArray(review.transfers) ? review.transfers : [],
    comparison: review.comparison || null,
    original_reference: review.original_reference || null,
    original_review_id: review.original_review_id || null,
    original_session_id: review.original_session_id || null,
    origin_attempt_id: review.origin_attempt_id || null,
    origin_kind: review.origin_kind || null
  };
}
function pendingToLocal(review) {
  const job = review.job || {};
  return {
    id: job.id || review.id, reviewId: review.id, session: review.session_id,
    model: job.model ?? review.model ?? null, goal: review.goal || '',
    dialogue: Array.isArray(review.dialogue) ? review.dialogue : [],
    kind: review.kind || '', time: review.updated_at ?? review.created_at,
    createdAt: review.created_at, updatedAt: review.updated_at,
    turns: review.turns_count || 0, aids: review.aids || 0, title: review.title || '',
    error: review.error_detail || (review.status === 'failed' ? (review.error_code || 'La revisión falló.') : null),
    error_code: review.error_code || null,
    state: job.state || (review.status === 'failed' ? 'failed' : 'queued'),
    attempt: job.attempt || 1, jobCreatedAt: job.created_at || review.created_at,
    started_at: job.started_at ?? null, finished_at: job.finished_at ?? null,
    version: review.version, jobVersion: job.version, accepted:false
  };
}
function cardToLocal(card) {
  return {
    id: card.id, phrase: card.phrase || '', cue: card.cue || '', level: card.level || 0,
    uses: card.uses || 0, due: card.due, createdAt: card.created_at,
    updatedAt: card.updated_at, version: card.version,
    alternatives: Array.isArray(card.alternatives) ? [...card.alternatives] : [],
    evidence: Array.isArray(card.evidence) ? card.evidence : [],
    summary: card.summary || card.evidence_summary || null
  };
}

async function sendState(state, opts = {}) {
  const attempt = async () => {
    let response;
    try {
      const options = {
        method:'POST', headers:{'X-Refire':'studio','Content-Type':'application/json'},
        body:JSON.stringify({state, expected_versions: expectedFor(state)})
      };
      if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(30000);
      response = await fetch('/api/studio/state', options);
    } catch (cause) {
      const error = Error('No se pudo conectar con el servidor. Conservamos tu copia local y el borrador.');
      error.network = true;
      error.cause = cause;
      throw error;
    }
    let payload = null;
    try { payload = await response.json(); } catch { /* sin JSON */ }
    if (!response.ok) {
      const error = Error(payload?.detail || `No se pudo guardar (${response.status}).`);
      error.code = payload?.error;
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    if (!payload || payload.ok !== true) {
      const error = Error('Respuesta inesperada al guardar en el servidor.');
      error.status = response.status;
      throw error;
    }
    versions = payload.versions || versions;
    serverState = payload.state || serverState;
    return payload;
  };
  try {
    const result = await enqueue(attempt);
    conflict = null;
    pendingRetry = null;
    if (opts.onSuccess) opts.onSuccess(result);
    updateLocalVersions();
    renderRecovery();
    return result;
  } catch (error) {
    if (error.network) {
      pendingRetry = {state, opts, message:error.message};
      renderRecovery();
    } else if (error.code === 'version_conflict') {
      conflict = {message:error.message, state, opts, sessionId:db.current?.id, draft:db.current?.draft || ''};
      renderRecovery();
    }
    throw error;
  }
}
async function deleteEntity(entity, id, expected, opts = {}) {
  const attempt = async () => {
    let response;
    try {
      const options = {
        method:'POST', headers:{'X-Refire':'studio','Content-Type':'application/json'},
        body:JSON.stringify({entity, id, expected_version:expected})
      };
      if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(30000);
      response = await fetch('/api/studio/delete', options);
    } catch (cause) {
      const error = Error('No se pudo conectar con el servidor. Conservamos tu copia local.');
      error.network = true;
      error.cause = cause;
      throw error;
    }
    let payload = null;
    try { payload = await response.json(); } catch { /* sin JSON */ }
    if (!response.ok) {
      const error = Error(payload?.detail || `No se pudo borrar (${response.status}).`);
      error.code = payload?.error;
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  };
  try {
    const result = await enqueue(attempt);
    conflict = null;
    pendingRetry = null;
    if (opts.onSuccess) opts.onSuccess(result);
    renderRecovery();
    return result;
  } catch (error) {
    if (error.network) {
      pendingRetry = {task:attempt, opts, message:error.message};
      renderRecovery();
    } else if (error.code === 'version_conflict') {
      conflict = {message:error.message, state:null, opts:null, sessionId:db.current?.id,
        draft:db.current?.draft || ''};
      renderRecovery();
    }
    throw error;
  }
}
async function retryFailedSave() {
  const failed = pendingRetry;
  if (!failed) return;
  pendingRetry = null;
  renderRecovery();
  try {
    if (failed.state) {
      await sendState(failed.state, failed.opts || {});
    } else if (failed.task) {
      const result = await enqueue(failed.task);
      conflict = null;
      renderRecovery();
      if (failed.opts?.onSuccess) failed.opts.onSuccess(result);
    }
    render();
  } catch (error) {
    throw error;
  }
}
async function resolveConflictWithMine() {
  const pending = conflict;
  if (!pending) return;
  const fresh = await getServerState();
  versions = fresh.versions || versions;
  serverState = fresh.state || serverState;
  conflict = null;
  renderRecovery();
  if (pending.state) {
    if (pending.state.current && db.current
        && pending.state.current.id === (db.current.session || db.current.id)) {
      pending.state.current = toSessionState(db.current, pending.state.current.status || 'open');
    }
    await sendState(pending.state, pending.opts || {});
  } else {
    const freshAfter = await getServerState();
    applyServer(freshAfter);
    render();
  }
  notice('Guardado con tu versión.');
}
async function resolveConflictWithServer() {
  const pending = conflict;
  conflict = null;
  pendingRetry = null;
  renderRecovery();
  const fresh = await getServerState();
  const draft = pending?.draft || '';
  const sessionId = pending?.sessionId;
  applyServer(fresh);
  if (draft && sessionId && db.current && db.current.id === sessionId) {
    db.current.draft = draft;
  }
  render();
  notice('Datos recargados del servidor.');
}
function renderRecovery() {
  const el = $('recovery');
  if (!el) return;
  if (conflict) {
    el.hidden = false;
    el.innerHTML = `<div class="card" role="alert"><b>Conflicto de guardado.</b> ${esc(conflict.message)}
      <p>Otra pestaña guardó cambios mientras editabas. Elige cómo continuar; tu borrador no se borra mientras decides.</p>
      ${conflict.draft ? `<label for="conflict-draft">Tu borrador se conserva</label><textarea id="conflict-draft" rows="2" readonly>${esc(conflict.draft)}</textarea>` : ''}
      <div class="actions">${button('Reintentar con mi versión','conflict-retry','',true)}
      ${button('Cargar la versión del servidor','conflict-server')}
      ${button('Exportar mis datos','export-server')}</div></div>`;
    return;
  }
  if (pendingRetry) {
    el.hidden = false;
    el.innerHTML = `<div class="card" role="alert"><b>No se pudo guardar.</b> ${esc(pendingRetry.message || 'Sin conexión con el servidor. Conservamos tu copia local y el borrador.')}
      <div class="actions">${button('Reintentar guardado','retry-save','',true)}
      ${button('Exportar mis datos','export-server')}</div></div>`;
    return;
  }
  if (corruptWarning && booted && !(migration && !migration.dismissed)) {
    el.hidden = false;
    el.innerHTML = `<div class="card" role="alert"><b>Copia local dañada.</b> No se ha importado ni borrado: ${esc(corruptWarning)}
      <div class="actions">${button('Exportar copia dañada','export-legacy')}</div></div>`;
    return;
  }
  el.hidden = true;
  el.innerHTML = '';
}
function migrationView() {
  if (migration.corrupt) {
    return `<div class="narrow"><h1>No se pudo leer la copia local</h1>
      <div class="card"><p>La copia guardada en <code>${esc(storeKey)}</code> no es JSON válido. No se ha importado ni borrado.</p>
      <p class="sub">${esc(migration.legacy.error || 'JSON dañado')}</p>
      <div class="actions">${button('Exportar copia dañada','export-legacy','',true)}
      ${button('Reintentar','retry-boot')}${button('Continuar sin importarla','dismiss-migration')}</div></div></div>`;
  }
  const inv = migration.inventory;
  return `<div class="narrow"><h1>Importar el historial de este navegador</h1>
    <div class="card"><p>Esta copia de <code>${esc(storeKey)}</code> todavía no se ha importado.
    ${migration.serverEmpty ? '' : 'Ya hay datos guardados en el servidor: confirma antes de combinarlos.'}</p>
    <ul>
      <li>Conversación en curso: <b>${inv.current}</b></li>
      <li>Revisiones en el historial: <b>${inv.history}</b></li>
      <li>Revisiones pendientes: <b>${inv.pending}</b></li>
      <li>Expresiones guardadas: <b>${inv.cards}</b></li>
      <li>Notas: <b>${esc(inv.notes)}</b></li>
      <li>Leer respuestas en voz alta: <b>${inv.audio ? 'sí' : 'no'}</b></li>
      <li>Revisar la transcripción: <b>${inv.preview ? 'sí' : 'no'}</b></li>
      <li>Modelo: <b>${esc(inv.model || 'predeterminado')}</b></li>
    </ul>
    <p class="sub">La copia original se conserva en este navegador y no se reimportará en cada arranque.</p>
    <div class="actions">${button(migration.serverEmpty ? 'Importar historial' : 'Importar y combinar','import-legacy','',true)}
    ${button('Exportar copia local','export-legacy')}
    ${button('Continuar sin importar','dismiss-migration')}</div></div></div>`;
}
function verifyImported(payload, fresh, legacy, wasEmpty) {
  const imported = payload.imported;
  if (!imported || !imported.counts || !imported.ids) return false;
  const inv = inventory(legacy.data);
  const counts = imported.counts;
  if (counts.current !== inv.current || counts.history !== inv.history
      || counts.pending !== inv.pending || counts.cards !== inv.cards) return false;
  if ((imported.cards || []).length !== inv.cards) return false;
  const state = fresh.state || {};
  const history = state.history || [], pending = state.pending || [], cards = state.cards || [];
  const historyIds = new Set(history.map(row => row.id));
  const pendingIds = new Set(pending.map(row => row.id));
  const jobIds = new Set(pending.map(row => row.job?.id).filter(Boolean));
  const cardMap = new Map(cards.map(row => [row.id, row]));
  if (historyIds.size !== history.length || pendingIds.size !== pending.length
      || cardMap.size !== cards.length) return false;
  for (const id of imported.ids.history || []) if (!historyIds.has(id)) return false;
  for (const id of imported.ids.pending || []) if (!pendingIds.has(id)) return false;
  for (const id of imported.ids.jobs || []) if (!jobIds.has(id)) return false;
  for (const id of imported.ids.cards || []) if (!cardMap.has(id)) return false;
  if (imported.current && (!state.current || state.current.id !== imported.current)) return false;
  for (const card of imported.cards || []) {
    const stored = cardMap.get(card.id);
    if (!stored || stored.due !== card.due) return false;
  }
  if (wasEmpty) {
    if (history.length !== inv.history || pending.length !== inv.pending
        || cards.length !== inv.cards || (state.current ? 1 : 0) !== inv.current) return false;
  }
  const data = legacy.data || {};
  if (Array.isArray(data.history)) {
    for (const row of data.history) {
      if (row && typeof row.id === 'string' && row.id && !historyIds.has(row.id)) return false;
    }
  }
  if (Array.isArray(data.pending)) {
    for (const row of data.pending) {
      if (!row) continue;
      if (typeof row.review_id === 'string' && row.review_id && !pendingIds.has(row.review_id)) return false;
      if (typeof row.id === 'string' && row.id && !pendingIds.has(row.id) && !jobIds.has(row.id)) return false;
    }
  }
  if (Array.isArray(data.cards)) {
    for (const row of data.cards) {
      if (row && typeof row.id === 'string' && row.id && !cardMap.has(row.id)) return false;
    }
  }
  if (data.current && typeof data.current.session === 'string' && data.current.session) {
    if (!state.current || state.current.id !== data.current.session) return false;
  }
  return true;
}
async function importLegacy() {
  const gate = migration;
  if (!gate || gate.corrupt) throw Error('La copia local no se puede importar.');
  let confirmMerge = !gate.serverEmpty;
  if (confirmMerge && !confirm('Ya hay datos guardados en el estudio. ¿Quieres combinar la copia local con ellos?')) {
    throw Error('Importación cancelada.');
  }
  let payload = null;
  for (let attempt = 0; attempt < 2; attempt++) {
    let response;
    try {
      const options = {
        method:'POST', headers:{'X-Refire':'studio','Content-Type':'application/json'},
        body:JSON.stringify({legacy:gate.legacy.data, confirm:confirmMerge})
      };
      if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(30000);
      response = await fetch('/api/studio/import', options);
    } catch (cause) {
      throw Error('No se pudo conectar con el servidor. La copia local se conserva sin marcar como importada.');
    }
    try { payload = await response.json(); } catch { payload = null; }
    if (response.status === 409 && payload?.error === 'confirmation_required' && !confirmMerge) {
      if (!confirm('El servidor ya tiene datos. ¿Combinar la copia local con ellos?')) {
        throw Error('Importación cancelada.');
      }
      confirmMerge = true;
      continue;
    }
    if (!response.ok) {
      throw Error(payload?.detail || `No se pudo importar la copia local (${response.status}).`);
    }
    break;
  }
  if (!payload || payload.ok !== true) throw Error('No se pudo importar la copia local.');
  const wasEmpty = gate.serverEmpty && !confirmMerge;
  let fresh;
  try {
    fresh = await getServerState();
  } catch {
    throw Error('La importación se envió, pero no se pudo releer el servidor para verificarla. La copia local se conserva.');
  }
  if (!verifyImported(payload, fresh, gate.legacy, wasEmpty)) {
    throw Error('La importación no coincide con lo guardado en el servidor. La copia local se conserva y no se marca como verificada.');
  }
  applyServer(fresh);
  commitMigrationVerified(gate, payload, fresh);
  render();
  notice('Historial importado y verificado.');
  resumePending();
}
function commitMigrationVerified(gate, payload, fresh) {
  try {
    localStorage.setItem(markerKey, JSON.stringify({
      status:'verified', digest:gate.legacy.digest, at:Date.now(),
      counts:payload.imported.counts, ids:payload.imported.ids
    }));
  } catch { /* el marcador es best-effort; la copia original sigue intacta */ }
  migration = null;
  corruptWarning = '';
  conflict = null;
  pendingRetry = null;
  renderRecovery();
}
function downloadText(text, filename, type = 'application/json') {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], {type}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function exportLegacy() {
  const legacy = migration?.legacy || readLegacy();
  if (!legacy) throw Error('No hay copia local que exportar.');
  const name = legacy.error ? 'refire-studio-danado.json' : 'refire-studio-local.json';
  downloadText(legacy.raw, name, 'application/json');
}
async function exportServer() {
  if (db.current) {
    cancelDraftSave();
    db.current.updatedAt = Date.now();
    await sendState({current:toSessionState(db.current, 'open')}, {onSuccess:() => render()});
  }
  let response;
  try {
    const options = {headers:{'X-Refire':'studio'}};
    if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(30000);
    response = await fetch('/api/studio/export', options);
  } catch {
    throw Error('No se pudo conectar con el servidor para exportar.');
  }
  if (!response.ok) throw Error('No se pudo exportar desde el servidor.');
  const text = await response.text();
  downloadText(text, 'refire.json', 'application/json');
}
async function clearServer() {
  const options = {
    method:'POST', headers:{'X-Refire':'studio','Content-Type':'application/json'}, body:'{}'
  };
  if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(30000);
  const response = await fetch('/api/studio/clear', options);
  let payload = null;
  try { payload = await response.json(); } catch { /* sin JSON */ }
  if (!response.ok || payload?.ok !== true) {
    throw Error(payload?.detail || 'No se pudo borrar el estudio en el servidor.');
  }
  applyServer({state:payload.state, versions:payload.versions});
  ensureModel();
}

function request(action, data) {
  const raw = data instanceof Blob;
  if (['reply','scene','help'].includes(action)) data.model=db.model;
  const options = {
    method:'POST', headers:{'X-Refire':'studio','Content-Type':raw ? data.type : 'application/json'},
    body:raw ? data : JSON.stringify(data)
  };
  if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(250000);
  return fetch('/api/coach/' + action, options).then(async response => {
    const result = await response.json();
    if (!response.ok) throw Error(result.detail || 'No se pudo completar la petición.');
    return result;
  });
}
function silence() {
  playback++;
  player?.pause();
  window.speechSynthesis?.cancel();
}
const VOICE_STAGE_LABELS = {
  transcription: 'transcripción', generation: 'generación',
  synthesis: 'síntesis', playback_wait: 'espera de reproducción'
};
function voiceLib() { return globalThis.RefireVoiceLatency || null; }
function voiceNow() {
  return globalThis.performance && typeof performance.now === 'function'
    ? performance.now() : Date.now();
}
function formatVoiceMs(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  if (n >= 1000) return (n / 1000).toFixed(2) + ' s';
  return Math.round(n) + ' ms';
}
function beginVoiceTrace() {
  const lib = voiceLib();
  if (!lib) return null;
  voiceTrace = lib.createTrace(voiceNow);
  voiceTraceMeta = null;
  return voiceTrace;
}
function postVoiceDiagnostics(record) {
  fetchJson('/api/studio/diagnostics', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(record)
  }).then(result => {
    if (voiceData && result && result.summary) {
      voiceData = {...voiceData, latency: result.summary};
      if (route() === 'settings') render();
    }
  }).catch(() => { /* el diagnóstico nunca tumba la conversación */ });
}
function rememberVoiceLatency(trace, record) {
  if (voiceTrace === trace) voiceTrace = null;
  if (voiceTraceMeta && voiceTraceMeta.trace === trace) voiceTraceMeta = null;
  lastVoiceLatency = {sessionId: db.current ? db.current.id : null, record};
  renderVoiceLatencyStatus();
  postVoiceDiagnostics(record);
}
function finishVoiceTrace(trace, engine, modelMs) {
  if (!trace) return null;
  const record = trace.finish({engine: engine || 'piper', modelMs, source: 'real'});
  if (!record) return null;
  rememberVoiceLatency(trace, record);
  return record;
}
function finishVoiceTraceFailure(trace, failure, engine, modelMs) {
  if (!trace) return null;
  const record = trace.finishFailure(failure || 'error', {
    engine: engine || 'unknown', modelMs, source: 'real'
  });
  if (!record) return null;
  rememberVoiceLatency(trace, record);
  return record;
}
function voiceLatencySummaryText(record) {
  if (!record) return '';
  const stages = record.stages_ms || {};
  const bits = [];
  if (record.status === 'failed') {
    bits.push('último turno sin medición completa (' + (record.failure || 'error') + ')');
  } else {
    bits.push('Espera técnica ' + formatVoiceMs(record.technical_wait_ms));
    for (const key of ['transcription', 'generation', 'synthesis', 'playback_wait']) {
      if (Number.isFinite(Number(stages[key]))) {
        bits.push(VOICE_STAGE_LABELS[key] + ' ' + formatVoiceMs(stages[key]));
      }
    }
  }
  if (Number(record.manual_edit_ms) > 0) {
    bits.push('edición manual ' + formatVoiceMs(record.manual_edit_ms) + ' (excluida)');
  }
  const engines = {piper:'Piper', kokoro:'Kokoro', browser:'voz del navegador',
    browser_fallback:'voz del navegador', unknown:'voz sin identificar'};
  bits.push('voz ' + (engines[record.engine] || record.engine || 'sin identificar'));
  if (Number.isFinite(Number(record.model_ms))) {
    bits.push('modelo ' + formatVoiceMs(record.model_ms));
  }
  return bits.join(' · ');
}
function renderVoiceLatencyStatus() {
  const node = $('voice-latency-status');
  if (!node) return;
  if (!lastVoiceLatency || !db.current || lastVoiceLatency.sessionId !== db.current.id) {
    node.hidden = true;
    node.textContent = '';
    return;
  }
  node.textContent = voiceLatencySummaryText(lastVoiceLatency.record);
  node.hidden = !node.textContent;
}
async function speak(text, trace = null) {
  silence();
  const token = playback;
  const traceModelMs = trace && voiceTraceMeta && voiceTraceMeta.trace === trace
    ? voiceTraceMeta.modelMs : null;
  if (trace) trace.mark('tts_start');
  try {
    const {wav} = await request('voice',{text});
    if (token !== playback) {
      finishVoiceTraceFailure(trace, 'cancelled', 'piper', traceModelMs);
      return;
    }
    if (trace) trace.mark('tts_done');
    player = new Audio('data:audio/wav;base64,' + wav);
    let started = false;
    const markPlaying = () => {
      if (started) return;
      started = true;
      if (trace) trace.mark('play_start');
      finishVoiceTrace(trace, 'piper', traceModelMs);
    };
    if (player.addEventListener) player.addEventListener('playing', markPlaying, {once:true});
    await player.play();
    markPlaying();
  } catch {
    if (token !== playback) {
      finishVoiceTraceFailure(trace, 'cancelled', 'browser', traceModelMs);
      return;
    }
    const voice = window.speechSynthesis?.getVoices().find(v => v.localService && v.lang.startsWith('en'));
    if (!voice) {
      const failure = trace && trace.has('tts_done') ? 'playback_failed' : 'tts_unavailable';
      finishVoiceTraceFailure(trace, failure, 'unknown', traceModelMs);
      return notice('Audio no disponible. Pulsa Escuchar para reintentar o continúa por escrito.');
    }
    if (trace && !trace.has('tts_done')) trace.mark('tts_done');
    const msg = new SpeechSynthesisUtterance(text);
    msg.voice = voice;
    if (trace) {
      msg.onstart = () => {
        trace.mark('play_start');
        finishVoiceTrace(trace, 'browser', traceModelMs);
      };
      msg.onerror = () => finishVoiceTraceFailure(trace, 'playback_failed', 'browser', traceModelMs);
    }
    speechSynthesis.speak(msg);
  }
}
function go(name) {
  if (route() === name) render();
  else location.hash = name;
}
function planParams() {
  const params = hashParams();
  return {
    minutes: params.get('minutes') ?? params.get('time') ?? '',
    audio: params.get('audio') ?? ''
  };
}
function planKey() {
  const params = planParams();
  if (!params.minutes && !params.audio) return '';
  return [params.minutes, params.audio].join('|');
}
function planQueryString() {
  const params = planParams();
  const query = new URLSearchParams();
  if (params.minutes !== '') query.set('minutes', params.minutes);
  if (params.audio !== '') query.set('audio', params.audio);
  return query.toString();
}
function planHash(overrides = {}) {
  const params = {...planParams(), ...overrides};
  const query = new URLSearchParams();
  if (params.minutes !== null && params.minutes !== undefined && params.minutes !== '') query.set('minutes', String(params.minutes));
  if (params.audio !== null && params.audio !== undefined && params.audio !== '') query.set('audio', String(params.audio));
  const text = query.toString();
  return '#home' + (text ? '?' + text : '');
}
// Solo se ofrecen las actividades que el estudio ya sabe iniciar. Si el
// planificador devuelve un tipo futuro, se oculta hasta que tenga flujo real.
const implementedKinds = new Set(['resume', 'review', 'pattern', 'drill', 'shadow', 'scene', 'free',
  'reformulate', 'explain', 'quick']);
function isImplementedAction(action) {
  return !!(action && typeof action === 'object' && implementedKinds.has(action.kind));
}
function plannerReady() {
  const doc = db.planner;
  return !!(doc && typeof doc === 'object' && doc.ok !== false);
}
function invalidatePlanner() {
  nextLoadedKey = null;
  nextFailedKey = null;
  proposalIndex = 0;
}
function plannerActionById(id) {
  const doc = db.planner;
  if (!doc) return null;
  const pool = [doc.action, ...(doc.alternatives || []), ...(doc.candidates || []), ...(doc.filtered || [])];
  return pool.find(action => action && action.id === id) || null;
}
function plannerPool() {
  const doc = db.planner;
  if (!doc || typeof doc !== 'object') return [];
  const raw = [doc.action, ...(Array.isArray(doc.alternatives) ? doc.alternatives : [])];
  const seen = new Set();
  const pool = [];
  for (const action of raw) {
    if (!isImplementedAction(action)) continue;
    // La sesión sin terminar se muestra aparte con Reanudar/Descartar como
    // prioridad visual; no se duplica como una propuesta más.
    if (action.kind === 'resume' && db.current) continue;
    const id = String(action.id ?? '');
    if (!id || seen.has(id)) continue;
    seen.add(id);
    pool.push(action);
  }
  return pool;
}
function activeProposal() {
  const pool = plannerPool();
  if (!pool.length) return null;
  if (!Number.isInteger(proposalIndex) || proposalIndex < 0 || proposalIndex >= pool.length) proposalIndex = 0;
  return pool[proposalIndex];
}
function plannerRefsHtml(refs) {
  if (!Array.isArray(refs) || !refs.length) return '<p class="sub">Sin evidencias confirmadas todavía.</p>';
  return '<ul class="planner-refs">' + refs.map(ref => {
    const quote = ref.quote || ref.phrase || '';
    const label = [ref.kind, ref.phrase && ref.phrase !== quote ? ref.phrase : ''].filter(Boolean).join(' · ');
    let link = '';
    const sid = ref.session_id;
    if (sid) {
      const query = new URLSearchParams();
      query.set('session', sid);
      if (ref.turn !== null && ref.turn !== undefined) query.set('turn', String(ref.turn));
      link = '<a class="turn-link" href="#progress?' + query.toString() + '">Ver evidencia</a>';
    } else if (ref.source === 'recovery' || ref.kind) {
      link = '<a class="turn-link" href="#library">Ver en Mi inglés</a>';
    }
    return '<li data-evidence="' + esc(ref.id || '') + '">' +
      (label ? '<small>' + esc(label) + '</small> ' : '') +
      (quote ? '<span class="context" lang="en">' + esc(quote) + '</span> ' : '') + link + '</li>';
  }).join('') + '</ul>';
}
function plannerCard() {
  const doc = db.planner;
  const pool = plannerPool();
  const action = activeProposal();
  if (!doc || !action) return '';
  const params = planParams();
  const times = Array.isArray(doc.time_options) && doc.time_options.length ? doc.time_options : [5, 10, 15, 20, 30];
  const timeLinks = ['<a class="button' + (params.minutes === '' ? ' primary' : '') + '" href="' + esc(planHash({minutes: ''})) + '">Sin límite</a>']
    .concat(times.map(n => '<a class="button' + (String(params.minutes) === String(n) ? ' primary' : '') +
      '" href="' + esc(planHash({minutes: String(n)})) + '">' + esc(String(n)) + ' min</a>'));
  const audioOff = params.audio === '0' || doc.audio_available === false;
  const audioLink = audioOff
    ? '<a class="button" href="' + esc(planHash({audio: ''})) + '">Con audio</a>'
    : '<a class="button" href="' + esc(planHash({audio: '0'})) + '">Práctica sin audio</a>';
  const alternatives = pool.filter(item => item.id !== action.id);
  const refs = Array.isArray(action.evidence_refs) ? action.evidence_refs
    : (Array.isArray(doc.evidence_refs) ? doc.evidence_refs : []);
  const actionButton = action.kind === 'free'
    ? '<a class="button primary" href="#practice">Elegir libremente</a>'
    : button(action.kind === 'resume' ? 'Reanudar' : action.kind === 'review' ? 'Empezar repaso'
      : action.kind === 'pattern' ? 'Practicar patrón'
      : action.kind === 'drill' ? 'Abrir drill' : action.kind === 'shadow' ? 'Abrir shadowing'
      : 'Empezar', 'next-start', action.id, true);
  const freeLink = '<a class="button" href="#practice">Práctica libre</a>';
  const otherButton = button('Otra propuesta', 'next-other');
  return '<section class="card planner-card' + (action.kind === 'resume' ? ' planner-resume' : '') +
    '" id="next-practice" data-kind="' + esc(action.kind) + '" data-mode="' + esc(action.mode || '') + '">' +
    '<div class="planner-head">' + tag('Tu siguiente práctica') +
    '<span class="badge">' + esc(action.priority_label || action.kind) + ' · ' + esc(String(action.estimated_minutes ?? 0)) + ' min</span></div>' +
    '<h2>' + esc(action.title || '') + '</h2>' +
    '<p><b>Objetivo:</b> ' + esc(action.objective || '') + '</p>' +
    '<p class="planner-reason"><b>Motivo:</b> ' + esc(action.reason || '') + '</p>' +
    (audioOff ? '<p class="planner-written observation-warning">Sin audio: la práctica está disponible por escrito.</p>' : '') +
    (doc.free_choice ? '<p class="sub planner-free">No hay una propuesta que encaje en el tiempo elegido; puedes elegir libremente.</p>' : '') +
    '<div class="actions planner-main">' + actionButton + otherButton + freeLink + '</div>' +
    '<div class="planner-time"><b>Tiempo disponible</b><div class="actions planner-times" role="group" aria-label="Tiempo disponible">' +
    timeLinks.join('') + audioLink + '</div></div>' +
    (refs.length ? '<div class="planner-evidence"><h3>Referencias de evidencia</h3>' + plannerRefsHtml(refs) + '</div>' : '') +
    (alternatives.length ? '<div class="planner-alternatives"><h3>Alternativas</h3><ul>' +
      alternatives.slice(0, 4).map(alt => '<li><div><b>' + esc(alt.title || '') + '</b> <small>' +
        esc(String(alt.estimated_minutes ?? 0)) + ' min · ' + esc(alt.reason || '') + '</small></div>' +
        button('Probar', 'next-start', alt.id) + '</li>').join('') + '</ul></div>' : '') +
    (Array.isArray(doc.activities) && doc.activities.length ? '<div class="planner-activities"><h3>Actividades guiadas</h3><ul>' +
      doc.activities.map(act => '<li><div><b>' + esc(act.title || '') + '</b> <small>' +
        esc(String(act.estimated_minutes ?? 0)) + ' min · ' + esc(act.objective || '') + '</small></div>' +
        button('Empezar', 'next-start', act.id) + '</li>').join('') + '</ul></div>' : '') +
    '</section>';
}
function plannerFallback() {
  const raw = db.planner;
  const failed = nextFailedKey !== null || !!(raw && typeof raw === 'object' && raw.ok === false);
  if (!failed && raw && typeof raw === 'object') {
    // El planificador respondió pero solo queda la sesión abierta (que se pinta
    // arriba) o una actividad aún no implementada: se mantiene la práctica libre.
    return '<section class="card planner-card" id="next-practice">' +
      '<div class="planner-head">' + tag('Tu siguiente práctica') + '</div>' +
      '<p class="sub">No hay otra actividad propuesta ahora; puedes practicar libremente.</p>' +
      '<div class="actions planner-main"><a class="button primary" href="#practice">Práctica libre</a></div></section>';
  }
  if (!failed) {
    return '<section class="card planner-card" id="next-practice" aria-busy="true">' +
      '<div class="planner-head">' + tag('Tu siguiente práctica') + '</div>' +
      '<p class="sub">Cargando tu siguiente práctica…</p>' +
      '<div class="actions planner-main"><a class="button" href="#practice">Práctica libre</a></div></section>';
  }
  const scenes = Array.isArray(catalog) ? catalog : [];
  return '<section class="card planner-failed" id="planner-fallback">' +
    '<div class="planner-head">' + tag('Tu siguiente práctica') +
    '<span class="badge">Propuesta no disponible</span></div>' +
    '<h2>No se pudo cargar la propuesta</h2>' +
    '<p class="sub">El planificador no respondió. El catálogo sigue disponible: elige una escena o practica libremente.</p>' +
    '<div class="actions planner-main"><a class="button primary" href="#practice">Práctica libre</a>' +
    button('Reintentar propuesta', 'next-reload') + '</div>' +
    (scenes.length ? '<div class="grid planner-catalog">' + scenes.slice(0, 3).map((scene, index) =>
      '<article class="card">' + tag(scene.kind || 'Práctica') +
      '<h3>' + esc(scene.title || '') + '</h3><p>' + esc(scene.goal || '') + '</p>' +
      '<div class="actions">' + button('Empezar', 'start', index) + '</div></article>').join('') + '</div>' : '') +
    '</section>';
}
function plannerWarning() {
  if (nextFailedKey === null || !activeProposal()) return '';
  return '<p class="sub planner-warning" role="status">No se pudo actualizar la propuesta. ' +
    'El catálogo sigue disponible en <a href="#practice">Practicar</a>.</p>';
}
function openSessionCard() {
  const s = db.current;
  if (!s) return '';
  const title = s.title || 'Actividad sin terminar';
  const goal = s.goal || 'Tienes una práctica abierta. Reanúdala para continuar o descártala para empezar otra.';
  const draft = s.draft ? '<p class="sub">Borrador guardado sin enviar.</p>' : '';
  return '<section class="card open-activity" id="open-activity" aria-label="Actividad sin terminar">' +
    '<div class="planner-head">' + tag('Actividad sin terminar') +
    '<span class="badge">En curso</span></div>' +
    '<h2>' + esc(title) + '</h2><p>' + esc(goal) + '</p>' + draft +
    '<div class="actions planner-main">' + button('Reanudar', 'resume', '', true) +
    button('Descartar', 'discard') + '</div></section>';
}
async function ensureNext() {
  if (route() !== 'home') return;
  const key = planKey();
  if (nextLoadedKey === key && plannerReady()) return;
  if (nextLoading === key) return;
  if (nextFailedKey === key) return;
  nextLoading = key;
  try {
    const query = planQueryString();
    const payload = await fetchJson('/api/studio/next' + (query ? '?' + query : ''));
    if (planKey() !== key) return;
    const doc = payload.planner || payload.next || payload;
    if (doc && typeof doc === 'object') {
      db.planner = doc;
      proposalIndex = 0;
    }
    nextLoadedKey = key;
    nextFailedKey = null;
  } catch (error) {
    nextFailedKey = key;
    if (!db.planner || !activeProposal()) notice(error.message || 'No se pudo cargar la siguiente práctica; el catálogo sigue disponible.');
  } finally {
    if (nextLoading === key) nextLoading = null;
    // También se repinta al fallar: el catálogo y la práctica libre siguen a mano.
    if (route() === 'home' && planKey() === key) render();
    if (classicReturnPending) scheduleClassicReturnFocus();
  }
}
function scheduleDueRefresh() {
  clearTimeout(dueRefreshTimer);
  dueRefreshTimer = null;
  if (route() !== 'home') return;
  const now = Date.now();
  const dueTimes = (db.cards || []).map(card => Number(card.due))
    .filter(due => Number.isFinite(due) && due > now).sort((a, b) => a - b);
  if (!dueTimes.length) return;
  const nextDue = dueTimes[0];
  const delay = Math.max(1000, Math.min(nextDue - now + 100, 60000));
  dueRefreshTimer = setTimeout(() => {
    dueRefreshTimer = null;
    if (route() !== 'home') return;
    const plannedNow = Number(db.planner?.now);
    if (nextDue <= Date.now() && (!Number.isFinite(plannedNow) || nextDue > plannedNow)) {
      invalidatePlanner();
      render();
    } else scheduleDueRefresh();
  }, delay);
}
function recallCardId() {
  const params = hashParams();
  return params.get('card') || params.get('id') || '';
}
function recallHash(cardId, from = '') {
  const query = new URLSearchParams();
  query.set('card', cardId);
  if (from) query.set('from', from);
  return '#recall?' + query.toString();
}
function openRecall(cardId, from = '') {
  if (!cardId) return;
  endRecallRecording(true);
  silence();
  recall = {cardId, from, doc:null, draft:'', loading:null, loaded:null,
    failed:null, error:'', recorder:null, timer:null};
  const hash = recallHash(cardId, from);
  if (location.hash === hash) render();
  else location.hash = hash;
  window.scrollTo(0, 0);
}
function applyRecallPayload(payload) {
  const doc = payload?.recall && typeof payload.recall === 'object' ? payload.recall : payload;
  if (!doc || typeof doc !== 'object') return;
  if (recall.cardId && doc.card_id && doc.card_id !== recall.cardId) return;
  recall.doc = doc;
  const updated = payload?.card || doc.card;
  if (updated && updated.id) {
    const stored = cardToLocal(updated);
    const index = db.cards.findIndex(card => card.id === stored.id);
    if (index >= 0) db.cards[index] = {...db.cards[index], ...stored};
    else db.cards.push(stored);
    versions.cards = versions.cards || {};
    if (updated.version != null) versions.cards[stored.id] = updated.version;
    if (serverState && Array.isArray(serverState.cards)) {
      const row = serverState.cards.findIndex(card => card.id === stored.id);
      if (row >= 0) serverState.cards[row] = {...serverState.cards[row], ...updated};
    }
    invalidatePlanner();
  }
}
async function ensureRecall() {
  if (route() !== 'recall') return;
  const cardId = recallCardId();
  if (!cardId) {
    recall.failed = '';
    recall.error = 'Falta la tarjeta que quieres recuperar.';
    return;
  }
  if (recall.doc && recall.doc.card_id === cardId && recall.loaded === cardId) return;
  if (recall.loading === cardId) return;
  if (recall.failed === cardId) return;
  recall.loading = cardId;
  recall.cardId = cardId;
  try {
    const payload = await fetchJson('/api/studio/recall?card_id=' + encodeURIComponent(cardId));
    if (route() !== 'recall' || recallCardId() !== cardId) return;
    recall.doc = null;
    applyRecallPayload(payload);
    recall.loaded = cardId;
    recall.failed = null;
  } catch (error) {
    recall.failed = cardId;
    recall.error = error.message || 'No se pudo abrir la tarjeta.';
  } finally {
    if (recall.loading === cardId) recall.loading = null;
    if (route() === 'recall' && recallCardId() === cardId) render();
  }
}
function recallBackHash() {
  const from = hashParams().get('from') || recall.from || '';
  if (from === 'home') return '#home';
  if (from === 'tutor') return '#chat';
  return '#library';
}
function recallBackLabel() {
  const back = recallBackHash();
  if (back === '#home') return 'Volver a Hoy';
  if (back === '#chat') return 'Volver a Sam';
  return 'Volver a Mi inglés';
}
function recallResultMessage(attempt, result) {
  const clue = Number(attempt.max_clue) || 0;
  if (result.ok) return 'Recuperación literal sin ayuda.';
  if (result.kind === 'assisted' && (attempt.solution_shown || clue >= 3)) {
    return 'Solución mostrada: cuenta como uso asistido, nunca como acierto espontáneo.';
  }
  if (result.kind === 'assisted') return 'Uso asistido: necesitaste una pista para recordarla.';
  if (result.communication) return 'Comunicaste la idea con otras palabras, pero falta recuperar la expresión literal.';
  return 'Todavía no recuperaste la expresión; queda programado un repaso.';
}
function recallView() {
  const cardId = recallCardId();
  const back = recallBackHash();
  const backLabel = recallBackLabel();
  const doc = recall.doc && recall.doc.card_id === cardId ? recall.doc : null;
  if (!doc) {
    if (recall.failed === cardId || (!cardId)) {
      return `<div class="narrow recall-view"><h1>No se pudo abrir la tarjeta</h1>
        <div class="card"><p>${esc(recall.error || 'La tarjeta indicada no está disponible.')}</p>
        <div class="actions"><a class="button primary" href="${esc(back)}">${esc(backLabel)}</a></div></div></div>`;
    }
    return `<div class="narrow recall-view" aria-busy="true"><h1>Recuperar de memoria</h1>
      <div class="card"><p class="sub">Cargando la situación…</p></div></div>`;
  }
  const attempt = doc.attempt && typeof doc.attempt === 'object' ? doc.attempt : {};
  const situation = `<section class="card recall-situation-card">
    <div class="planner-head">${tag('Recuperación de vocabulario')}<span class="badge">${esc(clueLabel(attempt.max_clue))}</span></div>
    <h1>Recuperar de memoria</h1>
    <p class="sub">Lee la situación y escribe o di la expresión en inglés sin mirar la solución.</p>
    <h2>Situación</h2>
    <p class="recall-situation">${esc(doc.situation)}</p>
    <div class="actions">${button('Escuchar situación','recall-listen')}</div>
  </section>`;
  if (attempt.status === 'answered') {
    const result = doc.result || {};
    const solution = doc.solution || {};
    const self = attempt.self_assessment && typeof attempt.self_assessment === 'object'
      ? attempt.self_assessment : {};
    const retrieval = self.retrieval;
    const assessmentText = retrieval === true ? 'Autoevaluación guardada: lo recordé.'
      : retrieval === false ? 'Autoevaluación guardada: necesito repasar.'
      : 'Sin autoevaluación todavía.';
    return `<div class="narrow recall-view" data-card="${esc(doc.card_id)}">
      ${situation}
      <section class="card recall-result" id="recall-result">
        <div class="planner-head">${tag('Resultado')}<span class="badge">${esc(evidenceKindLabel(result.kind || 'recognition'))}</span></div>
        <p class="recall-feedback" role="status">${esc(recallResultMessage(attempt, result))}</p>
        ${attempt.first_answer ? `<p><b>Primera respuesta:</b> <span lang="en">${esc(attempt.first_answer)}</span></p>` : ''}
        ${attempt.final_answer && attempt.final_answer !== attempt.first_answer
          ? `<p><b>Respuesta final:</b> <span lang="en">${esc(attempt.final_answer)}</span></p>` : ''}
        <h2>Solución completa</h2>
        <p lang="en"><strong>${esc(solution.phrase || '')}</strong></p>
        <p class="recall-example" lang="en">${esc(solution.example || '')}</p>
        <p class="sub">Pista máxima: ${esc(clueLabel(attempt.max_clue))} · Próximo repaso: ${esc(when(attempt.due_after))}</p>
        <div class="recall-assessment">
          <h3>Autoevaluación</h3>
          <p class="sub">¿Recordabas la expresión de memoria?</p>
          <div class="actions" role="group" aria-label="Autoevaluación">
            ${button('Sí, lo recordé','recall-assess','yes', retrieval === true)}
            ${button('Necesito repasar','recall-assess','no', retrieval === false)}
          </div>
          <p class="sub">${esc(assessmentText)}</p>
        </div>
        <div class="actions">
          <a class="button primary" href="${esc(back)}">${esc(backLabel)}</a>
          ${button('Practicar otra vez','recall-new')}
        </div>
      </section>
    </div>`;
  }
  const evaluation = doc.evaluation || {};
  const hint = doc.current_hint;
  const hintHtml = hint ? `<section class="card recall-hint" id="recall-hint">
    <div class="planner-head">${tag(hint.label || 'Pista')}<span class="badge">Nivel ${Number(hint.level) || 0}</span></div>
    <p class="recall-hint-text">${esc(hint.text || '')}</p>
    ${hint.kind === 'solution' && hint.example ? `<p class="recall-example" lang="en">${esc(hint.example)}</p>` : ''}
  </section>` : '';
  const feedback = doc.needs_retrieval ? `<div class="card recall-feedback-card" role="status">
    <p>${evaluation.communication
      ? 'Esa formulación comunica la idea con otras palabras, pero no es la expresión objetivo. Intenta recuperar la expresión literal de memoria.'
      : 'Todavía no recuperaste la expresión objetivo. Intenta de nuevo o pide una pista.'}</p>
    ${attempt.first_answer ? `<p><small>Primera respuesta guardada:</small> <span lang="en">${esc(attempt.first_answer)}</span></p>` : ''}
  </div>` : '';
  const hintsList = Array.isArray(doc.hints) ? doc.hints.map(item => item.label).join(' → ') : '';
  const nextHint = Number(attempt.max_clue || 0) < 3
    ? button('Pedir pista','recall-hint') : '';
  return `<div class="narrow recall-view" data-card="${esc(doc.card_id)}">
    ${situation}
    ${hintHtml}
    ${feedback}
    <section class="card recall-answer-card">
      <label for="recall-answer">Tu respuesta en inglés</label>
      <textarea id="recall-answer" maxlength="3900" aria-label="Tu respuesta en inglés"
        placeholder="Habla o escribe la expresión en inglés…">${esc(recall.draft)}</textarea>
      <div class="actions">
        ${button('● Grabar','recall-mic')}${button('Enviar respuesta','recall-submit','',true)}${nextHint}${button('No lo recuerdo','recall-finish')}${button('Abandonar','recall-abandon')}
      </div>
      <small>Si falla el micrófono puedes escribir tu respuesta. Pistas disponibles: ${esc(hintsList)}</small>
    </section>
  </div>`;
}
function endRecallRecording(cancel=false) {
  if (!recall.recorder) return;
  clearTimeout(recall.timer);
  if (cancel) recall.recorder.onstop = null;
  recall.recorder.stop();
  recall.recorder.stream.getTracks().forEach(t=>t.stop());
  recall.recorder = null;
}
async function recallMic() {
  if (recall.recorder) return endRecallRecording();
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    throw Error('Micrófono no disponible. Escribe tu respuesta en el cuadro de texto.');
  }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({audio:true}); }
  catch { throw Error('No se pudo usar el micrófono. Escribe tu respuesta en el cuadro de texto.'); }
  const cardId = recallCardId();
  if (route() !== 'recall' || recallCardId() !== cardId) {
    stream.getTracks().forEach(t=>t.stop());
    return;
  }
  try {
    const chunks = [];
    const recorder = new MediaRecorder(stream);
    recall.recorder = recorder;
    recorder.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
    recorder.onstop = () => run(async()=>{
      recall.recorder = null;
      render();
      const result = await request('listen', new Blob(chunks, {type:chunks[0]?.type || 'audio/webm'}));
      const text = result.text || '';
      if (!text.trim()) throw Error('No se distinguió ninguna palabra. Escribe tu respuesta.');
      recall.draft = [recall.draft, text].filter(Boolean).join(' ');
      render();
      if ($('recall-answer')) $('recall-answer').focus();
    }, 'Transcribiendo tu voz…');
    recorder.start();
    recall.timer = setTimeout(()=>endRecallRecording(), 90000);
    $('panel').querySelectorAll('button,textarea').forEach(el=>{
      if (el.dataset.action === 'recall-mic') {
        el.classList.add('recording');
        el.textContent = '■ Terminar grabación';
      } else el.disabled = true;
    });
  } catch (error) {
    stream.getTracks().forEach(t=>t.stop());
    recall.recorder = null;
    throw error;
  }
}
const PRACTICE_ACTIVITIES = [
  {kind:'reformulate', label:'Reformular',
   description:'Cambia el registro sin cambiar la intención: expresa lo mismo a un amigo y a dirección.',
   defaultTask:'disagree',
   tasks:[['disagree','Desacuerdo (amigo y dirección)'],['decline','Rechazo (compañero y cliente)'],['apologize','Disculpa (compañero y cliente)']]},
  {kind:'explain', label:'Explicar sin palabras',
   description:'Explica una idea sin usar los términos prohibidos; se comprueban palabras completas.',
   defaultTask:'mortgage',
   tasks:[['mortgage','Una hipoteca (sin house ni bank)'],['inflation','La inflación (sin money ni price)'],['remote-work','Trabajo remoto (sin internet ni office)']]},
  {kind:'quick', label:'Rápidas',
   description:'Preguntas independientes en modo breve, con preparación opcional y opción de saltar.',
   defaultTask:'everyday',
   tasks:[['everyday','Cotidiano'],['work','Trabajo'],['news','Noticias (resumir y opinar)']]}
];
function practiceKeyFromHash() {
  const params = hashParams();
  const activity = route() === 'practice' ? (params.get('activity') || '') : '';
  return activity ? activity + '|' + (params.get('task') || '') : '';
}
function practiceHash(activity, task = '') {
  const query = new URLSearchParams();
  query.set('activity', activity);
  if (task) query.set('task', task);
  return '#practice?' + query.toString();
}
function stopPracticeTimer() {
  if (practiceState.prepTimer) clearInterval(practiceState.prepTimer);
  practiceState.prepTimer = null;
  practiceState.prepKey = '';
  practiceState.prepUntil = 0;
  practiceState.prepRemaining = 0;
}
function endPracticeRecording(cancel = false) {
  clearTimeout(practiceState.timer);
  practiceState.timer = null;
  const recorder = practiceState.recorder;
  if (!recorder) return;
  practiceState.recorder = null;
  if (cancel) recorder.onstop = null;
  try { recorder.stop(); } catch { /* ya detenido */ }
  const stream = recorder.stream;
  if (stream && stream.getTracks) stream.getTracks().forEach(t => t.stop());
}
function startPracticeTimer() {
  if (practiceState.prepTimer) clearInterval(practiceState.prepTimer);
  practiceState.prepTimer = null;
  const doc = practiceState.doc;
  if (route() !== 'practice' || !doc || doc.activity !== 'quick'
      || doc.status !== 'open' || !doc.can_answer || !(doc.prep_seconds > 0)) return;
  const key = doc.id + ':' + doc.position + ':' + (Array.isArray(doc.attempts) ? doc.attempts.length : 0);
  const now = Date.now();
  if (practiceState.prepKey !== key || !practiceState.prepUntil || practiceState.prepUntil <= now) {
    practiceState.prepKey = key;
    practiceState.prepUntil = now + Number(doc.prep_seconds) * 1000;
  }
  const tick = () => {
    const left = Math.max(0, Math.ceil((practiceState.prepUntil - Date.now()) / 1000));
    practiceState.prepRemaining = left;
    const node = $('practice-timer');
    if (node) node.textContent = left > 0 ? left + ' s' : 'Puedes responder ya';
    if (left <= 0 && practiceState.prepTimer) {
      clearInterval(practiceState.prepTimer);
      practiceState.prepTimer = null;
    }
  };
  tick();
  practiceState.prepTimer = setInterval(tick, 250);
}
function practiceActivityCards() {
  return `<section class="practice-guided" aria-label="Actividades guiadas"><h2>Actividades guiadas</h2>
    <p class="sub">Tres recorridos breves con voz o texto: consigna oral, segundo intento y salida voluntaria.</p>
    <div class="grid practice-activities">${PRACTICE_ACTIVITIES.map(item =>
      `<article class="card practice-activity" data-activity="${esc(item.kind)}">${tag(item.label)}
      <h3>${esc(item.label)}</h3><p>${esc(item.description)}</p>
      <div class="actions"><a class="button primary" href="${esc(practiceHash(item.kind, item.defaultTask))}">Empezar ${esc(item.label)} →</a></div>
      <p class="sub practice-task-links">Consignas: ${item.tasks.map(([id,label]) =>
        `<a href="${esc(practiceHash(item.kind, id))}">${esc(label)}</a>`).join(' · ')}</p>
      </article>`).join('')}</div></section>`;
}
function practiceAttemptCard(doc, attempt, index) {
  const ev = attempt.evaluation || {};
  const skipped = !!attempt.skipped;
  let detail = '';
  if (doc.activity === 'reformulate') {
    detail = `<p><b>Significado:</b> ${ev.meaning_preserved ? 'se conserva la intención' : 'cambia el significado'} · <b>Tono:</b> ${esc(ev.register_label || ev.register || 'neutro')} → ${esc(ev.target_register_label || ev.target_register || '')}</p>
      <p><b>Cambio de tono:</b> ${ev.tone_changed ? 'sí' : 'no'} · <b>Cambio de significado:</b> ${ev.meaning_changed ? 'sí' : 'no'}</p>`;
  } else if (doc.activity === 'explain') {
    detail = `<p><b>Términos prohibidos:</b> ${(doc.forbidden || []).map(t => `<code>${esc(t)}</code>`).join(', ') || '—'}</p>` +
      ((ev.forbidden_used || []).length
        ? `<p class="practice-fail"><b>Usados como palabra completa:</b> ${esc(ev.forbidden_used.join(', '))}</p>`
        : '<p class="practice-pass"><b>Sin términos prohibidos.</b></p>') +
      ((ev.whole_word_ignored || []).length
        ? `<p class="sub">Palabras más largas admitidas: ${esc(ev.whole_word_ignored.join(', '))}</p>` : '');
  } else if (skipped) {
    detail = '<p class="practice-pass"><b>Saltada:</b> no suma error.</p>';
  } else {
    detail = `<p><b>Error:</b> ${ev.error ? 'sí' : 'no'} · <b>Palabras:</b> ${esc(String(ev.word_count ?? 0))}</p>`;
  }
  const original = attempt.corrected && attempt.original_text && attempt.original_text !== attempt.text
    ? `<p class="sub"><b>Transcripción original:</b> <span lang="en">${esc(attempt.original_text)}</span></p>` : '';
  const linked = attempt.previous_attempt_id
    ? `<small class="practice-linked">Vinculado al intento anterior (${esc(String(attempt.previous_attempt_id).slice(0,8))}…).</small>` : '';
  const correction = skipped ? '' : (
    practiceState.correcting === attempt.id
      ? `<div class="practice-correct-box"><label for="practice-correct-text">Corregir transcripción</label>
        <textarea id="practice-correct-text" maxlength="4000">${esc(practiceState.correctionDraft || attempt.text)}</textarea>
        <div class="actions">${button('Guardar corrección','practice-correct-save',attempt.id,true)}${button('Cancelar','practice-correct-cancel')}</div></div>`
      : `<div class="actions">${button('Corregir transcripción','practice-correct',attempt.id)}</div>`
  );
  return `<article class="card practice-attempt" data-attempt="${esc(attempt.id)}">
    <div class="planner-head">${tag('Intento ' + (attempt.attempt_number || index + 1))}
    <span class="badge ${ev.ok ? 'badge-accepted' : skipped ? '' : 'badge-pending'}">${skipped ? 'Saltada' : ev.ok ? 'Logrado' : 'Por mejorar'}</span></div>
    ${attempt.text ? `<p lang="en" class="practice-attempt-text">${esc(attempt.text)}</p>` : ''}
    ${original}
    <p class="practice-observation" role="status">${esc(attempt.observation || ev.observation || '')}</p>
    ${detail}
    ${attempt.corrected ? '<small>Transcripción corregida y reevaluada.</small>' : ''}
    ${linked}
    ${correction}
  </article>`;
}
function practiceView() {
  const activity = hashParams().get('activity') || '';
  const key = practiceKeyFromHash();
  if (!practiceState.doc) {
    if (practiceState.failed === key || !activity) {
      return `<div class="narrow practice-view"><h1>No se pudo abrir la actividad</h1>
        <div class="card"><p>${esc(practiceState.error || 'La actividad indicada no está disponible.')}</p>
        <div class="actions"><a class="button primary" href="#practice">Volver a Practicar</a></div></div></div>`;
    }
    return `<div class="narrow practice-view" aria-busy="true"><h1>Actividad guiada</h1>
      <div class="card"><p class="sub">Cargando la consigna…</p></div></div>`;
  }
  const doc = practiceState.doc;
  const attempts = Array.isArray(doc.attempts) ? doc.attempts : [];
  const statusLabel = doc.status === 'completed' ? 'Completada' : doc.status === 'abandoned' ? 'Abandonada' : 'En curso';
  const forbidden = Array.isArray(doc.forbidden) ? doc.forbidden : [];
  const promptCard = `<section class="card practice-prompt-card">
    <div class="planner-head">${tag(doc.activity_label || doc.activity)}<span class="badge">${esc(statusLabel)}</span></div>
    <h1>${esc(doc.title || '')}</h1>
    <p>${esc(doc.goal || '')}</p>
    ${doc.prompt ? `<p class="practice-prompt" lang="en">${esc(doc.prompt)}</p>` : ''}
    ${doc.brief ? `<p class="sub">${esc(doc.brief)}</p>` : ''}
    ${forbidden.length ? `<p class="practice-forbidden"><b>Términos prohibidos:</b> ${forbidden.map(t => `<code>${esc(t)}</code>`).join(' · ')}</p>` : ''}
    ${doc.activity === 'quick' && doc.questions_total ? `<p class="sub">Pregunta ${Number(doc.question_index || 0) + 1} de ${doc.questions_total} · Preguntas independientes · Modo breve</p>` : ''}
    ${doc.activity === 'quick' && doc.status === 'open' && doc.prep_seconds > 0
      ? `<p class="sub practice-prep">Preparación opcional: <span id="practice-timer">${esc(String(doc.prep_seconds))} s</span> ${button('Empezar ya','practice-prep-skip')}</p>` : ''}
    <div class="actions">${button('Escuchar consigna','practice-listen')}</div>
  </section>`;
  const attemptsHere = attempts.filter(item => item.position === doc.position && !item.skipped);
  const hasAttemptHere = attempts.some(item => item.position === doc.position);
  const retryLabel = doc.can_answer && attemptsHere.length > 0
    ? (doc.activity === 'reformulate' ? 'Segundo intento — nuevo registro' : 'Segundo intento (opcional)')
    : (doc.activity === 'reformulate' && doc.position > 0 ? 'Segundo intento — nuevo registro' : 'Tu respuesta en inglés');
  let answerBlock = '';
  if (doc.status === 'open') {
    if (doc.can_answer) {
      const nextBtn = doc.activity === 'quick' && hasAttemptHere
        ? button(doc.next_available ? 'Siguiente pregunta' : 'Terminar', 'practice-next') : '';
      const skipBtn = doc.activity === 'quick' && !hasAttemptHere ? button('Saltar', 'practice-skip') : '';
      const finishBtn = doc.activity !== 'quick' && attempts.length ? button('Terminar', 'practice-complete') : '';
      answerBlock = `<section class="card practice-answer-card">
        <label for="practice-answer">${esc(retryLabel)}</label>
        <textarea id="practice-answer" maxlength="4000" aria-label="Tu respuesta en inglés" placeholder="Habla o escribe tu respuesta en inglés…">${esc(practiceState.draft)}</textarea>
        <div class="actions">
          ${button('● Grabar','practice-mic','',true)}${button(doc.can_retry ? 'Enviar segundo intento' : 'Enviar intento','practice-submit')}
          ${button('Escuchar consigna','practice-listen')}${button('Pedir pista','practice-help')}${skipBtn}${nextBtn}${finishBtn}${button('Salir','practice-abandon')}
        </div>
        <small>Enter para enviar · Habla o escribe · La grabación se detiene al salir</small>
        <details class="practice-help" ${practiceState.showHelp ? 'open' : ''}><summary>Me he quedado en blanco</summary>
          <p>${esc(doc.hint || practiceState.hint || 'Pide una pista con «Pedir pista»; no resta intentos.')}</p>
        </details>
      </section>`;
    } else if (doc.can_retry) {
      answerBlock = `<section class="card practice-answer-card">
        <p class="sub">${doc.activity === 'reformulate' ? 'Puedes probar el segundo intento con el otro registro.' : 'Puedes hacer un segundo intento cuando quieras.'}</p>
        <div class="actions">${button('Segundo intento','practice-retry','',true)}${button('Terminar','practice-complete')}${button('Salir','practice-abandon')}</div>
      </section>`;
    } else {
      answerBlock = `<section class="card practice-answer-card">
        <p class="sub">Esta actividad ya tiene sus intentos. Puedes terminar o salir.</p>
        <div class="actions">${button('Terminar','practice-complete','',true)}${button('Salir','practice-abandon')}</div>
      </section>`;
    }
  }
  const summary = doc.summary || {};
  const summaryBlock = doc.status !== 'open'
    ? `<section class="card practice-summary"><h2>Resumen</h2>
      <p>Intentos: ${summary.attempts || 0} · Respondidos: ${summary.answered || 0} · Saltados: ${summary.skipped || 0} · Errores: ${summary.errors || 0} · Ayudas: ${summary.aids || 0}</p>
      <div class="actions"><a class="button primary" href="#practice">Volver a Practicar</a><a class="button" href="#home">Ir a Hoy</a>${db.tutor?.session_id ? button('Volver a Sam', 'tutor-return', db.tutor.session_id) : ''}</div></section>` : '';
  const comparison = doc.comparison && typeof doc.comparison === 'object'
    ? `<section class="card practice-comparison"><h2>Comparación de intentos</h2>
      <p><b>Cambio de tono:</b> ${doc.comparison.tone_changed ? 'sí' : 'no'} · <b>Cambio de significado:</b> ${doc.comparison.meaning_changed ? 'sí' : 'no'}</p>
      <p class="sub">Intentos vinculados: ${esc((doc.comparison.linked_attempt_ids || []).map(id => String(id).slice(0,8) + '…').join(' ↔ '))}</p></section>` : '';
  const item = PRACTICE_ACTIVITIES.find(row => row.kind === doc.activity);
  const taskLinks = item ? item.tasks.filter(([id]) => id !== doc.task_id)
    .map(([id,label]) => `<a href="${esc(practiceHash(doc.activity, id))}">${esc(label)}</a>`).join(' · ') : '';
  return `<div class="narrow practice-view" data-activity="${esc(doc.activity)}" data-session="${esc(doc.id)}">
    <p><a class="sub practice-back" href="#practice">← Practicar</a></p>
    ${promptCard}
    ${summaryBlock}
    ${comparison}
    <section class="practice-attempts"><h2>Intentos</h2>
      ${attempts.length ? attempts.map((attempt, index) => practiceAttemptCard(doc, attempt, index)).join('')
        : '<p class="sub">Aún no hay intentos. Escribe o graba tu primera respuesta.</p>'}
    </section>
    ${answerBlock}
    ${taskLinks ? `<p class="sub practice-task-links">Otra consigna: ${taskLinks}</p>` : ''}
  </div>`;
}
function applyPracticePayload(payload) {
  const doc = payload?.session && typeof payload.session === 'object' ? payload.session
    : (payload?.practice && typeof payload.practice === 'object' ? payload.practice : null);
  if (!doc || !doc.id) return;
  practiceState.doc = doc;
  if (doc.hint) practiceState.hint = doc.hint;
  if (doc.activity) practiceState.activity = doc.activity;
  if (doc.task_id) practiceState.task = doc.task_id;
}
async function ensurePractice() {
  if (route() !== 'practice') return;
  const activity = hashParams().get('activity') || '';
  if (!activity) return;
  const key = practiceKeyFromHash();
  if (practiceState.doc && practiceState.loaded === key) return;
  if (practiceState.loading === key) return;
  if (practiceState.failed === key) return;
  practiceState.loading = key;
  practiceState.activity = activity;
  try {
    const query = new URLSearchParams({activity});
    const task = hashParams().get('task') || '';
    if (task) query.set('task', task);
    const payload = await fetchJson('/api/studio/practice?' + query.toString());
    if (route() !== 'practice' || practiceKeyFromHash() !== key) return;
    const doc = payload.session || payload.practice;
    if (!doc || !doc.id) throw Error('No se pudo abrir la actividad.');
    practiceState.doc = doc;
    practiceState.loaded = key;
    practiceState.failed = null;
    practiceState.error = '';
    practiceState.draft = '';
    practiceState.correcting = '';
    practiceState.correctionDraft = '';
    practiceState.showHelp = false;
    practiceState.hint = doc.hint || '';
  } catch (error) {
    practiceState.failed = key;
    practiceState.error = error.message || 'No se pudo abrir la actividad.';
  } finally {
    if (practiceState.loading === key) practiceState.loading = null;
    if (route() === 'practice' && practiceKeyFromHash() === key) render();
  }
}
async function practiceRequest(payload) {
  const result = await fetchJson('/api/studio/practice', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  });
  applyPracticePayload(result);
  return result;
}
async function practiceMic() {
  if (practiceState.recorder) return endPracticeRecording();
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    throw Error('Micrófono no disponible. Escribe tu respuesta en el cuadro de texto.');
  }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({audio:true}); }
  catch { throw Error('No se pudo usar el micrófono. Escribe tu respuesta en el cuadro de texto.'); }
  const sessionId = practiceState.doc?.id;
  if (route() !== 'practice' || !practiceState.doc || practiceState.doc.id !== sessionId) {
    stream.getTracks().forEach(t => t.stop());
    return;
  }
  try {
    const chunks = [];
    const recorder = new MediaRecorder(stream);
    practiceState.recorder = recorder;
    recorder.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
    recorder.onstop = () => run(async()=>{
      practiceState.recorder = null;
      clearTimeout(practiceState.timer);
      practiceState.timer = null;
      stream.getTracks().forEach(t => t.stop());
      render();
      const result = await request('listen', new Blob(chunks, {type:chunks[0]?.type || 'audio/webm'}));
      const text = result.text || '';
      if (!text.trim()) throw Error('No se distinguió ninguna palabra. Escribe tu respuesta.');
      practiceState.draft = [practiceState.draft, text].filter(Boolean).join(' ');
      render();
      if ($('practice-answer')) $('practice-answer').focus();
    }, 'Transcribiendo tu voz…');
    recorder.start();
    practiceState.timer = setTimeout(()=>endPracticeRecording(), 90000);
    $('panel').querySelectorAll('button,textarea').forEach(el=>{
      if (el.dataset.action === 'practice-mic') {
        el.classList.add('recording');
        el.textContent = '■ Terminar grabación';
      } else el.disabled = true;
    });
  } catch (error) {
    stream.getTracks().forEach(t => t.stop());
    practiceState.recorder = null;
    practiceState.timer = null;
    throw error;
  }
}
function classicActionHref(id) {
  const doc = db.planner && typeof db.planner === 'object' ? db.planner.classic : null;
  const key = String(id || '');
  if (doc) {
    if (doc.drills && key === String(doc.drills.id || doc.drills.drill_id || '')) return classicHref('drill', key);
    if (doc.shadow && key === String(doc.shadow.id || doc.shadow.phrase_id || '')) return classicHref('shadow', key);
  }
  if (String(id).startsWith('drill:')) return classicHref('drill', String(id).slice(6));
  if (String(id).startsWith('shadow:')) return classicHref('shadow', String(id).slice(7));
  return '';
}
function classicSafeHash(value) {
  const text = String(value || '').trim();
  return /^#(?:home|practice|library|progress|settings|chat|recall)(?:\?[^\s#]*)?$/.test(text)
    ? text : '#home';
}
function classicReturnHash() {
  return classicSafeHash(location.hash || '#home');
}
function classicWithReturn(href) {
  const raw = String(href || '');
  if (!raw.startsWith('index.html')) return raw;
  const parts = raw.split('#');
  const target = (parts[1] || 'sesion').split('?')[0];
  const query = new URLSearchParams(parts[1] && parts[1].includes('?') ? parts[1].split('?')[1] : '');
  query.set('from', 'studio');
  query.set('return', classicReturnHash());
  return 'index.html#' + target + '?' + query.toString();
}
function classicHref(kind, id = '', extra = {}) {
  const target = kind === 'shadow' ? 'shadow' : 'drills';
  const query = new URLSearchParams();
  if (id) query.set(target === 'shadow' ? 'phrase' : 'id', String(id));
  if (extra.pattern) query.set('pattern', String(extra.pattern));
  if (extra.catalog) query.set('catalog', '1');
  query.set('from', 'studio');
  query.set('return', classicReturnHash());
  return 'index.html#' + target + '?' + query.toString();
}
function classicLink(label, href, opts = {}) {
  return '<a class="button' + (opts.primary ? ' primary' : '') + '" data-classic-link' +
    (opts.action ? ' data-action="' + esc(opts.action) + '" data-id="' + esc(opts.id || '') + '"' : '') +
    ' href="' + esc(href) + '">' + esc(label) + '</a>';
}
function classicAlternativeHtml(alt) {
  if (!alt || typeof alt !== 'object') return '';
  const href = alt.href || '#practice';
  if (String(href).startsWith('index.html')) return classicLink(alt.label || 'Abrir alternativa', href);
  return '<a class="button" href="' + esc(href) + '">' + esc(alt.label || 'Practicar por escrito') + '</a>';
}
function classicCard() {
  const failed = nextFailedKey !== null || !!(db.planner && db.planner.ok === false);
  const doc = db.planner && typeof db.planner === 'object' ? db.planner.classic : null;
  if (!doc) {
    if (failed) {
      return '<section class="card classic-card" id="classic-practice" tabindex="-1" aria-label="Práctica clásica">' +
        '<div class="planner-head">' + tag('Práctica clásica') + '<span class="badge">Consola clásica</span></div>' +
        '<p class="sub">No se pudo cargar la recomendación clásica. El catálogo de drills y shadowing sigue disponible.</p>' +
        '<div class="actions">' + classicLink('Abrir catálogo de drills', classicHref('drill', '', {catalog: true})) +
        classicLink('Abrir catálogo de shadowing', classicHref('shadow', '', {catalog: true})) +
        '<a class="button" href="#practice">Práctica libre</a></div></section>';
    }
    return '<section class="card classic-card" id="classic-practice" tabindex="-1" aria-busy="true" aria-label="Práctica clásica">' +
      '<div class="planner-head">' + tag('Práctica clásica') + '</div>' +
      '<p class="sub" role="status">Cargando drills y shadowing clásicos…</p>' +
      '<div class="actions">' + classicLink('Abrir catálogo de drills', classicHref('drill', '', {catalog: true})) +
      classicLink('Abrir catálogo de shadowing', classicHref('shadow', '', {catalog: true})) + '</div></section>';
  }
  const drill = doc.drills && typeof doc.drills === 'object' ? doc.drills : {};
  const shadow = doc.shadow && typeof doc.shadow === 'object' ? doc.shadow : {};
  let drillBody = '';
  if (drill.available) {
    drillBody = '<h3>' + esc(drill.title || 'Drill clásico') + '</h3>' +
      (drill.prompt ? '<p class="classic-prompt" lang="en">' + esc(drill.prompt) + '</p>' : '') +
      '<p class="sub">' + esc(drill.reason || '') + '</p>' +
      '<div class="actions">' + classicLink('Abrir drill', classicHref('drill', drill.id || drill.drill_id, {pattern: drill.pattern}), {primary: true}) +
      classicLink('Ver catálogo de drills', classicHref('drill', '', {catalog: true})) + '</div>';
  } else {
    drillBody = '<h3>Drills clásicos</h3><p class="observation-warning" role="status">' +
      esc(drill.message || 'No hay drills disponibles en este momento; se ofrece el catálogo y una práctica alternativa.') + '</p>' +
      '<div class="actions">' + classicLink('Abrir catálogo de drills', classicHref('drill', '', {catalog: true})) +
      classicAlternativeHtml(drill.alternative) +
      (!drill.alternative ? '<a class="button" href="#practice">Practicar una escena</a>' : '') + '</div>';
  }
  let shadowBody = '';
  if (shadow.available) {
    shadowBody = '<h3>' + esc(shadow.title || 'Shadowing clásico') + '</h3>' +
      (shadow.text ? '<p class="classic-prompt" lang="en">' + esc(shadow.text) + '</p>' : '') +
      '<p class="sub">' + esc(shadow.reason || '') + '</p>' +
      '<div class="actions">' + classicLink('Abrir shadowing', classicHref('shadow', shadow.id || shadow.phrase_id), {primary: true}) +
      classicLink('Ver catálogo de shadowing', classicHref('shadow', '', {catalog: true})) + '</div>';
  } else {
    shadowBody = '<h3>Shadowing clásico</h3><p class="observation-warning" role="status">' +
      esc(shadow.message || 'No hay audio o material de shadowing; se ofrece una alternativa.') + '</p>' +
      '<div class="actions">' + classicLink('Abrir catálogo de shadowing', classicHref('shadow', '', {catalog: true})) +
      classicAlternativeHtml(shadow.alternative) +
      (!shadow.alternative ? '<a class="button" href="#practice">Practicar por escrito</a>' : '') + '</div>';
  }
  return '<section class="card classic-card" id="classic-practice" tabindex="-1" aria-label="Práctica clásica">' +
    '<div class="planner-head">' + tag('Práctica clásica') +
    '<span class="badge">Drills · Shadowing</span></div>' +
    '<p class="sub">Abre un drill o shadowing con los controles clásicos y vuelve sin perder tu sesión, borrador u objetivo.</p>' +
    '<div class="classic-block" data-classic="drill" data-drill-id="' + esc(drill.id || '') + '">' + drillBody + '</div>' +
    '<div class="classic-block" data-classic="shadow" data-shadow-id="' + esc(shadow.id || '') + '">' + shadowBody + '</div>' +
    '</section>';
}
let classicReturnPending = false;
let classicReturnTimer = null;
let lastDraftSnapshot = '';
function markClassicReturnPending() {
  classicReturnPending = true;
  try { sessionStorage.setItem('refire.studio.classicReturn', classicReturnHash()); } catch { /* sin almacenamiento */ }
}
function scheduleClassicReturnFocus(delay = 60) {
  clearTimeout(classicReturnTimer);
  classicReturnTimer = setTimeout(restoreClassicReturnFocus, delay);
}
function stripReturnParams() {
  const raw = location.hash.slice(1);
  if (!raw.includes('from=classic') && !raw.includes('focus=classic')) return;
  const [name, queryText = ''] = raw.split('?');
  const query = new URLSearchParams(queryText);
  query.delete('from');
  query.delete('focus');
  if (query.get('focus') === 'classic') query.delete('focus');
  const text = query.toString();
  try { history.replaceState(null, '', '#' + name + (text ? '?' + text : '')); } catch { /* file:// */ }
}
function restoreClassicReturnFocus() {
  if (!classicReturnPending) return;
  const params = hashParams();
  const fromClassic = params.get('from') === 'classic' || params.get('focus') === 'classic';
  if (!fromClassic && !(document.activeElement === document.body)) return;
  classicReturnPending = false;
  clearTimeout(classicReturnTimer);
  classicReturnTimer = null;
  const page = route();
  let target = document.querySelector('#classic-practice') || document.querySelector('#next-practice');
  if (page === 'chat') target = $('draft') || $('log');
  else if (page === 'recall') target = $('recall-answer');
  else if (page === 'practice') target = $('practice-answer') || document.querySelector('[data-action=practice-submit]');
  else if (page === 'progress' || page === 'library' || page === 'settings') {
    target = document.querySelector('#panel h1, #panel h2, #panel') || $('panel');
  }
  if (target) {
    if (!target.matches('input,textarea,select,button,a,[tabindex]')) target.setAttribute('tabindex', '-1');
    target.focus({ preventScroll: false });
    if (typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'nearest' });
  }
  notice('Has vuelto de la práctica clásica. Tu sesión, borrador y objetivo siguen guardados.');
  try { sessionStorage.removeItem('refire.studio.classicReturn'); } catch { /* sin almacenamiento */ }
  stripReturnParams();
}
async function flushDraftBeforeClassic() {
  if (!db.current) return;
  cancelDraftSave();
  db.current.updatedAt = Date.now();
  try { await sendState({current:toSessionState(db.current, 'open')}); } catch { /* el estudio conserva su copia */ }
}
async function openClassic(href) {
  if (!href) return;
  markClassicReturnPending();
  await flushDraftBeforeClassic();
  location.href = classicWithReturn(href);
}
function home() {
  const focus = db.history.length ? db.history[0].focus : '';
  return `<div class="row"><h1>¿Hablamos en inglés?</h1>${button('Hablar con Sam','tutor')}</div>
    <p class="sub">${db.history.length ? 'Tu próximo objetivo · ' + esc(focus) : 'Sam, tu profesor · Empieza con una conversación corta o elige una actividad propuesta.'}</p>
    ${openSessionCard()}
    ${tutorHomeCard()}
    ${activeProposal() ? plannerCard() : plannerFallback()}
    ${plannerWarning()}
    ${classicCard()}`;
}
function practice() {
  if (hashParams().get('activity')) return practiceView();
  const types = [...new Set(catalog.map(s=>s.kind))];
  return `<h1>Practicar</h1><p>Elige una actividad guiada, una escena o prepara una situación propia con Sam.</p>
    ${practiceActivityCards()}
    <h2>Escenas y situación propia</h2><p class="sub">Usa los controles comunes de voz y texto: Grabar, escribir, Escuchar y ayuda.</p>
    <div class="card"><label for="topic">¿Qué te gustaría ensayar?</label>
    <input id="topic" maxlength="850" placeholder="Negociar el alcance de un proyecto con un cliente">
    <div class="actions">${button('Crear escena','custom','',true)}${button('Charlar con Sam','tutor')}</div></div>
    <label for="filter">Tipo de práctica</label><select id="filter"><option value="">Todas las escenas</option>
    ${types.map(k=>`<option ${k===filter?'selected':''}>${esc(k)}</option>`).join('')}</select>
    <div class="grid">${catalog.map((s,i)=>filter && filter!==s.kind ? '' :
      `<article class="card">${tag(s.kind)}<h3>${esc(s.title)}</h3><p>${esc(s.goal)}</p>
      <div class="actions">${button('Empezar →','start',i)}</div></article>`).join('')}</div>`;
}
function tutorPlanHtml(s) {
  if (!s || !s.tutor) return '';
  const tutor = db.tutor && db.tutor.session_id === s.id ? db.tutor : null;
  if (!tutor) return '';
  const plan = tutor.plan && typeof tutor.plan === 'object' ? tutor.plan : null;
  const resume = tutor.resume && typeof tutor.resume === 'object' ? tutor.resume : null;
  let html = '';
  if (plan && ['offered', 'launched'].includes(plan.status) && Array.isArray(plan.options) && plan.options.length) {
    const selected = plan.selected || plan.options.find(item => item.id === plan.selected_id) || plan.options[0];
    const index = Number.isInteger(plan.selected_index) && plan.selected_index >= 0 ? plan.selected_index : 0;
    const budget = plan.minutes != null ? plan.minutes + ' min' : 'sin límite';
    const options = plan.options.map((item, i) => {
      const active = item.id === selected?.id;
      return `<li class="${active ? 'plan-option active' : 'plan-option'}" data-option="${esc(item.id || '')}">` +
        `<b>${esc(item.title || '')}</b> <small>${esc(String(item.estimated_minutes ?? 0))} min` +
        (active ? ' · elegida' : '') + `</small></li>`;
    }).join('');
    html += `<section class="card tutor-plan" id="tutor-plan" data-plan="${esc(plan.id || '')}">` +
      `<div class="planner-head">${tag('Plan de práctica')}` +
      `<span class="badge">${esc(budget)} · ${esc(String(index + 1))} de ${esc(String(plan.options.length))}</span></div>` +
      `<h2>${esc(plan.topic ? 'Plan para ' + plan.topic : 'Tu plan de práctica')}</h2>` +
      `<p class="tutor-plan-summary">${esc(plan.summary || '')}</p>` +
      (selected ? `<div class="tutor-plan-selected"><h3>${esc(selected.title || '')}</h3>` +
        `<p><b>Objetivo:</b> ${esc(selected.objective || '')}</p>` +
        `<p class="sub"><b>Duración:</b> ${esc(String(selected.estimated_minutes ?? 0))} min · ` +
        `<b>Motivo:</b> ${esc(selected.reason || '')}</p>` +
        ((selected.evidence_refs || []).length ? `<div class="planner-evidence"><h3>Referencias de evidencia</h3>${plannerRefsHtml(selected.evidence_refs)}</div>` : '') +
        `</div>` : '') +
      `<div class="tutor-plan-options"><h3>Opciones del plan</h3><ul>${options}</ul></div>` +
      `<p class="sub tutor-plan-budget">Presupuesto: ${esc(budget)}. Cambiar una opción conserva el presupuesto.</p>` +
      `<div class="actions planner-main">` +
      `${button('Iniciar', 'tutor-plan-start', (plan.id || '') + '|' + (selected?.id || ''), true)}` +
      `${button('Cambiar', 'tutor-plan-change', plan.id || '')}` +
      `${button('Posponer', 'tutor-plan-postpone', plan.id || '')}` +
      `</div></section>`;
  } else if (plan && ['postponed', 'cancelled'].includes(plan.status)) {
    html += `<section class="card tutor-plan tutor-plan-off" id="tutor-plan">` +
      `<div class="planner-head">${tag('Plan de práctica')}` +
      `<span class="badge">${esc(plan.status === 'cancelled' ? 'Cancelado' : 'Pospuesto')}</span></div>` +
      `<p class="sub">Tu conversación con Sam sigue aquí; el plan no abre ninguna actividad hasta que lo pidas de nuevo.</p></section>`;
  }
  if (resume && ['completed', 'cancelled', 'missing'].includes(resume.status)) {
    const next = resume.next_block && typeof resume.next_block === 'object' ? resume.next_block : null;
    html += `<section class="card tutor-resume" id="tutor-resume">` +
      `<div class="planner-head">${tag('Al volver con Sam')}` +
      `<span class="badge ${resume.status === 'completed' ? 'badge-accepted' : resume.status === 'cancelled' ? '' : 'badge-pending'}">` +
      esc(resume.status === 'completed' ? 'Terminada' : resume.status === 'cancelled' ? 'Cancelada' : 'No disponible') +
      `</span></div>` +
      `<h2>Resultado</h2><p class="tutor-resume-summary">${esc(resume.summary || '')}</p>` +
      (next ? `<div class="tutor-next-block"><h3>Siguiente bloque: ${esc(next.title || '')}</h3>` +
        `<p>${esc(next.objective || '')}</p>` +
        `<p class="sub">${esc(String(next.estimated_minutes ?? 0))} min · ${esc(next.reason || '')}</p>` +
        `<div class="actions planner-main">${button('Empezar siguiente bloque', 'tutor-plan-start', (resume.plan_id || plan?.id || '') + '|' + (next.id || ''), true)}</div></div>` : '') +
      `</section>`;
  }
  return html;
}
function setTutorPlan(plan, sessionId) {
  const sid = sessionId || plan?.session_id || db.current?.id || db.tutor?.session_id || '';
  const previous = db.tutor && db.tutor.session_id === sid ? db.tutor : null;
  db.tutor = {session_id: sid, plan: plan || null, resume: previous?.resume || null,
    controls: plan?.controls || []};
  tutorLoadedKey = sid;
  tutorFailedKey = null;
}
function tutorHomeCard() {
  if (!db.tutor || !db.tutor.session_id) return '';
  if (db.current && db.current.id === db.tutor.session_id) return '';
  return `<section class="card tutor-home-card" id="tutor-home">` +
    `<div class="planner-head">${tag('Conversación con Sam')}<span class="badge">En pausa</span></div>` +
    `<p class="sub">Tu diálogo con Sam sigue guardado; vuelve a él sin perder el hilo.</p>` +
    `<div class="actions planner-main">${button('Volver a Sam', 'tutor-return', db.tutor.session_id, true)}</div></section>`;
}
async function ensureTutorPlan() {
  if (route() !== 'chat' || !db.current || !db.current.tutor) return;
  const sid = db.current.id;
  if (tutorLoadedKey === sid || tutorLoading === sid || tutorFailedKey === sid) return;
  tutorLoading = sid;
  try {
    const payload = await fetchJson('/api/studio/tutor-plan?session_id=' + encodeURIComponent(sid));
    if (route() !== 'chat' || !db.current || db.current.id !== sid) return;
    db.tutor = {session_id: sid, plan: payload.plan || null,
      resume: payload.resume || null, controls: payload.controls || []};
    tutorLoadedKey = sid;
    tutorFailedKey = null;
  } catch (error) {
    tutorFailedKey = sid;
    if (!db.tutor || db.tutor.session_id !== sid) db.tutor = {session_id: sid, plan: null, resume: null, controls: []};
    notice(error.message || 'No se pudo cargar el plan de práctica.');
  } finally {
    if (tutorLoading === sid) tutorLoading = null;
    if (route() === 'chat' && db.current && db.current.id === sid) render();
  }
}
function chat() {
  const s = db.current;
  if (!s) return home();
  const pendingSpeech = s.pendingSpeech && typeof s.pendingSpeech === 'object' ? s.pendingSpeech : null;
  const pendingSpeechLine = pendingSpeech
    ? `<small class="turn-speech pending-speech">Audio de esta respuesta: ${esc(speechSummaryText(pendingSpeech))}</small>` : '';
  return `<div class="narrow">${tag(s.kind + '  /  ' + Math.floor(s.lines.length/2) + ' turnos')}
    <a class="sub" href="#settings">${esc(modelLabel(db.model))} · Cambiar modelo</a>
    <h2>${esc(s.title)}</h2><p>${esc(s.goal)}</p>
    ${tutorPlanHtml(s)}
    <div class="dialogue" id="log" aria-live="polite">${s.lines.map((l,i)=>{
      const speech = s.turnMeta?.[i]?.speech;
      const speechLine = i%2 && speech && typeof speech === 'object'
        ? `<small class="turn-speech">${esc(speechSummaryText(speech))}</small>` : '';
      return `<div class="bubble ${i%2?'mine':''}"><small>${i%2?'Tú':s.tutor?'Sam':'Interlocutor'}</small><p lang="en">${esc(l)}</p>
      ${speechLine}
      ${i%2?'':button('Escuchar','listen',i)}
      ${s.metrics?.[i] ? '<small> '+esc(modelLabel(s.metrics[i].model))+' · '+(s.metrics[i].ms/1000).toFixed(2)+' s de modelo</small>' : ''}
      ${i%2 ? '' : citationsBlock(s.turnMeta?.[i])}</div>`;
    }).join('')}</div>
    <div class="card"><textarea id="draft" maxlength="3900" aria-label="Tu intervención" placeholder="Habla o escribe en inglés…">${esc(s.draft)}</textarea>
    <div class="actions">${button('● Grabar','mic','',true)}${button('Enviar','send')}${button('Silenciar','stop')}</div>
    <small>${db.preview?'Revisa la transcripción antes de enviar.':'Pulsa de nuevo para enviar la grabación.'} · Enter para enviar</small>
    <p class="voice-latency" id="voice-latency-status" role="status" hidden></p>
    ${pendingSpeechLine}
    <details><summary>Me he quedado en blanco</summary>
    <p>${esc(s.hint)}</p><input id="question" maxlength="500" placeholder="¿Cómo digo «aplazar»?" aria-label="Pregunta a Sam">
    ${button('Pedir ayuda a Sam','help')}<p id="clue"></p></details></div>
    <div class="actions">${s.lines.length>1 ? (s.target && !s.aids ? button('Terminar · Lo recordé','finish','yes',true)+button('Terminar · Necesito repasar','finish') : button('Terminar','finish','',true)) + button('Deshacer último turno','undo'):''}
    ${button('Descartar','discard')}</div></div>`;
}
function reviewTag(value) {
  const labels = {
    error: 'Error', optional: 'Mejora opcional', improvement: 'Mejora opcional',
    alternative: 'Mejora opcional', style: 'Mejora opcional',
    transcription: 'Transcripción dudosa', transcription_doubt: 'Transcripción dudosa',
    uncertain_transcription: 'Transcripción dudosa'
  };
  return labels[value] || '';
}
function categoryKey(value) {
  const key = String(value ?? '').trim().toLowerCase().replaceAll('-', '_').replaceAll(' ', '_');
  if (['error', 'mistake', 'correction', 'grammar', 'confirmed_error', 'falta'].includes(key)) return 'error';
  if (['optional', 'improvement', 'optional_improvement', 'style', 'style_alternative',
       'alternative', 'suggestion', 'mejora', 'mejora_opcional'].includes(key)) return 'optional';
  if (['transcription', 'transcription_doubt', 'uncertain_transcription',
       'possible_transcription_error', 'transcription_issue', 'asr', 'asr_doubt',
       'transcripcion', 'transcripcion_dudosa', 'posible_fallo_de_transcripcion'].includes(key)) return 'transcription';
  return 'other';
}
const decisionLabels = {open:'Sin revisar', accepted:'Aceptada', discarded:'Descartada',
  asr_error:'Fallo de reconocimiento'};
function observationView(r, c, i) {
  const cached = r.observations?.[i];
  if (cached && cached.id) return cached;
  c = c && typeof c === 'object' ? c : {};
  const quote = c.quote ?? c.said ?? '';
  const dialogue = Array.isArray(r.dialogue) ? r.dialogue : [];
  const rawTurn = c.turn ?? c.turn_id;
  const explicit = rawTurn !== undefined && rawTurn !== null && typeof rawTurn !== 'boolean';
  let turn = null, status = 'valid', ambiguous = false;
  if (explicit) {
    const parsed = typeof rawTurn === 'number' ? rawTurn
      : (/^\d+$/.test(String(rawTurn).trim()) ? Number(String(rawTurn).trim()) : null);
    if (parsed !== null && parsed >= 0 && parsed < dialogue.length) {
      turn = parsed;
      if (parsed % 2 === 0) status = 'invalid';
      else if (!quote || !String(dialogue[parsed]).includes(quote)) status = 'invalid';
    } else status = 'invalid';
  } else if (!quote) status = 'invalid';
  else {
    const matches = [];
    for (let j = 1; j < dialogue.length; j += 2) {
      if (String(dialogue[j]).includes(quote)) matches.push(j);
    }
    if (matches.length === 1) turn = matches[0];
    else if (matches.length > 1) { status = 'ambiguous'; ambiguous = true; }
    else status = 'invalid';
  }
  const editedAt = Number.isFinite(c.edited_at) ? c.edited_at : null;
  const decidedAt = Number.isFinite(c.decided_at) ? c.decided_at : null;
  const needsReview = editedAt !== null && (decidedAt === null || editedAt > decidedAt);
  if (status === 'valid' && needsReview) status = 'needs_review';
  const valid = status === 'valid';
  const decision = Object.hasOwn(decisionLabels, c.decision) ? c.decision : 'open';
  const candidates = ambiguous ? dialogue.map((line, j) => ({turn:j, content:line}))
    .filter(x => x.turn % 2 === 1 && quote && String(x.content).includes(quote))
    .map(x => ({turn:x.turn, content:x.content, previous:x.turn > 0 ? dialogue[x.turn - 1] : null})) : [];
  const previous = turn !== null && turn > 0 ? dialogue[turn - 1] : null;
  const content = turn !== null ? dialogue[turn] : null;
  return {
    ...c, id: c.id || ('local-' + (r.reviewId || r.id || r.time) + '-' + i),
    original: quote, corrected: typeof c.corrected === 'string' && c.corrected ? c.corrected : null,
    decision, status, valid, current: valid,
    included: valid && (decision === 'open' || decision === 'accepted'), needs_review: needsReview,
    citation: {turn, turn_id: rawTurn, legacy: !explicit, resolved: valid && turn !== null,
      ambiguous, valid, reason: status === 'valid' ? null : status,
      previous, content, candidates},
    previous
  };
}
function observationStatus(obs) {
  if (obs.status === 'ambiguous') return 'Cita antigua ambigua: la frase aparece en varios turnos. No cuenta para el perfil hasta revisarla.';
  if (obs.status === 'invalid') return 'La cita no se encuentra en el turno actual. No cuenta para el perfil hasta revisarla.';
  if (obs.status === 'needs_review') return 'Edición pendiente de revisar: acepta o descarta para que vuelva a contar.';
  if (obs.decision === 'discarded') return 'Descartada: no alimenta el perfil.';
  if (obs.decision === 'asr_error') return 'Fallo del reconocimiento: no se cuenta como error tuyo.';
  return '';
}
function observationCard(r, c, i) {
  c = c && typeof c === 'object' ? c : {};
  const obs = observationView(r, c, i);
  const quote = obs.original || '';
  const better = c.better ?? c.alternative ?? '';
  const why = c.why ?? c.explanation ?? '';
  const category = c.category ?? c.type ?? c.kind ?? '';
  const typeLabel = reviewTag(category) || (category ? String(category) : 'Sugerencia');
  const phrase = c.phrase ?? '';
  const corrected = obs.corrected || '';
  const obsId = obs.id;
  const citation = obs.citation || {};
  const previous = citation.previous ?? '';
  const turnContent = citation.content ?? '';
  const saved = phrase && db.cards.some(card => card.phrase.toLowerCase() === String(phrase).toLowerCase());
  const statusText = observationStatus(obs);
  return `<div class="card observation" data-observation="${esc(obsId)}">
    <div class="observation-head">${tag(typeLabel)}<span class="badge badge-${esc(obs.decision)}">${esc(decisionLabels[obs.decision] || obs.decision)}</span></div>
    ${statusText ? `<p class="observation-warning" role="status">${esc(statusText)}</p>` : ''}
    <p><small>Tipo · ${esc(typeLabel)}</small></p>
    <p><small>Turno anterior</small></p>
    ${previous ? `<p class="context" lang="en">${esc(previous)}</p>` : '<p class="sub">Sin turno anterior.</p>'}
    ${turnContent ? `<p><small>Turno citado</small></p><p class="context" lang="en">${esc(turnContent)}</p>` : ''}
    <p><small>Frase original</small></p>
    <p lang="en"><strong>${esc(quote)}</strong></p>
    ${corrected ? `<p><small>Texto corregido</small></p><p lang="en" class="corrected-text">${esc(corrected)}</p>` : ''}
    <p><small>Propuesta</small></p>
    <p lang="en"><strong>${esc(better)}</strong></p>
    <p>${esc(why)}</p>
    <label for="correction-${esc(obsId)}">Corregir transcripción</label>
    <textarea id="correction-${esc(obsId)}" maxlength="4000" placeholder="Escribe lo que dijiste realmente">${esc(corrected)}</textarea>
    <div class="actions">
      ${button('Aceptar','observe-accept',obsId,true)}
      ${button('Descartar','observe-discard',obsId)}
      ${obs.decision !== 'open' || obs.needs_review ? button('Deshacer','observe-undo',obsId) : ''}
      ${button('Marcar fallo del reconocimiento','observe-asr',obsId)}
      ${button('Guardar corrección','observe-correct',obsId)}
      ${phrase ? (saved ? '<span class="sub">En Mi inglés</span>' : button('Guardar «'+esc(phrase)+'»','keep',r.time+'-'+i)) : ''}
    </div>
  </div>`;
}
function transferAidText(view) {
  if (!view) return 'Sin datos';
  const aid = view.aid || {};
  const used = !!(view.hint_used || view.used_hint || aid.used || aid.hint_used);
  if (!used) return 'Sin pista';
  const level = Number(view.max_clue ?? aid.max_clue ?? 0);
  if (aid.label) return aid.label;
  if (level > 0) return clueLabel(level);
  return 'Con ayuda';
}
function transferResultText(view) {
  if (!view) return 'Sin datos';
  const result = view.communicative_result || (view.result && view.result.communicative_result) || '';
  if (view.accepted_alternative || view.used_alternative) return 'Logrado con alternativa válida';
  if (result === 'achieved') {
    if (view.spontaneous) return 'Logrado sin pista (uso espontáneo)';
    if (view.assisted) return 'Logrado con pista (uso asistido)';
    return 'Logrado';
  }
  const labels = {
    no_opportunity: 'Sin oportunidad en esta situación',
    not_achieved: 'La función no aparece en la respuesta',
    no_response: 'Sin respuesta',
    insufficient_evidence: 'Evidencia insuficiente',
    pending: 'Pendiente de respuesta'
  };
  return labels[result] || result || 'Pendiente de respuesta';
}
function transferSideCard(label, view, extra = '') {
  const quote = view && view.quote ? `<p class="context transfer-quote" lang="en">${esc(view.quote)}</p>`
    : '<p class="sub">Sin cita todavía.</p>';
  return `<article class="transfer-side" data-attempt="${esc(view?.id || '')}">
    <div class="planner-head"><h4>${esc(label)}</h4>${extra}</div>
    ${quote}
    <p><small><b>Ayuda utilizada:</b> ${esc(transferAidText(view))} · <b>Resultado comunicativo:</b> ${esc(transferResultText(view))}</small></p>
  </article>`;
}
function transferAttemptCard(r, attempt) {
  if (!attempt || typeof attempt !== 'object') return '';
  const card = attempt.card && typeof attempt.card === 'object' ? attempt.card : attempt;
  const status = attempt.status || 'ready';
  const failed = status === 'failed';
  const completed = status === 'completed';
  const labels = {ready:'Propuesta', completed:'Respondida', failed:'Falló la generación', abandoned:'Abandonada'};
  const title = attempt.title || card.title || 'Nueva situación';
  const situation = attempt.situation || card.situation || attempt.prompt || card.prompt || '';
  const goal = attempt.goal || card.goal || '';
  const opener = attempt.opener || card.opener || '';
  const revealed = !!(attempt.revealed_solution || attempt.reveals_solution || attempt.opener_reveals);
  const safePrompt = attempt.safe_prompt || attempt.alternative_prompt || '';
  const attemptId = attempt.id || '';
  const originalId = attempt.original_review_id || r.reviewId || r.id || '';
  const statusClass = failed ? 'badge-discarded' : completed ? 'badge-accepted' : 'badge-pending';
  let body = '';
  if (failed) {
    body = `<p class="observation-warning transfer-failed-warning" role="status">No se pudo generar la nueva situación. La revisión original sigue disponible.</p>
      <p class="sub">${esc(attempt.error_detail || attempt.error_code || 'Fallo de generación')}</p>`;
  } else {
    body = `<h4>${esc(title)}</h4>
      ${situation ? `<p class="transfer-situation" lang="en">${esc(situation)}</p>` : ''}
      ${goal ? `<p><b>Objetivo:</b> ${esc(goal)}</p>` : ''}
      ${opener ? `<p class="sub"><b>Apertura:</b> <span lang="en">${esc(opener)}</span></p>` : ''}
      ${revealed ? `<p class="observation-warning transfer-reveal-warning" role="status">El escenario generado revelaba la solución; se ofrece otra consigna segura.</p>
        ${safePrompt ? `<p class="transfer-safe-prompt"><b>Consigna segura:</b> <span lang="en">${esc(safePrompt)}</span></p>` : ''}` : ''}
      ${completed && attempt.quote ? `<p class="context transfer-quote" lang="en">${esc(attempt.quote)}</p>
        <p><small><b>Ayuda utilizada:</b> ${esc(transferAidText(attempt))} · <b>Resultado comunicativo:</b> ${esc(transferResultText(attempt))}</small></p>` : ''}`;
  }
  const actions = [];
  if (failed) actions.push(button('Reintentar generación','transfer-retry',originalId,true));
  else {
    if (status === 'ready' && !attempt.session_id) actions.push(button('Empezar transferencia','transfer-start',attemptId,true));
    if (status !== 'abandoned') actions.push(button('Otra consigna segura','transfer-safe',attemptId));
  }
  return `<article class="card transfer-attempt${failed ? ' transfer-failed' : ''}" data-attempt="${esc(attemptId)}" data-status="${esc(status)}">
    <div class="planner-head">${tag('Transferencia')}<span class="badge ${statusClass}">${esc(labels[status] || status)}</span></div>
    ${body}
    <p class="sub transfer-refs">Revisión original: <code>${esc(String(originalId).slice(0,8))}</code> · Intento: <code>${esc(String(attemptId).slice(0,8))}</code></p>
    ${actions.length ? '<div class="actions">' + actions.join('') + '</div>' : ''}
  </article>`;
}
function reviewComparisonHtml(r) {
  const links = r.links || {};
  const comp = r.comparison && typeof r.comparison === 'object' ? r.comparison
    : {first_attempt: r.original_reference, second_attempt: r.second_attempt, transfer: r.transfer};
  const first = comp.first_attempt || r.original_reference || null;
  const second = comp.second_attempt || r.second_attempt || null;
  const transfer = r.transfer || comp.transfer || null;
  const secondLabel = second ? tag('Segundo intento') : '';
  const firstBlock = transferSideCard('Primer intento', first, first ? tag('Revisión original') : '');
  const secondBlock = second
    ? transferSideCard('Segundo intento', second, secondLabel)
    : `<article class="transfer-side transfer-side-empty"><div class="planner-head"><h4>Segundo intento</h4></div>
       <p class="sub">Conserva el objetivo y el contexto originales. Todavía no hay respuesta.</p></article>`;
  const linked = [links.original_review_id, links.second_attempt_id, links.transfer_id].filter(Boolean);
  return `<section class="transfer-comparison" aria-label="Comparación de intentos y transferencia">
    <h2>Segundo intento y transferencia</h2>
    <p class="sub">Citas lado a lado, ayuda utilizada y resultado comunicativo. La transferencia conserva la función comunicativa y cambia interlocutor o situación.</p>
    <div class="transfer-side-by-side">${firstBlock}${secondBlock}</div>
    ${transferAttemptCard(r, transfer)}
    ${linked.length ? `<p class="sub transfer-links">Referencias enlazadas: ${linked.map(id => '<code>' + esc(String(id).slice(0,8)) + '</code>').join(' ↔ ')}</p>` : ''}
  </section>`;
}
function review(r) {
  const dialogue = Array.isArray(r.dialogue) ? r.dialogue : [];
  const hasTarget = turnTarget && r.session === turnTarget.session;
  const reviewId = r.reviewId || r.id;
  const lines = dialogue.map((line,i)=>{
    const selected = hasTarget && turnTarget.turn === i;
    return '<p class="'+(selected?'turn-target':'')+'" data-session="'+esc(r.session)+'" data-turn="'+i+'"><b>'+(i%2?'Tú':'Interlocutor')+'</b> · <span lang="en">'+esc(line)+'</span></p>';
  }).join('');
  return `<article class="card" data-review="${esc(reviewId)}">${tag(when(r.time)+' · '+r.turns+' turnos · '+r.aids+' ayudas')}
    <h3>${esc(r.title)}</h3>${r.model?tag(modelLabel(r.model)):""}<p>${esc(r.strength)}</p>
    ${(r.items || []).map((c,i)=>observationCard(r,c,i)).join('')}
    ${dialogue.length ? '<details'+(hasTarget?' open':'')+'><summary>Ver conversación ('+dialogue.length+' intervenciones)</summary><div class="dialogue review-dialogue">'+lines+'</div></details>' : ''}
    <p><b>Próximo objetivo</b> · ${esc(r.focus)}</p><p>${esc(r.next)}</p>
    ${reviewComparisonHtml(r)}
    <div class="actions">${button('Segundo intento','second-attempt',reviewId,true)}${button('Nueva situación','transfer-scene',reviewId)}</div></article>`;
}
const evidenceKindLabels = {
  recognition: 'Reconocimiento declarado', assisted: 'Uso asistido',
  recall: 'Recuperación solicitada', spontaneous: 'Uso espontáneo observado'
};
const evidenceStatusLabels = {confirmed: 'Confirmada', pending: 'Por confirmar', dismissed: 'Descartada'};
function evidenceKindLabel(kind) { return evidenceKindLabels[kind] || String(kind ?? ''); }
function clueLabel(level) {
  const n = Number(level) || 0;
  return ['Sin pista', 'Pista breve', 'Pista de ayuda', 'Pista máxima'][Math.min(3, Math.max(0, n))] || ('Nivel ' + n);
}
function originLabel(origin) {
  const labels = {
    observed: 'Observado en tu turno', clue: 'Con pista', interlocutor: 'Repetición del interlocutor',
    declared: 'Declarado al terminar', valid_alternative: 'Alternativa válida',
    session_target: 'Práctica solicitada', manual: 'Añadida a mano',
    recall_card: 'Recuperación en tarjeta', solution_shown: 'Solución mostrada',
    formulation: 'Formulación alternativa'
  };
  return labels[origin] || String(origin || 'Sin origen');
}
function evidenceSummaryText(card) {
  const s = card.summary || card.evidence_summary || {};
  const n = s.counts || {};
  const parts = [
    (n.recognition || 0) + ' reconocimientos',
    (n.assisted || 0) + ' usos asistidos',
    (n.recall || 0) + ' recuperaciones solicitadas',
    (n.spontaneous || 0) + ' usos espontáneos'
  ];
  if (s.pending) parts.push(s.pending + ' por confirmar');
  return parts.join(' · ');
}
function toLocalInput(ms) {
  const d = new Date(Number.isFinite(ms) ? ms : Date.now());
  const pad = n => String(n).padStart(2, '0');
  return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())+'T'+pad(d.getHours())+':'+pad(d.getMinutes());
}
function evidenceEditor(card, ev) {
  const prefix = ev ? ev.id : 'new::' + card.id;
  const current = ev || {kind:'recognition', occurred_at:Date.now(), task_type:card.kind || '', max_clue:0,
    origin:'manual', note:''};
  const kinds = Object.keys(evidenceKindLabels);
  return `<div class="evidence-edit">
    <label for="ev-kind-${esc(prefix)}">Tipo de evidencia</label>
    <select id="ev-kind-${esc(prefix)}">${kinds.map(k=>
      `<option value="${k}" ${current.kind===k?'selected':''}>${esc(evidenceKindLabel(k))}</option>`).join('')}</select>
    <label for="ev-date-${esc(prefix)}">Fecha</label>
    <input id="ev-date-${esc(prefix)}" type="datetime-local" value="${toLocalInput(current.occurred_at)}">
    <label for="ev-task-${esc(prefix)}">Tipo de tarea</label>
    <input id="ev-task-${esc(prefix)}" maxlength="200" value="${esc(current.task_type || '')}">
    <label for="ev-clue-${esc(prefix)}">Pista máxima</label>
    <select id="ev-clue-${esc(prefix)}">${[0,1,2,3].map(level=>
      `<option value="${level}" ${Number(current.max_clue||0)===level?'selected':''}>${esc(clueLabel(level))}</option>`).join('')}</select>
    <label for="ev-origin-${esc(prefix)}">Origen</label>
    <input id="ev-origin-${esc(prefix)}" maxlength="120" value="${esc(current.origin || 'manual')}">
    <label for="ev-note-${esc(prefix)}">Nota</label>
    <textarea id="ev-note-${esc(prefix)}" maxlength="2000">${esc(current.note || '')}</textarea>
    <div class="actions">${button('Guardar','evidence-save',prefix,true)}${button('Cancelar','evidence-cancel',prefix)}</div>
  </div>`;
}
function evidenceRow(card, ev) {
  const id = ev.id || '';
  const occurred = ev.occurred_at ?? ev.date;
  const turn = ev.turn ?? ev.turn_index;
  const sid = ev.session_id ?? ev.session;
  const hasTurn = turn !== null && turn !== undefined && Number.isInteger(Number(turn));
  const link = sid ? (hasTurn
    ? `<a class="turn-link" href="#progress?session=${encodeURIComponent(sid)}&turn=${Number(turn)}">Ver turno ${Number(turn)+1}</a>`
    : `<a class="turn-link" href="#progress?session=${encodeURIComponent(sid)}">Ver sesión</a>`) : '';
  const quote = ev.quote || ev.turn_content || '';
  const status = ev.status === 'pending' ? '<span class="badge badge-pending">Por confirmar</span>'
    : ev.status === 'dismissed' ? '<span class="badge badge-dismissed">Descartada</span>' : '';
  const outcome = ev.outcome === 'achieved' ? 'Objetivo logrado con alternativa'
    : ev.outcome === 'not_recognized' ? 'Necesita repasar'
    : ev.outcome === 'recognized' ? 'Lo recordé' : '';
  return `<li class="evidence-item" data-evidence="${esc(id)}">
    <div class="evidence-head"><strong>${esc(evidenceKindLabel(ev.kind))}</strong>${status}</div>
    <small>${esc(when(occurred))}${ev.task_type ? ' · Tarea: '+esc(ev.task_type) : ''} · ${esc(clueLabel(ev.max_clue))}
      · ${esc(originLabel(ev.origin))}${link ? ' · '+link : ''}</small>
    ${quote ? `<p class="context" lang="en">${esc(quote)}</p>` : ''}
    ${outcome ? `<small>${esc(outcome)}</small>` : ''}
    ${ev.matched_text ? `<small>Alternativa válida: ${esc(ev.matched_text)}</small>` : ''}
    ${ev.note ? `<p class="evidence-note">${esc(ev.note)}</p>` : ''}
    <div class="actions">
      ${ev.status === 'pending' || ev.status === 'dismissed' ? button('Confirmar','evidence-confirm',id) : ''}
      ${button('Editar','evidence-edit',id)}
      ${button('Eliminar','evidence-delete',id)}
    </div>
    ${editingEvidence === id ? evidenceEditor(card, ev) : ''}
  </li>`;
}
function evidenceTimeline(card) {
  const records = Array.isArray(card.evidence) ? card.evidence : [];
  if (!records.length) return '<p class="sub">Sin evidencias todavía. Los usos y el nivel heredados se conservan sin inventar ejemplos.</p>';
  return `<ol class="evidence-timeline">${records.map(ev=>evidenceRow(card,ev)).join('')}</ol>`;
}
const recurringStatusLabels = {recurring:'Se repite', fading:'Ha dejado de aparecer', new:'Aparece ahora',
  absent:'Sin apariciones recientes', insufficient_evidence:'Falta evidencia'};
const recurringFamilyLabels = {grammar:'Gramática', lexical:'Selección léxica',
  discourse:'Recursos discursivos', other:'Otros patrones'};
const countWord = (n, one, many) => `${n} ${Number(n) === 1 ? one : many}`;
function recurringHash(params = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '' && value !== 'all') query.set(key, value);
  }
  const text = query.toString();
  return '#library' + (text ? '?' + text : '');
}
function recurringParams() {
  const params = hashParams();
  return {
    family: params.get('family') || 'all',
    pattern: params.get('pattern') || '',
    kind: params.get('kind') || 'error',
    window: params.get('window') || ''
  };
}
function recurringBackHash() {
  const current = recurringParams();
  return recurringHash({
    family: current.family, pattern: current.pattern,
    kind: current.pattern ? current.kind : '', window: current.window
  });
}
function recurringTurnHref(occ, back) {
  const query = new URLSearchParams();
  if (occ.session_id) query.set('session', occ.session_id);
  if (occ.turn !== null && occ.turn !== undefined) query.set('turn', String(occ.turn));
  if (back) query.set('back', back);
  return '#progress?' + query.toString();
}
function recurringGroupCard(group, kind, current) {
  const detailHref = recurringHash({
    family: current.family, pattern: group.key,
    kind: kind === 'suggestion' ? 'suggestion' : 'error', window: current.window
  });
  const status = recurringStatusLabels[group.status] || group.status || '';
  const examples = Array.isArray(group.examples) ? group.examples : [];
  const first = examples[0];
  return `<article class="card recurring-group" data-pattern="${esc(group.key)}" data-kind="${esc(kind)}">
    <div class="recurring-head">
      <div>${tag(kind === 'suggestion' ? 'Sugerencia de estilo' : 'Error')}
        <span class="badge">${esc(recurringFamilyLabels[group.family] || group.family_label || group.family)}</span></div>
      <span class="badge badge-${esc(group.status || '')}">${esc(status)}</span>
    </div>
    <h3>${esc(group.label || group.pattern || 'Sin patrón')}</h3>
    <p><b>${countWord(group.occurrences, 'aparición', 'apariciones')}</b> en <b>${countWord(group.sessions, 'sesión', 'sesiones')}</b>${group.days ? ' · '+countWord(group.days, 'día', 'días') : ''}</p>
    ${kind === 'suggestion' ? '<p class="sub">Mejora opcional: no cuenta como error ni suma al recuento de errores.</p>' : ''}
    ${group.insufficient_evidence
      ? `<p class="observation-warning" role="status">${esc(group.message || 'Falta evidencia para comparar ventanas.')}</p>`
      : `<small>Ventanas: ${countWord(group.recent_occurrences, 'reciente', 'recientes')} (${countWord(group.recent_sessions, 'sesión', 'sesiones')}) · ${countWord(group.previous_occurrences, 'anterior', 'anteriores')} (${countWord(group.previous_sessions, 'sesión', 'sesiones')})</small>`}
    ${first ? `<p class="recurring-example"><span class="context" lang="en">${esc(first.quote)}</span> → <strong lang="en">${esc(first.better)}</strong></p>` : ''}
    <div class="actions"><a class="button" href="${esc(detailHref)}">Abrir patrón y citas</a></div>
  </article>`;
}
function recurringDetail(group, kind, backHash) {
  const current = recurringParams();
  const blocks = Array.isArray(group.by_session) ? group.by_session : [];
  const closeHref = recurringHash({family: current.family, window: current.window});
  return `<section class="card recurring-detail" id="recurring-detail">
    <div class="recurring-head">
      <div>${tag(kind === 'suggestion' ? 'Sugerencia de estilo' : 'Error repetido')}
        <span class="badge">${esc(recurringFamilyLabels[group.family] || group.family_label || group.family)}</span></div>
      <a class="sub" href="${esc(closeHref)}">Cerrar detalle</a>
    </div>
    <h3>${esc(group.label || group.pattern || 'Sin patrón')}</h3>
    <p><b>${countWord(group.occurrences, 'aparición', 'apariciones')}</b> en <b>${countWord(group.sessions, 'sesión', 'sesiones')}</b> · ${countWord(group.days, 'día', 'días')}</p>
    ${group.insufficient_evidence ? `<p class="observation-warning" role="status">${esc(group.message || 'Falta evidencia para comparar ventanas.')}</p>` : ''}
    ${blocks.map(block => `<div class="recurring-session">
      <h4>${esc(when(block.occurred_at))} · ${esc(block.session_title || block.session_id || 'Sesión')}
        <small>(${block.occurrences} ${block.occurrences === 1 ? 'cita' : 'citas'})</small></h4>
      <ol class="recurring-citations">${(block.items || []).map(occ => `<li>
        <small>${esc(when(occ.occurred_at))} · Turno ${Number.isInteger(Number(occ.turn)) ? Number(occ.turn) + 1 : '—'} · Evidencia ${esc(String(occ.evidence_id || '').slice(0, 8))}</small>
        <p class="context" lang="en">${esc(occ.quote)}</p>
        ${occ.better ? `<p lang="en"><strong>${esc(occ.better)}</strong></p>` : ''}
        ${occ.why ? `<p class="sub">${esc(occ.why)}</p>` : ''}
        <a class="turn-link" href="${esc(recurringTurnHref(occ, backHash))}">Ver turno de origen</a>
      </li>`).join('')}</ol>
    </div>`).join('') || '<p class="sub">Sin citas.</p>'}
  </section>`;
}
function recurringSummary() {
  const rec = db.recurring;
  if (!rec || typeof rec !== 'object') return '';
  const current = recurringParams();
  const allErrors = Array.isArray(rec.errors) ? rec.errors : [];
  const allSuggestions = Array.isArray(rec.suggestions) ? rec.suggestions : [];
  const errors = allErrors.filter(group => current.family === 'all' || group.family === current.family);
  const suggestions = allSuggestions.filter(group => current.family === 'all' || group.family === current.family);
  const families = Array.isArray(rec.families) ? rec.families : [];
  const backHash = recurringBackHash();
  const pool = current.kind === 'suggestion' ? allSuggestions : allErrors;
  const detailGroup = current.pattern
    ? (pool.find(group => group.key === current.pattern)
      || allErrors.find(group => group.key === current.pattern)) : null;
  const detailKind = current.kind === 'suggestion' ? 'suggestion' : 'error';
  const comparison = rec.comparison || {};
  const sample = rec.sample_size || comparison.sample_size || {};
  const excluded = rec.excluded || {};
  const filterLinks = [`<a class="button${current.family === 'all' ? ' primary' : ''}" href="${esc(recurringHash({window: current.window}))}">Todas</a>`]
    .concat(families.map(family => `<a class="button${current.family === family.key ? ' primary' : ''}" href="${esc(recurringHash({family: family.key, window: current.window}))}">${esc(family.label)} (${family.occurrences || 0})</a>`));
  const excludedTotal = ['discarded', 'recognition_error', 'ambiguous', 'invalid', 'needs_review', 'transcription']
    .reduce((total, key) => total + (Number(excluded[key]) || 0), 0);
  return `<section class="recurring-summary" id="recurring-summary">
    <h2>Dificultades recurrentes</h2>
    <p class="sub">Recuento por patrón estable separado en gramática, selección léxica y recursos discursivos. Cada aparición enlaza con su evidencia y su turno de origen.</p>
    <p class="recurring-sample"><small>Muestra: ${sample.recent ?? 0} sesiones recientes y ${sample.previous ?? 0} anteriores · mínimo ${sample.min ?? 0} por ventana · ventana equivalente de ${comparison.window_sessions ?? 0} sesiones.</small></p>
    ${rec.insufficient_evidence
      ? `<p class="observation-warning" role="status">${esc(rec.message || 'Falta evidencia: muestra insuficiente para comparar ventanas.')}</p>`
      : `<p class="sub">${esc(rec.message || '')}</p>`}
    <div class="actions recurring-filters" role="group" aria-label="Filtrar por familia">${filterLinks.join('')}</div>
    ${detailGroup ? recurringDetail(detailGroup, detailKind, backHash) : ''}
    ${errors.length ? errors.map(group => recurringGroupCard(group, 'error', current)).join('')
      : '<p class="sub">Todavía no hay errores confirmados con citas válidas.</p>'}
    ${excludedTotal ? `<p class="sub">Fuera de errores: ${excluded.discarded || 0} descartadas · ${excluded.recognition_error || 0} fallos de reconocimiento · ${excluded.ambiguous || 0} citas ambiguas · ${excluded.invalid || 0} citas inválidas · ${excluded.needs_review || 0} por revisar · ${excluded.transcription || 0} transcripciones dudosas.</p>` : ''}
    <h2>Sugerencias de estilo</h2>
    <p class="sub">Se mantienen aparte: no son errores confirmados y no suman al recuento de errores.</p>
    ${suggestions.length ? suggestions.map(group => recurringGroupCard(group, 'suggestion', current)).join('')
      : '<p class="sub">Sin sugerencias vigentes.</p>'}
  </section>`;
}
function library() {
  return `<h1>Mi inglés</h1><p>${due().length} repasos pendientes · Recupera cada expresión antes de mirar la respuesta.</p>
    <p class="sub">Cada evidencia guarda fecha, sesión, turno, tipo de tarea, pista máxima y origen. El vencimiento y los datos heredados se muestran aparte.</p>
    ${recurringSummary()}
    <div class="card"><input id="phrase" maxlength="150" aria-label="Expresión" placeholder="Expresión en inglés">
    <input id="cue" maxlength="500" aria-label="Pista" placeholder="Una situación o pista para recordarla">
    <input id="alternatives" maxlength="500" aria-label="Alternativas válidas" placeholder="Alternativas válidas separadas por coma (opcional)">
    ${button('Añadir','add')}</div>
    ${db.cards.map((c,i)=>`<article class="card" data-card="${esc(c.id)}">${tag(c.due<=Date.now()?'Para hoy':'Repaso · '+when(c.due))}
    <h3>${esc(c.phrase)}</h3><p>${esc(c.cue)}</p>
    ${Array.isArray(c.alternatives) && c.alternatives.length ? '<small>Alternativas válidas: '+c.alternatives.map(esc).join(', ')+'</small>' : ''}
    <p class="evidence-summary"><b>Evidencias</b> · ${esc(evidenceSummaryText(c))}</p>
    <small>Vencimiento: ${when(c.due)} · Heredado: ${c.uses || 0} usos y nivel ${c.level || 0} (sin ejemplos inventados)</small>
    <details class="evidence-panel" ${(Array.isArray(c.evidence) && c.evidence.length) || editingEvidence === 'new::'+c.id ? 'open' : ''}>
      <summary>Cronología editable (${Array.isArray(c.evidence) ? c.evidence.length : 0})</summary>
      ${evidenceTimeline(c)}
      ${editingEvidence === 'new::'+c.id ? evidenceEditor(c, null) : ''}
      <div class="actions">${button('Añadir evidencia','evidence-new',c.id)}</div>
    </details>
    <div class="actions">${button('Recuperar de memoria','recall',i)}${button('Editar','edit',i)}${button('Eliminar','remove',i)}</div></article>`).join('')}`;
}
const progressDimensionLabels = {repertoire:'Repertorio', precision:'Precisión', interaction:'Interacción',
  coherence:'Coherencia', fluency:'Fluidez'};
const progressPeriodOptions = [['all','Todo'],['7d','7 días'],['30d','30 días'],['90d','90 días']];
const progressModalityOptions = [['all','Todas'],['spoken','Oral'],['written','Escrita']];
function progressFilters() {
  const params = hashParams();
  return {
    period: params.get('period') || 'all',
    modality: params.get('modality') || 'all',
    task_type: params.get('task_type') || 'all',
    window: params.get('window') || '',
    min_sample: params.get('min_sample') || ''
  };
}
function progressFilterKey(filters = progressFilters()) {
  return [filters.period || 'all', filters.modality || 'all', filters.task_type || 'all',
    filters.window || '', filters.min_sample || ''].join('|');
}
function progressFilterHash(overrides = {}) {
  const current = progressFilters();
  const merged = {...current, ...overrides};
  const query = new URLSearchParams();
  if (merged.period && merged.period !== 'all') query.set('period', merged.period);
  if (merged.modality && merged.modality !== 'all') query.set('modality', merged.modality);
  if (merged.task_type && merged.task_type !== 'all') query.set('task_type', merged.task_type);
  if (merged.window) query.set('window', merged.window);
  if (merged.min_sample) query.set('min_sample', merged.min_sample);
  const text = query.toString();
  return '#progress' + (text ? '?' + text : '');
}
function progressQueryString() {
  const filters = progressFilters();
  const query = new URLSearchParams();
  if (filters.period && filters.period !== 'all') query.set('period', filters.period);
  if (filters.modality && filters.modality !== 'all') query.set('modality', filters.modality);
  if (filters.task_type && filters.task_type !== 'all') query.set('task_type', filters.task_type);
  if (filters.window) query.set('window', filters.window);
  if (filters.min_sample) query.set('min_sample', filters.min_sample);
  return query.toString();
}
function progressExampleHref(example, dimension) {
  const filters = progressFilters();
  const query = new URLSearchParams();
  if (filters.period && filters.period !== 'all') query.set('period', filters.period);
  if (filters.modality && filters.modality !== 'all') query.set('modality', filters.modality);
  if (filters.task_type && filters.task_type !== 'all') query.set('task_type', filters.task_type);
  if (filters.window) query.set('window', filters.window);
  if (filters.min_sample) query.set('min_sample', filters.min_sample);
  const sid = example.session_id ?? example.session;
  if (sid) query.set('session', sid);
  if (example.turn !== null && example.turn !== undefined) query.set('turn', String(example.turn));
  const evidenceId = example.evidence_id || example.observation_id || example.id;
  if (evidenceId) query.set('evidence', evidenceId);
  if (dimension) query.set('dimension', dimension);
  query.set('back', progressFilterHash());
  return '#progress?' + query.toString();
}
function formatRate(value) {
  return Number.isFinite(Number(value)) ? Number(value).toFixed(2).replace(/\.00$/, '') : '—';
}
const speechQualityLabels = {
  silence: 'audio sin señal', truncated: 'audio truncado', empty_text: 'texto vacío',
  zero_duration: 'duración cero', insufficient: 'muestra demasiado corta',
  unreadable: 'audio no legible'
};
function speechQualityLabel(value) {
  return speechQualityLabels[value] || value || 'calidad insuficiente';
}
function speechSummaryText(speech) {
  if (!speech || typeof speech !== 'object') return '';
  const valid = speech.valid === true || speech.valid === 1;
  if (!valid || (speech.quality && speech.quality !== 'ok')) {
    return 'Audio sin muestra válida: ' + speechQualityLabel(speech.quality);
  }
  const bits = [];
  if (Number.isFinite(Number(speech.word_count))) bits.push(Number(speech.word_count) + ' palabras');
  if (Number.isFinite(Number(speech.useful_duration_s))) {
    bits.push(formatRate(speech.useful_duration_s) + ' s útiles');
  }
  bits.push(formatRate(speech.words_per_minute) + ' palabras/min');
  bits.push('articulación ' + formatRate(speech.articulation_rate) + ' palabras/min');
  bits.push(Number(speech.pause_count || 0) + ' pausa(s)');
  if (Number.isFinite(Number(speech.pause_duration_s))) {
    bits.push(formatRate(speech.pause_duration_s) + ' s de pausa');
  }
  return bits.join(' · ');
}
function progressExampleLabel(example) {
  const bits = [];
  if (example.date) bits.push(example.date);
  if (example.session_title) bits.push(example.session_title);
  if (Number.isInteger(Number(example.turn))) bits.push('Turno ' + (Number(example.turn) + 1));
  if (example.task_type && example.task_type !== example.kind) bits.push(example.task_type);
  if (example.kind && example.source !== 'speech_measurement') bits.push(evidenceKindLabel(example.kind));
  if (example.marker) bits.push('Marcador: ' + example.marker);
  if (example.source === 'speech_measurement') {
    bits.push(formatRate(example.useful_duration_s) + ' s útiles');
    bits.push(formatRate(example.words_per_minute) + ' palabras/min');
    bits.push(Number(example.pause_count || 0) + ' pausa(s)');
  }
  return bits.join(' · ');
}
function progressExamplesHTML(dimension) {
  const examples = Array.isArray(dimension.examples) ? dimension.examples : [];
  if (!examples.length) return '<p class="sub">Sin ejemplos observados en esta muestra.</p>';
  return '<ul class="progress-examples">' + examples.map(example => {
    const label = progressExampleLabel(example);
    const quote = example.quote || example.original || example.content || '';
    const better = example.better || '';
    const why = example.why || '';
    const phrase = example.phrase && example.phrase !== quote ? example.phrase : '';
    const speechLine = example.source === 'speech_measurement'
      ? '<small class="progress-example-speech">' + esc(speechSummaryText(example)) + '</small>' : '';
    return '<li data-evidence="' + esc(example.evidence_id || example.id || '') + '">' +
      (label ? '<small>' + esc(label) + '</small>' : '') +
      speechLine +
      (phrase ? '<p><b>' + esc(phrase) + '</b></p>' : '') +
      (quote ? '<p class="context" lang="en">' + esc(quote) + '</p>' : '') +
      (better ? '<p lang="en"><strong>' + esc(better) + '</strong></p>' : '') +
      (why ? '<p class="sub">' + esc(why) + '</p>' : '') +
      '<a class="turn-link" href="' + esc(progressExampleHref(example, dimension.key)) + '">Abrir evidencia</a></li>';
  }).join('') + '</ul>';
}
function progressFluencyGroups(dimension) {
  const taskRows = Array.isArray(dimension.task_type_comparisons)
    ? dimension.task_type_comparisons
    : Object.values(dimension.by_task_type || {});
  const modalityRows = Array.isArray(dimension.modality_comparisons)
    ? dimension.modality_comparisons
    : Object.values(dimension.by_modality || {});
  if (!taskRows.length && !modalityRows.length) return '';
  const rowLine = (row, task) => {
    const sample = row.fluency_sample_size || row.sample_size || {};
    const dates = row.from ? (row.from + (row.to && row.to !== row.from ? '–' + row.to : '')) : 'sin fecha';
    const label = task ? (row.task_type || row.label) : (row.label || row.modality);
    return '<li><b>' + esc(label || '—') + '</b> · ' +
      esc(formatRate(row.words_per_minute)) + ' palabras/min · ' +
      esc(String(row.pause_count ?? 0)) + ' pausa(s) (' + esc(formatRate(row.pause_duration_s ?? 0)) + ' s) · ' +
      esc(String(sample.turns ?? row.acoustic_sample_count ?? 0)) + ' turno(s) en ' +
      esc(String(sample.sessions ?? row.sessions ?? 0)) + ' sesión(es) · ' +
      esc(dates) + '</li>';
  };
  return '<div class="progress-fluency-groups"><h4>Comparación por tipo de tarea y modalidad</h4>' +
    (taskRows.length ? '<p><small><b>Por tipo de tarea</b></small></p><ul>' +
      taskRows.map(row => rowLine(row, true)).join('') + '</ul>' : '') +
    (modalityRows.length ? '<p><small><b>Por modalidad</b></small></p><ul>' +
      modalityRows.map(row => rowLine(row, false)).join('') + '</ul>' : '') +
    '</div>';
}
function progressDimensionCard(dimension) {
  const key = dimension.key || '';
  const comparison = dimension.comparison || {};
  const recent = comparison.recent || dimension.recent || {};
  const previous = comparison.previous || dimension.previous || {};
  const trend = dimension.trend || {};
  const qualitative = dimension.qualitative || {};
  const period = dimension.period || {};
  const count = dimension.count ?? dimension.numerator;
  const denominator = dimension.denominator;
  const noAudio = key === 'fluency' && !dimension.audio_available;
  let lines = '';
  if (count !== null && count !== undefined) {
    lines += '<p class="progress-count"><b>Conteo observado:</b> ' + esc(String(count)) +
      ' ' + esc(dimension.count_label || '') + '</p>';
  }
  if (noAudio) {
    lines += '<p class="observation-warning progress-abstain" role="status">Sin muestra acústica: no se puntúa la fluidez sin audio. Una práctica escrita no cuenta como muestra acústica.</p>';
  } else if (denominator !== null && denominator !== undefined) {
    lines += '<p class="progress-denominator"><b>Denominador:</b> ' + esc(String(denominator)) +
      ' ' + esc(dimension.denominator_label || '') + ' · <b>Tasa:</b> ' +
      esc(formatRate(dimension.rate)) + ' ' + esc(dimension.rate_label || '') + '</p>';
  }
  if (key === 'fluency' && !noAudio) {
    const speed = dimension.speed || {};
    const continuity = dimension.continuity || {};
    const sample = dimension.fluency_sample_size || dimension.measurement_sample_size || {};
    const dates = dimension.from ? (dimension.from + (dimension.to && dimension.to !== dimension.from ? '–' + dimension.to : '')) : '—';
    const units = dimension.units || {};
    lines += '<div class="progress-fluency-split">' +
      '<p class="progress-speed"><b>Velocidad</b> (palabras/minuto): <b>Palabras/min:</b> ' +
        esc(formatRate(dimension.words_per_minute)) + ' <small>(denominador: ' +
        esc(formatRate(dimension.denominators_s?.words_per_minute ?? 0)) + ' s útiles)</small> · ' +
        '<b>Articulación:</b> ' + esc(formatRate(dimension.articulation_rate)) +
        ' <small>(denominador: ' + esc(String(dimension.articulation_denominator_s ?? 0)) +
        ' s de habla)</small>. <small>' + esc(speed.note || 'Una velocidad alta no equivale a C1.') + '</small></p>' +
      '<p class="progress-continuity"><b>Continuidad</b> (segundos): <b>Pausas:</b> ' +
        esc(String(dimension.pause_count ?? 0)) + ' (' + esc(formatRate(dimension.pause_duration_s ?? 0)) + ' s) · ' +
        '<b>Segmentos:</b> ' + esc(String(dimension.segment_count ?? 0)) + ' · ' +
        '<b>Duración media de segmento:</b> ' + esc(formatRate(dimension.mean_segment_duration_s)) + ' s · ' +
        '<b>Proporción de habla:</b> ' + esc(formatRate(dimension.speech_ratio)) + '. <small>' +
        esc(continuity.note || 'Una pausa no demuestra un bloqueo.') + '</small></p>' +
      '<p class="progress-fluency-meta"><small><b>Unidades:</b> ' +
        esc(units.rate_label || 'palabras/minuto') + ' y ' + esc(units.duration_label || 'segundos') +
        ' · <b>Fecha:</b> ' + esc(dates) +
        ' · <b>Duración:</b> ' + esc(formatRate(dimension.useful_duration_s ?? 0)) + ' s útiles / ' +
        esc(formatRate(dimension.speech_duration_s ?? 0)) + ' s de habla' +
        ' · <b>Tamaño de muestra:</b> ' + esc(String(sample.turns ?? dimension.acoustic_sample_count ?? 0)) +
        ' turno(s) en ' + esc(String(sample.sessions ?? dimension.sessions ?? 0)) + ' sesión(es), ' +
        esc(String(sample.words ?? dimension.word_count ?? 0)) + ' palabras.</small></p>' +
      '</div>';
    const uncertainty = dimension.uncertainty || {};
    if (uncertainty.note) {
      lines += '<p class="progress-uncertainty"><small><b>Incertidumbre:</b> ' +
        esc(uncertainty.note) + (Array.isArray(uncertainty.reasons) && uncertainty.reasons.length
          ? ' (' + esc(uncertainty.reasons.join(', ')) + ')' : '') + '</small></p>';
    }
    lines += progressFluencyGroups(dimension);
  }
  if (key === 'fluency') {
    const missing = dimension.missing_acoustic || {};
    if (missing.count) {
      lines += '<p class="observation-warning progress-missing-acoustic" role="status">' +
        esc(missing.message || 'Faltan datos acústicos para comparar.') + '</p>';
    }
    const excluded = dimension.excluded || {};
    const excludedBits = [];
    if (excluded.written_turns) excludedBits.push(excluded.written_turns + ' escrito(s)');
    if (excluded.invalid_speech_turns) excludedBits.push(excluded.invalid_speech_turns + ' con audio insuficiente');
    if (excluded.interlocutor_turns) excludedBits.push(excluded.interlocutor_turns + ' del interlocutor');
    if (excluded.discarded_turns) excludedBits.push(excluded.discarded_turns + ' deshecho(s)');
    if (excludedBits.length) {
      lines += '<p class="progress-fluency-excluded"><small><b>Fuera de la muestra acústica:</b> ' +
        esc(excludedBits.join(' · ')) + '.</small></p>';
    }
  }
  if (key === 'interaction') {
    lines += '<p><small>Palabras del alumno: ' + esc(String(dimension.learner_words ?? 0)) +
      ' · Preguntas: ' + esc(String(dimension.questions ?? 0)) +
      ' · Palabras por turno: ' + esc(formatRate(dimension.words_per_turn)) + '.</small></p>';
  }
  if (key === 'precision') {
    lines += '<p><small>Sugerencias de estilo aparte: ' + esc(String(dimension.suggestions ?? 0)) + '.</small></p>';
  }
  if (key === 'coherence') {
    lines += '<p><small>Marcadores observados: ' + esc(String(dimension.marker_count ?? 0)) +
      ' · Tasa de marcadores: ' + esc(formatRate(dimension.marker_rate)) + ' por 100 palabras del alumno.</small></p>';
  }
  if (key === 'repertoire') {
    lines += '<p><small>Evidencias confirmadas: ' + esc(String(dimension.evidence_count ?? 0)) +
      ' · Pendientes: ' + esc(String(dimension.pending_evidence ?? 0)) + '.</small></p>';
  }
  let windowBlock = '';
  if (comparison.sufficient) {
    windowBlock = '<p class="progress-trend"><small>Ventana reciente: ' +
      esc(String(recent.count ?? '—')) + ' / ' + esc(String(recent.denominator ?? '—')) +
      ' (' + esc(formatRate(recent.rate)) + ') · Ventana anterior: ' +
      esc(String(previous.count ?? '—')) + ' / ' + esc(String(previous.denominator ?? '—')) +
      ' (' + esc(formatRate(previous.rate)) + ') · ' + esc(trend.label || '') + '.</small></p>';
  } else if (dimension.status === 'single_session') {
    windowBlock = '<p class="sub progress-no-trend">Una sola sesión: hay ejemplos, sin tendencia inventada.</p>';
  } else if (!noAudio) {
    windowBlock = '<p class="observation-warning progress-insufficient" role="status">' +
      esc(dimension.message || 'Datos insuficientes para comparar ventanas.') + '</p>';
  }
  const modalities = Array.isArray(dimension.modalities_present) && dimension.modalities_present.length > 1
    ? ' · Modalidades en la muestra: ' + dimension.modalities_present.join(', ') : '';
  const meta = '<small class="progress-meta">Periodo: ' + esc(period.label || '') +
    ' · Modalidad: ' + esc(dimension.modality_label || '') +
    ' · Tipo de tarea: ' + esc(dimension.task_type_label || 'Todas') +
    ' · Sesiones: ' + esc(String(dimension.sessions ?? 0)) +
    ' · Revisiones: ' + esc(String(dimension.reviews ?? 0)) + esc(modalities) + '</small>';
  const libraryLink = key === 'repertoire'
    ? '<p><a class="turn-link" href="#library">Ver evidencias en Mi inglés</a></p>'
    : (key === 'precision' || key === 'coherence'
      ? '<p><a class="turn-link" href="#library">Ver patrones recurrentes en Mi inglés</a></p>' : '');
  const qualitativeHtml = qualitative.available && Array.isArray(qualitative.items)
    ? '<div class="progress-qualitative"><h4>Lectura cualitativa de Sam (separada del conteo)</h4>' +
      '<p class="sub">' + esc(qualitative.note || '') + '</p><ul>' +
      qualitative.items.map(item => '<li>' +
        (item.date ? '<small>' + esc(item.date) + '</small> ' : '') +
        [item.strength, item.focus, item.next].filter(Boolean).map(esc).join(' · ') +
        '</li>').join('') + '</ul></div>'
    : '';
  return '<article class="card progress-dim progress-' + esc(key) + '" data-dimension="' + esc(key) + '">' +
    '<div class="progress-dim-head"><h3>' + esc(dimension.label || progressDimensionLabels[key] || key) + '</h3>' +
    '<span class="badge">' + esc(dimension.insufficient_data ? 'Datos insuficientes' : (trend.available ? 'Comparable' : 'Sin tendencia')) + '</span></div>' +
    '<p class="sub">' + esc(dimension.description || '') + '</p>' +
    meta + lines + windowBlock +
    '<div class="progress-examples-block"><h4>Ejemplos</h4>' + progressExamplesHTML(dimension) + '</div>' +
    libraryLink + qualitativeHtml +
    '<p class="progress-limits"><small><b>Límites:</b> ' + esc(dimension.limits || '') + '</small></p>' +
    '</article>';
}
function progressFindExample(doc, evidenceId, sessionId, turn) {
  const pool = [];
  for (const dimension of doc?.dimensions || []) {
    pool.push(...(dimension.examples || []));
    pool.push(...(dimension.observed?.examples || []));
    pool.push(...(dimension.recent?.examples || []));
    pool.push(...(dimension.previous?.examples || []));
  }
  pool.push(...(doc?.examples || []));
  for (const card of db.cards || []) if (Array.isArray(card.evidence)) pool.push(...card.evidence);
  for (const review of db.history || []) pool.push(...(review.observations || []));
  const normalized = pool.map(item => ({
    ...item,
    evidence_id: item.evidence_id || item.observation_id || item.id,
    session_id: item.session_id || item.session,
    quote: item.quote || item.original || item.content || item.turn_content || '',
    better: item.better || '',
    why: item.why || item.note || ''
  }));
  let match = null;
  if (evidenceId) {
    match = normalized.find(item => item.evidence_id === evidenceId ||
      item.id === evidenceId || item.observation_id === evidenceId) || null;
  }
  if (!match && sessionId) {
    match = normalized.find(item => String(item.session_id || '') === String(sessionId) &&
      (turn === null || turn === '' || String(item.turn ?? '') === String(turn))) || null;
  }
  return match;
}
function progressEvidenceDetail(doc) {
  const params = hashParams();
  const evidenceId = params.get('evidence');
  if (!evidenceId) return '';
  const sessionId = params.get('session');
  const turn = params.get('turn');
  const item = progressFindExample(doc, evidenceId, sessionId, turn);
  const back = params.get('back');
  const fallback = progressFilterHash();
  const backHref = typeof back === 'string' && /^#(?:progress|library)(?:\?.*)?$/.test(back)
    ? back : fallback;
  const backLabel = backHref.startsWith('#library') ? 'Volver al mismo filtro' : 'Volver al periodo seleccionado';
  const header = '<div class="actions progress-back"><a class="button" href="' + esc(backHref) + '">' +
    esc(backLabel) + '</a></div>';
  if (!item) {
    return '<section class="card progress-evidence-detail" id="progress-evidence-detail">' + header +
      '<h3>Evidencia</h3><p class="sub">No se encontró la evidencia en esta muestra; vuelve al periodo seleccionado.</p>' +
      '<p class="sub">Periodo conservado: ' + esc((doc?.period?.label) || '') + '.</p></section>';
  }
  const label = progressExampleLabel(item);
  const quote = item.quote || item.original || item.content || '';
  const better = item.better || '';
  const why = item.why || '';
  const phrase = item.phrase || item.expression || '';
  const isSpeech = item.source === 'speech_measurement';
  const speechDetail = isSpeech ? (
    '<div class="progress-evidence-speech">' +
    '<p><small><b>Audio (medición local)</b> · ' + esc(speechSummaryText(item)) + '</small></p>' +
    '<p><small><b>Fecha:</b> ' + esc(item.date || '—') +
      ' · <b>Tipo de tarea:</b> ' + esc(item.task_type || item.kind || '—') +
      ' · <b>Modalidad:</b> ' + esc(item.modality || '—') +
      ' · <b>Turno:</b> ' + esc(Number.isInteger(Number(item.turn)) ? String(Number(item.turn) + 1) : '—') +
      ' · <b>Calidad:</b> ' + esc(speechQualityLabel(item.quality)) +
      ' · <b>Versión:</b> ' + esc(String(item.algorithm_version ?? '—')) + '</small></p>' +
    '<p><small><b>Texto aceptado (numerador):</b> ' + esc(String(item.word_count ?? 0)) +
      ' palabras · <b>Denominador útil:</b> ' + esc(formatRate(item.useful_duration_s ?? 0)) +
      ' s · <b>Denominador de habla:</b> ' + esc(formatRate(item.speech_duration_s ?? 0)) + ' s</small></p>' +
    '<p><small>El texto actualiza el numerador; los silencios y duraciones vienen del audio. ' +
      'Una pausa no demuestra un bloqueo y la velocidad no es una calificación de C1.</small></p>' +
    '</div>'
  ) : '';
  return '<section class="card progress-evidence-detail" id="progress-evidence-detail">' + header +
    '<h3>Evidencia</h3>' +
    (label ? '<small>' + esc(label) + '</small>' : '') +
    speechDetail +
    (phrase ? '<p><small>Expresión</small></p><p lang="en"><strong>' + esc(phrase) + '</strong></p>' : '') +
    (quote ? '<p><small>Lo que dijiste o se citó</small></p><p class="context" lang="en">' + esc(quote) + '</p>' : '') +
    (better ? '<p><small>Propuesta</small></p><p lang="en"><strong>' + esc(better) + '</strong></p>' : '') +
    (why ? '<p>' + esc(why) + '</p>' : '') +
    (item.kind && !isSpeech ? '<p><small>Tipo: ' + esc(evidenceKindLabel(item.kind)) + ' · ' + esc(originLabel(item.origin)) + '</small></p>' : '') +
    '<p class="sub">Abrir una evidencia no cambia el periodo, la modalidad ni el tipo de tarea seleccionados.</p>' +
    '</section>';
}
const oralStatusLabels = {
  not_started: 'Sin empezar', in_progress: 'En curso', paused: 'En pausa',
  failed: 'Evaluador interrumpido', completed: 'Completada', skipped: 'Omitida'
};
const oralTaskStatusLabels = {
  pending: 'Pendiente', answered: 'Muestra guardada', evaluated: 'Evaluada',
  skipped: 'Omitida', failed: 'Falló'
};
const oralComparisonLabels = {
  progress: 'Avance', regression: 'Retroceso', stable: 'Sin cambio',
  contradictory_evidence: 'Evidencia contradictoria',
  not_comparable: 'Sin comparabilidad',
  insufficient_evidence: 'Muestra insuficiente', incomplete: 'Incompleta'
};
function oralHistoryEntries(doc) {
  return Array.isArray(doc?.history) ? doc.history : [];
}
function oralTaskTitle(doc, key) {
  const sources = [doc, ...oralHistoryEntries(doc)];
  for (const source of sources) {
    const tasks = Array.isArray(source?.tasks) ? source.tasks : [];
    const task = tasks.find(item => item.key === key || item.id === key || item.task_id === key)
      || tasks.find(item => item.function === key || item.task_type === key);
    if (task?.title) return task.title;
  }
  return key || '';
}
function oralFindSample(doc, sampleId, evaluationId = '') {
  if (!sampleId) return null;
  const containers = [];
  if (doc && typeof doc === 'object') containers.push({entry: doc, id: doc.id});
  for (const entry of oralHistoryEntries(doc)) containers.push({entry, id: entry.id});
  for (const container of containers) {
    if (evaluationId && container.id !== evaluationId) continue;
    const tasks = Array.isArray(container.entry?.tasks) ? container.entry.tasks : [];
    for (const task of tasks) {
      const sample = task?.sample;
      if (sample && (sample.sample_id === sampleId || sample.id === sampleId)) {
        return {task, sample, evaluation: container.entry};
      }
    }
  }
  return null;
}
function oralSampleHref(sample, evaluationId = '') {
  const sid = sample?.sample_id || sample?.id;
  if (!sid) return '#progress';
  const query = new URLSearchParams();
  query.set('oral_sample', sid);
  const evalId = evaluationId || sample?.evaluation_id || '';
  if (evalId) query.set('oral_eval', evalId);
  query.set('back', '#progress');
  return '#progress?' + query.toString();
}
function oralSampleLink(sample, label = 'Ver muestra', evaluationId = '') {
  const sid = sample?.sample_id || sample?.id;
  if (!sid) return '';
  return '<a class="turn-link oral-sample-link" href="' + esc(oralSampleHref(sample, evaluationId)) + '">' + esc(label) + '</a>';
}
function oralQuoteHtml(item) {
  const sample = item.sample || item || {};
  const quote = sample.quote || item.quote || '';
  const evalId = sample.evaluation_id || item.evaluation_id || '';
  const title = sample.task_title || oralTaskTitle(db.oralReference, sample.task_id || item.task_id);
  const bits = [title, sample.sample_id || sample.id].filter(Boolean).map(esc).join(' · ');
  return '<blockquote class="oral-quote" lang="en">' + esc(quote) + '</blockquote>' +
    '<small>Muestra: ' + bits + ' · ' + oralSampleLink(sample, 'Ver muestra', evalId) + '</small>';
}
function oralConfidenceText(conf) {
  if (!conf) return 'Sin muestra';
  const label = conf.label || conf.level || 'Sin muestra';
  const reasons = Array.isArray(conf.reasons) ? conf.reasons.join(' ') : '';
  return label + (reasons ? ' — ' + reasons : '');
}
function oralSpeechMetricsText(metrics) {
  if (!metrics) return '';
  const bits = [];
  if (metrics.samples !== undefined) bits.push(String(metrics.samples) + ' medición(es)');
  if (Number.isFinite(Number(metrics.word_count))) bits.push(String(metrics.word_count) + ' palabras');
  if (Number.isFinite(Number(metrics.useful_duration_s))) bits.push(formatRate(metrics.useful_duration_s) + ' s útiles');
  if (Number.isFinite(Number(metrics.words_per_minute))) bits.push(formatRate(metrics.words_per_minute) + ' palabras/min');
  if (Number.isFinite(Number(metrics.articulation_rate))) bits.push('articulación ' + formatRate(metrics.articulation_rate) + ' palabras/min');
  if (Number.isFinite(Number(metrics.pause_count))) bits.push(String(metrics.pause_count) + ' pausa(s)');
  if (Number.isFinite(Number(metrics.pause_duration_s))) bits.push(formatRate(metrics.pause_duration_s) + ' s de pausa');
  return bits.join(' · ');
}
function oralDimensionCard(dim) {
  const key = dim.key || dim.dimension || '';
  const level = dim.cefr_level || dim.level || null;
  const fluencyUnmeasured = key === 'fluency' && !dim.sample && !dim.metrics;
  const badge = level || (fluencyUnmeasured ? 'Sin medir' : 'Sin nivel');
  const judgments = Array.isArray(dim.judgments) ? dim.judgments : [];
  const judgmentHtml = judgments.length
    ? '<ul class="oral-judgments">' + judgments.map(j =>
        '<li><p>' + esc(j.statement || '') + (j.level ? ' <span class="badge">' + esc(j.level) + '</span>' : '') + '</p>' + oralQuoteHtml(j) + '</li>').join('') + '</ul>'
    : '<p class="sub">Sin juicios visibles para esta dimensión.</p>';
  const indicators = Array.isArray(dim.indicators) && dim.indicators.length
    ? '<p class="oral-indicators"><small><b>Indicadores observables:</b> ' + dim.indicators.map(esc).join('; ') + '</small></p>' : '';
  const metricsLine = dim.metrics
    ? '<p class="oral-metrics"><small><b>Métricas acústicas locales (RF-34/M8B):</b> ' + esc(oralSpeechMetricsText(dim.metrics)) + '. <b>Bloqueo inferido:</b> ' + (dim.metrics.blockage_inferred ? 'sí' : 'no') + ' · <b>Equivalente C1:</b> ' + (dim.metrics.c1_equivalent ?? 'no se asigna') + '.</small></p>'
    : '';
  const unmeasured = fluencyUnmeasured
    ? '<p class="observation-warning oral-fluency-unmeasured" role="status">Fluidez oral sin medir: una respuesta escrita o sin medición acústica local válida no aporta muestra de fluidez oral. No se infiere del texto.</p>'
    : '';
  const sampleLine = dim.sample
    ? '<p class="oral-dimension-sample"><small><b>Muestra:</b> ' + esc(dim.sample.task_title || oralTaskTitle(db.oralReference, dim.sample.task_id)) + ' · ' + esc(dim.sample.sample_id || '') + ' · ' + oralSampleLink(dim.sample, 'Ver muestra', dim.sample.evaluation_id) + '</small></p>' : '';
  return '<article class="card oral-dim" data-dimension="' + esc(key) + '" data-level="' + esc(level || '') + '">' +
    '<div class="oral-dim-head"><h4>' + esc(dim.label || key) + '</h4><span class="badge">' + esc(badge) + '</span></div>' +
    (dim.cefr_descriptor ? '<p class="sub">' + esc(dim.cefr_descriptor) + '</p>' : '') +
    '<p class="oral-confidence"><small><b>Confianza:</b> ' + esc(oralConfidenceText(dim.confidence)) + '</small></p>' +
    metricsLine + unmeasured + sampleLine + indicators + judgmentHtml +
    (dim.limits ? '<p class="oral-dim-limits"><small><b>Límites:</b> ' + esc(dim.limits) + '</small></p>' : '') +
    '</article>';
}
function oralRubricDetails(doc) {
  const rubric = doc?.rubric;
  if (!rubric || !Array.isArray(rubric.dimensions)) return '';
  const rows = rubric.dimensions.map(dim => {
    const b2 = dim.b2 || {};
    const c1 = dim.c1 || {};
    return '<li><b>' + esc(dim.label || dim.key) + '</b>' +
      '<p><small><b>B2:</b> ' + esc(b2.descriptor || '') + ' · <i>Observable:</i> ' + esc((b2.observable || []).join('; ')) + '</small></p>' +
      '<p><small><b>C1:</b> ' + esc(c1.descriptor || '') + ' · <i>Observable:</i> ' + esc((c1.observable || []).join('; ')) + '</small></p>' +
      '<p><small><b>Límite:</b> ' + esc(dim.limits || '') + '</small></p></li>';
  }).join('');
  return '<details class="oral-rubric"><summary>Rúbrica e indicadores B2/C1 (tabla 3 del MCER)</summary>' +
    '<p class="sub">' + esc(rubric.source || '') + ' · Versión: ' + esc(rubric.version || doc.rubric_version || '') + '</p>' +
    '<ul class="oral-rubric-list">' + rows + '</ul>' +
    '<p class="sub">' + esc((rubric.limits || []).join(' ')) + '</p></details>';
}
function oralTaskList(doc, evaluationId = '') {
  const tasks = Array.isArray(doc.tasks) ? doc.tasks : [];
  if (!tasks.length) return '';
  const evalId = evaluationId || doc.id || '';
  return '<ul class="oral-task-list">' + tasks.map(task => {
    const sample = task.sample && typeof task.sample === 'object' ? task.sample : null;
    const meta = [];
    if (sample) {
      meta.push(sample.modality === 'spoken' ? 'Respuesta hablada' : 'Respuesta escrita');
      if (sample.aids) meta.push('con ayuda');
      if (Number.isFinite(Number(sample.word_count))) meta.push(String(sample.word_count) + ' palabras');
    }
    const variantBadge = task.unseen
      ? ' <span class="badge oral-unseen-badge">Inédita</span>'
      : (task.variant === 'comparable' ? ' <span class="badge">Comparable</span>' : '');
    return '<li data-task="' + esc(task.key) + '" data-status="' + esc(task.status || '') + '" data-unseen="' + (task.unseen ? 'true' : 'false') + '">' +
      '<div class="oral-task-row"><b>' + esc(task.title || task.key) + '</b> ' +
      '<span class="badge">' + esc(oralTaskStatusLabels[task.status] || task.status || '') + '</span>' + variantBadge +
      (meta.length ? ' <small>' + esc(meta.join(' · ')) + '</small>' : '') + '</div>' +
      (task.objective ? '<small>' + esc(task.objective) + '</small>' : '') +
      (sample ? '<p class="oral-saved-response" lang="en">' + esc(sample.text || task.response || '') + '</p>' +
        '<small>' + oralSampleLink(sample, 'Ver muestra', evalId) + '</small>' +
        (sample.speech?.valid && sample.speech?.quality === 'ok'
          ? '<small class="oral-saved-speech">' + esc(speechSummaryText(sample.speech)) + '</small>' : '') : '') +
      '</li>';
  }).join('') + '</ul>';
}
function oralFeedbackHtml(doc) {
  const items = Array.isArray(doc.feedback) ? doc.feedback : [];
  if (!items.length) return '';
  return '<div class="oral-feedback"><h4>Feedback del evaluador</h4><ul>' +
    items.map(item => '<li><p>' + esc(item.statement || '') + '</p>' + oralQuoteHtml(item) + '</li>').join('') +
    '</ul></div>';
}
function oralSampleDetail(doc) {
  const sid = hashParams().get('oral_sample');
  if (!sid) return '';
  const evalId = hashParams().get('oral_eval') || '';
  const back = hashParams().get('back');
  const backHref = typeof back === 'string' && /^#progress(?:\?.*)?$/.test(back) ? back : '#progress';
  const header = '<div class="actions oral-back"><a class="button" href="' + esc(backHref) + '">Volver</a></div>';
  const found = oralFindSample(doc, sid, evalId);
  if (!found) {
    return '<section class="card oral-sample-detail" id="oral-sample-detail">' + header +
      '<h3>Muestra</h3><p class="sub">No se encontró esa muestra en la evaluación actual.</p></section>';
  }
  const {task, sample, evaluation} = found;
  const speech = sample.speech && sample.speech.valid && sample.speech.quality === 'ok'
    ? '<p><small><b>Medición acústica local:</b> ' + esc(speechSummaryText(sample.speech)) + '</small></p>' : '';
  const evalMeta = evaluation && evaluation.id !== doc.id
    ? '<p><small><b>Evaluación:</b> ' + esc(when(evaluation.evaluated_at || evaluation.created_at)) +
      ' · <b>Rúbrica:</b> ' + esc(evaluation.rubric_version || '') + '</small></p>' : '';
  return '<section class="card oral-sample-detail" id="oral-sample-detail" data-sample-id="' + esc(sid) + '" data-unseen="' + (task.unseen ? 'true' : 'false') + '">' +
    header + '<h3>Muestra · ' + esc(task.title || task.key) + (task.unseen ? ' <span class="badge">Inédita</span>' : '') + '</h3>' +
    evalMeta +
    '<p><small><b>Tarea:</b> ' + esc(task.title || task.key) +
    ' · <b>Modalidad:</b> ' + esc(sample.modality === 'spoken' ? 'hablada' : 'escrita') +
    ' · <b>Ayudas:</b> ' + (sample.aids ? 'sí' : 'no') +
    ' · <b>Palabras:</b> ' + esc(String(sample.word_count ?? 0)) + '</small></p>' +
    '<p class="context" lang="en">' + esc(sample.text || '') + '</p>' + speech + '</section>';
}
function oralEvidenceHtml(entry) {
  const roleLabels = {
    previous: 'Referencia anterior',
    current_unseen: 'Tarea inédita',
    current_comparable: 'Tarea comparable',
    current: 'Prueba nueva'
  };
  const role = entry.role || 'current';
  const label = roleLabels[role] || role;
  const quote = entry.quote
    ? '<blockquote class="oral-quote" lang="en">' + esc(entry.quote) + '</blockquote>'
    : (entry.text ? '<p class="context" lang="en">' + esc(entry.text) + '</p>'
      : '<p class="sub">Sin cita textual enlazada en esta muestra.</p>');
  const bits = [
    entry.task_title || entry.task_id || '',
    entry.sample_id || '',
    entry.modality ? (entry.modality === 'spoken' ? 'hablada' : 'escrita') : '',
    entry.aids ? 'con ayuda' : ''
  ].filter(Boolean).map(esc).join(' · ');
  return '<li class="oral-evidence" data-role="' + esc(role) + '" data-evaluation="' + esc(entry.evaluation_id || '') + '" data-sample="' + esc(entry.sample_id || '') + '">' +
    '<small><b>' + esc(label) + '</b>' + (bits ? ' · ' + bits : '') + '</small>' + quote +
    '<small> · ' + oralSampleLink(entry, 'Ver muestra', entry.evaluation_id) + '</small></li>';
}
function oralComparisonDimensionCard(dim) {
  const status = dim.status || 'insufficient_evidence';
  const statusLabel = oralComparisonLabels[status] || dim.status_label || status;
  const previousLevel = dim.previous?.cefr_level || '—';
  const currentLevel = dim.current?.cefr_level || '—';
  const delta = dim.delta === null || dim.delta === undefined ? '' : (dim.delta > 0 ? ' (+' + dim.delta + ')' : ' (' + dim.delta + ')');
  const aligned = Array.isArray(dim.aligned_evidence) ? dim.aligned_evidence : (Array.isArray(dim.evidence) ? dim.evidence : []);
  const aidsText = dim.aids_explanation || dim.aids?.explanation || '';
  const limits = Array.isArray(dim.limitations) ? dim.limitations : [];
  return '<article class="card oral-comparison-dim" data-dimension="' + esc(dim.key || '') + '" data-status="' + esc(status) + '">' +
    '<div class="oral-dim-head"><h4>' + esc(dim.label || dim.key || '') + '</h4>' +
    '<span class="badge">' + esc(statusLabel) + '</span></div>' +
    '<p class="oral-levels"><b>Anterior:</b> ' + esc(previousLevel) +
    ' → <b>Actual:</b> ' + esc(currentLevel) + esc(delta) + '</p>' +
    '<p class="oral-dim-explanation">' + esc(dim.explanation || '') + '</p>' +
    (aidsText ? '<p class="oral-aids"><small><b>Ayudas:</b> ' + esc(aidsText) + '</small></p>' : '') +
    (aligned.length ? '<ul class="oral-aligned-evidence">' + aligned.map(oralEvidenceHtml).join('') + '</ul>'
      : '<p class="sub">Sin citas alineadas disponibles.</p>') +
    (limits.length ? '<p class="observation-warning oral-dim-limit" role="status"><small>' + esc(limits.join(' ')) + '</small></p>' : '') +
    '</article>';
}
function oralTaskPairCard(task, role) {
  if (!task) return '';
  const sample = task.sample && typeof task.sample === 'object' ? task.sample : null;
  const label = role === 'unseen' ? 'Tarea inédita' : 'Tarea comparable';
  const sampleText = sample
    ? '<p class="oral-saved-response" lang="en">' + esc(sample.text || '') + '</p>' +
      '<small>' + oralSampleLink(sample, 'Ver muestra') + '</small>'
    : '<p class="sub">Sin muestra todavía.</p>';
  return '<article class="card oral-task-pair' + (role === 'unseen' ? ' oral-unseen-task' : ' oral-comparable-task') + '"' +
    (role === 'unseen' ? ' id="oral-unseen-task"' : ' id="oral-comparable-task"') +
    ' data-task="' + esc(task.key || '') + '" data-unseen="' + (role === 'unseen' ? 'true' : 'false') + '" data-function="' + esc(task.function || '') + '">' +
    '<div class="oral-task-row"><span class="tag">' + esc(label) + '</span>' +
    '<span class="badge">' + (role === 'unseen' ? 'Inédita · se identifica aparte' : 'Compatible') + '</span></div>' +
    '<h4>' + esc(task.title || task.key || '') + '</h4>' +
    '<p><small><b>Función:</b> ' + esc(task.function || '') +
    ' · <b>Dificultad:</b> ' + esc(task.difficulty || '') +
    ' · <b>Rúbrica:</b> ' + esc((task.rubric_id || '') + ' ' + (task.rubric_version || '')) +
    ' · <b>Modalidad de la tarea:</b> ' + esc(task.modality_family || task.modality || '') +
    (sample ? ' · <b>Respuesta:</b> ' + esc(sample.modality === 'spoken' ? 'hablada' : 'escrita') : '') + '</small></p>' +
    '<details><summary>Consigna reproducible ' + esc(task.prompt_id || '') + '</summary>' +
    '<p class="oral-prompt" lang="en">' + esc(task.prompt || '') + '</p></details>' +
    sampleText + '</article>';
}
function oralNextObjectiveHtml(doc) {
  const objective = doc?.next_objective;
  if (!objective || typeof objective !== 'object') return '';
  const refs = Array.isArray(objective.evidence_refs) ? objective.evidence_refs : [];
  const refsHtml = refs.length ? '<div class="oral-objective-refs"><b>Referencias</b><ul>' + refs.map(ref => {
    const quote = ref.quote ? '<blockquote class="oral-quote" lang="en">' + esc(ref.quote) + '</blockquote>' : '';
    const roleLabels = {previous: 'Referencia anterior', current_unseen: 'Tarea inédita', current_comparable: 'Tarea comparable', current: 'Prueba nueva'};
    const bits = [roleLabels[ref.role] || ref.role || '', ref.task_title || ref.task_id || '', ref.sample_id || ''].filter(Boolean).map(esc).join(' · ');
    const link = ref.href ? ' · <a class="turn-link" href="' + esc(ref.href) + '">Ver muestra</a>' : '';
    return '<li data-evaluation="' + esc(ref.evaluation_id || '') + '" data-sample="' + esc(ref.sample_id || '') + '">' +
      '<small>' + bits + link + '</small>' + quote + '</li>';
  }).join('') + '</ul></div>' : '<p class="sub">Sin referencias enlazadas todavía.</p>';
  const sceneIndex = objective.scene_index;
  const hasScene = Number.isInteger(sceneIndex) && sceneIndex >= 0;
  const practiceButton = hasScene
    ? '<button data-action="oral-practice" data-id="' + esc(String(sceneIndex)) + '" class="primary">Abrir práctica existente</button>'
    : '<a class="button primary" href="' + esc(objective.href || '#practice') + '">Abrir práctica existente</a>';
  return '<section class="card oral-next-objective" id="oral-next-objective" data-dimension="' + esc(objective.dimension || '') + '" data-scene-index="' + esc(String(sceneIndex ?? '')) + '">' +
    '<div class="oral-head"><h3>Siguiente objetivo</h3><span class="badge">' + esc(objective.orientation_label || objective.status_label || 'Orientativo') + '</span></div>' +
    '<p><b>' + esc(objective.title || '') + '</b></p>' +
    '<p>' + esc(objective.objective || '') + '</p>' +
    '<p class="sub">' + esc(objective.reason || '') + '</p>' +
    refsHtml +
    '<div class="actions">' + practiceButton + '<a class="button" href="#home">Hoy</a><a class="button" href="#practice">Practicar</a></div>' +
    '<p class="sub">' + esc(objective.orientation_note || '') + '</p></section>';
}
function oralComparisonHtml(doc) {
  const comparison = doc?.comparison;
  if (!comparison || !comparison.available) return '';
  const status = comparison.status || 'insufficient_evidence';
  const statusLabel = oralComparisonLabels[status] || comparison.status_label || status;
  const previous = comparison.previous || {};
  const current = comparison.current || {};
  const limitations = Array.isArray(comparison.limitations) ? comparison.limitations : [];
  const summary = comparison.summary || '';
  const dimensions = Array.isArray(comparison.dimensions) ? comparison.dimensions : [];
  const unseenTask = comparison.unseen_task || (Array.isArray(comparison.unseen_tasks) ? comparison.unseen_tasks[0] : null);
  const comparableTask = comparison.comparable_task || (Array.isArray(comparison.comparable_tasks) ? comparison.comparable_tasks[0] : null);
  return '<section class="card oral-comparison" id="oral-comparison" data-status="' + esc(status) + '" data-comparable="' + (comparison.comparable ? 'true' : 'false') + '">' +
    '<div class="oral-head"><h2>Comparación con la referencia anterior</h2><span class="badge">' + esc(statusLabel) + '</span></div>' +
    '<p class="sub">Referencia: ' + esc(previous.date || '—') + ' · rúbrica ' + esc(previous.rubric_version || '—') +
    ' → Prueba nueva: ' + esc(current.date || '—') + ' · rúbrica ' + esc(current.rubric_version || '—') +
    ' · Función: ' + esc(comparison.function || '—') + '</p>' +
    '<p class="oral-orientation"><small>' + esc(comparison.orientation_note || '') + '</small></p>' +
    (limitations.length ? '<p class="observation-warning oral-limitations" role="status"><b>Limitación:</b> ' +
      esc(limitations.join(' ')) + '</p>' : '') +
    (summary ? '<p class="oral-comparison-summary">' + esc(summary) + '</p>' : '') +
    '<div class="oral-comparison-tasks">' +
      oralTaskPairCard(comparableTask, 'comparable') +
      oralTaskPairCard(unseenTask, 'unseen') +
    '</div>' +
    oralNextObjectiveHtml(doc) +
    (dimensions.length ? '<div class="oral-comparison-dimensions">' + dimensions.map(oralComparisonDimensionCard).join('') + '</div>' : '') +
    '</section>';
}
function oralInvitationHtml(doc) {
  const invitation = doc?.invitation;
  if (!invitation || !invitation.available) return '';
  const deferred = Boolean(oralInvitationDeferred || invitation.deferred);
  const selected = invitation.default_function || invitation.function || '';
  const functions = Array.isArray(invitation.functions) ? invitation.functions : [];
  const options = functions.map(option => '<option value="' + esc(option.key || '') + '"' +
    ((option.key || '') === selected ? ' selected' : '') + '>' + esc(option.title || option.key || '') +
    ' · comparable + inédita</option>').join('');
  const select = !deferred && options
    ? '<label for="oral-repeat-function">Función para repetir</label><select id="oral-repeat-function">' + options + '</select>'
    : '';
  const message = deferred
    ? 'Has aplazado la repetición. Tu referencia anterior sigue disponible y puedes continuar cuando quieras.'
    : (invitation.message || 'Puedes repetir la evaluación cuando quieras.');
  const repeatId = deferred ? selected : '';
  return '<section class="card oral-invitation" id="oral-repeat-invitation" data-automatic="false" data-interrupts="false" data-when="student_choice" data-deferred="' + (deferred ? 'true' : 'false') + '">' +
    '<div class="oral-head"><h3>Repetir evaluación</h3><span class="badge">Cuando tú quieras</span></div>' +
    '<p>' + esc(message) + '</p>' + select +
    '<div class="actions">' + button(deferred ? 'Repetir cuando quiera' : 'Repetir evaluación', 'oral-repeat', repeatId, !deferred) +
    (deferred ? '' : button('Ahora no, más tarde', 'oral-defer')) +
    '<a class="button" href="#home">Hoy</a><a class="button" href="#practice">Practicar</a></div>' +
    '<p class="sub">La invitación no es automática ni interrumpe una conversación en curso; aplazar no marca la evaluación como completada.</p></section>';
}
function oralHistorySection(doc) {
  const history = oralHistoryEntries(doc);
  if (!history.length) return '';
  const rows = history.map(entry => {
    const statusLabel = oralStatusLabels[entry.status] || entry.status || '';
    const dims = (entry.dimensions || []).map(dim => '<span class="badge" data-dimension="' + esc(dim.key || dim.dimension || '') + '">' +
      esc((dim.label || dim.key || '') + ': ' + (dim.cefr_level || dim.level || 'sin nivel')) + '</span>').join(' ');
    return '<article class="card oral-history-entry' + (entry.is_current ? ' current' : '') + '" data-evaluation="' + esc(entry.id || '') + '" data-status="' + esc(entry.status || '') + '">' +
      '<div class="oral-task-row"><b>' + esc(entry.is_current ? 'Evaluación actual' : 'Evaluación anterior') + '</b> ' +
      '<span class="badge">' + esc(statusLabel) + '</span></div>' +
      '<p><small><b>Fecha:</b> ' + esc(when(entry.evaluated_at || entry.created_at || entry.updated_at)) +
      ' · <b>Rúbrica:</b> ' + esc(entry.rubric_version || '') + ' (' + esc(entry.rubric_id || '') + ')' +
      (entry.reference_evaluation_id ? ' · <b>Repite:</b> ' + esc(entry.reference_evaluation_id) : '') +
      '</small></p>' +
      (dims ? '<p class="oral-history-dims">' + dims + '</p>' : '') +
      ((entry.samples || []).length ? '<p><small>' + esc(String((entry.samples || []).length)) + ' muestra(s) disponibles</small></p>' : '') +
      '<details><summary>Tareas y muestras (' + esc(String((entry.tasks || []).length)) + ')</summary>' +
      oralTaskList(entry, entry.id) + '</details></article>';
  }).join('');
  return '<section class="oral-history" id="oral-history"><h3>Historial de evaluaciones</h3>' +
    '<p class="sub">Los resultados históricos están fechados y conservan la versión de su rúbrica.</p>' +
    rows + '</section>';
}
function oralReferenceSection() {
  const doc = db.oralReference;
  const sampleDetail = oralSampleDetail(doc);
  if (!doc || typeof doc !== 'object') {
    return sampleDetail + '<section class="card oral-reference" id="oral-reference"><h2>Referencia oral inicial</h2><p class="sub">Cargando evaluación opcional…</p></section>';
  }
  const status = doc.status || 'not_started';
  const tasks = Array.isArray(doc.tasks) ? doc.tasks : [];
  const missing = Array.isArray(doc.missing_tasks) ? doc.missing_tasks : [];
  const completed = Array.isArray(doc.completed_tasks) ? doc.completed_tasks : [];
  const links = '<div class="actions oral-links"><a class="button" href="#home">Hoy</a><a class="button" href="#practice">Practicar</a></div>';
  const intro = '<p class="sub">Evaluación opcional para fijar una referencia de inglés oral en varias sesiones. Puedes pausar, omitir o pasar a práctica libre cuando quieras. No certifica tu nivel y el feedback aparece después de cada muestra.</p>';
  const rubricLine = '<p class="sub">Rúbrica: <b>' + esc(doc.rubric_version || '') + '</b> · ' + esc(doc.rubric?.source || '') + '</p>';
  let body = '';
  if (status === 'not_started') {
    const catalog = tasks.map(task => '<li data-task="' + esc(task.key) + '"><b>' + esc(task.title || task.key) + '</b>' +
      '<p><b>Objetivo:</b> ' + esc(task.objective || '') + '</p>' +
      '<details><summary>Consigna reproducible</summary><p lang="en">' + esc(task.prompt || '') + '</p>' +
      '<small>' + esc(task.prompt_id || '') + ' · Rúbrica ' + esc(task.rubric_version || doc.rubric_version || '') + '</small></details></li>').join('');
    body = '<ol class="oral-catalog">' + catalog + '</ol>' +
      '<div class="actions">' + button('Empezar evaluación oral', 'oral-start', '', true) + '</div>' + links;
  } else {
    const statusLabel = oralStatusLabels[status] || status;
    let statusBlock = '<p class="oral-status"><b>Estado:</b> ' + esc(statusLabel) +
      ' · <b>Completadas:</b> ' + esc(String(completed.length)) + ' / ' + esc(String(tasks.length)) +
      (doc.skipped_tasks?.length ? ' · <b>Omitidas:</b> ' + esc(String(doc.skipped_tasks.length)) : '') + '</p>';
    if (missing.length && status !== 'skipped') {
      statusBlock += '<p class="observation-warning oral-missing" role="status">Prueba incompleta: faltan ' +
        esc(String(missing.length)) + ' tarea(s): ' + esc(missing.map(key => oralTaskTitle(doc, key)).join(', ')) + '.</p>';
    } else if (status === 'completed') {
      statusBlock += '<p class="sub">Evaluación completa. Puedes volver a practicar libremente o repetir la evaluación para comparar resultados.</p>';
    } else if (status === 'skipped') {
      statusBlock += '<p class="observation-warning oral-skipped" role="status">Has omitido la evaluación opcional. Hoy y Practicar siguen disponibles.</p>';
    }
    if (doc.error_code) {
      statusBlock += '<p class="observation-warning oral-error" role="status"><b>El evaluador falló (' + esc(doc.error_code) + '):</b> ' +
        esc(doc.error_detail || '') + ' El material guardado se conserva; el historial anterior sigue disponible y puedes reanudar sin repetir las respuestas.</p>';
    }
    const invitationHtml = status !== 'in_progress' ? oralInvitationHtml(doc) : '';
    let form = '';
    const current = doc.next_task;
    const canResume = doc.can_resume || status === 'paused' || status === 'failed';
    if (status === 'in_progress' && current) {
      form = '<article class="card oral-task-card" id="oral-current-task" data-task="' + esc(current.key) + '" data-unseen="' + (current.unseen ? 'true' : 'false') + '">' +
        '<div class="oral-task-row"><span class="tag">Tarea pendiente</span><span class="badge">' + esc(oralTaskStatusLabels[current.status] || '') + '</span>' +
        (current.unseen ? '<span class="badge oral-unseen-badge">Inédita · se identifica aparte</span>' : '') + '</div>' +
        '<h3>' + esc(current.title || current.key) + '</h3>' +
        '<p><b>Objetivo:</b> ' + esc(current.objective || '') + '</p>' +
        '<p class="oral-prompt" lang="en">' + esc(current.prompt || '') + '</p>' +
        '<small>Consigna reproducible: ' + esc(current.prompt_id || '') + ' · Rúbrica ' + esc(current.rubric_version || doc.rubric_version || '') + '</small>' +
        '<label for="oral-response">Tu respuesta (inglés)</label>' +
        '<textarea id="oral-response" maxlength="10000" placeholder="Escribe o transcribe aquí tu respuesta en inglés…"></textarea>' +
        '<div class="oral-checks">' +
        '<label><input id="oral-spoken" type="checkbox"> Respuesta hablada (la he dicho en voz alta)</label>' +
        '<label><input id="oral-aids" type="checkbox"> Usé una ayuda</label></div>' +
        '<p class="sub">Una respuesta escrita aporta evidencia textual y deja la fluidez oral sin medir. La fluidez solo se informa con una medición acústica local válida.</p>' +
        '<div class="actions">' + button('Guardar muestra y evaluar', 'oral-submit', '', true) +
        button('Pausar', 'oral-pause') + button('Omitir tarea', 'oral-skip-task') + '</div></article>';
    } else if (status === 'paused' || status === 'failed' || canResume) {
      form = '<div class="actions">' + button(status === 'failed' ? 'Reanudar desde el material guardado' : 'Reanudar evaluación', 'oral-resume', '', true) + '</div>';
    }
    const hasDimensions = status === 'completed' || (Array.isArray(doc.evaluated_tasks) && doc.evaluated_tasks.length > 0) || Boolean(doc.assessment);
    const dimensions = hasDimensions && status !== 'skipped'
      ? '<div class="oral-dimensions grid">' + (doc.dimensions || []).map(oralDimensionCard).join('') + '</div>' : '';
    const tasksBlock = '<details class="oral-tasks-detail" ' + (status === 'failed' || status === 'paused' ? 'open' : '') + '><summary>Tareas y muestras guardadas (' + esc(String(completed.length)) + '/' + esc(String(tasks.length)) + ')</summary>' +
      oralTaskList(doc, doc.id) + '</details>';
    let actions = '<div class="actions">';
    if (status === 'completed' || status === 'skipped') {
      actions += button('Empezar otra evaluación', 'oral-new');
    } else {
      actions += button('Pausar', 'oral-pause') + button('Omitir evaluación', 'oral-skip');
    }
    actions += '</div>';
    const comparisonHtml = oralComparisonHtml(doc);
    body = statusBlock + invitationHtml + comparisonHtml + form + oralFeedbackHtml(doc) + dimensions + tasksBlock + actions + links;
    if (doc.assessment?.next) {
      body += '<p class="oral-next"><b>Siguiente paso:</b> ' + esc(doc.assessment.next) + '</p>';
    }
  }
  return sampleDetail + '<section class="card oral-reference" id="oral-reference" data-status="' + esc(status) + '">' +
    '<div class="oral-head"><h2>Referencia oral inicial</h2><span class="badge">Opcional · ' + esc(oralStatusLabels[status] || status) + '</span></div>' +
    intro + rubricLine + body + oralHistorySection(doc) + oralRubricDetails(doc) + '</section>';
}

async function oralPost(payload) {
  try {
    const result = await fetchJson('/api/studio/oral-reference', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    const doc = result.oral_reference || result.evaluation || result;
    if (doc && typeof doc === 'object') db.oralReference = doc;
    return doc;
  } catch (error) {
    const doc = error.payload?.oral_reference;
    if (doc && typeof doc === 'object') db.oralReference = doc;
    throw error;
  }
}
function progressSummary() {
  const doc = db.progress;
  if (!doc || typeof doc !== 'object') return '<p class="sub">Cargando progreso…</p>';
  const filters = progressFilters();
  const periodLinks = progressPeriodOptions.map(([key, label]) =>
    '<a class="button' + (filters.period === key ? ' primary' : '') + '" href="' +
    esc(progressFilterHash({period:key})) + '">' + esc(label) + '</a>').join('');
  const modalityLinks = progressModalityOptions.map(([key, label]) =>
    '<a class="button' + (filters.modality === key ? ' primary' : '') + '" href="' +
    esc(progressFilterHash({modality:key})) + '">' + esc(label) + '</a>').join('');
  const taskTypeOptions = Array.isArray(doc.task_type_options) ? doc.task_type_options : [];
  const taskTypeLinks = '<a class="button' + (filters.task_type === 'all' ? ' primary' : '') +
    '" href="' + esc(progressFilterHash({task_type:'all'})) + '">Todas</a>' +
    taskTypeOptions.map(option => '<a class="button' +
      (filters.task_type === option.key ? ' primary' : '') + '" href="' +
      esc(progressFilterHash({task_type:option.key})) + '">' +
      esc(option.label) + ' (' + esc(String(option.sessions ?? 0)) + ')</a>').join('');
  const filtersHtml = '<section class="progress-filter-panel" id="progress-filters">' +
    '<div class="progress-filter-group" role="group" aria-label="Periodo"><b>Periodo</b>' +
    '<div class="actions progress-period-filters">' + periodLinks + '</div></div>' +
    '<div class="progress-filter-group" role="group" aria-label="Modalidad"><b>Modalidad</b>' +
    '<div class="actions progress-modality-filters">' + modalityLinks + '</div></div>' +
    '<div class="progress-filter-group" role="group" aria-label="Tipo de tarea"><b>Tipo de tarea</b>' +
    '<div class="actions progress-task-type-filters">' + taskTypeLinks + '</div></div>' +
    '<p class="sub">Periodo seleccionado: ' + esc(doc.period?.label || '') +
    ' · Modalidad: ' + esc(doc.modality_label || '') +
    ' · Tipo de tarea: ' + esc(doc.task_type_label || 'Todas') +
    ' · Solo se comparan ventanas equivalentes del mismo tipo de tarea y la misma modalidad.</p></section>';
  const first = doc.first_sample || doc.how_to_start;
  const firstHtml = first ? '<article class="card progress-first-sample" id="progress-first-sample">' +
    '<h2>' + esc(first.title || 'Cómo obtener tu primera muestra') + '</h2>' +
    '<p>' + esc(first.message || doc.message || '') + '</p>' +
    '<ol>' + (first.steps || []).map(step => '<li>' + esc(step) + '</li>').join('') + '</ol>' +
    '<div class="actions"><a class="button primary" href="' + esc(first.href || '#practice') + '">' +
    esc(first.label || 'Empezar una práctica') + '</a></div></article>' : '';
  const dimensionsHtml = (doc.dimensions || []).map(progressDimensionCard).join('');
  const qualitative = doc.qualitative && doc.qualitative.available && Array.isArray(doc.qualitative.items)
    ? '<section class="card progress-global-qualitative"><h3>Lectura cualitativa de Sam</h3>' +
      '<p class="sub">' + esc(doc.qualitative.note || '') + '</p>' +
      '<p>' + doc.qualitative.items.map(item => esc([item.date, item.strength, item.focus, item.next].filter(Boolean).join(' · '))).join('<br>') + '</p></section>'
    : '';
  return '<section class="progress-summary" id="progress-summary">' +
    '<p class="sub">Al abrir Progreso entiendes qué ha cambiado, en qué situaciones y con qué evidencia. Separamos la lectura cualitativa del conteo observado; los recuentos no se traducen a porcentajes del C1.</p>' +
    '<div class="actions progress-links"><a class="button" href="#library">Mi inglés y evidencias</a><a class="button" href="#library">Dificultades recurrentes</a></div>' +
    filtersHtml +
    (doc.message ? '<p class="progress-message" role="status">' + esc(doc.message) + '</p>' : '') +
    firstHtml +
    progressEvidenceDetail(doc) +
    '<div class="grid progress-dimensions">' + dimensionsHtml + '</div>' +
    qualitative +
    '<p class="sub progress-limits-global"><b>Límites del cálculo:</b> ' + esc(doc.limits || '') + '</p>' +
    '</section>';
}
async function ensureProgress() {
  if (route() !== 'progress') return;
  const key = progressFilterKey();
  if (progressLoadedKey === key && db.progress) return;
  if (progressLoading === key) return;
  if (progressFailedKey === key) return;
  progressLoading = key;
  try {
    const query = progressQueryString();
    const payload = await fetchJson('/api/studio/progress' + (query ? '?' + query : ''));
    if (progressFilterKey() !== key) return;
    const doc = payload.progress || payload.evolution || null;
    if (doc && typeof doc === 'object') db.progress = doc;
    if (payload.oral_reference && typeof payload.oral_reference === 'object') {
      db.oralReference = payload.oral_reference;
    }
    progressLoadedKey = key;
    progressFailedKey = null;
  } catch (error) {
    progressFailedKey = key;
    if (!db.progress) notice(error.message || 'No se pudo cargar el progreso.');
  } finally {
    if (progressLoading === key) progressLoading = null;
    if (route() === 'progress' && progressFilterKey() === key && progressFailedKey !== key) render();
  }
}
function progress() {
  const params = hashParams();
  const targetSession = params.get('session');
  const targetTurn = params.get('turn');
  const back = params.get('back');
  const backHref = typeof back === 'string' && /^#library(?:\?.*)?$/.test(back) ? back : '';
  turnTarget = targetSession ? {session:targetSession,
    turn:targetTurn !== null && targetTurn !== '' ? Number(targetTurn) : null} : null;
  const allObservations = db.history.flatMap(r => (r.items || []).map((c,i)=>observationView(r,c,i)));
  const active = allObservations.filter(o => o.included);
  const counts = {error:0, optional:0, transcription:0, other:0};
  for (const obs of active) counts[categoryKey(obs.category ?? obs.type ?? obs.kind)]++;
  const stats = [[db.history.length,'Conversaciones'],[db.history.reduce((n,r)=>n+r.turns,0),'Turnos completados'],
    [db.cards.length,'Expresiones guardadas'],[active.length,'Sugerencias vigentes']];
  const recent = db.history.slice(0,7).reverse();
  const graph = recent.map(r=>`<div class="trend"><small>${tag(r.kind || 'Práctica')}${when(r.time)}</small>
    <div><meter min="0" max="${Math.max(...recent.map(x=>x.turns))}" value="${r.turns}"></meter>
    <small>${r.turns} turnos · ${r.aids} ayudas</small></div></div>`).join('');
  return `<h1>Progreso</h1>${backHref ? `<div class="actions recurring-back"><a class="button" href="${esc(backHref)}">Volver al mismo filtro</a></div>` : ''}${oralReferenceSection()}${progressSummary()}<div class="grid">${stats.map(([n,t])=>`<div class="card"><span class="num">${n}</span>${t}</div>`).join('')}</div>
    ${active.length || allObservations.length ? `<p class="sub">Evidencias vigentes — errores: ${counts.error} · mejoras: ${counts.optional} · transcripciones: ${counts.transcription}. Las descartadas y los fallos de reconocimiento no cuentan para el perfil.</p>` : ''}
    ${graph ? '<details><summary>Últimas sesiones</summary>'+graph+'</details>' : ''}
    <div class="row"><h2>Revisiones de Sam</h2>${button('Evaluación oral','filter','Evaluación')}</div>
    <p class="sub">Compara tus respuestas en situaciones similares. Las sugerencias se basan en el texto y no certifican tu nivel.</p>
    ${db.pending.map(pendingCard).join('')}
    ${db.history.map(review).join('') || (db.pending.length ? '' : '<p>Termina una conversación para ver tu primera revisión.</p>')}`;
}
const memoryKindLabels = {goal:'Meta explícita', note:'Recuerdo autorizado', inference:'Inferencia personal'};
function memoryKindLabel(kind, id) { return id === 'notes' ? 'Nota general' : (memoryKindLabels[kind] || String(kind || 'Recuerdo')); }
function memoryRow(item) {
  const id = item.id || 'notes';
  return `<article class="memory-item" data-memory="${esc(id)}">
    <div class="memory-head">${tag(memoryKindLabel(item.kind, id))}
      ${item.authorized === false ? '<span class="badge badge-pending">Sin autorizar</span>' : ''}
      ${item.source === 'inferred' ? '<span class="badge">Inferencia confirmada</span>' : ''}</div>
    <p class="memory-text">${esc(item.text || '')}</p>
    <div class="actions">${button('Editar','memory-edit',id)}${button('Borrar','memory-delete',id)}</div>
  </article>`;
}
function citationsBlock(meta) {
  const refs = Array.isArray(meta?.references) ? meta.references : [];
  const uncertainty = meta?.uncertainty && typeof meta.uncertainty === 'object' ? meta.uncertainty : null;
  const warning = uncertainty?.required
    ? `<p class="observation-warning uncertainty-note" role="status">${esc(uncertainty.message || 'Sin muestra comparable: Sam no puede confirmar una tendencia todavía.')}</p>` : '';
  if (!refs.length) return warning;
  return `<div class="turn-references"><small>Fuentes citadas por Sam · pulsa para abrir el turno original</small>
    <ol>${refs.map(ref => `<li data-reference="${esc(ref.id || '')}">
      <span class="badge">${esc(ref.pattern || ref.category || 'Evidencia')}</span>
      ${ref.quote ? `<span class="context" lang="en">${esc(ref.quote)}</span>` : ''}
      ${ref.better ? `<small lang="en"> → ${esc(ref.better)}</small>` : ''}
      ${ref.href ? `<a class="turn-link" href="${esc(ref.href)}">Abrir turno ${Number.isInteger(Number(ref.turn)) ? Number(ref.turn) + 1 : ''}</a>` : ''}
    </li>`).join('')}</ol>${warning}</div>`;
}
async function ensureVoiceStatus() {
  if (voiceData || voiceLoading) return;
  voiceLoading = true;
  try {
    voiceData = await fetchJson('/api/studio/voice');
    voiceFailed = '';
  } catch (error) {
    voiceFailed = error.message || 'No se pudo consultar el estado de las voces.';
  } finally {
    voiceLoading = false;
    if (route() === 'settings') render();
  }
}
function voiceReasonLabel(reason) {
  const reasons = {
    piper_not_installed: 'no instalado', piper_model_missing: 'falta el modelo local',
    kokoro_not_installed: 'no instalado', kokoro_model_missing: 'faltan los pesos locales',
    kokoro_voices_missing: 'faltan las voces locales', kokoro_unavailable: 'no disponible',
    piper_unavailable: 'no disponible', not_requested: 'motor no incluido en la prueba'
  };
  return reasons[reason] || reason || 'no disponible';
}
function voiceCount(n, one, many) {
  return Number(n) === 1 ? '1 ' + one : Number(n) + ' ' + many;
}
function voiceLatencyGroupHtml(title, group, note = '') {
  if (!group) return '';
  const samples = Number(group.samples || 0);
  const failures = Number(group.failures || 0);
  if (!samples && !failures) return '';
  const head = [
    voiceCount(samples, 'muestra', 'muestras'), 'mediana ' + formatVoiceMs(group.median_ms),
    'percentil 95 ' + formatVoiceMs(group.p95_ms),
    voiceCount(failures, 'fallo', 'fallos')
  ].join(' · ');
  const stages = group.stages || {};
  const stageBits = Object.keys(VOICE_STAGE_LABELS).map(key => {
    const item = stages[key];
    return item && item.samples ? VOICE_STAGE_LABELS[key] + ' ' + formatVoiceMs(item.median_ms) : '';
  }).filter(Boolean).join(' · ');
  const coldBits = [];
  for (const [label, item] of [['frío', group.cold], ['preparado', group.warm]]) {
    if (!item || (!Number(item.samples) && !Number(item.failures))) continue;
    coldBits.push(label + ': ' + voiceCount(item.samples || 0, 'muestra', 'muestras') +
      ', mediana ' + formatVoiceMs(item.median_ms) + ', p95 ' + formatVoiceMs(item.p95_ms) +
      ', ' + voiceCount(item.failures || 0, 'fallo', 'fallos'));
  }
  return `<div class="voice-metric-group"><b>${esc(title)}</b>` +
    (note ? ' <small>' + esc(note) + '</small>' : '') +
    `<p>${esc(head)}</p>` +
    (stageBits ? `<p><small>${esc(stageBits)}</small></p>` : '') +
    (coldBits.length ? `<p><small>${esc(coldBits.join(' · '))}</small></p>` : '') + '</div>';
}
function voiceEngineLine(name, item) {
  const data = item || {};
  const label = name === 'piper' ? 'Piper' : 'Kokoro';
  const reason = data.reason ? voiceReasonLabel(data.reason) : '';
  return `<li><b>${label}</b>${data.default ? ' (predeterminado)' : ''}: ` +
    `${data.available ? 'disponible' : 'no disponible'}` +
    (reason ? ' · ' + esc(reason) : '') + ' · sin descargas</li>';
}
function voiceComparisonHtml(report) {
  if (!report) {
    return `<p class="sub voice-comparison-empty">Comparación local pendiente: ejecuta ` +
      `<code>python3 scripts/voice_compare.py</code> con los motores que ya tengas instalados. ` +
      `Los motores ausentes quedan pendientes, sin tiempos atribuidos.</p>`;
  }
  const simulated = report.source === 'simulated' || report.mode === 'simulated';
  const badge = simulated
    ? '<span class="badge badge-simulated">datos simulados</span>'
    : '<span class="badge badge-accepted">medición real</span>';
  const engines = report.engines || {};
  const rows = ['piper', 'kokoro'].map(name => {
    const label = name === 'piper' ? 'Piper' : 'Kokoro';
    const item = engines[name] || {};
    if (item.status === 'pending') {
      return `<li><b>${label}</b>: pendiente (${esc(voiceReasonLabel(item.reason))}); sin tiempos atribuidos.</li>`;
    }
    if (item.status === 'failed') {
      return `<li><b>${label}</b>: fallo al medir (${esc(voiceReasonLabel(item.reason))}); sin tiempos atribuidos.</li>`;
    }
    const cold = item.cold || {};
    const warm = item.warm || {};
    return `<li><b>${label}</b>: ${item.source === 'simulated' ? 'simulado' : 'real'} · ` +
      `CPU · carga ${formatVoiceMs(item.load_ms)}; frío ` +
      `${voiceCount(cold.samples || 0, 'muestra', 'muestras')}, ` +
      `mediana ${formatVoiceMs(cold.median_ms)}, p95 ${formatVoiceMs(cold.p95_ms)}, ` +
      `${voiceCount(cold.failures || 0, 'fallo', 'fallos')}; preparado ` +
      `${voiceCount(warm.samples || 0, 'muestra', 'muestras')}, ` +
      `mediana ${formatVoiceMs(warm.median_ms)}, p95 ${formatVoiceMs(warm.p95_ms)}, ` +
      `${voiceCount(warm.failures || 0, 'fallo', 'fallos')}.</li>`;
  }).join('');
  const pending = Array.isArray(report.pending_engines) && report.pending_engines.length
    ? `<p class="sub">Pendiente documentado: ${esc(report.pending_engines.join(', '))}.</p>` : '';
  return `<div class="voice-comparison"><p><b>Última comparación local</b> ${badge}` +
    (simulated ? ' <small>No sirve para elegir voz</small>' : '') + '.</p>' +
    `<ul class="voice-engines">${rows}</ul>${pending}</div>`;
}
function voiceStatusCard() {
  if (voiceFailed) {
    return `<section class="card voice-panel" id="voice-panel"><h2>Voz y tiempos de respuesta</h2>` +
      `<p class="observation-warning" role="status">${esc(voiceFailed)}</p>` +
      button('Reintentar estado de voces', 'voice-refresh') + '</section>';
  }
  if (!voiceData) {
    return `<section class="card voice-panel" id="voice-panel"><h2>Voz y tiempos de respuesta</h2>` +
      '<p class="sub">Consultando voces locales y tiempos…</p></section>';
  }
  const voice = voiceData.voice || {};
  const engines = voice.engines || {};
  const latency = voiceData.latency || {};
  const sources = latency.sources || {};
  const groups = [
    voiceLatencyGroupHtml('Mediciones reales', sources.real),
    voiceLatencyGroupHtml('Datos simulados (ejemplo, no válidos para elegir voz)', sources.simulated)
  ].filter(Boolean).join('');
  const latencyHtml = groups || '<p class="sub">Todavía no hay mediciones de latencia. Se miden al terminar una grabación y empezar a sonar la respuesta.</p>';
  const selected = voice.selected === 'kokoro' ? 'Kokoro' : 'Piper';
  return `<section class="card voice-panel" id="voice-panel">
    <h2>Voz y tiempos de respuesta</h2>
    <p class="sub">Elige una voz agradable sin empeorar la espera entre tu última palabra y el primer sonido. El diagnóstico guarda solo duraciones: sin audio, sin tu texto y sin credenciales.</p>
    <ul class="voice-engines">${voiceEngineLine('piper', engines.piper)}${voiceEngineLine('kokoro', engines.kokoro)}</ul>
    <p class="sub">Voz seleccionada: <b>${selected}</b>${voice.explicit_choice ? '' : ' (predeterminada)'}. Se mantiene Piper hasta tener una comparación real y una elección explícita. No se instalan motores ni se descargan pesos. ${voice.local_voice_available ? '' : 'Sin voz local se conserva el modo escrito.'}</p>
    <h3>Espera técnica por fase</h3>
    ${latencyHtml}
    <h3>Comparación local Piper / Kokoro</h3>
    ${voiceComparisonHtml(voiceData.comparison)}
    <details class="voice-guide"><summary>Guía de escucha manual reproducible</summary>
      <p>Compara las mismas frases cortas, largas, preguntas y cifras, en frío y con el motor preparado.</p>
      <ol>
        <li><b>Inteligibilidad:</b> se entiende cada palabra sin mirar el texto.</li>
        <li><b>Entonación:</b> acentos, preguntas y ritmo suenan naturales.</li>
        <li><b>Fatiga:</b> tras varias frases seguidas apetece seguir escuchando.</li>
      </ol>
      <p class="sub">Procedimiento completo en ${esc(voiceData.guide?.path || 'docs/voice-listening-guide.md')}. Ejecuta <code>python3 scripts/voice_compare.py</code> para medir en local.</p>
    </details>
    ${button('Actualizar estado de voces', 'voice-refresh')}
  </section>`;
}
function settings() {
  const memories = Array.isArray(db.memories) ? db.memories : [];
  const legacyNote = typeof db.notes === 'string' && db.notes.trim()
    ? {id:'notes', text:db.notes.trim(), kind:'note', authorized:true, source:'explicit'} : null;
  return `<div class="narrow"><h1>Preferencias</h1><div class="card">
    <label for="model">Modelo de conversación · ${esc(connection.provider)}</label>
    ${connection.default ? `<select id="model">${Object.entries(connection.models).map(([id,name])=>
      `<option value="${esc(id)}" ${id===db.model?'selected':''}>${esc(name)}</option>`).join('')}</select>
    <small>Se aplica desde el siguiente turno. Cada respuesta indica el tiempo del modelo, sin transcripción ni voz.</small>`
    : '<small>Sin conexión directa. Configura OPENCODE_GO_API_KEY y reinicia Refire.</small>'}
    <p class="sub">Análisis y reintentos · ${esc(modelLabel(connection.review_model))} mediante OpenCode Go.</p>
    <h2>Recuerdos de Sam</h2>
    <p class="sub">Solo se envían a Sam las metas explícitas y los recuerdos autorizados que veas aquí, con la evidencia relevante recuperada por id. Puedes consultarlos, editarlos y borrarlos; el personaje de las escenas no recibe este contexto.</p>
    ${memories.length || legacyNote ? `<div class="memory-list">${(legacyNote ? [legacyNote, ...memories] : memories).map(memoryRow).join('')}</div>`
      : '<p class="sub">Todavía no hay recuerdos guardados.</p>'}
    <label for="memory-text">Añadir recuerdo</label>
    <textarea id="memory-text" maxlength="950" placeholder="Una meta explícita o un recuerdo que autorices para Sam"></textarea>
    <label for="memory-kind">Tipo</label>
    <select id="memory-kind">
      <option value="goal">Meta explícita</option>
      <option value="note">Recuerdo autorizado</option>
      <option value="inference">Inferencia personal (pide confirmación)</option>
    </select>
    <div class="actions">${button('Añadir recuerdo','memory-add','',true)}</div>
    <label for="notes">Nota general (recuerdo autorizado)</label>
    <textarea id="notes" maxlength="950" placeholder="Mi trabajo, mis objetivos, mis intereses…">${esc(db.notes)}</textarea>
    <small>La nota general también aparece arriba como recuerdo editable y borrable.</small>
    <label><input id="auto" type="checkbox" ${db.audio?'checked':''}> Leer las respuestas en voz alta</label>
    <label><input id="preview" type="checkbox" ${db.preview?'checked':''}> Revisar la transcripción antes de enviarla</label>
    ${voiceStatusCard()}
    ${button('Guardar','settings','',true)}</div>
    <p>El estudio guarda tu conversación en curso, las revisiones, las expresiones y las preferencias en el servidor local. El audio se procesa localmente. El texto se envía al modelo configurado. Sam recibe solo el contexto personal seleccionado y acotado; nunca toda la base.</p>
    <p>La grabación termina automáticamente a los 90 segundos. Puedes encadenar tantos turnos como quieras. Para pedir una pista en español, escribe en el desplegable de ayuda.</p>
    <div class="actions">${button('Exportar datos','export')}${button('Borrar datos del profesor','clear')}</div></div>`;
}
function render() {
  renderRecovery();
  if (bootFailure) {
    document.querySelectorAll('nav a').forEach(a=>a.classList.remove('active'));
    $('view').innerHTML = `<fieldset id="panel"><div class="narrow"><h1>No se pudo cargar el estudio</h1>
      <div class="card"><p>${esc(bootFailure)}</p><p class="sub">La copia local de este navegador no se ha tocado.</p>
      <div class="actions">${button('Reintentar','retry-boot','',true)}
      ${readLegacy() ? button('Exportar copia local','export-legacy') : ''}</div></div></div></fieldset>`;
    $('panel').disabled = busy;
    return;
  }
  if (migration && !migration.dismissed) {
    document.querySelectorAll('nav a').forEach(a=>a.classList.remove('active'));
    $('view').innerHTML = '<fieldset id="panel">' + migrationView() + '</fieldset>';
    $('panel').disabled = busy;
    return;
  }
  const page = route();
  updateBadge();
  const pages = {home,practice,library,progress,settings,chat,recall:recallView};
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash.slice(1).split('?')[0]===page));
  $('view').innerHTML = '<fieldset id="panel">'+(Object.hasOwn(pages,page)?pages[page]:home)()+'</fieldset>';
  $('panel').disabled = busy;
  if ($('log')) $('log').scrollTop = $('log').scrollHeight;
  renderVoiceLatencyStatus();
  if (route()==='progress') {
    const target = document.querySelector('.turn-target');
    if (target) requestAnimationFrame(()=>target.scrollIntoView({block:'center'}));
    void ensureProgress();
  }
  if (route()==='home') { void ensureNext(); scheduleDueRefresh(); }
  else { clearTimeout(dueRefreshTimer); dueRefreshTimer = null; }
  if (route()==='settings' && !voiceData && !voiceLoading && !voiceFailed) void ensureVoiceStatus();
  if (route()==='chat' && db.current && db.current.tutor) void ensureTutorPlan();
  if (route()==='recall') void ensureRecall();
  if (route()==='practice' && hashParams().get('activity')) {
    void ensurePractice();
    startPracticeTimer();
  } else {
    stopPracticeTimer();
  }
  if ($('filter')) $('filter').onchange = e=>{filter=e.target.value;render();};
  if ($('recall-answer')) {
    $('recall-answer').oninput = e=>{ recall.draft = e.target.value; };
    $('recall-answer').onkeydown = e=>{
      if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('panel').querySelector('[data-action=recall-submit]')?.click();
      }
    };
  }
  if ($('practice-answer')) {
    $('practice-answer').oninput = e=>{ practiceState.draft = e.target.value; };
    $('practice-answer').onkeydown = e=>{
      if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('panel').querySelector('[data-action=practice-submit]')?.click();
      }
    };
  }
  if ($('practice-correct-text')) {
    $('practice-correct-text').oninput = e=>{ practiceState.correctionDraft = e.target.value; };
  }
  if ($('draft')) {
    $('draft').oninput = e=>{
      if (!db.current) return;
      db.current.draft = e.target.value;
      db.current.updatedAt = Date.now();
      cancelDraftSave();
      draftTimer = setTimeout(() => {
        draftTimer = null;
        if (!db.current) return;
        sendState({current:toSessionState(db.current, 'open')}).catch(() => {});
      }, 450);
    };
    $('draft').onblur = () => {
      if (!db.current || !draftTimer) return;
      cancelDraftSave();
      db.current.updatedAt = Date.now();
      sendState({current:toSessionState(db.current, 'open')}).catch(() => {});
    };
    $('draft').onkeydown = e=>{
      if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('panel').querySelector('[data-action=send]').click();
      }
    };
  }
  if (classicReturnPending) scheduleClassicReturnFocus();
}
async function begin(scene) {
  if (db.current && !confirm('¿Descartar la conversación en curso?')) return;
  const old = db.current;
  if (old) {
    cancelDraftSave();
    await deleteEntity('session', old.id, old.version);
    db.current = null;
  }
  const now = Date.now();
  const s = {...scene, session:jobId(), lines:[scene.opener || ''], aids:0, clues:{}, draft:'',
    pendingSpeech:null, metrics:{}, turnMeta:[{created_at:now, model:null, ms:null}],
    createdAt:now, updatedAt:now};
  s.id = s.session;
  try {
    await sendState({current:toSessionState(s, 'open')}, {onSuccess:() => {
      db.current = s;
      invalidatePlanner();
    }});
  } catch (error) {
    if (old) {
      try { await sendState({current:toSessionState(old, 'open')}, {onSuccess:() => {db.current = old;}}); }
      catch { /* la copia local sigue en memoria */ }
    }
    throw error;
  }
  go('chat');
  if (db.audio) speak(s.opener);
}
function tutor(opener, goal='Habla de lo que quieras o pide un ejercicio.', extra={}) {
  return begin({title:'Sam',kind:'Profesor',tutor:true,goal,opener,...extra});
}
async function custom(topic) {
  if (!topic.trim()) throw Error('Escribe una situación.');
  const scene = await request('scene',{topic:topic.slice(0,1200)});
  if (['practice','progress','home'].includes(route())) return begin({...scene,kind:'Personalizada'});
}
async function addCard(phrase,cue,alternatives='') {
  if (!phrase || !cue) throw Error('Escribe la expresión y la pista.');
  const normalized = phrase.trim().toLowerCase();
  if (db.cards.some(c=>c.phrase.toLowerCase()===normalized)) throw Error('Ya está en Mi inglés.');
  // El servidor guarda la expresión de forma idempotente: reintentar no duplica.
  // Si la escritura falla, esta función lanza y la sugerencia sigue disponible.
  const altList = Array.isArray(alternatives) ? alternatives
    : String(alternatives || '').split(',').map(part=>part.trim()).filter(Boolean);
  const body = {phrase:phrase.trim(), cue:cue.trim()};
  if (altList.length) body.alternatives = altList;
  const result = await fetchJson('/api/studio/card', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)
  });
  const stored = cardToLocal(result.card);
  versions.cards = versions.cards || {};
  versions.cards[stored.id] = result.version;
  const existing = db.cards.findIndex(c => c.id === stored.id
    || c.phrase.toLowerCase() === stored.phrase.toLowerCase());
  if (existing >= 0) db.cards[existing] = {...db.cards[existing], ...stored};
  else db.cards.push(stored);
  notice(result.duplicate ? 'Ya estaba en Mi inglés.' : 'Expresión guardada en Mi inglés.');
  invalidatePlanner();
  go('library');
}
function updateObservationInLocal(result) {
  const review = db.history.find(item =>
    (item.reviewId || item.id) === result.review_id || item.id === result.review_id);
  if (!review) return false;
  review.version = result.review_version;
  versions.reviews = versions.reviews || {};
  versions.reviews[result.review_id] = result.review_version;
  if (!Array.isArray(review.observations)) review.observations = [];
  const items = Array.isArray(review.items) ? review.items : [];
  let index = review.observations.findIndex(o => o && o.id === result.observation.id);
  if (index < 0) index = items.findIndex(it => it && it.id === result.observation.id);
  if (index < 0) return false;
  review.observations[index] = result.observation;
  review.items[index] = {...(items[index] || {}), id: result.observation.id,
    decision: result.observation.decision, corrected: result.observation.corrected,
    decided_at: result.observation.decided_at, edited_at: result.observation.edited_at};
  updateLocalVersions();
  return true;
}
async function observe(id, action, extra={}) {
  const result = await fetchJson('/api/studio/observation', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id, action, ...extra})
  });
  invalidatePlanner();
  if (!updateObservationInLocal(result)) await syncReviewState();
  else {
    try { await syncReviewState(); } catch { /* conserva la copia local */ }
  }
  notice(action === 'correct' ? 'Corrección guardada.' :
    action === 'undo' ? 'Observación restaurada.' : 'Decisión guardada.');
  render();
}
function grade(card, ok) {
  card.level = ok ? card.level+1 : 0;
  card.due = Date.now() + (ok ? day*[1,3,7,14,30][Math.min(4,card.level-1)] : 600000);
}
async function send(s) {
  const line = s.draft.trim();
  if (line.length>4000) throw Error('Acorta la respuesta a 4000 caracteres.');
  if (!line) throw Error('Graba o escribe una respuesta.');
  const trace = voiceTrace;
  if (trace) trace.mark('llm_start');
  const lines = [...s.lines,line];
  let reply;
  try {
    reply = await request('reply',{session:s.session,kind:s.target?'Repaso':s.kind,lines,
      role:s.role,tutor:s.tutor,goal:s.goal});
  } catch (error) {
    finishVoiceTraceFailure(trace, (error && (error.code || error.name)) || 'llm_failed');
    throw error;
  }
  if (reply.text.length>4000) {
    finishVoiceTraceFailure(trace, 'reply_too_long');
    throw Error('Respuesta demasiado larga. Intenta reformular la pregunta.');
  }
  if (trace) {
    trace.mark('llm_done');
    voiceTraceMeta = {trace, modelMs: reply.ms};
  }
  cancelDraftSave();
  const now = Date.now();
  s.lines.push(line,reply.text);
  s.metrics ??= {};
  const index = s.lines.length-1;
  s.metrics[index] = {ms:reply.ms, model:reply.model};
  s.turnMeta ??= [];
  while (s.turnMeta.length < s.lines.length) s.turnMeta.push({});
  const speech = s.pendingSpeech && typeof s.pendingSpeech === 'object' ? s.pendingSpeech : null;
  s.turnMeta[index-1] = {...(s.turnMeta[index-1]||{}), created_at:now};
  if (speech) s.turnMeta[index-1].speech = speech;
  else delete s.turnMeta[index-1].speech;
  s.turnMeta[index] = {...(s.turnMeta[index]||{}), created_at:now, model:reply.model, ms:reply.ms};
  if (Array.isArray(reply.references) && reply.references.length) s.turnMeta[index].references = reply.references;
  if (reply.uncertainty && typeof reply.uncertainty === 'object') s.turnMeta[index].uncertainty = reply.uncertainty;
  if (s.tutor) {
    const previousTutor = db.tutor && db.tutor.session_id === s.session ? db.tutor : null;
    db.tutor = {session_id: s.session, plan: reply.plan || null,
      resume: previousTutor?.resume || null, controls: reply.controls || []};
    tutorLoadedKey = s.session;
    tutorFailedKey = null;
  }
  s.pendingSpeech = null;
  s.draft = '';
  s.updatedAt = now;
  try {
    const saved = await sendState({current:toSessionState(s, 'open')}, {onSuccess:() => {render();}});
    const savedSpeech = saved?.state?.current?.turns?.[index-1]?.speech;
    if (savedSpeech && typeof savedSpeech === 'object') {
      s.turnMeta[index-1] = {...(s.turnMeta[index-1] || {}), speech: savedSpeech};
      render();
    }
  } catch (error) {
    if (conflict) conflict.draft = s.draft;
    render();
    throw error;
  }
  if (route()==='chat' && db.audio) speak(reply.text, trace || null);
  else if (trace && voiceTrace === trace) {
    voiceTrace = null;
    voiceTraceMeta = null;
  }
}
function jobId() {
  return crypto.randomUUID().replaceAll('-','');
}
function modelLabel(model) {
  return model ? (connection?.models?.[model] || model) : (connection?.provider || '');
}
function updateBadge() {
  const count = db.pending.length;
  const failed = db.pending.filter(j=>j.error).length;
  if (!$('jobs')) return;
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
    <details><summary>Ver conversación</summary>${(job.dialogue||[]).map(esc).join('<br>')}</details></article>`;
}
function refreshJob(job) {
  updateBadge();
  const el=$('pending-'+job.id);
  if (el) el.outerHTML=pendingCard(job);
}
const subscriptions = new Set();
function watch(job) {
  if (watched.has(job.id) || subscriptions.size>=3) {
    if (!watched.has(job.id)) setTimeout(()=>watch(job),1000);
    return;
  }
  const source=new EventSource('/api/coach/reviews/'+job.id);
  subscriptions.add(source);
  watched.add(job.id);
  source.onmessage=({data})=>{
    let event;
    try { event = JSON.parse(data); } catch { return; }
    job.state=event.state;
    if (['queued','running'].includes(event.state)) return refreshJob(job);
    source.close();
    subscriptions.delete(source);
    watched.delete(job.id);
    if (event.state!=='done') {
      void failPending(job, event.detail || 'El servidor ya no conserva el resultado. Puedes volver a solicitarlo.',
        event.error || 'review_missing');
      return;
    }
    void completePending(job, event.result);
  };
  source.onerror=()=>{
    if (source.readyState===EventSource.CLOSED) {
      subscriptions.delete(source);
      watched.delete(job.id);
      if (db.pending.includes(job) && !job.error) setTimeout(()=>watch(job),3000);
    }
  };
}
function applyReviewSlice(payload) {
  const state = payload.state || {};
  const freshVersions = payload.versions || {};
  serverState = {...(serverState || {}), ...state};
  versions = {
    sessions: {...(versions.sessions || {}), ...(freshVersions.sessions || {})},
    reviews: {...(freshVersions.reviews || {})},
    jobs: {...(freshVersions.jobs || {})},
    cards: {...(versions.cards || {}), ...(freshVersions.cards || {})},
    preferences: freshVersions.preferences ?? versions.preferences
  };
  db.history = (state.history || []).map(reviewToLocal);
  if (payload.recurring && typeof payload.recurring === 'object') db.recurring = payload.recurring;
  if (payload.progress && typeof payload.progress === 'object') db.progress = payload.progress;
  else if (payload.evolution && typeof payload.evolution === 'object') db.progress = payload.evolution;
  if (payload.planner && typeof payload.planner === 'object') {
    db.planner = payload.planner;
    proposalIndex = 0;
    nextLoadedKey = planKey() === '' ? '' : null;
    nextFailedKey = null;
  }
  progressLoadedKey = null;
  progressFailedKey = null;
  const previous = new Map(db.pending.map(job => [job.id, job]));
  db.pending = (state.pending || []).map(review => {
    const local = pendingToLocal(review);
    const old = previous.get(local.id);
    return old ? Object.assign(old, local) : local;
  });
  updateLocalVersions();
  renderRecovery();
  updateBadge();
}
async function syncReviewState() {
  const fresh = await getServerState();
  applyReviewSlice(fresh);
  return fresh;
}
function editingForm() {
  const panel = $('panel');
  if (!panel) return false;
  const active = document.activeElement;
  if (active && panel.contains(active) &&
      active.matches('input, textarea, select, [contenteditable="true"]')) return true;
  return !!panel.querySelector('[data-dirty="1"]');
}
function refreshReviewView() {
  if (route() === 'progress' && !editingForm()) render();
  else updateBadge();
}
async function completePending(job, result) {
  // El servidor ya persistió revisión y trabajo en una transacción: releemos el
  // estado sin escribir la sesión en curso ni tocar su borrador.
  try {
    await syncReviewState();
  } catch {
    const now = Date.now();
    db.pending = db.pending.filter(item => item !== job && item.id !== job.id);
    const entry = {...job, ...result, id:job.id, reviewId:job.reviewId || job.id,
      session:job.session, time:job.time || now, createdAt:job.createdAt || job.time || now,
      updatedAt:now, job:null, error:null, error_code:null, state:'done'};
    if (!db.history.some(item => (item.reviewId || item.id) === (entry.reviewId || entry.id)))
      db.history.push(entry);
    db.history.sort((a,b)=>b.time-a.time);
    renderRecovery();
  }
  db.unread = route() !== 'progress';
  updateBadge();
  // Una notificación no reconstruye un formulario en uso: si el alumno está
  // escribiendo (borrador de chat, corrección, evidencia…), el DOM se conserva.
  const view = route();
  if (!editingForm() && (view === 'progress' || view === 'home')) render();
}
async function failPending(job, message, code='review_failed') {
  // Si el servidor ya guardó el fallo (o la interrupción), manda su estado.
  try {
    const fresh = await syncReviewState();
    const reviewId = job.reviewId || job.id;
    const known = [...(fresh.state.pending || []), ...(fresh.state.history || [])]
      .some(review => review.id === reviewId);
    if (known) {
      refreshReviewView();
      return;
    }
  } catch { /* sin conexión: conservamos la copia local */ }
  const updated = {...job, error:message, error_code:code, state:'failed'};
  const reviewState = toReviewState(updated, 'failed', {
    error_detail:message, error_code:code, job:{state:'failed', finished_at:Date.now()}
  });
  try {
    await sendState({pending:[reviewState]}, {onSuccess:() => {
      job.error = message;
      job.error_code = code;
      job.state = 'failed';
      job.accepted = false;
      refreshJob(job);
    }});
  } catch {
    job.error = message;
    job.error_code = code;
    job.state = 'failed';
    job.accepted = false;
    refreshJob(job);
  }
}
async function reconcileSubmitted(job, error) {
  try {
    const fresh = await syncReviewState();
    const reviewId = job.reviewId || job.id;
    if ((fresh.state.history || []).some(review => review.id === reviewId)) {
      db.unread = route() !== 'progress';
      updateBadge();
      if (route() === 'progress' && !editingForm()) render();
      return;
    }
    const pending = (fresh.state.pending || []).find(review => review.id === reviewId);
    if (!pending) {
      await failPending(job, error.message, error.code || 'review_failed');
      return;
    }
    const local = db.pending.find(item => item.reviewId === reviewId || item.id === job.id);
    if (local?.error) {
      refreshReviewView();
      return;
    }
    // Aunque el POST no confirmara, el trabajo guardado en /api/studio/state sigue
    // siendo la fuente de verdad: el SSE lo recupera sin volver a cobrar.
    watch(local || job);
  } catch {
    job.error = error.message || 'No se pudo confirmar el envío.';
    job.error_code = error.code || 'review_unknown';
    refreshJob(job);
  }
}
async function submitReview(job) {
  try {
    await request('reviews',{id:job.id, review_id:job.reviewId || job.id,
      session:job.session, lines:job.dialogue, goal:job.goal,
      attempt:job.attempt || 1, model:job.model});
    job.accepted=true;
    watch(job);
  } catch (error) {
    if (error.status === 409) {
      try { await syncReviewState(); refreshReviewView(); } catch { /* conserva la copia local */ }
      return;
    }
    setTimeout(()=>{
      void reconcileSubmitted(job, error);
    },250);
  }
}
function resumePending() {
  for (const job of db.pending) {
    if (job.error || job.state === 'failed') continue;
    if (job.state === 'running' || job.state === 'done') watch(job);
    else void submitReview(job);
  }
}
function applyEvidenceResult(result) {
  if (result.progress && typeof result.progress === 'object') db.progress = result.progress;
  progressLoadedKey = null;
  progressFailedKey = null;
  invalidatePlanner();
  const card = db.cards.find(c => c.id === (result.card_id || result.evidence?.card_id));
  if (!card) return;
  if (result.summary) card.summary = result.summary;
  if (Array.isArray(result.card_evidence)) card.evidence = result.card_evidence;
  else if (result.evidence) {
    const index = card.evidence.findIndex(ev => ev.id === result.evidence.id);
    if (index >= 0) card.evidence[index] = result.evidence;
    else card.evidence.push(result.evidence);
  }
}
async function evidenceRequest(payload) {
  return fetchJson('/api/studio/evidence', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  });
}
function finish(s, remembered=false) {
  if (!s || s.lines.length<3) return;
  const cards = db.cards.map(card => ({...card}));
  // El conteo de usos por subcadena desparece: las evidencias las deriva el
  // servidor desde los turnos. Se conserva la valoración explícita del repaso.
  for (const card of cards) {
    if (card.phrase===s.target) grade(card,!s.aids && remembered);
  }
  const changed = cards.filter((card, index) =>
    card.level !== db.cards[index].level || card.uses !== db.cards[index].uses
    || card.due !== db.cards[index].due);
  cancelDraftSave();
  const now = Date.now();
  s.updatedAt = now;
  const job = {id:jobId(), session:s.session, model:connection.review_model, goal:s.goal,
    dialogue:[...s.lines], kind:s.kind, time:now, createdAt:now, turns:Math.floor(s.lines.length/2),
    title:s.title, aids:s.aids, state:'queued', attempt:1, jobCreatedAt:now, error:null};
  job.reviewId = job.id;
  const reviewState = toReviewState(job, 'pending');
  const closed = toSessionState(s, 'closed', {remembered: !!remembered,
    outcome: remembered ? 'remembered' : 'review'});
  const state = {sessions:[closed], pending:[reviewState]};
  if (changed.length) state.cards = changed.map(toCardState);
  return sendState(state, {onSuccess: (result) => {
    const serverCards = result?.state?.cards;
    db.cards = Array.isArray(serverCards) ? serverCards.map(cardToLocal) : cards;
    if (Array.isArray(result?.state?.evidence)) db.evidence = result.state.evidence;
    job.version = versions.reviews?.[job.reviewId];
    job.jobVersion = versions.jobs?.[job.id];
    db.pending.unshift(job);
    db.current = null;
    invalidatePlanner();
    go('progress');
    void submitReview(job);
  }});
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
      const trace = beginVoiceTrace();
      if (trace) trace.mark('record_end');
      render();
      let result;
      try {
        result = await request('listen',new Blob(chunks,{type:chunks[0]?.type || 'audio/webm'}));
      } catch (error) {
        finishVoiceTraceFailure(trace, (error && (error.code || error.name)) || 'stt_failed');
        throw error;
      }
      if (trace) {
        const sttAt = trace.mark('stt_done');
        // Sin revisión previa se envía en el acto: el hueco manual es 0.
        if (!db.preview) trace.mark('llm_start', sttAt);
      }
      const text = result.text || '';
      const emptyDraft = !String(s.draft || '').trim();
      s.draft = [s.draft,text].filter(Boolean).join(' ');
      // Solo se asocia la medición si la grabación es el turno entero; no se mezcla
      // con texto escrito antes. La transcripción aceptada se fija al enviar.
      if (emptyDraft) s.pendingSpeech = result.speech || null;
      s.updatedAt = Date.now();
      await sendState({current:toSessionState(s, 'open')}, {onSuccess:() => render()});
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
function applyMemoryPayload(payload) {
  if (Array.isArray(payload.memories)) db.memories = payload.memories;
  if (payload.preferences && typeof payload.preferences === 'object') {
    if (typeof payload.preferences.notes === 'string') db.notes = payload.preferences.notes;
    db.memories = Array.isArray(payload.preferences.memories) ? payload.preferences.memories : db.memories;
  } else if (typeof payload.notes === 'string') {
    db.notes = payload.notes;
  }
  if (payload.version != null) versions.preferences = payload.version;
  if (serverState?.preferences) {
    serverState.preferences = {...serverState.preferences,
      notes: db.notes, memories: db.memories};
  }
}
async function memoryAction(payload) {
  const result = await fetchJson('/api/studio/memory', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  });
  applyMemoryPayload(result);
  return result;
}
async function act(action,id) {
  const s=db.current, c=db.cards[id], [time,index]=String(id).split('-');
  const r=db.history.find(item=>item.time===Number(time));
  switch(action) {
    case 'oral-start':
      await oralPost({action:'start', new: id === 'new'});
      notice('Evaluación oral disponible.');
      return render();
    case 'oral-new':
      await oralPost({action:'start', new:true});
      notice('Nueva evaluación oral iniciada.');
      return render();
    case 'oral-repeat': {
      const selected = id || $('oral-repeat-function')?.value || '';
      const payload = {action:'repeat'};
      if (selected) payload.task_id = selected;
      oralInvitationDeferred = false;
      await oralPost(payload);
      notice('Evaluación de repetición iniciada: tarea comparable e inédita de la misma función.');
      return render();
    }
    case 'oral-defer':
      try {
        await oralPost({action:'defer'});
      } catch (error) {
        if (!db.oralReference) throw error;
      }
      oralInvitationDeferred = true;
      notice('Repetición aplazada. Puedes continuar o practicar cuando quieras.');
      return render();
    case 'oral-practice': {
      const index = Number(id);
      if (Number.isInteger(index) && index >= 0 && index < catalog.length) {
        return begin(catalog[index]);
      }
      notice('Esa práctica ya no está disponible; abre Practicar para elegir otra.');
      return go('practice');
    }
    case 'oral-submit': {
      const task = db.oralReference?.next_task;
      if (!task) throw Error('No hay una tarea pendiente.');
      const response = $('oral-response')?.value?.trim() || '';
      if (!response) throw Error('Escribe o transcribe tu respuesta antes de guardarla.');
      const spoken = Boolean($('oral-spoken')?.checked);
      const aids = Boolean($('oral-aids')?.checked);
      try {
        await oralPost({action:'submit', task_id: task.key || task.id,
          response, spoken, aids});
        notice('Muestra guardada y evaluada.');
        return render();
      } catch (error) {
        render();
        throw error;
      }
    }
    case 'oral-pause':
      await oralPost({action:'pause'});
      notice('Evaluación en pausa. Puedes reanudarla cuando quieras.');
      return render();
    case 'oral-resume':
      try {
        await oralPost({action:'resume'});
        notice('Evaluación reanudada.');
        return render();
      } catch (error) {
        render();
        throw error;
      }
    case 'oral-skip':
      await oralPost({action:'skip', all:true});
      notice('Evaluación omitida. Hoy y Practicar siguen disponibles.');
      return render();
    case 'oral-skip-task': {
      const task = db.oralReference?.next_task;
      if (!task) throw Error('No hay una tarea pendiente que omitir.');
      await oralPost({action:'skip', task_id: task.key || task.id});
      notice('Tarea omitida.');
      return render();
    }
    case 'next-start': {
      const plan = plannerActionById(id);
      if (!plan) throw Error('Esa actividad ya no está disponible. Actualiza la propuesta.');
      if (!isImplementedAction(plan)) throw Error('Esa actividad aún no está disponible.');
      if (plan.kind === 'resume') return go('chat');
      if (plan.kind === 'review') {
        const index = db.cards.findIndex(card => card.id === plan.card_id ||
          (plan.phrase && card.phrase.toLowerCase() === String(plan.phrase).toLowerCase()));
        if (index < 0) throw Error('Esa expresión ya no está en Mi inglés.');
        return openRecall(db.cards[index].id, 'home');
      }
      if (plan.kind === 'scene') {
        const index = Number.isInteger(plan.scene_index) ? plan.scene_index
          : catalog.findIndex(scene => scene.title === (plan.scene_title || plan.title || '').replace(/^Escena: /, ''));
        if (!(index >= 0 && index < catalog.length)) throw Error('Esa escena ya no está disponible.');
        return begin(catalog[index]);
      }
      if (plan.kind === 'pattern') {
        return tutor(plan.opener || "Let's practise a short, natural situation.",
          plan.objective || plan.reason || 'Practicar un patrón.');
      }
      if (['reformulate', 'explain', 'quick'].includes(plan.kind)) {
        const query = new URLSearchParams();
        query.set('activity', plan.activity_id || plan.kind);
        if (plan.task_id) query.set('task', plan.task_id);
        location.hash = '#practice?' + query.toString();
        return;
      }
      if (plan.kind === 'drill' || plan.kind === 'shadow') {
        const href = plan.classic_url || (plan.kind === 'drill'
          ? classicHref('drill', plan.drill_id, {pattern: plan.pattern})
          : classicHref('shadow', plan.phrase_id));
        return openClassic(href);
      }
      if (plan.kind === 'free') return go('practice');
      return;
    }
    case 'classic-open': {
      const href = classicActionHref(id);
      if (href) return openClassic(href);
      return;
    }
    case 'next-other': {
      const pool = plannerPool();
      if (pool.length > 1) proposalIndex = (proposalIndex + 1) % pool.length;
      else notice('No hay más propuestas disponibles ahora.');
      return render();
    }
    case 'next-reload':
      invalidatePlanner();
      return render();
    case 'tutor-plan-start': {
      const [planId, optionId] = String(id || '').split('|');
      if (!planId || !optionId) throw Error('Falta la opción del plan.');
      const result = await fetchJson('/api/studio/tutor-plan', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'start', plan_id:planId, option_id:optionId})
      });
      if (result.plan) setTutorPlan(result.plan, result.plan.session_id);
      if (!result.executed) {
        notice(result.message || 'Esa actividad ya no está disponible; te propongo otra.');
        return render();
      }
      const fresh = await getServerState();
      applyServer(fresh);
      tutorLoadedKey = null;
      const href = result.href || '#chat';
      if (location.hash === href) render();
      else location.hash = href;
      return;
    }
    case 'tutor-plan-change': {
      const result = await fetchJson('/api/studio/tutor-plan', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'change', plan_id:id})
      });
      if (result.plan) setTutorPlan(result.plan, result.plan.session_id);
      notice(result.changed
        ? 'Otra actividad del plan; se conserva el tiempo disponible.'
        : 'No hay más actividades disponibles ahora.');
      return render();
    }
    case 'tutor-plan-postpone': {
      const result = await fetchJson('/api/studio/tutor-plan', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'postpone', plan_id:id})
      });
      if (result.plan) setTutorPlan(result.plan, result.plan.session_id);
      notice('Plan pospuesto. Puedes seguir hablando con Sam.');
      return render();
    }
    case 'tutor-return': {
      const sessionId = id || db.tutor?.session_id || '';
      if (!sessionId) throw Error('No hay conversación con Sam para retomar.');
      await fetchJson('/api/studio/tutor-plan', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'resume', session_id:sessionId})
      });
      const fresh = await getServerState();
      applyServer(fresh);
      tutorLoadedKey = null;
      notice('Volvemos a tu conversación con Sam.');
      if (location.hash === '#chat') render();
      else location.hash = '#chat';
      return;
    }
    case 'start': return begin(catalog[id]);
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
    case 'undo': {
      const oldLength = s.lines.length;
      s.draft=s.lines.splice(-2)[0];
      if (s.turnMeta && s.turnMeta.length > oldLength-2) s.turnMeta.splice(oldLength-2);
      s.pendingSpeech = null;
      if (s.clues) { delete s.clues[String(oldLength-1)]; delete s.clues[String(oldLength-2)]; }
      s.updatedAt=Date.now();
      cancelDraftSave();
      await sendState({current:toSessionState(s, 'open')}, {onSuccess:() => render()});
      break;
    }
    case 'discard':
      if (s.lines.length>1 && !confirm('¿Descartar sin guardar una revisión?')) return;
      cancelDraftSave();
      await deleteEntity('session', s.id, s.version, {onSuccess:() => {db.current = null;}});
      invalidatePlanner();
      return go('home');
    case 'help': {
      const answer=await request('help',{session:s.session,lines:s.lines,question:$('question').value.trim() || 'Give me a useful phrase.'});
      if ($('clue')) $('clue').textContent=answer.text;
      if (s) {
        const turn = s.lines.length;
        s.clues ??= {};
        const level = s.target && answer.text && answer.text.toLowerCase().includes(String(s.target).toLowerCase()) ? 3 : 1;
        s.clues[String(turn)] = Math.max(s.clues[String(turn)]||0, level);
        s.aids = (s.aids||0) + 1;
        s.updatedAt = Date.now();
        cancelDraftSave();
        void sendState({current:toSessionState(s,'open')}, {onSuccess: () => render()}).catch(()=>{});
      }
      return;
    }
    case 'finish': return finish(s,id==='yes');
    case 'reanalyze': {
      const job=db.pending.find(j=>j.id===id);
      if (!job?.error) return;
      const now=Date.now();
      const previous={...job};
      const nextJob={...job, id:jobId(), reviewId:job.reviewId || job.id, attempt:(job.attempt||1)+1,
        model:connection.review_model, error:null, error_code:null, state:'queued', accepted:false,
        jobCreatedAt:now, started_at:null, finished_at:null};
      const reviewState=toReviewState(nextJob, 'pending');
      await sendState({pending:[reviewState]}, {onSuccess:() => {
        Object.assign(job, {id:nextJob.id, attempt:nextJob.attempt, model:nextJob.model,
          error:null, error_code:null, state:'queued', accepted:false, jobCreatedAt:now,
          started_at:null, finished_at:null, version:versions.reviews?.[nextJob.reviewId],
          jobVersion:versions.jobs?.[nextJob.id]});
      }});
      render();
      void submitReview(job);
      return;
    }
    case 'second-attempt': {
      const review = db.history.find(item => (item.reviewId || item.id) === id || item.id === id);
      if (!review) throw Error('La revisión ya no está disponible.');
      await fetchJson('/api/studio/transfer', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'second_attempt', review_id: review.reviewId || review.id})
      });
      const fresh = await getServerState();
      applyServer(fresh);
      go('chat');
      notice('Segundo intento listo: conserva el objetivo y el contexto.');
      return;
    }
    case 'transfer-scene':
    case 'transfer-retry': {
      const payload = id.startsWith('transfer::')
        ? {action:'retry', attempt_id: id.slice('transfer::'.length)}
        : {action: action === 'transfer-retry' ? 'retry' : 'transfer', review_id: id};
      try {
        await fetchJson('/api/studio/transfer', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify(payload)
        });
        const fresh = await getServerState();
        applyReviewSlice(fresh);
        render();
        notice(action === 'transfer-retry'
          ? 'Transferencia reintentada sin duplicar el intento.'
          : 'Nueva situación propuesta. La expresión queda fuera de la ficha y de la apertura.');
      } catch (error) {
        try { const fresh = await getServerState(); applyReviewSlice(fresh); render(); } catch { /* conserva la revisión */ }
        throw error;
      }
      return;
    }
    case 'transfer-safe': {
      const result = await fetchJson('/api/studio/transfer', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'safe_prompt', attempt_id: id})
      });
      const fresh = await getServerState();
      applyReviewSlice(fresh);
      render();
      notice('Otra consigna segura propuesta.');
      return result;
    }
    case 'transfer-start': {
      await fetchJson('/api/studio/transfer', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'start', attempt_id: id})
      });
      const fresh = await getServerState();
      applyServer(fresh);
      go('chat');
      notice('Transferencia lista: misma función comunicativa en una situación nueva.');
      return;
    }
    case 'keep': return addCard(r.items[index].phrase,r.items[index].cue);
    case 'add': return addCard($('phrase').value.trim(),$('cue').value.trim(),$('alternatives')?.value || '');
    case 'evidence-new': editingEvidence='new::'+id; return render();
    case 'evidence-cancel': editingEvidence=null; return render();
    case 'evidence-edit': editingEvidence=id; return render();
    case 'evidence-confirm':
      applyEvidenceResult(await evidenceRequest({id, action:'confirm'}));
      notice('Evidencia confirmada.'); return render();
    case 'evidence-delete': {
      if (!confirm('¿Eliminar esta evidencia de la cronología?')) return;
      applyEvidenceResult(await evidenceRequest({id, action:'delete'}));
      notice('Evidencia eliminada.'); return render();
    }
    case 'evidence-save': {
      const newItem = String(id).startsWith('new::');
      const kind = $('ev-kind-'+id)?.value;
      const dateValue = $('ev-date-'+id)?.value || '';
      const occurred = Date.parse(dateValue);
      if (!Number.isFinite(occurred) || occurred < 0) throw Error('Indica una fecha válida.');
      const payload = {
        action: newItem ? 'record' : 'update',
        kind,
        occurred_at: occurred,
        task_type: ($('ev-task-'+id)?.value || '').trim(),
        max_clue: Number($('ev-clue-'+id)?.value || 0),
        origin: ($('ev-origin-'+id)?.value || '').trim() || 'manual',
        note: ($('ev-note-'+id)?.value || '').trim()
      };
      if (newItem) payload.card_id = String(id).slice('new::'.length);
      else payload.id = id;
      applyEvidenceResult(await evidenceRequest(payload));
      editingEvidence = null;
      notice(newItem ? 'Evidencia añadida.' : 'Evidencia guardada.');
      return render();
    }
    case 'observe-accept': return observe(id,'accept');
    case 'observe-discard': return observe(id,'discard');
    case 'observe-undo': return observe(id,'undo');
    case 'observe-asr': return observe(id,'recognition_error');
    case 'observe-correct': {
      const input = $('correction-'+id);
      const corrected = input ? input.value.trim() : '';
      if (!corrected) throw Error('Escribe el texto corregido.');
      return observe(id,'correct',{corrected});
    }
    case 'recall': return openRecall(c.id, 'library');
    case 'recall-listen':
      if (recall.doc && recall.doc.situation) return speak(recall.doc.situation);
      return;
    case 'recall-mic': return recallMic();
    case 'recall-hint': {
      const doc = recall.doc;
      if (!doc?.attempt?.id) throw Error('La tarjeta todavía no está lista.');
      const payload = await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'hint', attempt_id:doc.attempt.id, card_id:doc.card_id})
      });
      applyRecallPayload(payload);
      return render();
    }
    case 'recall-submit': {
      const doc = recall.doc;
      if (!doc?.attempt?.id) throw Error('La tarjeta todavía no está lista.');
      const field = $('recall-answer');
      const answer = (field ? field.value : recall.draft || '').trim();
      if (!answer) throw Error('Escribe o graba una respuesta.');
      const payload = await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'answer', attempt_id:doc.attempt.id, card_id:doc.card_id, answer})
      });
      recall.draft = '';
      applyRecallPayload(payload);
      if (payload.needs_retrieval) notice('Respuesta guardada. Intenta recuperar la expresión de memoria.');
      else notice(payload.duplicate ? 'Este intento ya estaba guardado.' : 'Respuesta registrada.');
      return render();
    }
    case 'recall-assess': {
      const doc = recall.doc;
      if (!doc?.attempt?.id) throw Error('La tarjeta todavía no está lista.');
      const payload = await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'assess', attempt_id:doc.attempt.id, card_id:doc.card_id,
          self_assessment:{communication:!!doc.attempt.communication, retrieval:id==='yes'}})
      });
      applyRecallPayload(payload);
      notice('Autoevaluación guardada.');
      return render();
    }
    case 'recall-finish': {
      const doc = recall.doc;
      if (!doc?.attempt?.id) throw Error('La tarjeta todavía no está lista.');
      const field = $('recall-answer');
      const answer = (field ? field.value : recall.draft || '').trim();
      const body = {action:'finish', attempt_id:doc.attempt.id, card_id:doc.card_id,
        self_assessment:{communication:!!doc.attempt.communication, retrieval:false}};
      if (answer) body.answer = answer;
      const payload = await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body)
      });
      recall.draft = '';
      applyRecallPayload(payload);
      notice(payload.abandoned ? 'Intento abandonado sin cambiar la tarjeta.' : 'Repaso registrado para volver a intentarlo.');
      return render();
    }
    case 'recall-abandon': {
      const doc = recall.doc;
      if (!doc?.attempt?.id) return go(recallBackHash().slice(1));
      if (!confirm('¿Abandonar este repaso? La tarjeta no cambia.')) return;
      await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'abandon', attempt_id:doc.attempt.id, card_id:doc.card_id})
      });
      recall.doc = null; recall.draft = ''; recall.loaded = null;
      recall.failed = null; recall.error = '';
      return go(recallBackHash().slice(1));
    }
    case 'recall-new': {
      const doc = recall.doc;
      if (!doc?.card_id) return;
      const payload = await fetchJson('/api/studio/recall', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'start', card_id:doc.card_id, force_new:true})
      });
      recall.draft = '';
      applyRecallPayload(payload);
      return render();
    }
    case 'practice-listen':
      if (practiceState.doc && practiceState.doc.prompt) return speak(practiceState.doc.prompt);
      return;
    case 'practice-mic': return practiceMic();
    case 'practice-submit': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      const field = $('practice-answer');
      const answer = (field ? field.value : practiceState.draft || '').trim();
      if (!answer) throw Error('Escribe o graba una respuesta.');
      const payload = await practiceRequest({action:'answer', session_id:doc.id, answer});
      practiceState.draft = '';
      practiceState.showHelp = false;
      const ok = payload.evaluation && payload.evaluation.ok;
      notice(ok ? 'Intento guardado: cumple el objetivo.' : 'Intento guardado. Revisa la observación.');
      return render();
    }
    case 'practice-retry': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      await practiceRequest({action:'retry', session_id:doc.id});
      practiceState.draft = '';
      notice('Segundo intento listo.');
      render();
      $('practice-answer')?.focus();
      return;
    }
    case 'practice-skip': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      const payload = await practiceRequest({action:'skip', session_id:doc.id});
      practiceState.draft = '';
      notice('Pregunta saltada sin error.');
      if (payload.session?.status === 'completed') notice('Actividad completada. Saltar no suma error.');
      return render();
    }
    case 'practice-next': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      const payload = await practiceRequest({action:'next', session_id:doc.id});
      practiceState.draft = '';
      notice(payload.session?.status === 'completed' ? 'Actividad completada.' : 'Siguiente pregunta.');
      return render();
    }
    case 'practice-complete': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      await practiceRequest({action:'complete', session_id:doc.id});
      practiceState.draft = '';
      notice('Actividad completada.');
      return render();
    }
    case 'practice-abandon': {
      const doc = practiceState.doc;
      stopPracticeTimer();
      endPracticeRecording(true);
      silence();
      if (doc?.id) {
        try { await practiceRequest({action:'abandon', session_id:doc.id}); }
        catch { /* la salida voluntaria no depende de la red */ }
      }
      practiceState.doc = null;
      practiceState.loaded = null;
      practiceState.draft = '';
      practiceState.correcting = '';
      practiceState.showHelp = false;
      notice('Actividad abandonada. Temporizador y micrófono detenidos.');
      location.hash = '#practice';
      if (route() === 'practice' && !hashParams().get('activity')) render();
      return;
    }
    case 'practice-help': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      const payload = await practiceRequest({action:'help', session_id:doc.id});
      practiceState.hint = payload.hint || '';
      practiceState.showHelp = true;
      return render();
    }
    case 'practice-prep-skip': {
      stopPracticeTimer();
      const node = $('practice-timer');
      if (node) node.textContent = 'Puedes responder ya';
      notice('Preparación interrumpida.');
      return;
    }
    case 'practice-correct': {
      const doc = practiceState.doc;
      const attempt = doc?.attempts?.find(item => item.id === id);
      if (!attempt) throw Error('Ese intento ya no está disponible.');
      practiceState.correcting = id;
      practiceState.correctionDraft = attempt.text || '';
      render();
      $('practice-correct-text')?.focus();
      return;
    }
    case 'practice-correct-cancel':
      practiceState.correcting = '';
      practiceState.correctionDraft = '';
      return render();
    case 'practice-correct-save': {
      const doc = practiceState.doc;
      if (!doc?.id) throw Error('La actividad todavía no está lista.');
      const field = $('practice-correct-text');
      const text = (field ? field.value : practiceState.correctionDraft || '').trim();
      if (!text) throw Error('Escribe la transcripción corregida.');
      await practiceRequest({action:'correct', session_id:doc.id, attempt_id:id, text});
      practiceState.correcting = '';
      practiceState.correctionDraft = '';
      notice('Transcripción corregida y reevaluada.');
      return render();
    }
    case 'edit': {
      const phrase=prompt('Expresión',c.phrase)?.trim();
      const cue=phrase && prompt('Situación',c.cue)?.trim();
      const altInput = cue ? prompt('Alternativas válidas separadas por coma (opcional)', (c.alternatives||[]).join(', ')) : null;
      const alternatives = altInput === null ? (c.alternatives||[])
        : altInput.split(',').map(part=>part.trim()).filter(Boolean);
      const changed = phrase && cue && (phrase!==c.phrase || cue!==c.cue
        || alternatives.join('\n') !== (c.alternatives||[]).join('\n'));
      if (changed) {
        const updated={...c, phrase, cue, alternatives, updatedAt:Date.now()};
        await sendState({cards:[toCardState(updated)]}, {onSuccess:() => {
          c.phrase=updated.phrase; c.cue=updated.cue; c.alternatives=alternatives;
          c.updatedAt=updated.updatedAt; c.version=versions.cards?.[c.id];
          invalidatePlanner();
        }});
      }
      break;
    }
    case 'remove':
      if (confirm('¿Eliminar esta expresión?')) {
        await deleteEntity('card', c.id, c.version, {onSuccess:() => {
          const position=db.cards.indexOf(c);
          if (position>=0) db.cards.splice(position,1);
          invalidatePlanner();
        }});
      }
      break;
    case 'memory-add': {
      const field = $('memory-text');
      const text = (field ? field.value : '').trim();
      if (!text) throw Error('Escribe un recuerdo o una meta explícita.');
      const kind = $('memory-kind')?.value || 'note';
      let confirmed = false;
      if (kind === 'inference') {
        if (!confirm('Sam propone guardar esta inferencia personal: «'+text+'». ¿Confirmas que quieres almacenarla?')) return;
        confirmed = true;
      }
      const payload = {action:'add', text, kind,
        source: kind === 'inference' ? 'inferred' : 'explicit'};
      if (confirmed) payload.confirm = true;
      await memoryAction(payload);
      notice(kind === 'inference' ? 'Inferencia personal autorizada y guardada.' : 'Recuerdo guardado.');
      return render();
    }
    case 'memory-edit': {
      const current = id === 'notes' ? {text:db.notes || ''}
        : (db.memories || []).find(item => item.id === id);
      if (!current) throw Error('Ese recuerdo ya no está disponible.');
      const text = prompt('Editar recuerdo', current.text || '')?.trim();
      if (!text || text === current.text) return;
      await memoryAction({action:'edit', id, text});
      notice('Recuerdo actualizado.');
      return render();
    }
    case 'memory-delete': {
      if (!confirm('¿Borrar este recuerdo? Sam dejará de usarlo en la siguiente petición.')) return;
      await memoryAction({action:'delete', id});
      notice('Recuerdo borrado. Sam ya no lo recibirá.');
      return render();
    }
    case 'voice-refresh':
      voiceData = null;
      voiceFailed = '';
      voiceLoading = false;
      return render();
    case 'settings':
      if ($('model')) db.model=$('model').value;
      db.notes=$('notes').value.trim();db.audio=$('auto').checked;db.preview=$('preview').checked;
      await sendState({preferences:toPreferencesState()});
      return go('home');
    case 'export': return exportServer();
    case 'export-server': return exportServer();
    case 'export-legacy': return exportLegacy();
    case 'clear':
      if (confirm('¿Borrar todo el historial, preferencias y expresiones del profesor en este navegador?')) {
        const legacy=readLegacy();
        writeMarker({status:'cleared', digest:legacy?.digest || null, at:Date.now()});
        try {
          await clearServer();
        } catch (error) {
          notice(error.message || 'No se pudo borrar el estudio en el servidor.');
          render();
          throw error;
        }
        migration=null; corruptWarning=corruptWarning || ''; conflict=null; pendingRetry=null;
        db.unread=false;
        renderRecovery(); render();
        return go('home');
      }
      return;
    case 'import-legacy': return importLegacy();
    case 'dismiss-migration':
      if (migration) {
        migration.dismissed=true;
        if (migration.corrupt) corruptWarning=migration.legacy.error;
      }
      render();
      resumePending();
      return;
    case 'retry-boot': return initApp();
    case 'conflict-retry': return resolveConflictWithMine();
    case 'conflict-server': return resolveConflictWithServer();
    case 'retry-save': return retryFailedSave();
  }
  render();
}
async function run(fn,message='Preparando…') {
  if (busy) return;
  busy=true;
  if ($('panel')) $('panel').disabled=true;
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
    if ($('panel')) $('panel').disabled=false;
  }
}
function handleAction(e) {
  const b=e.target.closest('button');
  if (!b) return;
  silence();
  run(()=>act(b.dataset.action,b.dataset.id),'Un momento, Sam está preparando la respuesta…');
}
$('view').onclick = handleAction;
document.addEventListener('click', e => {
  const link = e.target && e.target.closest
    ? e.target.closest('a[data-classic-link], a[href^="index.html"]') : null;
  if (!link) return;
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
  e.preventDefault();
  const raw = link.getAttribute('href') || 'index.html#home';
  const href = raw.startsWith('index.html') ? classicWithReturn(raw) : raw;
  run(() => openClassic(href), 'Guardando tu sesión antes de abrir la práctica clásica…');
});
if ($('recovery')) $('recovery').onclick = handleAction;
$('view').addEventListener('toggle', e=>{
  if (e.target.open && route()==='chat' && db.current && db.current.lastAid!==db.current.lines.length) {
    db.current.lastAid=db.current.lines.length;
    db.current.aids++;
    db.current.clues ??= {};
    const turn = db.current.lines.length;
    const level = db.current.target ? 3 : 2;
    db.current.clues[String(turn)] = Math.max(db.current.clues[String(turn)]||0, level);
    db.current.updatedAt=Date.now();
    cancelDraftSave();
    sendState({current:toSessionState(db.current, 'open')}, {onSuccess:() => render()}).catch(()=>{});
  }
},true);
window.onhashchange=()=>{
  endRecording(true);
  endRecallRecording(true);
  endPracticeRecording(true);
  stopPracticeTimer();
  if (route()!=='chat') silence();
  if (!busy) notice();
  if (route()!=='recall') {
    recall.doc = null; recall.draft = ''; recall.loaded = null;
    recall.failed = null; recall.error = '';
  }
  const practiceActivity = route()==='practice' ? hashParams().get('activity') : '';
  if (!practiceActivity || (practiceState.doc && practiceState.loaded !== practiceKeyFromHash())) {
    practiceState.doc = null; practiceState.loaded = null; practiceState.draft = '';
    practiceState.correcting = ''; practiceState.correctionDraft = ''; practiceState.showHelp = false;
    practiceState.failed = null; practiceState.error = ''; practiceState.hint = '';
  }
  if (route()==='progress') { progressLoadedKey = null; progressFailedKey = null; }
  if (route()==='chat') { tutorLoadedKey = null; tutorFailedKey = null; }
  if (route()==='home') invalidatePlanner();
  render();
  window.scrollTo(0,0);
};
window.onpagehide=()=>{
  endRecording(true);
  endRecallRecording(true);
  endPracticeRecording(true);
  stopPracticeTimer();
  silence();
  if (db.current) {
    cancelDraftSave();
    try {
      fetch('/api/studio/state', {method:'POST', keepalive:true,
        headers:{'X-Refire':'studio','Content-Type':'application/json'},
        body:JSON.stringify({state:{current:toSessionState(db.current, 'open')}})}).catch(()=>{});
    } catch { /* sin red al cerrar */ }
  }
  for (const source of subscriptions) source.close();
  subscriptions.clear();
  watched.clear();
};
window.onpageshow=e=>{if (e.persisted) location.reload();};
function refreshHomeWhenVisible() {
  if (document.visibilityState && document.visibilityState !== 'visible') return;
  if (route() !== 'home' || editingForm()) return;
  invalidatePlanner();
  render();
}
document.addEventListener('visibilitychange', refreshHomeWhenVisible);
window.addEventListener('focus', refreshHomeWhenVisible);
$('view').addEventListener('input', e => {
  if (e.target && e.target.matches && e.target.matches('input, textarea, select')) e.target.dataset.dirty = '1';
});

async function initApp() {
  booted=false;
  bootFailure='';
  migration=null;
  corruptWarning='';
  conflict=null;
  pendingRetry=null;
  for (const source of subscriptions) source.close();
  subscriptions.clear();
  watched.clear();
  notice('Cargando…');
  try {
    const params = hashParams();
    let classicMarker = null;
    try { classicMarker = sessionStorage.getItem('refire.studio.classicReturn'); } catch { /* sin almacenamiento */ }
    classicReturnPending = !!(classicMarker || params.get('from') === 'classic' || params.get('focus') === 'classic');
    if (classicReturnPending && !classicMarker) {
      try { sessionStorage.setItem('refire.studio.classicReturn', classicReturnHash()); } catch { /* sin almacenamiento */ }
    }
    const [data,models,server] = await Promise.all([
      fetch('scenes.json').then(response=>response.json()),
      request('models',{}),
      getServerState()
    ]);
    connection=models;
    catalog=data;
    if (!Object.hasOwn(models.models || {}, db.model)) db.model=models.default;
    applyServer(server);
    ensureModel();
    const legacy=readLegacy();
    const marker=readMarker();
    const serverEmpty=isEmptyState(server.state);
    if (legacy) {
      if (marker && marker.digest===legacy.digest && ['verified','cleared'].includes(marker.status)) {
        // copia original ya importada o borrada explícitamente: no se reimporta
      } else if (legacy.error) {
        if (serverEmpty) migration={corrupt:true, legacy, serverEmpty:true, dismissed:false};
        else corruptWarning=legacy.error;
      } else {
        migration={legacy, serverEmpty, inventory:inventory(legacy.data), dismissed:false};
      }
    }
    booted=true;
    notice();
    render();
    if (!migration || migration.dismissed) resumePending();
  } catch (error) {
    booted=false;
    bootFailure=error.message || 'No se pudo cargar el estudio.';
    notice();
    render();
  }
}
initApp();
