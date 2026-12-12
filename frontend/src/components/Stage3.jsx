import ReactMarkdown from 'react-markdown';
import { describeEntry, entryStatus } from '../council';
import StatusDot from './StatusDot';
import CostBadge from './CostBadge';
import { forStage } from '../costs';
import './Stage3.css';

export default function Stage3({ finalResponse, council, usage }) {
  if (!finalResponse) {
    return null;
  }

  const item = describeEntry(finalResponse, council);
  const status = entryStatus(finalResponse);
  const running = status === 'waiting' || status === 'writing';

  return (
    <div className="stage stage3">
      <h3 className="stage-title">
        Stage 3: Final Council Answer
        <CostBadge records={forStage(usage, 3)} />
      </h3>
      <div className="final-response">
        <div className="chairman-label">
          <StatusDot status={status} />
          Chairman: {item.label}
          {item.model && item.model !== item.label ? ` (${item.model})` : ''}
        </div>
        {item.content && (
          <div className="final-text markdown-content">
            <ReactMarkdown>{item.content}</ReactMarkdown>
          </div>
        )}
        {!item.content && !item.error && running && (
          <div className="entry-note">
            {status === 'writing' ? 'Writing...' : 'Waiting for the chairman...'}
          </div>
        )}
        {item.error && (
          <div className={`entry-note ${status === 'error' ? 'is-error' : ''}`}>
            {status === 'cancelled' ? 'Cancelled' : `Error: ${item.error}`}
          </div>
        )}
      </div>
    </div>
  );
}
