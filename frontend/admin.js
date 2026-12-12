(() => {
  'use strict';

  // Sync saved theme preference with main app
  const savedTheme = localStorage.getItem('samvad_theme');
  if (savedTheme === 'light' || savedTheme === 'dark') {
    document.documentElement.setAttribute('data-theme', savedTheme);
  }

  const authView = document.getElementById('admin-auth-view');
  const appView = document.getElementById('admin-app-view');
  const authTitle = document.getElementById('admin-auth-title');
  const authSubtitle = document.getElementById('admin-auth-subtitle');
  const lockedNotice = document.getElementById('admin-locked-notice');
  const loginForm = document.getElementById('admin-login-form');
  const loginPw = document.getElementById('admin-login-password');
  const loginErr = document.getElementById('admin-login-error');
  const bootstrapForm = document.getElementById('admin-bootstrap-form');
  const bootstrapPw = document.getElementById('admin-bootstrap-password');
  const bootstrapConfirm = document.getElementById('admin-bootstrap-confirm');
  const bootstrapErr = document.getElementById('admin-bootstrap-error');
  const logoutBtn = document.getElementById('admin-logout-btn');
  const toastEl = document.getElementById('admin-toast');

  const aiListEl = document.getElementById('admin-ai-list');
  const oauthListEl = document.getElementById('admin-oauth-list');
  const generalBodyEl = document.getElementById('admin-general-body');

  let currentSnapshot = null;
  let toastTimer = null;

  function showToast(message, isError = false) {
    if (!toastEl) return;
    toastEl.textContent = message;
    toastEl.classList.toggle('is-error', Boolean(isError));
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl.hidden = true;
    }, 3200);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...(options.headers || {}),
      },
      ...options,
    });
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }
    if (!resp.ok) {
      const err = new Error(data.detail || `Request failed (${resp.status})`);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function makeEyeIcon() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.9');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z');
    const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c.setAttribute('cx', '12');
    c.setAttribute('cy', '12');
    c.setAttribute('r', '3');
    svg.append(p, c);
    return svg;
  }

  function bindStaticSecretToggles() {
    document.querySelectorAll('[data-toggle-secret]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = document.getElementById(btn.dataset.toggleSecret);
        if (!target) return;
        const showing = target.type === 'text';
        target.type = showing ? 'password' : 'text';
        btn.classList.toggle('is-visible', !showing);
        btn.setAttribute('aria-label', showing ? 'Show secret' : 'Hide secret');
      });
    });
  }

  function statusBadge(field) {
    const span = document.createElement('span');
    span.className = 'admin-status-pill';
    if (!field.is_set) {
      span.classList.add('is-unset');
      span.textContent = 'Not set';
    } else if (field.source === 'admin') {
      span.classList.add('is-ok');
      span.textContent = field.secret && field.masked ? `Configured · ${field.masked}` : 'Configured · Admin';
    } else {
      span.classList.add('is-env');
      span.textContent = field.secret && field.masked ? `Env · ${field.masked}` : 'Configured · Env';
    }
    return span;
  }

  function createFieldRow(field) {
    const row = document.createElement('div');
    row.className = 'admin-kv-row';
    row.dataset.fieldKey = field.key;

    const meta = document.createElement('div');
    meta.className = 'admin-kv-meta';

    const titleLine = document.createElement('div');
    titleLine.className = 'admin-kv-title-line';

    const label = document.createElement('label');
    label.className = 'admin-kv-label';
    label.setAttribute('for', `field-${field.key}`);
    label.textContent = field.label;

    const codeKey = document.createElement('code');
    codeKey.className = 'admin-key-code';
    codeKey.textContent = field.key;

    titleLine.append(label, codeKey, statusBadge(field));

    const desc = document.createElement('p');
    desc.className = 'admin-kv-desc';
    desc.textContent = field.description || '';

    meta.append(titleLine, desc);

    const control = document.createElement('div');
    control.className = 'admin-kv-control';

    const inputWrap = document.createElement('div');
    inputWrap.className = 'admin-input-wrap';

    const input = document.createElement('input');
    input.id = `field-${field.key}`;
    input.name = field.key;
    input.type = field.secret ? 'password' : 'text';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.dataset.isSecret = field.secret ? '1' : '0';
    input.placeholder = field.secret
      ? (field.is_set ? 'Enter new value to replace existing secret' : (field.placeholder || 'Paste secret...'))
      : (field.placeholder || field.default || '');
    if (!field.secret) {
      input.value = field.value || '';
    }

    inputWrap.appendChild(input);

    if (field.secret) {
      const eyeBtn = document.createElement('button');
      eyeBtn.type = 'button';
      eyeBtn.className = 'admin-eye-btn';
      eyeBtn.setAttribute('aria-label', `Toggle visibility for ${field.label}`);
      eyeBtn.appendChild(makeEyeIcon());
      eyeBtn.addEventListener('click', () => {
        const showing = input.type === 'text';
        input.type = showing ? 'password' : 'text';
        eyeBtn.classList.toggle('is-visible', !showing);
      });
      inputWrap.appendChild(eyeBtn);
    }

    control.appendChild(inputWrap);

    if (field.is_set) {
      const clearBtn = document.createElement('button');
      clearBtn.type = 'button';
      clearBtn.className = 'admin-btn admin-btn--ghost';
      clearBtn.textContent = 'Clear';
      clearBtn.addEventListener('click', async () => {
        clearBtn.disabled = true;
        try {
          const snap = await apiFetch('/api/admin/config', {
            method: 'POST',
            body: JSON.stringify({ values: {}, clear: [field.key] }),
          });
          currentSnapshot = snap;
          renderAllPanels();
          showToast(`Cleared ${field.key}`);
        } catch (err) {
          showToast(err.message, true);
        } finally {
          clearBtn.disabled = false;
        }
      });
      control.appendChild(clearBtn);
    }

    row.append(meta, control);
    return row;
  }

  async function saveKeysFromContainer(container, keys, buttonEl) {
    const values = {};
    for (const key of keys) {
      const input = container.querySelector(`#field-${key}`);
      if (!input) continue;
      const isSecret = input.dataset.isSecret === '1';
      const val = input.value.trim();
      if (isSecret && !val) continue;
      values[key] = val;
    }

    if (Object.keys(values).length === 0) {
      showToast('Enter a value to save.');
      return;
    }

    const origText = buttonEl.textContent;
    buttonEl.disabled = true;
    buttonEl.textContent = 'Saving...';
    try {
      const snap = await apiFetch('/api/admin/config', {
        method: 'POST',
        body: JSON.stringify({ values, clear: [] }),
      });
      currentSnapshot = snap;
      renderAllPanels();
      const count = (snap.updated_keys || []).length + (snap.cleared_keys || []).length;
      showToast(count > 0 ? `Saved ${count} setting${count === 1 ? '' : 's'}.` : 'Configuration is up to date.');
    } catch (err) {
      if (err.status === 401) {
        await boot();
        return;
      }
      showToast(err.message, true);
    } finally {
      buttonEl.disabled = false;
      buttonEl.textContent = origText;
    }
  }

  function createTestButton(provider, resultEl) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'admin-btn';
    btn.textContent = 'Test Connection';
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      btn.textContent = 'Testing...';
      resultEl.hidden = false;
      resultEl.className = 'admin-test-result';
      resultEl.textContent = 'Sending probe...';
      try {
        const res = await apiFetch('/api/admin/test-ai', {
          method: 'POST',
          body: JSON.stringify({ provider }),
        });
        resultEl.className = `admin-test-result ${res.ok ? 'is-ok' : 'is-fail'}`;
        const ms = res.latency_ms ? ` · ${res.latency_ms}ms` : '';
        const modelTag = res.model ? `[${res.model}] ` : '';
        resultEl.textContent = `${res.ok ? '✓' : '✕'} ${modelTag}${res.detail}${ms}`;
      } catch (err) {
        resultEl.className = 'admin-test-result is-fail';
        resultEl.textContent = `✕ ${err.message}`;
      } finally {
        btn.disabled = false;
        btn.textContent = 'Test Connection';
      }
    });
    return btn;
  }

  function renderAiPanel() {
    if (!aiListEl || !currentSnapshot) return;
    aiListEl.innerHTML = '';
    const byKey = new Map(currentSnapshot.fields.map((f) => [f.key, f]));

    const groups = [
      {
        title: 'xAI Grok',
        provider: 'grok',
        keys: ['XAI_API_KEY', 'GROK_MODEL'],
      },
      {
        title: 'Google Gemini',
        provider: 'gemini',
        keys: ['GEMINI_API_KEY'],
      },
      {
        title: 'OpenAI',
        provider: 'openai',
        keys: ['OPENAI_API_KEY'],
      },
      {
        title: 'Google Cloud Translate',
        provider: 'google_translate',
        keys: ['GOOGLE_TRANSLATE_API_KEY'],
      },
    ];

    for (const grp of groups) {
      const card = document.createElement('section');
      card.className = 'admin-group-card';

      const head = document.createElement('div');
      head.className = 'admin-group-head';
      const h2 = document.createElement('h2');
      h2.textContent = grp.title;

      const actions = document.createElement('div');
      actions.className = 'admin-group-actions';

      const resultEl = document.createElement('div');
      resultEl.className = 'admin-test-result';
      resultEl.hidden = true;

      const testBtn = createTestButton(grp.provider, resultEl);
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'admin-btn admin-btn--primary';
      saveBtn.textContent = 'Save';
      saveBtn.addEventListener('click', () => saveKeysFromContainer(card, grp.keys, saveBtn));

      actions.append(testBtn, saveBtn);
      head.append(h2, actions);
      card.appendChild(head);

      const list = document.createElement('div');
      list.className = 'admin-kv-list';
      for (const k of grp.keys) {
        const field = byKey.get(k);
        if (field) list.appendChild(createFieldRow(field));
      }
      card.append(list, resultEl);
      aiListEl.appendChild(card);
    }
  }

  function renderOAuthPanel() {
    if (!oauthListEl || !currentSnapshot) return;
    oauthListEl.innerHTML = '';
    const byKey = new Map(currentSnapshot.fields.map((f) => [f.key, f]));
    const callbacks = currentSnapshot.callbacks || {};
    const connectors = currentSnapshot.connectors || {};

    const providers = [
      {
        id: 'meta',
        title: 'Meta (Facebook, Instagram & Threads)',
        ready: Boolean(
          (connectors.meta && connectors.meta.oauth_configured) ||
          (connectors.facebook && connectors.facebook.oauth_configured)
        ),
        callback: callbacks.meta || '',
        secondaryCallback: callbacks.threads || '',
        keys: [
          'META_APP_ID',
          'META_APP_SECRET',
          'META_SCOPES',
          'META_LOGIN_CONFIG_ID',
          'META_ACCESS_TOKEN',
          'THREADS_APP_ID',
          'THREADS_APP_SECRET',
        ],
      },
      {
        id: 'x',
        title: 'X (Twitter)',
        ready: Boolean(connectors.x && connectors.x.oauth_configured),
        callback: callbacks.x || '',
        keys: ['X_CLIENT_ID', 'X_CLIENT_SECRET', 'X_BEARER_TOKEN'],
      },
    ];

    for (const prov of providers) {
      const card = document.createElement('section');
      card.className = 'admin-group-card';

      const head = document.createElement('div');
      head.className = 'admin-group-head';

      const titleWrap = document.createElement('div');
      titleWrap.className = 'admin-group-title-wrap';
      const h2 = document.createElement('h2');
      h2.textContent = prov.title;

      const pill = document.createElement('span');
      pill.className = `admin-status-pill ${prov.ready ? 'is-ok' : 'is-unset'}`;
      pill.textContent = prov.ready ? 'OAuth Ready' : 'Disabled in UI ("Soon")';
      titleWrap.append(h2, pill);

      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'admin-btn admin-btn--primary';
      saveBtn.textContent = 'Save';
      saveBtn.addEventListener('click', () => saveKeysFromContainer(card, prov.keys, saveBtn));

      head.append(titleWrap, saveBtn);
      card.appendChild(head);

      const cbItems = [];
      if (prov.callback) cbItems.push({ label: 'Callback URI', uri: prov.callback });
      if (prov.secondaryCallback) cbItems.push({ label: 'Threads URI', uri: prov.secondaryCallback });

      for (const cbItem of cbItems) {
        const cbBar = document.createElement('div');
        cbBar.className = 'admin-callback-bar';

        const cbLabel = document.createElement('span');
        cbLabel.className = 'admin-callback-label';
        cbLabel.textContent = cbItem.label;

        const cbCode = document.createElement('code');
        cbCode.className = 'admin-callback-uri';
        cbCode.textContent = cbItem.uri;

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'admin-btn admin-btn--ghost';
        copyBtn.textContent = 'Copy';
        copyBtn.addEventListener('click', async () => {
          try {
            await navigator.clipboard.writeText(cbItem.uri);
            showToast(`${cbItem.label} copied.`);
          } catch {
            showToast('Copy failed — select and copy manually.', true);
          }
        });

        cbBar.append(cbLabel, cbCode, copyBtn);
        card.appendChild(cbBar);
      }

      const list = document.createElement('div');
      list.className = 'admin-kv-list';
      for (const k of prov.keys) {
        const field = byKey.get(k);
        if (field) list.appendChild(createFieldRow(field));
      }
      card.appendChild(list);
      oauthListEl.appendChild(card);
    }
  }

  function renderGeneralPanel() {
    if (!generalBodyEl || !currentSnapshot) return;
    generalBodyEl.innerHTML = '';
    const byKey = new Map(currentSnapshot.fields.map((f) => [f.key, f]));

    // 1. Public Base URL card
    const urlCard = document.createElement('section');
    urlCard.className = 'admin-group-card';
    const urlHead = document.createElement('div');
    urlHead.className = 'admin-group-head';
    const urlH2 = document.createElement('h2');
    urlH2.textContent = 'Deployment URL';
    const urlSave = document.createElement('button');
    urlSave.type = 'button';
    urlSave.className = 'admin-btn admin-btn--primary';
    urlSave.textContent = 'Save';
    urlSave.addEventListener('click', () => saveKeysFromContainer(urlCard, ['PUBLIC_BASE_URL'], urlSave));
    urlHead.append(urlH2, urlSave);
    urlCard.appendChild(urlHead);

    const urlList = document.createElement('div');
    urlList.className = 'admin-kv-list';
    const pubField = byKey.get('PUBLIC_BASE_URL');
    if (pubField) urlList.appendChild(createFieldRow(pubField));
    urlCard.appendChild(urlList);
    generalBodyEl.appendChild(urlCard);

    // 2. System & Connectors Health card
    const sys = currentSnapshot.system || {};
    const connectors = currentSnapshot.connectors || {};
    const healthCard = document.createElement('section');
    healthCard.className = 'admin-group-card';
    const hHead = document.createElement('div');
    hHead.className = 'admin-group-head';
    const hH2 = document.createElement('h2');
    hH2.textContent = 'System & Connectors';
    hHead.appendChild(hH2);
    healthCard.appendChild(hHead);

    const healthRows = document.createElement('div');
    healthRows.className = 'admin-kv-list';

    const dbRow = document.createElement('div');
    dbRow.className = 'admin-stat-row';
    dbRow.innerHTML = `<span>SQLite Database</span><code></code>`;
    dbRow.querySelector('code').textContent = sys.db_path || 'samvad.db';
    const dbBadge = document.createElement('span');
    dbBadge.className = `admin-status-pill ${sys.persistent_volume ? 'is-ok' : 'is-env'}`;
    dbBadge.textContent = sys.persistent_volume ? 'Persistent Volume' : 'Local Storage';
    dbRow.appendChild(dbBadge);
    healthRows.appendChild(dbRow);

    const connRow = document.createElement('div');
    connRow.className = 'admin-stat-row admin-stat-row--wrap';
    const connLabel = document.createElement('span');
    connLabel.textContent = 'Connectors';
    const chips = document.createElement('div');
    chips.className = 'admin-chip-grid';

    const names = [
      ['bluesky', 'Bluesky'],
      ['mastodon', 'Mastodon'],
      ['reddit', 'Reddit'],
      ['rss', 'RSS'],
      ['meta', 'Meta'],
      ['x', 'X'],
    ];
    for (const [key, title] of names) {
      const info = connectors[key] || {};
      const chip = document.createElement('span');
      const ready = Boolean(info.oauth_configured || info.ready);
      chip.className = `admin-status-pill ${ready ? 'is-ok' : 'is-unset'}`;
      chip.textContent = `${title}${info.connected ? ' · Connected' : (ready ? ' · Ready' : ' · Soon')}`;
      chips.appendChild(chip);
    }
    connRow.append(connLabel, chips);
    healthRows.appendChild(connRow);

    healthCard.appendChild(healthRows);
    generalBodyEl.appendChild(healthCard);

    // 3. Admin Access Card
    const pwCard = document.createElement('section');
    pwCard.className = 'admin-group-card';
    const pwHead = document.createElement('div');
    pwHead.className = 'admin-group-head';
    const pwH2 = document.createElement('h2');
    pwH2.textContent = 'Admin Access';
    pwHead.appendChild(pwH2);
    pwCard.appendChild(pwHead);

    if (currentSnapshot.password_source === 'env') {
      const note = document.createElement('p');
      note.className = 'admin-kv-desc';
      note.textContent = 'Admin password is managed by the server ADMIN_PASSWORD environment variable. Update it in your hosting dashboard (e.g. Railway Variables) to rotate access.';
      pwCard.appendChild(note);
    } else {
      const form = document.createElement('form');
      form.className = 'admin-pw-form';

      const curInput = document.createElement('input');
      curInput.type = 'password';
      curInput.placeholder = 'Current password';
      curInput.autocomplete = 'current-password';
      curInput.required = true;

      const nextInput = document.createElement('input');
      nextInput.type = 'password';
      nextInput.placeholder = 'New password (min 8 chars)';
      nextInput.autocomplete = 'new-password';
      nextInput.minLength = 8;
      nextInput.required = true;

      const submitBtn = document.createElement('button');
      submitBtn.type = 'submit';
      submitBtn.className = 'admin-btn admin-btn--primary';
      submitBtn.textContent = 'Update Password';

      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        submitBtn.disabled = true;
        try {
          await apiFetch('/api/admin/password', {
            method: 'POST',
            body: JSON.stringify({
              current_password: curInput.value,
              new_password: nextInput.value,
            }),
          });
          curInput.value = '';
          nextInput.value = '';
          showToast('Admin password updated.');
        } catch (err) {
          showToast(err.message, true);
        } finally {
          submitBtn.disabled = false;
        }
      });

      form.append(curInput, nextInput, submitBtn);
      pwCard.appendChild(form);
    }
    generalBodyEl.appendChild(pwCard);
  }

  function renderAllPanels() {
    renderAiPanel();
    renderOAuthPanel();
    renderGeneralPanel();
  }

  async function loadDashboard() {
    const snap = await apiFetch('/api/admin/config', { method: 'GET' });
    currentSnapshot = snap;
    authView.hidden = true;
    appView.hidden = false;
    renderAllPanels();
  }

  function showAuthState(status) {
    appView.hidden = true;
    authView.hidden = false;
    lockedNotice.hidden = true;
    loginForm.hidden = true;
    bootstrapForm.hidden = true;
    loginErr.hidden = true;
    bootstrapErr.hidden = true;

    if (status.needs_setup && status.allow_bootstrap) {
      authTitle.textContent = 'Set up Samvad Admin';
      authSubtitle.textContent = 'Create a local admin password to manage AI keys and OAuth apps.';
      bootstrapForm.hidden = false;
      bootstrapPw.focus();
    } else if (status.needs_setup && !status.allow_bootstrap) {
      authTitle.textContent = 'Admin Console Locked';
      authSubtitle.textContent = 'App-level configuration requires an administrator password.';
      lockedNotice.hidden = false;
    } else {
      authTitle.textContent = 'Sign in to Admin';
      authSubtitle.textContent = 'Manage app-level AI engines, OAuth credentials, and server configuration.';
      loginForm.hidden = false;
      loginPw.focus();
    }
  }

  async function boot() {
    try {
      const status = await apiFetch('/api/admin/status', { method: 'GET' });
      if (status.authenticated) {
        await loadDashboard();
      } else {
        showAuthState(status);
      }
    } catch (err) {
      showToast(err.message || 'Unable to reach admin API.', true);
    }
  }

  // Navigation tab switching
  document.querySelectorAll('[data-admin-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.adminTab;
      document.querySelectorAll('[data-admin-tab]').forEach((b) => {
        const active = b.dataset.adminTab === tab;
        b.classList.toggle('is-active', active);
        if (active) b.setAttribute('aria-current', 'page');
        else b.removeAttribute('aria-current');
      });
      document.querySelectorAll('[data-admin-panel]').forEach((panel) => {
        panel.hidden = panel.dataset.adminPanel !== tab;
      });
    });
  });

  loginForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    loginErr.hidden = true;
    try {
      await apiFetch('/api/admin/login', {
        method: 'POST',
        body: JSON.stringify({ password: loginPw.value }),
      });
      loginPw.value = '';
      await loadDashboard();
    } catch (err) {
      loginErr.textContent = err.message;
      loginErr.hidden = false;
    }
  });

  bootstrapForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    bootstrapErr.hidden = true;
    if (bootstrapPw.value !== bootstrapConfirm.value) {
      bootstrapErr.textContent = 'Passwords do not match.';
      bootstrapErr.hidden = false;
      return;
    }
    try {
      await apiFetch('/api/admin/bootstrap', {
        method: 'POST',
        body: JSON.stringify({ password: bootstrapPw.value }),
      });
      bootstrapPw.value = '';
      bootstrapConfirm.value = '';
      showToast('Admin password saved.');
      await loadDashboard();
    } catch (err) {
      bootstrapErr.textContent = err.message;
      bootstrapErr.hidden = false;
    }
  });

  logoutBtn.addEventListener('click', async () => {
    try {
      await apiFetch('/api/admin/logout', { method: 'POST' });
    } catch {
      // Ignore network errors on sign out
    }
    currentSnapshot = null;
    await boot();
  });

  bindStaticSecretToggles();
  boot();
})();
