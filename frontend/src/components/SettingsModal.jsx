import { useCallback, useEffect, useState } from 'react';
import ModelList from './ModelList';
import { api } from '../api';
import { formatMonth, useCurrency } from '../costs';
import { PROVIDER_ENV, councilBody, newId, shortName } from '../councilState';
import './SettingsModal.css';

const TABS = ['Council', 'Personas', 'Keys'];

const ANSWER_LENGTHS = [
  { value: 'off', label: 'Off', hint: "Off: model's natural length." },
  { value: 'normal', label: 'Normal', hint: 'Normal: direct, no preamble or summary (default).' },
  { value: 'tight', label: 'Tight', hint: 'Tight: brief, about 200 words.' },
];

function MonthTotal({ summary }) {
  const { currency, rate } = useCurrency();
  const text = formatMonth(summary, currency, rate);
  if (!text) return null;
  return (
    <div className="settings-month">
      This month: <strong>{text}</strong>
      {summary.calls > 0 && <span> ({summary.calls} calls)</span>}
    </div>
  );
}

function CouncilTab({ settings, onSave, models, council, activePresetId, onLoadPreset }) {
  const [newName, setNewName] = useState('');
  const [renaming, setRenaming] = useState(null); // {id, name}
  const [error, setError] = useState('');

  const run = async (patch) => {
    setError('');
    try {
      await onSave(patch);
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    }
  };

  const presets = settings.presets;

  const remove = (p) => {
    if (!window.confirm(`Delete preset "${p.name}"?`)) return;
    const rest = presets.filter((x) => x.id !== p.id);
    const patch = { presets: rest };
    if (settings.default_preset_id === p.id) patch.default_preset_id = rest[0]?.id ?? null;
    run(patch);
  };

  const createFromCurrent = async () => {
    const name = newName.trim();
    if (!name) {
      setError('Enter a name.');
      return;
    }
    if (!council?.chairman) {
      setError('Choose a chairman in the council bar first.');
      return;
    }
    const preset = { id: newId('p'), name, ...councilBody(council) };
    const patch = { presets: [...presets, preset] };
    if (!settings.default_preset_id) patch.default_preset_id = preset.id;
    if (await run(patch)) setNewName('');
  };

  const commitRename = async () => {
    const name = renaming.name.trim();
    if (!name) {
      setError('Enter a name.');
      return;
    }
    if (await run({ presets: presets.map((p) => (p.id === renaming.id ? { ...p, name } : p)) })) {
      setRenaming(null);
    }
  };

  const answerLength = settings.answer_length || 'normal';

  return (
    <div className="settings-section">
      <h3>Answer length (Stage 1)</h3>
      <div className="segmented" role="group" aria-label="Answer length (Stage 1)">
        {ANSWER_LENGTHS.map((o) => (
          <button
            key={o.value}
            type="button"
            className={answerLength === o.value ? 'active' : ''}
            aria-pressed={answerLength === o.value}
            onClick={() => answerLength !== o.value && run({ answer_length: o.value })}
          >
            {o.label}
          </button>
        ))}
      </div>
      <div className="settings-hint">
        {ANSWER_LENGTHS.find((o) => o.value === answerLength)?.hint} Applies from the next
        question. Shorter answers also cut Stage 2 and Stage 3 cost, because every model reads
        them.
      </div>

      <h3>Presets</h3>
      {presets.length === 0 && <div className="settings-hint">No presets yet.</div>}
      <ul className="preset-list">
        {presets.map((p) => (
          <li key={p.id} className={p.id === activePresetId ? 'is-active' : ''}>
            <label className="preset-default" title="Default preset (used on startup)">
              <input
                type="radio"
                name="default-preset"
                checked={settings.default_preset_id === p.id}
                onChange={() => run({ default_preset_id: p.id })}
              />
            </label>
            <div className="preset-main">
              {renaming?.id === p.id ? (
                <input
                  type="text"
                  value={renaming.name}
                  autoFocus
                  onChange={(e) => setRenaming({ id: p.id, name: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') commitRename();
                    if (e.key === 'Escape') setRenaming(null);
                  }}
                />
              ) : (
                <strong>{p.name}</strong>
              )}
              <span className="settings-hint">
                {p.members.length} members, chairman {shortName(p.chairman?.model)}
                {settings.default_preset_id === p.id && ' - default'}
              </span>
            </div>
            <div className="preset-actions">
              {renaming?.id === p.id ? (
                <button type="button" className="bar-btn" onClick={commitRename}>
                  OK
                </button>
              ) : (
                <button type="button" className="bar-btn" onClick={() => setRenaming({ id: p.id, name: p.name })}>
                  Rename
                </button>
              )}
              <button type="button" className="bar-btn" onClick={() => onLoadPreset(p)}>
                Use
              </button>
              <button type="button" className="bar-btn danger" onClick={() => remove(p)}>
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
      <div className="save-row">
        <input
          type="text"
          placeholder="New preset from the current council"
          value={newName}
          maxLength={60}
          onChange={(e) => setNewName(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && createFromCurrent()}
        />
        <button type="button" className="bar-btn primary" onClick={createFromCurrent}>
          Create
        </button>
      </div>
      <div className="settings-hint">
        Edit the composition in the council bar above the input, then save it as a preset there
        (new or overwrite).
      </div>
      {error && <div className="bar-error">{error}</div>}

      <h3>Models</h3>
      <ModelList models={models} />
    </div>
  );
}

function KeysTab({ settings, onSave, onKeyModeChanged }) {
  const [status, setStatus] = useState(null); // [{provider, key_set}]
  const [checks, setChecks] = useState(null); // provider -> result
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState('');

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.getProvidersStatus();
      setStatus(s.providers);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    // Load key status when the tab opens.
    loadStatus();
  }, [loadStatus]);

  const setMode = async (mode) => {
    if (mode === settings.key_mode) return;
    setError('');
    setChecks(null);
    try {
      await onSave({ key_mode: mode });
      await Promise.all([loadStatus(), onKeyModeChanged()]);
    } catch (e) {
      setError(e.message);
    }
  };

  const check = async () => {
    setChecking(true);
    setError('');
    try {
      const r = await api.checkProviders();
      setChecks(Object.fromEntries(r.results.map((x) => [x.provider, x])));
    } catch (e) {
      setError(e.message);
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="settings-section">
      <h3>Key mode</h3>
      <div className="segmented" role="group" aria-label="Key mode">
        {['openrouter', 'direct'].map((m) => (
          <button
            key={m}
            type="button"
            className={settings.key_mode === m ? 'active' : ''}
            aria-pressed={settings.key_mode === m}
            onClick={() => setMode(m)}
          >
            {m}
          </button>
        ))}
      </div>
      <div className="settings-hint">
        openrouter: one key, any OpenRouter model. direct: each provider with its own key; only
        models of providers with a key are available.
      </div>

      <h3>Keys</h3>
      <ul className="key-list">
        {(status || []).map((p) => {
          const c = checks?.[p.provider];
          return (
            <li key={p.provider}>
              <span className="key-provider">{p.provider}</span>
              <code>{PROVIDER_ENV[p.provider] || `${p.provider.toUpperCase()}_API_KEY`}</code>
              <span className={`key-status ${p.key_set ? 'is-set' : 'is-missing'}`}>
                {p.key_set ? 'set' : 'missing'}
              </span>
              {c && (
                <span className={`key-check ${c.ok === true ? 'is-ok' : c.ok === false ? 'is-fail' : ''}`}>
                  {c.message}
                </span>
              )}
            </li>
          );
        })}
        {status && status.length === 0 && <li className="settings-hint">No providers.</li>}
      </ul>
      <div className="settings-hint">
        Keys are never entered here. To set or change one, add <code>VAR_NAME=...</code> to the{' '}
        <code>.env</code> file in the repo root and restart the backend.
      </div>
      <button type="button" className="bar-btn" disabled={checking} onClick={check}>
        {checking ? 'Checking...' : 'Check connection'}
      </button>
      <div className="settings-hint">A check sends a minimal request and may cost a fraction of a cent.</div>
      {error && <div className="bar-error">{error}</div>}
    </div>
  );
}

export default function SettingsModal({
  settings,
  onSave,
  onClose,
  models,
  council,
  activePresetId,
  onLoadPreset,
  onKeyModeChanged,
  summary,
}) {
  const [tab, setTab] = useState('Council');

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="modal-overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Settings">
        <div className="modal-header">
          <h2>Settings</h2>
          <MonthTotal summary={summary} />
          <button type="button" className="bar-btn" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="modal-tabs" role="tablist">
          {TABS.map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              className={tab === t ? 'active' : ''}
              onClick={() => setTab(t)}
            >
              {t}
            </button>
          ))}
        </div>
        <div className="modal-body">
          {tab === 'Council' && (
            <CouncilTab
              settings={settings}
              onSave={onSave}
              models={models}
              council={council}
              activePresetId={activePresetId}
              onLoadPreset={onLoadPreset}
            />
          )}
          {tab === 'Personas' && (
            <div className="settings-section">
              <div className="settings-hint">Personas are coming in stage 6.</div>
            </div>
          )}
          {tab === 'Keys' && (
            <KeysTab settings={settings} onSave={onSave} onKeyModeChanged={onKeyModeChanged} />
          )}
        </div>
      </div>
    </div>
  );
}
