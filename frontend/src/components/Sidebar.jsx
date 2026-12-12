import { useMemo, useRef, useState } from 'react';
import { useDialogFocus } from '../useDialogFocus';
import { useConfirm } from '../useConfirm';
import { groupConversations, shortDateTime } from '../conversationGroups';
import LoadError from './LoadError';
import './Sidebar.css';

const titleOf = (conv) => conv.title || 'New Conversation';

export default function Sidebar({
  conversations,
  currentConversationId,
  onSelectConversation,
  onNewConversation,
  onDeleteConversation,
  busyConversationId,
  listError = false,
  onRetryList,
  narrow = false,
  open = false,
  onClose,
}) {
  const drawerOpen = narrow && open;
  const ref = useDialogFocus(onClose, drawerOpen, '.nav-toggle');
  const [confirm, confirmDialog] = useConfirm();
  const [query, setQuery] = useState('');
  const newButtonRef = useRef(null);

  const q = query.trim().toLowerCase();
  const groups = useMemo(() => {
    const matching = q
      ? conversations.filter((c) => titleOf(c).toLowerCase().includes(q))
      : conversations;
    return groupConversations(matching);
  }, [conversations, q]);

  const handleNew = () => {
    setQuery('');
    onNewConversation();
  };

  const handleDelete = async (e, conv) => {
    e.stopPropagation();
    const ok = await confirm({
      title: 'Delete conversation?',
      message: `"${titleOf(conv)}" will be deleted. This cannot be undone.`,
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;
    await onDeleteConversation(conv.id);
    // The delete button is gone: keep keyboard focus in the sidebar.
    const focused = document.activeElement;
    if (!focused || focused === document.body || !focused.isConnected) {
      newButtonRef.current?.focus();
    }
  };

  const renderItem = (conv) => {
    const when = shortDateTime(conv.created_at);
    return (
      <div
        key={conv.id}
        className={`conversation-item ${conv.id === currentConversationId ? 'active' : ''}`}
        onClick={() => onSelectConversation(conv.id)}
      >
        <button
          type="button"
          className="conversation-text"
          aria-current={conv.id === currentConversationId ? 'true' : undefined}
        >
          <span className="conversation-title">{titleOf(conv)}</span>
          <span className="conversation-meta">
            {when && `${when} · `}
            {conv.message_count} messages
          </span>
        </button>
        <button
          type="button"
          className="conversation-delete"
          aria-label="Delete conversation"
          title={
            conv.id === busyConversationId
              ? 'Stop generation before deleting'
              : 'Delete conversation'
          }
          disabled={conv.id === busyConversationId}
          onClick={(e) => handleDelete(e, conv)}
        >
          ×
        </button>
      </div>
    );
  };

  return (
    <>
      {drawerOpen && <div className="sidebar-overlay" onClick={onClose} aria-hidden="true" />}
      <div
        id="sidebar"
        ref={ref}
        className={`sidebar${drawerOpen ? ' is-open' : ''}`}
        role={drawerOpen ? 'dialog' : undefined}
        aria-modal={drawerOpen ? 'true' : undefined}
        aria-label={drawerOpen ? 'Conversations' : undefined}
      >
        <div className="sidebar-header">
          <h1>LLM Council</h1>
          <button
            ref={newButtonRef}
            className="new-conversation-btn"
            title="New conversation (Ctrl+Shift+O)"
            aria-keyshortcuts="Control+Shift+O"
            onClick={handleNew}
          >
            + New Conversation
          </button>
          <input
            type="search"
            className="conversation-search"
            placeholder="Search conversations..."
            aria-label="Search conversations"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        <div className="conversation-list">
          {listError && (
            <LoadError message="Could not load conversations." onRetry={onRetryList} />
          )}
          {!listError && conversations.length === 0 && (
            <div className="no-conversations">No conversations yet</div>
          )}
          {conversations.length > 0 && groups.length === 0 && (
            <div className="no-conversations">No matching conversations</div>
          )}
          {groups.map((g) => (
            <div key={g.label} role="group" aria-label={g.label}>
              <div className="conversation-group-label" aria-hidden="true">
                {g.label}
              </div>
              {g.items.map(renderItem)}
            </div>
          ))}
        </div>
      </div>
      {confirmDialog}
    </>
  );
}
