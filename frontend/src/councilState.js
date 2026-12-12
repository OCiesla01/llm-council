/**
 * Pure helpers for the active council (the one used for the next question).
 * Active member: {uid, provider, model, persona_id}; `model` is the OpenRouter-style id,
 * the same as `id` in GET /api/models. Chairman: {provider, model} | null.
 */

export const MIN_MEMBERS = 2;
export const WARN_MEMBERS = 6;

export const PROVIDER_ENV = {
  openrouter: 'OPENROUTER_API_KEY',
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
  google: 'GOOGLE_API_KEY',
  xai: 'XAI_API_KEY',
  deepseek: 'DEEPSEEK_API_KEY',
  zai: 'ZAI_API_KEY',
  moonshot: 'MOONSHOT_API_KEY',
};

export const newId = (prefix) => `${prefix}_${Math.random().toString(36).slice(2, 10)}`;

export function shortName(model) {
  return model ? model.split('/').pop() : '?';
}

/** Persona id if it still exists in `personas` (when given), else null. */
function livePersona(id, personas) {
  if (!id) return null;
  return !personas || personas.some((p) => p.id === id) ? id : null;
}

/** Drops persona ids that no longer exist; returns the same object when nothing changed. */
export function pruneCouncilPersonas(council, personas) {
  if (!council) return council;
  if (!council.members.some((m) => m.persona_id && livePersona(m.persona_id, personas) === null)) {
    return council;
  }
  return {
    ...council,
    members: council.members.map((m) => ({ ...m, persona_id: livePersona(m.persona_id, personas) })),
  };
}

export function presetToCouncil(preset, personas) {
  return {
    members: (preset.members || []).map((m) => ({
      uid: newId('u'),
      provider: m.provider,
      model: m.model,
      persona_id: livePersona(m.persona_id ?? null, personas),
    })),
    chairman: preset.chairman ? { provider: preset.chairman.provider, model: preset.chairman.model } : null,
  };
}

/** Request/preset shape: no local uids. */
export function councilBody(council, members = council.members) {
  return {
    members: members.map((m) => ({
      provider: m.provider,
      model: m.model,
      persona_id: m.persona_id ?? null,
    })),
    chairman: council.chairman
      ? { provider: council.chairman.provider, model: council.chairman.model }
      : null,
  };
}

export function sameComposition(council, preset) {
  if (!council || !preset) return false;
  return JSON.stringify(councilBody(council)) === JSON.stringify(councilBody(presetToCouncil(preset)));
}

/** First non-empty line of a persona prompt, for lists and tooltips. */
export function firstLine(text) {
  return (text || '').split('\n').find((l) => l.trim())?.trim() || '';
}

/** Id from a persona name: lowercase slug, unique among `taken`, max 40 chars. */
export function personaIdFromName(name, taken) {
  let base = name
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 34)
    .replace(/-+$/g, '');
  if (!base) base = 'persona';
  let id = base;
  for (let n = 2; taken.has(id); n++) id = `${base}-${n}`;
  return id;
}

export function indexModels(models) {
  return models ? new Map(models.map((m) => [m.id, m])) : null;
}

const REASONS = {
  no_key: 'no key',
  no_openrouter_key: 'no OpenRouter key',
};

export function reasonText(reason) {
  return REASONS[reason] || 'unavailable';
}

/** {available, reason} for a model id. Before the list loads everything counts as available. */
export function availability(index, keyMode, modelId) {
  if (!index) return { available: true, reason: null };
  const info = index.get(modelId);
  if (!info) {
    // OpenRouter accepts ids outside our list; direct mode only knows listed models.
    return keyMode === 'direct'
      ? { available: false, reason: 'unknown' }
      : { available: true, reason: null };
  }
  return { available: !!info.available, reason: info.reason || null };
}

/**
 * Members to send plus the reason sending is blocked (or null).
 * `failed` = {council, models}: the load failed (not just pending).
 */
export function checkCouncil(council, index, keyMode, modelsLoaded, failed = {}) {
  if (!council) {
    return {
      members: [],
      problem: failed.council ? 'Could not load the council settings.' : 'Loading council...',
    };
  }
  if (!modelsLoaded) {
    return {
      members: [],
      problem: failed.models ? 'Could not load models.' : 'Loading models...',
    };
  }
  const members = council.members.filter((m) => availability(index, keyMode, m.model).available);
  if (members.length < MIN_MEMBERS) {
    const skipped = council.members.length - members.length;
    return {
      members,
      problem:
        `Need at least ${MIN_MEMBERS} available members, have ${members.length}` +
        (skipped ? ` (${skipped} without a key are skipped)` : '') +
        '.',
    };
  }
  if (!council.chairman) return { members, problem: 'Choose a chairman.' };
  const chair = availability(index, keyMode, council.chairman.model);
  if (!chair.available) {
    return {
      members,
      problem: `Chairman ${shortName(council.chairman.model)} is unavailable (${reasonText(chair.reason)}).`,
    };
  }
  return { members, problem: null };
}
