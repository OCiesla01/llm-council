import { useState, useEffect, useRef, useCallback } from 'react';
import Markdown from './Markdown';
import Stage1 from './Stage1';
import Stage2 from './Stage2';
import Stage3 from './Stage3';
import CostBadge from './CostBadge';
import MessageCost from './MessageCost';
import LoadError from './LoadError';
import { entryStatus } from '../council';
import { forStage, conversationUsage } from '../costs';
import './ChatInterface.css';

const JUMP_THRESHOLD = 120; // px from the bottom before the jump button shows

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
  conversationLoading = false, // a conversation is selected but not loaded yet
  conversationFailed = false, // loading the selected conversation failed
  onRetryConversation = null,
}) {
  const [input, setInput] = useState('');
  const [showJump, setShowJump] = useState(false);
  const messagesEndRef = useRef(null);
  const containerRef = useRef(null);
  const followRef = useRef(true); // true while the view sticks to the newest content
  const lastKeyRef = useRef('');

  const conversationId = conversation?.id;
  const messageCount = conversation?.messages.length ?? 0;

  const jumpingRef = useRef(false); // a smooth jump is running: keep following meanwhile
  const jumpTimerRef = useRef(null);
  const hasConversation = Boolean(conversation);

  // Distance from the bottom decides the jump button; only the user's scrolling
  // changes the following flag (content growth alone never does).
  const updateJump = useCallback((fromScroll) => {
    const el = containerRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < JUMP_THRESHOLD;
    if (fromScroll) {
      if (jumpingRef.current) {
        if (near) jumpingRef.current = false;
      } else {
        followRef.current = near;
      }
    }
    setShowJump(!near);
  }, []);

  const handleScroll = () => updateJump(true);

  // Another conversation starts at the bottom: reset the jump button (state adjusted during render).
  const [jumpConvId, setJumpConvId] = useState(conversationId);
  if (jumpConvId !== conversationId) {
    setJumpConvId(conversationId);
    setShowJump(false);
  }

  // Follow the stream while sticking to the bottom; a new message or another
  // conversation always scrolls down.
  useEffect(() => {
    const key = `${conversationId}:${messageCount}`;
    const changed = key !== lastKeyRef.current;
    lastKeyRef.current = key;
    if (followRef.current || changed) {
      followRef.current = true;
      messagesEndRef.current?.scrollIntoView({ behavior: 'auto' });
    }
    updateJump(false); // content may have grown without a scroll event
  }, [conversation, conversationId, messageCount, updateJump]);

  // Content or viewport size changes (wrapping, window resize) without a scroll event.
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => updateJump(false));
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, [hasConversation, conversationId, messageCount, updateJump]);

  const jumpToLatest = () => {
    const el = containerRef.current;
    if (!el) return;
    followRef.current = true;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    jumpingRef.current = !reduce;
    el.scrollTo({ top: el.scrollHeight, behavior: reduce ? 'auto' : 'smooth' });
    clearTimeout(jumpTimerRef.current);
    if (!reduce) jumpTimerRef.current = setTimeout(() => { jumpingRef.current = false; }, 1500);
  };
  useEffect(() => () => clearTimeout(jumpTimerRef.current), []);

  // The council answer is complete (stage 3 finished) while the title may still be generated:
  // typing is allowed then, only Send waits for the end of the stream.
  const lastMessage = conversation?.messages[messageCount - 1];
  const lastStage3 = lastMessage?.stage3 ? entryStatus(lastMessage.stage3) : null;
  const answerDone =
    lastMessage?.role === 'assistant' &&
    (lastMessage.status !== 'streaming' || lastStage3 === 'done' || lastStage3 === 'error');
  const typingDisabled = inputDisabled || (isLoading && !answerDone);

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
    // Submit on Enter (without Shift); Enter that confirms an IME composition is not a send
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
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
          {conversationFailed ? (
            <LoadError message="Could not load this conversation." onRetry={onRetryConversation} />
          ) : conversationLoading ? (
            <p>Loading conversation...</p>
          ) : (
            <>
              <h2>Welcome to LLM Council</h2>
              <p>Create a new conversation to get started</p>
            </>
          )}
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
      <div className="messages-wrap">
      <div className="messages-container" ref={containerRef} onScroll={handleScroll}>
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
                      <Markdown>{msg.content}</Markdown>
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
      {showJump && (
        <button
          type="button"
          className="jump-latest"
          onClick={jumpToLatest}
          aria-label="Jump to latest message"
          title="Jump to latest"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
            strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M8 3v10M3.5 8.5L8 13l4.5-4.5" />
          </svg>
          <span className="jump-latest-text">Jump to latest</span>
        </button>
      )}
      </div>

      {councilBar}
      {(blockReason || sendError) && (
        <div className="send-blocked" role="alert">
          {sendError || blockReason}
        </div>
      )}
      <form className="input-form" onSubmit={handleSubmit}>
        <textarea
          id="message-input"
          className="message-input"
          placeholder={
            isLoading && answerDone
              ? 'Answer is complete - you can type the next question while the title is generated...'
              : 'Ask your question... (Shift+Enter for new line, Enter to send)'
          }
          aria-keyshortcuts="Control+K"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={typingDisabled}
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
