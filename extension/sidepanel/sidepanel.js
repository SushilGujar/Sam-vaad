function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

async function initSidePanel() {
  const settings = await chrome.storage.local.get(['apiBaseUrl', 'targetLanguage', 'strictness']);
  if (settings.apiBaseUrl) document.getElementById('sp-api').value = settings.apiBaseUrl;
  if (settings.targetLanguage) document.getElementById('sp-lang').value = settings.targetLanguage;
  if (settings.strictness) document.getElementById('sp-strictness').value = settings.strictness;

  document.getElementById('sp-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById('sp-status');
    const resultsEl = document.getElementById('sp-results');
    const apiBaseUrl = document.getElementById('sp-api').value.trim() || 'https://localhost:8000';
    const targetLanguage = document.getElementById('sp-lang').value;
    const strictness = document.getElementById('sp-strictness').value;

    await chrome.storage.local.set({ apiBaseUrl, targetLanguage, strictness });
    statusEl.textContent = 'Scanning active social tab...';
    resultsEl.replaceChildren();

    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab?.id) {
        statusEl.textContent = 'No active tab detected.';
        return;
      }

      const tabData = await chrome.tabs.sendMessage(tab.id, { type: 'EXTRACT_PAGE_POSTS' });
      const customPosts = tabData?.posts || [];
      if (!customPosts.length) {
        statusEl.textContent = 'No social posts detected on this tab. Open Threads, Facebook, Instagram, X, Bluesky, Mastodon, or Reddit.';
        return;
      }

      const resp = await chrome.runtime.sendMessage({
        type: 'PROCESS_TAB_POSTS',
        payload: {
          custom_posts: customPosts,
          include_demo: false,
          include_live: false,
          target_language: targetLanguage,
          strictness,
        },
      });

      if (!resp?.ok) {
        statusEl.textContent = `Backend unavailable (${resp?.error || 'error'}). Start Samvad server at ${apiBaseUrl}.`;
        return;
      }

      const { stats, original_posts } = resp.result;
      statusEl.textContent =
        `Audited ${stats.total_ingested} posts → ${stats.original_kept} originals, ` +
        `${stats.duplicates_removed} duplicates & ${stats.noise_filtered} noise removed.`;

      for (const post of original_posts) {
        const card = node('article', 'sp-card');
        card.append(
          node('div', 'sp-meta', `[${post.platform}] Fact ${post.fact_score}/100 · ${post.detected_language}→${post.target_language}`),
          node('p', '', post.translated_text)
        );
        resultsEl.append(card);
      }
    } catch (err) {
      statusEl.textContent = `Could not inspect active tab (${err.message}). Make sure the tab is a supported social site.`;
    }
  });

  document.getElementById('sp-sync-btn')?.addEventListener('click', async () => {
    const statusEl = document.getElementById('sp-status');
    const apiBaseUrl = document.getElementById('sp-api').value.trim() || 'https://127.0.0.1:8000';
    await chrome.storage.local.set({ apiBaseUrl });
    statusEl.textContent = 'Syncing posts from your logged-in tab into Samvad...';
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      const tabData = await chrome.tabs.sendMessage(tab.id, { type: 'EXTRACT_PAGE_POSTS' });
      const posts = tabData?.posts || [];
      if (!posts.length) {
        statusEl.textContent = 'No posts found on this tab yet. Scroll the feed and try again.';
        return;
      }
      const resp = await chrome.runtime.sendMessage({
        type: 'SYNC_TAB_POSTS',
        payload: { posts },
      });
      statusEl.textContent = resp?.ok
        ? `Synced ${resp.result.ingested} new post(s) directly to Samvad!`
        : `Sync error: ${resp?.error || 'failed'}`;
    } catch (err) {
      statusEl.textContent = `Sync failed (${err.message}).`;
    }
  });
}

document.addEventListener('DOMContentLoaded', initSidePanel);
