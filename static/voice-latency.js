/* Instrumentación de la espera de voz en el navegador (RF-38).
 *
 * Módulo puro y sin DOM: recibe un reloj inyectable (en la app, performance.now)
 * y reparte una vuelta en transcripción, generación, síntesis y espera de
 * reproducción. El tiempo de edición manual queda fuera de la espera técnica.
 * También carga como módulo CommonJS para las pruebas con reloj simulado.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.RefireVoiceLatency = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const STAGES = ['transcription', 'generation', 'synthesis', 'playback_wait'];
  const MARK_NAMES = [
    'record_end', 'stt_start', 'stt_done', 'llm_start', 'llm_done',
    'tts_start', 'tts_done', 'play_start'
  ];
  const ENGINES = ['piper', 'kokoro', 'browser', 'browser_fallback', 'unknown'];
  const SOURCES = ['real', 'simulated'];

  function clockNow(clock) {
    if (typeof clock === 'function') return clock();
    if (typeof performance !== 'undefined' && performance && typeof performance.now === 'function') {
      return performance.now();
    }
    return Date.now();
  }

  function number(value) {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
  }

  function round(value) {
    return Math.round(value * 1000) / 1000;
  }

  function percentile(values, pct) {
    if (!Array.isArray(values) || !values.length) return null;
    const ordered = values.filter(value => typeof value === 'number' && Number.isFinite(value))
      .slice().sort((a, b) => a - b);
    if (!ordered.length) return null;
    if (pct <= 0) return ordered[0];
    if (pct >= 100) return ordered[ordered.length - 1];
    const rank = Math.max(1, Math.ceil((pct / 100) * ordered.length));
    return ordered[rank - 1];
  }

  function summarizeDurations(values, failures = 0) {
    const clean = (Array.isArray(values) ? values : [])
      .filter(value => typeof value === 'number' && Number.isFinite(value));
    const ordered = clean.slice().sort((a, b) => a - b);
    const mid = Math.floor(ordered.length / 2);
    const median = !ordered.length ? null
      : ordered.length % 2 ? ordered[mid] : (ordered[mid - 1] + ordered[mid]) / 2;
    return {
      samples: clean.length,
      attempts: clean.length + Number(failures || 0),
      failures: Number(failures || 0),
      median_ms: median === null ? null : round(median),
      p95_ms: percentile(ordered, 95) === null ? null : round(percentile(ordered, 95))
    };
  }

  function computeIntervals(marks) {
    if (!marks || typeof marks !== 'object') return null;
    const clean = {};
    for (const name of MARK_NAMES) {
      if (!Object.prototype.hasOwnProperty.call(marks, name)) continue;
      const value = number(marks[name]);
      if (value === null) return null;
      clean[name] = value;
    }
    const required = ['record_end', 'stt_done', 'llm_start', 'llm_done', 'tts_done', 'play_start'];
    for (const name of required) {
      if (!Object.prototype.hasOwnProperty.call(clean, name)) return null;
    }
    const order = required;
    for (let index = 1; index < order.length; index += 1) {
      if (clean[order[index]] < clean[order[index - 1]]) return null;
    }
    const stages = {
      transcription: clean.stt_done - clean.record_end,
      generation: clean.llm_done - clean.llm_start,
      synthesis: clean.tts_done - clean.llm_done,
      playback_wait: clean.play_start - clean.tts_done
    };
    const displayed = {};
    let technical = 0;
    for (const stage of STAGES) {
      displayed[stage] = round(stages[stage]);
      technical += stages[stage];
    }
    const manual = clean.llm_start - clean.stt_done;
    return {
      stages_ms: displayed,
      technical_wait_ms: round(technical),
      manual_edit_ms: round(manual),
      total_wall_ms: round(clean.play_start - clean.record_end),
      excluded_stages: ['manual_edit']
    };
  }

  function safeEngine(value) {
    const text = String(value || '').trim().toLowerCase();
    return ENGINES.includes(text) ? text : 'unknown';
  }

  function safeSource(value) {
    const text = String(value || '').trim().toLowerCase();
    return SOURCES.includes(text) ? text : 'real';
  }

  function safeFailure(value) {
    const text = String(value || '').trim().toLowerCase().replace(/[^a-z0-9_]+/g, '_')
      .replace(/^_+|_+$/g, '').slice(0, 40);
    return text || 'error';
  }

  function baseRecord(engine, options) {
    options = options || {};
    const model = number(options.modelMs !== undefined ? options.modelMs : options.model_ms);
    return {
      schema_version: 1,
      source: safeSource(options.source),
      origin: 'browser',
      engine: safeEngine(engine !== undefined ? engine : options.engine),
      cold: !!options.cold,
      status: 'ok',
      failure: null,
      stages_ms: {},
      manual_edit_ms: 0,
      technical_wait_ms: 0,
      total_wall_ms: 0,
      manual_edit_excluded: true,
      model_ms: model === null ? null : round(model)
    };
  }

  function partialIntervals(marks) {
    const clean = {};
    if (!marks || typeof marks !== 'object') return clean;
    for (const name of MARK_NAMES) {
      const value = number(marks[name]);
      if (value !== null) clean[name] = value;
    }
    const stages = {};
    if ('record_end' in clean && 'stt_done' in clean && clean.stt_done >= clean.record_end) {
      stages.transcription = clean.stt_done - clean.record_end;
    }
    if ('llm_start' in clean && 'llm_done' in clean && clean.llm_done >= clean.llm_start) {
      stages.generation = clean.llm_done - clean.llm_start;
    }
    if ('llm_done' in clean && 'tts_done' in clean && clean.tts_done >= clean.llm_done) {
      stages.synthesis = clean.tts_done - clean.llm_done;
    }
    if ('tts_done' in clean && 'play_start' in clean && clean.play_start >= clean.tts_done) {
      stages.playback_wait = clean.play_start - clean.tts_done;
    }
    const manual = ('stt_done' in clean && 'llm_start' in clean && clean.llm_start >= clean.stt_done)
      ? clean.llm_start - clean.stt_done : 0;
    const known = Object.keys(clean).map(name => clean[name]);
    const last = known.length ? Math.max.apply(null, known) : 0;
    const total = ('record_end' in clean && last >= clean.record_end)
      ? last - clean.record_end : (manual + Object.values(stages).reduce((a, b) => a + b, 0));
    return { stages, manual, total };
  }

  function createTrace(clock) {
    const marks = {};
    let closed = false;

    function mark(name, at) {
      if (closed || !MARK_NAMES.includes(name)) return null;
      if (Object.prototype.hasOwnProperty.call(marks, name)) return marks[name];
      const value = at === undefined ? clockNow(clock) : number(at);
      if (value === null) return null;
      marks[name] = value;
      return value;
    }

    function finish(options) {
      if (closed) return null;
      closed = true;
      const intervals = computeIntervals(marks);
      if (!intervals) return null;
      options = options || {};
      const record = baseRecord(options.engine, options);
      record.stages_ms = intervals.stages_ms;
      record.manual_edit_ms = intervals.manual_edit_ms;
      record.technical_wait_ms = intervals.technical_wait_ms;
      record.total_wall_ms = intervals.total_wall_ms;
      return record;
    }

    function finishFailure(failure, options) {
      if (closed) return null;
      closed = true;
      options = options || {};
      const partial = partialIntervals(marks);
      const stages = {};
      let technical = 0;
      for (const stage of STAGES) {
        if (typeof partial.stages[stage] === 'number') {
          stages[stage] = round(partial.stages[stage]);
          technical += partial.stages[stage];
        }
      }
      const record = baseRecord(options.engine, options);
      record.status = 'failed';
      record.failure = safeFailure(failure);
      record.stages_ms = stages;
      record.manual_edit_ms = round(partial.manual);
      record.technical_wait_ms = round(technical);
      record.total_wall_ms = round(partial.total);
      return record;
    }

    return {
      mark: mark,
      has: name => Object.prototype.hasOwnProperty.call(marks, name),
      marks: () => Object.assign({}, marks),
      finish: finish,
      finishFailure: finishFailure,
      isClosed: () => closed
    };
  }

  return {
    STAGES: STAGES.slice(),
    MARK_NAMES: MARK_NAMES.slice(),
    computeIntervals: computeIntervals,
    createTrace: createTrace,
    percentile: percentile,
    summarizeDurations: summarizeDurations
  };
});
