const DEFAULT_SETTINGS = {
  apiBaseUrl: 'https://localhost:8000',
  targetLanguage: 'en',
  strictness: 'balanced',
  hideDuplicates: true,
  hideNoise: true,
};

chrome.runtime.onInstalled.addListener(async () => {
  try {
    await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
    const current = await chrome.storage.local.get(Object.keys(DEFAULT_SETTINGS));
    const merged = { ...DEFAULT_SETTINGS, ...current };
    await chrome.storage.local.set(merged);
  } catch (err) {
    console.error('Samvad init error:', err);
  }
});

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch((err) => {
  console.error('setPanelBehavior error:', err);
});

async function callBackendProcess(payload) {
  const { apiBaseUrl = 'https://localhost:8000' } = await chrome.storage.local.get('apiBaseUrl');
  const resp = await fetch(`${apiBaseUrl}/api/feed/process`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw new Error(`Backend HTTP ${resp.status}`);
  }
  return await resp.json();
}

async function callBackendTranslate(payload) {
  const { apiBaseUrl = 'https://localhost:8000' } = await chrome.storage.local.get('apiBaseUrl');
  const resp = await fetch(`${apiBaseUrl}/api/translate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw new Error(`Backend HTTP ${resp.status}`);
  }
  return await resp.json();
}

async function callBackendSync(payload) {
  const { apiBaseUrl = 'https://127.0.0.1:8000' } = await chrome.storage.local.get('apiBaseUrl');
  const resp = await fetch(`${apiBaseUrl}/api/feed/ingest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw new Error(`Backend HTTP ${resp.status}`);
  }
  return await resp.json();
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    try {
      if (message.type === 'PROCESS_TAB_POSTS') {
        const result = await callBackendProcess(message.payload);
        await chrome.storage.local.set({ lastAudit: result });
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'SYNC_TAB_POSTS') {
        const result = await callBackendSync(message.payload);
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'TRANSLATE_TEXT') {
        const result = await callBackendTranslate(message.payload);
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'GET_SETTINGS') {
        const settings = await chrome.storage.local.get(Object.keys(DEFAULT_SETTINGS));
        sendResponse({ ok: true, settings: { ...DEFAULT_SETTINGS, ...settings } });
        return;
      }
      sendResponse({ ok: false, error: 'Unknown message type' });
    } catch (err) {
      sendResponse({ ok: false, error: err.message });
    }
  })();
  return true;
});
