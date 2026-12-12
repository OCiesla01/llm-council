import { useState } from 'react';
import { formatAmount } from '../costs';
import { useCurrency } from '../costs';
import { reasonText } from '../councilState';
import { useModelsStatus } from '../loadStatus';
import LoadError from './LoadError';
import './ModelList.css';

const LIMIT = 80;

function price(value, currency, rate) {
  return typeof value === 'number' ? formatAmount(value, currency, rate) : '-';
}

/**
 * Searchable model list: name, provider, price per 1M tokens (in / out).
 * With `onPick` rows are selectable; unavailable models are greyed and disabled.
 */
export default function ModelList({ models, onPick, selectedId, autoFocus = false }) {
  const [query, setQuery] = useState('');
  const { currency, rate } = useCurrency();
  const status = useModelsStatus();

  if (!models) {
    return status.failed ? (
      <LoadError message="Could not load models." onRetry={status.retry} />
    ) : (
      <div className="model-list-empty">Loading models...</div>
    );
  }

  const q = query.trim().toLowerCase();
  const filtered = models
    .filter((m) => !q || `${m.id} ${m.name} ${m.provider}`.toLowerCase().includes(q))
    .sort((a, b) => a.provider.localeCompare(b.provider) || a.name.localeCompare(b.name));
  const shown = filtered.slice(0, LIMIT);

  return (
    <div className="model-list">
      <input
        type="search"
        className="model-search"
        placeholder="Search models or providers..."
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        data-autofocus={autoFocus ? '' : undefined}
      />
      <div className="model-list-head">
        <span>Model</span>
        <span>Provider</span>
        <span title="USD per 1M tokens, converted for display">Price / 1M tok (in / out)</span>
      </div>
      <ul className="model-rows">
        {shown.map((m) => {
          const disabled = !m.available;
          const Row = onPick ? 'button' : 'div';
          return (
            <li key={m.id}>
              <Row
                type={onPick ? 'button' : undefined}
                className={`model-row${disabled ? ' is-unavailable' : ''}${
                  m.id === selectedId ? ' is-selected' : ''
                }`}
                disabled={onPick ? disabled : undefined}
                onClick={onPick ? () => onPick(m) : undefined}
                title={m.id}
              >
                <span className="model-name-cell">
                  {m.name}
                  {disabled && <span className="no-key-tag">{reasonText(m.reason)}</span>}
                </span>
                <span>{m.provider}</span>
                <span className="model-price">
                  {price(m.input_usd_per_mtok, currency, rate)} /{' '}
                  {price(m.output_usd_per_mtok, currency, rate)}
                </span>
              </Row>
            </li>
          );
        })}
      </ul>
      {filtered.length === 0 && <div className="model-list-empty">No matching models.</div>}
      {filtered.length > LIMIT && (
        <div className="model-list-empty">
          Showing {LIMIT} of {filtered.length} - refine the search.
        </div>
      )}
    </div>
  );
}
