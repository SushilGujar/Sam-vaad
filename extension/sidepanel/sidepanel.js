const PROD_API = 'https://sam-vaad.online';

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function updatePresetHighlight(url) {
  const clean = String(url || '').trim().replace(/\/+$/, '');
  for (const btn of document.querySelectorAll('[data-api-preset]')) {
    btn.classList.toggle('is-active', btn.dataset.apiPreset === clean);
  }
}

function renderStats(stats) {
  const totalEl = document.getElementById('sp-total-synced');
  const chipsEl = document.getElementById('sp-platform-chips');
  if (totalEl) totalEl.textContent = String(stats?.total || 0);
  if (!chipsEl) return;

  chipsEl.replaceChildren();
  const byPlat = stats?.byPlatform || {};
  const entries = [
    ['x', 'X'],
    ['facebook', 'FB'],
    ['instagram', 'IG'],
    ['threads', 'Threads'],
  ];
  for (const [key, label] of entries) {
    const count = Number(byPlat[key] || 0);
    const chip = node('span', `sp-chip${count > 0 ? ' is-lit' : ''}`, `${label}: ${count}`);
    chipsEl.appendChild(chip);
  }
}

async function persistSettingsFromForm() {
  const apiBaseUrl = (document.getElementById('sp-api').value.trim() || PROD_API).replace(/\/+$/, '');
  const syncToken = (document.getElementById('sp-token')?.value || '').trim();
  const targetLanguage = document.getElementById('sp-lang').value;
  const strictness = document.getElementById('sp-strictness').value;
  const autoSync = document.getElementById('sp-autosync').checked;
  const showInlineBadges = document.getElementById('sp-inline-badges').checked;

  updatePresetHighlight(apiBaseUrl);
  await chrome.runtime.sendMessage({
    type: 'UPDATE_SETTINGS',
    payload: { apiBaseUrl, syncToken, targetLanguage, strictness, autoSync, showInlineBadges },
  });
  return { apiBaseUrl, syncToken, targetLanguage, strictness, autoSync, showInlineBadges };
}

async function extractFromActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) {
    throw new Error('No active browser tab detected.');
  }
  const tabData = await chrome.tabs.sendMessage(tab.id, { type: 'EXTRACT_PAGE_POSTS' });
  return { tab, posts: tabData?.posts || [], platform: tabData?.platform || '' };
}

async function initSidePanel() {
  const statusEl = document.getElementById('sp-status');
  const resultsEl = document.getElementById('sp-results');
  const apiInput = document.getElementById('sp-api');

  const settingsResp = await chrome.runtime.sendMessage({ type: 'GET_SETTINGS' });
  const settings = settingsResp?.settings || {};
  apiInput.value = settings.apiBaseUrl || PROD_API;
  const tokenInput = document.getElementById('sp-token');
  if (tokenInput) tokenInput.value = settings.syncToken || '';
  updatePresetHighlight(apiInput.value);
  if (settings.targetLanguage) document.getElementById('sp-lang').value = settings.targetLanguage;
  if (settings.strictness) document.getElementById('sp-strictness').value = settings.strictness;
  document.getElementById('sp-autosync').checked = settings.autoSync !== false;
  document.getElementById('sp-inline-badges').checked = Boolean(settings.showInlineBadges);

  const statsResp = await chrome.runtime.sendMessage({ type: 'GET_SYNC_STATS' });
  renderStats(statsResp?.syncStats);

  for (const btn of document.querySelectorAll('[data-api-preset]')) {
    btn.addEventListener('click', async () => {
      apiInput.value = btn.dataset.apiPreset;
      await persistSettingsFromForm();
      statusEl.textContent = `Switched backend to ${btn.dataset.apiPreset}`;
    });
  }

  for (const id of ['sp-api', 'sp-token', 'sp-lang', 'sp-strictness', 'sp-autosync', 'sp-inline-badges']) {
    document.getElementById(id)?.addEventListener('change', async () => {
      await persistSettingsFromForm();
    });
  }

  document.getElementById('sp-open-app')?.addEventListener('click', async () => {
    await persistSettingsFromForm();
    await chrome.runtime.sendMessage({ type: 'OPEN_SAMVAD' });
  });

  document.getElementById('sp-sync-btn')?.addEventListener('click', async () => {
    const syncBtn = document.getElementById('sp-sync-btn');
    syncBtn.disabled = true;
    const cfg = await persistSettingsFromForm();
    statusEl.textContent = 'Reading posts from your active social tab...';
    try {
      const { posts, platform } = await extractFromActiveTab();
      if (!posts.length) {
        statusEl.textContent =
          'No posts detected on this tab yet. Open X, Facebook, Instagram, or Threads, scroll a bit, and try again.';
        return;
      }
      const resp = await chrome.runtime.sendMessage({
        type: 'SYNC_TAB_POSTS',
        payload: { posts },
      });
      if (!resp?.ok) {
        statusEl.textContent = `Sync failed: ${resp?.error || 'unknown error'}`;
        return;
      }
      if (resp.result?.stats) renderStats(resp.result.stats);
      const count = Number(resp.result?.ingested || 0);
      statusEl.textContent =
        count > 0
          ? `Synced ${count} new ${platform || 'social'} post${count === 1 ? '' : 's'} to ${cfg.apiBaseUrl}!`
          : `Found ${posts.length} ${platform || 'social'} posts — all already synced in Samvad.`;
    } catch (err) {
      statusEl.textContent = `Could not read this tab (${err.message}). Refresh the X/Meta tab after loading the extension.`;
    } finally {
      syncBtn.disabled = false;
    }
  });

  document.getElementById('sp-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const cfg = await persistSettingsFromForm();
    statusEl.textContent = 'Auditing active social tab...';
    resultsEl.replaceChildren();

    try {
      const { posts } = await extractFromActiveTab();
      if (!posts.length) {
        statusEl.textContent =
          'No social posts detected on this tab. Open X, Facebook, Instagram, Threads, Bluesky, Mastodon, or Reddit.';
        return;
      }

      const resp = await chrome.runtime.sendMessage({
        type: 'PROCESS_TAB_POSTS',
        payload: {
          custom_posts: posts,
          include_demo: false,
          include_live: false,
          target_language: cfg.targetLanguage,
          strictness: cfg.strictness,
        },
      });

      if (!resp?.ok) {
        statusEl.textContent = `Backend unavailable (${resp?.error || 'error'}) at ${cfg.apiBaseUrl}.`;
        return;
      }

      const { stats, original_posts } = resp.result;
      statusEl.textContent =
        `Audited ${stats.total_ingested} → ${stats.original_kept} originals ` +
        `(${stats.duplicates_removed} dupes, ${stats.noise_filtered} noise filtered).`;

      for (const post of original_posts) {
        const card = node('article', 'sp-card');
        card.append(
          node(
            'div',
            'sp-meta',
            `${post.author} (${post.author_handle}) · ${post.platform} · Fact ${post.fact_score}/100`
          ),
          node('p', 'sp-body', post.translated_text)
        );
        resultsEl.append(card);
      }
    } catch (err) {
      statusEl.textContent = `Could not inspect active tab (${err.message}). Refresh the social tab after loading the extension.`;
    }
  });
}

document.addEventListener('DOMContentLoaded', initSidePanel);
