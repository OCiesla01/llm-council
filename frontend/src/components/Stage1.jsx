import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { describeEntry, entryStatus } from '../council';
import StatusDot from './StatusDot';
import CostBadge from './CostBadge';
import { forMember, forStage } from '../costs';
import './Stage1.css';

export default function Stage1({ responses, council, usage, showTitle = true }) {
  const [activeTab, setActiveTab] = useState(null); // selected member_id

  if (!responses || responses.length === 0) {
    return null;
  }

  const items = responses.map((r) => describeEntry(r, council));
  const found = responses.findIndex((r, i) => (r.member_id ?? i) === activeTab);
  const index = found >= 0 ? found : 0;
  const active = items[index];
  const status = entryStatus(responses[index]);

  return (
    <div className="stage stage1">
      {showTitle && (
        <h3 className="stage-title">
          Stage 1: Individual Responses
          <CostBadge records={forStage(usage, 1)} />
        </h3>
      )}

      <div className="tabs">
        {items.map((item, i) => (
          <button
            key={responses[i].member_id ?? i}
            className={`tab ${index === i ? 'active' : ''}`}
            onClick={() => setActiveTab(responses[i].member_id ?? i)}
          >
            <StatusDot status={entryStatus(responses[i])} />
            {item.label}
            <CostBadge records={forMember(usage, 1, responses[i].member_id)} />
          </button>
        ))}
      </div>

      <div className="tab-content">
        <div className="model-name">{active.model}</div>
        {active.content && (
          <div className="response-text markdown-content">
            <ReactMarkdown>{active.content}</ReactMarkdown>
          </div>
        )}
        {!active.content && !active.error && (
          <div className="entry-note">
            {status === 'waiting' ? 'Waiting...' : status === 'writing' ? 'Writing...' : ''}
          </div>
        )}
        {active.error && (
          <div className={`entry-note ${status === 'error' ? 'is-error' : ''}`}>
            {status === 'cancelled' ? 'Cancelled' : `Error: ${active.error}`}
          </div>
        )}
      </div>
    </div>
  );
}
