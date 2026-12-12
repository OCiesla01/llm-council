import { STATUS_TITLES } from '../council';
import './StatusDot.css';

export default function StatusDot({ status }) {
  const title = STATUS_TITLES[status] || status;
  return (
    <span
      className={`status-dot status-${status}`}
      role="img"
      aria-label={title}
      title={title}
    />
  );
}
