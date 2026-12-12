import { useId } from 'react';
import { useDialogFocus } from '../useDialogFocus';
import './ConfirmDialog.css';

/**
 * In-app replacement for window.confirm.
 * Props: title, message, items (optional list), confirmLabel, cancelLabel, danger,
 * onConfirm, onCancel. Escape and a click on the overlay cancel.
 */
export default function ConfirmDialog({
  title,
  message,
  items,
  confirmLabel = 'OK',
  cancelLabel = 'Cancel',
  danger = false,
  onConfirm,
  onCancel,
}) {
  const ref = useDialogFocus(onCancel);
  const titleId = useId();
  const messageId = useId();
  return (
    <div
      className="confirm-overlay"
      onMouseDown={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div
        className="confirm-dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={message ? messageId : undefined}
        ref={ref}
      >
        <h2 id={titleId}>{title}</h2>
        {message && (
          <p id={messageId} className="confirm-message">
            {message}
          </p>
        )}
        {items && items.length > 0 && (
          <ul className="confirm-items">
            {items.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        )}
        <div className="confirm-actions">
          <button type="button" className="bar-btn" data-autofocus onClick={onCancel}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`bar-btn ${danger ? 'danger-solid' : 'primary'}`}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
