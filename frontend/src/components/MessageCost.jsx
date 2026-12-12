import { sum, forStage, format, formatTokens, useCurrency } from '../costs';
import CostBadge from './CostBadge';
import './CostBadge.css';

const STAGES = [
  [1, 'Stage 1'],
  [2, 'Stage 2'],
  [3, 'Stage 3'],
  ['title', 'Title'],
];

/** Message total with per-stage breakdown and token counts. */
export default function MessageCost({ usage }) {
  const { currency, rate } = useCurrency();
  if (!Array.isArray(usage) || usage.length === 0) return null;
  const total = sum(usage);
  return (
    <div className="message-cost">
      <div>
        <span className="message-cost-total">Message total:</span>
        <CostBadge records={usage} />
        <span>
          {' '}
          &middot; {formatTokens(total.input_tokens)} in / {formatTokens(total.output_tokens)} out
          tokens
        </span>
      </div>
      <div className="message-cost-breakdown">
        {STAGES.map(([key, label]) => {
          const recs = forStage(usage, key);
          if (!recs.length) return null;
          const s = sum(recs);
          return (
            <span
              key={key}
              title={`${formatTokens(s.input_tokens)} in / ${formatTokens(s.output_tokens)} out tokens`}
            >
              {label}: {format(s, currency, rate)}
            </span>
          );
        })}
      </div>
    </div>
  );
}
