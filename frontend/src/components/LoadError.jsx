/** Short load-failure message with a Retry button. */
export default function LoadError({ message, onRetry }) {
  return (
    <div className="load-error" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="bar-btn" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}
