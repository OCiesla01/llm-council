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

export function presetToCouncil(preset) {
  return {
    members: (preset.members || []).map((m) => ({
      uid: newId('u'),
      provider: m.provider,
      model: m.model,
      persona_id: m.persona_id ?? null,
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

/** Members to send plus the reason sending is blocked (or null). */
export function checkCouncil(council, index, keyMode, modelsLoaded) {
  if (!council) return { members: [], problem: 'Loading council...' };
  if (!modelsLoaded) return { members: [], problem: 'Loading models...' };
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
