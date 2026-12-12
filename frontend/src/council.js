/**
 * Helpers that resolve stage entries to display info.
 * Current format: entries carry member_id, resolved through msg.council.
 * Legacy format (old saved conversation): entries carry model / response / ranking.
 */

export function resolveMember(council, memberId) {
  if (!council) return null;
  if (memberId === 'chairman') return council.chairman || null;
  return (council.members || []).find((m) => m.id === memberId) || null;
}

/**
 * Normalize a stage entry to {label, model, content, error}.
 * Falls back to the legacy shape when there is no member_id.
 */
export function describeEntry(entry, council) {
  if (entry.member_id === undefined && entry.model !== undefined) {
    return {
      label: entry.model.split('/')[1] || entry.model,
      model: entry.model,
      content: entry.response ?? entry.ranking ?? null,
      error: null,
    };
  }
  const member = resolveMember(council, entry.member_id);
  return {
    label: member?.label || entry.member_id || '?',
    model: member?.model || '',
    content: entry.content ?? null,
    error: entry.error ?? null,
  };
}

/**
 * Status of a stage entry: waiting | writing | done | error | cancelled.
 * Live entries carry an explicit `status`; persisted ones are derived.
 */
export function entryStatus(entry) {
  if (!entry) return 'waiting';
  if (entry.status) return entry.status;
  if (entry.error === 'Cancelled') return 'cancelled';
  if (entry.error) return 'error';
  return 'done';
}

export const STATUS_TITLES = {
  waiting: 'Waiting',
  writing: 'Writing',
  done: 'Done',
  error: 'Error',
  cancelled: 'Cancelled',
};
