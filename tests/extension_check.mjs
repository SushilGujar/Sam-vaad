import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..');

test('Manifest V3 extension passes structural validation', () => {
  const manifestPath = path.join(root, 'extension', 'manifest.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));

  assert.equal(manifest.manifest_version, 3);
  assert.ok(manifest.action, 'manifest must define action');
  assert.ok(manifest.side_panel?.default_path, 'manifest must define side_panel.default_path');
  assert.ok(manifest.background?.service_worker, 'manifest must define MV3 service_worker');

  for (const [size, relPath] of Object.entries(manifest.icons)) {
    const full = path.join(root, 'extension', relPath);
    assert.ok(fs.existsSync(full), `Missing icon ${relPath}`);
    const buf = fs.readFileSync(full);
    assert.equal(buf.subarray(0, 4).toString('hex'), '89504e47', `${relPath} must be PNG`);
    const width = buf.readUInt32BE(16);
    const height = buf.readUInt32BE(20);
    assert.equal(width, Number(size), `Icon width mismatch for ${relPath}`);
    assert.equal(height, Number(size), `Icon height mismatch for ${relPath}`);
  }
});

test('Service worker and UI files obey MV3 & CSP rules', () => {
  const sw = fs.readFileSync(path.join(root, 'extension', 'background', 'service-worker.js'), 'utf8');
  assert.ok(sw.includes('openPanelOnActionClick'), 'Must use openPanelOnActionClick');
  assert.ok(!sw.includes('openPanelOnActionIconClick'), 'Must not use invalid property name');
  assert.ok(!sw.includes('.then('), 'Must use async/await instead of .then()');

  const spHtml = fs.readFileSync(path.join(root, 'extension', 'sidepanel', 'sidepanel.html'), 'utf8');
  assert.ok(!/onclick=|onload=|<script>\s*\S/i.test(spHtml), 'Sidepanel HTML must have no inline JS');

  const webHtml = fs.readFileSync(path.join(root, 'frontend', 'index.html'), 'utf8');
  assert.ok(webHtml.includes('<meta name="color-scheme" content="light dark">'));
  assert.ok(webHtml.includes('id="profile-dialog"'), 'Filters must live inside profile-dialog');
  assert.ok(webHtml.includes('id="compose-dialog"'), 'Compose dialog must exist');
  assert.ok(webHtml.includes('id="header-lang-select"'), 'Quick header language switcher must exist');
  assert.ok(webHtml.includes('id="wizard-skip-btn"'), 'Wizard must allow skipping optional steps');
  assert.ok(webHtml.includes('id="wizard-prev-btn"'), 'Wizard must have Back navigation');
  assert.ok(webHtml.includes('class="feed-nav-dock"'), 'Feed must include subtle quick-navigation dock');
  assert.ok(webHtml.includes('class="account-connect-icons"'), 'Optional connections must use icon-only grid');
  assert.ok(!webHtml.includes('class="account-connect-grid"'), 'Old text-row connection grid must be removed');
  assert.ok(!/onclick=|onload=/i.test(webHtml), 'Web index.html must have no inline event handlers');
});
