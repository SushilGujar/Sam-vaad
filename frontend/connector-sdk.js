// Samvad Pluggable JavaScript Connector SDK (v1)
// Allows users and community developers to connect YouTube channels, Substacks,
// podcasts, JSON feeds, or arbitrary niche sites via sandboxed Web Workers.

const STORAGE_CUSTOM_CONNECTORS = 'samvad_custom_connectors';
const SDK_CACHE_TTL_MS = 180_000;
const _sdkResultCache = new Map();

export const DEFAULT_SDK_STARTERS = [
  {
    id: 'starter-yt-3b1b',
    name: '3Blue1Brown',
    kind: 'youtube',
    feedUrl: 'https://www.youtube.com/feeds/videos.xml?channel_id=UCYO_jab_esuFRV4b17AJtAw',
    siteUrl: 'https://www.youtube.com/@3blue1brown',
    topic: 'Science',
    enabled: true,
  },
  {
    id: 'starter-yt-veritasium',
    name: 'Veritasium',
    kind: 'youtube',
    feedUrl: 'https://www.youtube.com/feeds/videos.xml?channel_id=UCHnyfMqiRRG1u-2MsSQLbXA',
    siteUrl: 'https://www.youtube.com/@veritasium',
    topic: 'Science',
    enabled: true,
  },
  {
    id: 'starter-sub-pragmatic',
    name: 'The Pragmatic Engineer',
    kind: 'substack',
    feedUrl: 'https://newsletter.pragmaticengineer.com/feed',
    siteUrl: 'https://newsletter.pragmaticengineer.com',
    topic: 'Engineering',
    enabled: true,
  },
  {
    id: 'starter-sub-oneusefulthing',
    name: 'One Useful Thing',
    kind: 'substack',
    feedUrl: 'https://www.oneusefulthing.org/feed',
    siteUrl: 'https://www.oneusefulthing.org',
    topic: 'AI',
    enabled: true,
  },
  {
    id: 'starter-pod-changelog',
    name: 'The Changelog',
    kind: 'podcast',
    feedUrl: 'https://changelog.com/podcast/feed',
    siteUrl: 'https://changelog.com/podcast',
    topic: 'Engineering',
    enabled: true,
  },
];

export const STARTER_CONNECTOR_CODE = `// Samvad Connector SDK v1
// Available helpers on ctx:
//   ctx.config                -> { name, feedUrl, topic, kind }
//   await ctx.fetchFeed(url)  -> { title, items: [{ id, title, description, link, pubDate, author, imageUrl, audioUrl, videoId }] }
//   await ctx.fetchJson(url)  -> Parsed JSON via Samvad CORS-safe proxy
//   await ctx.fetchText(url)  -> Raw XML/HTML/text via Samvad CORS-safe proxy
//   await ctx.stripHtml(html) -> Clean plain-text extraction

export async function fetchPosts(ctx) {
  const feed = await ctx.fetchFeed(ctx.config.feedUrl);
  return (feed.items || []).map((item) => {
    const media = [];
    if (item.videoId && item.imageUrl) {
      media.push({ type: 'video_poster', url: item.link, thumbnail: item.imageUrl, alt: item.title });
    } else if (item.audioUrl) {
      media.push({ type: 'audio', url: item.audioUrl, alt: item.title });
    } else if (item.imageUrl) {
      media.push({ type: 'image', url: item.imageUrl, alt: item.title });
    }
    return {
      id: item.id,
      author: item.author || ctx.config.name || feed.title || 'Custom Feed',
      text: item.description ? \`\${item.title}\\n\\n\${item.description}\` : item.title,
      url: item.link,
      created_at: item.pubDate,
      media,
    };
  });
}`;

function stableId(seed) {
  let h = 0x811c9dc5;
  const s = String(seed || '');
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).padStart(8, '0');
}

export function stripHtmlToText(rawHtml) {
  if (!rawHtml) return '';
  try {
    const doc = new DOMParser().parseFromString(String(rawHtml), 'text/html');
    return (doc.body?.textContent || '').replace(/\s+/g, ' ').trim();
  } catch {
    return String(rawHtml).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
  }
}

export function parseFeedText(rawText, fallbackTitle = 'Custom Feed') {
  const trimmed = String(rawText || '').trim();
  if (!trimmed) return { title: fallbackTitle, items: [] };

  // JSON Feed (https://jsonfeed.org/version/1.1) or generic item array
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    try {
      const parsed = JSON.parse(trimmed);
      const list = Array.isArray(parsed) ? parsed : (parsed.items || parsed.entries || []);
      const title = (!Array.isArray(parsed) && parsed.title) ? String(parsed.title) : fallbackTitle;
      const items = list.slice(0, 20).map((it, idx) => {
        const rawBody = it.content_text || stripHtmlToText(it.content_html || it.summary || '');
        return {
          id: String(it.id || it.url || `json-${stableId(`${title}:${idx}:${it.title || rawBody}`)}`),
          title: String(it.title || '').trim() || rawBody.slice(0, 90),
          description: rawBody.slice(0, 900),
          link: String(it.url || it.external_url || '').trim(),
          pubDate: String(it.date_published || it.date_modified || new Date().toISOString()),
          author: String(it.author?.name || it.authors?.[0]?.name || title),
          imageUrl: String(it.image || it.banner_image || '').trim(),
          audioUrl: String(
            (Array.isArray(it.attachments) ? it.attachments.find((a) => String(a.mime_type || '').startsWith('audio/'))?.url : '') || ''
          ).trim(),
          videoId: '',
        };
      });
      return { title, items };
    } catch {
      // Fall through to XML parser
    }
  }

  const doc = new DOMParser().parseFromString(trimmed, 'text/xml');
  const rssItems = [...doc.querySelectorAll('channel > item, item')];
  if (rssItems.length) {
    const channelTitle = (doc.querySelector('channel > title')?.textContent || fallbackTitle).trim();
    const items = rssItems.slice(0, 20).map((item, idx) => {
      const title = stripHtmlToText(item.querySelector('title')?.textContent || '');
      const link = (item.querySelector('link')?.textContent || '').trim();
      const descRaw = item.querySelector('description')?.textContent || item.getElementsByTagNameNS('*', 'encoded')[0]?.textContent || '';
      const description = stripHtmlToText(descRaw).slice(0, 900);
      const pubRaw = (item.querySelector('pubDate')?.textContent || '').trim();
      let pubDate = new Date().toISOString();
      if (pubRaw) {
        const dt = Date.parse(pubRaw);
        if (Number.isFinite(dt)) pubDate = new Date(dt).toISOString();
      }
      let imageUrl = '';
      let audioUrl = '';
      for (const enc of item.querySelectorAll('enclosure')) {
        const u = (enc.getAttribute('url') || '').trim();
        const t = (enc.getAttribute('type') || '').toLowerCase();
        if (!u) continue;
        if (t.startsWith('audio/') || /\.(mp3|m4a|ogg|opus|aac)(\?|$)/i.test(u)) audioUrl = audioUrl || u;
        else if (t.startsWith('image/') || /\.(jpg|jpeg|png|webp|gif)(\?|$)/i.test(u)) imageUrl = imageUrl || u;
      }
      let bestImageWidth = -1;
      for (const mNode of [...item.getElementsByTagNameNS('*', 'thumbnail'), ...item.getElementsByTagNameNS('*', 'content')]) {
        const u = (mNode.getAttribute('url') || '').trim();
        if (!u) continue;
        const t = (mNode.getAttribute('type') || '').toLowerCase();
        const med = (mNode.getAttribute('medium') || '').toLowerCase();
        if (med === 'audio' || t.startsWith('audio/')) audioUrl = audioUrl || u;
        else {
          const wAttr = Number(mNode.getAttribute('width') || 0);
          const qMatch = u.match(/[?&](?:width|w|imwidth)=(\d{2,4})\b/i);
          const wScore = wAttr || (qMatch ? Number(qMatch[1]) : 0);
          if (!imageUrl || wScore > bestImageWidth) {
            imageUrl = u;
            bestImageWidth = wScore;
          }
        }
      }
      return {
        id: String(item.querySelector('guid')?.textContent || link || `${idx}-${title}`).trim(),
        title,
        description,
        link,
        pubDate,
        author: channelTitle,
        imageUrl,
        audioUrl,
        videoId: '',
      };
    });
    return { title: channelTitle, items };
  }

  // Atom (YouTube channels, blogs, GitHub releases)
  const atomEntries = [...doc.querySelectorAll('entry')];
  const feedTitle = (doc.querySelector('feed > title, title')?.textContent || fallbackTitle).trim();
  const items = atomEntries.slice(0, 20).map((entry, idx) => {
    const title = stripHtmlToText(entry.querySelector('title')?.textContent || '');
    const linkEl = entry.querySelector('link[href]');
    const link = (linkEl?.getAttribute('href') || '').trim();
    const author = (entry.querySelector('author > name')?.textContent || feedTitle).trim();
    const descRaw =
      entry.querySelector('content')?.textContent ||
      entry.querySelector('summary')?.textContent ||
      entry.getElementsByTagNameNS('*', 'description')[0]?.textContent ||
      '';
    const description = stripHtmlToText(descRaw).slice(0, 900);
    const updatedRaw = (entry.querySelector('published, updated')?.textContent || '').trim();
    const pubDate = updatedRaw && Number.isFinite(Date.parse(updatedRaw))
      ? new Date(Date.parse(updatedRaw)).toISOString()
      : new Date().toISOString();
    const videoId = (entry.getElementsByTagNameNS('*', 'videoId')[0]?.textContent || '').trim();
    let imageUrl = '';
    const thumbEl = entry.getElementsByTagNameNS('*', 'thumbnail')[0];
    if (videoId) {
      imageUrl = `https://i.ytimg.com/vi/${videoId}/maxresdefault.jpg`;
    } else if (thumbEl?.getAttribute('url')) {
      imageUrl = thumbEl.getAttribute('url').trim();
    }
    return {
      id: String(entry.querySelector('id')?.textContent || link || `${idx}-${title}`).trim(),
      title,
      description,
      link,
      pubDate,
      author,
      imageUrl,
      audioUrl: '',
      videoId,
    };
  });
  return { title: feedTitle, items };
}

async function proxyFetchUrl(url) {
  const resp = await fetch('/api/connectors/fetch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (err?.detail) detail = err.detail;
    } catch {
      // Ignore JSON error
    }
    throw new Error(detail);
  }
  return resp.json();
}

function buildWorkerBootstrap(userCode) {
  // Support `export async function fetchPosts` cleanly inside classic Worker script
  const transformed = String(userCode || '').replace(/\bexport\s+(?=(?:async\s+)?function\s+|const\s+|let\s+|var\s+)/g, '');
  return `'use strict';
const selfGlobal = self;
try { Object.defineProperty(selfGlobal, 'indexedDB', { value: undefined }); } catch {}
let rpcSeq = 0;
const pending = new Map();
function rpc(method, arg) {
  return new Promise((resolve, reject) => {
    const id = ++rpcSeq;
    pending.set(id, { resolve, reject });
    selfGlobal.postMessage({ type: 'rpc', id, method, arg });
  });
}
${transformed}
selfGlobal.onmessage = async (ev) => {
  const msg = ev.data || {};
  if (msg.type === 'rpc_res') {
    const h = pending.get(msg.id);
    if (!h) return;
    pending.delete(msg.id);
    if (msg.error) h.reject(new Error(msg.error));
    else h.resolve(msg.value);
    return;
  }
  if (msg.type === 'run') {
    try {
      const fn = typeof fetchPosts === 'function'
        ? fetchPosts
        : (typeof samvadConnector === 'object' && typeof samvadConnector.fetchPosts === 'function' ? samvadConnector.fetchPosts : null);
      if (!fn) throw new Error('Connector must define async function fetchPosts(ctx)');
      const ctx = {
        config: msg.config || {},
        fetchText: (url) => rpc('fetchText', String(url || '')),
        fetchJson: (url) => rpc('fetchJson', String(url || '')),
        fetchFeed: (url) => rpc('fetchFeed', String(url || '')),
        stripHtml: (html) => rpc('stripHtml', String(html || '')),
      };
      const result = await fn(ctx);
      selfGlobal.postMessage({ type: 'done', items: Array.isArray(result) ? result : [] });
    } catch (err) {
      selfGlobal.postMessage({ type: 'err', error: err?.message || String(err) });
    }
  }
};`;
}

export async function runConnectorInSandbox(connector, timeoutMs = 8000) {
  const code = (connector.code || '').trim() || STARTER_CONNECTOR_CODE;
  const srcBlob = new Blob([buildWorkerBootstrap(code)], { type: 'application/javascript' });
  const workerUrl = URL.createObjectURL(srcBlob);
  const worker = new Worker(workerUrl);

  try {
    const rawItems = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        worker.terminate();
        reject(new Error(`Connector timed out after ${timeoutMs}ms`));
      }, timeoutMs);

      const finish = (fn, val) => {
        clearTimeout(timer);
        worker.terminate();
        fn(val);
      };

      worker.onerror = (ev) => finish(reject, new Error(ev.message || 'Worker syntax/runtime error'));
      worker.onmessage = async (ev) => {
        const msg = ev.data || {};
        if (msg.type === 'done') {
          finish(resolve, msg.items);
          return;
        }
        if (msg.type === 'err') {
          finish(reject, new Error(msg.error || 'Connector failed'));
          return;
        }
        if (msg.type === 'rpc') {
          try {
            let value;
            if (msg.method === 'stripHtml') {
              value = stripHtmlToText(msg.arg);
            } else if (msg.method === 'fetchText') {
              const res = await proxyFetchUrl(msg.arg);
              value = res.body;
            } else if (msg.method === 'fetchJson') {
              const res = await proxyFetchUrl(msg.arg);
              value = JSON.parse(res.body);
            } else if (msg.method === 'fetchFeed') {
              const res = await proxyFetchUrl(msg.arg);
              value = parseFeedText(res.body, connector.name || 'Custom Feed');
            } else {
              throw new Error(`Unsupported SDK method: ${msg.method}`);
            }
            worker.postMessage({ type: 'rpc_res', id: msg.id, value });
          } catch (err) {
            worker.postMessage({ type: 'rpc_res', id: msg.id, error: err?.message || String(err) });
          }
        }
      };

      worker.postMessage({
        type: 'run',
        config: {
          id: connector.id,
          name: connector.name,
          kind: connector.kind,
          feedUrl: connector.feedUrl,
          topic: connector.topic || connector.kind,
        },
      });
    });

    const kindLabel = String(connector.kind || 'rss').toLowerCase();
    const topic = connector.topic || (
      kindLabel === 'youtube' ? 'YouTube' :
      kindLabel === 'substack' ? 'Substack' :
      kindLabel === 'podcast' ? 'Podcast' : 'Custom'
    );

    return rawItems.map((item, idx) => {
      const link = String(item.url || connector.feedUrl || '').trim();
      const validLink = /^https?:\/\//i.test(link) ? link : '';
      const text = String(item.text || item.title || '').trim();
      if (!text) return null;
      const author = String(item.author || connector.name || 'SDK Connector').trim();
      const media = Array.isArray(item.media) ? item.media.filter((m) => m && m.url) : [];
      const mediaType = media.length === 1 ? media[0].type : (media.length > 1 ? 'mixed' : 'text');
      const digest = stableId(`${connector.id}|${item.id || validLink || text}`);
      return {
        id: `sdk-${connector.id}-${digest}`,
        platform: 'rss',
        author,
        author_handle: `@${author.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'source'}`,
        text: text.slice(0, 1400),
        url: validLink,
        created_at: item.created_at || new Date().toISOString(),
        external_urls: validLink ? [validLink] : [],
        media_type: mediaType,
        metadata: {
          topic,
          sdk_connector_id: connector.id,
          sdk_kind: kindLabel,
          ...(media.length ? { media } : {}),
        },
      };
    }).filter(Boolean);
  } finally {
    URL.revokeObjectURL(workerUrl);
  }
}

export function loadCustomConnectors() {
  try {
    const rawStr = localStorage.getItem(STORAGE_CUSTOM_CONNECTORS);
    if (rawStr === null) {
      const seeded = DEFAULT_SDK_STARTERS.map((s) => createConnectorRecord(s));
      saveCustomConnectors(seeded);
      return seeded;
    }
    const raw = JSON.parse(rawStr || '[]');
    if (!Array.isArray(raw)) return [];
    let upgraded = false;
    const synced = raw.map((rec) => {
      if (rec && typeof rec.code === 'string' && rec.code.includes('(feed.items || []).slice(0, 5)')) {
        upgraded = true;
        return { ...rec, code: STARTER_CONNECTOR_CODE };
      }
      return rec;
    });
    if (upgraded) saveCustomConnectors(synced);
    return synced;
  } catch {
    return DEFAULT_SDK_STARTERS.map((s) => createConnectorRecord(s));
  }
}

export function saveCustomConnectors(list) {
  try {
    localStorage.setItem(STORAGE_CUSTOM_CONNECTORS, JSON.stringify(list || []));
  } catch {
    // Ignore storage limits
  }
}

export function createConnectorRecord({ id, name, kind = 'rss', feedUrl = '', siteUrl = '', topic = '', code = '', enabled = true }) {
  return {
    id: id || `conn-${stableId(`${name}|${feedUrl}|${Date.now()}`)}`,
    name: String(name || 'Custom Connector').trim(),
    kind: String(kind || 'rss').toLowerCase(),
    feedUrl: String(feedUrl || '').trim(),
    siteUrl: String(siteUrl || '').trim(),
    topic: String(topic || '').trim(),
    code: String(code || '').trim() || STARTER_CONNECTOR_CODE,
    enabled: Boolean(enabled),
  };
}

export async function resolveAndAddConnector(input, kind = 'auto') {
  const resp = await fetch('/api/connectors/resolve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ input, kind }),
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (err?.detail) detail = err.detail;
    } catch {
      // Ignore
    }
    throw new Error(detail);
  }
  const resolved = await resp.json();
  return createConnectorRecord({
    name: resolved.title || 'Custom Feed',
    kind: resolved.kind || kind,
    feedUrl: resolved.feed_url,
    siteUrl: resolved.site_url || resolved.feed_url,
  });
}

export async function fetchAllCustomConnectorPosts({ force = false } = {}) {
  const connectors = loadCustomConnectors().filter((c) => c.enabled !== false);
  if (!connectors.length) return { posts: [], statusById: {} };

  const now = Date.now();
  const statusById = {};
  const posts = [];

  await Promise.all(
    connectors.map(async (conn) => {
      const cached = _sdkResultCache.get(conn.id);
      if (!force && cached && now - cached.ts < SDK_CACHE_TTL_MS && cached.sig === `${conn.feedUrl}|${conn.code}`) {
        posts.push(...cached.posts);
        statusById[conn.id] = { ok: true, count: cached.posts.length };
        return;
      }
      try {
        const items = await runConnectorInSandbox(conn);
        _sdkResultCache.set(conn.id, { ts: Date.now(), sig: `${conn.feedUrl}|${conn.code}`, posts: items });
        posts.push(...items);
        statusById[conn.id] = { ok: true, count: items.length };
      } catch (err) {
        statusById[conn.id] = { ok: false, count: 0, error: err?.message || 'Error' };
      }
    })
  );

  return { posts, statusById };
}

export function invalidateConnectorCache(connectorId = null) {
  if (connectorId) _sdkResultCache.delete(connectorId);
  else _sdkResultCache.clear();
}
