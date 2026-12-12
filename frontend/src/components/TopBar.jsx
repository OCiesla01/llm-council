import { formatMonth } from '../costs';
import './TopBar.css';

export default function TopBar({
  currency, // chosen: 'USD' | 'PLN'
  onCurrencyChange,
  exchange, // {rate, effective_date, stale, error} | null
  refreshing,
  onRefreshRate,
  summary, // {month, cost_usd, calls, unknown_calls, estimated} | null
  theme, // effective: 'light' | 'dark'
  onToggleTheme,
  onOpenSettings,
  onToggleNav,
  navOpen = false,
  notice = null, // short message (e.g. a failed save), cleared by App
}) {
  const rate = exchange?.rate ?? null;
  const fallback = currency === 'PLN' && rate === null;
  const shown = fallback ? 'USD' : currency;

  const errorNote = exchange?.error ? ` (${exchange.error})` : '';
  const rateTitle =
    rate !== null
      ? `1 USD = ${rate.toFixed(4)} PLN (NBP, ${exchange.effective_date ?? 'unknown date'})${errorNote}. Click to refresh.`
      : `No exchange rate available${errorNote}. Click to retry.`;

  const monthText = formatMonth(summary, shown, rate);

  return (
    <header className="topbar">
      <div className="topbar-group">
        <button
          type="button"
          className="topbar-btn nav-toggle"
          onClick={onToggleNav}
          aria-label="Conversations"
          aria-expanded={navOpen}
          aria-controls="sidebar"
        >
          ☰
        </button>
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

      <div className="topbar-group">
        <span className="topbar-note is-warn" role="status">
          {notice}
        </span>
        <button
          type="button"
          className="topbar-btn"
          onClick={onToggleTheme}
          aria-label="Toggle light/dark theme"
          title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? '☀' : '☾'}
        </button>
        <button type="button" className="topbar-btn" onClick={onOpenSettings}>
          Settings
        </button>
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
      </div>
    </header>
  );
}
