import { useState } from 'react';
import ModelList from './ModelList';
import LoadError from './LoadError';
import { useDialogFocus } from '../useDialogFocus';
import {
  MIN_MEMBERS,
  WARN_MEMBERS,
  availability,
  newId,
  reasonText,
  sameComposition,
  firstLine,
  shortName,
} from '../councilState';
import './CouncilBar.css';

/** Floating panel: Escape closes, focus moves in and is trapped, then returns to the trigger. */
function Popover({ className = '', label, onClose, children }) {
  const ref = useDialogFocus(onClose);
  return (
    <div className={`popover ${className}`.trim()} role="dialog" aria-label={label} ref={ref}>
      {children}
    </div>
  );
}

/** The bar above the input: preset, member chips, chairman chip, "+", "Save as preset". */
export default function CouncilBar({
  council,
  onChange,
  presets,
  activePresetId,
  onSelectPreset,
  onSavePreset, // async (name, overwriteId|null) -> throws Error(detail)
  models, // list from /api/models or null
  modelIndex,
  keyMode,
  personas,
  disabled,
  loadFailed = false, // settings failed to load
  onRetryLoad = null,
}) {
  const [open, setOpen] = useState(null); // {type: 'member'|'chairman'|'add'|'save', uid?}
  const [saveName, setSaveName] = useState('');
  const [saveError, setSaveError] = useState('');
  const [saving, setSaving] = useState(false);

  if (!council) {
    return (
      <div className="council-bar">
        {loadFailed ? (
          <LoadError message="Could not load the council settings." onRetry={onRetryLoad} />
        ) : (
          'Loading council...'
        )}
      </div>
    );
  }

  const activePreset = presets.find((p) => p.id === activePresetId) || null;
  const dirty = !activePreset || !sameComposition(council, activePreset);
  const close = () => {
    setOpen(null);
    setSaveError('');
  };
  const personaOf = (id) => personas.find((p) => p.id === id) || null;
  const avail = (model) => availability(modelIndex, keyMode, model);

  const updateMember = (uid, patch) =>
    onChange({
      ...council,
      members: council.members.map((m) => (m.uid === uid ? { ...m, ...patch } : m)),
    });

  const pickModel = (model, apply) => {
    apply({ provider: model.provider, model: model.id });
    close();
  };

  const handleSave = async (overwriteId) => {
    const name = overwriteId ? activePreset.name : saveName.trim();
    if (!name) {
      setSaveError('Enter a name.');
      return;
    }
    setSaving(true);
    setSaveError('');
    try {
      await onSavePreset(name, overwriteId);
      setSaveName('');
      close();
    } catch (e) {
      setSaveError(e.message);
    } finally {
      setSaving(false);
    }
  };

  const openMember = open?.type === 'member' ? council.members.find((m) => m.uid === open.uid) : null;

  return (
    <div className="council-bar">
      {open && <div className="popover-backdrop" onClick={close} />}
      <div className="council-row">
        <select
          className="preset-select"
          aria-label="Council preset"
          disabled={disabled}
          value={dirty ? '' : activePresetId}
          onChange={(e) => {
            const p = presets.find((x) => x.id === e.target.value);
            if (p) onSelectPreset(p);
          }}
        >
          {dirty && (
            <option value="" disabled>
              {activePreset ? `${activePreset.name} (modified)` : 'Custom (unsaved)'}
            </option>
          )}
          {presets.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>

        <div className="chips">
          {council.members.map((m) => {
            const a = avail(m.model);
            const persona = personaOf(m.persona_id);
            return (
              <button
                key={m.uid}
                type="button"
                className={`chip${a.available ? '' : ' is-unavailable'}`}
                disabled={disabled}
                title={`${m.model}${persona ? ` - ${persona.name}: ${firstLine(persona.system_prompt)}` : ''}${a.available ? '' : ` - ${reasonText(a.reason)}, skipped when sending`}`}
                onClick={() => setOpen({ type: 'member', uid: m.uid })}
              >
                {shortName(m.model)}
                {persona && <span className="chip-persona"> - {persona.name}</span>}
                {!a.available && <span className="no-key-tag">{reasonText(a.reason)}</span>}
              </button>
            );
          })}
          <button
            type="button"
            className="chip chip-add"
            aria-label="Add member"
            title="Add member"
            disabled={disabled}
            onClick={() => setOpen({ type: 'add' })}
          >
            +
          </button>
        </div>

        {(() => {
          const c = council.chairman;
          const a = c ? avail(c.model) : null;
          return (
            <button
              type="button"
              className={`chip chip-chairman${a && !a.available ? ' is-unavailable' : ''}`}
              disabled={disabled}
              title={c ? c.model : 'No chairman'}
              onClick={() => setOpen({ type: 'chairman' })}
            >
              Chairman: {c ? shortName(c.model) : 'choose'}
              {a && !a.available && <span className="no-key-tag">{reasonText(a.reason)}</span>}
            </button>
          );
        })()}

        <button
          type="button"
          className="bar-btn"
          disabled={disabled}
          onClick={() => setOpen({ type: 'save' })}
        >
          Save as preset
        </button>
      </div>

      {council.members.length > WARN_MEMBERS && (
        <div className="bar-warning">
          {council.members.length} members: stage 2 cost grows with the square of the member count.
        </div>
      )}
      {council.members.length < MIN_MEMBERS && (
        <div className="bar-warning">A council needs at least {MIN_MEMBERS} members.</div>
      )}

      {open?.type === 'add' && (
        <Popover label="Add member" onClose={close}>
          <div className="popover-title">Add member</div>
          <ModelList
            models={models}
            autoFocus
            onPick={(m) =>
              pickModel(m, (pick) =>
                onChange({
                  ...council,
                  members: [...council.members, { uid: newId('u'), persona_id: null, ...pick }],
                })
              )
            }
          />
        </Popover>
      )}

      {open?.type === 'chairman' && (
        <Popover label="Chairman" onClose={close}>
          <div className="popover-title">Chairman (no persona)</div>
          <ModelList
            models={models}
            autoFocus
            selectedId={council.chairman?.model}
            onPick={(m) => pickModel(m, (pick) => onChange({ ...council, chairman: pick }))}
          />
        </Popover>
      )}

      {openMember && (
        <Popover label={`Member ${openMember.model}`} onClose={close}>
          <div className="popover-title">
            {openMember.model}
            <button
              type="button"
              className="bar-btn danger"
              onClick={() => {
                onChange({ ...council, members: council.members.filter((m) => m.uid !== openMember.uid) });
                close();
              }}
            >
              Remove
            </button>
          </div>
          {(personas.length > 0 || openMember.persona_id) && (
            <label className="popover-field">
              Persona
              <select
                value={openMember.persona_id ?? ''}
                onChange={(e) => updateMember(openMember.uid, { persona_id: e.target.value || null })}
              >
                <option value="">(no persona)</option>
                {personas.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="popover-sub">Change model</div>
          <ModelList
            models={models}
            autoFocus
            selectedId={openMember.model}
            onPick={(m) => pickModel(m, (pick) => updateMember(openMember.uid, pick))}
          />
        </Popover>
      )}

      {open?.type === 'save' && (
        <Popover className="popover-save" label="Save council as preset" onClose={close}>
          <div className="popover-title">Save council as preset</div>
          <div className="save-row">
            <input
              type="text"
              placeholder="New preset name"
              value={saveName}
              maxLength={60}
              onChange={(e) => setSaveName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229 && handleSave(null)}
              data-autofocus
            />
            <button type="button" className="bar-btn primary" disabled={saving} onClick={() => handleSave(null)}>
              Save new
            </button>
          </div>
          {activePreset && (
            <button type="button" className="bar-btn" disabled={saving} onClick={() => handleSave(activePreset.id)}>
              Overwrite &quot;{activePreset.name}&quot;
            </button>
          )}
          {saveError && <div className="bar-error">{saveError}</div>}
        </Popover>
      )}
    </div>
  );
}
