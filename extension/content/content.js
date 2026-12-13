(() => {
  'use strict';

  const AUTO_SYNC_PLATFORMS = new Set(['x', 'facebook', 'instagram', 'threads']);
  const UI_CHROME_RE = /^(like|likes|comment|comments|reply|replies|repost|reposts|retweet|share|send|save|more|see more|see less|follow|following|sponsored|suggested for you|translated|view all \d+ comments|add a comment.*|\d+[.,]?\d*[kmb]?|\d+\s*[smhdw])$/i;

  const seenDecoratedSignatures = new Set();
  const autoSyncedIds = new Set();
  let autoSyncTimer = null;

  function detectPlatformFromHost() {
    const h = location.hostname.toLowerCase();
    if (h.includes('threads.')) return 'threads';
    if (h.includes('facebook.com')) return 'facebook';
    if (h.includes('instagram.com')) return 'instagram';
    if (h.includes('x.com') || h.includes('twitter.com')) return 'x';
    if (h.includes('bsky.app')) return 'bluesky';
    if (h.includes('reddit.com')) return 'reddit';
    if (h.includes('mastodon')) return 'mastodon';
    return 'manual';
  }

  function stableHash(input) {
    let h = 0x811c9dc5;
    for (let i = 0; i < input.length; i += 1) {
      h ^= input.charCodeAt(i);
      h = Math.imul(h, 0x01000193);
    }
    return (h >>> 0).toString(16).padStart(8, '0');
  }

  function cleanUrl(raw) {
    try {
      const u = new URL(raw, location.origin);
      const dropPrefixes = ['utm_', 'fbclid', '__cft__', '__tn__', 'igsh', 's', 't'];
      for (const key of Array.from(u.searchParams.keys())) {
        const lower = key.toLowerCase();
        if (dropPrefixes.some((p) => lower === p || lower.startsWith(p))) {
          u.searchParams.delete(key);
        }
      }
      return u.toString();
    } catch {
      return '';
    }
  }

  function parseCompactCount(raw) {
    if (!raw) return 0;
    const m = String(raw).match(/(\d+(?:[.,]\d+)?)\s*([kmb])?/i);
    if (!m) return 0;
    let num = parseFloat(m[1].replace(',', ''));
    if (!Number.isFinite(num)) return 0;
    const unit = (m[2] || '').toLowerCase();
    if (unit === 'k') num *= 1e3;
    else if (unit === 'm') num *= 1e6;
    else if (unit === 'b') num *= 1e9;
    return Math.round(num);
  }

  function getCleanTextWithoutInjected(el) {
    if (!el) return '';
    const clone = el.cloneNode(true);
    clone.querySelectorAll('.verity-toolbar, .verity-translation-box').forEach((n) => n.remove());
    return (clone.innerText || clone.textContent || '').trim();
  }

  function extractExternalUrls(container, ownHostKeyword) {
    const urls = [];
    for (const a of container.querySelectorAll('a[href^="http"]')) {
      if (a.closest('.verity-toolbar')) continue;
      const href = cleanUrl(a.href);
      if (!href) continue;
      const lower = href.toLowerCase();
      if (ownHostKeyword && lower.includes(ownHostKeyword)) continue;
      if (lower.includes('l.facebook.com/l.php')) {
        try {
          const target = new URL(href).searchParams.get('u');
          if (target && !urls.includes(target)) urls.push(cleanUrl(target));
        } catch {
          // ignore
        }
        continue;
      }
      if (lower.includes('t.co/')) {
        const visible = (a.innerText || '').trim();
        if (/^https?:\/\//i.test(visible) && !urls.includes(visible)) {
          urls.push(visible);
        }
        continue;
      }
      if (!urls.includes(href)) urls.push(href);
    }
    return urls.slice(0, 4);
  }

  function extractImages(container, srcMatchers, minWidth = 180) {
    const media = [];
    const seen = new Set();
    for (const img of container.querySelectorAll('img[src]')) {
      if (img.closest('.verity-toolbar')) continue;
      const src = img.currentSrc || img.src || '';
      if (!src || src.startsWith('data:') || seen.has(src)) continue;
      if (srcMatchers.length && !srcMatchers.some((m) => src.includes(m))) continue;
      const w = img.naturalWidth || img.clientWidth || 0;
      const h = img.naturalHeight || img.clientHeight || 0;
      if (w > 0 && w < minWidth) continue;
      if (h > 0 && h < 120) continue;
      seen.add(src);
      media.push({
        type: 'image',
        url: src,
        alt: (img.alt || '').trim().slice(0, 180),
      });
      if (media.length >= 4) break;
    }
    return media;
  }

  function extractXPost(el) {
    const textEl = el.querySelector('[data-testid="tweetText"]');
    const text = getCleanTextWithoutInjected(textEl);
    if (text.length < 12) return null;

    let author = 'X User';
    let handle = '@x';
    const userBox = el.querySelector('[data-testid="User-Name"]');
    if (userBox) {
      const spans = Array.from(userBox.querySelectorAll('span'))
        .map((s) => (s.textContent || '').trim())
        .filter((t) => t && t !== '·');
      const handleCandidate = spans.find((t) => t.startsWith('@'));
      if (handleCandidate) handle = handleCandidate;
      const nameCandidate = spans.find((t) => !t.startsWith('@') && t.length > 0);
      if (nameCandidate) author = nameCandidate;
    }

    let postUrl = location.href;
    let statusId = '';
    const statusLink = el.querySelector('a[href*="/status/"]');
    if (statusLink) {
      postUrl = cleanUrl(statusLink.href) || location.href;
      const m = statusLink.getAttribute('href')?.match(/\/status\/(\d+)/);
      if (m) statusId = m[1];
    }

    const timeEl = el.querySelector('time[datetime]');
    const createdAt = timeEl?.getAttribute('datetime') || new Date().toISOString();

    const socialCtx = (el.querySelector('[data-testid="socialContext"]')?.textContent || '').toLowerCase();
    const isRepost = socialCtx.includes('repost') || socialCtx.includes('retweet');

    const likes = parseCompactCount(el.querySelector('[data-testid="like"]')?.getAttribute('aria-label'));
    const reposts = parseCompactCount(el.querySelector('[data-testid="retweet"]')?.getAttribute('aria-label'));
    const replies = parseCompactCount(el.querySelector('[data-testid="reply"]')?.getAttribute('aria-label'));

    const media = extractImages(el, ['pbs.twimg.com/media'], 140);
    const externalUrls = extractExternalUrls(el, 'x.com');

    const id = statusId ? `x-ext-${statusId}` : `x-ext-${stableHash(`${handle}|${text.slice(0, 180)}`)}`;

    return {
      id,
      platform: 'x',
      author,
      author_handle: handle,
      text: text.slice(0, 1400),
      url: postUrl,
      created_at: createdAt,
      is_repost: isRepost,
      external_urls: externalUrls,
      media_type: media.length ? 'image' : 'text',
      metadata: media.length ? { media } : {},
      likes,
      reposts,
      replies,
    };
  }

  function extractThreadsPost(el) {
    const postLink = el.querySelector('a[href*="/post/"]');
    const postUrl = postLink ? cleanUrl(postLink.href) : location.href;
    const codeMatch = postUrl.match(/\/post\/([A-Za-z0-9_-]+)/);

    let handle = '@threads';
    let author = 'Threads User';
    const profileLink = el.querySelector('a[href^="/@"]');
    if (profileLink) {
      const m = (profileLink.getAttribute('href') || '').match(/^\/(@[^/?#]+)/);
      if (m) {
        handle = m[1];
        author = m[1].slice(1);
      }
    }

    const timeEl = el.querySelector('time[datetime]');
    const createdAt = timeEl?.getAttribute('datetime') || new Date().toISOString();

    // Collect clean prose lines excluding handle, timestamp, and UI action counters
    const lines = [];
    const seenLine = new Set();
    for (const node of el.querySelectorAll('span[dir="auto"], div[dir="auto"]')) {
      if (node.closest('.verity-toolbar')) continue;
      if (node.querySelector('div[dir="auto"], span[dir="auto"]')) continue;
      const t = (node.innerText || '').trim();
      if (!t || t.length < 3 || seenLine.has(t)) continue;
      if (t === author || t === handle || UI_CHROME_RE.test(t)) continue;
      seenLine.add(t);
      lines.push(t);
    }
    const text = lines.join('\n').trim();
    if (text.length < 12) return null;

    const media = extractImages(el, ['cdninstagram.com', 'fbcdn.net'], 180);
    const externalUrls = extractExternalUrls(el, 'threads.');
    const id = codeMatch ? `threads-ext-${codeMatch[1]}` : `threads-ext-${stableHash(`${handle}|${text.slice(0, 180)}`)}`;

    return {
      id,
      platform: 'threads',
      author,
      author_handle: handle,
      text: text.slice(0, 1400),
      url: postUrl,
      created_at: createdAt,
      external_urls: externalUrls,
      media_type: media.length ? 'image' : 'text',
      metadata: media.length ? { media } : {},
    };
  }

  function extractInstagramPost(el) {
    const postLink = el.querySelector('a[href*="/p/"], a[href*="/reel/"]');
    const postUrl = postLink ? cleanUrl(postLink.href) : location.href;
    const codeMatch = postUrl.match(/\/(?:p|reel)\/([A-Za-z0-9_-]+)/);

    let author = 'Instagram';
    let handle = '@instagram';
    const header = el.querySelector('header') || el;
    for (const a of header.querySelectorAll('a[href^="/"]')) {
      const href = a.getAttribute('href') || '';
      if (/^\/(p|reel|explore|locations|stories|accounts)\//.test(href)) continue;
      const uname = href.replace(/^\/|\/$/g, '').split('/')[0];
      if (uname && uname.length >= 2) {
        author = uname;
        handle = `@${uname}`;
        break;
      }
    }

    const timeEl = el.querySelector('time[datetime]');
    const createdAt = timeEl?.getAttribute('datetime') || new Date().toISOString();

    const captionParts = [];
    const seen = new Set();
    const h1 = el.querySelector('h1');
    if (h1) {
      const t = getCleanTextWithoutInjected(h1);
      if (t.length >= 12) {
        seen.add(t);
        captionParts.push(t);
      }
    }
    if (!captionParts.length) {
      for (const span of el.querySelectorAll('span[dir="auto"], span')) {
        if (span.closest('header') || span.closest('.verity-toolbar')) continue;
        if (span.querySelector('span')) continue;
        const t = (span.innerText || '').trim();
        if (t.length < 15 || seen.has(t) || UI_CHROME_RE.test(t) || t === author) continue;
        seen.add(t);
        captionParts.push(t);
        if (captionParts.length >= 3) break;
      }
    }

    const text = captionParts.join('\n').trim();
    if (text.length < 12) return null;

    const media = extractImages(el, ['cdninstagram.com', 'fbcdn.net'], 200);
    const id = codeMatch ? `ig-ext-${codeMatch[1]}` : `ig-ext-${stableHash(`${handle}|${text.slice(0, 180)}`)}`;

    return {
      id,
      platform: 'instagram',
      author,
      author_handle: handle,
      text: text.slice(0, 1400),
      url: postUrl,
      created_at: createdAt,
      external_urls: extractExternalUrls(el, 'instagram.com'),
      media_type: media.length ? 'image' : 'text',
      metadata: media.length ? { media } : {},
    };
  }

  function extractFacebookPost(el) {
    // Skip nested comment articles inside another Facebook post
    if (el.parentElement?.closest('div[role="article"]')) return null;

    const fullTextCheck = getCleanTextWithoutInjected(el).slice(0, 260);
    if (/\bSponsored\b/.test(fullTextCheck)) return null;

    let author = 'Facebook';
    let handle = '@facebook';
    const authorLink = el.querySelector('h2 a, h3 a, h4 a, strong a');
    if (authorLink) {
      const name = (authorLink.innerText || '').trim();
      if (name && name.length >= 2 && name.length <= 80) {
        author = name;
        handle = `@${name.toLowerCase().replace(/[^a-z0-9]+/g, '') || 'facebook'}`;
      }
    }

    let postUrl = location.href;
    const permLink = el.querySelector(
      'a[href*="/posts/"], a[href*="/permalink/"], a[href*="story_fbid="], a[href*="/videos/"], a[href*="/reel/"]'
    );
    if (permLink) {
      postUrl = cleanUrl(permLink.href) || location.href;
    }

    const msgBlocks = el.querySelectorAll('[data-ad-preview="message"], [data-ad-comet-preview="message"]');
    const lines = [];
    const seen = new Set();
    const candidates = msgBlocks.length ? msgBlocks : el.querySelectorAll('div[dir="auto"]');
    for (const block of candidates) {
      if (block.closest('.verity-toolbar')) continue;
      if (!msgBlocks.length && block.querySelector('div[dir="auto"]')) continue;
      const t = getCleanTextWithoutInjected(block);
      if (t.length < 12 || seen.has(t) || t === author || UI_CHROME_RE.test(t)) continue;
      seen.add(t);
      lines.push(t);
      if (lines.length >= 6) break;
    }
    const text = lines.join('\n\n').trim();
    if (text.length < 15) return null;

    const media = extractImages(el, ['fbcdn.net'], 200);
    const id = `fb-ext-${stableHash(`${author}|${text.slice(0, 180)}`)}`;

    return {
      id,
      platform: 'facebook',
      author,
      author_handle: handle,
      text: text.slice(0, 1400),
      url: postUrl,
      created_at: new Date().toISOString(),
      external_urls: extractExternalUrls(el, 'facebook.com'),
      media_type: media.length ? 'image' : 'text',
      metadata: media.length ? { media } : {},
    };
  }

  function extractGenericPost(el, platform) {
    const text = getCleanTextWithoutInjected(el).slice(0, 1200);
    if (text.length < 20) return null;
    const link = el.querySelector('a[href*="/post/"], a[href*="/status/"], a[href*="/comments/"], time')?.closest('a');
    const url = link ? cleanUrl(link.href) : location.href;
    return {
      id: `ext-${platform}-${stableHash(text.slice(0, 180))}`,
      platform,
      author: `${platform} feed`,
      author_handle: `@${platform}`,
      text,
      url,
      created_at: new Date().toISOString(),
      external_urls: extractExternalUrls(el, location.hostname),
      media_type: 'text',
      metadata: {},
    };
  }

  function getPostContainers(platform) {
    if (platform === 'x') return Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
    if (platform === 'threads') {
      const pressables = Array.from(document.querySelectorAll('div[data-pressable-container="true"]'));
      return pressables.length ? pressables : Array.from(document.querySelectorAll('article'));
    }
    if (platform === 'instagram') return Array.from(document.querySelectorAll('article'));
    if (platform === 'facebook') return Array.from(document.querySelectorAll('div[role="article"]'));
    if (platform === 'reddit') return Array.from(document.querySelectorAll('shreddit-post, article'));
    return Array.from(document.querySelectorAll('article, div[role="article"]'));
  }

  function extractPostFromElement(el, platform) {
    if (platform === 'x') return extractXPost(el);
    if (platform === 'threads') return extractThreadsPost(el);
    if (platform === 'instagram') return extractInstagramPost(el);
    if (platform === 'facebook') return extractFacebookPost(el);
    return extractGenericPost(el, platform);
  }

  function extractPostsPayload(limit = 25) {
    const platform = detectPlatformFromHost();
    const containers = getPostContainers(platform);
    const posts = [];
    const seenIds = new Set();

    for (const el of containers) {
      const post = extractPostFromElement(el, platform);
      if (!post || seenIds.has(post.id)) continue;
      seenIds.add(post.id);
      posts.push(post);
      if (posts.length >= limit) break;
    }
    return posts;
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

  async function decoratePostsBatch(elements, platform, settings) {
    if (!settings.showInlineBadges) return;
    const BATCH = 15;
    for (let i = 0; i < elements.length; i += BATCH) {
      const batch = elements.slice(i, i + BATCH);
      await new Promise((resolve) =>
        requestAnimationFrame(() => {
          for (const el of batch) {
            if (el.dataset.verityProcessed) continue;
            const extracted = extractPostFromElement(el, platform);
            if (!extracted) continue;
            el.dataset.verityProcessed = '1';

            const rawText = extracted.text;
            const sig = normalizeSignature(rawText);
            const isDup = sig.length > 20 && seenDecoratedSignatures.has(sig);
            if (sig.length > 20) seenDecoratedSignatures.add(sig);

            const { factScore, isNoise } = quickLocalScore(rawText);

            const toolbar = document.createElement('div');
            toolbar.className = 'verity-toolbar';

            const statusPill = document.createElement('span');
            if (isDup) {
              statusPill.className = 'verity-pill verity-pill--bad';
              statusPill.textContent = 'Duplicate';
              if (settings.hideDuplicates) el.classList.add('verity-suppressed');
            } else if (isNoise) {
              statusPill.className = 'verity-pill verity-pill--bad';
              statusPill.textContent = 'Noise';
              if (settings.hideNoise) el.classList.add('verity-suppressed');
            } else {
              statusPill.className = 'verity-pill verity-pill--good';
              statusPill.textContent = 'Samvad · Signal';
            }

            const factPill = document.createElement('span');
            const tierCls =
              factScore >= 75
                ? 'verity-pill--good'
                : factScore >= 50
                ? 'verity-pill--mid'
                : 'verity-pill--bad';
            factPill.className = `verity-pill ${tierCls}`;
            factPill.textContent = `Fact ${factScore}`;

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
                  : `Translation unavailable (${res?.error || 'offline'})`;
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

  function scheduleAutoSync(platform) {
    if (!AUTO_SYNC_PLATFORMS.has(platform)) return;
    clearTimeout(autoSyncTimer);
    autoSyncTimer = setTimeout(async () => {
      try {
        const posts = extractPostsPayload(25).filter((p) => !autoSyncedIds.has(p.id));
        if (!posts.length) return;
        const resp = await chrome.runtime.sendMessage({
          type: 'AUTO_SYNC_POSTS',
          payload: { posts },
        });
        if (resp?.ok) {
          for (const p of posts) autoSyncedIds.add(p.id);
        }
      } catch {
        // Extension context reloaded or offline
      }
    }, 3000);
  }

  async function scanCurrentDom() {
    try {
      const platform = detectPlatformFromHost();
      const resp = await chrome.runtime.sendMessage({ type: 'GET_SETTINGS' });
      const settings = resp?.settings || {
        targetLanguage: 'en',
        autoSync: true,
        showInlineBadges: false,
        hideDuplicates: true,
        hideNoise: true,
      };
      if (settings.showInlineBadges === true) {
        const elements = getPostContainers(platform).filter((el) => !el.dataset.verityProcessed);
        if (elements.length) {
          await decoratePostsBatch(elements, platform, settings);
        }
      } else {
        document.querySelectorAll('.verity-toolbar, .verity-translation-box').forEach((n) => n.remove());
        document.querySelectorAll('.verity-suppressed').forEach((n) => n.classList.remove('verity-suppressed'));
      }
      if (settings.autoSync) {
        scheduleAutoSync(platform);
      }
    } catch (err) {
      console.debug('Samvad scan skipped:', err);
    }
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type === 'EXTRACT_PAGE_POSTS') {
      sendResponse({
        posts: extractPostsPayload(30),
        platform: detectPlatformFromHost(),
        url: location.href,
      });
    }
    return true;
  });

  let mutationTimer = null;
  const observer = new MutationObserver(() => {
    clearTimeout(mutationTimer);
    mutationTimer = setTimeout(() => {
      scanCurrentDom();
    }, 600);
  });
  observer.observe(document.body, { childList: true, subtree: true });
  scanCurrentDom();
})();
