/** Sidebar helpers: group conversations by local date and format a short date/time. */

export const GROUP_ORDER = ['Today', 'Yesterday', 'Earlier this week', 'Older'];

const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());

function parse(iso) {
  // Naive timestamps (no Z or offset) are UTC; aware ones are left as they are.
  const aware = typeof iso === 'string' && /(Z|[+-]\d{2}:?\d{2})$/i.test(iso);
  const d = iso ? new Date(typeof iso === 'string' && !aware ? `${iso}Z` : iso) : null;
  return d && !Number.isNaN(d.getTime()) ? d : null;
}

/** Group label of a date; "this week" starts on Monday (local time). */
export function groupOf(iso, now = new Date()) {
  const d = parse(iso);
  if (!d) return 'Older';
  const today = startOfDay(now);
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const weekStart = new Date(today);
  weekStart.setDate(today.getDate() - ((today.getDay() + 6) % 7));
  if (d >= today) return 'Today';
  if (d >= yesterday) return 'Yesterday';
  if (d >= weekStart) return 'Earlier this week';
  return 'Older';
}

/** [{label, items}] in GROUP_ORDER, newest first inside a group; empty groups are left out. */
export function groupConversations(conversations, now = new Date()) {
  const sorted = [...conversations].sort(
    (a, b) => (parse(b.created_at)?.getTime() ?? 0) - (parse(a.created_at)?.getTime() ?? 0)
  );
  const byLabel = new Map(GROUP_ORDER.map((l) => [l, []]));
  for (const c of sorted) byLabel.get(groupOf(c.created_at, now)).push(c);
  return GROUP_ORDER.map((label) => ({ label, items: byLabel.get(label) })).filter(
    (g) => g.items.length > 0
  );
}

/** "14:05" for today and yesterday; "Dec 9, 14:05" otherwise; "" for a missing date. */
export function shortDateTime(iso, now = new Date()) {
  const d = parse(iso);
  if (!d) return '';
  const time = d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  const label = groupOf(iso, now);
  if (label === 'Today' || label === 'Yesterday') return time;
  const day = d.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}),
  });
  return `${day}, ${time}`;
}
