import { sum, format, describeSum, useCurrency } from '../costs';
import './CostBadge.css';

/**
 * Small cost label. `records` is an array of usage records (null/empty -> nothing).
 */
export default function CostBadge({ records, prefix = '' }) {
  const { currency, rate } = useCurrency();
  if (!records || records.length === 0) return null;
  const s = sum(records);
  const text = format(s, currency, rate);
  if (!text) return null;
  return (
    <span
      className={`cost-badge ${s.known === 0 ? 'is-unknown' : ''}`}
      title={describeSum(s)}
    >
      {prefix}
      {text}
    </span>
  );
}
