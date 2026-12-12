/**
 * Pure reducer for live (streamed) conversations.
 * applyEvent(conv, event) returns a new conversation; nothing is mutated.
 * The last message of `conv` is the assistant message being streamed.
 */

const RUNNING = ['waiting', 'writing'];
const STAGE_KEY = { 1: 'stage1', 2: 'stage2', 3: 'stage3' };

export function newAssistantMessage() {
  return {
    role: 'assistant',
    status: 'streaming',
    phase: null,
    error: null,
    council: null,
    stage1: null,
    stage2: null,
    stage2_skipped: false,
    stage3: null,
    label_to_member: null,
    aggregate_rankings: null,
    usage: [],
  };
}

// Add a usage record, replacing an earlier one for the same stage + member.
function addUsage(msg, record) {
  if (!record) return msg;
  const usage = (msg.usage || []).filter(
    (r) => !(r.stage === record.stage && r.member_id === record.member_id)
  );
  return { ...msg, usage: [...usage, record] };
}

const waitingEntry = (memberId) => ({
  member_id: memberId,
  content: null,
  error: null,
  status: 'waiting',
});

// Persisted entries get an explicit status so live and loaded data look the same.
function withStatus(entries) {
  return (entries || []).map((e) => ({
    ...e,
    status: e.error === 'Cancelled' ? 'cancelled' : e.error ? 'error' : 'done',
  }));
}

function updateLast(conv, fn) {
  const messages = conv.messages;
  if (messages.length === 0) return conv;
  const last = messages[messages.length - 1];
  if (last.role !== 'assistant') return conv;
  return { ...conv, messages: [...messages.slice(0, -1), fn(last)] };
}

// Update (or create) one member entry of a stage.
function patchEntry(msg, stage, memberId, patch) {
  const key = STAGE_KEY[stage];
  if (!key) return msg;
  const apply = (entry) => {
    const base = entry || waitingEntry(memberId);
    return { ...base, ...(typeof patch === 'function' ? patch(base) : patch) };
  };
  if (stage === 3) {
    return { ...msg, stage3: apply(msg.stage3) };
  }
  const list = msg[key] || [];
  const idx = list.findIndex((e) => e.member_id === memberId);
  const next =
    idx === -1
      ? [...list, apply(null)]
      : list.map((e, i) => (i === idx ? apply(e) : e));
  return { ...msg, [key]: next };
}

function finishRunning(msg, status, errorText) {
  const fix = (e) =>
    e && RUNNING.includes(e.status ?? 'done')
      ? { ...e, status, error: e.error ?? errorText }
      : e;
  return {
    ...msg,
    stage1: msg.stage1 ? msg.stage1.map(fix) : msg.stage1,
    stage2: msg.stage2 ? msg.stage2.map(fix) : msg.stage2,
    stage3: fix(msg.stage3),
  };
}

export function applyEvent(conv, event) {
  if (!conv) return conv;
  switch (event.type) {
    case 'stage1_start':
      return updateLast(conv, (m) => {
        const council = event.metadata?.council ?? m.council;
        return {
          ...m,
          council,
          phase: 'stage1',
          stage1: (council?.members || []).map((mem) => waitingEntry(mem.id)),
        };
      });

    case 'member_delta':
      return updateLast(conv, (m) =>
        patchEntry(m, event.stage, event.member_id, (e) => ({
          content: (e.content || '') + event.text,
          status: 'writing',
        }))
      );

    case 'member_complete':
      return updateLast(conv, (m) =>
        addUsage(
          patchEntry(m, event.stage, event.member_id, (e) => ({
            status: e.status === 'error' ? 'error' : 'done',
          })),
          event.usage
        )
      );

    case 'member_error':
      return updateLast(conv, (m) =>
        addUsage(
          patchEntry(m, event.stage, event.member_id, {
            status: 'error',
            error: event.message || 'Error',
          }),
          event.usage
        )
      );

    case 'stage1_complete':
      return updateLast(conv, (m) => ({
        ...m,
        stage1: withStatus(event.data),
        council: event.metadata?.council ?? m.council,
      }));

    case 'stage2_start':
      return updateLast(conv, (m) => {
        const l2m = event.metadata?.label_to_member ?? null;
        const set = new Set(l2m ? Object.values(l2m) : []);
        // Council order, matching the order of stage2_complete data
        const councilIds = (m.council?.members ?? []).map((x) => x.id).filter((id) => set.has(id));
        const ids = councilIds.length === set.size ? councilIds : [...set];
        return {
          ...m,
          phase: 'stage2',
          label_to_member: l2m,
          stage2: ids.map(waitingEntry),
        };
      });

    case 'stage2_complete':
      return updateLast(conv, (m) => ({
        ...m,
        stage2: withStatus(event.data),
        label_to_member: event.metadata?.label_to_member ?? m.label_to_member,
        aggregate_rankings: event.metadata?.aggregate_rankings ?? null,
        stage2_skipped: !!event.metadata?.skipped,
      }));

    case 'stage3_start':
      return updateLast(conv, (m) => ({
        ...m,
        phase: 'stage3',
        stage3: m.stage3 ?? waitingEntry('chairman'),
      }));

    case 'stage3_complete':
      return updateLast(conv, (m) => ({
        ...m,
        stage3: event.data
          ? withStatus([event.data])[0]
          : m.stage3 && { ...m.stage3, status: 'done' },
      }));

    case 'title_complete':
      return updateLast(
        event.data?.title ? { ...conv, title: event.data.title } : conv,
        (m) => addUsage(m, event.usage)
      );

    case 'complete':
      return updateLast(conv, (m) => ({
        ...m,
        status: 'complete',
        phase: null,
        usage: event.usage ?? m.usage,
      }));

    case 'error':
      return updateLast(conv, (m) => ({
        ...finishRunning(m, 'error', 'Interrupted'),
        status: 'error',
        phase: null,
        error: event.message || 'Unknown error',
        usage: event.usage ?? m.usage,
      }));

    // Local-only: the user pressed Stop.
    case 'local_cancel':
      return updateLast(conv, (m) =>
        m.status === 'streaming'
          ? { ...finishRunning(m, 'cancelled', 'Cancelled'), status: 'cancelled', phase: null }
          : m
      );

    default:
      return conv;
  }
}
