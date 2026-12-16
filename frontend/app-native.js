import { getLocale, initLocale, setLocale, t } from './i18n.js?v=26';

const STORAGE_CONFIG = 'samvad_ai_config';
const STORAGE_PREFS = 'samvad_profile_prefs';
const STORAGE_SESSION_ID = 'samvad_session_id';
const IS_LOCAL_DEV = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);

function getSessionId() {
  try {
    let sid = sessionStorage.getItem(STORAGE_SESSION_ID);
    if (!sid) {
      sid = `sess-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      sessionStorage.setItem(STORAGE_SESSION_ID, sid);
    }
    return sid;
  } catch {
    return `sess-${Date.now()}`;
  }
}

const LANGS = {
  en: 'English',
  'zh-CN': '中文',
  hi: 'हिन्दी',
  es: 'Español',
  ar: 'العربية',
  fr: 'Français',
  bn: 'বাংলা',
  pt: 'Português',
  ru: 'Русский',
  ur: 'اردو',
  id: 'Bahasa Indonesia',
  de: 'Deutsch',
  ja: '日本語',
  mr: 'मराठी',
  te: 'తెలుగు',
  tr: 'Türkçe',
  ta: 'தமிழ்',
  vi: 'Tiếng Việt',
  ko: '한국어',
  pa: 'ਪੰਜਾਬੀ',
  gu: 'ગુજરાતી',
  kn: 'ಕನ್ನಡ',
  ml: 'മലയാളം',
  fa: 'فارسی',
  it: 'Italiano',
  th: 'ไทย',
  ms: 'Bahasa Melayu',
};

function detectBrowserLanguage() {
  const candidates = [...(navigator.languages || []), navigator.language || 'en'];
  for (const raw of candidates) {
    const norm = String(raw || '').trim();
    if (!norm) continue;
    if (LANGS[norm]) return norm;
    const short = norm.split('-')[0].toLowerCase();
    if (short === 'zh') return 'zh-CN';
    if (LANGS[short]) return short;
  }
  return 'en';
}

function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === 'light' || theme === 'dark') {
    root.dataset.theme = theme;
  } else {
    delete root.dataset.theme;
  }
}

const DEFAULT_PREFS = {
  query: '',
  targetLanguage: detectBrowserLanguage(),
  theme: 'system',
  strictness: 'balanced',
  minFactScore: 0,
  includeDemo: true,
  includeLive: true,
  platforms: ['threads', 'instagram', 'facebook', 'x', 'bluesky', 'mastodon', 'reddit', 'rss', 'manual'],
  profileImage: '',
};

function loadPrefs() {
  try {
    return { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem(STORAGE_PREFS) || '{}') };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

function savePrefs(next) {
  state.prefs = next;
  try {
    localStorage.setItem(STORAGE_PREFS, JSON.stringify(next));
  } catch {
    // Ignore quota errors
  }
}

function loadConfig() {
  try {
    return JSON.parse(sessionStorage.getItem(STORAGE_CONFIG) || '{}');
  } catch {
    return {};
  }
}

function saveConfig(cfg) {
  state.config = cfg;
  try {
    sessionStorage.setItem(STORAGE_CONFIG, JSON.stringify(cfg));
  } catch {
    // Ignore
  }
}

const LIVE_POLL_MS = 12000;

function loadViewedSet(sessionId) {
  try {
    const raw = JSON.parse(sessionStorage.getItem(`samvad_viewed_${sessionId}`) || '[]');
    return new Set(Array.isArray(raw) ? raw : []);
  } catch {
    return new Set();
  }
}

function saveViewedSet(sessionId, viewedSet) {
  try {
    sessionStorage.setItem(`samvad_viewed_${sessionId}`, JSON.stringify([...viewedSet].slice(-400)));
  } catch {
    // Ignore storage limits
  }
}

const initialSessionId = getSessionId();

const state = {
  prefs: loadPrefs(),
  config: loadConfig(),
  lastResult: null,
  activeTab: 'for-you',
  searchQuery: '',
  focusedIndex: -1,
  sessionId: initialSessionId,
  viewedThisSession: loadViewedSet(initialSessionId),
  hiddenIds: new Set(),
  liveStream: true,
  renderedIds: new Set(),
  pendingPosts: [],
  lastFetchAt: 0,
  feedReqSeq: 0,
  activeFeedCtrl: null,
};

let viewObserver = null;
const viewTimers = new Map();

function formatDurationMinutes(seconds) {
  const mins = Math.max(1, Math.round(Number(seconds || 0) / 60));
  if (mins >= 1440) {
    const days = (mins / 1440).toFixed(1).replace(/\.0$/, '');
    return `${days}d`;
  }
  if (mins >= 60) {
    const hrs = (mins / 60).toFixed(1).replace(/\.0$/, '');
    return `${hrs}h`;
  }
  return `${mins}m`;
}

function attachViewTracking(card, postId) {
  if (!('IntersectionObserver' in window)) return;
  if (!viewObserver) {
    viewObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = entry.target.getAttribute('data-post-id');
          if (!id) continue;
          if (entry.isIntersecting && entry.intersectionRatio >= 0.25) {
            if (state.viewedThisSession.has(id) || viewTimers.has(id)) continue;
            const t = setTimeout(async () => {
              viewTimers.delete(id);
              state.viewedThisSession.add(id);
              saveViewedSet(state.sessionId, state.viewedThisSession);
              try {
                await fetch(`/api/posts/${encodeURIComponent(id)}/view`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ session_id: state.sessionId }),
                });
              } catch {
                // Non-fatal if backend offline
              }
            }, 650);
            viewTimers.set(id, t);
          } else if (viewTimers.has(id)) {
            clearTimeout(viewTimers.get(id));
            viewTimers.delete(id);
          }
        }
      },
      { threshold: [0.25] }
    );
  }
  viewObserver.observe(card);
}

function el(tag, attrs = {}, children = []) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k === 'className') n.className = v;
    else if (k === 'textContent') n.textContent = v;
    else if (k === 'href' && !/^https?:\/\//i.test(String(v))) continue;
    else n.setAttribute(k, String(v));
  }
  for (const c of children) {
    if (c != null) n.append(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return n;
}

function svgIcon(name) {
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const add = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    svg.append(node);
  };
  if (name === 'endorse') {
    add('path', { d: 'M12 4l7 8h-4.5v8h-5v-8H5z' });
  } else if (name === 'bookmark') {
    add('path', { d: 'M6 4h12v17l-6-4-6 4V4z' });
  } else if (name === 'note') {
    add('path', { d: 'M5 4h14v12H9l-4 4V4z' });
    add('path', { d: 'M9 9h6M9 12.5h4' });
  } else if (name === 'search') {
    add('circle', { cx: '11', cy: '11', r: '6.5' });
    add('path', { d: 'M20 20l-4.3-4.3' });
  } else if (name === 'translate') {
    add('path', { d: 'M4 7h11M9.5 4v3M12 7c-.8 3.2-2.7 5.6-6 7.5M7 9.5c1.1 1.7 2.6 3.1 4.5 4.2' });
    add('path', { d: 'M14 19l3-8 3 8M15.1 16.5h3.8' });
  } else if (name === 'external') {
    add('path', { d: 'M14 5h5v5' });
    add('path', { d: 'M10 14L19 5' });
    add('path', { d: 'M19 13v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5' });
  } else if (name === 'eye') {
    add('path', { d: 'M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z' });
    add('circle', { cx: '12', cy: '12', r: '2.6' });
  } else if (name === 'hide') {
    add('path', { d: 'M3 3l18 18' });
    add('path', { d: 'M10.6 6.2A9.8 9.8 0 0 1 12 6c6 0 9.5 6 9.5 6a16.4 16.4 0 0 1-3.1 3.9' });
    add('path', { d: 'M6.6 6.6A16.5 16.5 0 0 0 2.5 12s3.5 6 9.5 6c1.5 0 2.9-.4 4.1-1' });
  }
  return svg;
}

function formatCompactViews(views) {
  const n = Number(views || 0);
  if (!Number.isFinite(n) || n <= 0) return '';
  try {
    return new Intl.NumberFormat(getLocale(), { notation: 'compact', maximumFractionDigits: 1 }).format(n);
  } catch {
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, '')}K`;
    return String(Math.round(n));
  }
}

let activeActionsCard = null;

function setCardActionsOpen(card, open) {
  if (activeActionsCard && activeActionsCard !== card) {
    activeActionsCard.classList.remove('is-actions-open');
  }
  card.classList.toggle('is-actions-open', open);
  activeActionsCard = open ? card : null;
}

function attachCardRevealGestures(card) {
  let pressTimer = null;
  let startX = 0;
  let startY = 0;
  let longPressed = false;

  const clearPress = () => {
    if (pressTimer) {
      clearTimeout(pressTimer);
      pressTimer = null;
    }
  };

  card.addEventListener('pointerdown', (e) => {
    if (e.target.closest('a, button, input, textarea, select, summary, .media-stage')) return;
    if (e.pointerType === 'mouse') {
      if (e.button !== 0) return;
      setCardActionsOpen(card, !card.classList.contains('is-actions-open'));
      return;
    }
    // Touch / pen: reveal on long-press (380ms) without interfering with scrolling
    clearPress();
    longPressed = false;
    startX = e.clientX;
    startY = e.clientY;
    pressTimer = setTimeout(() => {
      pressTimer = null;
      longPressed = true;
      setCardActionsOpen(card, true);
      if (typeof navigator.vibrate === 'function') navigator.vibrate(12);
    }, 380);
  });

  card.addEventListener('pointermove', (e) => {
    if (!pressTimer) return;
    if (Math.hypot(e.clientX - startX, e.clientY - startY) > 10) {
      clearPress();
    }
  });

  card.addEventListener('pointerup', clearPress);
  card.addEventListener('pointercancel', clearPress);
  card.addEventListener('contextmenu', (e) => {
    if (longPressed) {
      e.preventDefault();
      longPressed = false;
    }
  });
}

function platformLogo(platform) {
  const key = String(platform).toLowerCase();
  const marks = {
    threads: '@',
    instagram: '◎',
    facebook: 'f',
    x: '𝕏',
    bluesky: '☁',
    mastodon: '≋',
    reddit: '●',
    rss: '≋',
    manual: '◈',
  };
  return el('span', {
    className: `platform-logo platform-logo--${key}`,
    textContent: marks[key] || '◉',
    'aria-label': key,
    role: 'img',
  });
}

function isValidExternalUrl(raw) {
  try {
    const u = new URL(raw);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    const h = u.hostname.toLowerCase();
    return h.includes('.') && !h.startsWith('.') && !h.endsWith('.') && h !== 'www' && h !== 'www.';
  } catch {
    return false;
  }
}

function cleanPostProse(text, stripUrls = false) {
  let out = String(text || '')
    // Strip broken ActivityPub/Flipboard URL artifacts like "https://www/ bbc.co.uk/..." or "www/ bbc.co.uk/..."
    .replace(/(?:https?:\/\/)?www\/?\s*\.\s*[a-z0-9.-]+\.[a-z]{2,}\/[^\n]*/gi, '')
    .replace(/(?:https?:\/\/)?www\/\s*[a-z0-9.-]+\.[a-z]{2,}\/[^\n]*/gi, '')
    // Strip broken space-split URLs with tracking params
    .replace(/(?:https?:\/\/)?(?:www\.\s+)?[a-z0-9-]+\.(?:co\.uk|com|org|net|gov|edu|io|ai|news)\/\S*\s+\S*\?utm_[^\s]+/gi, '')
    // Strip Flipboard/ActivityPub boilerplate "Posted into <Topic> @ <handle>"
    .replace(/(?:\n+|\s+)Posted\s+into\s+[^\n@]{1,80}@\s*[\w.-]+(?:@[\w.-]+)?\s*$/gi, '')
    .replace(/https?:\/\/[ \t]+/gi, (m) => m.replace(/\s+/g, ''));

  if (stripUrls) {
    out = out.replace(/https?:\/\/[^\s<>]+/gi, '');
  }

  // Strip noisy hashtag-only lines and trailing hashtag walls while keeping prose clean
  out = out
    .split('\n')
    .filter((line) => !/^\s*(?:#[\p{L}\p{N}_-]+\s*)+$/u.test(line))
    .map((line) => line.replace(/(?:\s+#[\p{L}\p{N}_-]+)+\s*$/gu, ''))
    .join('\n')
    .replace(/(?:#[\p{L}\p{N}_-]+\s*){2,}/gu, ' ')
    .replace(/#([\p{L}\p{N}_-]+)/gu, '$1');

  return out
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\s+([.,;:!?])/g, '$1')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function renderLinks(text, stripUrls = false) {
  const normalized = cleanPostProse(text, stripUrls);

  const root = document.createElement('div');
  root.className = 'post-content post-content--rich';
  const pattern = /(https?:\/\/[^\s<>]+|#[\p{L}\p{N}_-]+|@[\p{L}\p{N}_.-]+)/giu;
  let last = 0;

  for (const match of normalized.matchAll(pattern)) {
    if (match.index > last) root.append(document.createTextNode(normalized.slice(last, match.index)));
    const value = match[0];
    if (/^https?:\/\//i.test(value)) {
      const clean = value.replace(/[),.;!?]+$/, '');
      if (isValidExternalUrl(clean)) {
        const parsed = new URL(clean);
        const host = parsed.hostname.replace(/^www\./i, '');
        root.append(
          el('a', {
            href: parsed.href,
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'post-inline-link',
            textContent: host,
          })
        );
      }
      if (clean.length < value.length) root.append(document.createTextNode(value.slice(clean.length)));
    } else {
      root.append(
        el('span', {
          className: value[0] === '#' ? 'post-hashtag' : 'post-mention',
          textContent: value,
        })
      );
    }
    last = match.index + value.length;
  }

  if (last < normalized.length) root.append(document.createTextNode(normalized.slice(last)));
  return root;
}

function buildLinkPreviewCard(item) {
  if (!isValidExternalUrl(item.url)) return null;
  const host = item.domain || new URL(item.url).hostname.replace(/^www\./i, '');
  const card = el('a', {
    className: 'link-preview-card',
    href: item.url,
    target: '_blank',
    rel: 'noopener noreferrer',
  });
  if (item.thumbnail && isValidExternalUrl(item.thumbnail)) {
    const img = el('img', {
      className: 'link-preview-card__thumb',
      src: item.thumbnail,
      alt: item.title || host,
      loading: 'lazy',
    });
    img.addEventListener('error', () => img.remove());
    card.append(img);
  }
  const body = el('div', { className: 'link-preview-card__body' });
  body.append(el('span', { className: 'link-preview-card__domain', textContent: host }));
  if (item.title) {
    body.append(el('strong', { className: 'link-preview-card__title', textContent: item.title }));
  }
  if (item.description) {
    body.append(el('span', { className: 'link-preview-card__desc', textContent: item.description }));
  }
  card.append(body);
  return card;
}

function media(post) {
  const items = Array.isArray(post.media) ? [...post.media] : [];
  if (!items.length && Array.isArray(post.external_urls)) {
    const firstValid = post.external_urls.find((u) => isValidExternalUrl(u));
    if (firstValid) {
      items.push({
        type: 'link',
        url: firstValid,
        domain: new URL(firstValid).hostname.replace(/^www\./i, ''),
        title: '',
        description: '',
        thumbnail: '',
      });
    }
  }
  if (!items.length) return null;

  const grid = el('div', { className: 'post-media' });
  for (const item of items.slice(0, 5)) {
    if (!item.url) continue;
    if (item.type === 'video') {
      const v = el('video', { className: 'post-media__video', controls: true, preload: 'metadata' });
      if (item.thumbnail) v.poster = item.thumbnail;
      v.src = item.url;
      grid.append(v);
    } else if (item.type === 'video_poster') {
      const a = el('a', {
        className: 'post-media__link post-media__video-poster',
        href: item.url,
        target: '_blank',
        rel: 'noopener noreferrer',
        'aria-label': item.alt || 'Watch video',
      });
      if (item.thumbnail) {
        a.append(el('img', { className: 'post-media__image', src: item.thumbnail, alt: item.alt || 'Video preview', loading: 'lazy' }));
      }
      a.append(el('span', { className: 'video-poster-play', textContent: '▶ Watch video ↗' }));
      grid.append(a);
    } else if (item.type === 'audio') {
      const a = el('audio', { className: 'post-media__audio', controls: true });
      a.src = item.url;
      grid.append(a);
    } else if (item.type === 'image') {
      const a = el('a', { className: 'post-media__link', href: item.url, target: '_blank', rel: 'noopener noreferrer' });
      a.append(el('img', { className: 'post-media__image', src: item.url, alt: item.alt || 'Post image', loading: 'lazy' }));
      grid.append(a);
    } else if (item.type === 'link') {
      const preview = buildLinkPreviewCard(item);
      if (preview) grid.append(preview);
    }
  }
  return grid.childElementCount ? grid : null;
}

function hotness(post) {
  const views = Number(post.engagement?.views || 0);
  const created = Date.parse(post.created_at || '');
  const age = Number.isFinite(created) ? Math.max(0, (Date.now() - created) / 3600000) : 24;
  return Math.max(1, Math.round((Math.log10(views + 1) / (1 + age / 36)) * 100));
}

function factClass(score) {
  if (score >= 75) return 'badge--fact-high';
  if (score >= 50) return 'badge--fact-mid';
  return 'badge--fact-low';
}

function factIcon(score) {
  if (score >= 75) return '✓';
  if (score >= 50) return '◐';
  return '⚠';
}

function recencyBoost(post) {
  const created = Date.parse(post.created_at || '');
  if (!Number.isFinite(created)) return 0;
  const ageHours = Math.max(0, (Date.now() - created) / 3600000);
  return Math.max(0, 90 - ageHours * 4);
}

function getVisibleSortedPosts(posts) {
  const q = String(state.searchQuery || '').toLowerCase();
  return (posts || [])
    .filter((p) => !state.hiddenIds.has(p.id))
    .filter((p) => {
      if (!q) return true;
      const commentBlob = (p.comments || [])
        .map((c) => `${c.author || ''} ${c.author_handle || ''} ${c.text || ''} ${c.translated_text || ''}`)
        .join(' ');
      const haystack = `${p.original_text || ''} ${p.translated_text || ''} ${p.author || ''} ${p.author_handle || ''} ${p.canonical_text || ''} ${p.quoted_text || ''} ${commentBlob}`;
      return haystack.toLowerCase().includes(q);
    })
    .sort((a, b) => {
      if (a.platform === 'manual' && b.platform !== 'manual') return -1;
      if (b.platform === 'manual' && a.platform !== 'manual') return 1;
      const scoreB = b.fact_score * 0.65 + recencyBoost(b) + hotness(b) * 0.25;
      const scoreA = a.fact_score * 0.65 + recencyBoost(a) + hotness(a) * 0.25;
      return scoreB - scoreA;
    });
}

function hidePostForever(postId) {
  if (!postId) return;
  state.hiddenIds.add(postId);
  if (viewTimers.has(postId)) {
    clearTimeout(viewTimers.get(postId));
    viewTimers.delete(postId);
  }
  state.renderedIds.delete(postId);
  state.pendingPosts = state.pendingPosts.filter((p) => p.id !== postId);
  updatePendingPill();

  for (const node of document.querySelectorAll('.post-card[data-post-id]')) {
    if (node.getAttribute('data-post-id') === postId) node.remove();
  }

  const origPanel = document.getElementById('panel-original');
  const savedPanel = document.getElementById('panel-saved');
  const sleepPanel = document.getElementById('panel-sleeping');
  const countOrig = document.getElementById('count-for-you');
  const countSaved = document.getElementById('count-saved');
  const countSleep = document.getElementById('count-sleeping');
  if (origPanel && countOrig) countOrig.textContent = String(origPanel.querySelectorAll('.post-card').length);
  if (savedPanel && countSaved) countSaved.textContent = String(savedPanel.querySelectorAll('.post-card').length);
  if (sleepPanel && countSleep) countSleep.textContent = String(sleepPanel.querySelectorAll('.post-card').length);

  if (state.lastResult) {
    state.lastResult.original_posts = (state.lastResult.original_posts || []).filter((p) => p.id !== postId);
    state.lastResult.sleeping_posts = (state.lastResult.sleeping_posts || []).filter((p) => p.id !== postId);
  }

  const banner = document.getElementById('status-banner');
  if (banner) {
    const undoBtn = el('button', {
      type: 'button',
      className: 'status-undo-btn',
      textContent: t('card.undo'),
    });
    undoBtn.addEventListener('click', async () => {
      undoBtn.disabled = true;
      state.hiddenIds.delete(postId);
      try {
        await fetch(`/api/posts/${encodeURIComponent(postId)}/hide`, { method: 'DELETE' });
      } catch {
        // Non-fatal
      }
      banner.textContent = '';
      loadFeed();
    });
    banner.replaceChildren(document.createTextNode(t('card.hiddenStatus')), undoBtn);
  }

  fetch(`/api/posts/${encodeURIComponent(postId)}/hide`, { method: 'POST' }).catch(() => {
    // Non-fatal if offline
  });
}

function formatLatencyText(data, ms) {
  const liveParts = Object.entries(data.connector_status || {})
    .filter(([, info]) => info && info.status === 'ok' && info.count > 0)
    .map(([name, info]) => `${name}: +${info.count}`)
    .slice(0, 4)
    .join(' · ');
  const stamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return liveParts
    ? `${data.stats.original_kept} originals · ${stamp} · ${liveParts}`
    : `${data.stats.original_kept} originals · ${ms} ms`;
}

function updatePendingPill() {
  const pill = document.getElementById('new-posts-pill');
  if (!pill) return;
  const count = state.pendingPosts.length;
  if (!count) {
    pill.hidden = true;
    return;
  }
  pill.hidden = false;
  pill.textContent = `↑ ${count} new post${count === 1 ? '' : 's'} — Show`;
}

function flushPendingPosts(scrollToTop = true) {
  const box = document.getElementById('panel-original');
  if (!box || !state.pendingPosts.length) {
    state.pendingPosts = [];
    updatePendingPill();
    return;
  }
  if (box.querySelector('.empty-state')) box.replaceChildren();
  const toPrepend = [];
  for (const post of state.pendingPosts) {
    if (state.renderedIds.has(post.id)) continue;
    state.renderedIds.add(post.id);
    const card = buildPostCard(post, true);
    card.classList.add('post-card--fresh');
    toPrepend.push(card);
  }
  if (toPrepend.length) {
    box.prepend(...toPrepend);
    while (box.children.length > 80) {
      const removed = box.lastElementChild;
      const rid = removed?.getAttribute('data-post-id');
      if (rid) state.renderedIds.delete(rid);
      removed?.remove();
    }
    const banner = document.getElementById('status-banner');
    if (banner) {
      banner.textContent = `${toPrepend.length} new post${toPrepend.length === 1 ? '' : 's'} streamed in`;
    }
  }
  state.pendingPosts = [];
  updatePendingPill();
  if (scrollToTop) {
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
  }
}

async function loadFeed({ background = false } = {}) {
  if (background && state.activeFeedCtrl) return;
  const started = performance.now();
  const seq = ++state.feedReqSeq;
  if (!background && state.activeFeedCtrl) {
    state.activeFeedCtrl.abort();
  }
  const ctrl = new AbortController();
  state.activeFeedCtrl = ctrl;

  const p = state.prefs;
  const latencyPill = document.getElementById('feed-latency-pill');
  if (latencyPill) {
    latencyPill.hidden = !IS_LOCAL_DEV;
    if (IS_LOCAL_DEV && !background) latencyPill.textContent = 'Updating…';
  }

  try {
    const r = await fetch('/api/feed/process', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: ctrl.signal,
      body: JSON.stringify({
        query: state.searchQuery || p.query || '',
        platforms: p.platforms,
        target_language: p.targetLanguage,
        strictness: p.strictness,
        min_fact_score: p.minFactScore,
        include_demo: p.includeDemo,
        include_live: p.includeLive,
        ai_config: state.config,
      }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (seq !== state.feedReqSeq) return;
    state.lastResult = data;
    state.lastFetchAt = Date.now();
    const ms = Math.round(performance.now() - started);

    if (!background) {
      state.pendingPosts = [];
      updatePendingPill();
      renderAll(data);
    } else {
      applyBackgroundUpdate(data);
    }

    if (latencyPill && IS_LOCAL_DEV) {
      latencyPill.textContent = formatLatencyText(data, ms);
    }
  } catch (e) {
    if (e?.name === 'AbortError' || background) return;
    document.getElementById('panel-original').replaceChildren(
      el('div', { className: 'empty-state', textContent: `Could not load feed (${e.message}).` })
    );
  } finally {
    if (state.activeFeedCtrl === ctrl) state.activeFeedCtrl = null;
  }
}

function appendHeatmapSection(rail, titleText, items, sectionClass = 'trends-section') {
  if (!items?.length) return;
  const section = el('div', { className: sectionClass });
  const head = el('div', { className: 'trends-rail__head' });
  head.append(el('h2', { className: 'trends-rail__title', textContent: titleText }));
  section.append(head);

  const counts = items.map((t) => Math.max(1, Number(t.post_count || 1)));
  const maxCount = Math.max(...counts);
  const minCount = Math.min(...counts);
  const span = Math.max(1, maxCount - minCount);

  const grid = el('div', { className: 'trends-heatmap' });
  items.forEach((item, idx) => {
    const count = Math.max(1, Number(item.post_count || 1));
    const countRatio = maxCount === minCount ? 1 : (count - minCount) / span;
    let heatLevel = 1;
    if (idx === 0) heatLevel = 5;
    else if (idx <= 2 && countRatio >= 0.35) heatLevel = 4;
    else if (idx <= 5) heatLevel = 3;
    else if (idx <= 8) heatLevel = 2;
    else heatLevel = 1;
    const isActive = state.searchQuery.toLowerCase() === item.topic.toLowerCase();

    const tile = el('button', {
      type: 'button',
      className: `heat-tile heat-tile--l${heatLevel}${isActive ? ' is-active' : ''}`,
      'aria-pressed': isActive ? 'true' : 'false',
      'aria-label': t('trends.filterAria', { topic: item.topic }),
    });
    tile.append(el('span', { className: 'heat-tile__topic', textContent: item.topic }));

    tile.addEventListener('click', () => {
      const searchInput = document.getElementById('feed-search-input');
      const clearBtn = document.getElementById('feed-search-clear');
      const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
      if (isActive) {
        state.searchQuery = '';
        if (searchInput) searchInput.value = '';
        if (clearBtn) clearBtn.hidden = true;
        if (clearFilterBtn) clearFilterBtn.hidden = true;
      } else {
        state.searchQuery = item.topic;
        if (searchInput) searchInput.value = item.topic;
        if (clearBtn) clearBtn.hidden = false;
        if (clearFilterBtn) clearFilterBtn.hidden = false;
      }
      loadFeed();
    });
    grid.append(tile);
  });

  section.append(grid);
  rail.append(section);
}

function renderTrending(subjectTopics, handleTagTopics = []) {
  const rail = document.getElementById('trending-bar');
  if (!rail) return;
  rail.replaceChildren();
  const hasSubjects = Boolean(subjectTopics?.length);
  const hasHandles = Boolean(handleTagTopics?.length);
  if (!hasSubjects && !hasHandles) {
    rail.hidden = true;
    return;
  }
  rail.hidden = false;
  appendHeatmapSection(rail, t('trends.title'), subjectTopics, 'trends-section');
  appendHeatmapSection(rail, t('trends.handlesTitle'), handleTagTopics, 'trends-section trends-section--social');
}

function deriveTrendingFromPosts(posts) {
  const stop = new Set([
    'about', 'above', 'actually', 'after', 'again', 'against', 'almost', 'already', 'also', 'although',
    'always', 'among', 'another', 'anyone', 'anything', 'around', 'article', 'available', 'awesome',
    'based', 'because', 'before', 'being', 'better', 'between', 'billion', 'breaking', 'building',
    'business', 'called', 'cannot', 'certain', 'change', 'changes', 'checking', 'comment', 'comments',
    'community', 'company', 'confirm', 'confirmed', 'confirms', 'content', 'could', 'country',
    'created', 'current', 'daily', 'details', 'different', 'doing', 'during', 'early', 'enough',
    'especially', 'every', 'everyone', 'everything', 'example', 'family', 'feeling', 'finally',
    'first', 'follow', 'following', 'found', 'friends', 'future', 'general', 'getting', 'given',
    'global', 'going', 'government', 'great', 'group', 'happened', 'happening', 'having', 'health',
    'hello', 'helpful', 'helping', 'history', 'hours', 'house', 'however', 'https', 'human', 'image',
    'important', 'including', 'increase', 'independent', 'information', 'instead', 'interesting',
    'issue', 'issues', 'journal', 'keeping', 'knowing', 'large', 'later', 'latest', 'launch',
    'launched', 'levels', 'likely', 'literally', 'little', 'local', 'longer', 'looking', 'looks',
    'major', 'making', 'makes', 'market', 'maybe', 'meaning', 'means', 'media', 'member', 'members',
    'message', 'might', 'million', 'minutes', 'modern', 'moment', 'money', 'month', 'months',
    'morning', 'mostly', 'multiple', 'national', 'natural', 'nearly', 'needed', 'needs', 'network',
    'never', 'newly', 'night', 'nothing', 'number', 'numbers', 'official', 'online', 'opened',
    'opening', 'opinion', 'order', 'original', 'other', 'others', 'outside', 'overall', 'people',
    'percent', 'perhaps', 'person', 'personal', 'phone', 'photo', 'photos', 'place', 'places',
    'planned', 'plans', 'platform', 'platforms', 'please', 'point', 'points', 'popular', 'possible',
    'posted', 'posting', 'posts', 'power', 'present', 'pretty', 'previous', 'price', 'private',
    'probably', 'problem', 'problems', 'process', 'product', 'products', 'program', 'project',
    'projects', 'provide', 'provides', 'public', 'publish', 'published', 'question', 'questions',
    'quick', 'quickly', 'quite', 'rather', 'reading', 'ready', 'really', 'reason', 'reasons',
    'recent', 'recently', 'record', 'related', 'release', 'released', 'remember', 'replies', 'reply',
    'report', 'reported', 'reports', 'research', 'result', 'results', 'return', 'review', 'right',
    'running', 'saying', 'school', 'science', 'search', 'second', 'seconds', 'section', 'security',
    'seeing', 'seems', 'sense', 'series', 'serious', 'service', 'services', 'session', 'setting',
    'settings', 'several', 'share', 'shared', 'sharing', 'short', 'should', 'showing', 'shows',
    'simple', 'simply', 'since', 'single', 'situation', 'slightly', 'small', 'smart', 'social',
    'someone', 'something', 'sometimes', 'source', 'sources', 'special', 'specific', 'standard',
    'started', 'starting', 'starts', 'state', 'statement', 'states', 'status', 'still', 'stories',
    'story', 'strong', 'studies', 'study', 'stuff', 'subject', 'support', 'supports', 'system',
    'systems', 'talking', 'teams', 'technology', 'telling', 'terms', 'thank', 'thanks', 'their',
    'there', 'these', 'thing', 'things', 'think', 'thinking', 'thinks', 'third', 'those', 'though',
    'thought', 'thoughts', 'thread', 'threads', 'three', 'through', 'times', 'title', 'today',
    'together', 'tomorrow', 'topic', 'topics', 'total', 'totally', 'toward', 'towards', 'tracking',
    'trend', 'trends', 'trying', 'turned', 'turns', 'under', 'understand', 'unless', 'until',
    'update', 'updated', 'updates', 'users', 'using', 'usually', 'value', 'values', 'various',
    'version', 'versions', 'video', 'videos', 'views', 'visit', 'waiting', 'wanted', 'wants',
    'watch', 'watching', 'water', 'weekly', 'weird', 'welcome', 'where', 'whether', 'which',
    'while', 'whole', 'whose', 'within', 'without', 'women', 'wonder', 'words', 'worked',
    'working', 'works', 'world', 'would', 'writing', 'written', 'wrong', 'wrote', 'years',
    'yesterday', 'young',
  ]);
  const subjWeights = new Map();
  const subjCounts = new Map();
  const subjLabels = new Map();
  const socialWeights = new Map();
  const socialCounts = new Map();
  const socialLabels = new Map();

  const add = (raw, weight, seenInPost, isSocial = false) => {
    const clean = String(raw || '').replace(/^[("']|[.,:;!?()[\]{}"']+$/g, '').trim();
    if (clean.length < (isSocial ? 2 : 3)) return;
    const k = clean.toLowerCase();
    const cmp = k.replace(/^[@#]/, '');
    if (stop.has(cmp) || k.startsWith('http') || seenInPost.has(k)) return;
    seenInPost.add(k);
    const cMap = isSocial ? socialCounts : subjCounts;
    const wMap = isSocial ? socialWeights : subjWeights;
    const lMap = isSocial ? socialLabels : subjLabels;
    cMap.set(k, (cMap.get(k) || 0) + 1);
    wMap.set(k, (wMap.get(k) || 0) + weight);
    const prev = lMap.get(k);
    if (!prev || (clean !== k && prev === k)) lMap.set(k, clean);
  };

  for (const post of posts || []) {
    const seenSubj = new Set();
    const seenSocial = new Set();
    const commentText = (post.comments || []).map((c) => c.translated_text || c.text || '').join(' ');
    const text = `${String(post.translated_text || post.canonical_text || '')} ${commentText}`;
    const rawTags = `${String(post.original_text || text)} ${(post.comments || []).map((c) => c.text || '').join(' ')}`;

    if (post.author_handle && post.author_handle.startsWith('@') && post.author_handle.length >= 4) {
      add(post.author_handle, 1.35, seenSocial, true);
    }
    for (const c of post.comments || []) {
      if (c.author_handle && c.author_handle.startsWith('@') && c.author_handle.length >= 4) {
        add(c.author_handle, 1.35, seenSocial, true);
      }
    }
    for (const m of rawTags.match(/(?<![A-Za-z0-9._-])@[A-Za-z][A-Za-z0-9_.-]{2,38}/g) || []) add(m, 2.0, seenSocial, true);
    for (const h of rawTags.match(/(?<![A-Za-z0-9_])#[A-Za-z][A-Za-z0-9_-]{2,28}/g) || []) add(h, 1.9, seenSocial, true);

    for (const p of text.match(/\b[A-Z][A-Za-z0-9-]{2,}(?:\s+(?:[A-Z][A-Za-z0-9-]{2,}|[0-9]{2,4})){1,2}\b/g) || []) {
      if (!p.split(/\s+/).some((w) => stop.has(w.toLowerCase()))) add(p, 2.5, seenSubj, false);
    }
    for (const s of text.match(/\b(?:[A-Z]{2,}[A-Za-z0-9-]*|[A-Z][a-z]+[A-Z][A-Za-z0-9-]*|[A-Z][a-zA-Z]*[0-9]+[A-Za-z0-9-]*)\b/g) || []) {
      add(s, 2.4, seenSubj, false);
    }
    for (const u of text.match(/\b[a-z][a-z0-9-]{6,}\b/g) || []) {
      add(u[0].toUpperCase() + u.slice(1), u.includes('-') || u.length >= 10 ? 1.65 : 1.35, seenSubj, false);
    }
  }
  const toList = (cMap, wMap, lMap) =>
    Array.from(cMap.entries())
      .sort((a, b) => (wMap.get(b[0]) || 0) - (wMap.get(a[0]) || 0))
      .slice(0, 12)
      .map(([k, post_count]) => ({ topic: lMap.get(k) || k, post_count }));
  return {
    subjects: toList(subjCounts, subjWeights, subjLabels),
    handlesTags: toList(socialCounts, socialWeights, socialLabels),
  };
}

function renderHeatmapsForData(data, allPosts) {
  const derived = deriveTrendingFromPosts(allPosts);
  const subjects = data.trending_topics?.length ? data.trending_topics : derived.subjects;
  const handlesTags = data.trending_handles_tags?.length ? data.trending_handles_tags : derived.handlesTags;
  renderTrending(subjects, handlesTags);
}

function applyBackgroundUpdate(data) {
  const allPosts = data.original_posts || [];
  const savedPosts = allPosts.filter((p) => p.bookmarked || p.followed_author);
  const sleeping = data.sleeping_posts || [];
  const dups = data.suppressed_duplicates || [];
  const noise = data.filtered_noise || [];

  document.getElementById('count-for-you').textContent = String(allPosts.length);
  document.getElementById('count-saved').textContent = String(savedPosts.length);
  const sleepCountEl = document.getElementById('count-sleeping');
  if (sleepCountEl) sleepCountEl.textContent = String(sleeping.length);
  document.getElementById('count-duplicates').textContent = String(dups.length);
  document.getElementById('count-noise').textContent = String(noise.length);

  renderHeatmapsForData(data, allPosts);
  if (state.activeTab !== 'saved') {
    renderPostList(document.getElementById('panel-saved'), savedPosts, 'Bookmark posts or follow authors to build your personal stream.', false);
  }
  if (state.activeTab !== 'sleeping') {
    renderSleeping(document.getElementById('panel-sleeping'), sleeping);
  }
  renderSuppressed(document.getElementById('panel-duplicates'), dups, 'No duplicates blocked.');
  renderSuppressed(document.getElementById('panel-noise'), noise, 'No noise filtered.');

  const box = document.getElementById('panel-original');
  const visible = getVisibleSortedPosts(allPosts);
  if (!box || box.querySelector('.empty-state') || !state.renderedIds.size) {
    renderPostList(box, allPosts, 'No unseen posts right now — check the Sleeping tab or pull fresh feeds.', true);
    return;
  }

  const pendingIds = new Set(state.pendingPosts.map((p) => p.id));
  const fresh = visible.filter((p) => !state.renderedIds.has(p.id) && !pendingIds.has(p.id) && !state.viewedThisSession.has(p.id));
  if (!fresh.length) return;

  state.pendingPosts = [...fresh, ...state.pendingPosts];
  if (window.scrollY < 160 && state.activeTab === 'for-you') {
    flushPendingPosts(false);
  } else {
    updatePendingPill();
  }
}

function renderAll(data) {
  const allPosts = data.original_posts || [];
  const savedPosts = allPosts.filter((p) => p.bookmarked || p.followed_author);
  const sleeping = data.sleeping_posts || [];
  const dups = data.suppressed_duplicates || [];
  const noise = data.filtered_noise || [];

  document.getElementById('count-for-you').textContent = String(allPosts.length);
  document.getElementById('count-saved').textContent = String(savedPosts.length);
  const sleepCountEl = document.getElementById('count-sleeping');
  if (sleepCountEl) sleepCountEl.textContent = String(sleeping.length);
  document.getElementById('count-duplicates').textContent = String(dups.length);
  document.getElementById('count-noise').textContent = String(noise.length);

  renderHeatmapsForData(data, allPosts);
  renderPostList(document.getElementById('panel-original'), allPosts, 'No unseen posts right now — check the Sleeping tab or pull fresh feeds.', true);
  renderPostList(document.getElementById('panel-saved'), savedPosts, 'Bookmark posts or follow authors to build your personal stream.', false);
  renderSleeping(document.getElementById('panel-sleeping'), sleeping);
  renderSuppressed(document.getElementById('panel-duplicates'), dups, 'No duplicates blocked.');
  renderSuppressed(document.getElementById('panel-noise'), noise, 'No noise filtered.');
}

function renderSleeping(container, items) {
  if (!container) return;
  container.replaceChildren();
  const visibleItems = (items || []).filter((item) => !state.hiddenIds.has(item.id));
  if (!visibleItems.length) {
    container.append(el('div', { className: 'empty-state', textContent: 'No posts are currently sleeping. Posts you read will sleep with ln(session) backoff.' }));
    return;
  }
  for (const item of visibleItems) {
    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(item.platform),
        el('strong', { textContent: item.author }),
      ]),
      el('div', { className: 'language-block' }, [
        el('span', {
          className: 'badge badge--lang',
          textContent: `💤 ${formatDurationMinutes(item.remaining_seconds)} left · seen ${item.view_sessions} session(s)`,
        }),
      ]),
    ]);
    const body = el('p', { className: 'post-content', textContent: item.text });
    const wakeBtn = el('button', {
      type: 'button',
      className: 'action-btn',
      textContent: '☀ Wake now',
    });
    wakeBtn.addEventListener('click', async () => {
      wakeBtn.disabled = true;
      state.viewedThisSession.delete(item.id);
      saveViewedSet(state.sessionId, state.viewedThisSession);
      await fetch(`/api/posts/${encodeURIComponent(item.id)}/wake`, { method: 'POST' });
      loadFeed();
    });
    const sleepHideBtn = el('button', {
      type: 'button',
      className: 'hide-forever-btn',
      'aria-label': t('card.actionHideForever'),
      title: t('card.actionHideForever'),
    }, [svgIcon('hide'), el('span', { textContent: t('card.actionHideForever') })]);
    sleepHideBtn.addEventListener('click', () => hidePostForever(item.id));
    const footer = el('div', { className: 'post-footer' }, [
      el('span', {
        textContent: `Natural-log sleep: ${formatDurationMinutes(item.sleep_seconds)} total (${item.view_sessions} session view${item.view_sessions === 1 ? '' : 's'})`,
      }),
      el('div', { className: 'icon-actions-row' }, [wakeBtn, sleepHideBtn]),
    ]);
    container.append(el('article', { className: 'post-card suppressed-card', 'data-post-id': item.id }, [head, body, footer]));
  }
}

function renderPostList(box, posts, emptyMsg, trackViews = false) {
  box.replaceChildren();
  const visible = getVisibleSortedPosts(posts);
  if (trackViews) {
    state.renderedIds = new Set(visible.map((p) => p.id));
  }

  if (!visible.length) {
    box.append(el('div', { className: 'empty-state', textContent: emptyMsg }));
    return;
  }

  for (const post of visible) {
    box.append(buildPostCard(post, trackViews));
  }
}

function buildPostCard(post, trackViews = false) {
    let showingOriginal = false;
    const hasOriginalDiff = Boolean(
      post.is_translated ||
      (post.original_text && post.translated_text && post.original_text.trim() !== post.translated_text.trim()) ||
      (post.comments || []).some((c) => c.is_translated || (c.text && c.translated_text && c.text.trim() !== c.translated_text.trim()))
    );
    const hasLinkPreview = Boolean(
      (post.media || []).some((m) => m.type === 'link') ||
      (post.external_urls || []).some((u) => isValidExternalUrl(u))
    );
    let currentBody = renderLinks(hasOriginalDiff ? post.translated_text : post.original_text, hasLinkPreview);

    const factBadge = el('button', {
      type: 'button',
      className: `badge badge--fact-btn ${factClass(post.fact_score)}`,
      textContent: `${factIcon(post.fact_score)} ${post.fact_score}`,
      title: t('card.factTooltip'),
      'aria-label': `${t('card.factTooltip')} (${post.fact_score}/100)`,
      'aria-expanded': 'false',
    });

    const followBtn = el('button', {
      type: 'button',
      className: `action-btn${post.followed_author ? ' is-on' : ''}`,
      textContent: post.followed_author ? t('card.following') : t('card.follow'),
    });
    followBtn.addEventListener('click', async () => {
      const r = await fetch('/api/authors/follow', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ author_handle: post.author_handle || post.author }),
      });
      if (r.ok) {
        const res = await r.json();
        post.followed_author = res.following;
        followBtn.classList.toggle('is-on', res.following);
        followBtn.textContent = res.following ? t('card.following') : t('card.follow');
      }
    });

    const viewsNum = Number(post.engagement?.views || 0);
    const viewsText = formatCompactViews(viewsNum);
    const viewsEl = viewsText
      ? el('span', {
          className: 'post-views',
          'aria-label': t('card.viewsAria', { count: viewsText }),
          title: t('card.viewsAria', { count: viewsText }),
        }, [svgIcon('eye'), el('span', { textContent: viewsText })])
      : null;

    const hideForeverBtn = el('button', {
      type: 'button',
      className: 'hide-forever-btn',
      'aria-label': t('card.actionHideForever'),
      title: t('card.actionHideForever'),
    }, [svgIcon('hide')]);
    hideForeverBtn.addEventListener('click', () => hidePostForever(post.id));

    const originalUrl = isValidExternalUrl(post.url)
      ? post.url
      : (post.external_urls || []).find((u) => isValidExternalUrl(u)) || '';
    const originalLinkBadge = originalUrl
      ? el('a', {
          href: originalUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          className: 'badge badge--original-link',
          textContent: t('card.originalLink'),
          'aria-label': t('card.actionSource'),
          title: t('card.actionSource'),
        })
      : null;

    let originalHeaderBtn = null;
    if (hasOriginalDiff) {
      originalHeaderBtn = el('button', {
        type: 'button',
        className: 'badge badge--lang-toggle',
        textContent: t('card.originalTextBtn'),
        'aria-label': t('card.actionOriginal', { lang: post.detected_language || '' }),
        title: t('card.actionOriginal', { lang: post.detected_language || '' }),
        'aria-pressed': 'false',
      });
    }

    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(post.platform),
        el('strong', { textContent: post.author }),
        el('span', { className: 'author-handle', textContent: post.author_handle }),
        viewsEl,
        followBtn,
      ]),
      el('div', { className: 'language-block' }, [
        originalHeaderBtn,
        originalLinkBadge,
        factBadge,
        hideForeverBtn,
      ]),
    ]);

    // Attached thread replies/comments shown together with the parent post
    const commentsList = Array.isArray(post.comments) ? post.comments : [];
    const commentsBox = commentsList.length ? el('div', { className: 'post-comments' }) : null;
    let showAllComments = false;
    const renderComments = () => {
      if (!commentsBox) return;
      commentsBox.replaceChildren();
      const countText = commentsList.length === 1
        ? t('card.commentSingular', { count: 1 })
        : t('card.commentPlural', { count: commentsList.length });
      commentsBox.append(el('div', { className: 'post-comments__label', textContent: `💬 ${countText}` }));

      const shown = showAllComments ? commentsList : commentsList.slice(0, 2);
      for (const c of shown) {
        const cText = (!showingOriginal && c.translated_text) ? c.translated_text : c.text;
        const cHead = el('div', { className: 'post-comment__head' }, [
          el('div', { className: 'post-comment__author' }, [
            el('strong', { textContent: c.author }),
            c.author_handle ? el('span', { className: 'author-handle', textContent: c.author_handle }) : null,
          ]),
          isValidExternalUrl(c.url)
            ? el('a', {
                className: 'post-comment__link',
                href: c.url,
                target: '_blank',
                rel: 'noopener noreferrer',
                textContent: '↗',
                'aria-label': t('card.actionSource'),
                title: t('card.actionSource'),
              })
            : null,
        ]);
        commentsBox.append(el('div', { className: 'post-comment' }, [cHead, renderLinks(cText, false)]));
      }

      if (!showAllComments && commentsList.length > 2) {
        const moreCommentsBtn = el('button', {
          type: 'button',
          className: 'post-comments__more',
          textContent: t('card.showMoreComments', { count: commentsList.length - 2 }),
        });
        moreCommentsBtn.addEventListener('click', () => {
          showAllComments = true;
          renderComments();
        });
        commentsBox.append(moreCommentsBtn);
      }
    };
    renderComments();

    // Community Notes list
    const notesBox = el('div', { className: 'community-notes' });
    const renderNotes = () => {
      notesBox.replaceChildren();
      for (const note of post.community_notes || []) {
        notesBox.append(
          el('div', { className: 'community-note' }, [
            el('div', { className: 'community-note__head', textContent: t('card.communityNoteBy', { author: note.author }) }),
            el('p', { textContent: note.note_text }),
            note.source_url
              ? el('a', { href: note.source_url, target: '_blank', rel: 'noopener noreferrer', textContent: note.source_url })
              : null,
          ])
        );
      }
    };
    renderNotes();

    // Universal icon action bar (revealed on mouse down or touch long-press)
    const endorseCount = el('span', {
      className: 'icon-action-count',
      textContent: post.endorsements ? String(post.endorsements) : '',
    });
    endorseCount.hidden = !post.endorsements;
    const endorseBtn = el('button', {
      type: 'button',
      className: `icon-action-btn${post.endorsements ? ' icon-action-btn--counted is-on' : ''}`,
      'aria-label': t('card.actionEndorse'),
      title: t('card.actionEndorse'),
    }, [svgIcon('endorse'), endorseCount]);
    endorseBtn.addEventListener('click', async () => {
      const r = await fetch(`/api/posts/${encodeURIComponent(post.id)}/endorse`, { method: 'POST' });
      if (r.ok) {
        const res = await r.json();
        post.endorsements = res.endorsements;
        endorseBtn.classList.add('is-on', 'icon-action-btn--counted');
        endorseCount.hidden = false;
        endorseCount.textContent = String(res.endorsements);
      }
    });

    const bookmarkBtn = el('button', {
      type: 'button',
      className: `icon-action-btn icon-action-btn--bookmark${post.bookmarked ? ' is-on' : ''}`,
      'aria-label': post.bookmarked ? t('card.actionSaved') : t('card.actionSave'),
      title: post.bookmarked ? t('card.actionSaved') : t('card.actionSave'),
      'aria-pressed': String(Boolean(post.bookmarked)),
    }, [svgIcon('bookmark')]);
    bookmarkBtn.addEventListener('click', async () => {
      const r = await fetch(`/api/posts/${encodeURIComponent(post.id)}/bookmark`, { method: 'POST' });
      if (r.ok) {
        const res = await r.json();
        post.bookmarked = res.bookmarked;
        bookmarkBtn.classList.toggle('is-on', res.bookmarked);
        bookmarkBtn.setAttribute('aria-pressed', String(res.bookmarked));
        const lbl = res.bookmarked ? t('card.actionSaved') : t('card.actionSave');
        bookmarkBtn.setAttribute('aria-label', lbl);
        bookmarkBtn.setAttribute('title', lbl);
      }
    });

    const noteForm = el('form', { className: 'note-form', hidden: true });
    const noteInput = el('textarea', { rows: 2, required: true, placeholder: t('card.notePlaceholder') });
    const noteSource = el('input', { type: 'url', placeholder: t('card.noteSourcePlaceholder') });
    const noteSubmit = el('button', { type: 'submit', className: 'btn btn-primary btn-sm', textContent: t('card.noteSubmit') });
    noteForm.append(noteInput, noteSource, el('div', { className: 'dialog-actions' }, [noteSubmit]));
    noteForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (noteInput.value.trim().length < 8) return;
      const r = await fetch(`/api/posts/${encodeURIComponent(post.id)}/notes`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          author: 'Samvad Reader',
          note_text: noteInput.value.trim(),
          source_url: noteSource.value.trim(),
        }),
      });
      if (r.ok) {
        const res = await r.json();
        post.community_notes = [res.note, ...(post.community_notes || [])];
        renderNotes();
        noteInput.value = '';
        noteSource.value = '';
        noteForm.hidden = true;
      }
    });

    const noteToggleBtn = el('button', {
      type: 'button',
      className: 'icon-action-btn',
      'aria-label': t('card.actionNote'),
      title: t('card.actionNote'),
    }, [svgIcon('note')]);
    noteToggleBtn.addEventListener('click', () => {
      noteForm.hidden = !noteForm.hidden;
      if (!noteForm.hidden) noteInput.focus();
    });

    const moreBtn = el('button', {
      type: 'button',
      className: 'icon-action-btn',
      'aria-label': t('card.actionMore'),
      title: t('card.actionMore'),
      'data-search-by': post.author,
    }, [svgIcon('search')]);

    let originalToggleBtn = null;
    const toggleOriginalView = () => {
      showingOriginal = !showingOriginal;
      const nextBody = renderLinks(showingOriginal ? post.original_text : post.translated_text, hasLinkPreview);
      currentBody.replaceWith(nextBody);
      currentBody = nextBody;
      renderComments();
      const nextLbl = showingOriginal
        ? t('card.actionTranslated', { lang: post.target_language || '' })
        : t('card.actionOriginal', { lang: post.detected_language || '' });
      if (originalToggleBtn) {
        originalToggleBtn.classList.toggle('is-on', showingOriginal);
        originalToggleBtn.setAttribute('aria-pressed', String(showingOriginal));
        originalToggleBtn.setAttribute('aria-label', nextLbl);
        originalToggleBtn.setAttribute('title', nextLbl);
      }
      if (originalHeaderBtn) {
        originalHeaderBtn.classList.toggle('is-on', showingOriginal);
        originalHeaderBtn.setAttribute('aria-pressed', String(showingOriginal));
        originalHeaderBtn.textContent = showingOriginal ? t('card.translatedTextBtn') : t('card.originalTextBtn');
        originalHeaderBtn.setAttribute('aria-label', nextLbl);
        originalHeaderBtn.setAttribute('title', nextLbl);
      }
    };
    if (originalHeaderBtn) {
      originalHeaderBtn.addEventListener('click', toggleOriginalView);
    }
    if (hasOriginalDiff) {
      const origLabel = t('card.actionOriginal', { lang: post.detected_language || '' });
      originalToggleBtn = el('button', {
        type: 'button',
        className: 'icon-action-btn',
        'aria-label': origLabel,
        title: origLabel,
        'aria-pressed': 'false',
      }, [svgIcon('translate')]);
      originalToggleBtn.addEventListener('click', toggleOriginalView);
    }

    const sourceLink = originalUrl
      ? el('a', {
          href: originalUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          className: 'icon-action-btn',
          'aria-label': t('card.actionSource'),
          title: t('card.actionSource'),
        }, [svgIcon('external')])
      : null;

    const actionsWrap = el('div', { className: 'post-footer-wrap' }, [
      el('div', { className: 'post-footer post-footer--icons' }, [
        el('div', { className: 'icon-actions-row' }, [
          endorseBtn,
          bookmarkBtn,
          noteToggleBtn,
          moreBtn,
          originalToggleBtn,
        ]),
        sourceLink,
      ]),
    ]);

    const bd = post.fact_breakdown || {};
    const audit = el('details', { className: 'audit-details' }, [
      el('summary', { textContent: t('card.factCheckPrefix', { summary: post.fact_summary }) }),
      el('div', { className: 'audit-grid' }, [
        el('div', { className: 'breakdown-bars' }, [
          el('span', { className: 'breakdown-pill', textContent: `Source ${bd.source_credibility ?? 0}/30` }),
          el('span', { className: 'breakdown-pill', textContent: `Citations ${bd.citation_support ?? 0}/30` }),
          el('span', { className: 'breakdown-pill', textContent: `Specificity ${bd.claim_specificity ?? 0}/25` }),
          el('span', { className: 'breakdown-pill', textContent: `Corroboration +${bd.corroboration_bonus ?? 0}` }),
          el('span', { className: 'breakdown-pill', textContent: `Sensationalism -${bd.sensationalism_penalty ?? 0}` }),
          el('span', { className: 'breakdown-pill', textContent: `Translation: ${post.translation_engine}` }),
        ]),
        post.claims?.length ? el('p', { textContent: `Claims: ${post.claims.join(' | ')}` }) : null,
      ]),
    ]);
    audit.hidden = true;

    factBadge.addEventListener('click', () => {
      const willShow = audit.hidden;
      audit.hidden = !willShow;
      if (willShow) audit.open = true;
      factBadge.setAttribute('aria-expanded', String(willShow));
      factBadge.classList.toggle('is-active', willShow);
    });

    const quoteBlock = post.quoted_text
      ? el('blockquote', { className: 'post-quote' }, [renderLinks(post.quoted_text, false)])
      : null;

    const card = el('article', { className: 'post-card', 'data-post-id': post.id }, [
      head,
      currentBody,
      quoteBlock,
      media(post),
      commentsBox,
      notesBox,
      noteForm,
      actionsWrap,
      audit,
    ]);
    attachCardRevealGestures(card);
    if (trackViews) attachViewTracking(card, post.id);
    return card;
}

function renderSuppressed(container, items, emptyText) {
  container.replaceChildren();
  if (!items.length) {
    container.append(el('div', { className: 'empty-state', textContent: emptyText }));
    return;
  }
  for (const item of items) {
    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(item.platform),
        el('strong', { textContent: item.author }),
      ]),
      el('span', {
        className: 'badge badge--fact-low',
        textContent: item.category === 'duplicate' ? '⊘ Duplicate Blocked' : `⊘ Noise (${item.signal_score}/100)`,
      }),
    ]);
    const body = el('p', { className: 'post-content', textContent: item.text });
    const reason = el('p', { className: 'suppressed-reason', textContent: `Reason: ${item.reason}` });
    container.append(el('article', { className: 'post-card suppressed-card' }, [head, body, reason]));
  }
}

function setupHeaderLanguage() {
  const select = document.getElementById('header-lang-select');
  if (!select) return;
  for (const [code, name] of Object.entries(LANGS)) {
    select.append(el('option', { value: code, textContent: name }));
  }
  select.value = state.prefs.targetLanguage || 'en';
  select.addEventListener('change', async () => {
    savePrefs({ ...state.prefs, targetLanguage: select.value });
    await setLocale(select.value);
    syncProfile();
    loadFeed();
  });
}

function setupTabs() {
  const tabs = document.querySelectorAll('[data-feed-tab]');
  const panels = {
    'for-you': document.getElementById('panel-original'),
    saved: document.getElementById('panel-saved'),
    sleeping: document.getElementById('panel-sleeping'),
    duplicates: document.getElementById('panel-duplicates'),
    noise: document.getElementById('panel-noise'),
  };

  for (const tab of tabs) {
    tab.addEventListener('click', () => {
      const target = tab.getAttribute('data-feed-tab');
      state.activeTab = target;
      for (const t of tabs) {
        const active = t.getAttribute('data-feed-tab') === target;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', String(active));
      }
      for (const [k, panel] of Object.entries(panels)) {
        if (panel) panel.hidden = k !== target;
      }
    });
  }
}

function setupCompose() {
  const dialog = document.getElementById('compose-dialog');
  const form = document.getElementById('compose-form');
  const feedback = document.getElementById('compose-feedback');

  const open = () => {
    feedback.textContent = '';
    feedback.classList.remove('is-ok');
    dialog.showModal();
  };

  document.getElementById('open-compose-btn').addEventListener('click', open);
  document.getElementById('close-compose-btn').addEventListener('click', () => dialog.close());
  document.getElementById('cancel-compose-btn').addEventListener('click', () => dialog.close());

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = document.getElementById('publish-post-btn');
    btn.disabled = true;
    feedback.textContent = 'Checking originality & fact score…';
    feedback.classList.remove('is-ok');

    try {
      const resp = await fetch('/api/posts/compose', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          author: document.getElementById('compose-author').value.trim(),
          author_handle: document.getElementById('compose-handle').value.trim(),
          text: document.getElementById('compose-text').value.trim(),
          image_url: document.getElementById('compose-image').value.trim() || null,
          target_language: state.prefs.targetLanguage,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) {
        feedback.textContent = body.detail || `Error HTTP ${resp.status}`;
        return;
      }
      feedback.classList.add('is-ok');
      feedback.textContent = `Published! Fact Score: ${body.fact_score}/100 (${body.fact_tier})`;
      document.getElementById('compose-text').value = '';
      document.getElementById('compose-image').value = '';
      setTimeout(() => {
        dialog.close();
        loadFeed();
      }, 450);
    } catch (err) {
      feedback.textContent = `Publish failed: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });
}

function setupNativeLanguagePicker() {
  const select = document.getElementById('lang-select');
  if (!select) return;
  for (const o of select.options) o.textContent = LANGS[o.value] || o.textContent;
  select.hidden = true;
  const step = select.closest('[data-profile-step]');
  if (!step || step.querySelector('.native-language-picker')) return;
  const search = el('input', { type: 'search', className: 'native-language-search', placeholder: 'Search language', 'aria-label': 'Search language' });
  const list = el('div', { className: 'native-language-list', role: 'listbox' });
  const render = (q = '') => {
    const n = q.trim().toLowerCase();
    list.replaceChildren();
    for (const o of select.options) {
      const name = LANGS[o.value] || o.textContent;
      if (n && !name.toLowerCase().includes(n) && !o.value.toLowerCase().includes(n)) continue;
      const selected = o.value === select.value;
      const row = el('button', { type: 'button', className: `native-language-row${selected ? ' is-selected' : ''}`, 'aria-selected': String(selected) });
      row.append(el('span', { className: 'native-language-name', textContent: name }), el('span', { className: 'native-language-check', textContent: selected ? '✓' : '' }));
      row.addEventListener('click', () => {
        select.value = o.value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
        render(search.value);
      });
      list.append(row);
    }
  };
  search.addEventListener('input', () => render(search.value));
  const picker = el('div', { className: 'native-language-picker' }, [search, list]);
  select.insertAdjacentElement('afterend', picker);
  render();
}

function setupOAuthButtons() {
  const msgEl = document.getElementById('oauth-status-msg');
  const panel = document.getElementById('quick-auth-panel');
  const panelTitle = document.getElementById('quick-auth-title');
  const bskyBox = document.getElementById('quick-auth-bsky');
  const tokenBox = document.getElementById('quick-auth-token-wrap');
  const tokenInput = document.getElementById('quick-auth-token');
  const submitBtn = document.getElementById('quick-auth-submit');
  const cancelBtn = document.getElementById('quick-auth-cancel');
  let activeProvider = '';
  let connectorCapabilities = {};

  async function refreshConnectionIcons() {
    try {
      const [statusResp, connResp] = await Promise.all([
        fetch('/api/oauth/status'),
        fetch('/api/connectors/status'),
      ]);
      const accounts = statusResp.ok ? await statusResp.json() : {};
      connectorCapabilities = connResp.ok ? await connResp.json() : {};
      const expectedBase = connectorCapabilities.public_base_url;
      if (
        msgEl &&
        expectedBase &&
        expectedBase.startsWith('https://') &&
        window.location.protocol !== 'https:'
      ) {
        msgEl.textContent = `OAuth callbacks require HTTPS. Open ${expectedBase} instead of ${window.location.origin}.`;
      }
      let connectedTotal = 0;
      for (const btn of document.querySelectorAll('[data-oauth-connect]')) {
        const p = btn.getAttribute('data-oauth-connect');
        const info = accounts[p] || {};
        const cap = connectorCapabilities[p] || {};
        const connected = Boolean(info.connected || cap.connected);
        const configured = Boolean(cap.oauth_configured || p === 'bluesky' || p === 'mastodon');
        if (connected) connectedTotal += 1;
        btn.classList.toggle('is-connected', connected);
        btn.setAttribute('aria-pressed', String(connected));
        btn.disabled = !connected && !configured;
        if (btn.classList.contains('connect-pill-btn')) {
          btn.textContent = connected ? 'Connected' : configured ? 'Connect' : 'Soon';
        }
        const kindLabel = info.token_kind === 'long_lived_60d'
          ? '60-day token'
          : info.token_kind === 'auto_refresh_offline' || info.token_kind === 'auto_refresh_session'
          ? 'auto-refreshing'
          : info.long_lived
          ? 'long-lived'
          : 'connected';
        btn.setAttribute(
          'aria-label',
          connected
            ? `${p} connected (${kindLabel}, click to disconnect)`
            : configured
            ? `Connect ${p}`
            : `${p} not yet enabled on this server`
        );
        btn.title = connected
          ? `${p}: ${info.account || 'connected'} (${kindLabel})`
          : configured
          ? `Connect ${p}`
          : `${p} sign-in is not configured on this server yet`;
      }
      const countEl = document.getElementById('connected-apps-count');
      if (countEl) countEl.textContent = `${connectedTotal} connected`;
    } catch {
      // Ignore offline status check failure
    }
  }

  function openPopupAuth(provider) {
    const url = `/api/oauth/${provider}/connect`;
    const popup = window.open(url, 'samvad_oauth', 'width=540,height=680');
    if (!popup) {
      window.location.href = url;
    } else if (msgEl) {
      msgEl.textContent = `Complete sign-in in the ${provider} popup window…`;
    }
  }

  window.addEventListener('message', (ev) => {
    const allowedHosts = new Set([window.location.host, 'localhost:8000', '127.0.0.1:8000']);
    let evHost = '';
    try {
      evHost = new URL(ev.origin).host;
    } catch {
      return;
    }
    if (!allowedHosts.has(evHost)) return;
    if (ev.data?.type === 'samvad_oauth_done') {
      if (ev.data.ok && !state.prefs.includeLive) {
        savePrefs({ ...state.prefs, includeLive: true });
        syncProfile();
      }
      refreshConnectionIcons();
      if (msgEl) {
        msgEl.textContent = ev.data.ok
          ? `${ev.data.provider} connected!`
          : (ev.data.detail || `${ev.data.provider} sign-in did not complete.`);
      }
      loadFeed();
    }
  });

  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      if (panel) panel.hidden = true;
      activeProvider = '';
    });
  }

  if (submitBtn) {
    submitBtn.addEventListener('click', async () => {
      if (!activeProvider) return;
      submitBtn.disabled = true;
      try {
        if (activeProvider === 'bluesky') {
          const identifier = document.getElementById('bsky-handle').value.trim();
          const app_password = document.getElementById('bsky-app-pwd').value.trim();
          const r = await fetch('/api/oauth/bluesky/session', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ identifier, app_password }),
          });
          const res = await r.json();
          if (!r.ok) throw new Error(res.detail || `HTTP ${r.status}`);
          if (msgEl) msgEl.textContent = `Bluesky connected as ${res.account}!`;
        } else {
          const access_token = tokenInput.value.trim();
          const r = await fetch(`/api/oauth/${activeProvider}/token`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ access_token, account: `${activeProvider}-user` }),
          });
          const res = await r.json();
          if (!r.ok) throw new Error(res.detail || `HTTP ${r.status}`);
          if (msgEl) msgEl.textContent = `${activeProvider} connected!`;
          tokenInput.value = '';
        }
        if (panel) panel.hidden = true;
        if (!state.prefs.includeLive) {
          savePrefs({ ...state.prefs, includeLive: true });
          syncProfile();
        }
        await refreshConnectionIcons();
        loadFeed();
      } catch (err) {
        if (msgEl) msgEl.textContent = err.message;
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  for (const btn of document.querySelectorAll('[data-oauth-connect]')) {
    btn.addEventListener('click', async () => {
      const provider = btn.getAttribute('data-oauth-connect');
      if (btn.classList.contains('is-connected')) {
        await fetch(`/api/oauth/${provider}/disconnect`, { method: 'POST' });
        await refreshConnectionIcons();
        if (msgEl) msgEl.textContent = `Disconnected ${provider}.`;
        return;
      }

      if (provider === 'mastodon') {
        openPopupAuth('mastodon');
        return;
      }

      if (provider === 'bluesky') {
        activeProvider = 'bluesky';
        if (panel && panelTitle && bskyBox && tokenBox) {
          panel.hidden = false;
          bskyBox.hidden = false;
          tokenBox.hidden = true;
          panelTitle.textContent = 'Sign in to Bluesky with your handle & App Password for an auto-refreshing session:';
        }
        return;
      }

      if (btn.disabled) return;
      // Take the user directly to the app's login popup (/api/oauth/{provider}/connect)
      openPopupAuth(provider);
    });
  }

  refreshConnectionIcons();
}

function updateFactTemperatureUI(val) {
  const score = Math.max(0, Math.min(90, Number(val || 0)));
  const out = document.getElementById('min-fact-out');
  const pill = document.getElementById('fact-temp-pill');
  const lbl = document.getElementById('fact-temp-label');
  if (out) out.textContent = String(score);
  let label = 'Open';
  let color = '#3b82f6';
  if (score >= 75) {
    label = 'Verified';
    color = '#ef4444';
  } else if (score >= 55) {
    label = 'High Signal';
    color = '#f97316';
  } else if (score >= 30) {
    label = 'Balanced';
    color = '#eab308';
  } else if (score >= 10) {
    label = 'Mild';
    color = '#06b6d4';
  }
  if (lbl) lbl.textContent = label;
  if (pill) pill.style.setProperty('--temp-color', color);
}

function setupWizard() {
  const dialog = document.getElementById('profile-dialog');
  const navItems = [...dialog.querySelectorAll('[data-settings-tab]')];
  const panels = [...dialog.querySelectorAll('[data-profile-step]')];
  const heading = document.getElementById('settings-section-heading');
  const connectedCount = document.getElementById('connected-apps-count');
  setupOAuthButtons();

  const titles = [
    () => t('profile.stepAppearance'),
    () => t('profile.stepFeed'),
    () => t('profile.stepAccounts'),
  ];
  let activeIndex = 0;

  const selectTab = (i) => {
    activeIndex = Math.max(0, Math.min(panels.length - 1, i));
    panels.forEach((p, idx) => (p.hidden = idx !== activeIndex));
    navItems.forEach((btn, idx) => {
      const on = idx === activeIndex;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-selected', String(on));
    });
    if (heading) heading.textContent = titles[activeIndex]?.() || 'Settings';
    if (connectedCount) connectedCount.hidden = activeIndex !== 2;
  };

  navItems.forEach((btn, idx) => {
    btn.addEventListener('click', () => selectTab(idx));
  });

  for (const radio of dialog.querySelectorAll('input[name="theme"]')) {
    radio.addEventListener('change', () => {
      applyTheme(radio.value);
    });
  }
  for (const radio of dialog.querySelectorAll('input[name="strictness"]')) {
    radio.addEventListener('change', () => {
      const strictInput = document.getElementById('strictness-select');
      if (strictInput) strictInput.value = radio.value;
      const range = document.getElementById('min-fact-range');
      if (range) {
        const presetMap = { relaxed: 0, balanced: 45, strict: 75 };
        if (radio.value in presetMap) {
          range.value = String(presetMap[radio.value]);
          updateFactTemperatureUI(range.value);
        }
      }
    });
  }
  dialog._setWizardStep = (i) => selectTab(i);
  selectTab(0);
}

function syncProfile() {
  const p = state.prefs;
  applyTheme(p.theme || 'system');
  const headerLang = document.getElementById('header-lang-select');
  if (headerLang) headerLang.value = p.targetLanguage || detectBrowserLanguage();
  const strictInput = document.getElementById('strictness-select');
  if (strictInput) strictInput.value = p.strictness || 'balanced';
  document.getElementById('min-fact-range').value = p.minFactScore || 0;
  updateFactTemperatureUI(p.minFactScore || 0);
  document.getElementById('include-demo-chk').checked = p.includeDemo;
  document.getElementById('include-live-chk').checked = p.includeLive;
  const selected = new Set(p.platforms);
  document.querySelectorAll('#platform-toggles input').forEach((x) => (x.checked = selected.has(x.value)));
  for (const r of document.querySelectorAll('input[name="strictness"]')) r.checked = r.value === (p.strictness || 'balanced');
  for (const r of document.querySelectorAll('input[name="theme"]')) r.checked = r.value === (p.theme || 'system');

  const img = document.getElementById('profile-avatar-img');
  const fallback = img?.parentElement?.querySelector('.profile-avatar__fallback');
  const preview = document.getElementById('profile-preview-img');
  const pf = document.getElementById('profile-preview-fallback');
  const removeAvatarBtn = document.getElementById('remove-profile-picture-btn');
  if (removeAvatarBtn) removeAvatarBtn.hidden = !p.profileImage;
  for (const [elImg, elFallback] of [
    [img, fallback],
    [preview, pf],
  ]) {
    if (elImg && elFallback) {
      if (p.profileImage) {
        elImg.src = p.profileImage;
        elImg.hidden = false;
        elFallback.hidden = true;
      } else {
        elImg.hidden = true;
        elFallback.hidden = false;
      }
    }
  }
}

function setupFeedSearch() {
  const input = document.getElementById('feed-search-input');
  const clearBtn = document.getElementById('feed-search-clear');
  if (!input) return;
  const doSearch = () => {
    state.searchQuery = input.value.trim();
    clearBtn.hidden = !state.searchQuery;
    const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
    if (clearFilterBtn) clearFilterBtn.hidden = !state.searchQuery;
    loadFeed();
  };
  input.addEventListener('input', doSearch);
  clearBtn.addEventListener('click', () => {
    input.value = '';
    state.searchQuery = '';
    clearBtn.hidden = true;
    const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
    if (clearFilterBtn) clearFilterBtn.hidden = true;
    loadFeed();
  });
  document.body.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-search-by]');
    if (!btn) return;
    const author = btn.getAttribute('data-search-by');
    if (!author) return;
    input.value = author;
    state.searchQuery = author;
    clearBtn.hidden = false;
    const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
    if (clearFilterBtn) clearFilterBtn.hidden = false;
    loadFeed();
  });
}

function stepFocusedPost(delta) {
  const activePanel =
    document.querySelector('.feed-list:not([hidden])') || document.getElementById('panel-original');
  const cards = Array.from(activePanel?.querySelectorAll('.post-card') || []);
  if (!cards.length) return;
  if (state.focusedIndex < 0) {
    state.focusedIndex = delta > 0 ? 0 : cards.length - 1;
  } else {
    state.focusedIndex = Math.max(0, Math.min(cards.length - 1, state.focusedIndex + delta));
  }
  document.querySelectorAll('.post-card.is-focused').forEach((c) => c.classList.remove('is-focused'));
  const target = cards[state.focusedIndex];
  target?.classList.add('is-focused');
  target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function setupSubtleFeedNav() {
  const refreshBtn = document.getElementById('feed-refresh-btn');
  const liveToggleBtn = document.getElementById('feed-live-toggle');
  const newPostsPill = document.getElementById('new-posts-pill');
  const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
  const dockPrev = document.getElementById('dock-prev-btn');
  const dockNext = document.getElementById('dock-next-btn');
  const dockTop = document.getElementById('dock-top-btn');
  const feedFsBtn = document.getElementById('feed-fullscreen-btn');
  const dockFsBtn = document.getElementById('dock-fullscreen-btn');

  const syncFocusModeUI = (active) => {
    const on = Boolean(active);
    if (on) {
      document.documentElement.dataset.focusMode = 'true';
    } else {
      delete document.documentElement.dataset.focusMode;
    }
    const label = on ? t('nav.fullscreenExitAria') : t('nav.fullscreenEnterAria');
    for (const btn of [feedFsBtn, dockFsBtn]) {
      if (!btn) continue;
      btn.setAttribute('aria-pressed', String(on));
      btn.setAttribute('aria-label', label);
      btn.setAttribute('title', label);
      btn.classList.toggle('is-active', on);
    }
  };

  let requestedNativeFullscreen = false;

  const setFocusMode = async (nextActive) => {
    const on = Boolean(nextActive);
    syncFocusModeUI(on);
    try {
      if (on) {
        if (document.documentElement.requestFullscreen && !document.fullscreenElement) {
          requestedNativeFullscreen = true;
          await document.documentElement.requestFullscreen();
        }
      } else if (document.fullscreenElement && document.exitFullscreen) {
        requestedNativeFullscreen = false;
        await document.exitFullscreen();
      }
    } catch {
      // Browser/device blocked native Fullscreen API (e.g. iOS Safari); viewport zoom mode remains active
      requestedNativeFullscreen = false;
    }
  };

  const toggleFocusMode = () => {
    const isCurrentlyOn = document.documentElement.dataset.focusMode === 'true';
    setFocusMode(!isCurrentlyOn);
  };

  window._toggleFocusMode = toggleFocusMode;
  window._exitFocusMode = () => setFocusMode(false);

  feedFsBtn?.addEventListener('click', toggleFocusMode);
  dockFsBtn?.addEventListener('click', toggleFocusMode);

  document.addEventListener('fullscreenchange', () => {
    if (!document.fullscreenElement && requestedNativeFullscreen) {
      requestedNativeFullscreen = false;
      syncFocusModeUI(false);
    }
  });

  refreshBtn?.addEventListener('click', () => loadFeed());
  newPostsPill?.addEventListener('click', () => flushPendingPosts(true));
  liveToggleBtn?.addEventListener('click', () => {
    state.liveStream = !state.liveStream;
    liveToggleBtn.classList.toggle('is-live', state.liveStream);
    liveToggleBtn.setAttribute('aria-pressed', String(state.liveStream));
    const labelSpan = liveToggleBtn.querySelector('span:last-child');
    if (labelSpan) labelSpan.textContent = state.liveStream ? 'Live' : 'Paused';
    if (state.liveStream) loadFeed({ background: true });
  });
  clearFilterBtn?.addEventListener('click', () => {
    const input = document.getElementById('feed-search-input');
    const clearBtn = document.getElementById('feed-search-clear');
    state.searchQuery = '';
    if (input) input.value = '';
    if (clearBtn) clearBtn.hidden = true;
    clearFilterBtn.hidden = true;
    loadFeed();
  });

  dockPrev?.addEventListener('click', () => stepFocusedPost(-1));
  dockNext?.addEventListener('click', () => stepFocusedPost(1));
  dockTop?.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));

  window.addEventListener(
    'scroll',
    () => {
      if (dockTop) dockTop.hidden = window.scrollY < 240;
    },
    { passive: true }
  );
}

function setupKeyboardShortcuts() {
  document.addEventListener('keydown', (e) => {
    const tag = (e.target?.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || document.querySelector('dialog[open]')) return;
    if (e.key === '/') {
      e.preventDefault();
      if (document.documentElement.dataset.focusMode === 'true') {
        window._exitFocusMode?.();
      }
      document.getElementById('feed-search-input')?.focus();
    } else if (e.key === 'n') {
      e.preventDefault();
      document.getElementById('open-compose-btn')?.click();
    } else if (e.key === 'j' || e.key === 'k') {
      stepFocusedPost(e.key === 'j' ? 1 : -1);
    } else if (e.key === 'f' && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      window._toggleFocusMode?.();
    } else if (e.key === 'Escape' && !activeActionsCard && document.documentElement.dataset.focusMode === 'true') {
      e.preventDefault();
      window._exitFocusMode?.();
    }
  });
}

document.addEventListener('DOMContentLoaded', async () => {
  await initLocale(state.prefs.targetLanguage);
  setupHeaderLanguage();
  setupTabs();
  setupCompose();
  setupWizard();
  syncProfile();
  setupFeedSearch();
  setupSubtleFeedNav();
  setupKeyboardShortcuts();

  document.addEventListener('pointerdown', (e) => {
    if (activeActionsCard && !activeActionsCard.contains(e.target)) {
      setCardActionsOpen(activeActionsCard, false);
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && activeActionsCard) {
      setCardActionsOpen(activeActionsCard, false);
    }
  });

  const dialog = document.getElementById('profile-dialog');
  document.getElementById('open-profile-btn').addEventListener('click', () => {
    syncProfile();
    dialog._setWizardStep?.(0);
    dialog.showModal();
  });
  document.getElementById('close-profile-btn').addEventListener('click', () => {
    applyTheme(state.prefs.theme || 'system');
    dialog.close();
  });
  dialog.addEventListener('cancel', () => applyTheme(state.prefs.theme || 'system'));
  document.getElementById('min-fact-range').addEventListener('input', (e) => {
    updateFactTemperatureUI(e.target.value);
  });

  document.getElementById('change-avatar-btn')?.addEventListener('click', () => {
    document.getElementById('profile-picture-input')?.click();
  });
  document.getElementById('profile-picture-input').addEventListener('change', (e) => {
    const f = e.target.files?.[0];
    if (!f || f.size > 2 * 1024 * 1024) return;
    const r = new FileReader();
    r.onload = () => {
      state.prefs.profileImage = String(r.result);
      syncProfile();
    };
    r.readAsDataURL(f);
  });
  document.getElementById('remove-profile-picture-btn').addEventListener('click', () => {
    state.prefs.profileImage = '';
    syncProfile();
  });
  document.getElementById('reset-profile-btn').addEventListener('click', () => {
    savePrefs({ ...DEFAULT_PREFS, targetLanguage: detectBrowserLanguage(), theme: 'system' });
    saveConfig({});
    syncProfile();
    dialog._setWizardStep?.(0);
  });
  document.getElementById('profile-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const chosenTheme = dialog.querySelector('input[name="theme"]:checked')?.value || 'system';
    savePrefs({
      ...state.prefs,
      theme: chosenTheme,
      strictness: document.getElementById('strictness-select').value,
      minFactScore: Number(document.getElementById('min-fact-range').value),
      includeDemo: document.getElementById('include-demo-chk').checked,
      includeLive: document.getElementById('include-live-chk').checked,
      platforms: [...document.querySelectorAll('#platform-toggles input:checked')].map((x) => x.value),
      profileImage: state.prefs.profileImage || '',
    });
    syncProfile();
    dialog.close();
    loadFeed();
  });

  loadFeed();
  setInterval(() => {
    if (state.liveStream && !document.hidden) {
      loadFeed({ background: true });
    }
  }, LIVE_POLL_MS);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.liveStream && Date.now() - state.lastFetchAt > 8000) {
      loadFeed({ background: true });
    }
  });
});
