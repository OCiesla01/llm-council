import { useRef } from 'react';

/**
 * Accessible tab strip. tabs: [{key, content}], activeIndex, onSelect(index), ids from useTabIds().
 * Roving tabindex; Left/Right/Home/End move and select. A tab may carry a `title` (tooltip).
 * `listClass` / `tabClass` pick the look (default: the stage tabs).
 */
export default function TabBar({
  tabs,
  activeIndex,
  onSelect,
  ids,
  label,
  listClass = 'tabs',
  tabClass = 'tab',
}) {
  const refs = useRef([]);

  const move = (i) => {
    onSelect(i);
    refs.current[i]?.focus();
  };

  const onKeyDown = (e) => {
    const n = tabs.length;
    let next = null;
    if (e.key === 'ArrowRight') next = (activeIndex + 1) % n;
    else if (e.key === 'ArrowLeft') next = (activeIndex - 1 + n) % n;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = n - 1;
    if (next === null) return;
    e.preventDefault();
    move(next);
  };

  return (
    <div className={listClass} role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((t, i) => (
        <button
          key={t.key}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="tab"
          id={ids.tabId(i)}
          aria-selected={activeIndex === i}
          aria-controls={ids.panelId}
          tabIndex={activeIndex === i ? 0 : -1}
          className={`${tabClass} ${activeIndex === i ? 'active' : ''}`.trim()}
          title={t.title}
          onClick={() => onSelect(i)}
        >
          {t.content}
        </button>
      ))}
    </div>
  );
}
