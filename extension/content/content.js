const POST_SELECTORS = [
  'article[data-testid="tweet"]',
  'div[data-pressable-container="true"]',
  'shreddit-post',
  'div[role="article"]',
  'article',
];

function detectPlatformFromHost() {
  const h = location.hostname;
  if (h.includes('threads')) return 'threads';
  if (h.includes('facebook')) return 'facebook';
  if (h.includes('instagram')) return 'instagram';
  if (h.includes('x.com') || h.includes('twitter.com')) return 'x';
  if (h.includes('bsky.app')) return 'bluesky';
  if (h.includes('reddit.com')) return 'reddit';
  if (h.includes('mastodon')) return 'mastodon';
  return 'manual';
}

function quickLocalScore(text) {
  let fact = 62;
  const lower = text.toLowerCase();
  if (/https?:\/\/\S+/.test(text)) fact += 12;
  if (/\b\d+(?:\.\d+)?%/.test(text)) fact += 8;
  if (/100% proven|share before deleted|airdrop live|100x gem/i.test(lower)) fact -= 30;
  fact = Math.max(5, Math.min(99, fact));

  const isNoise =
    /like\s*&\s*rt|follow for part 2|airdrop live|claim your \$|comment ['"]?\w+['"]? below/i.test(lower) ||
    text.trim().split(/\s+/).length < 5;

  return { factScore: fact, isNoise };
}

function normalizeSignature(text) {
  return text
    .replace(/^RT\s+@[\w.-]+:\s*/i, '')
    .replace(/https?:\/\/\S+/g, '')
    .toLowerCase()
    .replace(/[^\w\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 140);
}

function collectPostElements() {
  const found = new Set();
  for (const sel of POST_SELECTORS) {
    for (const el of document.querySelectorAll(sel)) {
      if (!el.dataset.verityProcessed && (el.innerText || '').trim().length > 15) {
        found.add(el);
      }
    }
  }
  return Array.from(found);
}

const seenSignatures = new Set();

async function decoratePostsBatch(elements, settings) {
  const BATCH = 20;
  for (let i = 0; i < elements.length; i += BATCH) {
    const batch = elements.slice(i, i + BATCH);
    await new Promise((resolve) =>
      requestAnimationFrame(() => {
        for (const el of batch) {
          if (el.dataset.verityProcessed) continue;
          el.dataset.verityProcessed = '1';

          const rawText = (el.innerText || '').trim().slice(0, 1200);
          const sig = normalizeSignature(rawText);
          const isDup = sig.length > 20 && seenSignatures.has(sig);
          if (sig.length > 20) seenSignatures.add(sig);

          const { factScore, isNoise } = quickLocalScore(rawText);

          const toolbar = document.createElement('div');
          toolbar.className = 'verity-toolbar';

          const statusPill = document.createElement('span');
          if (isDup) {
            statusPill.className = 'verity-pill verity-pill--bad';
            statusPill.textContent = 'Duplicate Suppressed';
            if (settings.hideDuplicates) el.classList.add('verity-suppressed');
          } else if (isNoise) {
            statusPill.className = 'verity-pill verity-pill--bad';
            statusPill.textContent = 'Noise Filtered';
            if (settings.hideNoise) el.classList.add('verity-suppressed');
          } else {
            statusPill.className = 'verity-pill verity-pill--good';
            statusPill.textContent = '★ Original';
          }

          const factPill = document.createElement('span');
          const tierCls =
            factScore >= 75
              ? 'verity-pill--good'
              : factScore >= 50
              ? 'verity-pill--mid'
              : 'verity-pill--bad';
          factPill.className = `verity-pill ${tierCls}`;
          factPill.textContent = `Fact ${factScore}/100`;

          const trBtn = document.createElement('button');
          trBtn.type = 'button';
          trBtn.className = 'verity-btn';
          trBtn.textContent = `Translate → ${settings.targetLanguage || 'en'}`;

          trBtn.addEventListener('click', async (ev) => {
            ev.stopPropagation();
            trBtn.disabled = true;
            trBtn.textContent = 'Translating...';
            try {
              const res = await chrome.runtime.sendMessage({
                type: 'TRANSLATE_TEXT',
                payload: {
                  text: rawText,
                  target_language: settings.targetLanguage || 'en',
                },
              });
              const box = document.createElement('div');
              box.className = 'verity-translation-box';
              box.textContent = res?.ok
                ? `${res.result.translated_text} [${res.result.engine}]`
                : `[Local preview → ${settings.targetLanguage}] ${rawText}`;
              toolbar.insertAdjacentElement('afterend', box);
              trBtn.textContent = 'Translated ✓';
            } catch {
              trBtn.textContent = 'Offline';
            } finally {
              trBtn.disabled = false;
            }
          });

          toolbar.append(statusPill, factPill, trBtn);
          el.prepend(toolbar);
        }
        resolve();
      })
    );
    if (globalThis.scheduler?.yield) {
      await scheduler.yield();
    }
  }
}

async function scanCurrentDom() {
  try {
    const resp = await chrome.runtime.sendMessage({ type: 'GET_SETTINGS' });
    const settings = resp?.settings || { targetLanguage: 'en', hideDuplicates: true, hideNoise: true };
    const elements = collectPostElements();
    if (elements.length) {
      await decoratePostsBatch(elements, settings);
    }
  } catch (err) {
    console.debug('Samvad scan skipped:', err);
  }
}

function extractPostsPayload() {
  const platform = detectPlatformFromHost();
  const nodes = [];
  for (const sel of POST_SELECTORS) {
    for (const el of document.querySelectorAll(sel)) {
      const txt = (el.innerText || '').trim();
      if (txt.length > 20) nodes.push(txt);
    }
    if (nodes.length >= 12) break;
  }
  return nodes.slice(0, 20).map((text, idx) => ({
    id: `ext-${platform}-${idx + 1}`,
    platform,
    author: `${platform} feed`,
    author_handle: `@${platform}`,
    text: text.slice(0, 1200),
    url: location.href,
  }));
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === 'EXTRACT_PAGE_POSTS') {
    sendResponse({ posts: extractPostsPayload(), url: location.href });
  }
  return true;
});

const observer = new MutationObserver(() => {
  scanCurrentDom();
});
observer.observe(document.body, { childList: true, subtree: true });
scanCurrentDom();
