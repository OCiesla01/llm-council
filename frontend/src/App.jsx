import { useState, useEffect, useRef, useCallback } from 'react';
import Sidebar from './components/Sidebar';
import ChatInterface from './components/ChatInterface';
import { api } from './api';
import { applyEvent, newAssistantMessage } from './liveReducer';
import './App.css';

const FLUSH_FALLBACK_MS = 100;

function App() {
  const [conversations, setConversations] = useState([]);
  const [currentConversationId, setCurrentConversationId] = useState(null);
  const [fetchedConversation, setFetchedConversation] = useState(null);
  // The conversation being streamed; kept apart so switching tabs never mixes events.
  const [liveConv, setLiveConv] = useState(null);
  const [isLoading, setIsLoading] = useState(false);

  const abortRef = useRef(null);
  const streamIdRef = useRef(null); // id of the conversation being streamed
  const pendingDeltas = useRef(new Map()); // "stage|member" -> {stage, member_id, text}
  const rafRef = useRef(null);
  const timerRef = useRef(null);
  const refetchTimerRef = useRef(null);

  const loadConversations = useCallback(async () => {
    try {
      const convs = await api.listConversations();
      setConversations(convs);
    } catch (error) {
      console.error('Failed to load conversations:', error);
    }
  }, []);

  // Load conversations on mount
  useEffect(() => {
    loadConversations();
    const refs = { rafRef, timerRef, refetchTimerRef };
    return () => {
      if (refs.rafRef.current !== null) cancelAnimationFrame(refs.rafRef.current);
      clearTimeout(refs.timerRef.current);
      clearTimeout(refs.refetchTimerRef.current);
      refs.rafRef.current = null;
      refs.timerRef.current = null;
    };
  }, [loadConversations]);

  // Load conversation details when selected; ignore results of stale requests
  useEffect(() => {
    if (!currentConversationId) return undefined;
    let stale = false;
    api
      .getConversation(currentConversationId)
      .then((conv) => {
        if (!stale && conv.id === currentConversationId) setFetchedConversation(conv);
      })
      .catch((error) => console.error('Failed to load conversation:', error));
    return () => {
      stale = true;
    };
  }, [currentConversationId]);

  const dispatchEvents = useCallback((events) => {
    const id = streamIdRef.current;
    setLiveConv((prev) =>
      prev && prev.id === id ? events.reduce(applyEvent, prev) : prev
    );
  }, []);

  // Write buffered deltas to state in one update.
  const flushDeltas = useCallback(() => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    if (timerRef.current !== null) clearTimeout(timerRef.current);
    rafRef.current = null;
    timerRef.current = null;
    if (pendingDeltas.current.size === 0) return;
    const events = [...pendingDeltas.current.values()].map((d) => ({
      type: 'member_delta',
      ...d,
    }));
    pendingDeltas.current = new Map();
    dispatchEvents(events);
  }, [dispatchEvents]);

  const queueDelta = useCallback(
    (event) => {
      const key = `${event.stage}|${event.member_id}`;
      const prev = pendingDeltas.current.get(key);
      pendingDeltas.current.set(key, {
        stage: event.stage,
        member_id: event.member_id,
        text: (prev?.text || '') + (event.text || ''),
      });
      if (rafRef.current === null) {
        rafRef.current = requestAnimationFrame(flushDeltas);
        // rAF does not fire in hidden tabs
        timerRef.current = setTimeout(flushDeltas, FLUSH_FALLBACK_MS);
      }
    },
    [flushDeltas]
  );

  const handleNewConversation = async () => {
    try {
      const newConv = await api.createConversation();
      setConversations((prev) => [
        { id: newConv.id, created_at: newConv.created_at, message_count: 0 },
        ...prev,
      ]);
      setCurrentConversationId(newConv.id);
    } catch (error) {
      console.error('Failed to create conversation:', error);
    }
  };

  const handleSelectConversation = (id) => {
    setCurrentConversationId(id);
  };

  const handleStop = () => {
    if (!abortRef.current) return;
    abortRef.current.abort();
    flushDeltas();
    dispatchEvents([{ type: 'local_cancel' }]);
    setIsLoading(false);
    // The backend saves the partial result asynchronously; refresh the list later.
    clearTimeout(refetchTimerRef.current);
    refetchTimerRef.current = setTimeout(loadConversations, 2000);
  };

  const patchTitle = (id, title) => {
    setConversations((prev) => prev.map((c) => (c.id === id ? { ...c, title } : c)));
    setFetchedConversation((prev) => (prev && prev.id === id ? { ...prev, title } : prev));
    setLiveConv((prev) => (prev && prev.id === id ? { ...prev, title } : prev));
  };

  const displayed =
    liveConv && liveConv.id === currentConversationId ? liveConv : fetchedConversation;

  const handleSendMessage = async (content) => {
    if (!currentConversationId || isLoading) return;
    const convId = currentConversationId;
    const base = displayed && displayed.id === convId ? displayed : null;
    if (!base) return;

    const controller = new AbortController();
    abortRef.current = controller;
    streamIdRef.current = convId;
    pendingDeltas.current = new Map();
    let gotEvent = false;

    setIsLoading(true);
    // Optimistic user message + empty assistant message
    setLiveConv({
      ...base,
      messages: [...base.messages, { role: 'user', content }, newAssistantMessage()],
    });

    const onEvent = (type, event) => {
      if (controller.signal.aborted) return;
      gotEvent = true;
      if (type === 'member_delta') {
        queueDelta(event);
        return;
      }
      flushDeltas(); // keep order: pending text first
      if (type === 'title_complete') {
        if (event.data?.title) patchTitle(convId, event.data.title);
        return;
      }
      dispatchEvents([event]);
      if (type === 'complete') loadConversations();
    };

    let result = null;
    try {
      result = await api.sendMessageStream(convId, content, onEvent, {
        signal: controller.signal,
      });
    } catch (error) {
      console.error('Failed to send message:', error);
      flushDeltas();
      if (!gotEvent) {
        // Request failed before anything arrived: drop the optimistic pair
        setLiveConv((prev) =>
          prev && prev.id === convId
            ? { ...prev, messages: prev.messages.slice(0, -2) }
            : prev
        );
      } else {
        dispatchEvents([{ type: 'error', message: 'Connection lost' }]);
      }
    } finally {
      flushDeltas();
      if (abortRef.current === controller) {
        abortRef.current = null;
        setIsLoading(false);
      }
    }

    if (result === 'eof') {
      dispatchEvents([{ type: 'error', message: 'Connection closed unexpectedly' }]);
    }
  };

  return (
    <div className="app">
      <Sidebar
        conversations={conversations}
        currentConversationId={currentConversationId}
        onSelectConversation={handleSelectConversation}
        onNewConversation={handleNewConversation}
      />
      <ChatInterface
        conversation={displayed}
        onSendMessage={handleSendMessage}
        onStop={handleStop}
        isLoading={isLoading}
      />
    </div>
  );
}

export default App;
