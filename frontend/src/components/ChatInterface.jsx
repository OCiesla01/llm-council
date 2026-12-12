import { useState, useEffect, useRef } from 'react';
import ReactMarkdown from 'react-markdown';
import Stage1 from './Stage1';
import Stage2 from './Stage2';
import Stage3 from './Stage3';
import CostBadge from './CostBadge';
import MessageCost from './MessageCost';
import { entryStatus } from '../council';
import { forStage, conversationUsage } from '../costs';
import './ChatInterface.css';

const PHASE_TEXT = {
  stage1: 'Running Stage 1: Collecting individual responses...',
  stage2: 'Running Stage 2: Peer rankings...',
  stage3: 'Running Stage 3: Final synthesis...',
};

// Stages 1-2 collapse once stage 3 is finished; the user can toggle them.
function EarlyStages({ msg }) {
  const [override, setOverride] = useState(null);
  const hasStage1 = !!msg.stage1?.length;
  const hasStage2 = !!msg.stage2_skipped || !!msg.stage2?.length;
  if (!hasStage1 && !hasStage2) return null;

  const s3 = msg.stage3 ? entryStatus(msg.stage3) : null;
  const stage3Done = (s3 === 'done' || s3 === 'error') && msg.status !== 'streaming';
  const collapsed = override ?? stage3Done;
  const members = msg.council?.members?.length ?? msg.stage1?.length ?? 0;

  return (
    <>
      <div className="stages-toggle-row">
        <span>
          Stage 1 / Stage 2 ({members} members)
          <CostBadge records={forStage(msg.usage, 1)} prefix="S1 " />
          <CostBadge records={forStage(msg.usage, 2)} prefix="S2 " />
        </span>
        <button
          type="button"
          className="stages-toggle"
          aria-expanded={!collapsed}
          onClick={() => setOverride(!collapsed)}
        >
          {collapsed ? 'show' : 'hide'}
        </button>
      </div>
      {!collapsed && (
        <>
          {hasStage1 && (
            <Stage1 responses={msg.stage1} council={msg.council} usage={msg.usage} />
          )}
          {hasStage2 && (
            <Stage2
              usage={msg.usage}
              rankings={msg.stage2}
              council={msg.council}
              labelToMember={msg.label_to_member}
              aggregateRankings={msg.aggregate_rankings}
              skipped={!!msg.stage2_skipped}
            />
          )}
        </>
      )}
    </>
  );
}

export default function ChatInterface({
  conversation,
  onSendMessage,
  onStop,
  isLoading,
  inputDisabled = false,
  councilBar = null,
  blockReason = null, // why sending is blocked (council problem), or null
  sendError = null,
}) {
  const [input, setInput] = useState('');
  const messagesEndRef = useRef(null);
  const containerRef = useRef(null);

  // Follow the stream only while the user is near the bottom
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 200;
    if (nearBottom || !isLoading) {
      messagesEndRef.current?.scrollIntoView({ behavior: isLoading ? 'auto' : 'smooth' });
    }
  }, [conversation, isLoading]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (input.trim() && !isLoading && !inputDisabled && !blockReason) {
      const text = input;
      setInput('');
      // 'rejected' = the request failed before anything streamed: give the text back.
      Promise.resolve(onSendMessage(text)).then((r) => {
        if (r === 'rejected') setInput((prev) => prev || text);
      });
    }
  };

  const handleKeyDown = (e) => {
    // Submit on Enter (without Shift)
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  const conversationRecords = conversation ? conversationUsage(conversation.messages) : null;

  if (!conversation) {
    return (
      <div className="chat-interface">
        <div className="empty-state">
          <h2>Welcome to LLM Council</h2>
          <p>Create a new conversation to get started</p>
        </div>
      </div>
    );
  }

  return (
    <div className="chat-interface">
      <div className="conversation-header">
        <span className="conversation-header-title">{conversation.title || 'New Conversation'}</span>
        <span>
          {conversationRecords && (
            <>
              Conversation total:
              <CostBadge records={conversationRecords} />
            </>
          )}
        </span>
      </div>
      <div className="messages-container" ref={containerRef}>
        {conversation.messages.length === 0 ? (
          <div className="empty-state">
            <h2>Start a conversation</h2>
            <p>Ask a question to consult the LLM Council</p>
          </div>
        ) : (
          conversation.messages.map((msg, index) => (
            <div key={`${conversation.id}:${index}`} className="message-group">
              {msg.role === 'user' ? (
                <div className="user-message">
                  <div className="message-label">You</div>
                  <div className="message-content">
                    <div className="markdown-content">
                      <ReactMarkdown>{msg.content}</ReactMarkdown>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="assistant-message">
                  <div className="message-label">
                    LLM Council
                    {msg.status === 'cancelled' && (
                      <span className="cancelled-badge">Cancelled</span>
                    )}
                  </div>

                  <EarlyStages msg={msg} />

                  {msg.status === 'streaming' && PHASE_TEXT[msg.phase] && (
                    <div className="stage-loading">
                      <div className="spinner"></div>
                      <span>{PHASE_TEXT[msg.phase]}</span>
                    </div>
                  )}

                  {msg.stage3 && (
                    <Stage3 finalResponse={msg.stage3} council={msg.council} usage={msg.usage} />
                  )}

                  <MessageCost usage={msg.usage} />

                  {(msg.status === 'error' || msg.error) && (
                    <div className="stage-error">
                      Error: {msg.error || 'Unknown error'}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))
        )}

        <div ref={messagesEndRef} />
      </div>

      {councilBar}
      {(blockReason || sendError) && (
        <div className="send-blocked" role="alert">
          {sendError || blockReason}
        </div>
      )}
      <form className="input-form" onSubmit={handleSubmit}>
        <textarea
          className="message-input"
          placeholder="Ask your question... (Shift+Enter for new line, Enter to send)"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={isLoading || inputDisabled}
          rows={3}
        />
        {isLoading ? (
          <button type="button" className="send-button stop-button" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button type="submit" className="send-button" disabled={!input.trim() || inputDisabled || !!blockReason}>
            Send
          </button>
        )}
      </form>
    </div>
  );
}
