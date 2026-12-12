/**
 * API client for the LLM Council backend.
 */

const API_BASE = 'http://127.0.0.1:8001';

export const api = {
  /**
   * List all conversations.
   */
  async listConversations() {
    const response = await fetch(`${API_BASE}/api/conversations`);
    if (!response.ok) {
      throw new Error('Failed to list conversations');
    }
    return response.json();
  },

  /**
   * Create a new conversation.
   */
  async createConversation() {
    const response = await fetch(`${API_BASE}/api/conversations`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({}),
    });
    if (!response.ok) {
      throw new Error('Failed to create conversation');
    }
    return response.json();
  },

  /**
   * Get a specific conversation.
   */
  async getConversation(conversationId) {
    const response = await fetch(
      `${API_BASE}/api/conversations/${conversationId}`
    );
    if (!response.ok) {
      throw new Error('Failed to get conversation');
    }
    return response.json();
  },

  /** Stored USD/PLN rate (NBP). */
  async getExchangeRate() {
    const response = await fetch(`${API_BASE}/api/exchange-rate`);
    if (!response.ok) throw new Error('Failed to get exchange rate');
    return response.json();
  },

  /** Fetch a fresh rate; on failure the backend returns the stored one with `error`. */
  async refreshExchangeRate() {
    const response = await fetch(`${API_BASE}/api/exchange-rate/refresh`, {
      method: 'POST',
    });
    if (!response.ok) throw new Error('Failed to refresh exchange rate');
    return response.json();
  },

  /** Current-month usage summary (USD). */
  async getUsageSummary() {
    const response = await fetch(`${API_BASE}/api/usage/summary`);
    if (!response.ok) throw new Error('Failed to get usage summary');
    return response.json();
  },

  /**
   * Send a message and receive streaming updates.
   * @param {string} conversationId
   * @param {string} content
   * @param {function} onEvent - (eventType, event) => void
   * @param {{signal?: AbortSignal}} [options]
   * @returns {Promise<'complete'|'error'|'aborted'|'eof'>} how the stream ended;
   *   'eof' means the connection closed without a terminal event.
   *   Network/HTTP failures reject.
   */
  async sendMessageStream(conversationId, content, onEvent, { signal } = {}) {
    let terminal = null;
    try {
      const response = await fetch(
        `${API_BASE}/api/conversations/${conversationId}/message/stream`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ content }),
          signal,
        }
      );

      if (!response.ok) {
        throw new Error('Failed to send message');
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      const processEvent = (raw) => {
        for (const line of raw.split('\n')) {
          if (line.startsWith('data: ')) {
            let event;
            try {
              event = JSON.parse(line.slice(6));
            } catch (e) {
              console.error('Failed to parse SSE event:', e);
              continue;
            }
            if (event.type === 'complete' || event.type === 'error') {
              terminal = event.type;
            }
            onEvent(event.type, event);
          }
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        buffer = buffer.replace(/\r\n/g, '\n');
        const parts = buffer.split('\n\n');
        buffer = parts.pop();
        parts.forEach(processEvent);
      }

      buffer += decoder.decode();
      if (buffer.trim()) processEvent(buffer.replace(/\r\n/g, '\n'));
    } catch (e) {
      if (e?.name === 'AbortError' || signal?.aborted) return 'aborted';
      throw e;
    }
    return terminal ?? 'eof';
  },
};
