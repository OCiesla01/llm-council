import { formatAmount } from '../costs';
import './TopBar.css';

export default function TopBar({
  currency, // chosen: 'USD' | 'PLN'
  onCurrencyChange,
  exchange, // {rate, effective_date, stale, error} | null
  refreshing,
  onRefreshRate,
  summary, // {month, cost_usd, calls, unknown_calls, estimated} | null
}) {
  const rate = exchange?.rate ?? null;
  const fallback = currency === 'PLN' && rate === null;
  const shown = fallback ? 'USD' : currency;

  const errorNote = exchange?.error ? ` (${exchange.error})` : '';
  const rateTitle =
    rate !== null
      ? `1 USD = ${rate.toFixed(4)} PLN (NBP, ${exchange.effective_date ?? 'unknown date'})${errorNote}. Click to refresh.`
      : `No exchange rate available${errorNote}. Click to retry.`;

  let monthText = null;
  if (summary) {
    if (summary.calls > 0 && summary.unknown_calls === summary.calls) {
      monthText = '?';
    } else {
      const prefix = (summary.unknown_calls > 0 ? '≥' : '') + (summary.estimated ? '~' : '');
      monthText = prefix + formatAmount(summary.cost_usd, shown, rate);
    }
  }

  return (
    <header className="topbar">
      <div className="topbar-group">
        <div className="currency-toggle" role="group" aria-label="Display currency">
          {['USD', 'PLN'].map((c) => (
            <button
              key={c}
              type="button"
              className={currency === c ? 'active' : ''}
              aria-pressed={currency === c}
              onClick={() => onCurrencyChange(c)}
            >
              {c}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="rate-refresh"
          title={rateTitle}
          aria-label="Refresh exchange rate"
          disabled={refreshing}
          onClick={onRefreshRate}
        >
          {refreshing ? <span className="spinner small" /> : '↻'}
        </button>
        <span
          className={`topbar-rate${exchange?.stale ? ' is-stale' : ''}${rate === null ? ' is-missing' : ''}`}
          title={rateTitle}
        >
          {rate !== null
            ? `1 USD = ${rate.toFixed(4)} PLN · NBP ${exchange.effective_date ?? 'unknown date'}`
            : 'No USD/PLN rate'}
        </span>
        {exchange?.stale && exchange.effective_date && (
          <span className="topbar-note is-warn">rate from {exchange.effective_date}</span>
        )}
        {fallback && <span className="topbar-note is-warn">no PLN rate - showing USD</span>}
      </div>

      {monthText && (
        <div
          className="topbar-month"
          title={`${summary.calls} calls this month${
            summary.unknown_calls ? `, ${summary.unknown_calls} with unknown cost` : ''
          }`}
        >
          This month: <strong>{monthText}</strong>
        </div>
      )}
    </header>
  );
}
