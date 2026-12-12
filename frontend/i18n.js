// Lightweight, staged localization (i18n) runtime for Samvad.
// Add new UI locales incrementally by dropping `/assets/locales/<code>.json`
// and registering `<code>` in SUPPORTED_UI_LOCALES. Unrolled locales fall back
// cleanly to English UI chrome while still translating feed posts.

export const DEFAULT_LOCALE = 'en';
export const SUPPORTED_UI_LOCALES = new Set(['en', 'es']);
export const RTL_LOCALES = new Set(['ar', 'ur', 'fa', 'he']);

const LOCALE_VERSION = '25';
const cache = new Map();

let currentLocale = DEFAULT_LOCALE;
let baseMessages = {};
let activeMessages = {};

async function fetchDictionary(code) {
  if (cache.has(code)) return cache.get(code);
  try {
    const resp = await fetch(`/assets/locales/${encodeURIComponent(code)}.json?v=${LOCALE_VERSION}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    cache.set(code, data);
    return data;
  } catch {
    return null;
  }
}

export function resolveUiLocale(requested) {
  const norm = String(requested || '').trim();
  if (SUPPORTED_UI_LOCALES.has(norm)) return norm;
  const short = norm.split('-')[0].toLowerCase();
  if (SUPPORTED_UI_LOCALES.has(short)) return short;
  return DEFAULT_LOCALE;
}

export async function initLocale(requested) {
  baseMessages = (await fetchDictionary(DEFAULT_LOCALE)) || {};
  return setLocale(requested);
}

export async function setLocale(requested) {
  const uiCode = resolveUiLocale(requested);
  currentLocale = uiCode;
  if (uiCode === DEFAULT_LOCALE) {
    activeMessages = baseMessages;
  } else {
    activeMessages = (await fetchDictionary(uiCode)) || baseMessages;
  }
  const langTag = String(requested || uiCode).trim() || DEFAULT_LOCALE;
  document.documentElement.lang = langTag;
  const baseLang = langTag.split('-')[0].toLowerCase();
  document.documentElement.dir = RTL_LOCALES.has(baseLang) ? 'rtl' : 'ltr';
  applyDomTranslations(document);
  return currentLocale;
}

export function getLocale() {
  return currentLocale;
}

export function t(key, vars = null) {
  let str = activeMessages[key] ?? baseMessages[key] ?? key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      str = str.replaceAll(`{${k}}`, String(v));
    }
  }
  return str;
}

export function applyDomTranslations(root = document) {
  for (const node of root.querySelectorAll('[data-i18n]')) {
    const key = node.getAttribute('data-i18n');
    if (key) node.textContent = t(key);
  }
  for (const node of root.querySelectorAll('[data-i18n-placeholder]')) {
    const key = node.getAttribute('data-i18n-placeholder');
    if (key) node.setAttribute('placeholder', t(key));
  }
  for (const node of root.querySelectorAll('[data-i18n-aria-label]')) {
    const key = node.getAttribute('data-i18n-aria-label');
    if (key) node.setAttribute('aria-label', t(key));
  }
  for (const node of root.querySelectorAll('[data-i18n-title]')) {
    const key = node.getAttribute('data-i18n-title');
    if (key) node.setAttribute('title', t(key));
  }
  if (root === document && activeMessages['app.title']) {
    document.title = t('app.title');
  }
}
