const STORAGE_CONFIG = 'samvad_ai_config';
const STORAGE_PREFS = 'samvad_profile_prefs';
const STORAGE_SESSION_ID = 'samvad_session_id';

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
  const nav = (navigator.language || 'en').trim();
  if (LANGS[nav]) return nav;
  const short = nav.split('-')[0];
  return LANGS[short] ? short : 'en';
}

const DEFAULT_PREFS = {
  query: '',
  targetLanguage: detectBrowserLanguage(),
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

const state = {
  prefs: loadPrefs(),
  config: loadConfig(),
  lastResult: null,
  activeTab: 'for-you',
  searchQuery: '',
  focusedIndex: -1,
  sessionId: getSessionId(),
  viewedThisSession: new Set(),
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
          if (entry.isIntersecting && entry.intersectionRatio >= 0.55) {
            if (state.viewedThisSession.has(id) || viewTimers.has(id)) continue;
            const t = setTimeout(async () => {
              viewTimers.delete(id);
              state.viewedThisSession.add(id);
              try {
                const resp = await fetch(`/api/posts/${encodeURIComponent(id)}/view`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ session_id: state.sessionId }),
                });
                if (resp.ok) {
                  const res = await resp.json();
                  const badge = entry.target.querySelector('.view-sleep-badge');
                  if (badge) {
                    badge.hidden = false;
                    badge.textContent = `💤 Viewed (×${res.view_sessions}) · sleeps ${formatDurationMinutes(res.sleep_seconds)}`;
                  }
                }
              } catch {
                // Non-fatal if backend offline
              }
            }, 900);
            viewTimers.set(id, t);
          } else if (viewTimers.has(id)) {
            clearTimeout(viewTimers.get(id));
            viewTimers.delete(id);
          }
        }
      },
      { threshold: [0.55] }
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

function renderLinks(text) {
  const normalized = String(text || '')
    .replace(/https?:\/\/[ \t]+/gi, (m) => m.replace(/\s+/g, ''))
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  const root = document.createElement('div');
  root.className = 'post-content post-content--rich';
  const pattern = /(https?:\/\/[^\s<>]+|#[\p{L}\p{N}_-]+|@[\p{L}\p{N}_.-]+)/giu;
  let last = 0;

  for (const match of normalized.matchAll(pattern)) {
    if (match.index > last) root.append(document.createTextNode(normalized.slice(last, match.index)));
    const value = match[0];
    if (/^https?:\/\//i.test(value)) {
      const clean = value.replace(/[),.;!?]+$/, '');
      try {
        const parsed = new URL(clean);
        root.append(
          el('a', {
            href: parsed.href,
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'post-inline-link',
            textContent: parsed.hostname + parsed.pathname,
          })
        );
      } catch {
        root.append(document.createTextNode(clean));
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

function media(post) {
  if (!post.media?.length) return null;
  const grid = el('div', { className: 'post-media' });
  for (const item of post.media.slice(0, 4)) {
    if (!item.url) continue;
    if (item.type === 'video') {
      const v = el('video', { className: 'post-media__video', controls: true, preload: 'metadata' });
      v.src = item.url;
      grid.append(v);
    } else if (item.type === 'audio') {
      const a = el('audio', { className: 'post-media__audio', controls: true });
      a.src = item.url;
      grid.append(a);
    } else if (item.type === 'image') {
      const a = el('a', { className: 'post-media__link', href: item.url, target: '_blank', rel: 'noopener noreferrer' });
      a.append(el('img', { className: 'post-media__image', src: item.url, alt: item.alt || 'Post image', loading: 'lazy' }));
      grid.append(a);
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
    .filter((p) => !q || `${p.original_text} ${p.translated_text} ${p.author} ${p.canonical_text}`.toLowerCase().includes(q))
    .sort((a, b) => {
      if (a.platform === 'manual' && b.platform !== 'manual') return -1;
      if (b.platform === 'manual' && a.platform !== 'manual') return 1;
      const scoreB = b.fact_score * 0.65 + recencyBoost(b) + hotness(b) * 0.25;
      const scoreA = a.fact_score * 0.65 + recencyBoost(a) + hotness(a) * 0.25;
      return scoreB - scoreA;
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
  if (!background && latencyPill) latencyPill.textContent = 'Updating…';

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

    if (latencyPill) {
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

function renderTrending(topics) {
  const bar = document.getElementById('trending-bar');
  if (!bar) return;
  bar.replaceChildren();
  if (!topics?.length) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  bar.append(el('span', { className: 'trending-label', textContent: 'Trending (Bot-Free):' }));
  for (const item of topics) {
    const isActive = state.searchQuery.toLowerCase() === item.topic.toLowerCase();
    const chip = el('button', {
      type: 'button',
      className: `trending-chip${isActive ? ' is-active' : ''}`,
      textContent: `${item.topic} · ${item.avg_fact_score}% fact`,
    });
    chip.addEventListener('click', () => {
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
    bar.append(chip);
  }
}

function deriveTrendingFromPosts(posts) {
  const stop = new Set([
    'about', 'after', 'again', 'against', 'available', 'because', 'before', 'being',
    'between', 'confirms', 'could', 'during', 'first', 'found', 'from', 'https',
    'independent', 'million', 'newly', 'official', 'published', 'report', 'research',
    'share', 'showing', 'their', 'there', 'these', 'through', 'using', 'where',
    'which', 'while', 'without', 'would',
  ]);
  const counts = new Map();
  const scores = new Map();
  for (const post of posts || []) {
    const words = new Set((String(post.translated_text || post.canonical_text || '').match(/\b[A-Za-z][A-Za-z0-9-]{4,}\b/g) || []));
    for (const w of words) {
      const lw = w.toLowerCase();
      if (stop.has(lw) || lw.startsWith('http')) continue;
      const key = w === lw ? w[0].toUpperCase() + w.slice(1) : w;
      counts.set(key, (counts.get(key) || 0) + 1);
      if (!scores.has(key)) scores.set(key, []);
      scores.get(key).push(Number(post.fact_score || 50));
    }
  }
  return Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6)
    .map(([topic, post_count]) => {
      const arr = scores.get(topic) || [50];
      const avg_fact_score = Math.round(arr.reduce((s, v) => s + v, 0) / arr.length);
      return { topic, post_count, avg_fact_score };
    });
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

  const topics = data.trending_topics?.length ? data.trending_topics : deriveTrendingFromPosts(allPosts);
  renderTrending(topics);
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
  const fresh = visible.filter((p) => !state.renderedIds.has(p.id) && !pendingIds.has(p.id));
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

  const topics = data.trending_topics?.length ? data.trending_topics : deriveTrendingFromPosts(allPosts);
  renderTrending(topics);
  renderPostList(document.getElementById('panel-original'), allPosts, 'No unseen posts right now — check the Sleeping tab or pull fresh feeds.', true);
  renderPostList(document.getElementById('panel-saved'), savedPosts, 'Bookmark posts or follow authors to build your personal stream.', false);
  renderSleeping(document.getElementById('panel-sleeping'), sleeping);
  renderSuppressed(document.getElementById('panel-duplicates'), dups, 'No duplicates blocked.');
  renderSuppressed(document.getElementById('panel-noise'), noise, 'No noise filtered.');
}

function renderSleeping(container, items) {
  if (!container) return;
  container.replaceChildren();
  if (!items.length) {
    container.append(el('div', { className: 'empty-state', textContent: 'No posts are currently sleeping. Posts you read will sleep with ln(session) backoff.' }));
    return;
  }
  for (const item of items) {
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
      await fetch(`/api/posts/${encodeURIComponent(item.id)}/wake`, { method: 'POST' });
      loadFeed();
    });
    const footer = el('div', { className: 'post-footer' }, [
      el('span', {
        textContent: `Natural-log sleep: ${formatDurationMinutes(item.sleep_seconds)} total (${item.view_sessions} session view${item.view_sessions === 1 ? '' : 's'})`,
      }),
      wakeBtn,
    ]);
    container.append(el('article', { className: 'post-card suppressed-card' }, [head, body, footer]));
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
    const isSameLang = post.detected_language === post.target_language || !post.is_translated;
    let currentBody = renderLinks(isSameLang ? post.original_text : post.translated_text);

    const langBadge = el('button', {
      type: 'button',
      className: 'badge badge--lang',
      textContent: post.is_translated ? `🌐 ${post.detected_language} → ${post.target_language}` : `🌐 ${post.detected_language}`,
      'aria-label': 'Toggle original text or change language',
    });

    langBadge.addEventListener('click', () => {
      if (!post.is_translated) return;
      showingOriginal = !showingOriginal;
      const nextBody = renderLinks(showingOriginal ? post.original_text : post.translated_text);
      currentBody.replaceWith(nextBody);
      currentBody = nextBody;
      langBadge.textContent = showingOriginal
        ? `🌐 Original (${post.detected_language})`
        : `🌐 ${post.detected_language} → ${post.target_language}`;
    });

    const factBadge = el('span', {
      className: `badge ${factClass(post.fact_score)}`,
      textContent: `${factIcon(post.fact_score)} Fact ${post.fact_score}`,
      title: post.fact_summary,
    });

    const followBtn = el('button', {
      type: 'button',
      className: `action-btn${post.followed_author ? ' is-on' : ''}`,
      textContent: post.followed_author ? 'Following' : '+ Follow',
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
        followBtn.textContent = res.following ? 'Following' : '+ Follow';
      }
    });

    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(post.platform),
        el('strong', { textContent: post.author }),
        el('span', { className: 'author-handle', textContent: post.author_handle }),
        followBtn,
      ]),
      el('div', { className: 'language-block' }, [
        post.duplicate_count > 0
          ? el('span', { className: 'badge badge--original', textContent: `★ Original · ${post.duplicate_count} dup blocked` })
          : el('span', { className: 'badge badge--original', textContent: '★ Original' }),
        factBadge,
        langBadge,
        el('span', {
          className: 'badge view-sleep-badge',
          hidden: !(post.view_sessions > 0),
          textContent: post.view_sessions > 0 ? `👁 Seen ×${post.view_sessions}` : '',
        }),
      ]),
    ]);

    // Community Notes list
    const notesBox = el('div', { className: 'community-notes' });
    const renderNotes = () => {
      notesBox.replaceChildren();
      for (const note of post.community_notes || []) {
        notesBox.append(
          el('div', { className: 'community-note' }, [
            el('div', { className: 'community-note__head', textContent: `Community Note · ${note.author}` }),
            el('p', { textContent: note.note_text }),
            note.source_url
              ? el('a', { href: note.source_url, target: '_blank', rel: 'noopener noreferrer', textContent: note.source_url })
              : null,
          ])
        );
      }
    };
    renderNotes();

    // Action bar (Endorse, Community Note, Bookmark, Source, Author Search)
    const endorseBtn = el('button', {
      type: 'button',
      className: `action-btn${post.endorsements > 0 ? ' is-on' : ''}`,
      textContent: `▲ Endorse${post.endorsements ? ` (${post.endorsements})` : ''}`,
    });
    endorseBtn.addEventListener('click', async () => {
      const r = await fetch(`/api/posts/${encodeURIComponent(post.id)}/endorse`, { method: 'POST' });
      if (r.ok) {
        const res = await r.json();
        post.endorsements = res.endorsements;
        endorseBtn.classList.add('is-on');
        endorseBtn.textContent = `▲ Endorse (${res.endorsements})`;
      }
    });

    const bookmarkBtn = el('button', {
      type: 'button',
      className: `action-btn${post.bookmarked ? ' is-on' : ''}`,
      textContent: post.bookmarked ? '★ Saved' : '☆ Save',
    });
    bookmarkBtn.addEventListener('click', async () => {
      const r = await fetch(`/api/posts/${encodeURIComponent(post.id)}/bookmark`, { method: 'POST' });
      if (r.ok) {
        const res = await r.json();
        post.bookmarked = res.bookmarked;
        bookmarkBtn.classList.toggle('is-on', res.bookmarked);
        bookmarkBtn.textContent = res.bookmarked ? '★ Saved' : '☆ Save';
      }
    });

    const noteForm = el('form', { className: 'note-form', hidden: true });
    const noteInput = el('textarea', { rows: 2, required: true, placeholder: 'Add verified context or fact-check note...' });
    const noteSource = el('input', { type: 'url', placeholder: 'Source URL (optional)' });
    const noteSubmit = el('button', { type: 'submit', className: 'btn btn-primary btn-sm', textContent: 'Submit Note' });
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
      className: 'action-btn',
      textContent: '⚑ Add Note',
    });
    noteToggleBtn.addEventListener('click', () => {
      noteForm.hidden = !noteForm.hidden;
      if (!noteForm.hidden) noteInput.focus();
    });

    const actionsRow = el('div', { className: 'post-footer' }, [
      el('div', { className: 'post-actions' }, [
        endorseBtn,
        bookmarkBtn,
        noteToggleBtn,
        el('button', {
          type: 'button',
          className: 'action-btn',
          textContent: '🔍 More',
          'data-search-by': post.author,
        }),
      ]),
      post.url
        ? el('a', { href: post.url, target: '_blank', rel: 'noopener noreferrer', textContent: 'Source ↗' })
        : null,
    ]);

    const bd = post.fact_breakdown || {};
    const audit = el('details', { className: 'audit-details' }, [
      el('summary', { textContent: `Fact Check: ${post.fact_summary}` }),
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

    const card = el('article', { className: 'post-card', 'data-post-id': post.id }, [
      head,
      currentBody,
      media(post),
      notesBox,
      noteForm,
      actionsRow,
      audit,
    ]);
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
  select.addEventListener('change', () => {
    savePrefs({ ...state.prefs, targetLanguage: select.value });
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
      for (const btn of document.querySelectorAll('[data-oauth-connect]')) {
        const p = btn.getAttribute('data-oauth-connect');
        const info = accounts[p] || {};
        const connected = Boolean(info.connected || connectorCapabilities[p]?.connected);
        btn.classList.toggle('is-connected', connected);
        btn.setAttribute('aria-pressed', String(connected));
        const kindLabel = info.token_kind === 'long_lived_60d'
          ? '60-day token'
          : info.token_kind === 'auto_refresh_offline' || info.token_kind === 'auto_refresh_session'
          ? 'auto-refreshing'
          : info.long_lived
          ? 'long-lived'
          : 'connected';
        btn.setAttribute(
          'aria-label',
          connected ? `${p} connected (${kindLabel}, click to disconnect)` : `Login to ${p}`
        );
        btn.title = connected ? `${p}: ${info.account || 'connected'} (${kindLabel})` : `Login to ${p}`;
      }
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
          : `${ev.data.provider} sign-in did not complete.`;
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

      // Take the user directly to the app's login popup (/api/oauth/{provider}/connect)
      openPopupAuth(provider);
    });
  }

  refreshConnectionIcons();
}

function setupWizard() {
  const dialog = document.getElementById('profile-dialog');
  const progress = document.getElementById('profile-progress');
  const save = document.getElementById('save-profile-btn');
  const prevBtn = document.getElementById('wizard-prev-btn');
  const skipBtn = document.getElementById('wizard-skip-btn');
  const nextBtn = document.getElementById('wizard-next-btn');
  setupNativeLanguagePicker();
  setupOAuthButtons();
  // Step '1' (Language) is the only primary preference; all other steps are optional & skippable
  const order = ['1', '0', '2', '4', '3', '5', '6', '7'];
  const optionalSet = new Set(['0', '2', '4', '3', '5', '6']);
  const steps = order.map((id) => dialog.querySelector(`[data-profile-step="${id}"]`)).filter(Boolean);
  let index = 0;
  let timer = null;
  const advance = (delay = 300) => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (index < steps.length - 1) {
        index++;
        render();
      }
    }, delay);
  };
  const review = () => {
    const lang = document.getElementById('lang-select');
    const query = document.getElementById('query-input');
    const strict = document.getElementById('strictness-select').value;
    const platforms = [...document.querySelectorAll('#platform-toggles input:checked')].map((x) => x.value);
    const cards = [
      ['Language', LANGS[lang.value], 0],
      ['Profile photo', state.prefs.profileImage ? 'Photo added' : 'Initials', 1],
      ['Topic', query.value.trim() || 'Balanced mix', 2],
      ['Sources', platforms.join(', ') || 'No platforms', 3],
      ['Quality', strict, 4],
      ['Accounts', 'Optional', 5],
      ['AI keys', 'Optional', 6],
    ];
    const box = document.getElementById('profile-review');
    box.replaceChildren(
      ...cards.map(([label, value, edit]) => {
        const card = el('button', { type: 'button', className: 'review-card' });
        card.append(
          el('span', { className: 'review-card__label', textContent: label }),
          el('strong', { textContent: value }),
          el('span', { className: 'review-card__edit', textContent: 'Edit' })
        );
        card.addEventListener('click', () => {
          index = edit;
          render();
        });
        return card;
      })
    );
  };
  const render = () => {
    steps.forEach((s, i) => (s.hidden = i !== index));
    const currentStepId = order[index];
    const isLast = index === steps.length - 1;
    const isOptional = optionalSet.has(currentStepId);

    if (prevBtn) prevBtn.hidden = index === 0;
    if (skipBtn) skipBtn.hidden = !isOptional;
    if (nextBtn) nextBtn.hidden = isLast || isOptional;
    if (save) {
      save.hidden = false; // Always allow frictionless Done/Apply from any step
      save.textContent = isLast ? 'Apply Profile' : 'Done';
    }

    progress.replaceChildren(
      ...steps.map((_, i) => {
        const b = el('button', {
          type: 'button',
          className: `progress-node${i === index ? ' is-active' : ''}${i < index ? ' is-complete' : ''}`,
          textContent: i < index ? '✓' : i === steps.length - 1 ? '◎' : String(i + 1),
          'aria-label': `Step ${i + 1}`,
        });
        b.addEventListener('click', () => {
          index = i;
          render();
        });
        return b;
      })
    );
    if (isLast) review();
  };

  prevBtn?.addEventListener('click', () => {
    clearTimeout(timer);
    if (index > 0) {
      index--;
      render();
    }
  });
  const stepForward = () => {
    clearTimeout(timer);
    if (index < steps.length - 1) {
      index++;
      render();
    }
  };
  skipBtn?.addEventListener('click', stepForward);
  nextBtn?.addEventListener('click', stepForward);

  document.getElementById('lang-select').addEventListener('change', () => advance(180));
  document.getElementById('profile-picture-input').addEventListener('change', () => advance(260));
  const query = document.getElementById('query-input');
  query.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      advance(120);
    }
  });
  for (const radio of dialog.querySelectorAll('input[name="strictness"]')) {
    radio.addEventListener('change', () => {
      document.getElementById('strictness-select').value = radio.value;
      advance(240);
    });
  }
  dialog._setWizardStep = (i) => {
    index = i;
    render();
  };
  render();
}

function syncProfile() {
  const p = state.prefs;
  document.getElementById('lang-select').value = p.targetLanguage || 'en';
  const headerLang = document.getElementById('header-lang-select');
  if (headerLang) headerLang.value = p.targetLanguage || 'en';
  document.getElementById('query-input').value = p.query || '';
  document.getElementById('strictness-select').value = p.strictness || 'balanced';
  document.getElementById('min-fact-range').value = p.minFactScore || 0;
  document.getElementById('min-fact-out').textContent = p.minFactScore || 0;
  document.getElementById('include-demo-chk').checked = p.includeDemo;
  document.getElementById('include-live-chk').checked = p.includeLive;
  const selected = new Set(p.platforms);
  document.querySelectorAll('#platform-toggles input').forEach((x) => (x.checked = selected.has(x.value)));
  for (const r of document.querySelectorAll('input[name="strictness"]')) r.checked = r.value === p.strictness;

  document.getElementById('key-gemini').value = state.config.gemini_api_key || '';
  document.getElementById('key-openai').value = state.config.openai_api_key || '';
  document.getElementById('key-gtranslate').value = state.config.google_translate_api_key || '';
  document.getElementById('key-meta').value = state.config.meta_access_token || '';

  const img = document.getElementById('profile-avatar-img');
  const fallback = img?.parentElement?.querySelector('.profile-avatar__fallback');
  const preview = document.getElementById('profile-preview-img');
  const pf = document.getElementById('profile-preview-fallback');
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
      document.getElementById('feed-search-input')?.focus();
    } else if (e.key === 'n') {
      e.preventDefault();
      document.getElementById('open-compose-btn')?.click();
    } else if (e.key === 'j' || e.key === 'k') {
      stepFocusedPost(e.key === 'j' ? 1 : -1);
    }
  });
}

document.addEventListener('DOMContentLoaded', () => {
  setupHeaderLanguage();
  setupTabs();
  setupCompose();
  setupWizard();
  syncProfile();
  setupFeedSearch();
  setupSubtleFeedNav();
  setupKeyboardShortcuts();

  const dialog = document.getElementById('profile-dialog');
  document.getElementById('open-profile-btn').addEventListener('click', () => {
    syncProfile();
    dialog._setWizardStep?.(0);
    dialog.showModal();
  });
  document.getElementById('close-profile-btn').addEventListener('click', () => dialog.close());
  document.getElementById('min-fact-range').addEventListener('input', (e) => {
    document.getElementById('min-fact-out').textContent = e.target.value;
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
    savePrefs({ ...DEFAULT_PREFS });
    saveConfig({});
    syncProfile();
    dialog._setWizardStep?.(0);
  });
  document.getElementById('profile-form').addEventListener('submit', (e) => {
    e.preventDefault();
    savePrefs({
      query: document.getElementById('query-input').value.trim(),
      targetLanguage: document.getElementById('lang-select').value,
      strictness: document.getElementById('strictness-select').value,
      minFactScore: Number(document.getElementById('min-fact-range').value),
      includeDemo: document.getElementById('include-demo-chk').checked,
      includeLive: document.getElementById('include-live-chk').checked,
      platforms: [...document.querySelectorAll('#platform-toggles input:checked')].map((x) => x.value),
      profileImage: state.prefs.profileImage || '',
    });
    saveConfig({
      gemini_api_key: document.getElementById('key-gemini').value.trim() || null,
      openai_api_key: document.getElementById('key-openai').value.trim() || null,
      google_translate_api_key: document.getElementById('key-gtranslate').value.trim() || null,
      meta_access_token: document.getElementById('key-meta').value.trim() || null,
    });
    syncProfile();
    dialog.close();
    loadFeed();
  });
  document.getElementById('theme-toggle-btn').addEventListener('click', () => {
    const root = document.documentElement;
    const dark = root.dataset.theme === 'dark' || (!root.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
    root.dataset.theme = dark ? 'light' : 'dark';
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
