import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { describeEntry } from '../council';
import './Stage1.css';

export default function Stage1({ responses, council }) {
  const [activeTab, setActiveTab] = useState(0);

  if (!responses || responses.length === 0) {
    return null;
  }

  const items = responses.map((r) => describeEntry(r, council));
  const active = items[Math.min(activeTab, items.length - 1)];

  return (
    <div className="stage stage1">
      <h3 className="stage-title">Stage 1: Individual Responses</h3>

      <div className="tabs">
        {items.map((item, index) => (
          <button
            key={index}
            className={`tab ${activeTab === index ? 'active' : ''}`}
            onClick={() => setActiveTab(index)}
          >
            {item.label}
            {item.error ? ' (error)' : ''}
          </button>
        ))}
      </div>

      <div className="tab-content">
        <div className="model-name">{active.model}</div>
        {active.error ? (
          <div className="response-text">Error: {active.error}</div>
        ) : (
          <div className="response-text markdown-content">
            <ReactMarkdown>{active.content || ''}</ReactMarkdown>
          </div>
        )}
      </div>
    </div>
  );
}
