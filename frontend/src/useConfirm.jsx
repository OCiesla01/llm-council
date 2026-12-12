import { useCallback, useEffect, useRef, useState } from 'react';
import ConfirmDialog from './components/ConfirmDialog';

/**
 * Promise API: `const [confirm, dialog] = useConfirm();` then
 * `if (await confirm({title, message, items, confirmLabel, danger})) ...`.
 * Render `{dialog}` once in the component.
 */
export function useConfirm() {
  const [opts, setOpts] = useState(null);
  const resolveRef = useRef(null);

  // Unmounting while a dialog is open must not leave the caller's promise pending.
  useEffect(
    () => () => {
      resolveRef.current?.(false);
      resolveRef.current = null;
    },
    []
  );

  const confirm = useCallback(
    (options) =>
      new Promise((resolve) => {
        resolveRef.current?.(false);
        resolveRef.current = resolve;
        setOpts(options);
      }),
    []
  );

  const settle = (value) => {
    resolveRef.current?.(value);
    resolveRef.current = null;
    setOpts(null);
  };

  const dialog = opts ? (
    <ConfirmDialog {...opts} onConfirm={() => settle(true)} onCancel={() => settle(false)} />
  ) : null;
  return [confirm, dialog];
}
