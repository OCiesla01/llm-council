import { useEffect, useRef, useState } from 'react';

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

// Open dialogs, innermost last. Only the top one reacts to Escape and Tab,
// so a confirm dialog inside the Settings modal closes alone.
const stack = [];

function focusables(container) {
  return [...container.querySelectorAll(FOCUSABLE)].filter(
    (el) => el.tabIndex >= 0 && !el.closest('[inert]') && el.getClientRects().length > 0
  );
}

/** True while any dialog, popover or drawer managed by useDialogFocus is open. */
export function isDialogOpen() {
  return stack.length > 0;
}

// Where focus goes when the element that opened a dialog is gone (e.g. it was removed).
const DEFAULT_FALLBACK = '#message-input, .nav-toggle';

function tryFocus(el) {
  if (!el || !el.isConnected) return false;
  try {
    el.focus();
  } catch {
    return false;
  }
  return document.activeElement === el;
}

function focusFallback(selector) {
  // An outer dialog is still open: keep focus inside it.
  const outer = stack[stack.length - 1];
  if (outer) {
    const target = outer.container.querySelector('[data-autofocus]') || focusables(outer.container)[0];
    if (tryFocus(target) || tryFocus(outer.container)) return;
  }
  const selectors = [selector, DEFAULT_FALLBACK].filter(Boolean).join(',');
  for (const el of document.querySelectorAll(selectors)) {
    if (el.getClientRects().length > 0 && tryFocus(el)) return;
  }
}

function onKeyDown(e) {
  const top = stack[stack.length - 1];
  if (!top) return;
  if (e.key === 'Escape') {
    if (e.defaultPrevented || e.isComposing) return;
    e.preventDefault();
    top.onClose?.();
    return;
  }
  if (e.key !== 'Tab') return;
  const items = focusables(top.container);
  if (items.length === 0) {
    e.preventDefault();
    top.container.focus();
    return;
  }
  const first = items[0];
  const last = items[items.length - 1];
  const current = document.activeElement;
  if (!top.container.contains(current)) {
    e.preventDefault();
    (e.shiftKey ? last : first).focus();
  } else if (e.shiftKey && (current === first || current === top.container)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && current === last) {
    e.preventDefault();
    first.focus();
  }
}

/**
 * Dialog focus management for modals, popovers and drawers.
 * - Escape calls onClose (only for the innermost open dialog).
 * - Focus moves into the dialog on open: the element with data-autofocus, one that
 *   already has focus (autoFocus), or the first focusable element.
 * - Tab and Shift+Tab stay inside the dialog.
 * - Focus returns to the previously focused element on close. If that element is gone
 *   (removed, disabled), focus goes to an outer open dialog, else to `fallback` (a CSS
 *   selector), else to the message input or the menu button.
 * Attach the returned ref to the dialog container. `active` lets an always-mounted
 * element (the drawer) switch the behaviour on and off.
 */
export function useDialogFocus(onClose, active = true, fallback = null) {
  const containerRef = useRef(null);
  const onCloseRef = useRef(onClose);
  const fallbackRef = useRef(fallback);
  // Captured before commit, so it is the trigger even when a child uses autoFocus.
  const [initialTrigger] = useState(() => document.activeElement);

  useEffect(() => {
    onCloseRef.current = onClose;
    fallbackRef.current = fallback;
  });

  useEffect(() => {
    const container = containerRef.current;
    if (!active || !container) return undefined;

    const current = document.activeElement;
    const trigger = container.contains(current) ? initialTrigger : current;

    if (!container.contains(document.activeElement)) {
      const target = container.querySelector('[data-autofocus]') || focusables(container)[0];
      if (target) target.focus();
      else {
        container.setAttribute('tabindex', '-1');
        container.focus();
      }
    }

    const entry = { container, onClose: () => onCloseRef.current?.() };
    stack.push(entry);
    if (stack.length === 1) document.addEventListener('keydown', onKeyDown);

    return () => {
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
      if (stack.length === 0) document.removeEventListener('keydown', onKeyDown);
      // Only move focus if it is still inside the closing dialog or lost (body).
      const focused = document.activeElement;
      if (focused && focused !== document.body && !container.contains(focused)) return;
      if (trigger && trigger !== document.body && tryFocus(trigger)) return;
      focusFallback(fallbackRef.current);
    };
  }, [active, initialTrigger]);

  return containerRef;
}

/** True while the viewport matches the media query. */
export function useMediaQuery(query) {
  const [matches, setMatches] = useState(() => window.matchMedia?.(query).matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return undefined;
    const onChange = (e) => setMatches(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, [query]);
  return matches;
}
