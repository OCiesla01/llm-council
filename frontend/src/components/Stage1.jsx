import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { describeEntry, entryStatus } from '../council';
import StatusDot from './StatusDot';
import './Stage1.css';

export default function Stage1({ responses, council, showTitle = true }) {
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
      {showTitle && <h3 className="stage-title">Stage 1: Individual Responses</h3>}

      <div className="tabs">
        {items.map((item, i) => (
          <button
            key={i}
            className={`tab ${index === i ? 'active' : ''}`}
            onClick={() => setActiveTab(responses[i].member_id ?? i)}
          >
            <StatusDot status={entryStatus(responses[i])} />
            {item.label}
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
