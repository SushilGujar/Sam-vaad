const STORAGE_KEY_CONFIG = 'verityfeed_ai_config';
const STORAGE_KEY_PREFS = 'verityfeed_profile_prefs';

const DEFAULT_PREFS = {
  query: '',
  targetLanguage: 'hi',
  strictness: 'balanced',
  minFactScore: 0,
  includeDemo: true,
  includeLive: false,
  platforms: ['threads', 'instagram', 'facebook', 'x', 'bluesky', 'mastodon', 'reddit', 'rss', 'manual'],
};

const state = {
  activeView: 'original',
  lastResult: null,
  rawPasteText: '',
  prefs: loadPrefs(),
  aiConfig: loadSessionConfig(),
};

function loadSessionConfig() {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY_CONFIG);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function saveSessionConfig(cfg) {
  state.aiConfig = cfg;
  try {
    sessionStorage.setItem(STORAGE_KEY_CONFIG, JSON.stringify(cfg));
  } catch {
    // Ignore storage quota errors
  }
}

function loadPrefs() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY_PREFS);
    return raw ? { ...DEFAULT_PREFS, ...JSON.parse(raw) } : { ...DEFAULT_PREFS };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

function savePrefs(prefs) {
  state.prefs = prefs;
  try {
    localStorage.setItem(STORAGE_KEY_PREFS, JSON.stringify(prefs));
  } catch {
    // Ignore
  }
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null) continue;
    if (k === 'className') node.className = v;
    else if (k === 'textContent') node.textContent = v;
    else if (k === 'href' && !/^https?:\/\//i.test(String(v))) continue;
    else node.setAttribute(k, String(v));
  }
  for (const child of children) {
    if (child == null) continue;
    node.append(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function factTierClass(score) {
  if (score >= 75) return 'badge--fact-high';
  if (score >= 50) return 'badge--fact-mid';
  return 'badge--fact-low';
}

function factTierIcon(score) {
  if (score >= 75) return '✓';
  if (score >= 50) return '◐';
  return '⚠';
}

function updateProfileSummary() {
  const { targetLanguage, strictness, minFactScore, platforms, query } = state.prefs;
  const parts = [
    targetLanguage.toUpperCase(),
    strictness,
    `${platforms.length} platforms`,
  ];
  if (minFactScore > 0) parts.push(`fact ${minFactScore}+`);
  if (query) parts.push(`"${query}"`);
  const summary = document.getElementById('profile-summary-text');
  if (summary) summary.textContent = parts.join(' · ');
}

function syncProfileFormFromState() {
  const p = state.prefs;
  document.getElementById('query-input').value = p.query || '';
  document.getElementById('lang-select').value = p.targetLanguage || 'hi';
  document.getElementById('strictness-select').value = p.strictness || 'balanced';
  for (const radio of document.querySelectorAll('#profile-form input[name="strictness"]')) {
    radio.checked = radio.value === (p.strictness || 'balanced');
  }
  document.getElementById('min-fact-range').value = String(p.minFactScore ?? 0);
  document.getElementById('min-fact-out').textContent = String(p.minFactScore ?? 0);
  document.getElementById('include-demo-chk').checked = Boolean(p.includeDemo);
  document.getElementById('include-live-chk').checked = Boolean(p.includeLive);

  const selected = new Set(p.platforms || DEFAULT_PREFS.platforms);
  for (const cb of document.querySelectorAll('#platform-toggles input[type="checkbox"]')) {
    cb.checked = selected.has(cb.value);
  }

  document.getElementById('key-gemini').value = state.aiConfig.gemini_api_key || '';
  document.getElementById('key-openai').value = state.aiConfig.openai_api_key || '';
  document.getElementById('key-gtranslate').value = state.aiConfig.google_translate_api_key || '';
  document.getElementById('key-meta').value = state.aiConfig.meta_access_token || '';

  updateProfileAvatar();
}

async function runPipeline() {
  const statusEl = document.getElementById('status-banner');
  const refreshBtn = document.getElementById('refresh-btn');
  const p = state.prefs;

  updateProfileSummary();
  statusEl.textContent = 'Updating feed…';
  if (refreshBtn) refreshBtn.disabled = true;

  try {
    const payload = {
      query: p.query || '',
      platforms: p.platforms,
      target_language: p.targetLanguage,
      strictness: p.strictness,
      min_fact_score: Number(p.minFactScore || 0),
      include_demo: p.includeDemo,
      include_live: p.includeLive,
      raw_paste_text: state.rawPasteText || null,
      ai_config: state.aiConfig,
    };
    const resp = await fetch('/api/feed/process', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    state.lastResult = data;
    renderResult(data);
    statusEl.textContent = '';
  } catch (err) {
    statusEl.textContent = `Could not load feed (${err.message}).`;
  } finally {
    if (refreshBtn) refreshBtn.disabled = false;
  }
}

async function translateSingleCard(post, targetLang, bodyNode, badgeNode) {
  badgeNode.textContent = 'Translating...';
  try {
    const resp = await fetch('/api/translate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: targetLang === post.detected_language ? post.original_text : post.canonical_text,
        source_language: post.detected_language,
        target_language: targetLang,
        ai_config: state.aiConfig,
      }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const res = await resp.json();
    if (res.is_translated || res.detected_language === res.target_language) {
      bodyNode.className = 'post-content post-content--rich';
      bodyNode.replaceChildren(renderFormattedText(res.translated_text));
    } else if (res.is_translated) {
      bodyNode.className = 'post-content post-content--rich';
      bodyNode.replaceChildren(renderFormattedText(res.translated_text));
    } else {
      bodyNode.className = 'post-content';
      bodyNode.textContent = post.original_text;
    }
    badgeNode.textContent = res.is_translated
      ? `🌐 ${res.detected_language} → ${res.target_language}`
      : `🌐 Translation unavailable (${res.detected_language})`;
  } catch (err) {
    badgeNode.textContent = `Translation failed (${err.message})`;
  }
}

function renderResult(data) {
  const { original_posts } = data;
  const originalCount = document.getElementById('count-original');
  if (originalCount) originalCount.textContent = String(original_posts.length);
  renderOriginalPosts(original_posts);
}

function renderOriginalPosts(posts) {
  const container = document.getElementById('panel-original');
  container.replaceChildren();
  if (!posts.length) {
    container.append(el('div', {
      className: 'empty-state',
      textContent: 'No original posts match your Profile Settings filters. Open Profile Settings to adjust sources or thresholds.',
    }));
    return;
  }

  const rankedPosts = [...posts]
    .filter((post) => Number(post.signal_score || 0) >= 52 && Number(post.fact_score || 0) >= 20)
    .sort((a, b) => hotnessForPost(b) - hotnessForPost(a));
  if (!rankedPosts.length) {
    container.append(el('div', {
      className: 'empty-state',
      textContent: 'No interesting posts right now.',
    }));
    return;
  }
  for (const post of rankedPosts) {
    const quickLang = el('select', {
      className: 'language-menu',
      'aria-label': `Translate ${post.author} post to`,
      hidden: true,
    }, [
      el('option', { value: 'en', textContent: 'English' }),
      el('option', { value: 'zh-CN', textContent: '中文' }),
      el('option', { value: 'hi', textContent: 'हिन्दी' }),
      el('option', { value: 'es', textContent: 'Español' }),
      el('option', { value: 'ar', textContent: 'العربية' }),
      el('option', { value: 'fr', textContent: 'Français' }),
      el('option', { value: 'bn', textContent: 'বাংলা' }),
      el('option', { value: 'pt', textContent: 'Português' }),
      el('option', { value: 'ru', textContent: 'Русский' }),
      el('option', { value: 'ur', textContent: 'اردو' }),
      el('option', { value: 'id', textContent: 'Bahasa Indonesia' }),
      el('option', { value: 'de', textContent: 'Deutsch' }),
      el('option', { value: 'ja', textContent: '日本語' }),
      el('option', { value: 'mr', textContent: 'मराठी' }),
      el('option', { value: 'ko', textContent: '한국어' }),
      el('option', { value: 'pa', textContent: 'ਪੰਜਾਬੀ' }),
      el('option', { value: 'gu', textContent: 'ગુજરાતી' }),
      el('option', { value: 'kn', textContent: 'ಕನ್ನಡ' }),
      el('option', { value: 'ml', textContent: 'മലയാളം' }),
      el('option', { value: 'fa', textContent: 'فارسی' }),
      el('option', { value: 'it', textContent: 'Italiano' }),
      el('option', { value: 'th', textContent: 'ไทย' }),
      el('option', { value: 'ms', textContent: 'Bahasa Melayu' }),
    ]);
    quickLang.value = post.target_language || 'hi';

    const langBadge = el('button', {
      type: 'button',
      className: 'badge badge--lang',
      'aria-expanded': 'false',
      'aria-label': 'Choose translation language',
      textContent: post.is_translated
        ? `🌐 ${post.detected_language} → ${post.target_language}`
        : `🌐 ${post.detected_language}`,
    });

    langBadge.addEventListener('click', () => {
      quickLang.hidden = !quickLang.hidden;
      langBadge.setAttribute('aria-expanded', String(!quickLang.hidden));
    });

    const nativePost = post.detected_language === post.target_language;
    const contentNode = nativePost
      ? el('p', { className: 'post-content' })
      : el('div', { className: 'post-content post-content--rich' });
    if (nativePost) {
      contentNode.textContent = post.original_text;
    } else {
      contentNode.append(renderFormattedText(post.translated_text));
    }
    quickLang.addEventListener('change', () => {
      translateSingleCard(post, quickLang.value, contentNode, langBadge);
      quickLang.hidden = true;
    });

    const views = Number(post.engagement?.views || 0);
    const hotness = hotnessForPost(post);
    const origBadge = post.url
      ? el('a', {
          className: 'badge badge--original', href: post.url, target: '_blank', rel: 'noopener noreferrer',
          'aria-label': 'Open original post', textContent: '★ Original',
        })
      : el('span', { className: 'badge badge--original', textContent: '★ Original' });

    const hotnessBadge = el('span', {
      className: 'badge badge--hot',
      title: `${formatViewCount(views)} views · hotness ${hotness}/100`,
      textContent: `🔥 ${hotness} · ◉ ${formatViewCount(views)}`,
    });

    const head = el('div', { className: 'post-card__head' }, [
      el('div', { className: 'author-block' }, [
        platformLogo(post.platform),
        el('strong', { textContent: post.author }),
      ]),
      el('div', { className: 'language-block' }, [
        origBadge,
        langBadge,
        quickLang,
        hotnessBadge,
      ]),
    ]);

    container.append(el('article', { className: 'post-card' }, [
      head,
      contentNode,
      renderPostMedia(post),
    ]));
  }
}

function renderPostMedia(post) {
  if (!post.media?.length) return null;
  const mediaGrid = el('div', { className: `post-media post-media--${post.media_type || 'mixed'}` });

  for (const item of post.media.slice(0, 4)) {
    const type = String(item.type || 'image').toLowerCase();
    const url = item.url;
    if (!url) continue;

    if (type === 'video') {
      const video = el('video', { className: 'post-media__video', controls: true, preload: 'metadata', poster: item.thumbnail || undefined });
      video.src = url;
      mediaGrid.append(video);
    } else if (type === 'audio') {
      const audio = el('audio', { className: 'post-media__audio', controls: true });
      audio.src = url;
      mediaGrid.append(audio);
    } else if (type === 'image') {
      const link = el('a', { className: 'post-media__link', href: url, target: '_blank', rel: 'noopener noreferrer' });
      link.append(el('img', { className: 'post-media__image', src: url, alt: item.alt || 'Post image', loading: 'lazy' }));
      mediaGrid.append(link);
    } else {
      mediaGrid.append(el('a', { className: 'source-link-chip', href: url, target: '_blank', rel: 'noopener noreferrer', textContent: 'Open attachment ↗' }));
    }
  }

  return mediaGrid.childElementCount ? mediaGrid : null;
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
        textContent: item.category === 'duplicate' ? '⊘ Duplicate' : `⊘ Noise (${item.signal_score}/100)`,
      }),
    ]);
    const body = el('p', { className: 'post-content', textContent: item.text });
    const reason = el('p', { className: 'suppressed-reason', textContent: `Filtered reason: ${item.reason}` });
    container.append(el('article', { className: 'post-card suppressed-card' }, [head, body, reason]));
  }
}

function setupTabs() {
  const tabs = document.querySelectorAll('.tab-btn');
  const panels = {
    original: document.getElementById('panel-original'),
    duplicates: document.getElementById('panel-duplicates'),
    noise: document.getElementById('panel-noise'),
  };

  for (const tab of tabs) {
    tab.addEventListener('click', () => {
      const target = tab.dataset.view;
      state.activeView = target;
      for (const t of tabs) {
        const active = t.dataset.view === target;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', String(active));
      }
      for (const [k, panel] of Object.entries(panels)) {
        panel.hidden = k !== target;
      }
    });
  }
}

function setupDialogFallbacks() {
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener('pointerdown', (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener('pointerup', (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }
}

function setupDialogsAndTheme() {
  const profileDialog = document.getElementById('profile-dialog');
  const importDialog = document.getElementById('import-dialog');

  const openProfile = () => {
    syncProfileFormFromState();
    if (profileDialog._profileWizardSetStep) profileDialog._profileWizardSetStep(0);
    profileDialog.showModal();
  };

  document.getElementById('open-profile-btn').addEventListener('click', openProfile);
  document.getElementById('close-profile-btn').addEventListener('click', () => profileDialog.close());

  document.getElementById('min-fact-range').addEventListener('input', (e) => {
    document.getElementById('min-fact-out').textContent = e.target.value;
  });

  document.getElementById('profile-picture-input').addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      document.getElementById('status-banner').textContent = 'Profile photo must be smaller than 2 MB.';
      event.target.value = '';
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      state.prefs.profileImage = String(reader.result || '');
      updateProfileAvatar();
    };
    reader.readAsDataURL(file);
  });

  document.getElementById('remove-profile-picture-btn').addEventListener('click', () => {
    state.prefs.profileImage = '';
    document.getElementById('profile-picture-input').value = '';
    updateProfileAvatar();
  });

  document.getElementById('reset-profile-btn').addEventListener('click', () => {
    savePrefs({ ...DEFAULT_PREFS });
    saveSessionConfig({});
    syncProfileFormFromState();
    profileDialog.close();
    runPipeline();
  });

  document.getElementById('profile-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const platforms = Array.from(
      document.querySelectorAll('#platform-toggles input[type="checkbox"]:checked')
    ).map((cb) => cb.value);

    savePrefs({
      query: document.getElementById('query-input').value.trim(),
      targetLanguage: document.getElementById('lang-select').value,
      strictness: document.getElementById('strictness-select').value,
      minFactScore: Number(document.getElementById('min-fact-range').value || 0),
      includeDemo: document.getElementById('include-demo-chk').checked,
      includeLive: document.getElementById('include-live-chk').checked,
      platforms,
      profileImage: state.prefs.profileImage || '',
    });

    saveSessionConfig({
      gemini_api_key: document.getElementById('key-gemini').value.trim() || null,
      openai_api_key: document.getElementById('key-openai').value.trim() || null,
      google_translate_api_key: document.getElementById('key-gtranslate').value.trim() || null,
      meta_access_token: document.getElementById('key-meta').value.trim() || null,
    });

    profileDialog.close();
    runPipeline();
  });

  const themeBtn = document.getElementById('theme-toggle-btn');
  themeBtn.addEventListener('click', () => {
    const root = document.documentElement;
    const isDark =
      root.dataset.theme === 'dark' ||
      (!root.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
    const next = isDark ? 'light' : 'dark';
    root.dataset.theme = next;
    themeBtn.setAttribute('aria-pressed', String(next === 'dark'));
  });
}

function setupProfileWizard() {
  const dialog = document.getElementById('profile-dialog');
  const progress = document.getElementById('profile-progress');
  const saveBtn = document.getElementById('save-profile-btn');
  const order = ['1', '0', '2', '4', '3', '5', '6', '7'];
  const steps = order.map((name) => dialog.querySelector(`[data-profile_step="${name}"]`)).filter(Boolean);
  let stepIndex = 0;
  let advanceTimer = null;

  const advance = (delay = 320) => {
    clearTimeout(advanceTimer);
    advanceTimer = setTimeout(() => {
      if (stepIndex < steps.length - 1) {
        stepIndex += 1;
        renderStep();
      }
    }, delay);
  };

  const renderReview = () => {
    const langSelect = document.getElementById('lang-select');
    const queryInput = document.getElementById('query-input');
    const strictness = document.getElementById('strictness-select').value;
    const minFact = document.getElementById('min-fact-out').textContent;
    const platforms = Array.from(document.querySelectorAll('#platform-toggles input:checked')).map((cb) => cb.value);
    const langName = langSelect.options[langSelect.selectedIndex]?.textContent || langSelect.value;
    const cards = [
      ['Language', langName, 0],
      ['Profile photo', state.prefs.profileImage ? 'Photo added' : 'Initials', 1],
      ['Topic', queryInput.value.trim() || 'Balanced mix', 2],
      ['Sources', platforms.join(', ') || 'No platforms', 3],
      ['Quality', `${strictness} · fact ${minFact}+`, 4],
      ['Accounts', 'Optional connections', 5],
      ['AI keys', 'Optional setup', 6],
    ];
    const review = document.getElementById('profile-review');
    review.replaceChildren(...cards.map(([label, value, editIndex]) => {
      const card = el('button', { type: 'button', className: 'review-card' });
      card.append(el('span', { className: 'review-card__label', textContent: label }), el('strong', { textContent: value }), el('span', { className: 'review-card__edit', textContent: 'Edit' }));
      card.addEventListener('click', () => { stepIndex = editIndex; renderStep(); });
      return card;
    }));
  };

  const renderStep = () => {
    steps.forEach((step, index) => { step.hidden = index !== stepIndex; });
    progress.replaceChildren(...steps.map((step, index) => {
      const node = el('button', {
        type: 'button',
        className: `progress-node${index === stepIndex ? ' is-active' : ''}${index < stepIndex ? ' is-complete' : ''}`,
        'aria-label': index === steps.length - 1 ? 'Review profile' : `Go to profile step ${index + 1}`,
      });
      node.textContent = index < stepIndex ? '✓' : index === steps.length - 1 ? '◎' : String(index + 1);
      node.addEventListener('click', () => { stepIndex = index; renderStep(); });
      return node;
    }));
    saveBtn.hidden = stepIndex !== steps.length - 1;
    if (stepIndex === steps.length - 1) renderReview();
  };

  document.getElementById('lang-select').addEventListener('change', () => advance(180));
  document.getElementById('profile-picture-input').addEventListener('change', () => advance(260));

  const queryInput = document.getElementById('query-input');
  let topicTimer = null;
  queryInput.addEventListener('input', () => {
    clearTimeout(topicTimer);
    topicTimer = setTimeout(() => advance(420), 900);
  });
  queryInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); advance(120); }
  });

  for (const radio of dialog.querySelectorAll('input[name="strictness"]')) {
    radio.addEventListener('change', () => {
      document.getElementById('strictness-select').value = radio.value;
      advance(240);
    });
  }

  let sourceTimer = null;
  for (const input of dialog.querySelectorAll('#include-demo-chk, #include-live-chk, #platform-toggles input')) {
    input.addEventListener('change', () => {
      clearTimeout(sourceTimer);
      sourceTimer = setTimeout(() => advance(520), 900);
    });
  }

  dialog._profileWizardSetStep = (index = 0) => { stepIndex = index; renderStep(); };
  renderStep();
}

document.addEventListener('DOMContentLoaded', () => {
  updateProfileAvatar();
  setupTabs();
  setupDialogFallbacks();
  setupProfileWizard();
  setupDialogsAndTheme();
  runPipeline();
  setupOAuthAccounts();
  refreshOAuthAccounts();
  const oauthStatus = new URLSearchParams(location.search).get('oauth');
  const oauthError = new URLSearchParams(location.search).get('oauth_error');
  if (oauthStatus) document.getElementById('status-banner').textContent = 'Social account connected successfully.';
  if (oauthError) document.getElementById('status-banner').textContent = 'Social account connection failed. Check OAuth app configuration.';
});

function platformLogo(platform) {
  const key = String(platform).toLowerCase();
  const logos = {
    threads: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8.2 15.8c1.3 1 2.5 1.4 4.1 1.4 3.7 0 5.8-2.1 5.8-5.2 0-3.5-2.6-5.8-6.1-5.8-3.8 0-6.6 2.7-6.6 6.7 0 4.2 3.1 7.1 7.3 7.1 4 0 7-2.4 7.3-6.1-1.2 1.3-3 2.1-5.2 2.1-2.7 0-4.7-1.3-4.7-3.5 0-2 1.7-3.4 4.1-3.4 2.1 0 3.6 1.1 3.6 2.8 0 1.5-1.2 2.5-2.9 2.5-1.4 0-2.4-.7-2.4-1.8"/></svg>',
    instagram: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.4" cy="6.7" r="1"/></svg>',
    facebook: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M13.4 20v-7h2.3l.4-2.7h-2.7V8.6c0-.8.2-1.3 1.4-1.3H16V4.9c-.3 0-1.2-.1-2.2-.1-2.2 0-3.7 1.3-3.7 3.8v2.7H7.8V14h2.3v6"/></svg>',
    x: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4l14 16h-3L5 4zm14 0L5 20"/><path d="M5 4l14 16"/></svg>',
    bluesky: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 10.7c-2.1-3.2-5.3-5.8-8-5.2-1.5.3-1.7 2.1-.8 3.7 1.6 2.8 5.4 3.1 8.8 4.9 3.4-1.8 7.2-2.1 8.8-4.9.9-1.6.7-3.4-.8-3.7-2.7-.6-5.9 2-8 5.2z"/><path d="M12 14.1c-2.5 2.2-5.4 4.3-8.6 2.7 3.1.2 5.3-.9 8.6-5.3 3.3 4.4 5.5 5.5 8.6 5.3-3.2 1.6-6.1-.5-8.6-2.7z"/></svg>',
    mastodon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 15.2c-1.6.4-3.2.7-4.8.8-1.1.1-1.3-.5-1.3-1.1v-.3c1.7.4 3.5.5 5.2.1 2.8-.7 3.1-3.7 2.8-5.8-.3-2.2-2.3-3.6-4.7-3.8-2.1-.2-4.2-.2-6.3 0-2.4.2-4.4 1.6-4.7 3.8-.2 1.4-.1 3.2.1 4.6.3 2.5 2.2 4.6 4.7 5.1 2.3.5 4.7.4 7-.3l.1-1.9c-2.1.5-4.4.7-6.6.2-1.1-.2-1.9-.8-2-1.9-.1-.6.4-.9.9-.9 1.9.1 3.8.2 5.7-.1 1.1-.2 2.2-.5 3.3-.9z"/><path d="M8 13V8.8c0-1.2 1-2.1 2.1-2.1 1.1 0 1.9.8 1.9 1.9V13H10V8.7c0-.3-.2-.5-.5-.5-.4 0-.6.3-.6.7V13H8zm5.1 0V8.6c0-1.1.8-1.9 1.9-1.9 1.1 0 2.1.9 2.1 2.1V13h-1.9V8.9c0-.4-.2-.7-.6-.7-.3 0-.5.2-.5.5V13h-1z"/></svg>',
    reddit: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="13" r="7"/><circle cx="9" cy="13" r="1"/><circle cx="15" cy="13" r="1"/><path d="M9 16c1.8 1.2 4.2 1.2 6 0M12 7l1.5-3 3 .8"/><circle cx="17.5" cy="4.5" r="1.5"/></svg>',
    rss: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="19" r="2"/><path d="M4 10a10 10 0 0110 10M4 5a15 15 0 0115 15"/></svg>',
    manual: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l8 4v5c0 5-3.4 8-8 9-4.6-1-8-4-8-9V7l8-4z"/><path d="M8 12l2.5 2.5L16 9"/></svg>',
  };
  const fallback = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v10M7 12h10"/></svg>';
  const wrap = document.createElement('span');
  wrap.className = `platform-logo platform-logo--${key}`;
  wrap.setAttribute('aria-label', key);
  wrap.setAttribute('role', 'img');
  wrap.innerHTML = logos[key] || fallback;
  return wrap;
}

async function refreshOAuthAccounts() {
  try {
    const resp = await fetch('/api/oauth/status');
    if (!resp.ok) return;
    const status = await resp.json();
    for (const button of document.querySelectorAll('[data-oauth-connect]')) {
      const platform = button.dataset.oauthConnect;
      const data = status[platform];
      if (data?.connected) {
        button.textContent = `Disconnect ${data.account || ''}`.trim();
        button.dataset.oauthConnected = 'true';
        button.className = 'btn btn-secondary';
      } else {
        button.textContent = 'Connect';
        button.dataset.oauthConnected = 'false';
      }
    }
  } catch {
    // OAuth configuration status is optional.
  }
}

function setupOAuthAccounts() {
  for (const button of document.querySelectorAll('[data-oauth-connect]')) {
    button.addEventListener('click', async () => {
      const platform = button.dataset.oauthConnect;
      if (button.dataset.oauthConnected === 'true') {
        const provider = ['facebook', 'threads', 'instagram'].includes(platform) ? 'meta' : 'x';
        await fetch(`/api/oauth/${provider}/disconnect`, { method: 'POST' });
        refreshOAuthAccounts();
        return;
      }
      const provider = platform === 'x' ? 'x' : 'meta';
      window.location.href = `/api/oauth/${provider}/connect`;
    });
  }
}

function updateProfileAvatar() {
  const image = state.prefs.profileImage || '';
  const headerImg = document.getElementById('profile-avatar-img');
  const headerFallback = headerImg?.parentElement?.querySelector('.profile-avatar__fallback');
  const previewImg = document.getElementById('profile-preview-img');
  const previewFallback = document.getElementById('profile-preview-fallback');

  for (const [img, fallback] of [[headerImg, headerFallback], [previewImg, previewFallback]]) {
    if (!img || !fallback) continue;
    if (image) {
      img.src = image;
      img.hidden = false;
      fallback.hidden = true;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
      fallback.hidden = false;
    }
  }
}

function hotnessForPost(post) {
  const views = Number(post.engagement?.views || post.engagement?.likes || 0);
  const created = Date.parse(post.created_at || '');
  const ageHours = Number.isFinite(created) ? Math.max(0, (Date.now() - created) / 3600000) : 24;
  const decay = 1 / Math.pow(1 + ageHours / 36, 1.18);
  const viewScore = Math.log10(views + 1);
  return Math.max(1, Math.round(viewScore * decay * 100));
}

function formatViewCount(views) {
  if (views >= 1000000) return `${(views / 1000000).toFixed(1).replace('.0', '')}M`;
  if (views >= 1000) return `${(views / 1000).toFixed(1).replace('.0', '')}K`;
  return String(views);
}

const refreshBtn = document.getElementById('refresh-btn');
if (refreshBtn) refreshBtn.addEventListener('click', runPipeline);

let pullStart = null;
window.addEventListener('touchstart', (event) => {
  if (window.scrollY <= 0) pullStart = event.touches[0].clientY;
}, { passive: true });

window.addEventListener('touchmove', (event) => {
  if (pullStart === null) return;
  const distance = event.touches[0].clientY - pullStart;
  const indicator = document.getElementById('pull-refresh-indicator');
  if (distance > 20 && indicator) indicator.textContent = 'Pull to refresh';
}, { passive: true });

window.addEventListener('touchend', (event) => {
  if (pullStart === null) return;
  const endY = event.changedTouches[0]?.clientY || pullStart;
  if (endY - pullStart > 70) {
    const indicator = document.getElementById('pull-refresh-indicator');
    if (indicator) indicator.textContent = 'Refreshing…';
    runPipeline().finally(() => {
      if (indicator) indicator.textContent = '';
    });
  }
  pullStart = null;
}, { passive: true });

window.setInterval(runPipeline, 60 * 1000);

function renderClickableText(text) {
  const fragment = document.createDocumentFragment();
  const urlPattern = /https?:\/\/[^\s<>]+/gi;
  let lastIndex = 0;

  for (const match of text.matchAll(urlPattern)) {
    const before = text.slice(lastIndex, match.index);
    if (before) fragment.append(document.createTextNode(before));

    const rawUrl = match[0].replace(/[),.;!?]+$/, '');
    try {
      const parsed = new URL(rawUrl);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        fragment.append(el('a', {
          href: parsed.href,
          target: '_blank',
          rel: 'noopener noreferrer',
          textContent: parsed.hostname + parsed.pathname,
        }));
      } else {
        fragment.append(document.createTextNode(rawUrl));
      }
    } catch {
      fragment.append(document.createTextNode(rawUrl));
    }

    const trailing = match[0].slice(rawUrl.length);
    if (trailing) fragment.append(document.createTextNode(trailing));
    lastIndex = match.index + match[0].length;
  }

  const remaining = text.slice(lastIndex);
  if (remaining) fragment.append(document.createTextNode(remaining));
  return fragment;
}

function renderInlineFormattedText(text) {
  const fragment = document.createDocumentFragment();
  const pattern = /(https?:\/\/[^\s<>]+|\*\*[^*]+\*\*|#[\p{L}\p{N}_-]+|@[\p{L}\p{N}_.-]+)/giu;
  let lastIndex = 0;

  for (const match of text.matchAll(pattern)) {
    if (match.index > lastIndex) {
      fragment.append(document.createTextNode(text.slice(lastIndex, match.index)));
    }

    const value = match[0];
    if (/^https?:\/\//i.test(value)) {
      const rawUrl = value.replace(/[),.;!?]+$/, '');
      try {
        const parsed = new URL(rawUrl);
        fragment.append(el('a', {
          href: parsed.href,
          target: '_blank',
          rel: 'noopener noreferrer',
          className: 'post-inline-link',
          textContent: parsed.hostname + parsed.pathname,
        }));
        const trailing = value.slice(rawUrl.length);
        if (trailing) fragment.append(document.createTextNode(trailing));
      } catch {
        fragment.append(document.createTextNode(value));
      }
    } else if (value.startsWith('**') && value.endsWith('**')) {
      fragment.append(el('strong', { textContent: value.slice(2, -2) }));
    } else if (value.startsWith('#') || value.startsWith('@')) {
      // Tags are metadata noise and intentionally omitted from post content.
    }

    lastIndex = match.index + value.length;
  }

  if (lastIndex < text.length) {
    fragment.append(document.createTextNode(text.slice(lastIndex)));
  }
  return fragment;
}

function renderFormattedText(text) {
  const fragment = document.createDocumentFragment();
  const lines = String(text || '').replace(/\r/g, '').split('\n');
  let list = null;

  const closeList = () => {
    if (list) {
      fragment.append(list);
      list = null;
    }
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }

    const heading = trimmed.match(/^#{1,3}\s+(.+)$/);
    const unordered = trimmed.match(/^[-*]\s+(.+)$/);
    const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);

    if (heading) {
      closeList();
      const headingNode = el(heading[0].startsWith('###') ? 'h4' : heading[0].startsWith('##') ? 'h3' : 'h2', { className: 'post-heading' });
      headingNode.append(renderInlineFormattedText(heading[1]));
      fragment.append(headingNode);
    } else if (unordered || ordered) {
      if (!list) list = el(ordered ? 'ol' : 'ul', { className: 'post-list' });
      const item = el('li');
      item.append(renderInlineFormattedText((unordered || ordered)[1]));
      list.append(item);
    } else {
      closeList();
      const paragraph = el('p', { className: 'post-content post-paragraph' });
      paragraph.append(renderInlineFormattedText(trimmed));
      fragment.append(paragraph);
    }
  }
  closeList();
  return fragment;
}

const NATIVE_LANGUAGE_NAMES = {
  en: 'English', 'zh-CN': '中文', hi: 'हिन्दी', es: 'Español', ar: 'العربية', fr: 'Français', bn: 'বাংলা', pt: 'Português', ru: 'Русский', ur: 'اردو', id: 'Bahasa Indonesia', de: 'Deutsch', ja: '日本語', mr: 'मराठी', te: 'తెలుగు', tr: 'Türkçe', ta: 'தமிழ்', vi: 'Tiếng Việt', ko: '한국어', pa: 'ਪੰਜਾਬੀ', gu: 'ગુજરાતી', kn: 'ಕನ್ನಡ', ml: 'മലയാളം', fa: 'فارسی', it: 'Italiano', th: 'ไทย', ms: 'Bahasa Melayu',
};
