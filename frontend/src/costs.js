/**
 * Cost helpers. All stored amounts are USD; PLN is a display conversion only.
 * Usage record: {member_id, stage: 1|2|3|"title", provider, model,
 *   input_tokens, output_tokens, cost_usd, cost_source: "provider"|"estimated"|"unknown"}
 */
import { createContext, useContext } from 'react';

// {currency: 'USD'|'PLN' (effective, after fallback), rate: number|null}
export const CurrencyContext = createContext({ currency: 'USD', rate: null });

export function useCurrency() {
  return useContext(CurrencyContext);
}

const isUnknown = (r) => r.cost_source === 'unknown' || r.cost_usd == null;

export function forStage(usage, stage) {
  if (!Array.isArray(usage)) return null;
  return usage.filter((r) => r.stage === stage);
}

export function forMember(usage, stage, memberId) {
  if (!Array.isArray(usage)) return null;
  return usage.filter((r) => r.stage === stage && r.member_id === memberId);
}

/** Sum records. `count` = number of records, `known` = records with a cost. */
export function sum(records) {
  const out = {
    cost_usd: 0,
    has_estimated: false,
    has_unknown: false,
    input_tokens: 0,
    output_tokens: 0,
    count: 0,
    known: 0,
  };
  for (const r of records || []) {
    out.count += 1;
    out.input_tokens += r.input_tokens || 0;
    out.output_tokens += r.output_tokens || 0;
    if (isUnknown(r)) {
      out.has_unknown = true;
    } else {
      out.known += 1;
      out.cost_usd += r.cost_usd;
      if (r.cost_source === 'estimated') out.has_estimated = true;
    }
  }
  return out;
}

/** Amounts below 0.01 get four decimals, others two. */
export function formatAmount(usd, currency = 'USD', rate = null) {
  const usePln = currency === 'PLN' && typeof rate === 'number';
  const value = usePln ? usd * rate : usd;
  const digits = Math.abs(value) < 0.01 ? 4 : 2;
  const num = value.toFixed(digits);
  return usePln ? `${num} zł` : `$${num}`;
}

/**
 * Format a sum() result (or a single record wrapped via sum([r])).
 * "~" = contains estimated values, ">=" sign = some calls have unknown cost,
 * "?" = nothing known (single unknown record or only unknown records).
 */
export function format(s, currency = 'USD', rate = null) {
  if (!s || s.count === 0) return '';
  if (s.known === 0) return '?';
  let prefix = '';
  if (s.has_unknown) prefix += '≥';
  if (s.has_estimated) prefix += '~';
  return prefix + formatAmount(s.cost_usd, currency, rate);
}

export function describeSum(s) {
  if (!s || s.count === 0) return '';
  const parts = [];
  if (s.known === 0) parts.push('Cost unknown (no price available)');
  else {
    parts.push('Cost reported by the provider or computed from tokens');
    if (s.has_estimated) parts.push('~ estimated from the price list');
    if (s.has_unknown) parts.push('≥ at least this much: some calls have unknown cost');
  }
  parts.push(`${formatTokens(s.input_tokens)} in / ${formatTokens(s.output_tokens)} out tokens`);
  return parts.join('\n');
}

/** Tooltip text for a per-member cost ("Cost: ~$0.0012 (1,234 in / 567 out tokens)"). */
export function costTitle(records, currency = 'USD', rate = null) {
  if (!records || records.length === 0) return undefined;
  const s = sum(records);
  const text = format(s, currency, rate);
  if (!text) return undefined;
  return `Cost: ${text} (${formatTokens(s.input_tokens)} in / ${formatTokens(s.output_tokens)} out tokens)`;
}

export function formatTokens(n) {
  return new Intl.NumberFormat('en-US').format(n || 0);
}

/** Sum of all usage records across assistant messages; null if none carry usage. */
export function conversationUsage(messages) {
  const all = [];
  let any = false;
  for (const m of messages || []) {
    if (m.role === 'assistant' && Array.isArray(m.usage)) {
      any = true;
      all.push(...m.usage);
    }
  }
  return any ? all : null;
}

/** "This month" text for a usage summary; null when there is no summary. */
export function formatMonth(summary, currency = 'USD', rate = null) {
  if (!summary) return null;
  if (summary.calls > 0 && summary.unknown_calls === summary.calls) return '?';
  const prefix = (summary.unknown_calls > 0 ? '≥' : '') + (summary.estimated ? '~' : '');
  return prefix + formatAmount(summary.cost_usd, currency, rate);
}
