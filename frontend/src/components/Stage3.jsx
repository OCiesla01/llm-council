import ReactMarkdown from 'react-markdown';
import { describeEntry } from '../council';
import './Stage3.css';

export default function Stage3({ finalResponse, council }) {
  if (!finalResponse) {
    return null;
  }

  const item = describeEntry(finalResponse, council);

  return (
    <div className="stage stage3">
      <h3 className="stage-title">Stage 3: Final Council Answer</h3>
      <div className="final-response">
        <div className="chairman-label">
          Chairman: {item.label}
          {item.model && item.model !== item.label ? ` (${item.model})` : ''}
        </div>
        {item.content === null && item.error ? (
          <div className="final-text">Error: {item.error}</div>
        ) : (
          <div className="final-text markdown-content">
            <ReactMarkdown>{item.content || ''}</ReactMarkdown>
          </div>
        )}
      </div>
    </div>
  );
}
