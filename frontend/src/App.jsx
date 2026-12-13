import { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import Sidebar from './components/Sidebar';
import ChatInterface from './components/ChatInterface';
import { api } from './api';
import TopBar from './components/TopBar';
import CouncilBar from './components/CouncilBar';
import SettingsModal from './components/SettingsModal';
import { checkCouncil, councilBody, indexModels, newId, presetToCouncil, pruneCouncilPersonas } from './councilState';
import { CurrencyContext } from './costs';
import { applyEvent, newAssistantMessage } from './liveReducer';
import { isDialogOpen, useMediaQuery } from './useDialogFocus';
import { ModelsStatusContext } from './loadStatus';
import './App.css';

const FLUSH_FALLBACK_MS = 100;
const CURRENCY_KEY = 'council.currency';
const THEME_KEY = 'council.theme';
const NARROW_QUERY = '(max-width: 759px)';
const NOTICE_MS = 5000;
// A new conversation exists only locally until its first message is sent.
const DRAFT_CONV = { id: '__draft__', title: 'New Conversation', messages: [] };

function App() {
  const [conversations, setConversations] = useState([]);
  const [currentConversationId, setCurrentConversationId] = useState(null);
  const [draftOpen, setDraftOpen] = useState(false); // unsaved new conversation is shown
  const [fetchedConversation, setFetchedConversation] = useState(null);
  // The conversation being streamed; kept apart so switching tabs never mixes events.
  const [liveConv, setLiveConv] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [settings, setSettings] = useState(null);
  const [modelsInfo, setModelsInfo] = useState(null); // {key_mode, models}
  const [council, setCouncil] = useState(null); // active council for the next question
  const [activePresetId, setActivePresetId] = useState(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [sendError, setSendError] = useState(null);
  const [systemDark, setSystemDark] = useState(
    () => window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
  );
  const [exchange, setExchange] = useState(null);
  const [rateReady, setRateReady] = useState(false);
  const [refreshingRate, setRefreshingRate] = useState(false);
  const [summary, setSummary] = useState(null);
  const [settingsFailed, setSettingsFailed] = useState(false);
  const [modelsFailed, setModelsFailed] = useState(false);
  const [listFailed, setListFailed] = useState(false);
  const [convFailedId, setConvFailedId] = useState(null); // conversation whose load failed
  const [convReload, setConvReload] = useState(0);
  const [notice, setNotice] = useState(null);
  const narrow = useMediaQuery(NARROW_QUERY);
  const [navOpen, setNavOpen] = useState(false);
  // The drawer only exists on narrow windows: do not keep it "open" while the window is wide.
  if (!narrow && navOpen) setNavOpen(false);
  const closeNav = useCallback(() => setNavOpen(false), []);

  const abortRef = useRef(null);
  const streamIdRef = useRef(null); // id of the conversation being streamed
  const creatingRef = useRef(false); // the create POST of a draft is in flight
  const pendingDeltas = useRef(new Map()); // "stage|member" -> {stage, member_id, text}
  const rafRef = useRef(null);
  const timerRef = useRef(null);
  const refetchTimerRef = useRef(null);
  const currentIdRef = useRef(null);
  const settingsReqRef = useRef(0); // counter: only the latest settings PUT response is applied
  const confirmedSettingsRef = useRef(null); // last settings the backend confirmed
  const noticeTimerRef = useRef(null);
  const aliveRef = useRef(true);
  const shortcutRef = useRef({});

  const showNotice = useCallback((text) => {
    setNotice(text);
    clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = setTimeout(() => setNotice(null), NOTICE_MS);
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      clearTimeout(noticeTimerRef.current);
    };
  }, []);

  const loadConversations = useCallback(async () => {
    try {
      const convs = await api.listConversations();
      setConversations(convs);
      setListFailed(false);
    } catch (error) {
      console.error('Failed to load conversations:', error);
      setListFailed(true);
    }
  }, []);

  const loadSummary = useCallback(async () => {
    try {
      setSummary(await api.getUsageSummary());
    } catch (error) {
      console.error('Failed to load usage summary:', error);
    }
  }, []);

  const loadModels = useCallback(async () => {
    try {
      setModelsInfo(await api.getModels());
      setModelsFailed(false);
    } catch (error) {
      console.error('Failed to load models:', error);
      setModelsFailed(true);
    }
  }, []);

  // Settings: initialise the active council from the default preset; migrate the old
  // localStorage currency once.
  const loadSettings = useCallback(async () => {
    setSettingsFailed(false);
    let s;
    try {
      s = await api.getSettings();
    } catch (error) {
      console.error('Failed to load settings:', error);
      if (aliveRef.current) setSettingsFailed(true);
      return;
    }
    if (!aliveRef.current) return;
    confirmedSettingsRef.current = s;
    setSettings(s);
    const preset = s.presets.find((p) => p.id === s.default_preset_id) || s.presets[0] || null;
    setCouncil(preset ? presetToCouncil(preset, s.personas) : { members: [], chairman: null });
    setActivePresetId(preset?.id ?? null);

    let legacy = null;
    try {
      legacy = localStorage.getItem(CURRENCY_KEY);
    } catch {
      // storage unavailable
    }
    if (legacy === null) return;
    const forget = () => {
      try {
        localStorage.removeItem(CURRENCY_KEY);
      } catch {
        // ignore
      }
    };
    if ((legacy !== 'USD' && legacy !== 'PLN') || legacy === s.currency) {
      forget();
      return;
    }
    try {
      const next = await api.updateSettings({ currency: legacy });
      if (aliveRef.current) {
        confirmedSettingsRef.current = next;
        setSettings(next);
      }
      forget();
    } catch (error) {
      console.error('Failed to migrate currency:', error);
    }
  }, []);

  useEffect(() => {
    loadSettings();
    loadModels();
  }, [loadSettings, loadModels]);

  useEffect(() => {
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    if (!mq) return undefined;
    const onChange = (e) => setSystemDark(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  // theme null = follow the system until the user toggles
  const theme = settings?.theme ?? (systemDark ? 'dark' : 'light');
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  // Mirror an explicit theme for the pre-paint script in index.html (no wrong-theme flash).
  // settings.json stays the source of truth.
  const savedTheme = settings ? settings.theme : undefined;
  useEffect(() => {
    if (savedTheme === undefined) return;
    try {
      if (savedTheme === 'light' || savedTheme === 'dark') {
        localStorage.setItem(THEME_KEY, savedTheme);
      } else {
        localStorage.removeItem(THEME_KEY);
      }
    } catch {
      // storage unavailable
    }
  }, [savedTheme]);

  // PUT with a request counter: the response replaces settings only if no newer PUT started.
  const putSettings = useCallback(async (patch) => {
    const req = ++settingsReqRef.current;
    const next = await api.updateSettings(patch);
    if (req === settingsReqRef.current) {
      confirmedSettingsRef.current = next;
      setSettings(next);
    }
    return next;
  }, []);

  const saveSettings = useCallback(async (patch) => {
    const next = await putSettings(patch);
    if (patch.personas) setCouncil((prev) => pruneCouncilPersonas(prev, next.personas));
    setActivePresetId((prev) => (prev && next.presets.some((p) => p.id === prev) ? prev : null));
    return next;
  }, [putSettings]);

  // Optimistic update of one top-level setting. If the PUT fails, go back to the last value
  // the backend confirmed (unless a newer PUT is already in flight) and say so.
  const applySetting = (key, value, label) => {
    setSettings((prev) => (prev ? { ...prev, [key]: value } : prev));
    const request = putSettings({ [key]: value });
    const req = settingsReqRef.current; // putSettings bumped the counter synchronously
    request.catch((error) => {
      console.error(`Failed to save ${label}:`, error);
      if (!aliveRef.current) return;
      const confirmed = confirmedSettingsRef.current;
      if (confirmed && settingsReqRef.current === req) {
        setSettings((prev) => (prev ? { ...prev, [key]: confirmed[key] } : prev));
      }
      showNotice(`Could not save the ${label}; the previous value was restored.`);
    });
  };

  const handleToggleTheme = () => applySetting('theme', theme === 'dark' ? 'light' : 'dark', 'theme');

  const handleSavePreset = async (name, overwriteId) => {
    const body = councilBody(council);
    if (!body.chairman) throw new Error('Choose a chairman first.');
    const presets = settings.presets;
    let id = overwriteId;
    let next;
    if (overwriteId) {
      next = presets.map((p) => (p.id === overwriteId ? { ...p, ...body } : p));
    } else {
      id = newId('p');
      next = [...presets, { id, name, ...body }];
    }
    const patch = { presets: next };
    if (!settings.default_preset_id) patch.default_preset_id = id;
    const saved = await saveSettings(patch);
    const found = saved.presets.find((p) => p.id === id) || saved.presets.find((p) => p.name === name);
    setActivePresetId(found?.id ?? null);
  };

  const changeCouncil = (next) => {
    setSendError(null);
    setCouncil(next);
  };

  const handleSelectPreset = (preset) => {
    setSendError(null);
    setCouncil(presetToCouncil(preset, settings?.personas));
    setActivePresetId(preset.id);
  };

  // On mount the backend fetches the current rate (POST, ~5 s NBP timeout); the input
  // stays disabled until that settles. If it fails, fall back to the stored rate (GET).
  useEffect(() => {
    let stale = false;
    api
      .refreshExchangeRate()
      .catch((error) => {
        console.error('Failed to refresh exchange rate:', error);
        return api.getExchangeRate();
      })
      .then((r) => !stale && setExchange(r))
      .catch((error) => console.error('Failed to load exchange rate:', error))
      .finally(() => !stale && setRateReady(true));
    loadSummary();
    return () => {
      stale = true;
    };
  }, [loadSummary]);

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
      .catch((error) => {
        console.error('Failed to load conversation:', error);
        if (!stale) setConvFailedId(currentConversationId);
      });
    return () => {
      stale = true;
    };
  }, [currentConversationId, convReload]);

  const selectConversation = useCallback((id) => {
    setConvFailedId(null);
    setCurrentConversationId(id);
  }, []);

  const retryConversation = () => {
    setConvFailedId(null);
    setConvReload((n) => n + 1);
  };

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

  // Opens (or focuses) the local draft. Nothing is saved until the first message is sent.
  const handleNewConversation = () => {
    if (creatingRef.current) return; // the draft is being created: do not switch views
    setSendError(null);
    setNavOpen(false);
    setConvFailedId(null);
    setDraftOpen(true);
    setCurrentConversationId(null);
    setFetchedConversation(null);
    setTimeout(() => document.getElementById('message-input')?.focus(), 0);
  };

  const handleSelectConversation = (id) => {
    if (creatingRef.current) return;
    setSendError(null);
    setNavOpen(false);
    setDraftOpen(false); // leaving the draft discards it (the typed text stays in the input)
    selectConversation(id);
  };

  useEffect(() => {
    currentIdRef.current = currentConversationId;
  }, [currentConversationId]);

  const handleStop = () => {
    if (!abortRef.current) return;
    if (creatingRef.current) {
      // Still creating the conversation: nothing streams yet. Abort the POST; the send
      // flow keeps the draft and the text.
      abortRef.current.abort();
      setIsLoading(false);
      return;
    }
    const stoppedId = streamIdRef.current;
    abortRef.current.abort();
    flushDeltas();
    dispatchEvents([{ type: 'local_cancel' }]);
    setIsLoading(false);
    // The backend saves the partial result asynchronously; refresh the list later.
    clearTimeout(refetchTimerRef.current);
    refetchTimerRef.current = setTimeout(() => {
      loadConversations();
      loadSummary();
      api
        .getConversation(stoppedId)
        .then((conv) => {
          // A newer stream is running: leave the live state alone.
          if (abortRef.current || streamIdRef.current !== stoppedId) return;
          if (conv.id !== stoppedId) return;
          if (currentIdRef.current === stoppedId) setFetchedConversation(conv);
          setLiveConv((prev) => (prev && prev.id === stoppedId ? null : prev));
        })
        .catch((error) => console.error('Failed to reload conversation:', error));
    }, 2000);
  };

  // Keyboard shortcuts. The handler reads the latest callbacks through a ref.
  useEffect(() => {
    shortcutRef.current = { newConversation: handleNewConversation, stop: handleStop, isLoading };
  });

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.defaultPrevented || e.isComposing || e.repeat) return;
      if (isDialogOpen()) return; // dialogs, popovers and the drawer own the keyboard
      const key = e.key.toLowerCase();
      const ctrlOnly = e.ctrlKey && !e.altKey && !e.metaKey;
      // e.code keeps Alt+N working on any layout; ctrlKey false excludes AltGr (Ctrl+Alt).
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.code === 'KeyN') {
        e.preventDefault();
        shortcutRef.current.newConversation?.();
      } else if (ctrlOnly && !e.shiftKey && key === 'k') {
        e.preventDefault();
        document.getElementById('message-input')?.focus();
      } else if (
        e.key === 'Escape' &&
        !e.ctrlKey &&
        !e.altKey &&
        !e.metaKey &&
        !e.shiftKey &&
        shortcutRef.current.isLoading &&
        (!document.activeElement ||
          document.activeElement === document.body ||
          document.activeElement.closest('.chat-interface'))
      ) {
        e.preventDefault();
        shortcutRef.current.stop?.();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleRefreshRate = async () => {
    setRefreshingRate(true);
    try {
      setExchange(await api.refreshExchangeRate());
    } catch (error) {
      console.error('Failed to refresh exchange rate:', error);
    } finally {
      setRefreshingRate(false);
    }
  };

  const currency = settings?.currency === 'PLN' ? 'PLN' : 'USD';
  const handleCurrencyChange = (c) => {
    applySetting('currency', c, 'currency');
  };

  const handleDeleteConversation = async (id) => {
    try {
      await api.deleteConversation(id);
    } catch (error) {
      console.error('Failed to delete conversation:', error);
      setSendError(`Failed to delete conversation: ${error.message || 'unknown error'}`);
      return;
    }
    setConversations((prev) => prev.filter((c) => c.id !== id));
    if (currentIdRef.current === id) {
      setCurrentConversationId(null);
      setFetchedConversation(null);
    }
    setLiveConv((prev) => (prev && prev.id === id ? null : prev));
    loadSummary();
  };

  const modelIndex = useMemo(() => indexModels(modelsInfo?.models), [modelsInfo]);
  const keyMode = modelsInfo?.key_mode ?? settings?.key_mode ?? 'openrouter';
  const check = checkCouncil(council, modelIndex, keyMode, !!modelsInfo, {
    council: settingsFailed,
    models: modelsFailed,
  });

  const patchTitle = (id, title) => {
    setConversations((prev) => prev.map((c) => (c.id === id ? { ...c, title } : c)));
    setFetchedConversation((prev) => (prev && prev.id === id ? { ...prev, title } : prev));
    setLiveConv((prev) => (prev && prev.id === id ? { ...prev, title } : prev));
  };

  const displayed = draftOpen
    ? DRAFT_CONV
    : liveConv && liveConv.id === currentConversationId
      ? liveConv
      : fetchedConversation && fetchedConversation.id === currentConversationId
        ? fetchedConversation
        : null;

  const handleSendMessage = async (content) => {
    if (isLoading || check.problem) return;
    if (!draftOpen && !currentConversationId) return;
    setSendError(null);
    const sendCouncil = councilBody(council, check.members);

    // First message of a draft: create the conversation now, then stream into it.
    let convId = currentConversationId;
    let base = displayed && displayed.id === convId ? displayed : null;
    const fromDraft = draftOpen;
    const controller = new AbortController();
    abortRef.current = controller;
    streamIdRef.current = null;
    if (fromDraft) {
      setIsLoading(true);
      creatingRef.current = true;
      let created;
      try {
        created = await api.createConversation({ signal: controller.signal });
      } catch (error) {
        creatingRef.current = false;
        if (abortRef.current === controller) abortRef.current = null;
        if (!controller.signal.aborted) {
          console.error('Failed to create conversation:', error);
          setIsLoading(false);
          setSendError('Could not create the conversation. Your text was kept.');
        }
        return 'rejected'; // the draft stays open
      }
      creatingRef.current = false;
      if (controller.signal.aborted) {
        // Stopped while creating: do not stream; remove the empty conversation.
        if (abortRef.current === controller) abortRef.current = null;
        try {
          await api.deleteConversation(created.id);
        } catch (e) {
          console.error('Failed to remove draft:', e);
        }
        loadConversations();
        return 'rejected';
      }
      convId = created.id;
      base = { ...created, messages: [] };
      setConversations((prev) => [
        { id: created.id, created_at: created.created_at, message_count: 0 },
        ...prev,
      ]);
      setConvFailedId(null);
      setFetchedConversation(base);
      setDraftOpen(false);
      setCurrentConversationId(convId);
      currentIdRef.current = convId;
    }
    if (!base) {
      if (abortRef.current === controller) abortRef.current = null;
      return;
    }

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
      if (type === 'title_complete' && event.data?.title) {
        patchTitle(convId, event.data.title);
      }
      dispatchEvents([event]); // also records usage
      if (type === 'complete' || type === 'error') {
        loadConversations();
        loadSummary();
      }
    };

    let result = null;
    let rejected = false;
    try {
      result = await api.sendMessageStream(convId, content, onEvent, {
        signal: controller.signal,
        council: sendCouncil,
      });
    } catch (error) {
      console.error('Failed to send message:', error);
      flushDeltas();
      if (!gotEvent) {
        // Request failed before anything arrived (e.g. 400 {detail}): drop the optimistic pair
        rejected = true;
        setSendError(error.message || 'Failed to send message');
        setLiveConv((prev) =>
          prev && prev.id === convId
            ? { ...prev, messages: prev.messages.slice(0, -2) }
            : prev
        );
        if (fromDraft && (error.status === 400 || error.status === 422)) {
          // A validation error saved nothing: remove the just-created conversation
          // and go back to the draft (ChatInterface restores the text).
          try {
            await api.deleteConversation(convId);
          } catch (e) {
            console.error('Failed to remove draft:', e);
          }
          setConversations((prev) => prev.filter((c) => c.id !== convId));
          setLiveConv((prev) => (prev && prev.id === convId ? null : prev));
          if (currentIdRef.current === convId) {
            setFetchedConversation(null);
            setCurrentConversationId(null);
            setDraftOpen(true);
          }
        }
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
    // Terminal events reload on their own; cover every other outcome (Stop also
    // reloads after 2 s, once the backend has saved).
    if (result !== 'complete' && result !== 'error') loadConversations();
    return rejected ? 'rejected' : result;
  };

  const modelsStatus = useMemo(
    () => ({ failed: modelsFailed && !modelsInfo, retry: loadModels }),
    [modelsFailed, modelsInfo, loadModels]
  );

  const rate = exchange?.rate ?? null;
  const currencyValue = {
    currency: currency === 'PLN' && rate !== null ? 'PLN' : 'USD',
    rate,
  };

  return (
    <div className="app">
      <Sidebar
        conversations={conversations}
        currentConversationId={currentConversationId}
        onSelectConversation={handleSelectConversation}
        onNewConversation={handleNewConversation}
        onDeleteConversation={handleDeleteConversation}
        busyConversationId={isLoading ? streamIdRef.current : null}
        listError={listFailed}
        onRetryList={loadConversations}
        narrow={narrow}
        open={navOpen}
        onClose={closeNav}
      />
      <div className="main-column">
        <TopBar
          currency={currency}
          onCurrencyChange={handleCurrencyChange}
          exchange={exchange}
          refreshing={refreshingRate}
          onRefreshRate={handleRefreshRate}
          summary={summary}
          theme={theme}
          onToggleTheme={handleToggleTheme}
          onOpenSettings={() => setSettingsOpen(true)}
          onToggleNav={() => setNavOpen((v) => !v)}
          navOpen={narrow && navOpen}
          notice={notice}
        />
        <ModelsStatusContext.Provider value={modelsStatus}>
        <CurrencyContext.Provider value={currencyValue}>
          <ChatInterface
            conversation={displayed}
            onSendMessage={handleSendMessage}
            onStop={handleStop}
            isLoading={isLoading}
            inputDisabled={!rateReady}
            blockReason={check.problem}
            sendError={sendError}
            conversationLoading={!!currentConversationId && !displayed && convFailedId !== currentConversationId}
            conversationFailed={!!currentConversationId && convFailedId === currentConversationId}
            onRetryConversation={retryConversation}
            councilBar={
              <CouncilBar
                council={council}
                onChange={changeCouncil}
                presets={settings?.presets ?? []}
                activePresetId={activePresetId}
                onSelectPreset={handleSelectPreset}
                onSavePreset={handleSavePreset}
                models={modelsInfo?.models ?? null}
                modelIndex={modelIndex}
                keyMode={keyMode}
                personas={settings?.personas ?? []}
                disabled={isLoading}
                loadFailed={settingsFailed}
                onRetryLoad={loadSettings}
              />
            }
          />
          {settingsOpen && settings && (
            <SettingsModal
              settings={settings}
              onSave={saveSettings}
              onClose={() => setSettingsOpen(false)}
              models={modelsInfo?.models ?? null}
              council={council}
              activePresetId={activePresetId}
              onLoadPreset={handleSelectPreset}
              onKeyModeChanged={loadModels}
              summary={summary}
            />
          )}
        </CurrencyContext.Provider>
        </ModelsStatusContext.Provider>
      </div>
    </div>
  );
}

export default App;
