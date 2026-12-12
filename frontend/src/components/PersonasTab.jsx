import { useState } from 'react';
import { api } from '../api';
import { firstLine, personaIdFromName } from '../councilState';
import { useConfirm } from '../useConfirm';

const MAX_PERSONAS = 30;
const NAME_MAX = 40;
const PROMPT_MAX = 4000;

function validate(form) {
  const name = form.name.trim();
  const prompt = form.prompt.trim();
  if (!name) return 'Enter a name.';
  if (name.length > NAME_MAX) return `Name is at most ${NAME_MAX} characters.`;
  if (!prompt) return 'Enter a prompt.';
  if (prompt.length > PROMPT_MAX) return `Prompt is at most ${PROMPT_MAX} characters.`;
  return '';
}

/** Settings > Personas: list, add, edit, delete, restore starters. */
export default function PersonasTab({ settings, onSave, council }) {
  const [form, setForm] = useState(null); // {id|null, name, prompt}
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirm, confirmDialog] = useConfirm();

  const personas = settings.personas || [];
  const presets = settings.presets || [];

  const run = async (patch) => {
    setError('');
    setBusy(true);
    try {
      await onSave(patch);
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const startAdd = () => {
    setError('');
    setForm({ id: null, name: '', prompt: '' });
  };

  const startEdit = (p) => {
    setError('');
    setForm({ id: p.id, name: p.name, prompt: p.system_prompt });
  };

  const submit = async () => {
    const problem = validate(form);
    if (problem) {
      setError(problem);
      return;
    }
    const name = form.name.trim();
    const system_prompt = form.prompt.trim();
    let next;
    if (form.id) {
      next = personas.map((p) => (p.id === form.id ? { ...p, name, system_prompt } : p));
    } else {
      if (personas.length >= MAX_PERSONAS) {
        setError(`At most ${MAX_PERSONAS} personas.`);
        return;
      }
      const id = personaIdFromName(name, new Set(personas.map((p) => p.id)));
      next = [...personas, { id, name, system_prompt }];
    }
    if (await run({ personas: next })) setForm(null);
  };

  const remove = async (p) => {
    const usedIn = presets.filter((x) => (x.members || []).some((m) => m.persona_id === p.id));
    const inCouncil = !!council?.members?.some((m) => m.persona_id === p.id);
    let message = `Persona "${p.name}" will be deleted.`;
    if (usedIn.length > 0 || inCouncil) {
      message += ` Members using it${inCouncil ? ' (including the active council)' : ''} will have no persona.`;
    }
    const ok = await confirm({
      title: 'Delete persona?',
      message,
      items: usedIn.length > 0 ? usedIn.map((x) => `Used in preset: ${x.name}`) : null,
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;
    const patch = { personas: personas.filter((x) => x.id !== p.id) };
    if (usedIn.length > 0) {
      patch.presets = presets.map((x) =>
        (x.members || []).some((m) => m.persona_id === p.id)
          ? { ...x, members: x.members.map((m) => (m.persona_id === p.id ? { ...m, persona_id: null } : m)) }
          : x
      );
    }
    if (await run(patch) && form?.id === p.id) setForm(null);
  };

  const restoreStarters = async () => {
    setError('');
    setBusy(true);
    try {
      const { personas: starters } = await api.getPersonaDefaults();
      const have = new Set(personas.map((p) => p.id));
      const missing = starters.filter((s) => !have.has(s.id));
      if (missing.length === 0) {
        setError('All starter personas are already present.');
        return;
      }
      await onSave({ personas: [...personas, ...missing] });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="settings-section">
      <h3>Personas</h3>
      <div className="settings-hint">
        A persona is a system prompt that shapes how a council member answers in Stage 1. Assign
        one per member in the council bar. The chairman has no persona.
      </div>
      {personas.length === 0 && <div className="settings-hint">No personas yet.</div>}
      <ul className="preset-list">
        {personas.map((p) => (
          <li key={p.id} className={form?.id === p.id ? 'is-active' : ''}>
            <div className="preset-main">
              <strong>{p.name}</strong>
              <span className="settings-hint persona-line">{firstLine(p.system_prompt)}</span>
            </div>
            <div className="preset-actions">
              <button type="button" className="bar-btn" disabled={busy} onClick={() => startEdit(p)}>
                Edit
              </button>
              <button type="button" className="bar-btn danger" disabled={busy} onClick={() => remove(p)}>
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>

      {form ? (
        <div className="persona-form">
          <label>
            Name
            <input
              type="text"
              value={form.name}
              maxLength={NAME_MAX}
              autoFocus
              placeholder="e.g. Critic"
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label>
            Prompt
            <textarea
              rows={6}
              value={form.prompt}
              onChange={(e) => setForm({ ...form, prompt: e.target.value })}
              placeholder="You are a ... Answer from this point of view."
            />
          </label>
          <div className={`settings-hint${form.prompt.length > PROMPT_MAX ? ' is-over' : ''}`}>
            {form.prompt.length} / {PROMPT_MAX}
            {form.id
              ? ` - id: ${form.id} (fixed)`
              : form.name.trim() &&
                ` - id: ${personaIdFromName(form.name, new Set(personas.map((p) => p.id)))}`}
          </div>
          <div className="preset-actions">
            <button type="button" className="bar-btn primary" disabled={busy} onClick={submit}>
              {form.id ? 'Save' : 'Add'}
            </button>
            <button
              type="button"
              className="bar-btn"
              onClick={() => {
                setForm(null);
                setError('');
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="preset-actions">
          <button
            type="button"
            className="bar-btn primary"
            disabled={busy || personas.length >= MAX_PERSONAS}
            onClick={startAdd}
          >
            Add persona
          </button>
          <button type="button" className="bar-btn" disabled={busy} onClick={restoreStarters}>
            Restore starters
          </button>
        </div>
      )}
      {personas.length >= MAX_PERSONAS && (
        <div className="settings-hint">Limit of {MAX_PERSONAS} personas reached.</div>
      )}
      {error && <div className="bar-error">{error}</div>}
      {confirmDialog}
    </div>
  );
}
