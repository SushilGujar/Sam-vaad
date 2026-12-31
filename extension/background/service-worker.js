const DEFAULT_SETTINGS = {
  apiBaseUrl: 'https://sam-vaad.online',
  syncToken: '',
  targetLanguage: 'en',
  strictness: 'balanced',
  autoSync: true,
  showInlineBadges: false,
  hideDuplicates: true,
  hideNoise: true,
};

const syncedRichnessMemory = new Map();

function postRichnessKey(post) {
  const txtLen = String(post?.text || '').trim().length;
  const mediaLen = Array.isArray(post?.metadata?.media) ? post.metadata.media.length : 0;
  const quoteLen = String(post?.quoted_text || '').trim().length;
  const commentsLen = Array.isArray(post?.comments) ? post.comments.length : 0;
  return `${txtLen}:${mediaLen}:${quoteLen}:${commentsLen}`;
}

function normalizeBaseUrl(raw) {
  const cleaned = String(raw || DEFAULT_SETTINGS.apiBaseUrl).trim().replace(/\/+$/, '');
  return cleaned || DEFAULT_SETTINGS.apiBaseUrl;
}

async function getSettings() {
  const stored = await chrome.storage.local.get(Object.keys(DEFAULT_SETTINGS));
  return {
    ...DEFAULT_SETTINGS,
    ...stored,
    apiBaseUrl: normalizeBaseUrl(stored.apiBaseUrl || DEFAULT_SETTINGS.apiBaseUrl),
  };
}

async function setupSidePanelBehavior() {
  try {
    await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  } catch (err) {
    console.error('setPanelBehavior error:', err);
  }
}

chrome.runtime.onInstalled.addListener(async () => {
  await setupSidePanelBehavior();
  try {
    const current = await chrome.storage.local.get(Object.keys(DEFAULT_SETTINGS));
    const merged = { ...DEFAULT_SETTINGS, ...current, showInlineBadges: false };
    // Migrate legacy default localhost URL if user never customized a remote URL
    if (!current.apiBaseUrl) {
      merged.apiBaseUrl = DEFAULT_SETTINGS.apiBaseUrl;
    }
    await chrome.storage.local.set(merged);
  } catch (err) {
    console.error('Samvad init error:', err);
  }
});

chrome.runtime.onStartup.addListener(async () => {
  await setupSidePanelBehavior();
});

setupSidePanelBehavior();

async function callBackend(path, payload) {
  const settings = await getSettings();
  const url = `${settings.apiBaseUrl}${path}`;
  const headers = { 'Content-Type': 'application/json' };
  const tok = String(settings.syncToken || '').trim();
  if (tok) {
    headers.Authorization = `Bearer ${tok}`;
  }
  const resp = await fetch(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  });
  if (resp.status === 401) {
    throw new Error('Sign in to Samvad and paste a Sync Token in this panel (Settings -> Connect Apps)');
  }
  if (!resp.ok) {
    throw new Error(`Backend HTTP ${resp.status} (${settings.apiBaseUrl})`);
  }
  return await resp.json();
}

async function recordSyncStats(posts, ingestedCount) {
  const { syncStats = { total: 0, byPlatform: {}, lastSyncAt: '' } } = await chrome.storage.local.get('syncStats');
  const nextByPlatform = { ...(syncStats.byPlatform || {}) };
  if (ingestedCount > 0) {
    const primaryPlatform = posts[0]?.platform;
    if (primaryPlatform) {
      nextByPlatform[primaryPlatform] = (nextByPlatform[primaryPlatform] || 0) + ingestedCount;
    }
  }
  const updated = {
    total: (syncStats.total || 0) + ingestedCount,
    byPlatform: nextByPlatform,
    lastSyncAt: new Date().toISOString(),
    lastBatchIngested: ingestedCount,
  };
  await chrome.storage.local.set({ syncStats: updated });

  if (updated.total > 0) {
    try {
      await chrome.action.setBadgeBackgroundColor({ color: '#16a34a' });
      const label = updated.total > 99 ? '99+' : String(updated.total);
      await chrome.action.setBadgeText({ text: label });
    } catch {
      // Badge API optional
    }
  }
  return updated;
}

async function syncPostsToBackend(posts, { deduplicateInMemory = false } = {}) {
  const filtered = [];
  for (const post of posts || []) {
    const hasBody = post?.text && post.text.trim().length >= 12;
    const hasQuote = post?.quoted_text && post.quoted_text.trim().length >= 12;
    if (!post || !post.id || (!hasBody && !hasQuote)) continue;
    const key = postRichnessKey(post);
    if (deduplicateInMemory && syncedRichnessMemory.get(post.id) === key) continue;
    filtered.push(post);
  }
  if (!filtered.length) {
    return { ingested: 0, skipped: true };
  }

  const result = await callBackend('/api/feed/ingest', { posts: filtered });
  for (const post of filtered) {
    syncedRichnessMemory.set(post.id, postRichnessKey(post));
    if (syncedRichnessMemory.size > 4000) {
      const first = syncedRichnessMemory.keys().next().value;
      syncedRichnessMemory.delete(first);
    }
  }
  const stats = await recordSyncStats(filtered, Number(result.ingested || 0));
  return { ...result, stats };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    try {
      if (message.type === 'PROCESS_TAB_POSTS') {
        const result = await callBackend('/api/feed/process', message.payload);
        await chrome.storage.local.set({ lastAudit: result });
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'SYNC_TAB_POSTS') {
        const result = await syncPostsToBackend(message.payload?.posts || [], { deduplicateInMemory: false });
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'AUTO_SYNC_POSTS') {
        const settings = await getSettings();
        if (!settings.autoSync) {
          sendResponse({ ok: true, result: { ingested: 0, disabled: true } });
          return;
        }
        const result = await syncPostsToBackend(message.payload?.posts || [], { deduplicateInMemory: true });
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'TRANSLATE_TEXT') {
        const result = await callBackend('/api/translate', message.payload);
        sendResponse({ ok: true, result });
        return;
      }
      if (message.type === 'GET_SETTINGS') {
        const settings = await getSettings();
        sendResponse({ ok: true, settings });
        return;
      }
      if (message.type === 'UPDATE_SETTINGS') {
        const current = await getSettings();
        const next = {
          ...current,
          ...(message.payload || {}),
        };
        if (next.apiBaseUrl) {
          next.apiBaseUrl = normalizeBaseUrl(next.apiBaseUrl);
        }
        await chrome.storage.local.set(next);
        sendResponse({ ok: true, settings: next });
        return;
      }
      if (message.type === 'GET_SYNC_STATS') {
        const { syncStats = { total: 0, byPlatform: {}, lastSyncAt: '' } } = await chrome.storage.local.get('syncStats');
        sendResponse({ ok: true, syncStats });
        return;
      }
      if (message.type === 'OPEN_SAMVAD') {
        const settings = await getSettings();
        await chrome.tabs.create({ url: settings.apiBaseUrl });
        sendResponse({ ok: true });
        return;
      }
      sendResponse({ ok: false, error: 'Unknown message type' });
    } catch (err) {
      sendResponse({ ok: false, error: err?.message || String(err) });
    }
  })();
  return true;
});
