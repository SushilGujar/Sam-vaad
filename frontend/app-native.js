import { getLocale, initLocale, setLocale, t } from './i18n.js?v=31';
import {
  STARTER_CONNECTOR_CODE,
  createConnectorRecord,
  fetchAllCustomConnectorPosts,
  invalidateConnectorCache,
  loadCustomConnectors,
  resolveAndAddConnector,
  runConnectorInSandbox,
  saveCustomConnectors,
} from './connector-sdk.js?v=5';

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
  if (theme === 'light' || theme === 'dark' || theme === 'paper') {
    root.dataset.theme = theme;
  } else {
    delete root.dataset.theme;
  }
}

function applyReadingStyle(font, size) {
  const root = document.documentElement;
  if (font === 'serif') {
    root.dataset.readingFont = 'serif';
  } else {
    delete root.dataset.readingFont;
  }
  if (size === 'sm' || size === 'lg') {
    root.dataset.readingSize = size;
  } else {
    delete root.dataset.readingSize;
  }
}

function formatRelativeTime(iso) {
  if (!iso) return '';
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return '';
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return 'now';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
  if (diffSec < 86400 * 14) return `${Math.floor(diffSec / 86400)}d`;
  try {
    return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' }).format(new Date(ts));
  } catch {
    return '';
  }
}

const DEFAULT_PREFS = {
  query: '',
  targetLanguage: detectBrowserLanguage(),
  theme: 'system',
  readingFont: 'sans',
  readingSize: 'md',
  strictness: 'balanced',
  minFactScore: 0,
  floodLimit: false,
  includeDemo: true,
  includeLive: true,
  autoRefresh: true,
  autoRefreshSeconds: 60,
  rssFeeds: null,
  platforms: ['threads', 'instagram', 'facebook', 'x', 'bluesky', 'mastodon', 'reddit', 'rss', 'tiktok', 'manual'],
  profileImage: '',
};

function loadPrefs() {
  try {
    const merged = { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem(STORAGE_PREFS) || '{}') };
    // Migrate legacy aggressive 15s/30s polling defaults to >=60s so Railway App Sleeping works
    const secs = Number(merged.autoRefreshSeconds);
    if (Number.isFinite(secs) && secs > 0 && secs < 60) {
      merged.autoRefreshSeconds = 60;
      try {
        localStorage.setItem(STORAGE_PREFS, JSON.stringify(merged));
      } catch {
        // Ignore storage errors
      }
    }
    return merged;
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

const DEFAULT_AUTO_REFRESH_SECONDS = 60;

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
  activeLens: 'all',
  searchQuery: '',
  focusedIndex: -1,
  sessionId: initialSessionId,
  viewedThisSession: loadViewedSet(initialSessionId),
  hiddenIds: new Set(),
  liveStream: true,
  autoRefreshTimer: null,
  globalSitesCatalog: [],
  renderedIds: new Set(),
  pendingPosts: [],
  lastFetchAt: 0,
  feedReqSeq: 0,
  activeFeedCtrl: null,
  user: null,
  signupEnabled: true,
};

function openAuthDialog(reason = '', mode = 'login') {
  const dlg = document.getElementById('auth-dialog');
  if (!dlg) return;
  const reasonEl = document.getElementById('auth-reason-msg');
  if (reasonEl) {
    reasonEl.textContent = reason || '';
    reasonEl.hidden = !reason;
  }
  dlg._setAuthMode?.(mode);
  if (!dlg.open) dlg.showModal();
  document.getElementById('auth-identifier')?.focus();
}

function requireSignedIn(reason) {
  if (state.user) return true;
  openAuthDialog(reason || 'Sign in to save personal preferences, posts, and connected accounts.');
  return false;
}

function updateAuthUI() {
  const user = state.user;
  const headerSignIn = document.getElementById('open-auth-btn');
  const guestSettingsBtn = document.getElementById('open-guest-settings-btn');
  const dpBtn = document.getElementById('open-profile-btn');
  const avatarFallback = document.querySelector('#open-profile-btn .profile-avatar__fallback');
  const previewFallback = document.getElementById('profile-preview-fallback');
  const accName = document.getElementById('settings-account-name');
  const accHandle = document.getElementById('settings-account-handle');
  const menuName = document.getElementById('menu-account-name');
  const menuHandle = document.getElementById('menu-account-handle');
  const settingsSignIn = document.getElementById('settings-signin-btn');
  const settingsSignOut = document.getElementById('settings-signout-btn');
  const regTab = document.getElementById('auth-tab-register');

  if (regTab) regTab.hidden = !state.signupEnabled;

  if (user) {
    if (headerSignIn) headerSignIn.hidden = true;
    if (guestSettingsBtn) guestSettingsBtn.hidden = true;
    if (dpBtn) dpBtn.hidden = false;
    const displayName = user.display_name || user.username;
    const handleLine = `@${user.username}${user.email ? ` · ${user.email}` : ''}`;
    const initial = String(displayName || 'S').trim().charAt(0).toUpperCase() || 'S';
    if (avatarFallback) avatarFallback.textContent = initial;
    if (previewFallback) previewFallback.textContent = initial;
    if (accName) accName.textContent = displayName;
    if (accHandle) accHandle.textContent = handleLine;
    if (menuName) menuName.textContent = displayName;
    if (menuHandle) menuHandle.textContent = `@${user.username}`;
    if (settingsSignIn) settingsSignIn.hidden = true;
    if (settingsSignOut) settingsSignOut.hidden = false;
  } else {
    if (headerSignIn) headerSignIn.hidden = false;
    if (guestSettingsBtn) guestSettingsBtn.hidden = false;
    if (dpBtn) dpBtn.hidden = true;
    try {
      document.getElementById('account-menu-popover')?.hidePopover?.();
    } catch {
      // Ignore if not open
    }
    if (avatarFallback) avatarFallback.textContent = 'S';
    if (previewFallback) previewFallback.textContent = 'S';
    if (accName) accName.textContent = 'Samvad';
    if (accHandle) accHandle.textContent = 'Guest · Read-only mode';
    if (settingsSignIn) settingsSignIn.hidden = false;
    if (settingsSignOut) settingsSignOut.hidden = true;
  }
}

async function refreshSyncTokens() {
  const listEl = document.getElementById('sync-token-list');
  const msgEl = document.getElementById('sync-token-msg');
  const createBtn = document.getElementById('create-sync-token-btn');
  if (!listEl) return;
  if (!state.user) {
    listEl.replaceChildren();
    if (msgEl) msgEl.textContent = 'Sign in to generate a personal Chrome Extension sync token.';
    if (createBtn) createBtn.disabled = false;
    return;
  }
  try {
    const resp = await fetch('/api/auth/tokens');
    if (!resp.ok) return;
    const data = await resp.json();
    const tokens = data.tokens || [];
    if (msgEl) msgEl.textContent = tokens.length ? '' : 'No active sync tokens yet.';
    listEl.replaceChildren(
      ...tokens.map((tok) => {
        const revBtn = el('button', {
          type: 'button',
          className: 'xai-pill-btn xai-pill-btn--ghost',
          textContent: 'Revoke',
        });
        revBtn.addEventListener('click', async () => {
          revBtn.disabled = true;
          await fetch(`/api/auth/tokens/${encodeURIComponent(tok.id)}`, { method: 'DELETE' });
          await refreshSyncTokens();
        });
        const meta = el('div', { className: 'sync-token-item__meta' }, [
          el('strong', { textContent: tok.label || 'Chrome Extension' }),
          el('span', { textContent: `${tok.token_prefix}${tok.last_used_at ? ' · active' : ' · unused'}` }),
        ]);
        return el('li', { className: 'sync-token-item' }, [meta, revBtn]);
      })
    );
  } catch {
    // Non-fatal
  }
}

async function refreshAuthSession() {
  try {
    const resp = await fetch('/api/auth/me');
    if (resp.ok) {
      const data = await resp.json();
      state.user = data.authenticated ? data.user : null;
      state.signupEnabled = data.signup_enabled !== false;
    }
  } catch {
    state.user = null;
  }
  updateAuthUI();
  await refreshSyncTokens();
}

function setupAuthUI() {
  const dlg = document.getElementById('auth-dialog');
  const form = document.getElementById('auth-form');
  const feedback = document.getElementById('auth-feedback');
  const titleEl = document.getElementById('auth-title');
  const submitBtn = document.getElementById('auth-submit-btn');
  const identLabel = document.getElementById('auth-identifier-label');
  const identInput = document.getElementById('auth-identifier');
  const passInput = document.getElementById('auth-password');
  const regFields = document.getElementById('auth-register-fields');
  const tabLogin = document.getElementById('auth-tab-login');
  const tabRegister = document.getElementById('auth-tab-register');
  let mode = 'login';

  const setMode = (next) => {
    mode = next === 'register' && state.signupEnabled ? 'register' : 'login';
    const isReg = mode === 'register';
    tabLogin?.classList.toggle('is-active', !isReg);
    tabLogin?.setAttribute('aria-selected', String(!isReg));
    tabRegister?.classList.toggle('is-active', isReg);
    tabRegister?.setAttribute('aria-selected', String(isReg));
    if (regFields) regFields.hidden = !isReg;
    if (titleEl) titleEl.textContent = isReg ? 'Create your Samvad account' : 'Sign in to Samvad';
    if (submitBtn) submitBtn.textContent = isReg ? 'Create account' : 'Sign in';
    if (identLabel) identLabel.textContent = isReg ? 'Username' : 'Username or email';
    if (identInput) identInput.placeholder = isReg ? 'letters, numbers, . _ -' : 'you or you@example.com';
    if (passInput) passInput.autocomplete = isReg ? 'new-password' : 'current-password';
    if (feedback) feedback.textContent = '';
  };

  if (dlg) dlg._setAuthMode = setMode;
  tabLogin?.addEventListener('click', () => setMode('login'));
  tabRegister?.addEventListener('click', () => setMode('register'));

  const performSignOut = async () => {
    try {
      document.getElementById('account-menu-popover')?.hidePopover?.();
    } catch {
      // Ignore
    }
    await fetch('/api/auth/logout', { method: 'POST' });
    state.user = null;
    state.hiddenIds.clear();
    updateAuthUI();
    await refreshSyncTokens();
    document.getElementById('profile-dialog')?.close();
    loadFeed();
  };

  document.getElementById('open-auth-btn')?.addEventListener('click', () => openAuthDialog('', 'login'));
  document.getElementById('settings-signin-btn')?.addEventListener('click', () => {
    document.getElementById('profile-dialog')?.close();
    openAuthDialog('', 'login');
  });
  document.getElementById('settings-signout-btn')?.addEventListener('click', performSignOut);
  document.getElementById('menu-signout-btn')?.addEventListener('click', performSignOut);

  const openSettingsAtTab = (tabIndex = 0) => {
    try {
      document.getElementById('account-menu-popover')?.hidePopover?.();
    } catch {
      // Ignore
    }
    const profileDialog = document.getElementById('profile-dialog');
    if (!profileDialog) return;
    syncProfile();
    profileDialog._setWizardStep?.(tabIndex);
    profileDialog.showModal();
  };
  document.getElementById('menu-settings-btn')?.addEventListener('click', () => openSettingsAtTab(0));
  document.getElementById('menu-connect-btn')?.addEventListener('click', () => openSettingsAtTab(2));
  document.getElementById('open-guest-settings-btn')?.addEventListener('click', () => openSettingsAtTab(0));

  document.getElementById('create-sync-token-btn')?.addEventListener('click', async () => {
    if (!requireSignedIn('Sign in to generate a personal Chrome Extension sync token.')) return;
    const reveal = document.getElementById('sync-token-reveal');
    const valEl = document.getElementById('sync-token-value');
    const msgEl = document.getElementById('sync-token-msg');
    const resp = await fetch('/api/auth/tokens', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: 'Chrome Extension' }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      if (msgEl) msgEl.textContent = data.detail || 'Could not create token.';
      return;
    }
    if (valEl) valEl.textContent = data.token;
    if (reveal) reveal.hidden = false;
    if (msgEl) msgEl.textContent = 'Copy this token now—it will not be shown again.';
    await refreshSyncTokens();
  });

  document.getElementById('copy-sync-token-btn')?.addEventListener('click', async () => {
    const val = document.getElementById('sync-token-value')?.textContent || '';
    const btn = document.getElementById('copy-sync-token-btn');
    if (!val) return;
    try {
      await navigator.clipboard.writeText(val);
      if (btn) {
        btn.textContent = 'Copied';
        setTimeout(() => { btn.textContent = 'Copy'; }, 1600);
      }
    } catch {
      // Clipboard fallback ignored
    }
  });

  form?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (feedback) feedback.textContent = '';
    if (submitBtn) submitBtn.disabled = true;
    try {
      const endpoint = mode === 'register' ? '/api/auth/register' : '/api/auth/login';
      const payload = mode === 'register'
        ? {
            username: (identInput?.value || '').trim(),
            email: (document.getElementById('auth-email')?.value || '').trim(),
            display_name: (document.getElementById('auth-display-name')?.value || '').trim(),
            password: passInput?.value || '',
          }
        : {
            identifier: (identInput?.value || '').trim(),
            password: passInput?.value || '',
          };
      const resp = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok) {
        if (feedback) feedback.textContent = data.detail || `Error HTTP ${resp.status}`;
        return;
      }
      state.user = data.user;
      form.reset();
      updateAuthUI();
      await refreshSyncTokens();
      dlg?.close();
      loadFeed();
    } catch (err) {
      if (feedback) feedback.textContent = err?.message || 'Authentication failed.';
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });
}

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
              if (document.visibilityState === 'hidden') return;
              const isPlayingMedia = Array.from(entry.target.querySelectorAll('video, audio')).some(
                (m) => !m.paused && !m.ended
              );
              if (isPlayingMedia) return;
              state.viewedThisSession.add(id);
              saveViewedSet(state.sessionId, state.viewedThisSession);
              if (!state.user) return;
              try {
                await fetch(`/api/posts/${encodeURIComponent(id)}/view`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ session_id: state.sessionId }),
                });
              } catch {
                // Non-fatal if backend offline
              }
            }, 2500);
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

function el(tag, attrs = {}, ...childrenArgs) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null) continue;
    if (k === 'className') n.className = v;
    else if (k === 'textContent') n.textContent = v;
    else if (k === 'checked' || k === 'disabled' || k === 'hidden') n[k] = Boolean(v);
    else if (k === 'href' && !/^https?:\/\//i.test(String(v))) continue;
    else n.setAttribute(k, String(v));
  }
  const flatChildren = childrenArgs.flat();
  for (const c of flatChildren) {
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
  } else if (name === 'user-plus') {
    add('path', { d: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2' });
    add('circle', { cx: '9', cy: '7', r: '4' });
    add('path', { d: 'M19 8v6M22 11h-6' });
  } else if (name === 'user-check') {
    add('path', { d: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2' });
    add('circle', { cx: '9', cy: '7', r: '4' });
    add('path', { d: 'm16 11 2 2 4-4' });
  } else if (name === 'book') {
    add('path', { d: 'M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z' });
    add('path', { d: 'M8 7h8M8 11h6' });
  } else if (name === 'layers') {
    add('path', { d: 'M12 3 3 8l9 5 9-5-9-5z' });
    add('path', { d: 'm3 12 9 5 9-5' });
    add('path', { d: 'm3 16 9 5 9-5' });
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
    if (e.target.closest('a, button, input, textarea, select, summary, video, audio, iframe, .post-media, .media-stage')) return;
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
    tiktok: '♪',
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
    .replace(/\u00a0/g, ' ')
    // Rejoin split thread/carousel part counters ("1\n/\n2" -> "1/2")
    .replace(/\s*\n+\s*(\d{1,3})\s*\n+\s*\/\s*\n+\s*(\d{1,3})(?=\s*(?:\n|$))/g, ' $1/$2')
    .replace(/\b(\d{1,3})\s*\n+\s*\/\s*\n+\s*(\d{1,3})\b/g, '$1/$2')
    // Strip Hacker News / RSS metadata boilerplate
    .replace(/\s*Article\s+URL:\s*https?:\/\/\S+/gi, '')
    .replace(/\s*Comments\s+URL:\s*(?:https?:\/\/\S+)?/gi, '')
    .replace(/\s*Points:\s*\d+/gi, '')
    .replace(/\s*#\s*Comments:\s*\d+/gi, '')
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

function appendInlineFormatted(target, text) {
  const pattern = /(https?:\/\/[^\s<>]+|#[\p{L}\p{N}_-]+|@[\p{L}\p{N}_.-]+)/giu;
  let last = 0;

  for (const match of text.matchAll(pattern)) {
    if (match.index > last) target.append(document.createTextNode(text.slice(last, match.index)));
    const value = match[0];
    if (/^https?:\/\//i.test(value)) {
      const clean = value.replace(/[),.;!?]+$/, '');
      if (isValidExternalUrl(clean)) {
        const parsed = new URL(clean);
        const host = parsed.hostname.replace(/^www\./i, '');
        target.append(
          el('a', {
            href: parsed.href,
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'post-inline-link',
            textContent: host,
          })
        );
      }
      if (clean.length < value.length) target.append(document.createTextNode(value.slice(clean.length)));
    } else {
      target.append(
        el('span', {
          className: value[0] === '#' ? 'post-hashtag' : 'post-mention',
          textContent: value,
        })
      );
    }
    last = match.index + value.length;
  }

  if (last < text.length) target.append(document.createTextNode(text.slice(last)));
}

function splitEditorialStructure(normalized, allowHeadline = true) {
  if (!allowHeadline) {
    return { kicker: '', headline: '', paragraphs: breakIntoBreathableParagraphs(normalized) };
  }

  let kicker = '';
  let headline = '';
  let body = normalized;

  // 1. Explicit paragraph break where first line reads like a headline
  const doubleBreak = normalized.indexOf('\n\n');
  if (doubleBreak > 12 && doubleBreak <= 170) {
    const first = normalized.slice(0, doubleBreak).trim();
    const rest = normalized.slice(doubleBreak + 2).trim();
    if (first && rest.length >= 24 && !first.includes('\n') && !/[,;:]$/.test(first)) {
      headline = first;
      body = rest;
    }
  }

  // 2. Classic "Title — Body" em-dash separator (RSS / HN / News wires)
  if (!headline) {
    const dashMatch = normalized.match(/^([^\n]{14,165}?)\s+[—–]\s+([\s\S]{35,})$/);
    if (dashMatch) {
      headline = dashMatch[1].trim();
      body = dashMatch[2].trim();
    }
  }

  // 3. Extract crisp HN kicker tag ("Tell HN:", "Show HN:", "Ask HN:", "Launch HN:")
  if (headline) {
    const hnMatch = headline.match(/^(Tell HN|Show HN|Ask HN|Launch HN)\s*:\s*(.+)$/i);
    if (hnMatch) {
      kicker = hnMatch[1];
      headline = hnMatch[2].trim();
    }
  } else {
    const hnWhole = normalized.match(/^(Tell HN|Show HN|Ask HN|Launch HN)\s*:\s*([^\n]+)$/i);
    if (hnWhole && normalized.length <= 165) {
      kicker = hnWhole[1];
      headline = hnWhole[2].trim();
      body = '';
    }
  }

  return {
    kicker,
    headline,
    paragraphs: body ? breakIntoBreathableParagraphs(body) : [],
  };
}

function breakIntoBreathableParagraphs(text) {
  const rawBlocks = String(text || '')
    .split(/\n{2,}|\n/)
    .map((b) => b.trim())
    .filter(Boolean);

  const out = [];
  for (const block of rawBlocks) {
    if (block.length <= 240) {
      out.push(block);
      continue;
    }
    // Break dense multi-sentence walls of text every 2 sentences for calm scannability
    const sentences = block.match(/[^.!?।。！？]+(?:[.!?।。！？]+["'”’)\]]*|$)/g)?.map((s) => s.trim()).filter(Boolean) || [block];
    if (sentences.length <= 2) {
      out.push(block);
      continue;
    }
    let buf = '';
    let sentCount = 0;
    for (const s of sentences) {
      const candidate = buf ? `${buf} ${s}` : s;
      sentCount += 1;
      if (sentCount >= 2 && candidate.length >= 160) {
        out.push(candidate);
        buf = '';
        sentCount = 0;
      } else {
        buf = candidate;
      }
    }
    if (buf) out.push(buf);
  }
  return out;
}

function renderLinks(text, stripUrls = false, allowHeadline = true) {
  const normalized = cleanPostProse(text, stripUrls);
  const { kicker, headline, paragraphs } = splitEditorialStructure(normalized, allowHeadline);

  const root = document.createElement('div');
  root.className = 'post-content post-content--rich';

  if (kicker) {
    root.append(el('span', { className: 'story-kicker', textContent: kicker }));
  }
  if (headline) {
    const h2 = el('h2', { className: 'story-headline' });
    appendInlineFormatted(h2, headline);
    root.append(h2);
  }
  for (const para of paragraphs) {
    const p = el('p', { className: 'post-paragraph' });
    appendInlineFormatted(p, para);
    root.append(p);
  }
  if (!root.childElementCount && normalized) {
    const p = el('p', { className: 'post-paragraph' });
    appendInlineFormatted(p, normalized);
    root.append(p);
  }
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
  // Only render rich link cards when they carry an actual title, description, or thumbnail
  // (bare domain-only links render cleanly in the subtle source strip instead of an empty box)
  const items = (Array.isArray(post.media) ? post.media : []).filter((item) => {
    if (!item || !item.url) return false;
    if (item.type === 'link') {
      return Boolean(item.title || item.description || item.thumbnail);
    }
    return true;
  });
  if (!items.length) return null;
  return renderMediaGallery(post, items);
}

const lightboxState = {
  items: [],
  index: 0,
  sourceUrl: '',
};

function renderLightboxFrame() {
  const imgEl = document.getElementById('lightbox-img');
  const counterEl = document.getElementById('lightbox-counter');
  const captionEl = document.getElementById('lightbox-caption');
  const prevBtn = document.getElementById('lightbox-prev-btn');
  const nextBtn = document.getElementById('lightbox-next-btn');
  const srcLink = document.getElementById('lightbox-source-link');
  const current = lightboxState.items[lightboxState.index];
  if (!imgEl || !current) return;

  imgEl.src = current.url;
  imgEl.alt = current.alt || 'Post image';
  const multi = lightboxState.items.length > 1;
  if (counterEl) {
    counterEl.hidden = !multi;
    counterEl.textContent = `${lightboxState.index + 1} / ${lightboxState.items.length}`;
  }
  if (prevBtn) prevBtn.hidden = !multi;
  if (nextBtn) nextBtn.hidden = !multi;
  if (captionEl) {
    const cap = current.caption || current.alt || '';
    captionEl.hidden = !cap || cap === 'Post image';
    captionEl.textContent = cap;
  }
  if (srcLink) {
    const href = lightboxState.sourceUrl || current.url;
    srcLink.hidden = !isValidExternalUrl(href);
    if (isValidExternalUrl(href)) srcLink.href = href;
  }
}

function openMediaLightbox(items, startIndex = 0, sourceUrl = '') {
  const dlg = document.getElementById('media-lightbox');
  if (!dlg || !items?.length) return;
  lightboxState.items = items;
  lightboxState.index = Math.max(0, Math.min(items.length - 1, startIndex));
  lightboxState.sourceUrl = sourceUrl || '';
  renderLightboxFrame();
  if (!dlg.open) dlg.showModal();
}

function setupMediaLightbox() {
  const dlg = document.getElementById('media-lightbox');
  if (!dlg) return;
  const closeBtn = document.getElementById('lightbox-close-btn');
  const prevBtn = document.getElementById('lightbox-prev-btn');
  const nextBtn = document.getElementById('lightbox-next-btn');

  closeBtn?.addEventListener('click', () => dlg.close());
  const step = (delta) => {
    if (lightboxState.items.length < 2) return;
    lightboxState.index = (lightboxState.index + delta + lightboxState.items.length) % lightboxState.items.length;
    renderLightboxFrame();
  };
  prevBtn?.addEventListener('click', () => step(-1));
  nextBtn?.addEventListener('click', () => step(1));

  dlg.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      step(-1);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      step(1);
    }
  });

  // Safari fallback for closedby="any" light dismiss
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const isOutside = (e) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    dlg.addEventListener('pointerdown', (e) => { pressedOutside = isOutside(e); });
    dlg.addEventListener('pointerup', (e) => { if (pressedOutside && isOutside(e)) dlg.close(); });
  }
}

function classifyPostFormat(post) {
  const mediaList = Array.isArray(post.media) ? post.media : [];
  const hasVisual = mediaList.some((m) => m.type === 'image' || m.type === 'video' || m.type === 'video_poster');
  const hasRichLink = mediaList.some((m) => m.type === 'link' && (m.title || m.thumbnail));
  const textLen = String(post.translated_text || post.original_text || '').trim().length;
  const hasQuote = Boolean(post.quoted_text && post.quoted_text.trim().length > 20);

  if (hasVisual) return 'visual';
  if (textLen >= 420 || (hasQuote && textLen >= 180) || hasRichLink) return 'deep';
  if (textLen < 240 && !hasQuote && !mediaList.length) return 'quick';
  return 'standard';
}

function matchesLens(post, lens) {
  if (!lens || lens === 'all') return true;
  if (lens === 'verified') {
    return (
      Number(post.fact_score || 0) >= 70 ||
      Number(post.duplicate_count || 0) > 0 ||
      (post.suppressed_platforms || []).length > 0
    );
  }
  if (lens === 'video') {
    const mediaList = Array.isArray(post.media) ? post.media : [];
    return mediaList.some((m) => m.type === 'video' || m.type === 'video_poster');
  }
  if (lens === 'visual') {
    const mediaList = Array.isArray(post.media) ? post.media : [];
    return mediaList.some((m) => m.type === 'image' || m.type === 'video' || m.type === 'video_poster' || (m.type === 'link' && m.thumbnail));
  }
  if (lens === 'deep') {
    return classifyPostFormat(post) === 'deep' || String(post.translated_text || post.original_text || '').trim().length >= 420;
  }
  if (lens === 'quick') {
    return classifyPostFormat(post) === 'quick';
  }
  return true;
}

function pickLeadPostId(posts) {
  if (!posts || posts.length < 3 || state.searchQuery || state.activeLens !== 'all') return '';
  let bestId = '';
  let bestScore = -1;
  for (const p of posts.slice(0, 12)) {
    const corrobPlatforms = (p.suppressed_platforms || []).length;
    const dupCount = Number(p.duplicate_count || 0);
    const hasVisual = (p.media || []).some((m) => m.type === 'image' || m.type === 'video_poster' || (m.type === 'link' && m.thumbnail));
    const textLen = String(p.translated_text || p.original_text || '').trim().length;
    if (textLen < 90 && !hasVisual) continue;
    const score =
      (corrobPlatforms > 0 ? 45 + corrobPlatforms * 12 : 0) +
      (dupCount > 0 ? 25 + Math.min(20, dupCount * 6) : 0) +
      Number(p.fact_score || 0) * 0.75 +
      (hasVisual ? 16 : 0) +
      (textLen >= 180 ? 10 : 0);
    if (score > bestScore) {
      bestScore = score;
      bestId = p.id;
    }
  }
  return bestScore >= 60 ? bestId : '';
}

function estimateReadMinutes(text) {
  const words = String(text || '').trim().split(/\s+/).filter(Boolean).length;
  if (words < 95) return 0;
  return Math.max(1, Math.round(words / 180));
}

let _hlsLoadPromise = null;

function isHlsStreamUrl(rawUrl) {
  return /\.m3u8(?:$|\?)/i.test(String(rawUrl || ''));
}

function extractYouTubeVideoId(rawUrl) {
  if (!isValidExternalUrl(rawUrl)) return '';
  try {
    const u = new URL(rawUrl);
    const host = u.hostname.replace(/^www\./i, '').toLowerCase();
    let candidate = '';
    if (host === 'youtu.be') {
      candidate = u.pathname.replace(/^\/+/, '').split('/')[0] || '';
    } else if (host === 'youtube.com' || host === 'm.youtube.com' || host === 'youtube-nocookie.com') {
      if (u.pathname === '/watch') candidate = u.searchParams.get('v') || '';
      else if (u.pathname.startsWith('/shorts/') || u.pathname.startsWith('/embed/') || u.pathname.startsWith('/live/')) {
        candidate = u.pathname.split('/')[2] || '';
      }
    }
    return /^[A-Za-z0-9_-]{6,20}$/.test(candidate) ? candidate : '';
  } catch {
    return '';
  }
}

function ensureHlsLibrary() {
  if (window.Hls) return Promise.resolve(window.Hls);
  if (_hlsLoadPromise) return _hlsLoadPromise;
  _hlsLoadPromise = new Promise((resolve) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/hls.js@1/dist/hls.min.js';
    s.async = true;
    s.onload = () => resolve(window.Hls || null);
    s.onerror = () => resolve(null);
    document.head.append(s);
  });
  return _hlsLoadPromise;
}

function applyImageFallbackChain(img, onAllFailed) {
  img.addEventListener('error', () => {
    const cur = img.getAttribute('src') || '';
    if (/\/maxresdefault\.jpg/i.test(cur)) {
      img.src = cur.replace(/\/maxresdefault\.jpg/i, '/hqdefault.jpg');
      return;
    }
    if (/ichef\.bbci\.co\.uk\/ace\/(standard|ws)\/976\//i.test(cur)) {
      img.src = cur.replace(/(ichef\.bbci\.co\.uk\/ace\/(?:standard|ws))\/976\//i, '$1/240/');
      return;
    }
    if (typeof onAllFailed === 'function') onAllFailed();
    else img.remove();
  });
}

function buildVideoPosterFallback(targetUrl, thumbnail, label = 'Watch video ↗') {
  const a = el('a', {
    className: 'post-media__link post-media__video-poster',
    href: isValidExternalUrl(targetUrl) ? targetUrl : '#',
    target: '_blank',
    rel: 'noopener noreferrer',
    'aria-label': label,
  });
  if (thumbnail && isValidExternalUrl(thumbnail)) {
    const img = el('img', { className: 'post-media__image', src: thumbnail, alt: label, loading: 'lazy' });
    applyImageFallbackChain(img);
    a.append(img);
  }
  a.append(el('span', { className: 'video-poster-play', textContent: `▶ ${label}` }));
  return a;
}

function canonicalImageKey(rawUrl) {
  try {
    const u = new URL(rawUrl);
    let path = u.pathname
      .replace(/\/ace\/(?:standard|ws)\/\d+\//, '/ace/standard/<w>/')
      .replace(/\/news\/\d+\//, '/news/<w>/')
      .replace(/\/image\/fetch\/[^/]+\//, '/image/fetch/<opts>/')
      .replace(/\/media_attachments\/files\/([^?#]+?)\/(?:small|original)\//, '/media_attachments/files/$1/<size>/')
      .replace(/-\d{2,4}x\d{2,4}(?=\.[a-z]{3,4}$)/i, '');
    return `${u.hostname.toLowerCase()}${path}`;
  } catch {
    return String(rawUrl || '').split('?')[0];
  }
}

function imageResolutionScore(rawUrl) {
  const m = String(rawUrl || '').match(/[?&](?:width|w|imwidth|s)=(\d{2,4})\b|\/(?:standard|ws|news)\/(\d{2,4})\//i);
  if (m) return Number(m[1] || m[2] || 0);
  if (String(rawUrl || '').includes('/original/')) return 2000;
  if (String(rawUrl || '').includes('/small/')) return 240;
  return 0;
}

function renderMediaGallery(post, items) {
  const dedupedItems = [];
  const imgSlotByKey = new Map();
  for (const item of items) {
    if (!item || !item.url) continue;
    if (item.type === 'image') {
      const key = canonicalImageKey(item.url) || item.url;
      const existingIdx = imgSlotByKey.get(key);
      if (existingIdx === undefined) {
        imgSlotByKey.set(key, dedupedItems.length);
        dedupedItems.push(item);
      } else if (imageResolutionScore(item.url) > imageResolutionScore(dedupedItems[existingIdx].url)) {
        dedupedItems[existingIdx] = item;
      }
    } else {
      dedupedItems.push(item);
    }
  }
  const imageItems = dedupedItems
    .filter((item) => item.type === 'image' && item.url)
    .map((item) => ({
      url: item.url,
      alt: item.alt || 'Post image',
      caption: `${post.author}${post.author_handle ? ` (${post.author_handle})` : ''}${item.alt && item.alt !== 'Post image' ? ` — ${item.alt}` : ''}`,
    }));
  const isGallery = imageItems.length >= 2;
  const grid = el('div', { className: `post-media${isGallery ? ' post-media--gallery' : ''}` });
  let imgIdx = 0;

  for (const item of dedupedItems.slice(0, 5)) {
    if (!item.url) continue;
    if (item.type === 'video') {
      const fallbackUrl = isValidExternalUrl(post.url) ? post.url : item.url;
      const v = el('video', {
        className: 'post-media__video',
        controls: true,
        preload: 'metadata',
        width: 800,
        height: 450,
        playsinline: '',
      });
      v.playsInline = true;
      if (item.loop && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        v.loop = true;
        v.muted = true;
      }
      if (item.thumbnail && isValidExternalUrl(item.thumbnail)) {
        v.poster = item.thumbnail;
      }
      let hlsInstance = null;
      const swapToFallback = () => {
        if (!v.isConnected) return;
        if (hlsInstance) {
          try { hlsInstance.destroy(); } catch {}
          hlsInstance = null;
        }
        const fb = buildVideoPosterFallback(fallbackUrl, item.thumbnail, 'Open video ↗');
        v.replaceWith(fb);
      };
      v.addEventListener('error', swapToFallback);
      if (isHlsStreamUrl(item.url)) {
        if (v.canPlayType('application/vnd.apple.mpegurl')) {
          v.src = item.url;
        } else {
          ensureHlsLibrary().then((Hls) => {
            if (!v.isConnected) return;
            if (Hls && Hls.isSupported()) {
              hlsInstance = new Hls({ enableWorker: true });
              hlsInstance.on(Hls.Events.ERROR, (_, data) => {
                if (data?.fatal) swapToFallback();
              });
              hlsInstance.loadSource(item.url);
              hlsInstance.attachMedia(v);
            } else {
              swapToFallback();
            }
          });
        }
      } else {
        v.src = item.url;
      }
      grid.append(v);
    } else if (item.type === 'video_poster') {
      const ytId = extractYouTubeVideoId(item.url) || extractYouTubeVideoId(post.url);
      if (ytId) {
        const posterBtn = el('button', {
          type: 'button',
          className: 'post-media__link post-media__video-poster post-media__btn',
          'aria-label': item.alt ? `Play video: ${item.alt}` : 'Play video inline',
        });
        if (item.thumbnail && isValidExternalUrl(item.thumbnail)) {
          const img = el('img', { className: 'post-media__image', src: item.thumbnail, alt: item.alt || 'Video preview', loading: 'lazy' });
          applyImageFallbackChain(img);
          posterBtn.append(img);
        }
        posterBtn.append(el('span', { className: 'video-poster-play', textContent: '▶ Play video' }));
        posterBtn.addEventListener('click', () => {
          const watchUrl = isValidExternalUrl(item.url) ? item.url : `https://www.youtube.com/watch?v=${ytId}`;
          const wrap = el('div', { className: 'post-media__embed-wrap' });
          const iframe = el('iframe', {
            className: 'post-media__embed',
            src: `https://www.youtube.com/embed/${ytId}?autoplay=1&rel=0&playsinline=1`,
            title: item.alt || 'Embedded YouTube video',
            referrerpolicy: 'strict-origin-when-cross-origin',
            allow: 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share',
            allowfullscreen: '',
          });
          const bar = el('div', { className: 'post-media__embed-bar' });
          const extLink = el('a', {
            href: watchUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
            textContent: 'Watch on YouTube ↗',
          });
          const closeBtn = el('button', {
            type: 'button',
            className: 'post-media__embed-close',
            textContent: 'Close player',
          });
          closeBtn.addEventListener('click', () => wrap.replaceWith(posterBtn));
          bar.append(extLink, closeBtn);
          wrap.append(iframe, bar);
          posterBtn.replaceWith(wrap);
        });
        grid.append(posterBtn);
      } else {
        grid.append(buildVideoPosterFallback(item.url, item.thumbnail, 'Watch video ↗'));
      }
    } else if (item.type === 'audio') {
      const a = el('audio', { className: 'post-media__audio', controls: true, preload: 'metadata' });
      a.src = item.url;
      grid.append(a);
    } else if (item.type === 'image') {
      const myIndex = imgIdx;
      imgIdx += 1;
      const btn = el('button', {
        type: 'button',
        className: 'post-media__link post-media__btn',
        'aria-label': item.alt ? `Preview image: ${item.alt}` : 'Preview image full size',
      });
      const img = el('img', { className: 'post-media__image', src: item.url, alt: item.alt || 'Post image', loading: 'lazy' });
      applyImageFallbackChain(img, () => btn.remove());
      btn.append(img);
      btn.addEventListener('click', () => openMediaLightbox(imageItems, myIndex, post.url || item.url));
      grid.append(btn);
    } else if (item.type === 'link') {
      const preview = buildLinkPreviewCard(item);
      if (preview) grid.append(preview);
    }
  }
  return grid.childElementCount ? grid : null;
}

function hotness(post) {
  const views = Number(post.engagement?.views || 0);
  const likes = Number(post.engagement?.likes || 0);
  const reposts = Number(post.engagement?.reposts || 0);
  const replies = Number(post.engagement?.replies || 0);
  const realMetric = views > 0 ? views : (likes + reposts * 2 + replies * 2);
  if (realMetric <= 0) return 0;
  const created = Date.parse(post.created_at || '');
  const age = Number.isFinite(created) ? Math.max(0, (Date.now() - created) / 3600000) : 24;
  return Math.round((Math.log10(realMetric + 1) / (1 + age / 36)) * 100);
}

function factClass(score) {
  if (score >= 75) return 'badge--fact-high';
  if (score >= 50) return 'badge--fact-mid';
  return 'badge--fact-low';
}

function createFactGaugeSvg(score, isGrounded = false) {
  const NS = 'http://www.w3.org/2000/svg';
  const clamped = Math.max(0, Math.min(100, Number(score || 0)));
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'fact-gauge-svg');
  svg.setAttribute('aria-hidden', 'true');

  // Outer precision border ring
  const trackRing = document.createElementNS(NS, 'circle');
  trackRing.setAttribute('cx', '12');
  trackRing.setAttribute('cy', '12');
  trackRing.setAttribute('r', '9.5');
  trackRing.setAttribute('fill', 'none');
  trackRing.setAttribute('stroke', 'currentColor');
  trackRing.setAttribute('stroke-opacity', '0.26');
  trackRing.setAttribute('stroke-width', '1.6');
  svg.append(trackRing);

  // Proportional radial pie slice filling clockwise from 12 o'clock
  if (clamped > 0) {
    const r = 4.35;
    const circ = 2 * Math.PI * r;
    const filled = (clamped / 100) * circ;
    const pie = document.createElementNS(NS, 'circle');
    pie.setAttribute('cx', '12');
    pie.setAttribute('cy', '12');
    pie.setAttribute('r', String(r));
    pie.setAttribute('fill', 'none');
    pie.setAttribute('stroke', 'currentColor');
    pie.setAttribute('stroke-opacity', clamped >= 75 ? '0.9' : clamped >= 50 ? '0.84' : '0.8');
    pie.setAttribute('stroke-width', '8.7');
    pie.setAttribute('stroke-dasharray', `${filled.toFixed(2)} ${circ.toFixed(2)}`);
    pie.setAttribute('transform', 'rotate(-90 12 12)');
    svg.append(pie);
  }

  // Clean donut center cutout (+ inner check when live search-grounded)
  const hub = document.createElementNS(NS, 'circle');
  hub.setAttribute('cx', '12');
  hub.setAttribute('cy', '12');
  hub.setAttribute('r', isGrounded ? '4.4' : '2.35');
  hub.setAttribute('class', 'fact-gauge-hub');
  svg.append(hub);

  if (isGrounded) {
    const check = document.createElementNS(NS, 'path');
    check.setAttribute('d', 'M9.7 12.1 11.3 13.7 14.4 10.4');
    check.setAttribute('fill', 'none');
    check.setAttribute('stroke', 'currentColor');
    check.setAttribute('stroke-width', '1.75');
    check.setAttribute('stroke-linecap', 'round');
    check.setAttribute('stroke-linejoin', 'round');
    svg.append(check);
  }

  return svg;
}

function recencyBoost(post) {
  const created = Date.parse(post.created_at || '');
  if (!Number.isFinite(created)) return 0;
  const ageHours = Math.max(0, (Date.now() - created) / 3600000);
  return Math.max(0, 90 - ageHours * 4);
}

function getVisibleSortedPosts(posts, applyLens = true) {
  const q = String(state.searchQuery || '').toLowerCase();
  const filtered = (posts || [])
    .filter((p) => !state.hiddenIds.has(p.id))
    .filter((p) => (!applyLens ? true : matchesLens(p, state.activeLens)))
    .filter((p) => {
      if (!q) return true;
      const commentBlob = (p.comments || [])
        .map((c) => `${c.author || ''} ${c.author_handle || ''} ${c.text || ''} ${c.translated_text || ''}`)
        .join(' ');
      const haystack = `${p.topic || ''} ${p.original_text || ''} ${p.translated_text || ''} ${p.author || ''} ${p.author_handle || ''} ${p.canonical_text || ''} ${p.quoted_text || ''} ${commentBlob}`;
      return haystack.toLowerCase().includes(q);
    });
  // Preserve the backend's per-platform normalized diversity & serendipity blend
  // (keep user-published manual posts pinned at top without re-clumping other networks)
  const manual = [];
  const rest = [];
  for (const p of filtered) {
    if (p.platform === 'manual') manual.push(p);
    else rest.push(p);
  }
  return [...manual, ...rest];
}

function hidePostForever(postId) {
  if (!postId) return;
  if (!requireSignedIn('Sign in to hide posts across sessions.')) return;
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
    latencyPill.hidden = true;
  }
  const autoRefreshBtn = document.getElementById('feed-autorefresh-btn');
  autoRefreshBtn?.classList.add('is-syncing');

  try {
    const customSdkRes = p.includeLive
      ? await fetchAllCustomConnectorPosts({ force: !background })
      : { posts: [], statusById: {} };
    const bodyPayload = {
      query: state.searchQuery || p.query || '',
      platforms: p.platforms,
      target_language: p.targetLanguage,
      strictness: p.strictness,
      min_fact_score: p.minFactScore,
      flood_limit: Boolean(p.floodLimit),
      include_demo: p.includeDemo,
      include_live: p.includeLive,
      custom_posts: customSdkRes.posts || [],
      ai_config: state.config,
    };
    if (Array.isArray(p.rssFeeds)) {
      bodyPayload.rss_feeds = p.rssFeeds;
    }
    const r = await fetch('/api/feed/process', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: ctrl.signal,
      body: JSON.stringify(bodyPayload),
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
    autoRefreshBtn?.classList.remove('is-syncing');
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
      title: item.topic,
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
  const visible = getVisibleSortedPosts(posts, trackViews);
  if (trackViews) {
    state.renderedIds = new Set(visible.map((p) => p.id));
  }

  if (!visible.length) {
    box.append(el('div', { className: 'empty-state', textContent: emptyMsg }));
    return;
  }

  const leadId = trackViews ? pickLeadPostId(visible) : '';
  const ordered = leadId
    ? [visible.find((p) => p.id === leadId), ...visible.filter((p) => p.id !== leadId)].filter(Boolean)
    : visible;

  for (const post of ordered) {
    box.append(buildPostCard(post, trackViews, { isLead: post.id === leadId }));
  }
}

function buildPostCard(post, trackViews = false, { isLead = false } = {}) {
    const formatKind = classifyPostFormat(post);
    const activeTextForMeta = String(post.translated_text || post.original_text || '');
    const readMins = estimateReadMinutes(activeTextForMeta);
    const isCollapsible = !isLead && activeTextForMeta.trim().length > 560;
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

    const isGrounded = Boolean(post.fact_grounded);
    const badgeTip = isGrounded ? t('card.factGroundedTooltip') : t('card.factTooltip');
    const factBadge = el('button', {
      type: 'button',
      className: `badge badge--fact-btn ${factClass(post.fact_score)}${isGrounded ? ' is-grounded' : ''}`,
      title: badgeTip,
      'aria-label': `${badgeTip} (${post.fact_score}/100)`,
      'aria-expanded': 'false',
    }, [
      createFactGaugeSvg(post.fact_score, isGrounded),
      el('span', { className: 'fact-score-num', textContent: String(post.fact_score) }),
    ]);

    const followBtn = el('button', {
      type: 'button',
      className: `card-icon-btn card-icon-btn--follow${post.followed_author ? ' is-on' : ''}`,
      'aria-label': post.followed_author ? t('card.following') : t('card.follow'),
      title: post.followed_author ? t('card.following') : t('card.follow'),
      'aria-pressed': String(Boolean(post.followed_author)),
    }, [svgIcon(post.followed_author ? 'user-check' : 'user-plus')]);
    followBtn.addEventListener('click', async () => {
      if (!requireSignedIn('Sign in to follow authors.')) return;
      const r = await fetch('/api/authors/follow', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ author_handle: post.author_handle || post.author }),
      });
      if (r.ok) {
        const res = await r.json();
        post.followed_author = res.following;
        followBtn.classList.toggle('is-on', res.following);
        followBtn.setAttribute('aria-pressed', String(res.following));
        const lbl = res.following ? t('card.following') : t('card.follow');
        followBtn.setAttribute('aria-label', lbl);
        followBtn.setAttribute('title', lbl);
        followBtn.replaceChildren(svgIcon(res.following ? 'user-check' : 'user-plus'));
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
    const citedExternalUrl = (post.external_urls || []).find((u) => isValidExternalUrl(u)) || '';
    const articleUrl = citedExternalUrl || originalUrl;
    const preferReaderOnClick = Boolean(articleUrl && (post.platform === 'rss' || citedExternalUrl));
    const originalLinkBadge = originalUrl
      ? el('a', {
          href: originalUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          className: 'card-icon-btn',
          'aria-label': preferReaderOnClick ? 'Read article (Cmd/Ctrl+click to open externally)' : t('card.actionSource'),
          title: preferReaderOnClick ? 'Read here · ⌘/Ctrl+click to open source' : t('card.actionSource'),
        }, [svgIcon('external')])
      : null;
    if (originalLinkBadge && preferReaderOnClick) {
      originalLinkBadge.addEventListener('click', (ev) => {
        if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) return;
        ev.preventDefault();
        openArticleReader(articleUrl, post);
      });
    }

    let originalHeaderBtn = null;
    if (hasOriginalDiff) {
      originalHeaderBtn = el('button', {
        type: 'button',
        className: 'card-icon-btn',
        'aria-label': t('card.actionOriginal', { lang: post.detected_language || '' }),
        title: t('card.actionOriginal', { lang: post.detected_language || '' }),
        'aria-pressed': 'false',
      }, [svgIcon('translate')]);
    }

    const relTime = formatRelativeTime(post.created_at);
    const timeEl = relTime
      ? el('time', {
          className: 'post-time',
          datetime: post.created_at || '',
          textContent: relTime,
          title: post.created_at || '',
        })
      : null;

    const readTimeEl = readMins >= 1
      ? el('span', { className: 'read-time-pill', textContent: `${readMins} min read` })
      : null;

    let topicKickerEl = null;
    if (post.topic) {
      topicKickerEl = el('button', {
        type: 'button',
        className: 'post-topic-kicker',
        textContent: post.topic,
        'aria-label': t('trends.filterAria', { topic: post.topic }),
        title: t('trends.filterAria', { topic: post.topic }),
      });
      topicKickerEl.addEventListener('click', () => {
        const searchInput = document.getElementById('feed-search-input');
        const clearBtn = document.getElementById('feed-search-clear');
        const clearFilterBtn = document.getElementById('feed-clear-filter-btn');
        const already = state.searchQuery.toLowerCase() === String(post.topic).toLowerCase();
        state.searchQuery = already ? '' : String(post.topic);
        if (searchInput) searchInput.value = state.searchQuery;
        if (clearBtn) clearBtn.hidden = !state.searchQuery;
        if (clearFilterBtn) clearFilterBtn.hidden = !state.searchQuery;
        loadFeed();
      });
    }

    const quietActions = el('span', { className: 'card-quiet-actions' }, [
      originalLinkBadge,
      hideForeverBtn,
    ]);

    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(post.platform),
        el('strong', { textContent: post.author }),
        el('span', { className: 'author-handle', textContent: post.author_handle }),
        topicKickerEl,
        timeEl,
        readTimeEl,
        viewsEl,
        followBtn,
      ]),
      el('div', { className: 'language-block' }, [
        originalHeaderBtn,
        factBadge,
        quietActions,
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
        commentsBox.append(el('div', { className: 'post-comment' }, [cHead, renderLinks(cText, false, false)]));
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
      if (!requireSignedIn('Sign in to endorse posts.')) return;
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
      if (!requireSignedIn('Sign in to save bookmarks.')) return;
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
      if (!requireSignedIn('Sign in to add a Community Note.')) return;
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

    const toggleOriginalView = () => {
      showingOriginal = !showingOriginal;
      const nextBody = renderLinks(showingOriginal ? post.original_text : post.translated_text, hasLinkPreview);
      currentBody.replaceWith(nextBody);
      currentBody = nextBody;
      renderComments();
      const nextLbl = showingOriginal
        ? t('card.actionTranslated', { lang: post.target_language || '' })
        : t('card.actionOriginal', { lang: post.detected_language || '' });
      if (originalHeaderBtn) {
        originalHeaderBtn.classList.toggle('is-on', showingOriginal);
        originalHeaderBtn.setAttribute('aria-pressed', String(showingOriginal));
        originalHeaderBtn.setAttribute('aria-label', nextLbl);
        originalHeaderBtn.setAttribute('title', nextLbl);
      }
    };
    if (originalHeaderBtn) {
      originalHeaderBtn.addEventListener('click', toggleOriginalView);
    }

    const actionsWrap = el('div', { className: 'post-footer-wrap' }, [
      el('div', { className: 'post-footer post-footer--icons' }, [
        el('div', { className: 'icon-actions-row' }, [
          endorseBtn,
          bookmarkBtn,
          noteToggleBtn,
          moreBtn,
        ]),
      ]),
    ]);

    const bd = post.fact_breakdown || {};
    const groundedSources = Array.isArray(post.grounded_sources) ? post.grounded_sources.filter((s) => s && isValidExternalUrl(s.url)) : [];
    const groundedSourcesRow = groundedSources.length
      ? el('div', { className: 'breakdown-bars' }, [
          el('span', { className: 'breakdown-pill', textContent: 'Checked sources:' }),
          ...groundedSources.map((s) =>
            el('a', {
              className: 'breakdown-pill',
              href: s.url,
              target: '_blank',
              rel: 'noopener noreferrer',
              textContent: `${s.title || new URL(s.url).hostname} ↗`,
            })
          ),
        ])
      : null;
    const audit = el('details', { className: 'audit-details' }, [
      el('summary', {
        textContent: isGrounded
          ? t('card.factGroundedPrefix', { summary: post.fact_summary })
          : t('card.factCheckPrefix', { summary: post.fact_summary }),
      }),
      el('div', { className: 'audit-grid' }, [
        el('div', { className: 'breakdown-bars' }, [
          el('span', { className: 'breakdown-pill', textContent: `Citations ${bd.citation_support ?? 0}/45` }),
          el('span', { className: 'breakdown-pill', textContent: `Specificity ${bd.claim_specificity ?? 0}/27` }),
          el('span', { className: 'breakdown-pill', textContent: `Corroboration +${bd.corroboration_bonus ?? 0}` }),
          el('span', { className: 'breakdown-pill', textContent: `Sensationalism -${bd.sensationalism_penalty ?? 0}` }),
          el('span', { className: 'breakdown-pill', textContent: `Check: ${post.fact_engine || 'citation-heuristic'}` }),
          el('span', { className: 'breakdown-pill', textContent: `Translation: ${post.translation_engine}` }),
        ]),
        groundedSourcesRow,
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
      ? el('blockquote', { className: 'post-quote' }, [renderLinks(post.quoted_text, false, false)])
      : null;

    let bodySection = currentBody;
    if (isCollapsible) {
      const bodyWrap = el('div', { className: 'post-body-wrap is-collapsed' }, [currentBody]);
      const expandBtn = el('button', {
        type: 'button',
        className: 'continue-reading-btn',
        textContent: t('card.continueReading'),
        'aria-expanded': 'false',
      });
      expandBtn.addEventListener('click', () => {
        const collapsed = bodyWrap.classList.toggle('is-collapsed');
        expandBtn.textContent = collapsed ? t('card.continueReading') : t('card.showLess');
        expandBtn.setAttribute('aria-expanded', String(!collapsed));
      });
      bodyWrap.append(expandBtn);
      bodySection = bodyWrap;
    }

    let leadEyebrow = null;
    if (isLead) {
      const totalSources = 1 + Number(post.duplicate_count || 0) + (post.suppressed_platforms || []).length;
      const eyebrowText =
        totalSources > 1
          ? t('card.leadCrossNetwork', { count: totalSources })
          : t('card.leadTopSignal');
      leadEyebrow = el('div', { className: 'lead-eyebrow', textContent: eyebrowText });
    }

    const altSources = Array.isArray(post.alternate_sources) ? post.alternate_sources : [];
    let anglesDrawer = null;
    let anglesToggleBtn = null;
    if (altSources.length > 0) {
      anglesToggleBtn = el('button', {
        type: 'button',
        className: 'angles-pill-btn',
        'aria-expanded': 'false',
        textContent: `◎ ${altSources.length + 1} perspectives`,
      });
      anglesDrawer = el('div', { className: 'angles-drawer', hidden: true }, [
        el('div', { className: 'angles-drawer__title', textContent: `Cross-source coverage (${altSources.length + 1} outlets)` }),
        ...altSources.map((src) =>
          el('div', { className: 'angle-item' }, [
            el('div', { className: 'angle-item__head' }, [
              el('span', { className: 'angle-item__author' }, [
                platformLogo(src.platform),
                el('span', { textContent: src.author || src.author_handle || src.platform }),
              ]),
              isValidExternalUrl(src.url)
                ? el('a', {
                    className: 'story-source-chip',
                    href: src.url,
                    target: '_blank',
                    rel: 'noopener noreferrer',
                    textContent: 'Open ↗',
                  })
                : null,
            ]),
            el('p', { className: 'angle-item__text', textContent: src.text }),
          ])
        ),
      ]);
      anglesToggleBtn.addEventListener('click', () => {
        const nextOpen = anglesDrawer.hidden;
        anglesDrawer.hidden = !nextOpen;
        anglesToggleBtn.classList.toggle('is-open', nextOpen);
        anglesToggleBtn.setAttribute('aria-expanded', String(nextOpen));
      });
    }

    const mediaBlock = media(post);
    const likesNum = Number(post.engagement?.likes || 0);
    const repliesNum = Number(post.engagement?.replies || 0);
    let sourceStrip = null;
    if (likesNum >= 20 || repliesNum >= 10 || anglesToggleBtn) {
      const stripChildren = [];
      if (anglesToggleBtn) {
        stripChildren.push(anglesToggleBtn);
      }
      if (likesNum >= 20) {
        stripChildren.push(el('span', { className: 'story-meta-stat', textContent: `${formatCompactViews(likesNum)} pts` }));
      }
      if (repliesNum >= 10) {
        stripChildren.push(el('span', { className: 'story-meta-stat', textContent: `${formatCompactViews(repliesNum)} comments` }));
      }
      if (stripChildren.length) {
        sourceStrip = el('div', { className: 'story-source-strip' }, stripChildren);
      }
    }

    const visualFirst = !isLead && formatKind === 'visual' && activeTextForMeta.trim().length <= 150 && mediaBlock;
    const cardClasses = [
      'post-card',
      isLead ? 'post-card--lead' : `post-card--${formatKind}`,
    ].join(' ');

    const card = el('article', { className: cardClasses, 'data-post-id': post.id }, [
      leadEyebrow,
      head,
      visualFirst ? mediaBlock : bodySection,
      visualFirst ? bodySection : mediaBlock,
      quoteBlock,
      sourceStrip,
      anglesDrawer,
      commentsBox,
      notesBox,
      noteForm,
      actionsWrap,
      audit,
    ]);
    if (articleUrl) {
      card._openReader = () => openArticleReader(articleUrl, post);
    }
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
  const strip = document.getElementById('feed-swipe-strip');
  const tabs = document.querySelectorAll('[data-feed-tab]');
  const lensBtns = document.querySelectorAll('[data-lens]');
  const moreBtn = document.getElementById('feed-more-views-btn');
  const extraTabs = document.querySelectorAll('.tab-btn--extra');
  const panels = {
    'for-you': document.getElementById('panel-original'),
    saved: document.getElementById('panel-saved'),
    sleeping: document.getElementById('panel-sleeping'),
    duplicates: document.getElementById('panel-duplicates'),
    noise: document.getElementById('panel-noise'),
  };

  const activateView = (targetTab, targetLens = 'all') => {
    state.activeTab = targetTab;
    state.activeLens = targetLens;

    for (const tabBtn of tabs) {
      const isTabActive = tabBtn.getAttribute('data-feed-tab') === targetTab && targetLens === 'all';
      tabBtn.classList.toggle('is-active', isTabActive);
      tabBtn.setAttribute('aria-selected', String(isTabActive));
      if (isTabActive) tabBtn.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
    }
    for (const lb of lensBtns) {
      const isLensActive = targetTab === 'for-you' && lb.getAttribute('data-lens') === targetLens;
      lb.classList.toggle('is-active', isLensActive);
      lb.setAttribute('aria-pressed', String(isLensActive));
      if (isLensActive) lb.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
    }
    for (const [k, panel] of Object.entries(panels)) {
      if (panel) panel.hidden = k !== targetTab;
    }
    if (targetTab === 'for-you' && state.lastResult) {
      renderPostList(
        panels['for-you'],
        state.lastResult.original_posts || [],
        targetLens === 'all'
          ? 'No unseen posts right now — refresh or swipe to Saved.'
          : 'No posts match this view right now — swipe back to For You.',
        true
      );
    }
  };
  window._activateFeedView = activateView;

  for (const tab of tabs) {
    tab.addEventListener('click', () => {
      activateView(tab.getAttribute('data-feed-tab'), 'all');
    });
  }
  for (const lb of lensBtns) {
    lb.addEventListener('click', () => {
      const lens = lb.getAttribute('data-lens') || 'all';
      const nextLens = state.activeTab === 'for-you' && state.activeLens === lens ? 'all' : lens;
      activateView('for-you', nextLens);
    });
  }

  moreBtn?.addEventListener('click', () => {
    const expanded = moreBtn.getAttribute('aria-expanded') === 'true';
    const next = !expanded;
    moreBtn.setAttribute('aria-expanded', String(next));
    moreBtn.classList.toggle('is-active', next);
    for (const elBtn of extraTabs) elBtn.hidden = !next;
    if (next && strip) {
      strip.scrollTo({ left: strip.scrollWidth, behavior: 'smooth' });
    }
  });

  // Left / right horizontal touch-swipe navigation across primary views
  const swipeOrder = [
    { tab: 'for-you', lens: 'all' },
    { tab: 'saved', lens: 'all' },
    { tab: 'for-you', lens: 'video' },
    { tab: 'for-you', lens: 'visual' },
    { tab: 'for-you', lens: 'deep' },
  ];
  const mainEl = document.getElementById('main-content');
  if (mainEl) {
    let sx = 0;
    let sy = 0;
    let tracking = false;
    mainEl.addEventListener(
      'touchstart',
      (e) => {
        if (e.touches.length !== 1) return;
        if (e.target.closest('input, textarea, select, dialog, .view-tabs')) return;
        sx = e.touches[0].clientX;
        sy = e.touches[0].clientY;
        tracking = true;
      },
      { passive: true }
    );
    mainEl.addEventListener(
      'touchend',
      (e) => {
        if (!tracking || !e.changedTouches.length) return;
        tracking = false;
        const dx = e.changedTouches[0].clientX - sx;
        const dy = e.changedTouches[0].clientY - sy;
        if (Math.abs(dx) < 68 || Math.abs(dx) < Math.abs(dy) * 1.75) return;
        const curIdx = Math.max(
          0,
          swipeOrder.findIndex((v) => v.tab === state.activeTab && v.lens === state.activeLens)
        );
        const nextIdx = dx < 0 ? Math.min(swipeOrder.length - 1, curIdx + 1) : Math.max(0, curIdx - 1);
        if (nextIdx !== curIdx) {
          activateView(swipeOrder[nextIdx].tab, swipeOrder[nextIdx].lens);
        }
      },
      { passive: true }
    );
  }
}

const STORAGE_COMPOSE_DRAFT = 'samvad_compose_draft';
const STORAGE_COMPOSE_IDENTITY = 'samvad_compose_identity';

async function compressComposeImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Could not read image'));
    reader.onload = () => {
      const rawDataUrl = String(reader.result || '');
      // Preserve untouched original file bytes and full resolution when already within server limit
      if (rawDataUrl.length <= 1_350_000) {
        resolve(rawDataUrl);
        return;
      }
      const img = new Image();
      img.onerror = () => reject(new Error('Invalid image file'));
      img.onload = () => {
        const maxSide = 2560;
        let { width, height } = img;
        if (width > maxSide || height > maxSide) {
          const ratio = Math.min(maxSide / width, maxSide / height);
          width = Math.max(1, Math.round(width * ratio));
          height = Math.max(1, Math.round(height * ratio));
        }
        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          resolve(rawDataUrl);
          return;
        }
        ctx.drawImage(img, 0, 0, width, height);
        let out = canvas.toDataURL('image/webp', 0.92);
        if (!out.startsWith('data:image/webp')) {
          out = canvas.toDataURL('image/jpeg', 0.92);
        }
        resolve(out);
      };
      img.src = rawDataUrl;
    };
    reader.readAsDataURL(file);
  });
}

function setupCompose() {
  const dialog = document.getElementById('compose-dialog');
  const form = document.getElementById('compose-form');
  const feedback = document.getElementById('compose-feedback');
  if (!dialog || !form) return;

  // Progressive Popover polyfill only when unsupported
  if (!Object.hasOwn(HTMLElement.prototype, 'popover')) {
    import('https://unpkg.com/@oddbird/popover-polyfill@latest/dist/popover.min.js').catch(() => {});
  }

  const authorInput = document.getElementById('compose-author');
  const handleInput = document.getElementById('compose-handle');
  const authorDisplay = document.getElementById('compose-author-display');
  const handleDisplay = document.getElementById('compose-handle-display');
  const identityToggle = document.getElementById('compose-identity-toggle');
  const identityPanel = document.getElementById('compose-identity-panel');

  const avatarImg = document.getElementById('compose-avatar-img');
  const avatarFallback = document.getElementById('compose-avatar-fallback');
  const miniAvatarImg = document.getElementById('compose-avatar-mini-img');
  const miniAvatarFallback = document.getElementById('compose-avatar-mini-fallback');

  const topicChip = document.getElementById('compose-topic-chip');
  const topicLabel = document.getElementById('compose-topic-label');
  const topicEditor = document.getElementById('compose-topic-editor');
  const topicInput = document.getElementById('compose-topic');
  const topicClear = document.getElementById('compose-topic-clear');

  const headlineWrap = document.getElementById('compose-headline-wrap');
  const headlineInput = document.getElementById('compose-headline');
  const headlineClose = document.getElementById('compose-headline-close');

  const textInput = document.getElementById('compose-text');
  const dropzone = document.getElementById('compose-dropzone');

  const mediaTray = document.getElementById('compose-media-tray');
  const mediaGrid = document.getElementById('compose-media-grid');
  const mediaCount = document.getElementById('compose-media-count');
  const photoInput = document.getElementById('compose-photo-input');
  const imageUrlRow = document.getElementById('compose-image-url-row');
  const imageUrlInput = document.getElementById('compose-image');
  const imageUrlAdd = document.getElementById('compose-image-url-add');
  const imageUrlCancel = document.getElementById('compose-image-url-cancel');
  const mediaPickMore = document.getElementById('compose-media-pick-more');
  const mediaUrlToggle = document.getElementById('compose-media-url-toggle');

  const sourceWrap = document.getElementById('compose-source-wrap');
  const sourceInput = document.getElementById('compose-source');
  const sourceHost = document.getElementById('compose-source-host');
  const sourceClose = document.getElementById('compose-source-close');

  const quoteWrap = document.getElementById('compose-quote-wrap');
  const quoteInput = document.getElementById('compose-quote');
  const quoteClose = document.getElementById('compose-quote-close');

  const toolPhoto = document.getElementById('compose-tool-photo');
  const toolPhotoBadge = document.getElementById('compose-tool-photo-badge');
  const toolSource = document.getElementById('compose-tool-source');
  const toolHeadline = document.getElementById('compose-tool-headline');
  const toolQuote = document.getElementById('compose-tool-quote');
  const toolThread = document.getElementById('compose-tool-thread');
  const toolbar = dialog.querySelector('[role="toolbar"]');

  const threadList = document.getElementById('compose-thread-list');
  const addThreadRow = document.getElementById('compose-add-thread-row');
  const addThreadBtn = document.getElementById('compose-add-thread-btn');

  const signalChip = document.getElementById('compose-signal-chip');
  const signalText = document.getElementById('compose-signal-text');
  const charCount = document.getElementById('compose-char-count');

  const optionsBtn = document.getElementById('compose-options-btn');
  const optionsPopover = document.getElementById('compose-options-popover');
  const languageSelect = document.getElementById('compose-language');
  const optEditIdentity = document.getElementById('compose-opt-edit-identity');

  const draftBtn = document.getElementById('compose-draft-btn');
  const draftDot = document.getElementById('compose-draft-dot');
  const draftPopover = document.getElementById('compose-drafts-popover');
  const draftPreview = document.getElementById('compose-draft-preview');
  const draftStatus = document.getElementById('compose-draft-status');
  const draftSaveBtn = document.getElementById('compose-draft-save');
  const draftRestoreBtn = document.getElementById('compose-draft-restore');
  const draftDiscardBtn = document.getElementById('compose-draft-discard');

  const composeState = {
    images: [],
    threadParts: [],
  };
  let draftTimer = null;

  // Populate post language options once
  if (languageSelect && languageSelect.options.length <= 1) {
    for (const [code, label] of Object.entries(LANGS)) {
      languageSelect.append(el('option', { value: code, textContent: label }));
    }
  }

  const syncAvatarAndIdentity = () => {
    const name = (authorInput?.value || '').trim() || 'Samvad Member';
    let handle = (handleInput?.value || '').trim() || '@member';
    if (!handle.startsWith('@')) handle = `@${handle}`;
    if (authorDisplay) authorDisplay.textContent = name;
    if (handleDisplay) handleDisplay.textContent = handle;
    const initial = name.charAt(0).toUpperCase() || 'S';
    const pic = state.prefs.profileImage || '';
    for (const [imgEl, fbEl] of [[avatarImg, avatarFallback], [miniAvatarImg, miniAvatarFallback]]) {
      if (!imgEl || !fbEl) continue;
      if (pic) {
        imgEl.src = pic;
        imgEl.hidden = false;
        fbEl.hidden = true;
      } else {
        imgEl.removeAttribute('src');
        imgEl.hidden = true;
        fbEl.textContent = initial;
        fbEl.hidden = false;
      }
    }
  };

  const loadSavedIdentity = () => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_COMPOSE_IDENTITY) || '{}');
      if (saved.author && authorInput) authorInput.value = saved.author;
      if (saved.handle && handleInput) handleInput.value = saved.handle;
    } catch {
      // Ignore storage errors
    }
    syncAvatarAndIdentity();
  };

  const persistIdentity = () => {
    syncAvatarAndIdentity();
    try {
      localStorage.setItem(STORAGE_COMPOSE_IDENTITY, JSON.stringify({
        author: (authorInput?.value || '').trim() || 'Samvad Member',
        handle: (handleInput?.value || '').trim() || '@member',
      }));
    } catch {
      // Ignore storage errors
    }
  };

  authorInput?.addEventListener('input', persistIdentity);
  handleInput?.addEventListener('input', persistIdentity);

  const toggleIdentityPanel = (forceOpen) => {
    if (!identityPanel || !identityToggle) return;
    const next = typeof forceOpen === 'boolean' ? forceOpen : identityPanel.hidden;
    identityPanel.hidden = !next;
    identityToggle.setAttribute('aria-expanded', String(next));
    if (next) authorInput?.focus();
  };
  identityToggle?.addEventListener('click', () => toggleIdentityPanel());
  optEditIdentity?.addEventListener('click', () => {
    if (optionsPopover?.matches(':popover-open')) optionsPopover.hidePopover?.();
    toggleIdentityPanel(true);
  });

  // Topic pill UX
  const syncTopicUi = () => {
    const val = (topicInput?.value || '').trim().replace(/^#/, '');
    if (topicLabel) topicLabel.textContent = val || '+ Topic';
    topicChip?.classList.toggle('has-topic', Boolean(val));
  };
  const openTopicEditor = () => {
    if (!topicEditor || !topicChip) return;
    topicChip.hidden = true;
    topicChip.setAttribute('aria-expanded', 'true');
    topicEditor.hidden = false;
    topicInput?.focus();
    topicInput?.select();
  };
  const closeTopicEditor = () => {
    if (!topicEditor || !topicChip) return;
    topicEditor.hidden = true;
    topicChip.hidden = false;
    topicChip.setAttribute('aria-expanded', 'false');
    syncTopicUi();
  };
  topicChip?.addEventListener('click', openTopicEditor);
  topicInput?.addEventListener('blur', () => {
    setTimeout(() => {
      if (document.activeElement !== topicClear) closeTopicEditor();
    }, 120);
  });
  topicInput?.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      closeTopicEditor();
      textInput?.focus();
    } else if (e.key === 'Escape') {
      e.stopPropagation();
      closeTopicEditor();
    }
  });
  topicClear?.addEventListener('click', () => {
    if (topicInput) topicInput.value = '';
    closeTopicEditor();
    scheduleDraftSave();
  });

  // Auto-grow fallback ONLY when field-sizing: content is unsupported
  const syncGrowable = (ta) => {
    if (!ta || CSS.supports('field-sizing', 'content')) return;
    const wrap = ta.closest('.growable-textarea');
    if (wrap) wrap.dataset.replicatedValue = ta.value;
  };

  // Live signal readiness & character counter
  const updateSignalReadiness = () => {
    const body = (textInput?.value || '').trim();
    const head = (headlineInput?.value || '').trim();
    const src = (sourceInput?.value || '').trim();
    const hasInlineUrl = /https?:\/\/[^\s<>'")]+/i.test(body);
    const hasValidSrc = isValidExternalUrl(src);

    if (sourceHost) {
      if (hasValidSrc) {
        try {
          sourceHost.textContent = new URL(src).hostname.replace(/^www\./i, '');
          sourceHost.hidden = false;
        } catch {
          sourceHost.hidden = true;
        }
      } else {
        sourceHost.hidden = true;
      }
    }

    if (signalChip && signalText) {
      signalChip.classList.remove('is-good', 'is-cited');
      if (hasValidSrc || hasInlineUrl) {
        signalChip.classList.add('is-cited');
        signalText.textContent = 'Source linked';
        signalChip.hidden = false;
      } else {
        signalText.textContent = '';
        signalChip.hidden = true;
      }
    }

    if (charCount) {
      const len = (textInput?.value || '').length;
      charCount.hidden = len < 240;
      charCount.textContent = `${len} / 1400`;
      charCount.classList.toggle('is-warn', len >= 1150 && len < 1350);
      charCount.classList.toggle('is-limit', len >= 1350);
    }

    addThreadRow?.classList.toggle('is-ready', body.length > 0 || composeState.threadParts.length > 0);
  };

  // Media tray rendering & file handling
  const renderMediaTray = () => {
    const count = composeState.images.length;
    if (toolPhotoBadge) {
      toolPhotoBadge.textContent = String(count);
      toolPhotoBadge.hidden = count === 0;
    }
    toolPhoto?.classList.toggle('has-value', count > 0);
    if (mediaCount) mediaCount.textContent = `${count} / 4 photos`;
    if (mediaPickMore) mediaPickMore.hidden = count >= 4;
    if (mediaUrlToggle) mediaUrlToggle.hidden = count >= 4;

    if (mediaGrid) {
      mediaGrid.replaceChildren();
      composeState.images.forEach((url, idx) => {
        const thumb = el('div', { className: 'compose-media-thumb' }, [
          el('img', { src: url, alt: `Attached photo ${idx + 1}` }),
          (() => {
            const rm = el('button', {
              type: 'button',
              className: 'compose-media-thumb__remove',
              'aria-label': `Remove photo ${idx + 1}`,
              textContent: '✕',
            });
            rm.addEventListener('click', () => {
              composeState.images.splice(idx, 1);
              renderMediaTray();
              if (!composeState.images.length && imageUrlRow?.hidden && mediaTray) {
                mediaTray.hidden = true;
              }
              scheduleDraftSave();
            });
            return rm;
          })(),
        ]);
        mediaGrid.append(thumb);
      });
    }
    if (mediaTray && count > 0) mediaTray.hidden = false;
  };

  const addImageFiles = async (fileList) => {
    const files = Array.from(fileList || []).filter((f) => f.type.startsWith('image/'));
    if (!files.length) return;
    for (const file of files) {
      if (composeState.images.length >= 4) break;
      try {
        const dataUrl = await compressComposeImage(file);
        if (dataUrl && !composeState.images.includes(dataUrl)) {
          composeState.images.push(dataUrl);
        }
      } catch {
        feedback.textContent = 'One of the selected images could not be processed.';
      }
    }
    renderMediaTray();
    scheduleDraftSave();
  };

  toolPhoto?.addEventListener('click', () => {
    if (composeState.images.length === 0 && mediaTray?.hidden) {
      mediaTray.hidden = false;
      photoInput?.click();
    } else if (mediaTray) {
      mediaTray.hidden = !mediaTray.hidden;
    }
  });
  mediaPickMore?.addEventListener('click', () => photoInput?.click());
  photoInput?.addEventListener('change', async () => {
    await addImageFiles(photoInput.files);
    photoInput.value = '';
    if (!composeState.images.length && imageUrlRow?.hidden && mediaTray) {
      // Keep tray visible briefly so user can also choose "Image URL"
      mediaTray.hidden = false;
    }
  });
  mediaUrlToggle?.addEventListener('click', () => {
    if (!imageUrlRow) return;
    imageUrlRow.hidden = false;
    imageUrlInput?.focus();
  });
  imageUrlCancel?.addEventListener('click', () => {
    if (imageUrlInput) imageUrlInput.value = '';
    if (imageUrlRow) imageUrlRow.hidden = true;
    if (!composeState.images.length && mediaTray) mediaTray.hidden = true;
  });
  const commitImageUrl = () => {
    const raw = (imageUrlInput?.value || '').trim();
    if (!raw) return;
    if (!isValidExternalUrl(raw)) {
      feedback.textContent = 'Image URL must start with http:// or https://.';
      return;
    }
    if (composeState.images.length < 4 && !composeState.images.includes(raw)) {
      composeState.images.push(raw);
    }
    if (imageUrlInput) imageUrlInput.value = '';
    if (imageUrlRow) imageUrlRow.hidden = true;
    feedback.textContent = '';
    renderMediaTray();
    scheduleDraftSave();
  };
  imageUrlAdd?.addEventListener('click', commitImageUrl);
  imageUrlInput?.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      commitImageUrl();
    }
  });

  // Drag & drop or paste images directly into composer
  dropzone?.addEventListener('dragover', (e) => {
    if (e.dataTransfer?.types?.includes('Files')) {
      e.preventDefault();
      dropzone.classList.add('is-drag-over');
    }
  });
  dropzone?.addEventListener('dragleave', () => dropzone.classList.remove('is-drag-over'));
  dropzone?.addEventListener('drop', async (e) => {
    dropzone.classList.remove('is-drag-over');
    if (e.dataTransfer?.files?.length) {
      e.preventDefault();
      await addImageFiles(e.dataTransfer.files);
    }
  });
  textInput?.addEventListener('paste', async (e) => {
    const items = Array.from(e.clipboardData?.items || []);
    const imgFiles = items
      .filter((it) => it.kind === 'file' && it.type.startsWith('image/'))
      .map((it) => it.getAsFile())
      .filter(Boolean);
    if (imgFiles.length) {
      e.preventDefault();
      await addImageFiles(imgFiles);
    }
  });

  // Toggle drawers (Headline, Primary Source, Quote)
  const setHeadlineOpen = (open) => {
    if (!headlineWrap || !toolHeadline) return;
    headlineWrap.hidden = !open;
    toolHeadline.setAttribute('aria-pressed', String(open));
    if (open) headlineInput?.focus();
  };
  toolHeadline?.addEventListener('click', () => setHeadlineOpen(headlineWrap?.hidden));
  headlineClose?.addEventListener('click', () => {
    if (headlineInput) headlineInput.value = '';
    setHeadlineOpen(false);
    updateSignalReadiness();
    scheduleDraftSave();
  });
  headlineInput?.addEventListener('keydown', (e) => {
    if (!e.isComposing && e.key === 'Enter') {
      e.preventDefault();
      textInput?.focus();
    }
  });

  const setSourceOpen = (open) => {
    if (!sourceWrap || !toolSource) return;
    sourceWrap.hidden = !open;
    toolSource.setAttribute('aria-pressed', String(open));
    if (open) sourceInput?.focus();
  };
  toolSource?.addEventListener('click', () => setSourceOpen(sourceWrap?.hidden));
  sourceClose?.addEventListener('click', () => {
    if (sourceInput) sourceInput.value = '';
    setSourceOpen(false);
    updateSignalReadiness();
    scheduleDraftSave();
  });

  const setQuoteOpen = (open) => {
    if (!quoteWrap || !toolQuote) return;
    quoteWrap.hidden = !open;
    toolQuote.setAttribute('aria-pressed', String(open));
    if (open) quoteInput?.focus();
  };
  toolQuote?.addEventListener('click', () => setQuoteOpen(quoteWrap?.hidden));
  quoteClose?.addEventListener('click', () => {
    if (quoteInput) quoteInput.value = '';
    setQuoteOpen(false);
    scheduleDraftSave();
  });

  // Thread continuation rendering
  const renderThreadParts = (focusIndex = -1) => {
    if (!threadList) return;
    threadList.replaceChildren();
    const pic = state.prefs.profileImage || '';
    const initial = ((authorInput?.value || 'S').trim().charAt(0) || 'S').toUpperCase();

    composeState.threadParts.forEach((val, idx) => {
      const av = el('div', { className: 'compose-avatar' });
      if (pic) {
        av.append(el('img', { src: pic, alt: '' }));
      } else {
        av.append(el('span', { textContent: initial }));
      }
      const rail = el('div', { className: 'compose-rail', 'aria-hidden': 'true' }, [
        av,
        el('span', { className: 'compose-spine' }),
      ]);

      const ta = el('textarea', {
        className: 'compose-thread-textarea',
        rows: 2,
        maxlength: 1000,
        placeholder: 'Continue your thought…',
        'aria-label': `Thread part ${idx + 2}`,
      });
      ta.value = val;
      ta.addEventListener('input', () => {
        composeState.threadParts[idx] = ta.value;
        scheduleDraftSave();
      });

      const rmBtn = el('button', {
        type: 'button',
        className: 'compose-inline-x',
        'aria-label': `Remove thread part ${idx + 2}`,
        textContent: '✕',
      });
      rmBtn.addEventListener('click', () => {
        composeState.threadParts.splice(idx, 1);
        renderThreadParts();
        updateSignalReadiness();
        scheduleDraftSave();
      });

      const body = el('div', { className: 'compose-thread-item__body' }, [
        el('div', { className: 'compose-thread-item__head' }, [
          el('span', { className: 'compose-thread-item__label', textContent: `Part ${idx + 2}` }),
          rmBtn,
        ]),
        ta,
      ]);

      threadList.append(el('div', { className: 'compose-thread-item' }, [rail, body]));
      if (idx === focusIndex) {
        setTimeout(() => ta.focus(), 0);
      }
    });

    if (addThreadRow) {
      addThreadRow.hidden = composeState.threadParts.length >= 6;
    }
    toolThread?.classList.toggle('has-value', composeState.threadParts.length > 0);
  };

  const addThreadPart = () => {
    if (composeState.threadParts.length >= 6) return;
    composeState.threadParts.push('');
    renderThreadParts(composeState.threadParts.length - 1);
    updateSignalReadiness();
  };
  toolThread?.addEventListener('click', addThreadPart);
  addThreadBtn?.addEventListener('click', addThreadPart);

  // Roving tabindex fallback ONLY when native focusgroup is unsupported
  if (toolbar && !('focusGroup' in HTMLElement.prototype)) {
    const items = Array.from(toolbar.querySelectorAll('button'));
    items.forEach((b, i) => { b.tabIndex = i ? -1 : 0; });
    toolbar.addEventListener('focusin', ({ target }) => {
      if (items.includes(target)) {
        items.forEach((b) => { b.tabIndex = b === target ? 0 : -1; });
      }
    });
    toolbar.addEventListener('keydown', (e) => {
      const idx = items.indexOf(document.activeElement);
      if (idx < 0) return;
      const rtl = getComputedStyle(toolbar).direction === 'rtl';
      let next = -1;
      if (e.key === 'ArrowRight') next = (idx + (rtl ? -1 : 1) + items.length) % items.length;
      else if (e.key === 'ArrowLeft') next = (idx + (rtl ? 1 : -1) + items.length) % items.length;
      else if (e.key === 'Home') next = 0;
      else if (e.key === 'End') next = items.length - 1;
      if (next >= 0) {
        e.preventDefault();
        items[next].focus();
      }
    });
  }

  // Anchor positioning JS fallback ONLY when CSS position-area is unsupported
  const wirePopoverPositionFallback = (pop, trigger, preferAbove) => {
    if (!pop || !trigger) return;
    pop.addEventListener('toggle', ({ newState }) => {
      if (newState !== 'open' || CSS.supports('position-area', 'block-start')) return;
      const tRect = trigger.getBoundingClientRect();
      const pRect = pop.getBoundingClientRect();
      const top = preferAbove && tRect.top - pRect.height - 8 >= 8
        ? tRect.top - pRect.height - 8
        : Math.min(tRect.bottom + 8, window.innerHeight - pRect.height - 8);
      const left = preferAbove
        ? Math.max(8, Math.min(tRect.left, window.innerWidth - pRect.width - 8))
        : Math.max(8, Math.min(tRect.right - pRect.width, window.innerWidth - pRect.width - 8));
      pop.style.top = `${Math.max(8, top)}px`;
      pop.style.left = `${left}px`;
    });
  };
  wirePopoverPositionFallback(optionsPopover, optionsBtn, true);
  wirePopoverPositionFallback(draftPopover, draftBtn, false);

  // Draft persistence (localStorage, excludes oversized base64 images)
  const readDraft = () => {
    try {
      const raw = localStorage.getItem(STORAGE_COMPOSE_DRAFT);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  };
  const collectDraft = () => ({
    topic: (topicInput?.value || '').trim(),
    headline: (headlineInput?.value || '').trim(),
    text: (textInput?.value || ''),
    source_url: (sourceInput?.value || '').trim(),
    quoted_text: (quoteInput?.value || '').trim(),
    images: composeState.images.filter((u) => u.startsWith('http')),
    thread_parts: composeState.threadParts.filter((p) => p.trim()),
    language: languageSelect?.value || '',
    notes_policy: form.querySelector('input[name="notes_policy"]:checked')?.value || 'open',
    savedAt: Date.now(),
  });
  const hasDraftContent = (d) => Boolean(
    d && (d.text?.trim() || d.headline?.trim() || d.quoted_text?.trim() || d.source_url?.trim() || d.thread_parts?.length)
  );
  const refreshDraftUi = () => {
    const d = readDraft();
    const exists = hasDraftContent(d);
    if (draftDot) draftDot.hidden = !exists;
    if (draftRestoreBtn) draftRestoreBtn.hidden = !exists;
    if (draftDiscardBtn) draftDiscardBtn.hidden = !exists;
    if (draftPreview) {
      if (!exists) {
        draftPreview.textContent = 'No saved draft yet.';
      } else {
        const snippet = [d.headline, d.text].filter(Boolean).join(' — ').trim() || d.source_url || 'Untitled draft';
        draftPreview.textContent = snippet.slice(0, 140);
      }
    }
    if (draftStatus) {
      draftStatus.textContent = exists && d.savedAt
        ? `Saved ${formatRelativeTime(new Date(d.savedAt).toISOString()) || 'now'}`
        : 'Auto-saved locally';
    }
  };
  const saveDraftNow = () => {
    const d = collectDraft();
    if (!hasDraftContent(d)) return;
    try {
      localStorage.setItem(STORAGE_COMPOSE_DRAFT, JSON.stringify(d));
    } catch {
      // Ignore quota errors
    }
    refreshDraftUi();
  };
  const clearDraft = () => {
    try {
      localStorage.removeItem(STORAGE_COMPOSE_DRAFT);
    } catch {
      // Ignore
    }
    refreshDraftUi();
  };
  function scheduleDraftSave() {
    if (draftTimer) clearTimeout(draftTimer);
    draftTimer = setTimeout(saveDraftNow, 450);
  }
  const applyDraft = (d) => {
    if (!d) return;
    if (topicInput) topicInput.value = d.topic || '';
    syncTopicUi();
    if (headlineInput) headlineInput.value = d.headline || '';
    setHeadlineOpen(Boolean(d.headline));
    if (textInput) {
      textInput.value = d.text || '';
      syncGrowable(textInput);
    }
    if (sourceInput) sourceInput.value = d.source_url || '';
    setSourceOpen(Boolean(d.source_url));
    if (quoteInput) quoteInput.value = d.quoted_text || '';
    setQuoteOpen(Boolean(d.quoted_text));
    composeState.images = Array.isArray(d.images) ? d.images.slice(0, 4) : [];
    renderMediaTray();
    if (!composeState.images.length && mediaTray) mediaTray.hidden = true;
    composeState.threadParts = Array.isArray(d.thread_parts) ? d.thread_parts.slice(0, 6) : [];
    renderThreadParts();
    if (languageSelect) languageSelect.value = d.language || '';
    const policyRadio = form.querySelector(`input[name="notes_policy"][value="${d.notes_policy || 'open'}"]`);
    if (policyRadio) policyRadio.checked = true;
    updateSignalReadiness();
  };

  draftSaveBtn?.addEventListener('click', () => {
    saveDraftNow();
    if (draftPopover?.matches(':popover-open')) draftPopover.hidePopover?.();
  });
  draftRestoreBtn?.addEventListener('click', () => {
    applyDraft(readDraft());
    if (draftPopover?.matches(':popover-open')) draftPopover.hidePopover?.();
    textInput?.focus();
  });
  draftDiscardBtn?.addEventListener('click', () => {
    clearDraft();
    resetComposerFields();
    if (draftPopover?.matches(':popover-open')) draftPopover.hidePopover?.();
  });

  const resetComposerFields = () => {
    if (topicInput) topicInput.value = '';
    closeTopicEditor();
    if (headlineInput) headlineInput.value = '';
    setHeadlineOpen(false);
    if (textInput) {
      textInput.value = '';
      syncGrowable(textInput);
    }
    if (sourceInput) sourceInput.value = '';
    setSourceOpen(false);
    if (quoteInput) quoteInput.value = '';
    setQuoteOpen(false);
    if (imageUrlInput) imageUrlInput.value = '';
    if (imageUrlRow) imageUrlRow.hidden = true;
    composeState.images = [];
    renderMediaTray();
    if (mediaTray) mediaTray.hidden = true;
    composeState.threadParts = [];
    renderThreadParts();
    if (languageSelect) languageSelect.value = '';
    const openRadio = form.querySelector('input[name="notes_policy"][value="open"]');
    if (openRadio) openRadio.checked = true;
    updateSignalReadiness();
  };

  textInput?.addEventListener('input', () => {
    syncGrowable(textInput);
    updateSignalReadiness();
    scheduleDraftSave();
  });
  headlineInput?.addEventListener('input', () => {
    updateSignalReadiness();
    scheduleDraftSave();
  });
  sourceInput?.addEventListener('input', () => {
    updateSignalReadiness();
    scheduleDraftSave();
  });
  quoteInput?.addEventListener('input', scheduleDraftSave);
  languageSelect?.addEventListener('change', scheduleDraftSave);

  // IME-safe Cmd/Ctrl + Enter publish shortcut
  form.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  // Safari fallback for closedby="any" light dismiss
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const isOutside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener('pointerdown', (e) => { pressedOutside = isOutside(e); });
    dialog.addEventListener('pointerup', (e) => { if (pressedOutside && isOutside(e)) dialog.close(); });
  }

  const open = () => {
    feedback.textContent = '';
    feedback.classList.remove('is-ok');
    loadSavedIdentity();
    toggleIdentityPanel(false);
    refreshDraftUi();
    updateSignalReadiness();
    dialog.showModal();
    setTimeout(() => textInput?.focus(), 20);
  };

  document.getElementById('open-compose-btn')?.addEventListener('click', open);
  document.getElementById('close-compose-btn')?.addEventListener('click', () => dialog.close());
  document.getElementById('cancel-compose-btn')?.addEventListener('click', () => dialog.close());

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = document.getElementById('publish-post-btn');
    const bodyText = (textInput?.value || '').trim();
    if (bodyText.length < 8) {
      feedback.classList.remove('is-ok');
      feedback.textContent = 'Add a bit more detail (at least 8 characters) to publish.';
      textInput?.focus();
      return;
    }

    // Commit any typed image URL that wasn't clicked "Add" on yet
    const pendingImgUrl = (imageUrlInput?.value || '').trim();
    if (pendingImgUrl && isValidExternalUrl(pendingImgUrl) && composeState.images.length < 4 && !composeState.images.includes(pendingImgUrl)) {
      composeState.images.push(pendingImgUrl);
    }

    btn.disabled = true;
    feedback.textContent = 'Checking originality & publishing…';
    feedback.classList.remove('is-ok');

    try {
      const payload = {
        author: (authorInput?.value || '').trim() || 'Samvad Member',
        author_handle: (handleInput?.value || '').trim() || '@member',
        headline: (headlineInput?.value || '').trim() || null,
        topic: (topicInput?.value || '').trim().replace(/^#/, '') || null,
        text: bodyText,
        source_url: (sourceInput?.value || '').trim() || null,
        quoted_text: (quoteInput?.value || '').trim() || null,
        images: composeState.images,
        thread_parts: composeState.threadParts.map((p) => p.trim()).filter(Boolean),
        language: languageSelect?.value || null,
        notes_policy: form.querySelector('input[name="notes_policy"]:checked')?.value || 'open',
        target_language: state.prefs.targetLanguage,
      };
      const resp = await fetch('/api/posts/compose', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (resp.status === 401) {
        dialog.close();
        openAuthDialog('Sign in to publish original posts to Samvad.');
        return;
      }
      const body = await resp.json();
      if (!resp.ok) {
        feedback.textContent = body.detail || `Error HTTP ${resp.status}`;
        return;
      }
      feedback.classList.add('is-ok');
      const threadSuffix = body.thread_count ? ` · ${body.thread_count + 1}-part thread` : '';
      feedback.textContent = `Published (${body.fact_tier})${threadSuffix}`;
      clearDraft();
      resetComposerFields();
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
      const liveStatuses = state.lastResult?.connector_status || {};
      const connWarnings = [];
      for (const p of ['x', 'threads', 'facebook', 'instagram', 'bluesky', 'mastodon']) {
        const st = liveStatuses[p];
        if (st && st.status === 'error' && st.detail && (accounts[p]?.connected || connectorCapabilities[p]?.connected)) {
          connWarnings.push(`${p}: ${st.detail}`);
        }
      }
      if (msgEl && connWarnings.length && !msgEl.textContent) {
        msgEl.textContent = connWarnings[0];
      }
      if (Array.isArray(connectorCapabilities.global_sites)) {
        renderGlobalSiteToggles(connectorCapabilities.global_sites);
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
      if (!requireSignedIn('Sign in to connect your social accounts.')) return;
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
  for (const radio of dialog.querySelectorAll('input[name="reading_font"]')) {
    radio.addEventListener('change', () => {
      const curSize = dialog.querySelector('input[name="reading_size"]:checked')?.value || state.prefs.readingSize || 'md';
      applyReadingStyle(radio.value, curSize);
    });
  }
  for (const radio of dialog.querySelectorAll('input[name="reading_size"]')) {
    radio.addEventListener('change', () => {
      const curFont = dialog.querySelector('input[name="reading_font"]:checked')?.value || state.prefs.readingFont || 'sans';
      applyReadingStyle(curFont, radio.value);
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

function getAutoRefreshSeconds() {
  const p = state.prefs || DEFAULT_PREFS;
  if (p.autoRefresh === false) return 0;
  const secs = Number(p.autoRefreshSeconds ?? DEFAULT_AUTO_REFRESH_SECONDS);
  return Number.isFinite(secs) && secs > 0 ? secs : 0;
}

function syncAutoRefreshUI() {
  const secs = getAutoRefreshSeconds();
  const isLive = secs > 0;
  state.liveStream = isLive;

  const btn = document.getElementById('feed-autorefresh-btn');
  const lbl = document.getElementById('feed-autorefresh-label');
  const liveLogoBtn = document.getElementById('feed-live-toggle');
  const select = document.getElementById('auto-refresh-select');

  if (btn) {
    btn.classList.toggle('is-live', isLive);
    btn.setAttribute('aria-pressed', String(isLive));
    btn.title = isLive
      ? `Auto-refreshing every ${secs}s (click to pause)`
      : 'Auto-refresh paused (click to resume)';
  }
  if (lbl) {
    lbl.textContent = isLive ? `Auto · ${secs}s` : 'Auto · Off';
  }
  if (liveLogoBtn) {
    liveLogoBtn.classList.toggle('is-live', isLive);
  }
  if (select) {
    select.value = isLive ? String(secs) : '0';
  }
}

function scheduleAutoRefresh() {
  if (state.autoRefreshTimer) {
    clearInterval(state.autoRefreshTimer);
    state.autoRefreshTimer = null;
  }
  syncAutoRefreshUI();
  const secs = getAutoRefreshSeconds();
  if (secs > 0) {
    state.autoRefreshTimer = setInterval(() => {
      if (getAutoRefreshSeconds() > 0 && !document.hidden) {
        loadFeed({ background: true });
      }
    }, secs * 1000);
  }
}

function setupCustomSdkConnectorsUI() {
  const section = document.getElementById('sdk-connectors-section');
  if (!section || section.dataset.bound) return;
  section.dataset.bound = 'true';

  const listEl = document.getElementById('sdk-connectors-list');
  const countEl = document.getElementById('sdk-connectors-count');
  const statusEl = document.getElementById('sdk-status-msg');
  const kindSel = document.getElementById('sdk-kind-select');
  const inputEl = document.getElementById('sdk-input');
  const addBtn = document.getElementById('sdk-add-btn');

  const newScriptBtn = document.getElementById('sdk-new-script-btn');
  const importBtn = document.getElementById('sdk-import-btn');
  const importFile = document.getElementById('sdk-import-file');

  const editor = document.getElementById('sdk-script-editor');
  const nameInput = document.getElementById('sdk-script-name');
  const topicInput = document.getElementById('sdk-script-topic');
  const urlInput = document.getElementById('sdk-script-url');
  const codeArea = document.getElementById('sdk-script-code');
  const cancelScriptBtn = document.getElementById('sdk-script-cancel-btn');
  const testScriptBtn = document.getElementById('sdk-script-test-btn');
  const saveScriptBtn = document.getElementById('sdk-script-save-btn');

  let editingId = null;

  const setStatus = (msg) => {
    if (statusEl) statusEl.textContent = msg || '';
  };

  const renderList = () => {
    const items = loadCustomConnectors();
    if (countEl) countEl.textContent = String(items.length);
    if (!listEl) return;
    if (!items.length) {
      listEl.replaceChildren();
      return;
    }
    listEl.replaceChildren(
      ...items.map((conn) => {
        const chk = el('input', {
          type: 'checkbox',
          checked: conn.enabled !== false,
          'aria-label': `Toggle ${conn.name}`,
        });
        chk.addEventListener('change', () => {
          const all = loadCustomConnectors().map((c) => (c.id === conn.id ? { ...c, enabled: chk.checked } : c));
          saveCustomConnectors(all);
          invalidateConnectorCache(conn.id);
        });

        const editBtn = el('button', { type: 'button', className: 'compose-opt-link', textContent: 'Edit JS' });
        editBtn.addEventListener('click', () => {
          editingId = conn.id;
          if (nameInput) nameInput.value = conn.name || '';
          if (topicInput) topicInput.value = conn.topic || '';
          if (urlInput) urlInput.value = conn.feedUrl || '';
          if (codeArea) codeArea.value = conn.code || STARTER_CONNECTOR_CODE;
          if (editor) editor.hidden = false;
        });

        const exportBtn = el('button', { type: 'button', className: 'compose-opt-link', textContent: 'Export' });
        exportBtn.addEventListener('click', () => {
          const blob = new Blob([JSON.stringify(conn, null, 2)], { type: 'application/json' });
          const dl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = dl;
          a.download = `${(conn.name || 'samvad-connector').toLowerCase().replace(/[^a-z0-9]+/g, '-')}.json`;
          a.click();
          setTimeout(() => URL.revokeObjectURL(dl), 1000);
        });

        const delBtn = el('button', { type: 'button', className: 'compose-opt-link', textContent: 'Remove' });
        delBtn.addEventListener('click', () => {
          const next = loadCustomConnectors().filter((c) => c.id !== conn.id);
          saveCustomConnectors(next);
          invalidateConnectorCache(conn.id);
          renderList();
          setStatus(`Removed ${conn.name}`);
        });

        let hostText = '';
        try {
          if (conn.feedUrl) hostText = new URL(conn.feedUrl).hostname.replace(/^www\./i, '');
        } catch {
          hostText = '';
        }

        return el('div', { className: 'sdk-connector-row' }, [
          el('div', { className: 'sdk-connector-meta' }, [
            chk,
            el('span', { className: 'sdk-kind-pill', textContent: conn.kind || 'sdk' }),
            el('strong', { textContent: conn.name }),
            hostText ? el('span', { className: 'story-meta-stat', textContent: hostText }) : null,
          ]),
          el('div', { className: 'sdk-connector-actions' }, [editBtn, exportBtn, delBtn]),
        ]);
      })
    );
  };

  addBtn?.addEventListener('click', async () => {
    const raw = (inputEl?.value || '').trim();
    const kind = kindSel?.value || 'auto';
    if (!raw) {
      setStatus('Enter a YouTube @handle, Substack name, podcast URL, or site address.');
      return;
    }
    addBtn.disabled = true;
    setStatus('Discovering feed & testing in sandbox…');
    try {
      const rec = await resolveAndAddConnector(raw, kind);
      const previewItems = await runConnectorInSandbox(rec);
      const existing = loadCustomConnectors();
      saveCustomConnectors([rec, ...existing]);
      invalidateConnectorCache();
      if (inputEl) inputEl.value = '';
      renderList();
      setStatus(`Added ${rec.name} (${rec.kind}) — pulled ${previewItems.length} item${previewItems.length === 1 ? '' : 's'} ✓`);
    } catch (err) {
      setStatus(`Could not add source: ${err.message}`);
    } finally {
      addBtn.disabled = false;
    }
  });

  newScriptBtn?.addEventListener('click', () => {
    editingId = null;
    if (nameInput) nameInput.value = '';
    if (topicInput) topicInput.value = '';
    if (urlInput) urlInput.value = '';
    if (codeArea) codeArea.value = STARTER_CONNECTOR_CODE;
    if (editor) editor.hidden = !editor.hidden;
  });

  cancelScriptBtn?.addEventListener('click', () => {
    editingId = null;
    if (editor) editor.hidden = true;
  });

  const draftFromEditor = () =>
    createConnectorRecord({
      id: editingId || undefined,
      name: nameInput?.value || 'Custom JS Source',
      kind: 'script',
      feedUrl: urlInput?.value || '',
      topic: topicInput?.value || 'Custom',
      code: codeArea?.value || STARTER_CONNECTOR_CODE,
      enabled: true,
    });

  testScriptBtn?.addEventListener('click', async () => {
    testScriptBtn.disabled = true;
    setStatus('Running JS connector inside isolated Web Worker…');
    try {
      const items = await runConnectorInSandbox(draftFromEditor());
      const firstTitle = items[0]?.text?.split('\n')[0]?.slice(0, 70) || '';
      setStatus(
        items.length
          ? `Sandbox OK: returned ${items.length} item${items.length === 1 ? '' : 's'} (e.g. "${firstTitle}")`
          : 'Sandbox ran cleanly with 0 items returned.'
      );
    } catch (err) {
      setStatus(`Sandbox error: ${err.message}`);
    } finally {
      testScriptBtn.disabled = false;
    }
  });

  saveScriptBtn?.addEventListener('click', async () => {
    const rec = draftFromEditor();
    if (!rec.name) {
      setStatus('Connector name is required.');
      return;
    }
    const existing = loadCustomConnectors();
    const updated = editingId
      ? existing.map((c) => (c.id === editingId ? rec : c))
      : [rec, ...existing];
    saveCustomConnectors(updated);
    invalidateConnectorCache();
    editingId = null;
    if (editor) editor.hidden = true;
    renderList();
    setStatus(`Saved JS connector "${rec.name}" ✓`);
  });

  importBtn?.addEventListener('click', () => importFile?.click());
  importFile?.addEventListener('change', async (ev) => {
    const f = ev.target.files?.[0];
    if (!f) return;
    try {
      const text = await f.text();
      const parsed = JSON.parse(text);
      const list = Array.isArray(parsed) ? parsed : [parsed];
      const imported = list
        .filter((x) => x && typeof x === 'object')
        .map((x) => createConnectorRecord(x));
      if (!imported.length) throw new Error('No valid connector definitions found');
      saveCustomConnectors([...imported, ...loadCustomConnectors()]);
      invalidateConnectorCache();
      renderList();
      setStatus(`Imported ${imported.length} connector${imported.length === 1 ? '' : 's'} ✓`);
    } catch (err) {
      setStatus(`Import failed: ${err.message}`);
    } finally {
      importFile.value = '';
    }
  });

  renderList();
}

function renderGlobalSiteToggles(sites) {
  if (!Array.isArray(sites) || !sites.length) return;
  state.globalSitesCatalog = sites;
  const container = document.getElementById('global-site-toggles');
  const countBadge = document.getElementById('global-sites-count');
  if (!container) return;

  const saved = Array.isArray(state.prefs.rssFeeds) ? new Set(state.prefs.rssFeeds) : null;
  const updateCountBadge = () => {
    if (!countBadge) return;
    const checked = container.querySelectorAll('input:checked').length;
    countBadge.textContent = checked === sites.length ? String(sites.length) : `${checked}/${sites.length}`;
  };

  container.replaceChildren(
    ...sites.map((site) => {
      const cb = el('input', {
        type: 'checkbox',
        value: site.url,
        checked: saved ? saved.has(site.url) : true,
      });
      cb.addEventListener('change', updateCountBadge);
      return el(
        'label',
        { className: 'chip-toggle', title: `${site.name} (${site.topic})` },
        [cb, el('span', { textContent: site.name })]
      );
    })
  );
  updateCountBadge();

  if (!container.dataset.actionsBound) {
    container.dataset.actionsBound = 'true';
    const applyPackTopics = (topicsSet) => {
      const urlToTopic = new Map(state.globalSitesCatalog.map((s) => [s.url, String(s.topic || '').toLowerCase()]));
      container.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
        const t = urlToTopic.get(cb.value) || '';
        cb.checked = topicsSet.has(t);
      });
      updateCountBadge();
    };
    document.getElementById('global-sites-all-btn')?.addEventListener('click', () => {
      container.querySelectorAll('input[type="checkbox"]').forEach((cb) => (cb.checked = true));
      updateCountBadge();
    });
    document.getElementById('global-sites-none-btn')?.addEventListener('click', () => {
      container.querySelectorAll('input[type="checkbox"]').forEach((cb) => (cb.checked = false));
      updateCountBadge();
    });
    for (const packBtn of document.querySelectorAll('[data-feed-pack]')) {
      packBtn.addEventListener('click', () => {
        const pack = packBtn.getAttribute('data-feed-pack');
        if (pack === 'tech') applyPackTopics(new Set(['tech', 'engineering']));
        else if (pack === 'world') applyPackTopics(new Set(['world', 'economics']));
        else if (pack === 'science') applyPackTopics(new Set(['science', 'space', 'ideas']));
      });
    }
    document.getElementById('copy-feed-preset-btn')?.addEventListener('click', async () => {
      const shareBtn = document.getElementById('copy-feed-preset-btn');
      const checkedSites = [...container.querySelectorAll('input:checked')].map((x) => x.value);
      const preset = {
        targetLanguage: state.prefs.targetLanguage,
        strictness: document.getElementById('strictness-select')?.value || state.prefs.strictness,
        minFactScore: Number(document.getElementById('min-fact-range')?.value ?? state.prefs.minFactScore ?? 0),
        platforms: [...document.querySelectorAll('#platform-toggles input:checked')].map((x) => x.value),
        rssFeeds: checkedSites.length < state.globalSitesCatalog.length ? checkedSites : null,
        autoRefreshSeconds: Number(document.getElementById('auto-refresh-select')?.value ?? 60),
      };
      try {
        const encoded = btoa(unescape(encodeURIComponent(JSON.stringify(preset))))
          .replace(/\+/g, '-')
          .replace(/\//g, '_')
          .replace(/=+$/g, '');
        const shareUrl = `${window.location.origin}${window.location.pathname}?feed=${encoded}`;
        await navigator.clipboard?.writeText(shareUrl);
        if (shareBtn) {
          shareBtn.textContent = 'Copied link ✓';
          setTimeout(() => (shareBtn.textContent = 'Copy shareable feed link'), 2200);
        }
      } catch {
        // Ignore clipboard errors on restricted contexts
      }
    });
  }
}

let activeReaderReqId = 0;
const STORAGE_HIGHLIGHTS = 'samvad_reader_highlights';

function loadReaderHighlightsMap() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_HIGHLIGHTS) || '{}');
  } catch {
    return {};
  }
}

function saveReaderHighlightsMap(map) {
  try {
    localStorage.setItem(STORAGE_HIGHLIGHTS, JSON.stringify(map));
  } catch {
    // Ignore storage quota errors
  }
}

function renderReaderArticle(article, showOriginal) {
  const body = document.getElementById('reader-body');
  const langToggleBtn = document.getElementById('reader-lang-toggle-btn');
  const copyHiBtn = document.getElementById('reader-copy-highlights-btn');
  if (!body) return;

  const title = !showOriginal && article.translated_title ? article.translated_title : article.title;
  const paragraphs = !showOriginal && article.translated_paragraphs?.length
    ? article.translated_paragraphs
    : (article.paragraphs || []);

  const articleKey = String(article.url || title || '');
  const highlightsMap = loadReaderHighlightsMap();
  const hiSet = new Set(Array.isArray(highlightsMap[articleKey]) ? highlightsMap[articleKey] : []);

  const syncCopyHighlightsBtn = () => {
    if (!copyHiBtn) return;
    copyHiBtn.hidden = hiSet.size === 0;
    copyHiBtn.textContent = `Copy highlights (${hiSet.size})`;
  };

  const nodes = [el('h2', { className: 'reader-title', textContent: title || 'Article' })];
  const metaParts = [article.byline, article.published_at ? formatRelativeTime(article.published_at) : '', paragraphs.length ? 'Click paragraph to highlight' : '']
    .filter(Boolean)
    .join(' · ');
  if (metaParts) {
    nodes.push(el('p', { className: 'reader-byline', textContent: metaParts }));
  }
  if (isValidExternalUrl(article.lead_image)) {
    nodes.push(el('img', { className: 'reader-hero-img', src: article.lead_image, alt: title || '' }));
  }
  if (paragraphs.length) {
    paragraphs.forEach((pText, idx) => {
      const pEl = el('p', {
        className: `reader-paragraph${hiSet.has(idx) ? ' is-highlighted' : ''}`,
        textContent: pText,
        tabindex: '0',
        role: 'button',
        'aria-pressed': String(hiSet.has(idx)),
      });
      const toggleHighlight = () => {
        if (hiSet.has(idx)) hiSet.delete(idx);
        else hiSet.add(idx);
        const on = hiSet.has(idx);
        pEl.classList.toggle('is-highlighted', on);
        pEl.setAttribute('aria-pressed', String(on));
        const nextMap = loadReaderHighlightsMap();
        if (hiSet.size) nextMap[articleKey] = [...hiSet].sort((a, b) => a - b);
        else delete nextMap[articleKey];
        saveReaderHighlightsMap(nextMap);
        syncCopyHighlightsBtn();
      };
      pEl.addEventListener('click', toggleHighlight);
      pEl.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          toggleHighlight();
        }
      });
      nodes.push(pEl);
    });
  } else {
    nodes.push(el('p', { className: 'reader-status-msg', textContent: 'No extractable body paragraphs found. Use Open ↗ to view on publisher site.' }));
  }
  body.replaceChildren(...nodes);
  syncCopyHighlightsBtn();

  if (copyHiBtn) {
    copyHiBtn.onclick = async () => {
      const ordered = [...hiSet].sort((a, b) => a - b).filter((i) => i < paragraphs.length);
      if (!ordered.length) return;
      const md = [
        `## ${title || 'Article'}`,
        article.url ? `Source: ${article.url}` : '',
        '',
        ...ordered.map((i) => `> ${paragraphs[i]}`),
      ]
        .filter((line, pos, arr) => line || (pos > 0 && arr[pos - 1]))
        .join('\n\n');
      try {
        await navigator.clipboard?.writeText(md);
        copyHiBtn.textContent = 'Copied ✓';
        setTimeout(() => syncCopyHighlightsBtn(), 1800);
      } catch {
        // Ignore clipboard errors
      }
    };
  }

  if (langToggleBtn) {
    langToggleBtn.hidden = !article.is_translated;
    langToggleBtn.setAttribute('aria-pressed', String(showOriginal));
    langToggleBtn.textContent = showOriginal ? 'Show translated' : 'Show original';
  }
}

async function openArticleReader(url, fallbackPost = null) {
  const dialog = document.getElementById('reader-dialog');
  const body = document.getElementById('reader-body');
  const siteEl = document.getElementById('reader-site-label');
  const timeEl = document.getElementById('reader-time-label');
  const extLink = document.getElementById('reader-external-link');
  const langToggleBtn = document.getElementById('reader-lang-toggle-btn');
  if (!dialog || !body || !isValidExternalUrl(url)) return;

  const reqId = ++activeReaderReqId;
  let hostLabel = 'Reader';
  try {
    hostLabel = new URL(url).hostname.replace(/^www\./i, '');
  } catch {
    hostLabel = 'Reader';
  }
  if (siteEl) siteEl.textContent = hostLabel;
  if (timeEl) {
    timeEl.hidden = true;
    timeEl.textContent = '';
  }
  if (extLink) extLink.href = url;
  if (langToggleBtn) langToggleBtn.hidden = true;

  const previewText = fallbackPost?.translated_text || fallbackPost?.original_text || '';
  body.replaceChildren(
    el('p', { className: 'reader-status-msg', textContent: 'Extracting clean article text…' }),
    previewText ? el('p', { className: 'reader-paragraph', textContent: previewText }) : null
  );

  if (!dialog.dataset.bound) {
    dialog.dataset.bound = 'true';
    document.getElementById('reader-close-btn')?.addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (ev) => {
      if (ev.target === dialog) dialog.close();
    });
  }

  if (!dialog.open) dialog.showModal();

  try {
    const resp = await fetch('/api/articles/extract', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url,
        target_language: state.prefs.targetLanguage || 'en',
        ai_config: state.config,
      }),
    });
    if (reqId !== activeReaderReqId) return;
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const errJson = await resp.json();
        if (errJson?.detail) detail = errJson.detail;
      } catch {
        // Ignore parse failures
      }
      throw new Error(detail);
    }
    const article = await resp.json();
    if (reqId !== activeReaderReqId) return;
    if (siteEl && article.site_name) siteEl.textContent = article.site_name;
    if (timeEl) {
      timeEl.hidden = false;
      timeEl.textContent = `${article.reading_minutes || 1} min read`;
    }
    let showOriginal = false;
    renderReaderArticle(article, showOriginal);
    if (langToggleBtn) {
      langToggleBtn.onclick = () => {
        showOriginal = !showOriginal;
        renderReaderArticle(article, showOriginal);
      };
    }
  } catch (err) {
    if (reqId !== activeReaderReqId) return;
    body.replaceChildren(
      el('p', {
        className: 'reader-status-msg',
        textContent: `Could not extract this page directly (${err.message}). Use Open ↗ to view it on ${hostLabel}.`,
      }),
      previewText ? el('p', { className: 'reader-paragraph', textContent: previewText }) : null
    );
  }
}

function applySharedPresetFromUrl() {
  try {
    const raw = new URLSearchParams(window.location.search).get('feed');
    if (!raw) return;
    const padded = raw.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((raw.length + 3) % 4);
    const json = decodeURIComponent(escape(atob(padded)));
    const preset = JSON.parse(json);
    if (!preset || typeof preset !== 'object') return;
    const nextPrefs = { ...state.prefs };
    if (typeof preset.targetLanguage === 'string' && LANGS[preset.targetLanguage]) {
      nextPrefs.targetLanguage = preset.targetLanguage;
    }
    if (['relaxed', 'balanced', 'strict'].includes(preset.strictness)) {
      nextPrefs.strictness = preset.strictness;
    }
    if (Number.isFinite(Number(preset.minFactScore))) {
      nextPrefs.minFactScore = Math.max(0, Math.min(90, Number(preset.minFactScore)));
    }
    if (Array.isArray(preset.platforms) && preset.platforms.length) {
      nextPrefs.platforms = preset.platforms;
    }
    if (Array.isArray(preset.rssFeeds) || preset.rssFeeds === null) {
      nextPrefs.rssFeeds = preset.rssFeeds;
    }
    if (Number.isFinite(Number(preset.autoRefreshSeconds))) {
      const secs = Number(preset.autoRefreshSeconds);
      nextPrefs.autoRefresh = secs > 0;
      if (secs > 0) nextPrefs.autoRefreshSeconds = secs;
    }
    savePrefs(nextPrefs);
    window.history.replaceState({}, '', `${window.location.pathname}${window.location.hash || ''}`);
    const banner = document.getElementById('status-banner');
    if (banner) banner.textContent = 'Applied shared Samvad feed preset';
  } catch {
    // Ignore malformed share tokens
  }
}

function syncProfile() {
  const p = state.prefs;
  applyTheme(p.theme || 'system');
  applyReadingStyle(p.readingFont || 'sans', p.readingSize || 'md');
  const headerLang = document.getElementById('header-lang-select');
  if (headerLang) headerLang.value = p.targetLanguage || detectBrowserLanguage();
  const strictInput = document.getElementById('strictness-select');
  if (strictInput) strictInput.value = p.strictness || 'balanced';
  document.getElementById('min-fact-range').value = p.minFactScore || 0;
  updateFactTemperatureUI(p.minFactScore || 0);
  document.getElementById('include-demo-chk').checked = p.includeDemo;
  document.getElementById('include-live-chk').checked = p.includeLive;
  const floodChk = document.getElementById('flood-limit-chk');
  if (floodChk) floodChk.checked = Boolean(p.floodLimit);
  const selected = new Set(p.platforms);
  document.querySelectorAll('#platform-toggles input').forEach((x) => (x.checked = selected.has(x.value)));
  if (state.globalSitesCatalog.length) {
    renderGlobalSiteToggles(state.globalSitesCatalog);
  }
  syncAutoRefreshUI();
  for (const r of document.querySelectorAll('input[name="strictness"]')) r.checked = r.value === (p.strictness || 'balanced');
  for (const r of document.querySelectorAll('input[name="theme"]')) r.checked = r.value === (p.theme || 'system');
  for (const r of document.querySelectorAll('input[name="reading_font"]')) r.checked = r.value === (p.readingFont || 'sans');
  for (const r of document.querySelectorAll('input[name="reading_size"]')) r.checked = r.value === (p.readingSize || 'md');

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
  const headerInner = document.querySelector('.top-bar__inner');
  if (!input) return;

  const setExpanded = (expanded) => {
    headerInner?.classList.toggle('is-search-expanded', Boolean(expanded));
  };
  input.addEventListener('focus', () => setExpanded(true));
  input.addEventListener('blur', () => {
    setTimeout(() => {
      if (!document.querySelector('.feed-search:focus-within')) {
        setExpanded(false);
      }
    }, 60);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      input.blur();
      setExpanded(false);
    }
  });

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

  const digestBtn = document.getElementById('feed-digest-btn');
  digestBtn?.addEventListener('click', () => openSignalBriefing());
  refreshBtn?.addEventListener('click', () => loadFeed());
  liveToggleBtn?.addEventListener('click', () => {
    window._activateFeedView?.('for-you', 'all');
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
    loadFeed();
  });
  const autoRefreshBtn = document.getElementById('feed-autorefresh-btn');
  autoRefreshBtn?.addEventListener('click', () => {
    const currentlyActive = getAutoRefreshSeconds() > 0;
    const nextSeconds = Number(state.prefs.autoRefreshSeconds || 60) > 0 ? Number(state.prefs.autoRefreshSeconds || 60) : 60;
    savePrefs({
      ...state.prefs,
      autoRefresh: !currentlyActive,
      autoRefreshSeconds: nextSeconds,
    });
    scheduleAutoRefresh();
    const banner = document.getElementById('status-banner');
    if (!currentlyActive) {
      if (banner) banner.textContent = `Auto-refresh active (every ${nextSeconds}s)`;
      loadFeed({ background: true });
    } else if (banner) {
      banner.textContent = 'Auto-refresh paused';
    }
  });
  newPostsPill?.addEventListener('click', () => flushPendingPosts(true));

  // Mobile pull-down-to-refresh gesture at top of feed
  const pullEl = document.getElementById('pull-refresh-indicator');
  const pullLabel = document.getElementById('pull-refresh-label');
  if (pullEl && pullLabel) {
    const THRESHOLD = 68;
    let startY = 0;
    let startX = 0;
    let pulling = false;
    let pullDist = 0;
    let refreshing = false;

    const resetPull = () => {
      pulling = false;
      pullDist = 0;
      pullEl.classList.remove('is-pulling', 'is-ready', 'is-loading');
      pullEl.style.height = '';
      pullEl.style.opacity = '';
      pullEl.hidden = true;
    };

    document.addEventListener(
      'touchstart',
      (e) => {
        if (refreshing || e.touches.length !== 1 || window.scrollY > 2) return;
        if (e.target.closest('dialog, input, textarea, select')) return;
        startY = e.touches[0].clientY;
        startX = e.touches[0].clientX;
        pulling = true;
        pullDist = 0;
      },
      { passive: true }
    );

    document.addEventListener(
      'touchmove',
      (e) => {
        if (!pulling || refreshing || !e.touches.length) return;
        if (window.scrollY > 2) {
          resetPull();
          return;
        }
        const dy = e.touches[0].clientY - startY;
        const dx = Math.abs(e.touches[0].clientX - startX);
        if (dy <= 6 || dy < dx * 1.35) {
          if (pullDist > 0) resetPull();
          return;
        }
        pullDist = Math.min(110, dy * 0.58);
        pullEl.hidden = false;
        pullEl.classList.add('is-pulling');
        pullEl.style.height = `${Math.round(pullDist)}px`;
        pullEl.style.opacity = String(Math.min(1, pullDist / THRESHOLD));
        const ready = pullDist >= THRESHOLD;
        pullEl.classList.toggle('is-ready', ready);
        pullLabel.textContent = ready ? 'Release to refresh' : 'Pull to refresh';
      },
      { passive: true }
    );

    document.addEventListener(
      'touchend',
      async () => {
        if (!pulling || refreshing) return;
        const shouldRefresh = pullDist >= THRESHOLD;
        pulling = false;
        if (!shouldRefresh) {
          resetPull();
          return;
        }
        refreshing = true;
        pullEl.classList.remove('is-pulling', 'is-ready');
        pullEl.classList.add('is-loading');
        pullEl.style.height = '';
        pullEl.style.opacity = '';
        pullLabel.textContent = 'Refreshing…';
        try {
          await loadFeed();
        } finally {
          refreshing = false;
          resetPull();
        }
      },
      { passive: true }
    );
  }
  liveToggleBtn?.addEventListener('click', () => {
    const input = document.getElementById('feed-search-input');
    const clearBtn = document.getElementById('feed-search-clear');
    const clearFilter = document.getElementById('feed-clear-filter-btn');
    state.searchQuery = '';
    if (input) {
      input.value = '';
      input.blur();
    }
    if (clearBtn) clearBtn.hidden = true;
    if (clearFilter) clearFilter.hidden = true;
    if (document.documentElement.dataset.focusMode === 'true') {
      window._exitFocusMode?.();
    }
    window._activateFeedView?.('for-you', 'all');
    if (newPostsPill) newPostsPill.hidden = true;
    state.pendingPosts = [];
    window.scrollTo({ top: 0, behavior: 'smooth' });
    loadFeed();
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

function digestToMarkdown(digest) {
  const lines = [`# ${digest.headline || 'Samvad Signal Briefing'}`, '', digest.summary || '', ''];
  for (const sec of digest.sections || []) {
    lines.push(`## ${sec.beat}`);
    for (const item of sec.items || []) {
      const corrob = item.corroborated_sources > 1 ? ` · ${item.corroborated_sources} sources` : '';
      lines.push(`- **${item.title}** (${item.author} · Fact ${item.fact_score}${corrob})${item.url ? ` — ${item.url}` : ''}`);
      if (item.takeaway) lines.push(`  ${item.takeaway}`);
    }
    lines.push('');
  }
  return lines.join('\n').trim();
}

async function openSignalBriefing() {
  const dialog = document.getElementById('digest-dialog');
  const body = document.getElementById('digest-body');
  const metaEl = document.getElementById('digest-meta-label');
  const copyBtn = document.getElementById('digest-copy-btn');
  if (!dialog || !body) return;

  if (!dialog.dataset.bound) {
    dialog.dataset.bound = 'true';
    document.getElementById('digest-close-btn')?.addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (ev) => {
      if (ev.target === dialog) dialog.close();
    });
  }

  const posts = state.lastResult?.original_posts || [];
  const stats = state.lastResult?.stats || {};
  if (metaEl) {
    metaEl.hidden = !posts.length;
    metaEl.textContent = `${posts.length} stories`;
  }
  if (copyBtn) copyBtn.hidden = true;
  body.replaceChildren(el('p', { className: 'reader-status-msg', textContent: 'Distilling high-signal briefing…' }));
  if (!dialog.open) dialog.showModal();

  try {
    const resp = await fetch('/api/feed/digest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        posts,
        stats,
        target_language: state.prefs.targetLanguage || 'en',
        ai_config: state.config,
      }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const digest = await resp.json();

    const nodes = [
      el('p', { className: 'digest-summary-banner', textContent: digest.summary }),
      ...(digest.sections || []).map((sec) =>
        el('section', { className: 'digest-section' }, [
          el('h3', { className: 'digest-section__title', textContent: sec.beat }),
          ...(sec.items || []).map((item) => {
            const readItemBtn = isValidExternalUrl(item.url)
              ? el('button', {
                  type: 'button',
                  className: 'story-reader-chip',
                  textContent: 'Read here',
                })
              : null;
            if (readItemBtn) {
              readItemBtn.addEventListener('click', () => {
                dialog.close();
                openArticleReader(item.url, { original_text: item.title, translated_text: item.title });
              });
            }
            return el('div', { className: 'digest-item' }, [
              el('div', { className: 'digest-item__head' }, [
                el('span', {
                  className: 'digest-item__meta',
                  textContent: `${item.author} · Fact ${item.fact_score}${item.corroborated_sources > 1 ? ` · ${item.corroborated_sources} sources` : ''}`,
                }),
                readItemBtn,
              ]),
              el('p', { className: 'digest-item__title', textContent: item.title }),
              item.takeaway ? el('p', { className: 'digest-item__takeaway', textContent: item.takeaway }) : null,
            ]);
          }),
        ])
      ),
    ];
    body.replaceChildren(...nodes);

    if (copyBtn) {
      copyBtn.hidden = !(digest.sections && digest.sections.length);
      copyBtn.onclick = async () => {
        try {
          await navigator.clipboard?.writeText(digestToMarkdown(digest));
          copyBtn.textContent = 'Copied ✓';
          setTimeout(() => (copyBtn.textContent = 'Copy Markdown'), 1800);
        } catch {
          // Ignore clipboard errors
        }
      };
    }
  } catch (err) {
    body.replaceChildren(el('p', { className: 'reader-status-msg', textContent: `Could not build briefing (${err.message}).` }));
  }
}

function getActivePostCardForShortcut() {
  const activePanel =
    document.querySelector('.feed-list:not([hidden])') || document.getElementById('panel-original');
  return (
    activePanel?.querySelector('.post-card.is-focused') ||
    activePanel?.querySelector('.post-card') ||
    null
  );
}

function setupKeyboardShortcuts() {
  const shortcutsDlg = document.getElementById('shortcuts-dialog');
  const aboutDlg = document.getElementById('about-dialog');
  const authDlg = document.getElementById('auth-dialog');
  const profileDlg = document.getElementById('profile-dialog');

  // Progressive enhancement fallbacks for Invoker Commands and closedby="any"
  if (!('commandForElement' in HTMLButtonElement.prototype)) {
    import('https://esm.run/invokers-polyfill').catch(() => {
      document.getElementById('footer-about-btn')?.addEventListener('click', () => {
        if (aboutDlg && !aboutDlg.open) aboutDlg.showModal();
      });
      document.getElementById('about-close-btn')?.addEventListener('click', () => aboutDlg?.close());
      document.getElementById('auth-close-btn')?.addEventListener('click', () => authDlg?.close());
      document.getElementById('shortcuts-close-btn')?.addEventListener('click', () => shortcutsDlg?.close());
    });
  }
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    for (const dlg of [shortcutsDlg, aboutDlg, authDlg].filter(Boolean)) {
      const isOutside = (e) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let pressedOutside = false;
      dlg.addEventListener('pointerdown', (e) => { pressedOutside = isOutside(e); });
      dlg.addEventListener('pointerup', (e) => { if (pressedOutside && isOutside(e)) dlg.close(); });
    }
  }

  // Wire footer links
  document.querySelectorAll('[data-footer-action]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const action = btn.dataset.footerAction;
      if (action === 'briefing') {
        openSignalBriefing();
      } else if (profileDlg) {
        const tabMap = { appearance: 0, sources: 1, connect: 2 };
        syncProfile();
        profileDlg._setWizardStep?.(tabMap[action] ?? 0);
        profileDlg.showModal();
      }
    });
  });

  document.addEventListener('keydown', (e) => {
    const tag = (e.target?.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === '?') {
      if (shortcutsDlg?.open) {
        e.preventDefault();
        shortcutsDlg.close();
        return;
      }
      if (!document.querySelector('dialog[open]') && shortcutsDlg) {
        e.preventDefault();
        shortcutsDlg.showModal();
        return;
      }
    }

    if (document.querySelector('dialog[open]')) return;
    if (e.key === '/') {
      e.preventDefault();
      if (document.documentElement.dataset.focusMode === 'true') {
        window._exitFocusMode?.();
      }
      document.getElementById('feed-search-input')?.focus();
    } else if (e.key === 'n') {
      e.preventDefault();
      document.getElementById('open-compose-btn')?.click();
    } else if (e.key === 'd') {
      e.preventDefault();
      openSignalBriefing();
    } else if (e.key === 'j' || e.key === 'k') {
      stepFocusedPost(e.key === 'j' ? 1 : -1);
    } else if (e.key === 'r') {
      const card = getActivePostCardForShortcut();
      if (typeof card?._openReader === 'function') {
        e.preventDefault();
        card._openReader();
      }
    } else if (e.key === 'b') {
      const card = getActivePostCardForShortcut();
      const bmBtn = card?.querySelector('.icon-action-btn--bookmark');
      if (bmBtn) {
        e.preventDefault();
        bmBtn.click();
      }
    } else if (e.key === 't') {
      const card = getActivePostCardForShortcut();
      const trBtn = card?.querySelector('.language-block .card-icon-btn[aria-pressed]');
      if (trBtn) {
        e.preventDefault();
        trBtn.click();
      }
    } else if (e.key === 'x') {
      const card = getActivePostCardForShortcut();
      const hideBtn = card?.querySelector('.hide-forever-btn');
      if (hideBtn) {
        e.preventDefault();
        hideBtn.click();
        stepFocusedPost(1);
      }
    } else if (e.key === 'f') {
      e.preventDefault();
      window._toggleFocusMode?.();
    } else if (e.key === 'Escape' && !activeActionsCard && document.documentElement.dataset.focusMode === 'true') {
      e.preventDefault();
      window._exitFocusMode?.();
    }
  });
}

document.addEventListener('DOMContentLoaded', async () => {
  applySharedPresetFromUrl();
  await initLocale(state.prefs.targetLanguage);
  setupAuthUI();
  await refreshAuthSession();
  setupHeaderLanguage();
  setupTabs();
  setupCompose();
  setupWizard();
  syncProfile();
  setupFeedSearch();
  setupSubtleFeedNav();
  setupMediaLightbox();
  setupKeyboardShortcuts();
  setupCustomSdkConnectorsUI();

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
  if (!Object.hasOwn(HTMLElement.prototype, 'popover')) {
    document.getElementById('open-profile-btn')?.addEventListener('click', () => {
      syncProfile();
      dialog._setWizardStep?.(0);
      dialog.showModal();
    });
  }
  document.getElementById('close-profile-btn').addEventListener('click', () => {
    applyTheme(state.prefs.theme || 'system');
    applyReadingStyle(state.prefs.readingFont || 'sans', state.prefs.readingSize || 'md');
    dialog.close();
  });
  dialog.addEventListener('cancel', () => {
    applyTheme(state.prefs.theme || 'system');
    applyReadingStyle(state.prefs.readingFont || 'sans', state.prefs.readingSize || 'md');
  });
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
    const chosenFont = dialog.querySelector('input[name="reading_font"]:checked')?.value || 'sans';
    const chosenSize = dialog.querySelector('input[name="reading_size"]:checked')?.value || 'md';
    const checkedSites = [...document.querySelectorAll('#global-site-toggles input:checked')].map((x) => x.value);
    const totalSites = state.globalSitesCatalog.length;
    const nextRssFeeds = totalSites > 0 && checkedSites.length < totalSites ? checkedSites : null;
    const refreshVal = Number(document.getElementById('auto-refresh-select')?.value ?? 60);
    const nextAutoRefresh = refreshVal > 0;
    const nextAutoSeconds = nextAutoRefresh ? refreshVal : Number(state.prefs.autoRefreshSeconds || 60);
    savePrefs({
      ...state.prefs,
      theme: chosenTheme,
      readingFont: chosenFont,
      readingSize: chosenSize,
      strictness: document.getElementById('strictness-select').value,
      minFactScore: Number(document.getElementById('min-fact-range').value),
      includeDemo: document.getElementById('include-demo-chk').checked,
      includeLive: document.getElementById('include-live-chk').checked,
      floodLimit: Boolean(document.getElementById('flood-limit-chk')?.checked),
      autoRefresh: nextAutoRefresh,
      autoRefreshSeconds: nextAutoSeconds,
      rssFeeds: nextRssFeeds,
      platforms: [...document.querySelectorAll('#platform-toggles input:checked')].map((x) => x.value),
      profileImage: state.prefs.profileImage || '',
    });
    syncProfile();
    scheduleAutoRefresh();
    dialog.close();
    loadFeed();
  });

  scheduleAutoRefresh();
  loadFeed();
  document.addEventListener('visibilitychange', () => {
    const secs = getAutoRefreshSeconds();
    if (!document.hidden && secs > 0 && Date.now() - state.lastFetchAt > Math.max(6000, secs * 500)) {
      loadFeed({ background: true });
    }
  });
});
