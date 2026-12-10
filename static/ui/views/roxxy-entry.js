/* Roxxy standalone view module. Migrated from templates/roxxy.html inline script. */
const ROXXY_SOURCE_DEFS = [
  { key: 'jav', label: 'JAV' },
  { key: 'english_adult', label: 'English Adult' },
  { key: 'onlyfans', label: 'OnlyFans' },
  { key: 'indo_movie', label: 'Indonesia Movies' },
  { key: 'donghua', label: 'Donghua' },
];
const ROXXY_SOURCE_LABELS = Object.fromEntries(ROXXY_SOURCE_DEFS.map(s => [s.key, s.label]));
let manifestSources = ROXXY_SOURCE_DEFS.map(s => ({ ...s, configured: false, catalog_count: 0, error: '' }));
let selectedSource = 'english_adult';
let catalogs = [], selectedCatalog = null, selectedMeta = null, selectedEpisode = null;
const $ = id => document.getElementById(id);

// ---- Persisted Roxxy UI state (source/catalog/genre/query/tab/sort) ----
const ROXXY_STATE_KEY = 'tbh.roxxy.ui.v1';
function loadRoxxyUiState() {
  try {
    const raw = localStorage.getItem(ROXXY_STATE_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch (e) { return {}; }
}
const roxxyUiState = loadRoxxyUiState();
function persistUiState(partial) {
  try {
    Object.assign(roxxyUiState, partial || {});
    localStorage.setItem(ROXXY_STATE_KEY, JSON.stringify(roxxyUiState));
  } catch (e) { /* storage may be unavailable; state stays in memory */ }
}

function setStatus(msg) {
  $('status').textContent = msg;
}

// Drawer & Modal Controls
function rememberRoxxyFocus() {
  window._roxxyLastFocus = document.activeElement;
}
function restoreRoxxyFocus() {
  const el = window._roxxyLastFocus;
  if (el && document.contains(el) && !roxxyTopPanel()) {
    try { el.focus(); } catch (e) { /* focus target may have been re-rendered */ }
  }
}
function openSettings() {
  rememberRoxxyFocus();
  $('settings-panel').classList.remove('hidden');
  requestAnimationFrame(() => $('settings-panel').classList.remove('translate-x-full'));
  $('settings-overlay').classList.remove('hidden');
  requestAnimationFrame(() => $('settings-overlay').classList.remove('opacity-0'));
  setTimeout(() => $('settings-panel').querySelector('input, button')?.focus(), 60);
}
function closeSettings() {
  $('settings-panel').classList.add('translate-x-full');
  $('settings-overlay').classList.add('opacity-0');
  setTimeout(() => { $('settings-panel').classList.add('hidden'); $('settings-overlay').classList.add('hidden'); restoreRoxxyFocus(); }, 300);
}

function openDownloadDrawer() {
  rememberRoxxyFocus();
  $('download-center').classList.remove('hidden');
  $('download-center').classList.add('flex');
  requestAnimationFrame(() => $('download-center').classList.remove('translate-x-full'));
  $('download-overlay').classList.remove('hidden');
  requestAnimationFrame(() => $('download-overlay').classList.remove('opacity-0'));
  setTimeout(() => $('download-center').querySelector('button')?.focus(), 60);
}
function closeDownloadDrawer() {
  $('download-center').classList.add('translate-x-full');
  $('download-overlay').classList.add('opacity-0');
  setTimeout(() => { $('download-center').classList.add('hidden'); $('download-center').classList.remove('flex'); $('download-overlay').classList.add('hidden'); restoreRoxxyFocus(); }, 300);
}

function showDownloadTab(which) {
  const local = which === 'local';
  $('local-tab-content').classList.toggle('hidden', !local);
  $('torbox-tab-content').classList.toggle('hidden', local);
  $('tab-local').className = 'rounded-lg py-2 text-xs font-bold transition ' + (local ? 'bg-sky-500 text-slate-950' : 'text-slate-400 hover:text-white');
  $('tab-torbox').className = 'rounded-lg py-2 text-xs font-bold transition ' + (!local ? 'bg-sky-500 text-slate-950' : 'text-slate-400 hover:text-white');
  persistUiState({ tab: local ? 'local' : 'torbox' });
}

function esc(v) { return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
async function api(url) { const r = await fetch(url); const j = await r.json(); if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`); return j; }
async function apiPost(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json();
  if (!r.ok || !j.ok) throw new Error(j.error || j.message || `HTTP ${r.status}`);
  return j;
}

async function loadConfig() {
  try {
    const j = await api('/api/roxxy/config');
    $('config-state').textContent = j.configured ? `Connected` : 'Belum dikonfigurasi';
    $('download-path').value = j.download_path || $('download-path').value;
    for (const source of ROXXY_SOURCE_DEFS) {
      const state = $(`manifest-state-${source.key}`);
      const info = (j.manifests || {})[source.key] || {};
      if (state) state.textContent = info.configured ? `Tersambung: ${info.display || 'manifest'}` : 'Belum diatur.';
      const known = manifestSources.find(s => s.key === source.key);
      if (known) known.configured = !!info.configured;
    }
    // Reflect the saved slots in the Sumber dropdown before catalogs are loaded.
    renderSourceOptions();
  } catch (e) { $('config-state').textContent = e.message; }
}

async function saveConfig() {
  try {
    const manifests = {};
    for (const source of ROXXY_SOURCE_DEFS) {
      const value = ($(`manifest-url-${source.key}`)?.value || '').trim();
      if (value) manifests[source.key] = value;
    }
    const r = await fetch('/api/roxxy/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ manifests, download_path: $('download-path').value }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error);
    for (const source of ROXXY_SOURCE_DEFS) {
      const input = $(`manifest-url-${source.key}`);
      if (input) input.value = '';
    }
    $('config-message').textContent = j.message;
    await loadConfig();
  } catch (e) { $('config-message').textContent = e.message; }
}

function sourceInfo(key) {
  return manifestSources.find(s => s.key === key) || { key, label: ROXXY_SOURCE_LABELS[key] || key, configured: false };
}

function activeCatalogs() {
  return catalogs.filter(c => (c.source || 'english_adult') === selectedSource);
}

function renderSourceOptions() {
  const select = $('source-select');
  if (!select) return;
  select.innerHTML = manifestSources.map(s => {
    const suffix = s.configured
      ? ` (${s.catalog_count || 0} katalog)`
      : ' â€” belum diatur';
    return `<option value="${esc(s.key)}"${s.key === selectedSource ? ' selected' : ''}>${esc(s.label)}${suffix}</option>`;
  }).join('');
}

function populateCatalogOptions() {
  const list = activeCatalogs();
  const select = $('catalog-select');
  select.innerHTML = list.length
    ? list.map(c => `<option value="${catalogs.indexOf(c)}">${esc(c.type)} Â· ${esc(c.name)}</option>`).join('')
    : '<option value="">Tidak ada katalog</option>';
}

async function loadManifest() {
  try {
    setStatus('Mengambil manifest Video Feedsâ€¦');
    const j = await api('/api/roxxy/manifest');
    catalogs = j.catalogs || [];
    manifestSources = (j.sources && j.sources.length ? j.sources : manifestSources).map(s => ({
      ...s,
      label: s.label || ROXXY_SOURCE_LABELS[s.key] || s.key,
    }));
    const savedSource = roxxyUiState.source
      ? manifestSources.find(s => s.key === roxxyUiState.source && s.configured)
      : null;
    if (savedSource) {
      // Restore the last used source even when the default source is configured.
      selectedSource = savedSource.key;
    } else if (!manifestSources.some(s => s.key === selectedSource && s.configured)) {
      const first = manifestSources.find(s => s.configured);
      selectedSource = first ? first.key : (manifestSources[0]?.key || 'english_adult');
    }
    renderSourceOptions();
    populateCatalogOptions();
    if (roxxyUiState.catalog) {
      const savedIndex = catalogs.findIndex(c => catalogKey(c) === roxxyUiState.catalog);
      if (savedIndex >= 0) $('catalog-select').value = String(savedIndex);
    }
    const errors = Object.entries(j.source_errors || {});
    const configureCount = manifestSources.filter(s => s.configured).length;
    setStatus(
      `Manifest dimuat: ${catalogs.length} katalog dari ${configureCount} addon.`
      + (errors.length ? ` Gagal: ${errors.map(([k, v]) => `${ROXXY_SOURCE_LABELS[k] || k} (${v})`).join('; ')}` : '')
    );
    selectCatalog();
  } catch (e) { setStatus(e.message); }
}

function selectSource(value) {
  const next = String(value || '');
  if (manifestSources.some(s => s.key === next) && next !== selectedSource) {
    selectedSource = next;
    persistUiState({ source: next, catalog: '', genre: '' });
  }
  renderSourceOptions();
  populateCatalogOptions();
  const info = sourceInfo(selectedSource);
  if (!info.configured) {
    setStatus(`Manifest ${info.label} belum diatur di Settings.`);
    selectedCatalog = null;
    $('catalog-results').innerHTML = `<div class="col-span-full flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 bg-white/[0.02] py-20 text-center"><div class="mb-3 text-3xl">ðŸ—‚ï¸</div><p class="text-sm font-semibold text-slate-300">Manifest ${esc(info.label)} belum diatur</p><p class="mt-1 text-xs text-slate-500">Buka Settings, tempel Manifest URL ${esc(info.label)}, lalu Load Catalogs.</p></div>`;
    $('result-count').textContent = '0 judul';
    $('load-more-wrap').classList.add('hidden');
    return;
  }
  selectCatalog();
}

function selectCatalog() {
  // An empty option value means "no catalog for this addon yet"; Number("")
  // would otherwise silently pick catalogs[0] from another source.
  const raw = $('catalog-select').value;
  const index = raw === '' ? -1 : Number(raw);
  const candidate = Number.isInteger(index) && index >= 0 ? catalogs[index] : null;
  const c = candidate && (candidate.source || 'english_adult') === selectedSource ? candidate : null;
  selectedCatalog = c;
  if (c) persistUiState({ source: c.source || 'english_adult', catalog: catalogKey(c) });
  roxxyCatalogRequest += 1;
  roxxyPageLoading = false;
  roxxyNextSkip = 0;
  roxxyHasMore = false;
  window._roxxyItems = [];
  $('catalog-results').innerHTML = '<div class="col-span-full flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 bg-white/[0.02] py-20 text-center"><div class="mb-3 text-3xl">ðŸŽ¬</div><p class="text-sm font-semibold text-slate-300">Katalog Belum Dimuat</p><p class="mt-1 text-xs text-slate-500">Klik Cari untuk memuat katalog.</p></div>';
  $('result-count').textContent = '0 judul';
  $('load-more-wrap').classList.add('hidden');
  roxxySearchAllState = null;
  updateCatalogControls(false);
  const filterSelect = $('catalog-filter-select');
  if (filterSelect) filterSelect.value = '';
  populateSelectedCatalogGenres(c, roxxyUiState.genre || '');
  roxxyUiState.genre = $('genre-select').value || '';
  if (selectedCatalog) loadCatalog();
}
$('catalog-select').addEventListener('change', selectCatalog);
$('source-select').addEventListener('change', e => selectSource(e.target.value));


let _catalogProgressHideTimer = null;
function setCatalogSearchProgress(percent, label, visible = true) {
  const wrap = $('catalog-search-progress');
  if (!wrap) return;
  if (visible && _catalogProgressHideTimer) {
    clearTimeout(_catalogProgressHideTimer);
    _catalogProgressHideTimer = null;
  }
  wrap.classList.toggle('hidden', !visible);
  const value = Math.max(0, Math.min(100, Math.round(percent)));
  $('catalog-search-progress-label').textContent = label || 'Mencariâ€¦';
  $('catalog-search-progress-value').textContent = `${value}%`;
  $('catalog-search-progress-bar').style.width = `${value}%`;
}
function finishCatalogSearchProgress(label = 'Pencarian selesai') {
  setCatalogSearchProgress(100, label, true);
  const requestId = roxxyCatalogRequest;
  _catalogProgressHideTimer = setTimeout(() => {
    _catalogProgressHideTimer = null;
    if (requestId === roxxyCatalogRequest) $('catalog-search-progress')?.classList.add('hidden');
  }, 1800);
}

const ROXXY_PAGE_SIZE = 100;
let roxxyNextSkip = 0, roxxyHasMore = false, roxxyPageLoading = false, roxxyCatalogRequest = 0;
// One session for "Cari semua katalog": per-catalog offsets, counts and status
// so every catalog can render its own results as soon as it responds.
let roxxySearchAllState = null;

function catalogKey(c) { return `${c.source || 'english_adult'}:${c.type}:${c.id}`; }

// The per-catalog result filter owns its own dropdown; the Genre dropdown is
// reserved for the addon's `genre` extra so the two never fight for one
// control in all-catalog search mode. Only catalogs that actually returned
// results are listed, so the list stays short.
function renderCatalogSearchSummary(state) {
  const select = $('catalog-filter-select');
  if (!select || !state) return;
  const current = select.value || '';
  const total = (window._roxxyItems || []).length;
  const active = (state.catalogs && state.catalogs.length) ? state.catalogs : activeCatalogs();
  const pending = active.some(c => {
    const st = state.status[catalogKey(c)] || {};
    return !st.state || st.state === 'pending';
  });
  const options = [`<option value="">Semua katalog: ${total}${pending ? ' â€¦' : ''}</option>`];
  const perCatalog = [];
  for (const c of active) {
    const key = catalogKey(c);
    const st = state.status[key] || {};
    if (st.state !== 'ok' || !st.count) continue;
    perCatalog.push(`<option value="cat:${esc(key)}">${esc(c.name)}: ${st.count}</option>`);
  }
  // "Semua" stays the first option so it remains the default selection.
  if (perCatalog.length) options.push('<option disabled>â€” filter katalog â€”</option>', ...perCatalog);
  select.innerHTML = options.join('');
  if (current.startsWith('cat:') && Array.from(select.options).some(o => o.value === current)) {
    select.value = current;
  }
}

// Manifest extras are normally an array, but some addons emit a single object
// (`"extra":{"name":"skip"}`); every helper normalizes before searching.
function catalogExtras(c) {
  return Array.isArray(c?.extra) ? c.extra : (c?.extra ? [c.extra] : []);
}

function catalogExtra(c, name) {
  return catalogExtras(c).find(x => x && x.name === name) || null;
}

function catalogSupportsSearch(c) {
  return !!catalogExtra(c, 'search');
}

function catalogRequiredGenre(c) {
  const extra = catalogExtra(c, 'genre');
  if (!extra || !extra.isRequired) return '';
  const options = Array.isArray(extra.options) ? extra.options : [];
  return options[0] || '';
}

function populateSelectedCatalogGenres(c, keep = '') {
  const extra = catalogExtra(c, 'genre');
  const options = Array.isArray(extra?.options) ? extra.options : [];
  const required = !!extra?.isRequired;
  // A required genre (e.g. MissAV) must be sent on the first load; otherwise
  // the addon returns its default page or nothing at all.
  let selected = options.includes(keep) ? keep : (required ? (options[0] || '') : '');
  const allOption = required ? '' : '<option value="">Semua Genre</option>';
  $('genre-select').innerHTML = allOption
    + options.map(x => `<option value="${esc(x)}"${x === selected ? ' selected' : ''}>${esc(x)}</option>`).join('');
  $('genre-select').title = required
    ? 'Genre wajib untuk katalog ini'
    : 'Genre katalog ini';
  if (selected) $('genre-select').value = selected;
  window._roxxyGenre = selected;
}

function applyCatalogSearchFilter() {
  const raw = $('catalog-filter-select')?.value || '';
  const filter = raw.startsWith('cat:') ? raw.slice(4) : '';
  let visible = 0;
  document.querySelectorAll('#catalog-results [data-catalog]').forEach(card => {
    const show = !filter || card.dataset.catalog === filter;
    card.classList.toggle('hidden', !show);
    if (show) visible += 1;
  });
  const total = (window._roxxyItems || []).length;
  $('result-count').textContent = filter ? `${visible} dari ${total} judul` : `${total} judul`;
}

// All-catalog search has no single genre to choose, so the genre control hides
// and the per-catalog result filter takes its place in the toolbar.
function updateCatalogControls(allMode) {
  const genre = $('genre-select');
  const filter = $('catalog-filter-select');
  if (!genre || !filter) return;
  genre.classList.toggle('hidden', !!allMode);
  filter.classList.toggle('hidden', !allMode);
}

// A catalog genre (e.g. MissAV -> Uncensored Leak) is an addon-side filter:
// hiding already-loaded cards would only ever show the default page. Selecting
// one reloads the catalog with `?genre=` so the addon returns the right items.
function applyGenreSelection() {
  const raw = $('genre-select').value || '';
  persistUiState({ genre: raw });
  // Clearing a genre must fetch the unfiltered catalog again, so a real change
  // (including back to "Semua Genre") always reloads from the addon.
  const previous = window._roxxyGenre || '';
  if (!selectedCatalog || raw === previous) return;
  const allBox = $('search-all-catalogs');
  if (allBox && allBox.checked) {
    allBox.checked = false;
    persistUiState({ searchAll: false });
  }
  roxxySearchAllState = null;
  updateCatalogControls(false);
  setStatus(raw
    ? `Memuat genre "${raw}" dari ${selectedCatalog.name}â€¦`
    : `Memuat ulang ${selectedCatalog.name} tanpa filter genreâ€¦`);
  fetchCatalogPage(true);
}

function roxxyFileSizeBytes(item) {
  const hints = item?.behaviorHints || {};
  const values = [item?.file_size, item?.filesize, item?.fileSize, item?.video_size,
    item?.videoSize, item?.size, hints.videoSize, hints.fileSize];
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
    const match = String(value || '').match(/([\d.,]+)\s*(bytes?|[KMGT]i?B)?\b/i);
    if (!match) continue;
    const amount = Number(match[1].replace(/,/g, ''));
    const unit = (match[2] || '').toLowerCase();
    const power = { '': 0, b: 0, byte: 0, bytes: 0, kb: 1, kib: 1, mb: 2, mib: 2, gb: 3, gib: 3, tb: 4, tib: 4 }[unit];
    if (Number.isFinite(amount) && power !== undefined && amount > 0) return amount * (1024 ** power);
  }
  const description = String(item?.description || '');
  const match = description.match(/(?:file\s*)?size\s*[:ï¼š]\s*([\d.,]+\s*(?:bytes?|[KMGT]i?B))/i);
  if (match) return roxxyFileSizeBytes({ size: match[1] });
  return 0;
}

function sortRoxxySearchResults(items) {
  return items.map((item, index) => ({ item, index, size: roxxyFileSizeBytes(item) }))
    .sort((a, b) => (b.size - a.size) || (a.index - b.index))
    .map(entry => entry.item);
}

function currentRoxxySort() {
  const value = $('sort-select')?.value || 'default';
  return ['recent', 'size'].includes(value) ? value : 'default';
}

function roxxyCardReleaseTs(item) {
  const raw = String(item?.released || item?.release_date || item?.year || '').trim();
  if (!raw) return 0;
  const parsed = Date.parse(raw.replace(' ', 'T'));
  if (Number.isFinite(parsed)) return parsed;
  const year = raw.match(/\b(19|20)\d{2}\b/);
  return year ? Number(year[0]) * 1000 : 0;
}

function sortRoxxyItemsForDisplay(items) {
  const list = (items || []).slice();
  const sort = currentRoxxySort();
  if (sort === 'size') {
    return list.sort((a, b) =>
      (roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a))
      || (roxxyCardReleaseTs(b) - roxxyCardReleaseTs(a))
      || String(a.name || '').localeCompare(String(b.name || '')));
  }
  if (sort === 'recent') {
    return list.sort((a, b) =>
      (roxxyCardReleaseTs(b) - roxxyCardReleaseTs(a))
      || (roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a)));
  }
  return list;
}

function applySortToRenderedCatalog() {
  if (!(window._roxxyItems || []).length) return;
  renderCatalogCards(window._roxxyItems, false);
  applyCatalogSearchFilter();
}

function roxxyCardYear(item) {
  const raw = String(item?.year || item?.releaseInfo || item?.released || '');
  const match = raw.match(/\b(?:19|20)\d{2}\b/);
  return match ? match[0] : '';
}

function roxxyCardRuntime(item) {
  const raw = String(item?.runtime || item?.duration || '').trim();
  if (!raw) return '';
  const minutes = Number(raw);
  if (Number.isFinite(minutes) && minutes > 0) {
    if (minutes >= 60) return `${Math.floor(minutes / 60)}j ${minutes % 60 ? `${minutes % 60}m` : ''}`.trim();
    return `${minutes}m`;
  }
  return raw.slice(0, 24);
}

function roxxyCardSize(item) {
  const size = roxxyFileSizeBytes(item);
  if (!size) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let amount = size, unit = 0;
  while (amount >= 1024 && unit < units.length - 1) { amount /= 1024; unit++; }
  return `${amount.toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

function roxxyCardRating(item) {
  const value = Number(item?.imdbRating || item?.rating || item?.vote_average || 0);
  return Number.isFinite(value) && value > 0 ? value.toFixed(1) : '';
}

function roxxyHistoryDate(value) {
  if (!value) return '';
  const date = new Date(String(value).replace(' ', 'T'));
  return Number.isNaN(date.getTime())
    ? String(value)
    : date.toLocaleString('id-ID', { dateStyle: 'medium', timeStyle: 'short' });
}

function roxxyHistoryReason(reason) {
  if (reason === 'physical_delete') return 'file dihapus';
  if (reason === 'missing_local_file') return 'file lokal hilang atau mungkin dipindahkan';
  if (reason === 'missing_cloud_file') return 'file sudah tidak ada di TorBox Cloud';
  if (reason === 'record_delete') return 'record dihapus dari Library';
  return 'pernah ada di Library';
}

function renderCatalogCards(items, append = false) {
  items = append ? (items || []) : sortRoxxyItemsForDisplay(items);
  const offset = append ? (window._roxxyItems || []).length - items.length : 0;
  const cards = items.map((m, n) => {
    const i = offset + n;
    const cat = m._roxxyType && m._roxxyCatalogId ? `${m._roxxyType}:${m._roxxyCatalogId}` : '';
    const year = roxxyCardYear(m);
    const runtime = roxxyCardRuntime(m);
    const rating = roxxyCardRating(m);
    const size = roxxyCardSize(m);
    const genres = Array.isArray(m.genres) ? m.genres.filter(Boolean).slice(0, 2).join(' Â· ') : '';
    const episodeCount = Array.isArray(m.videos) ? m.videos.length : Number(m.episodes || 0);
    const facts = [year, runtime, rating ? `â˜… ${rating}` : '', size, episodeCount > 0 ? `${episodeCount} episode` : ''].filter(Boolean);
    const rawSynopsis = String(m.description || m.plot || '').replace(/\s+/g, ' ').trim();
    let synopsis = rawSynopsis;
    if (synopsis.length > 210) {
      const clipped = synopsis.slice(0, 211);
      const boundary = clipped.lastIndexOf(' ');
      synopsis = `${clipped.slice(0, boundary > 136 ? boundary : 210).trimEnd()}â€¦`;
    }
    const sourceKey = String(m._roxxySource || '').toLowerCase();
    const sourceLabel = ROXXY_SOURCE_LABELS[sourceKey] || m._roxxySource || '';
    const sourceTone = ['jav', 'english_adult', 'onlyfans'].includes(sourceKey)
      ? 'adult'
      : sourceKey === 'indo_movie'
        ? 'indonesia'
        : sourceKey === 'donghua'
          ? 'donghua'
          : 'film';
    const history = m.was_library_match || {};
    const historyDate = roxxyHistoryDate(history.deleted_at);
    const historyLabel = `WAS IN LIBRARY${historyDate ? ` Â· ${historyDate}` : ''}`;
    const historyTitle = `${roxxyHistoryReason(history.delete_reason)}${historyDate ? ` Â· ${historyDate}` : ''}`;
    const visualCardV2 = document.body.classList.contains('roxxy-visual-v2');
    return `
      <button data-catalog="${esc(cat)}" onclick="openMeta(${i})" class="poster-card group relative flex flex-col overflow-hidden rounded-xl border border-white/10 bg-slate-900 text-left transition hover:border-sky-400/50 focus:outline-none focus:ring-2 focus:ring-sky-400/70">
        <div class="relative aspect-[2/3] w-full overflow-hidden bg-slate-800">
          ${m.poster ? `<img src="${esc(m.poster)}" alt="Poster ${esc(m.name || '')}" class="h-full w-full object-cover" loading="lazy" onerror="this.remove()">` : '<div class="absolute inset-0 flex items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950 text-xs text-slate-500">No Poster</div>'}
          <div class="absolute left-2 top-2 max-w-[65%] truncate rounded bg-black/75 px-2 py-0.5 text-[10px] font-bold tracking-wide text-sky-300 backdrop-blur-md border border-white/10">${esc(m.jav_code || m.id || 'Video')}</div>
          ${sourceLabel ? `<div class="roxxy-source-badge roxxy-source-badge--${sourceTone} absolute left-2 top-9 max-w-[75%] truncate text-[9px] backdrop-blur-md">${esc(m._roxxyCatalogName || sourceLabel)}</div>` : ''}
          ${m.in_library
            ? '<div class="absolute right-2 top-2 inline-flex items-center gap-1 rounded-full bg-emerald-500 px-2 py-0.5 text-[10px] font-black tracking-wide text-emerald-950 shadow-lg shadow-emerald-500/30">âœ“ IN LIBRARY</div>'
            : (m.was_in_library
              ? `<div class="absolute right-2 top-2 max-w-[72%] truncate inline-flex items-center gap-1 rounded-full bg-amber-500 px-2 py-0.5 text-[10px] font-black tracking-wide text-amber-950 shadow-lg shadow-amber-500/30" title="${esc(historyTitle)}">${esc(historyLabel)}</div>`
              : '')}
          <div class="pointer-events-none absolute inset-0 flex items-center justify-center bg-transparent opacity-0 transition-opacity duration-300 group-hover:opacity-100 group-focus-visible:opacity-100"><div class="flex h-12 w-12 items-center justify-center rounded-full bg-sky-500/90 text-slate-950 shadow-xl">â–¶</div></div>
          <div class="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black via-black/85 to-transparent p-3 pt-10"><div class="line-clamp-2 text-sm font-bold leading-snug text-white group-hover:text-sky-300">${esc(m.name || 'Tanpa judul')}</div></div>
        </div>
        <div class="roxxy-card-body flex min-h-[92px] flex-1 flex-col gap-2 p-3">
          ${visualCardV2 ? `<div class="roxxy-card-facts flex min-h-[28px] flex-wrap gap-1.5">${facts.map(fact => `<span class="rounded-md border ${fact.startsWith('â˜…') ? 'border-amber-400/20 bg-amber-400/10 text-amber-200' : 'border-white/10 bg-white/[0.04] text-slate-300'} px-1.5 py-0.5 text-[10px] font-semibold">${esc(fact)}</span>`).join('')}</div><div class="roxxy-card-genres truncate text-[10px] font-medium text-sky-200/80">${esc(genres || 'Genre belum tersedia')}</div><div class="roxxy-card-synopsis line-clamp-3 text-[10px] leading-relaxed text-slate-400">${esc(synopsis || 'Sinopsis belum tersedia')}</div>` : `${facts.length ? `<div class="roxxy-card-facts flex flex-wrap gap-1.5">${facts.map(fact => `<span class="rounded-md border ${fact.startsWith('â˜…') ? 'border-amber-400/20 bg-amber-400/10 text-amber-200' : 'border-white/10 bg-white/[0.04] text-slate-300'} px-1.5 py-0.5 text-[10px] font-semibold">${esc(fact)}</span>`).join('')}</div>` : ''}${genres ? `<div class="roxxy-card-genres truncate text-[10px] font-medium text-sky-200/80">${esc(genres)}</div>` : ''}${synopsis ? `<div class="roxxy-card-synopsis line-clamp-2 text-[10px] leading-relaxed text-slate-400">${esc(synopsis)}</div>` : '<div class="mt-auto text-[10px] text-slate-500">Klik untuk melihat metadata dan sumber video</div>'}`}
          ${sourceLabel && (m.url || m.page_url) ? `<div class="mt-1 flex flex-wrap items-center gap-1"><a href="${esc(m.url || m.page_url)}" target="_blank" rel="nofollow noopener" class="rounded-md border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[10px] font-semibold text-sky-300 hover:border-sky-400/50" onclick="event.stopPropagation()" onkeydown="event.stopPropagation()">Halaman rilis</a>${m.webdl_supported ? `<span class="rounded-md border border-emerald-400/20 bg-emerald-400/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">WebDL</span>` : ''}</div>` : ''}
        </div>
      </button>`;
  }).join('');
  if (append) $('catalog-results').insertAdjacentHTML('beforeend', cards);
  else $('catalog-results').innerHTML = cards || '<div class="col-span-full py-12 text-center text-sm text-slate-500">Tidak ada hasil katalog ditemukan.</div>';
}

function updateLoadMoreButton() {
  const wrap = $('load-more-wrap'), button = $('load-more-btn');
  if (!wrap || !button) return;
  wrap.classList.toggle('hidden', !roxxyHasMore && !roxxyPageLoading);
  button.disabled = roxxyPageLoading;
  button.textContent = roxxyPageLoading ? 'Memuatâ€¦' : (roxxySearchAllState ? 'Muat hasil berikutnya' : 'Load 100 More');
}

async function fetchOneCatalog(catalog, skip, query, genre) {
  const p = new URLSearchParams();
  p.set('skip', String(skip));
  // Addons that do not declare a `search` extra reject the extra path segment
  // (MissAV answers 502), so only send the query where it is supported.
  if (query && catalogSupportsSearch(catalog)) p.set('search', query);
  if (genre) p.set('genre', genre);
  // Each addon has its own token manifest, so the request must say which one.
  p.set('source', catalog.source || 'english_adult');
  const url = `/api/roxxy/catalog/${encodeURIComponent(catalog.type)}/${encodeURIComponent(catalog.id)}?${p}`;
  const result = await api(url);
  return (result.metas || []).map(item => ({
    ...item,
    _roxxyType: catalog.type,
    _roxxySource: catalog.source || 'english_adult',
    _roxxyCatalogId: String(catalog.id),
    _roxxyCatalogName: catalog.name,
  }));
}

function searchableCatalogs() {
  return activeCatalogs().filter(catalogSupportsSearch);
}

function newAllSearchState(query) {
  // Only catalogs that declare a `search` extra can answer an all-catalog
  // search; lists such as MissAV/Jable categories do not and answer 502.
  return {
    query, requestId: roxxyCatalogRequest, status: {}, done: 0, seen: new Set(),
    catalogs: searchableCatalogs(),
  };
}

function allSearchHasMore(state) {
  if (!state) return false;
  return Object.values(state.status).some(st => st.state === 'ok' && !st.exhausted);
}

function appendAllSearchItems(state, fresh) {
  if (!fresh.length || state.requestId !== roxxyCatalogRequest) return;
  const placeholder = $('catalog-results').querySelector('[data-search-placeholder]');
  if (placeholder) placeholder.remove();
  window._roxxyItems = sortRoxxySearchResults((window._roxxyItems || []).concat(fresh));
  renderCatalogCards(window._roxxyItems, false);
  renderCatalogSearchSummary(state);
  applyCatalogSearchFilter();
}

async function fetchAllCatalogsProgressive(state) {
  const list = (state && Array.isArray(state.catalogs) && state.catalogs.length)
    ? state.catalogs
    : activeCatalogs().filter(catalogSupportsSearch);
  if (!list.length) {
    setCatalogSearchProgress(100, 'Tidak ada katalog dengan dukungan pencarian di addon ini.');
    return;
  }
  // "Load more" only asks catalogs that have not already returned a short page.
  const queue = list.filter(c => {
    const st = state.status[catalogKey(c)];
    return !st || !st.exhausted;
  });
  if (!queue.length) {
    setCatalogSearchProgress(100, 'Semua katalog sudah habis.');
    return;
  }
  const total = queue.length;
  state.done = 0;
  queue.forEach(c => {
    const key = catalogKey(c);
    const st = state.status[key] || (state.status[key] = {
      key, type: c.type, id: String(c.id), name: c.name, count: 0, skip: 0, exhausted: false,
    });
    st.state = 'pending';
    st.error = '';
  });
  renderCatalogSearchSummary(state);
  setCatalogSearchProgress(2, `Mencari di ${total} katalog secara paralelâ€¦`);
  // No artificial batch limit: every catalog is requested at once, and each
  // response is appended immediately so fast providers are visible right away.
  const tasks = queue.map(async c => {
    const st = state.status[catalogKey(c)];
    try {
      // Required genres (e.g. MissAV) must be supplied even during a search.
      const items = await fetchOneCatalog(c, st.skip, state.query, catalogRequiredGenre(c));
      if (state.requestId !== roxxyCatalogRequest) {
        st.state = 'ok';
        return;
      }
      const fresh = [];
      for (const item of items) {
        const key = `${item._roxxySource}:${item._roxxyType}:${item.id}`;
        if (state.seen.has(key)) continue;
        state.seen.add(key);
        fresh.push(item);
      }
      st.count += fresh.length;
      st.skip += items.length;
      st.exhausted = items.length < ROXXY_PAGE_SIZE || (items.length === ROXXY_PAGE_SIZE && fresh.length === 0);
      st.state = 'ok';
      appendAllSearchItems(state, fresh);
    } catch (e) {
      if (state.requestId === roxxyCatalogRequest) {
        st.state = 'error';
        st.error = String(e?.message || e);
      }
    } finally {
      state.done += 1;
      if (state.requestId === roxxyCatalogRequest) {
        const pct = Math.min(99, Math.round((state.done / total) * 100));
        setCatalogSearchProgress(pct, `Menerima hasilâ€¦ (${state.done}/${total} katalog)`);
        renderCatalogSearchSummary(state);
      }
    }
  });
  await Promise.allSettled(tasks);
}

async function fetchCatalogPage(reset = false) {
  const active = activeCatalogs();
  if (!active.length) { setStatus('Manifest belum dimuat. Klik â†» Catalogs.'); return; }
  if (roxxyPageLoading && !reset) return;
  const wantsAllCatalogs = !!$('search-all-catalogs')?.checked;
  const query = $('search-query').value.trim();
  const allMode = wantsAllCatalogs && !!query;
  updateCatalogControls(allMode);
  if (!allMode && !selectedCatalog) {
    setStatus(wantsAllCatalogs ? 'Isi kata kunci dulu untuk mencari di semua katalog.' : 'Pilih katalog dulu.');
    return;
  }
  if (reset) {
    roxxyCatalogRequest++;
    window._roxxyItems = [];
    roxxyNextSkip = 0;
    roxxyHasMore = false;
    const filterSelect = $('catalog-filter-select');
    if (filterSelect) filterSelect.value = '';
    $('catalog-results').innerHTML = '<div data-search-placeholder class="col-span-full py-12 text-center text-sm text-slate-500">Memuat katalogâ€¦</div>';
  }
  if (allMode && !searchableCatalogs().length) {
    const filterSelect = $('catalog-filter-select');
    if (filterSelect) filterSelect.innerHTML = '<option value="">Tidak ada hasil</option>';
    $('catalog-results').innerHTML = '<div class="col-span-full py-12 text-center text-sm text-slate-500">Addon ini belum punya katalog dengan dukungan pencarian.</div>';
    setStatus('Tidak ada katalog pencarian di addon ini.');
    finishCatalogSearchProgress('Tidak ada katalog pencarian.');
    updateLoadMoreButton();
    return;
  }
  const requestId = roxxyCatalogRequest;
  roxxyPageLoading = true;
  updateLoadMoreButton();
  setStatus(reset ? 'Memuat katalogâ€¦' : 'Memuat hasil berikutnyaâ€¦');
  setCatalogSearchProgress(5, allMode ? 'Menyiapkan pencarian semua katalogâ€¦' : 'Menghubungi katalog terpilihâ€¦');

  try {
    if (allMode) {
      if (reset || !roxxySearchAllState) {
        // Every catalog is queried at once; each response is appended as soon
        // as it arrives, so slow providers never block fast ones.
        roxxySearchAllState = newAllSearchState(query);
        renderCatalogSearchSummary(roxxySearchAllState);
        setStatus(`Mencari "${query}" di ${roxxySearchAllState.catalogs.length} katalog secara paralelâ€¦`);
        await fetchAllCatalogsProgressive(roxxySearchAllState);
      } else {
        // Load more: request the next page from every catalog that still has results.
        setStatus('Memuat halaman berikutnya dari semua katalogâ€¦');
        await fetchAllCatalogsProgressive(roxxySearchAllState);
      }
      if (requestId !== roxxyCatalogRequest) return;
      roxxyHasMore = allSearchHasMore(roxxySearchAllState);
      renderCatalogSearchSummary(roxxySearchAllState);
      applyCatalogSearchFilter();
      if (!window._roxxyItems.length) {
        $('catalog-results').innerHTML = '<div class="col-span-full py-12 text-center text-sm text-slate-500">Tidak ada hasil katalog ditemukan.</div>';
      }
      const failed = (roxxySearchAllState.catalogs || active).filter(c => (roxxySearchAllState.status[catalogKey(c)] || {}).state === 'error').length;
      const label = `Selesai â€” ${window._roxxyItems.length} hasil` + (failed ? `, ${failed} katalog gagal` : '');
      finishCatalogSearchProgress(label);
      setStatus(label + '. Filter hasil per katalog ada di dropdown katalog, tanpa mencari ulang.');
    } else {
      // Single-catalog mode keeps its own pagination and genre filter.
      const hadAllState = !!roxxySearchAllState;
      if (hadAllState) {
        roxxySearchAllState = null;
        window._roxxyItems = [];
        roxxyNextSkip = 0;
        const filterSelect = $('catalog-filter-select');
        if (filterSelect) filterSelect.value = '';
      }
      if (reset || hadAllState) {
        populateSelectedCatalogGenres(selectedCatalog, $('genre-select').value || '');
      }
      const genre = $('genre-select').value || '';
      const searchIgnored = !!query && !catalogSupportsSearch(selectedCatalog);
      const singleRequest = fetchOneCatalog(selectedCatalog, roxxyNextSkip, query, genre);
      setCatalogSearchProgress(25, 'Mengirim permintaan ke server Video Feedsâ€¦');
      const progressStages = [
        setTimeout(() => { if (requestId === roxxyCatalogRequest && roxxyPageLoading) setCatalogSearchProgress(55, 'Menerima hasil katalogâ€¦'); }, 450),
        setTimeout(() => { if (requestId === roxxyCatalogRequest && roxxyPageLoading) setCatalogSearchProgress(82, 'Memproses metadata hasilâ€¦'); }, 1100)
      ];
      const items = await singleRequest;
      progressStages.forEach(clearTimeout);
      if (requestId !== roxxyCatalogRequest) return;
      const useReset = reset || hadAllState;
      window._roxxyItems = useReset ? items : (window._roxxyItems || []).concat(items);
      const sortSearch = !!query && catalogSupportsSearch(selectedCatalog);
      if (sortSearch) window._roxxyItems = sortRoxxySearchResults(window._roxxyItems);
      renderCatalogCards(sortSearch ? window._roxxyItems : items, sortSearch || useReset ? false : true);
      if (!(sortSearch || useReset) && currentRoxxySort() !== 'default') applySortToRenderedCatalog();
      roxxyNextSkip += items.length;
      roxxyHasMore = items.length === ROXXY_PAGE_SIZE;
      $('result-count').textContent = `${window._roxxyItems.length} judul`;
      setCatalogSearchProgress(100, `Selesai â€” ${window._roxxyItems.length} hasil ditampilkan.`);
      finishCatalogSearchProgress(`Pencarian selesai â€” ${window._roxxyItems.length} hasil.`);
      setStatus((items.length ? (useReset ? 'Katalog berhasil dimuat.' : `${items.length} judul tambahan dimuat.`) : 'Tidak ada hasil tambahan.')
        + (searchIgnored ? ' Katalog ini tidak mendukung pencarian; daftar default dimuat.' : ''));
    }
  } catch (e) {
    if (requestId === roxxyCatalogRequest) {
      setCatalogSearchProgress(100, 'Pencarian gagal.');
      finishCatalogSearchProgress('Pencarian gagal.');
      setStatus('Pencarian gagal: ' + e.message);
    }
  } finally {
    if (requestId === roxxyCatalogRequest) {
      roxxyPageLoading = false;
      updateLoadMoreButton();
    }
  }
}
function recordRoxxySearch(keyword) {
  const clean = String(keyword || '').trim().replace(/\s+/g, ' ');
  if (clean.length < 2) return;
  fetch('/api/library-intelligence/searches', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keyword: clean, source: 'roxxy' }),
  }).catch(() => {});
}
async function loadCatalog() {
  const query = ($('search-query')?.value || '').trim();
  persistUiState({ query });
  if (query) recordRoxxySearch(query);
  return fetchCatalogPage(true);
}
async function loadMoreCatalog() { return fetchCatalogPage(false); }
function roxxyQuery(source) {
  return source ? `?source=${encodeURIComponent(source)}` : '';
}

function isSeriesMeta(m) {
  return !!(m && m.series && Array.isArray(m.series.seasons) && m.series.seasons.length);
}

async function openMeta(i) {
  const item = (window._roxxyItems || [])[i];
  if (!item) return;
  try {
    setStatus('Mengambil metadata & daftar episodeâ€¦');
    const type = item._roxxyType || selectedCatalog?.type;
    const source = item._roxxySource || selectedCatalog?.source || selectedSource || 'english_adult';
    const m = await api(`/api/roxxy/meta/${encodeURIComponent(type)}/${encodeURIComponent(item.id)}${roxxyQuery(source)}`);
    selectedMeta = { ...m.meta, _roxxyType: type, _roxxySource: source, _roxxyCatalogId: item._roxxyCatalogId || '' };
    selectedEpisode = null;
    renderMeta(selectedMeta);
    openDetail();
    $('subtitles-list').textContent = '';
    if (isSeriesMeta(selectedMeta)) {
      // Series: the detail drawer shows seasons/episodes first, then loads the
      // newest episode (Netflix-style) instead of a stream list for the title.
      renderSeries(selectedMeta);
      await selectEpisode(selectedMeta.series.default_episode_id);
      if (!selectedEpisode) {
        $('stream-list').innerHTML = '<div class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">Daftar episode tidak dapat dibaca dari addon ini. Pilih episode secara manual.</div>';
      }
      setStatus('Metadata serial siap. Pilih episode untuk melihat sumber.');
    } else {
      hideSeriesPanel();
      const s = await api(`/api/roxxy/streams/${encodeURIComponent(type)}/${encodeURIComponent(item.id)}${roxxyQuery(source)}`);
      renderStreams(s.streams || [], s.subtitles || []);
      setStatus('Metadata siap.');
    }
  } catch (e) { setStatus(e.message); }
}

function hideSeriesPanel() {
  $('series-panel').classList.add('hidden');
  $('episode-list').innerHTML = '';
  $('episode-current').textContent = '';
}

function seasonLabel(meta, season) {
  const info = meta?.series || {};
  if (!info.multi_season) {
    // Single season often carries the real number only in the title
    // ("Battle Through the Heavens Season 5" with videos[].season = 1).
    const m = String(meta?.name || '').match(/\b(?:season|s)\s*(\d{1,2})/i);
    if (m) return `Season ${m[1]}`;
  }
  return `Season ${season}`;
}

function findEpisode(episodeId) {
  const series = selectedMeta?.series;
  if (!series || !episodeId) return null;
  for (const group of series.seasons) {
    const episode = group.episodes.find(e => e.id === episodeId);
    if (episode) return { ...episode, season_group: group.season };
  }
  return null;
}

function episodeCard(episode) {
  const title = episode.display_title || episode.title || '';
  return `<button type="button" data-episode-id="${esc(episode.id)}" onclick="selectEpisode(this.dataset.episodeId)"
    class="group flex flex-col gap-0.5 rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5 text-left transition hover:border-sky-500/50 hover:bg-white/[0.07]">
    <span class="flex items-center justify-between gap-2">
      <span class="text-[10px] font-black tracking-wider text-sky-300">${esc(episode.label || 'E?')}</span>
      ${episode.in_library
        ? '<span class="text-[10px] font-bold text-emerald-400" title="Episode sudah ada di Library">âœ“</span>'
        : (episode.was_in_library
          ? '<span class="text-[10px] font-bold text-amber-400" title="Episode pernah ada di Library, sudah dihapus">â†º</span>'
          : '')}
    </span>
    <span class="line-clamp-2 text-xs font-semibold text-slate-200">${esc(title || 'Tanpa judul episode')}</span>
  </button>`;
}

function renderEpisodeGrid(group) {
  if (!group) return;
  $('episode-list').innerHTML = group.episodes.map(episodeCard).join('');
  syncEpisodeSelection();
}

function syncEpisodeSelection() {
  document.querySelectorAll('#episode-list [data-episode-id]').forEach(btn => {
    const active = !!selectedEpisode && btn.dataset.episodeId === selectedEpisode.id;
    btn.className = 'group flex flex-col gap-0.5 rounded-xl border px-3 py-2.5 text-left transition ' + (active
      ? 'border-sky-400 bg-sky-500/20 shadow-lg shadow-sky-500/10'
      : 'border-white/10 bg-white/[0.03] hover:border-sky-500/50 hover:bg-white/[0.07]');
  });
}

function renderSeries(meta) {
  const series = meta.series;
  const picker = $('season-picker');
  const select = $('season-select');
  if (selectedEpisode) {
    // Re-read the episode from the refreshed meta so IN LIBRARY flags stay current.
    selectedEpisode = findEpisode(selectedEpisode.id) || selectedEpisode;
  }
  const defaultGroup = series.seasons.find(g => g.episodes.some(e => e.id === series.default_episode_id))
    || series.seasons[series.seasons.length - 1];
  select.innerHTML = series.seasons.map(g => `<option value="${g.season}">${esc(seasonLabel(meta, g.season))}</option>`).join('');
  const focusGroup = selectedEpisode
    ? series.seasons.find(g => g.season === selectedEpisode.season_group)
    : defaultGroup;
  const shownGroup = focusGroup || defaultGroup;
  select.value = String(shownGroup.season);
  picker.classList.toggle('hidden', series.seasons.length < 2);
  picker.classList.toggle('flex', series.seasons.length >= 2);
  $('series-count').textContent = `${series.episode_count} episode${series.library_count ? ` Â· ${series.library_count} di Library` : ''}`;
  $('series-panel').classList.remove('hidden');
  renderEpisodeGrid(shownGroup);
  updateDetailHeader();
}

function selectSeason(value) {
  const group = (selectedMeta?.series?.seasons || []).find(g => String(g.season) === String(value));
  if (!group || !group.episodes.length) return;
  // Newest episode of the chosen season, matching the default drawer behaviour.
  renderEpisodeGrid(group);
  selectEpisode(group.episodes[group.episodes.length - 1].id);
}

function updateDetailHeader() {
  const base = selectedMeta?.name || 'Untitled';
  if (!selectedEpisode) {
    $('detail-title').textContent = base;
    $('episode-current').textContent = '';
    return;
  }
  $('detail-title').textContent = `${base} Â· ${selectedEpisode.label || ''}`.trim();
  const parts = [
    selectedEpisode.title || selectedEpisode.display_title || '',
    selectedEpisode.in_library
      ? 'sudah ada di Library'
      : (selectedEpisode.was_in_library ? 'pernah ada di Library, sudah dihapus' : 'belum ada di Library'),
  ].filter(Boolean);
  if (selectedEpisode.was_in_library && selectedEpisode.was_library_match?.deleted_at) {
    parts.push(`${roxxyHistoryReason(selectedEpisode.was_library_match.delete_reason)} ${roxxyHistoryDate(selectedEpisode.was_library_match.deleted_at)}`);
  }
  $('episode-current').textContent = parts.join(' Â· ');
  renderEpisodeBadge();
}

function renderEpisodeBadge() {
  const badge = $('library-badge');
  const inLibrary = !!selectedEpisode?.in_library;
  const wasInLibrary = !inLibrary && !!selectedEpisode?.was_in_library;
  const match = selectedEpisode?.library_match || {};
  const wasMatch = selectedEpisode?.was_library_match || {};
  badge.textContent = inLibrary
    ? 'âœ“ EPISODE IN LIBRARY'
    : (wasInLibrary ? `WAS IN LIBRARY${roxxyHistoryDate(wasMatch.deleted_at) ? ` Â· ${roxxyHistoryDate(wasMatch.deleted_at)}` : ''}` : 'NOT IN LIBRARY');
  badge.className = 'inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-bold tracking-wide ' + (
    inLibrary
      ? 'bg-emerald-500 text-emerald-950 shadow-lg shadow-emerald-500/30'
      : (wasInLibrary ? 'bg-amber-500 text-amber-950 shadow-lg shadow-amber-500/30' : 'bg-white/10 text-slate-300')
  );
  badge.title = inLibrary
    ? `Episode ini sudah ada di Library: ${match.title || match.file_name || 'item'}`
    : (wasInLibrary
      ? `${roxxyHistoryReason(wasMatch.delete_reason)}${wasMatch.deleted_at ? ` (${roxxyHistoryDate(wasMatch.deleted_at)})` : ''}`
      : '');
  badge.setAttribute('aria-label', inLibrary
    ? 'Episode sudah ada di Library'
    : (wasInLibrary ? 'Episode pernah ada di Library, sudah dihapus' : 'Episode belum ada di Library'));
}

async function selectEpisode(episodeId) {
  const episode = findEpisode(episodeId);
  if (!episode || !selectedMeta) return;
  selectedEpisode = episode;
  if ($('season-select').value !== String(episode.season_group)) {
    $('season-select').value = String(episode.season_group);
  }
  syncEpisodeSelection();
  updateDetailHeader();
  const type = selectedMeta._roxxyType || selectedMeta.type;
  try {
    setStatus(`Mengambil sumber ${episode.label || 'episode'}â€¦`);
    $('stream-list').innerHTML = '<div class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">Memuat sumber streamâ€¦</div>';
    const s = await api(`/api/roxxy/streams/${encodeURIComponent(type)}/${encodeURIComponent(episode.id)}${roxxyQuery(selectedMeta._roxxySource)}`);
    // Another episode may have been selected while this request was in flight.
    if (!selectedEpisode || selectedEpisode.id !== episode.id) return;
    renderStreams(s.streams || [], s.subtitles || []);
    setStatus(`Sumber ${episode.label || 'episode'} siap.`);
  } catch (e) {
    $('stream-list').innerHTML = `<div class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">${esc(e.message)}</div>`;
    setStatus(e.message);
  }
}

// Payload for every downstream download: one concrete episode when a series
// title is open, so Library rows keep series/season/episode together.
function downloadMeta() {
  if (!selectedEpisode || !selectedMeta) return selectedMeta;
  const seriesName = selectedMeta.name || '';
  const label = selectedEpisode.label || (selectedEpisode.episode ? `E${selectedEpisode.episode}` : '');
  const episodeName = [seriesName, label, selectedEpisode.display_title || ''].filter(Boolean).join(' - ');
  // `videos`/`series` list every episode and would bloat the download snapshot
  // and the Library task row; the fields D2/D3 read are kept explicitly.
  const { videos, series, links, ...base } = selectedMeta;
  return {
    ...base,
    name: episodeName,
    title: episodeName,
    series_title: seriesName,
    season_num: selectedEpisode.season_group,
    episode_num: selectedEpisode.episode,
    episode_title: selectedEpisode.title || '',
    episode_id: selectedEpisode.id,
    id: selectedEpisode.id,
    in_library: !!selectedEpisode.in_library,
    library_match: selectedEpisode.library_match || null,
  };
}

// The server re-derives the category from `_roxxySource` before saving, so this
// map only makes older payloads explicit. Every known selector maps to its
// category, including JAV: the addon is trusted provenance.
function roxxyCategory(meta) {
  const source = String(meta?._roxxySource || '').toLowerCase();
  const map = { jav: 'jav', english_adult: 'english_adult', onlyfans: 'english_adult', indo_movie: 'indo_movie', donghua: 'donghua' };
  return map[source] || '';
}

function openDetail() {
  rememberRoxxyFocus();
  $('detail-panel').classList.remove('hidden');
  $('detail-panel').classList.add('flex');
  $('detail-overlay').classList.remove('hidden');
  requestAnimationFrame(() => {
    $('detail-overlay').classList.remove('opacity-0');
    $('detail-card').classList.remove('scale-95', 'opacity-0');
  });
  document.body.classList.add('overflow-hidden');
  setTimeout(() => $('detail-panel').querySelector('button')?.focus(), 60);
}

let roxxyHlsInstance = null;
let roxxyHlsScriptPromise = null;

function roxxyPlaybackUrlShape(raw) {
  let url = String(raw || '');
  // The Indo-site proxy hides the real target in a percent-encoded ``url``
  // query param, so ``.mp4%3Flang%3Den`` would never match a plain extension.
  // Only that one same-origin route is unwrapped; foreign links stay as-is.
  if (!url.includes('/api/adult/indo-site/stream?')) return url;
  const match = url.match(/[?&]url=([^&]+)/i);
  if (match) {
    try { url = decodeURIComponent(match[1]); } catch (e) { /* keep proxy form */ }
  }
  return url;
}

function roxxyPlaybackKind(result, stream) {
  if (result?.is_hls === true) return 'hls';
  if (result?.is_hls === false && !result.hls_unknown) return 'progressive';
  if (stream?.is_hls === true) return 'hls';
  if (stream?.is_hls === false) return 'progressive';
  const url = roxxyPlaybackUrlShape(result?.url || stream?.url || '');
  if (/\.m3u8(?:[?#]|$)/i.test(url)) return 'hls';
  if (/\.(?:mp4|m4v|webm|mov|mkv|avi|wmv|flv|mpd)(?:[?#]|$)/i.test(url)) return 'progressive';
  return /\bhls\b/i.test(String(stream?.name || stream?.title || '')) ? 'hls' : 'unknown';
}

function ensureRoxxyHls() {
  if (window.Hls) return Promise.resolve(window.Hls);
  if (!roxxyHlsScriptPromise) {
    roxxyHlsScriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/static/ui/vendor/hls.min.js';
      script.async = true;
      script.onload = () => (window.Hls
        ? resolve(window.Hls)
        : reject(new Error('Aset hls.js tidak memuat pustaka.')));
      script.onerror = () => {
        roxxyHlsScriptPromise = null;
        reject(new Error('Aset hls.js gagal dimuat.'));
      };
      document.head.appendChild(script);
    });
  }
  return roxxyHlsScriptPromise;
}

function stopWebPlayer() {
  if (roxxyHlsInstance) {
    try { roxxyHlsInstance.destroy(); } catch (e) { /* ignore */ }
    roxxyHlsInstance = null;
  }
  const video = $('web-player-video');
  if (video) {
    try { video.pause(); } catch (e) { /* ignore */ }
    video.removeAttribute('src');
    while (video.firstChild) video.removeChild(video.firstChild);
    try { video.load(); } catch (e) { /* ignore */ }
  }
  $('web-player-panel')?.classList.add('hidden');
  $('web-player-title').textContent = '';
  const status = $('web-player-status');
  if (status) {
    status.textContent = 'Pemutar web memakai stream HTTP langsung; subtitle diproksi server agar aman dan terbaca sebagai WebVTT.';
  }
}

function closeDetail() {
  $('detail-overlay').classList.add('opacity-0');
  $('detail-card').classList.add('scale-95', 'opacity-0');
  document.body.classList.remove('overflow-hidden');
  stopWebPlayer();
  setTimeout(() => {
    $('detail-panel').classList.add('hidden');
    $('detail-panel').classList.remove('flex');
    $('detail-overlay').classList.add('hidden');
    restoreRoxxyFocus();
  }, 300);
}

function renderMeta(m) {
  $('detail-title').textContent = m.name || 'Untitled';
  $('detail-description').textContent = m.description || '';
  $('detail-poster').src = m.poster || '';
  $('detail-backdrop').src = m.poster || '';
  $('detail-poster').classList.toggle('hidden', !m.poster);
  const badge = $('library-badge');
  const inLibrary = !!m.in_library;
  const wasInLibrary = !inLibrary && !!m.was_in_library;
  const matched = inLibrary ? (m.library_match || null) : null;
  const wasMatched = wasInLibrary ? (m.was_library_match || null) : null;
  badge.textContent = inLibrary
    ? 'IN LIBRARY'
    : (wasInLibrary ? `WAS IN LIBRARY${roxxyHistoryDate(wasMatched?.deleted_at) ? ` Â· ${roxxyHistoryDate(wasMatched.deleted_at)}` : ''}` : 'NOT IN LIBRARY');
  badge.className = 'inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-bold tracking-wide ' + (
    inLibrary
      ? 'bg-emerald-500 text-emerald-950 shadow-lg shadow-emerald-500/30'
      : (wasInLibrary ? 'bg-amber-500 text-amber-950 shadow-lg shadow-amber-500/30' : 'bg-white/10 text-slate-300')
  );
  badge.title = matched
    ? `Sudah ada di Library: ${matched.title || matched.file_name || 'item'}`
    : (wasMatched
      ? `${roxxyHistoryReason(wasMatched.delete_reason)}${wasMatched.deleted_at ? ` (${roxxyHistoryDate(wasMatched.deleted_at)})` : ''}`
      : '');
  badge.setAttribute('aria-label', inLibrary
    ? 'Video sudah ada di Library'
    : (wasInLibrary ? 'Video pernah ada di Library, sudah dihapus' : 'Video belum ada di Library'));
  
  const fields = [['Kode', m.jav_code], ['Tahun', m.year], ['Studio', m.studio], ['Durasi', m.runtime], ['Genre', (m.genres || []).join(', ')]];
  $('detail-meta').innerHTML = fields.filter(x => x[1]).map(x => `
    <div class="rounded-lg bg-white/[0.04] px-2.5 py-1.5 border border-white/5">
      <span class="block text-[10px] uppercase tracking-wider text-slate-400">${esc(x[0])}</span>
      <div class="font-semibold text-slate-100 truncate">${esc(x[1])}</div>
    </div>
  `).join('');
  refreshDetailCloudAction();
}

function webdlProvider(type) {
  const key = String(type || '').toLowerCase();
  return (window._webdlProviders || {})[key] || null;
}

function refreshDetailCloudAction() {
  const host = $('detail-cloud-action');
  if (!host) return;
  const type = selectedMeta?._roxxyType || selectedMeta?.type || '';
  const provider = webdlProvider(type);
  if (!selectedMeta || !provider) { host.innerHTML = ''; return; }
  host.innerHTML = `<button id="detail-cloud-btn" onclick="sendMetaToTorBoxWebdl()" class="rounded-lg bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 transition hover:bg-emerald-400">â˜ Simpan ke TorBox Cloud (WebDL)</button>
    <p class="mt-1.5 text-[11px] text-slate-400">${esc(provider.label)} didukung WebDL: TorBox mengunduh halaman provider dengan kualitas terbaik, tanpa file lokal.</p>`;
}

async function sendMetaToTorBoxWebdl() {
  if (!selectedMeta) return;
  if (!confirmIfInLibrary('Simpan ke TorBox Cloud')) return;
  const meta = downloadMeta();
  const type = selectedMeta._roxxyType || selectedMeta.type || '';
  const btn = $('detail-cloud-btn');
  const title = meta.name || meta.jav_code || 'Video Feeds';
  try {
    if (btn) { btn.disabled = true; btn.textContent = 'Mengirimâ€¦'; }
    $('roxxy-torbox-state').textContent = 'SUBMITTING';
    $('roxxy-torbox-status').textContent = 'Mengirim halaman provider ke TorBox WebDLâ€¦';
    const r = await fetch('/api/torbox/webdl/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider: type, provider_id: meta.id, title, poster_url: meta.poster || meta.background || '', metadata: meta, subtitles: window._roxxySubtitles || [], category: roxxyCategory(meta) }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    setStatus(j.message || 'Halaman dikirim ke TorBox.');
    $('roxxy-torbox-state').textContent = 'QUEUED';
    $('roxxy-torbox-status').textContent = j.message || 'Halaman dikirim. Memantau TorBoxâ€¦';
    closeDetail();
    openDownloadDrawer();
    showDownloadTab('torbox');
    await refreshRoxxyTorboxStatus();
  } catch (e) {
    $('roxxy-torbox-state').textContent = 'FAILED';
    $('roxxy-torbox-status').textContent = 'Gagal: ' + e.message;
    setStatus('WebDL gagal: ' + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'â˜ Simpan ke TorBox Cloud (WebDL)'; }
  }
}

async function loadWebdlInfo() {
  try {
    const j = await api('/api/torbox/webdl/info');
    window._webdlProviders = {};
    (j.providers || []).forEach(p => { window._webdlProviders[String(p.id || '').toLowerCase()] = p; });
    const count = Number(j.hoster_count) || 0;
    const names = (j.hosters || []).filter(n => /terabox|pikpak|mega|1fichier|mediafire|bunkr|cyberdrop|pixeldrain/i.test(n)).slice(0, 6);
    $('webdl-hint').textContent = count
      ? `${count} hoster didukung TorBox${names.length ? ` (${names.join(', ')}â€¦)` : ''}. Tempel halaman video atau link hoster; TorBox mengunduh ke cloud.`
      : 'Daftar hoster TorBox belum tersedia; link halaman provider yang didukung tetap bisa dikirim.';
    if (j.warning) $('webdl-hint').textContent += ' ' + j.warning;
    refreshDetailCloudAction();
  } catch (e) {
    $('webdl-hint').textContent = 'Info hoster tidak tersedia: ' + e.message;
  }
}

async function submitWebdlUrl() {
  const url = ($('webdl-url').value || '').trim();
  const title = ($('webdl-title').value || '').trim();
  if (!url) { setStatus('Tempel link WebDL terlebih dahulu.'); return; }
  try {
    $('roxxy-torbox-state').textContent = 'SUBMITTING';
    $('roxxy-torbox-status').textContent = 'Mengirim link ke TorBox WebDLâ€¦';
    const r = await fetch('/api/torbox/webdl/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url, title, category: '' }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    $('webdl-url').value = '';
    $('webdl-title').value = '';
    $('roxxy-torbox-state').textContent = 'QUEUED';
    $('roxxy-torbox-status').textContent = j.message || 'Link dikirim.';
    setStatus(j.message || 'Link dikirim ke TorBox.');
    await refreshRoxxyTorboxStatus();
  } catch (e) {
    $('roxxy-torbox-state').textContent = 'FAILED';
    $('roxxy-torbox-status').textContent = 'Gagal: ' + e.message;
    setStatus('WebDL gagal: ' + e.message);
  }
}

function fmtBytes(n) {
  const bytes = Number(n) || 0;
  if (bytes <= 0) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = bytes;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

function labelRoute(s) {
  const map = {
    torbox_magnet: 'TorBox',
    torbox_usenet: 'NZB',
    yt_dlp_candidate: 'yt-dlp',
    aria2_candidate: 'aria2c',
    inspect_http_before_engine: 'HTTP',
    direct: 'langsung',
    manual_inspection: 'manual',
  };
  return map[s.route_hint] || s.kind || 'stream';
}

function sourceFacts(s) {
  const facts = [
    s?.suggested_filename || s?.behaviorHints?.filename || s?.filename ? `File: ${s.suggested_filename || s.behaviorHints?.filename || s.filename}` : '',
    s?.content_length ? `Ukuran: ${fmtBytes(s.content_length)}` : '',
    s?.quality ? `Kualitas: ${s.quality}` : '',
    (window._roxxySubtitles || []).length ? `Subtitle: ${(window._roxxySubtitles || []).map(x => x.lang || x.language || x.langName).filter(Boolean).join(', ')}` : '',
  ];
  return facts.filter(Boolean).join(' · ');
}

function renderStreams(streams, subs) {
  stopWebPlayer();
  window._roxxyStreams = streams;
  window._roxxySubtitles = Array.isArray(subs) ? subs : [];
  window._roxxyCacheStates = {};
  $('stream-list').innerHTML = streams.map((s, i) => `
    <div class="rounded-xl border border-white/10 bg-white/[0.02] p-4 transition hover:border-sky-500/40 hover:bg-white/[0.04]">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="text-sm font-bold text-white">${esc(s.name || s.title || s.description || `Stream ${i + 1}`)}</div>
        <span class="inline-flex items-center gap-1.5">
          ${s.quality ? `<span class="rounded-md bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold uppercase text-emerald-300">${esc(s.quality)}</span>` : ''}
          <span id="stream-route-${i}" class="rounded-md bg-sky-500/15 px-2.5 py-0.5 text-[10px] font-bold uppercase text-sky-300">${esc(labelRoute(s))}</span>
        </span>
      </div>
      <div class="mt-1 text-xs text-slate-400 truncate">${esc(s.behaviorHints?.filename || s.filename || 'Nama file mengikuti server / kode JAV')}</div>
      <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
        <span class="text-xs font-medium ${s.playable === false ? 'text-amber-400' : 'text-emerald-400'}">
          ${s.playable === false ? 'âš  Tidak ditandai playable' : 'â— Tersedia untuk dianalisis'}
        </span>
        <span class="inline-flex items-center gap-2 text-xs text-sky-300" data-analysis-status>
          <span class="h-3 w-3 animate-spin rounded-full border-2 border-sky-300/30 border-t-sky-300"></span>
          Menunggu analisisâ€¦
        </span>
      </div>
      <div id="stream-analysis-${i}" class="mt-2.5 text-xs text-slate-400"></div>
      <div class="mt-2 text-[11px] text-slate-400">${esc(sourceFacts(s))}</div>
      <div class="mt-2.5 flex flex-wrap items-center gap-1.5">
        ${/^https?:\/\//i.test(String(s.url || ''))
          ? `<button type="button" onclick="playStream(${i}, 'web')" class="rounded-lg border border-sky-400/30 bg-sky-400/10 px-2.5 py-1 text-[11px] font-bold text-sky-300 transition hover:bg-sky-400 hover:text-slate-950" title="Putar di pemutar web dengan subtitle">â–¶ Web</button>
             <button type="button" onclick="playStream(${i}, 'vlc')" class="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-slate-200 transition hover:bg-white/10" title="Buka di VLC">VLC</button>
             <button type="button" onclick="playStream(${i}, 'mpv')" class="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-slate-200 transition hover:bg-white/10" title="Buka di MPV">MPV</button>`
          : '<span class="text-[11px] text-slate-500">Pemutar langsung tidak tersedia untuk sumber ini.</span>'}
      </div>
    </div>
  `).join('') || '<div class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">Tidak ada stream tersedia untuk judul ini.</div>';
  
  renderPlayerSubtitleOptions(window._roxxySubtitles);
  $('subtitles-list').textContent = subs.length ? `Subtitle: ${subs.map(x => x.lang || x.langName || 'unknown').join(', ')}` : 'Tanpa subtitle eksternal';
  // Every source is analysed automatically so the user only has to choose a
  // route (yt-dlp, aria2c, cached/uncached TorBox, NZB) instead of pressing one
  // button per stream. Three probes run at a time to stay friendly to hosters.
  // A new stream list or a re-analysis invalidates queued cache results.
  window._roxxyAnalysisGeneration = (window._roxxyAnalysisGeneration || 0) + 1;
  window._roxxyAnalyses = {};
  if (streams.length) analyzeAllStreams();
}

function renderPlayerSubtitleOptions(subs) {
  const select = $('player-subtitle-select');
  if (!select) return;
  const usable = (Array.isArray(subs) ? subs : []).filter(x => x && (x.url || x.vtt_url || x.subtitle_url));
  const options = ['<option value="">Subtitle otomatis</option>'];
  const seen = new Set();
  for (const entry of usable) {
    const language = String(entry.lang || entry.language || entry.langName || '').trim();
    if (!language || seen.has(language)) continue;
    seen.add(language);
    const label = String(entry.label || entry.name || language).trim();
    options.push(`<option value="${esc(language)}">${esc(label)}</option>`);
  }
  select.innerHTML = options.join('');
  select.classList.toggle('hidden', usable.length === 0);
}

function roxxyPlayableSubtitles() {
  return (window._roxxySubtitles || [])
    .filter(x => x && (x.url || x.vtt_url || x.subtitle_url))
    .map(x => ({
      url: x.url || x.vtt_url || x.subtitle_url,
      lang: x.lang || x.language || x.langName || x.name || '',
      label: x.label || x.name || x.lang || x.language || '',
    }));
}

async function playStream(index, mode, allowFallback = true) {
  const stream = (window._roxxyStreams || [])[index];
  const url = String(stream?.url || '').trim();
  if (!/^https?:\/\//i.test(url)) {
    setStatus('Sumber ini bukan URL pemutar langsung; pakai tombol TorBox untuk stream magnet/NZB.');
    return;
  }
  const title = stream?.name || stream?.title || downloadMeta()?.name || 'Video Feeds';
  try {
    setStatus(`Menyiapkan pemutar ${String(mode).toUpperCase()}â€¦`);
    const result = await apiPost('/api/roxxy/player/play', {
      mode,
      url,
      title,
      subtitles: roxxyPlayableSubtitles(),
      subtitle_lang: $('player-subtitle-select')?.value || '',
    });
    if (mode === 'web') {
      renderWebPlayer(result, stream);
      setStatus('Pemutar web siap. Subtitle mengikuti pilihan.');
    } else {
      setStatus(result.message || 'Pemutar dibuka.');
    }
  } catch (e) {
    // Keep the standalone page consistent with GUI v6: a missing native
    // player should fall back to the browser player once.
    if (mode !== 'web' && allowFallback) {
      setStatus(`Pemutar ${String(mode).toUpperCase()} gagal (${e.message}). Beralih ke pemutar Web...`);
      return playStream(index, 'web', false);
    }
    setStatus('Pemutar gagal: ' + e.message + ' Gunakan unduhan lokal atau coba sumber lain.');
  }
}

function renderWebPlayer(result, stream) {
  const panel = $('web-player-panel');
  if (!panel) return;
  panel.classList.remove('hidden');
  $('web-player-title').textContent = result.title || stream?.name || 'Pemutar web';
  const video = $('web-player-video');
  if (!video) return;
  if (roxxyHlsInstance) {
    try { roxxyHlsInstance.destroy(); } catch (e) { /* ignore */ }
    roxxyHlsInstance = null;
  }
  try { video.pause(); } catch (e) { /* ignore */ }
  video.removeAttribute('src');
  while (video.firstChild) video.removeChild(video.firstChild);
  (result.subtitles || []).forEach((track, idx) => {
    const element = document.createElement('track');
    element.kind = 'subtitles';
    element.label = track.label || track.language;
    element.srclang = track.language;
    element.src = track.src;
    if (idx === 0) element.default = true;
    video.appendChild(element);
  });
  const status = $('web-player-status');
  const kind = roxxyPlaybackKind(result, stream);
  const hlsPreferred = Boolean(result.url) && (kind === 'hls' || kind === 'unknown');
  const nativeHls = Boolean(video.canPlayType('application/vnd.apple.mpegurl'));
  const defaultStatus = 'Pemutar web memakai stream HTTP langsung; subtitle diproksi server agar aman dan terbaca sebagai WebVTT.';
  const playNative = (message) => {
    if (roxxyHlsInstance) {
      try { roxxyHlsInstance.destroy(); } catch (e) { /* ignore */ }
      roxxyHlsInstance = null;
    }
    const source = document.createElement('source');
    source.src = result.url;
    video.appendChild(source);
    try { video.load(); } catch (e) { /* ignore */ }
    const playing = video.play();
    if (playing && typeof playing.catch === 'function') playing.catch(() => {});
    if (status) status.textContent = message || defaultStatus;
  };
  if (hlsPreferred) {
    if (status) {
      status.textContent = kind === 'hls'
        ? 'Stream HLS terdeteksi; menyiapkan hls.jsâ€¦'
        : 'Jenis stream belum pasti; mencoba hls.js lebih dahuluâ€¦';
    }
    ensureRoxxyHls()
      .then((Hls) => {
        if (!Hls || typeof Hls.isSupported !== 'function' || !Hls.isSupported()) {
          if (kind === 'unknown' || nativeHls) {
            playNative('hls.js tidak didukung browser; mencoba pemutar asli.');
            return;
          }
          throw new Error('browser ini tidak mendukung Media Source Extensions.');
        }
        let manifestParsed = false;
        let fellBack = false;
        roxxyHlsInstance = new Hls({ enableWorker: true });
        roxxyHlsInstance.on(Hls.Events.ERROR, (_event, data) => {
          if (!data || !data.fatal) return;
          if (kind === 'unknown' && !manifestParsed && !fellBack) {
            fellBack = true;
            playNative('Sumber ini bukan manifest HLS; dialihkan ke pemutar video asli.');
            return;
          }
          if (status) status.textContent = 'HLS gagal diputar di Web. Pakai VLC/MPV atau unduh lewat kartu sumber.';
          setStatus('HLS gagal diputar di Web. Coba VLC/MPV.');
        });
        roxxyHlsInstance.on(Hls.Events.MANIFEST_PARSED, () => {
          manifestParsed = true;
          const playing = video.play();
          if (playing && typeof playing.catch === 'function') playing.catch(() => {});
        });
        roxxyHlsInstance.loadSource(result.url);
        roxxyHlsInstance.attachMedia(video);
        if (status) status.textContent = 'Stream HLS diputar lewat hls.js.';
      })
      .catch((err) => {
        if (kind === 'unknown') {
          playNative(`HLS tidak tersedia (${err.message}); dialihkan ke pemutar asli.`);
          return;
        }
        if (status) status.textContent = `HLS tidak dapat diputar di Web: ${err.message} Pakai VLC/MPV atau unduh lokal.`;
      });
  } else if (result.url) {
    playNative('');
  }
  panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function analyzeAllStreams() {
  const streamsRef = window._roxxyStreams || [];
  const queue = streamsRef.map((_, i) => i);
  window._roxxyAnalysisGeneration = (window._roxxyAnalysisGeneration || 0) + 1;
  window._roxxyAnalyses = {};
  const workers = Array.from({ length: Math.min(3, queue.length) }, async () => {
    while (queue.length) {
      const i = queue.shift();
      await analyzeStream(i);
    }
  });
  return Promise.allSettled(workers);
}

function analysisActions(a, i) {
  const options = Array.isArray(a.options) ? a.options : [];
  if (!options.length) return '';
  const buttons = options.map(option => {
    const recommended = option.recommended ? ' ring-1 ring-sky-400/60' : '';
    if (option.engine === 'torbox' && option.kind === 'torrent') {
      const cached = option.mode === 'cached';
      const cacheReady = !cached || window._roxxyCacheStates?.[i] === true;
      const disabled = cacheReady ? '' : ' disabled title="Menunggu verifikasi cache atau torrent belum tercache."';
      const disabledClass = cacheReady ? '' : ' opacity-40 cursor-not-allowed';
      return `<button data-cache-mode="${cached ? 'cached' : 'uncached'}"${disabled} class="rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${cached ? 'bg-emerald-500 text-slate-950 hover:bg-emerald-400' : 'bg-slate-700 text-white hover:bg-slate-600'}${recommended}${disabledClass}" onclick="sendMagnetToTorBox(${i}, '${option.mode}')">${cached ? 'âš¡' : 'â‡ª'} ${esc(option.label)}</button>`;
    }
    if (option.engine === 'torbox' && option.kind === 'usenet') {
      return `<button class="rounded-lg bg-emerald-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-emerald-400${recommended}" onclick="sendNzbToTorBox(${i})">NZB ke TorBox</button>`;
    }
    if (option.disabled) {
      // The server could not probe the URL headers, so this route would fail
      // with a 400. Show it greyed out with the reason instead of hiding it.
      return `<button type="button" disabled title="${esc(option.disabled_reason || 'Perlu probe header server')}" class="cursor-not-allowed rounded-lg bg-slate-800 px-3.5 py-1.5 text-xs font-bold text-slate-500${recommended}">â¬‡ ${esc(option.label)} Â· perlu probe header</button>`;
    }
    return `<button class="rounded-lg bg-sky-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-sky-400${recommended}" onclick="startLocalDownload(${i}, '${option.engine}')">â¬‡ ${esc(option.label)}</button>`;
  }).join('');
  return `<div class="mt-2.5 flex flex-wrap items-center gap-2">${buttons}</div>`;
}

async function analyzeStream(i) {
  const streamsRef = window._roxxyStreams || [];
  const s = streamsRef[i];
  if (!s) return;
  const out = $(`stream-analysis-${i}`);
  if (out) out.innerHTML = '<div class="animate-pulse text-sky-300">Menganalisis URL dan tipe streamâ€¦</div>';
  try {
    const r = await fetch('/api/roxxy/analyze', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stream: s }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    // Another title/episode opened while analysis was running: drop the result.
    if (window._roxxyStreams !== streamsRef) return;
    const a = j.analysis;
    window._roxxyAnalyses = window._roxxyAnalyses || {};
    window._roxxyAnalyses[i] = a;
    const sourceFactsEl = document.getElementById(`stream-source-facts-${i}`);
    if (sourceFactsEl) {
      const card = a.source_card || {};
      sourceFactsEl.textContent = [
        card.filename ? `File: ${card.filename}` : '',
        card.size_bytes ? `Ukuran: ${fmtBytes(card.size_bytes)}` : '',
        card.quality ? `Kualitas: ${card.quality}` : '',
        Array.isArray(card.subtitle_languages) && card.subtitle_languages.length ? `Subtitle: ${card.subtitle_languages.join(', ')}` : '',
        card.type === 'torrent' && card.tracker_count ? `Tracker: ${card.tracker_count}` : '',
      ].filter(Boolean).join(' · ');
    }
    const meta = [a.quality, fmtBytes(a.content_length)].filter(Boolean).join(' Â· ');
    const engineLabel = a.resolved
      ? `Engine: <span class="text-sky-400">${esc(a.engine)}</span>`
      : (a.engine === 'pending_http_inspection'
          ? 'Header server belum terbaca'
          : `Engine: <span class="text-sky-400">${esc(a.engine)}</span>`);
    out.innerHTML = `<div class="rounded-lg border border-white/10 bg-black/50 p-3"><div class="font-bold text-white">${engineLabel}${meta ? ` Â· ${esc(meta)}` : ''}</div><div class="mt-0.5 text-slate-300">${esc(a.reason)}</div>${a.inspect_error ? `<div class="mt-1 text-amber-300">${esc(a.inspect_error)}</div>` : ''}${a.engine === 'torbox' && a.magnet ? '<div data-cache-state class="mt-1 text-slate-400">Memeriksa cache TorBoxâ€¦</div>' : ''}${analysisActions(a, i)}</div>`;
    const route = $(`stream-route-${i}`);
    if (route) route.textContent = a.engine === 'torbox'
      ? (a.nzb_url ? 'NZB' : 'TorBox')
      : String(a.engine || 'manual').replace('pending_http_inspection', 'HTTP');
    const status = out.parentElement?.querySelector('[data-analysis-status]');
    if (status) status.innerHTML = a.resolved
      ? '<span class="h-2 w-2 rounded-full bg-emerald-400"></span> Sumber siap diunduh'
      : '<span class="h-2 w-2 rounded-full bg-amber-400"></span> Pilih sumber secara manual';
    if (a.engine === 'torbox' && a.magnet) queueTorboxCacheCheck(i);
  } catch (e) {
    if (out) out.textContent = 'Analisis gagal: ' + e.message;
    const status = out?.parentElement?.querySelector('[data-analysis-status]');
    if (status) status.innerHTML = '<span class="h-2 w-2 rounded-full bg-rose-400"></span> Gagal mencari sumber';
  }
}

async function startLocalDownload(i, engine = '') {
  const s = (window._roxxyStreams || [])[i];
  if (!s) return;
  if (!confirmIfInLibrary(engine === 'aria2c' ? 'Download lokal via aria2c' : 'Download lokal via yt-dlp')) return;
  try {
    const r = await fetch('/api/roxxy/local/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stream: s, meta: downloadMeta(), subtitles: window._roxxySubtitles || [], download_path: $('download-path').value, engine }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    setStatus(`Download lokal dimulai: ${j.job.title}`);
    refreshLocalQueue();
    closeDetail();
    openDownloadDrawer();
    showDownloadTab('local');
  } catch (e) { setStatus('Gagal memulai download lokal: ' + e.message); }
}

async function retryJob(id) {
  try {
    const r = await fetch(`/api/roxxy/local/retry/${encodeURIComponent(id)}`, { method: 'POST' });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    setStatus('Percobaan ulang dimulai.');
    refreshLocalQueue();
  } catch (e) {
    setStatus('Retry gagal: ' + e.message);
  }
}

async function clearLocalHistory() {
  if (!confirm('Hapus riwayat download lokal yang sudah selesai? File di folder tidak ikut terhapus.')) return;
  try {
    const r = await fetch('/api/roxxy/local/clear', { method: 'POST' });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    setStatus(j.removed ? `${j.removed} riwayat download dibersihkan.` : 'Tidak ada riwayat yang perlu dibersihkan.');
    refreshLocalQueue();
  } catch (e) {
    setStatus('Gagal membersihkan riwayat: ' + e.message);
  }
}

async function cancelLocalJob(id) {
  if (!confirm('Batalkan download ini? Proses downloader dihentikan.')) return;
  try {
    const r = await fetch(`/api/roxxy/local/cancel/${encodeURIComponent(id)}`, { method: 'POST' });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    setStatus('Download dibatalkan.');
    refreshLocalQueue();
  } catch (e) {
    setStatus('Gagal membatalkan download: ' + e.message);
  }
}

// Badge IN LIBRARY hanya informasi, jadi unduhan tetap boleh dilanjutkan.
// Konfirmasi ini mencegah unduhan ulang yang tidak disengaja.
function confirmIfInLibrary(action) {
  const target = downloadMeta();
  if (!target || !target.in_library) return true;
  const match = target.library_match || {};
  const label = match.title || match.file_name || 'judul ini';
  return confirm(`${action}: "${label}" sudah ada di Library. Tetap unduh?`);
}

const LIBRARY_PROGRESS_STAGES = new Set(['queued', 'validating', 'identified', 'registering', 'metadata', 'classification', 'cover', 'subtitle']);
let localActiveCount = 0;
let torboxActiveCount = 0;
let libraryResultsStale = false;

function isLocalJobFinished(job) {
  return (job.status === 'completed' || job.status === 'failed' || job.status === 'cancelled')
    && !LIBRARY_PROGRESS_STAGES.has(String(job.library_status || ''));
}

function isLocalJobActive(job) {
  if (!job) return false;
  if (job.status === 'queued' || job.status === 'downloading') return true;
  // A finished download that is still being validated/registered also counts:
  // the item is not in the Library yet.
  return job.status === 'completed' && LIBRARY_PROGRESS_STAGES.has(String(job.library_status || ''));
}

function updateDownloadBadge() {
  const total = localActiveCount + torboxActiveCount;
  const badge = $('download-center-count');
  badge.textContent = `${total} aktif`;
  badge.title = `${localActiveCount} lokal aktif, ${torboxActiveCount} TorBox aktif`;
}

async function refreshLocalQueue() {
  try {
    const r = await fetch('/api/roxxy/local/queue');
    const j = await r.json();
    if (!j.ok) return;
    const jobs = j.jobs || [];
    const active = jobs.filter(isLocalJobActive);
    localActiveCount = active.length;
    updateDownloadBadge();
    $('local-queue-count').textContent = `${active.length} aktif`;
    $('local-clear-btn').classList.toggle('hidden', !jobs.some(isLocalJobFinished));
    if (!jobs.length) {
      $('local-queue-list').innerHTML = '<p class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">Belum ada download lokal.</p>';
      return;
    }
    $('local-queue-list').innerHTML = jobs.map(x => {
      const pct = Math.max(0, Math.min(100, Number(x.progress) || 0));
      const engineLabel = x.engine_active || x.engine || 'downloader';
      const color = x.status === 'completed' ? 'text-emerald-400' : x.status === 'failed' ? 'text-rose-400' : (x.status === 'cancelled' ? 'text-slate-400' : 'text-sky-400');
      const barColor = x.status === 'completed' ? 'bg-emerald-400' : x.status === 'failed' ? 'bg-rose-500' : (x.status === 'cancelled' ? 'bg-slate-500' : 'bg-sky-400');
      const retry = Number(x.attempts) >= 3
        ? '<div class="mt-2 rounded-lg border border-rose-500/20 bg-rose-500/5 px-3 py-1 text-[11px] text-rose-300/70">Batas 3x percobaan ulang tercapai. Pilih ulang dari katalog.</div>'
        : `<button class="mt-2 rounded-lg bg-rose-500/15 px-3 py-1 text-[11px] font-semibold text-rose-300 transition hover:bg-rose-500/25" title="Mulai ulang download dengan engine yang sama" onclick="retryJob('${esc(x.id)}')">&#8635; Coba ulang${Number(x.attempts) > 0 ? ` (${esc(x.attempts)}x)` : ''}</button>`;
      return `
        <article class="rounded-xl border border-white/10 bg-white/[0.03] p-3.5">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0 text-xs font-bold text-white line-clamp-2">${esc(x.title)}</div>
            <div class="shrink-0 text-[11px] font-bold ${color}">${esc(x.status.toUpperCase())} Â· ${pct.toFixed(0)}%</div>
          </div>
          <div class="mt-2.5 h-1.5 overflow-hidden rounded-full bg-white/10">
            <div class="h-full rounded-full ${barColor} transition-all duration-300" style="width:${pct}%"></div>
          </div>
          <div class="mt-2 flex items-center justify-between text-[11px] text-slate-400">
            <span>${esc(engineLabel)} Â· ${esc(x.message || '')}</span>
          </div>
          ${x.library_status ? `<div class="mt-1 text-[11px] text-emerald-300">Library: ${esc(x.library_message || x.library_status)}</div>` : ''}
          <div class="mt-0.5 truncate text-[10px] text-slate-500">${esc(x.filename || '')}</div>
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            ${(x.status === 'queued' || x.status === 'downloading') ? `<button class="rounded-lg bg-rose-500/15 px-3 py-1 text-[11px] font-semibold text-rose-300 transition hover:bg-rose-500/25" title="Hentikan proses downloader" onclick="cancelLocalJob('${esc(x.id)}')">âœ• Batal</button>` : ''}
            ${x.status === 'failed' ? retry : ''}
          </div>
        </article>`;
    }).join('');
  } catch (e) { $('local-queue-list').textContent = 'Gagal membaca antrean lokal: ' + e.message; }
}
setInterval(refreshLocalQueue, 3000);
refreshLocalQueue();

function renderRoxxyMainQueue(active, syncing) {
  const downloading = (active || []).filter(x => Number(x.progress ?? 0) < 100);
  downloading.sort((a, b) => Number(b.progress ?? 0) - Number(a.progress ?? 0));
  const importing = (syncing || []).map(x => ({ ...x, _importing: true }));
  const queue = downloading.concat(importing);
  $('torbox-queue-count').textContent = `${queue.length} aktif`;
  torboxActiveCount = queue.length;
  updateDownloadBadge();
  if (!queue.length) {
    $('torbox-main-queue-list').innerHTML = '<p class="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-500">Tidak ada download TorBox aktif.</p>';
    return;
  }
  $('torbox-main-queue-list').innerHTML = queue.map((x, i) => {
    const importing_ = !!x._importing;
    const pct = importing_ ? 100 : Math.max(0, Math.min(100, Number(x.progress) || 0));
    const title = esc(x.title || `TorBox download ${i + 1}`);
    const sourceLabel = esc([x.source_label, x.category].filter(Boolean).join(' Â· '));
    const state = esc(importing_ ? 'import library' : (x.download_state || 'downloading'));
    const barColor = importing_ ? 'bg-emerald-400' : 'bg-amber-400';
    const pctColor = importing_ ? 'text-emerald-400' : 'text-amber-400';
    const stage = String(x.library_stage || '');
    const stageLabel = importing_ || stage
      ? `<div class="mt-1 text-[11px] ${stage === 'failed' ? 'text-rose-300' : 'text-emerald-300'}">Library: ${esc(x.library_message || stageLabelText(stage))}</div>`
      : '';
    return `
      <article class="rounded-xl border border-white/10 bg-white/[0.03] p-3.5">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0 text-xs font-bold text-white line-clamp-2">${title}</div>
          <div class="shrink-0 text-[11px] font-bold ${pctColor}">${importing_ ? 'LIBRARY' : pct.toFixed(1) + '%'} Â· ${state}</div>
        </div>
        <div class="mt-2.5 h-1.5 overflow-hidden rounded-full bg-white/10">
          <div class="h-full rounded-full ${barColor} transition-all duration-300" style="width:${pct}%"></div>
        </div>
        ${sourceLabel ? `<div class="mt-1 text-[10px] text-slate-500">${sourceLabel}</div>` : ''}
        ${stageLabel}
      </article>`;
  }).join('');
}

function stageLabelText(stage) {
  const map = {
    queued: 'menunggu giliran impor',
    importing: 'mengimpor ke Libraryâ€¦',
    metadata: 'menyimpan metadata sumberâ€¦',
    classification: 'mencatat klasifikasiâ€¦',
    cover: 'menyimpan cover sumberâ€¦',
    subtitle: 'memeriksa dan melengkapi subtitle EN/IDâ€¦',
    completed: 'terdaftar di Library',
    failed: 'gagal masuk Library',
  };
  return map[stage] || 'menunggu impor ke Libraryâ€¦';
}

async function refreshRoxxyTorboxStatus() {
  try {
    const r = await fetch('/api/torbox/watch-status');
    const d = await r.json();
    if (!d.ok) return;
    const active = d.active || [], syncing = d.syncing || [], imported = d.newly_imported || [];
    renderRoxxyMainQueue(active, syncing);
    if (imported.length) handleLibraryUpdated(imported);
    
    const first = active.find(v => Number(v.progress ?? 0) < 100);
    if (first) {
      $('roxxy-torbox-state').textContent = 'DOWNLOADING';
      $('roxxy-torbox-status').textContent = `${first.title || 'Download'} Â· ${Number(first.progress) || 0}%`;
    } else if (syncing.length) {
      $('roxxy-torbox-state').textContent = 'IMPORTING';
      const firstSync = syncing[0] || {};
      $('roxxy-torbox-status').textContent = syncing.length === 1
        ? `${firstSync.title || 'Item'} â€” ${firstSync.library_message || 'mengimpor ke Libraryâ€¦'}`
        : `${syncing.length} item ke Library â€” ${firstSync.library_message || 'mengimporâ€¦'}`;
    } else if (imported.length) {
      $('roxxy-torbox-state').textContent = 'IMPORTED';
      $('roxxy-torbox-status').textContent = `${imported.length} item berhasil diimpor ke Library.`;
    } else {
      $('roxxy-torbox-state').textContent = 'IDLE';
      $('roxxy-torbox-status').textContent = 'Tidak ada download aktif.';
    }
  } catch (e) {
    $('roxxy-torbox-state').textContent = 'ERROR';
    $('roxxy-torbox-status').textContent = 'Gagal mengambil status TorBox: ' + e.message;
  }
}

function updateLibraryRefreshButton() {
  const btn = $('results-refresh-btn');
  if (btn) btn.classList.toggle('hidden', !libraryResultsStale);
}

async function refreshCatalogResults() {
  if (!catalogs.length) { setStatus('Manifest belum dimuat. Klik â†» Catalogs.'); return; }
  libraryResultsStale = false;
  updateLibraryRefreshButton();
  await fetchCatalogPage(true);
}

async function refreshSelectedMetaBadge() {
  if (!selectedMeta || $('detail-panel').classList.contains('hidden')) return;
  try {
    const type = selectedMeta._roxxyType || selectedMeta.type;
    const source = selectedMeta._roxxySource || 'english_adult';
    const catalogId = selectedMeta._roxxyCatalogId || '';
    const keepEpisodeId = selectedEpisode?.id || '';
    const m = await api(`/api/roxxy/meta/${encodeURIComponent(type)}/${encodeURIComponent(selectedMeta.id)}${roxxyQuery(source)}`);
    selectedMeta = { ...(m.meta || {}), _roxxyType: type, _roxxySource: source, _roxxyCatalogId: catalogId };
    selectedEpisode = keepEpisodeId ? findEpisode(keepEpisodeId) : null;
    renderMeta(selectedMeta);
    if (isSeriesMeta(selectedMeta)) renderSeries(selectedMeta);
  } catch (e) {
    // Badge tetap memakai hasil sebelumnya; pengguna bisa membuka ulang detail.
  }
}

// Dipanggil saat auto-import TorBox menambahkan judul baru ke Library.
function handleLibraryUpdated(imported) {
  const count = (imported || []).length;
  if (!count) return;
  setStatus(`${count} judul baru masuk Library; badge IN LIBRARY diperbarui.`);
  refreshSelectedMetaBadge();
  if (roxxySearchAllState) {
    // Mode "semua katalog" berat untuk dimuat ulang otomatis; sediakan tombol.
    libraryResultsStale = true;
    updateLibraryRefreshButton();
  } else if (selectedCatalog) {
    // Mode satu katalog hanya butuh satu permintaan.
    fetchCatalogPage(true);
  }
}

async function sendMagnetToTorBox(i, mode = 'cached') {
  const a = (window._roxxyAnalyses || {})[i];
  if (!a || a.engine !== 'torbox' || !a.magnet) { setStatus('Magnet tidak tersedia.'); return; }
  if (!confirmIfInLibrary('Kirim ke TorBox')) return;
  const stream = (window._roxxyStreams || [])[i] || {};
  const meta = downloadMeta();
  const title = meta.name || meta.jav_code || 'Video Feeds';
  const expected = a.suggested_filename || stream.behaviorHints?.filename || stream.filename || '';
  try {
    $('roxxy-torbox-state').textContent = 'SUBMITTING';
    $('roxxy-torbox-status').textContent = mode === 'cached'
      ? 'Mengirim Magnet cached ke TorBoxâ€¦'
      : 'Mengirim Torrent (uncached) ke TorBoxâ€¦';
    const r = await fetch('/api/torbox/add-cached', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind: 'torrent', cache_mode: mode, magnet: a.magnet, title, expected_filename: expected, poster_url: meta.poster || meta.background || '', metadata: meta, subtitles: window._roxxySubtitles || [], category: roxxyCategory(meta) }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    setStatus(j.message || 'Magnet dikirim ke TorBox.');
    $('roxxy-torbox-state').textContent = 'QUEUED';
    $('roxxy-torbox-status').textContent = j.message || 'Magnet dikirim. Memantau TorBoxâ€¦';
    closeDetail();
    openDownloadDrawer();
    showDownloadTab('torbox');
    await refreshRoxxyTorboxStatus();
  } catch (e) {
    $('roxxy-torbox-state').textContent = 'FAILED';
    $('roxxy-torbox-status').textContent = 'Gagal: ' + e.message;
    setStatus('Pengiriman TorBox gagal: ' + e.message);
  }
}

async function sendNzbToTorBox(i) {
  const a = (window._roxxyAnalyses || {})[i];
  const stream = (window._roxxyStreams || [])[i] || {};
  const nzbUrl = a?.nzb_url || (String(stream.url || '').toLowerCase().includes('.nzb') ? stream.url : '');
  if (!nzbUrl) { setStatus('Link NZB tidak tersedia.'); return; }
  if (!confirmIfInLibrary('Kirim NZB ke TorBox')) return;
  const meta = downloadMeta();
  const title = meta.name || meta.jav_code || 'Video Feeds';
  const expected = a?.suggested_filename || stream.behaviorHints?.filename || stream.filename || '';
  try {
    $('roxxy-torbox-state').textContent = 'SUBMITTING';
    $('roxxy-torbox-status').textContent = 'Mengirim NZB ke TorBox Usenetâ€¦';
    const r = await fetch('/api/torbox/add-cached', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind: 'usenet', nzb_url: nzbUrl, title, expected_filename: expected, poster_url: meta.poster || meta.background || '', metadata: meta, subtitles: window._roxxySubtitles || [], category: roxxyCategory(meta) }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    setStatus(j.message || 'NZB dikirim ke TorBox.');
    $('roxxy-torbox-state').textContent = 'QUEUED';
    $('roxxy-torbox-status').textContent = j.message || 'NZB dikirim. Memantau TorBoxâ€¦';
    closeDetail();
    openDownloadDrawer();
    showDownloadTab('torbox');
    await refreshRoxxyTorboxStatus();
  } catch (e) {
    $('roxxy-torbox-state').textContent = 'FAILED';
    $('roxxy-torbox-status').textContent = 'Gagal: ' + e.message;
    setStatus('Pengiriman NZB gagal: ' + e.message);
  }
}

let roxxyCacheTimer = null;
let roxxyCacheGeneration = 0;
const roxxyCacheQueue = new Set();

async function checkTorboxCacheBatch(indices) {
  const analyses = window._roxxyAnalyses || {};
  const pairs = [];
  const magnets = [];
  const seen = new Set();
  for (const i of indices) {
    const a = analyses[i];
    if (!a || !a.magnet) continue;
    const hash = magnetHash(a.magnet);
    if (!hash) continue;
    pairs.push({ i, hash });
    if (!seen.has(hash)) { seen.add(hash); magnets.push(a.magnet); }
  }
  if (!pairs.length) return;
  const generation = roxxyCacheGeneration;
  const target = i => document.querySelector(`#stream-analysis-${i} [data-cache-state]`);
  try {
    // One TorBox request for the whole list instead of one per magnet.
    const r = await fetch('/api/roxxy/torbox-cache-check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ magnets }) });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
    // A new title/re-analysis replaces the stream list; drop stale results.
    if (generation !== (window._roxxyAnalysisGeneration || 0)) return;
    const results = j.results || {};
    for (const { i, hash } of pairs) {
      const box = target(i);
      if (!box) continue;
      const cached = !!results[hash];
      window._roxxyCacheStates = window._roxxyCacheStates || {};
      window._roxxyCacheStates[i] = cached;
      box.className = 'mt-1 text-xs font-medium ' + (cached ? 'text-emerald-400' : 'text-amber-400');
      box.textContent = cached ? 'âœ“ Instant Cached di TorBox. Pilih Cached TorBox.' : 'âš  Belum ter-cache. TorBox akan mengunduh torrent terlebih dahulu.';
      const cachedButton = document.querySelector(`#stream-analysis-${i} button[data-cache-mode="cached"]`);
      if (cachedButton) {
        cachedButton.disabled = !cached;
        cachedButton.title = cached ? '' : 'Torrent belum ter-cache; pilih Torrent ke TorBox.';
        cachedButton.classList.toggle('opacity-40', !cached);
        cachedButton.classList.toggle('cursor-not-allowed', !cached);
      }
    }
  } catch (e) {
    if (generation !== (window._roxxyAnalysisGeneration || 0)) return;
    for (const { i } of pairs) {
      window._roxxyCacheStates = window._roxxyCacheStates || {};
      window._roxxyCacheStates[i] = null;
      const box = target(i);
      if (!box) continue;
      box.className = 'mt-1 text-xs text-amber-400';
      box.textContent = 'Status cache tidak tersedia: ' + e.message;
    }
  }
}

function magnetHash(magnet) {
  const match = String(magnet || '').match(/urn:btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})/i);
  return match ? match[1].toLowerCase() : '';
}

// Analysed magnets are queued for a moment so the whole stream list shares one
// cache check; a re-analysis starts a new generation and drops stale results.
function queueTorboxCacheCheck(i) {
  const generation = window._roxxyAnalysisGeneration || 0;
  if (generation !== roxxyCacheGeneration) {
    roxxyCacheQueue.clear();
    roxxyCacheGeneration = generation;
  }
  roxxyCacheQueue.add(i);
  if (roxxyCacheTimer) return;
  roxxyCacheTimer = setTimeout(() => {
    roxxyCacheTimer = null;
    const batch = Array.from(roxxyCacheQueue);
    roxxyCacheQueue.clear();
    checkTorboxCacheBatch(batch);
  }, 300);
}

// ---- Keyboard navigation, modal focus trap, and persisted filters ----
function roxxyVisibleCardButtons() {
  return Array.from(document.querySelectorAll('#catalog-results .poster-card'))
    .filter(el => !el.classList.contains('hidden') && el.offsetParent !== null);
}

function roxxyIsTypingTarget(el) {
  if (!el) return false;
  const tag = String(el.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || !!el.isContentEditable;
}

function roxxyTopPanel() {
  const detail = $('detail-panel');
  if (detail && !detail.classList.contains('hidden')) return detail;
  const settings = $('settings-panel');
  if (settings && !settings.classList.contains('hidden')) return settings;
  const drawer = $('download-center');
  if (drawer && !drawer.classList.contains('hidden')) return drawer;
  return null;
}

function roxxyFocusCard(button) {
  if (!button) return;
  try { button.focus({ preventScroll: true }); } catch (e) { button.focus(); }
  button.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
}

function roxxyCardCenter(el) {
  const rect = el.getBoundingClientRect();
  return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
}

function roxxyMoveCardFocus(direction) {
  const buttons = roxxyVisibleCardButtons();
  if (!buttons.length) return;
  const currentIndex = buttons.indexOf(document.activeElement);
  if (currentIndex === -1) {
    roxxyFocusCard(buttons[direction === 'left' || direction === 'up' ? buttons.length - 1 : 0]);
    return;
  }
  const current = buttons[currentIndex];
  const center = roxxyCardCenter(current);
  let best = null;
  let bestScore = Infinity;
  for (const button of buttons) {
    if (button === current) continue;
    const candidate = roxxyCardCenter(button);
    const dx = candidate.x - center.x;
    const dy = candidate.y - center.y;
    let primary;
    let secondary;
    if (direction === 'right') {
      if (dx <= 4) continue;
      primary = dx; secondary = Math.abs(dy);
    } else if (direction === 'left') {
      if (dx >= -4) continue;
      primary = -dx; secondary = Math.abs(dy);
    } else if (direction === 'down') {
      if (dy <= 4) continue;
      primary = dy; secondary = Math.abs(dx);
    } else {
      if (dy >= -4) continue;
      primary = -dy; secondary = Math.abs(dx);
    }
    const score = primary + secondary * 1.6;
    if (score < bestScore) { bestScore = score; best = button; }
  }
  if (best) roxxyFocusCard(best);
}

function roxxyTrapModalFocus(e, panel) {
  const focusables = Array.from(panel.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  )).filter(el => el.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault(); last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault(); first.focus();
  }
}

function handleRoxxyKeydown(e) {
  const panel = roxxyTopPanel();
  if (e.key === 'Escape') {
    if (panel === $('detail-panel')) { closeDetail(); return; }
    if (panel === $('settings-panel')) { closeSettings(); return; }
    if (panel === $('download-center')) { closeDownloadDrawer(); return; }
    if (roxxyIsTypingTarget(document.activeElement)) { document.activeElement.blur(); return; }
    return;
  }
  if (panel) {
    if (e.key === 'Tab') roxxyTrapModalFocus(e, panel);
    return;
  }
  if (roxxyIsTypingTarget(document.activeElement)) return;
  if (e.key === '/') {
    e.preventDefault();
    $('search-query').focus();
    $('search-query').select();
    return;
  }
  if (e.key === 'Home' || e.key === 'End') {
    const buttons = roxxyVisibleCardButtons();
    if (buttons.length) {
      e.preventDefault();
      roxxyFocusCard(e.key === 'Home' ? buttons[0] : buttons[buttons.length - 1]);
    }
    return;
  }
  if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {
    if (!roxxyVisibleCardButtons().length) return;
    e.preventDefault();
    roxxyMoveCardFocus(e.key.replace('Arrow', '').toLowerCase());
  }
}

$('search-query').addEventListener('keydown', e => { if (e.key === 'Enter') loadCatalog(); });
$('search-query').addEventListener('input', () => persistUiState({ query: $('search-query').value }));
// Catalog-result filters are client-side; a real catalog genre reloads the
// catalog from the addon with its `genre` extra so the server does the filtering.
$('genre-select').addEventListener('change', applyGenreSelection);
$('catalog-filter-select').addEventListener('change', applyCatalogSearchFilter);
$('sort-select').addEventListener('change', e => {
  persistUiState({ sort: e.target.value });
  applySortToRenderedCatalog();
});
$('search-all-catalogs').addEventListener('change', e => {
  persistUiState({ searchAll: e.target.checked });
  // Swap the toolbar controls as soon as the mode changes, not only on "Cari".
  const allMode = e.target.checked && !!$('search-query').value.trim();
  updateCatalogControls(allMode);
  if (allMode && !roxxySearchAllState) {
    $('catalog-filter-select').innerHTML = '<option value="">Semua katalog</option>';
  }
});
document.addEventListener('keydown', handleRoxxyKeydown);

// Restore the persisted toolbar/tab state before the first request.
$('search-query').value = roxxyUiState.query || '';
$('search-all-catalogs').checked = !!roxxyUiState.searchAll;
if (['default', 'recent', 'size'].includes(roxxyUiState.sort)) $('sort-select').value = roxxyUiState.sort;
showDownloadTab(roxxyUiState.tab === 'torbox' ? 'torbox' : 'local');

// Always keep the header badge and TorBox panel fresh, including downloads
// started before this page was opened. The status route is memory-only.
setInterval(refreshRoxxyTorboxStatus, 5000);
refreshRoxxyTorboxStatus();
loadWebdlInfo();
loadConfig().then(() => {
  // A returning user gets their last source/catalog/search loaded automatically.
  if (roxxyUiState.source || roxxyUiState.catalog || roxxyUiState.query) loadManifest();
});
// Inline catalog markup uses these handlers; expose module bindings for compatibility.
Object.assign(window, {
  activeCatalogs,
  allSearchHasMore,
  analysisActions,
  analyzeAllStreams,
  appendAllSearchItems,
  applyCatalogSearchFilter,
  applyGenreSelection,
  applySortToRenderedCatalog,
  catalogExtra,
  catalogExtras,
  catalogKey,
  catalogRequiredGenre,
  catalogSupportsSearch,
  closeDetail,
  closeDownloadDrawer,
  closeSettings,
  confirmIfInLibrary,
  currentRoxxySort,
  downloadMeta,
  ensureRoxxyHls,
  episodeCard,
  esc,
  findEpisode,
  finishCatalogSearchProgress,
  fmtBytes,
  handleLibraryUpdated,
  handleRoxxyKeydown,
  hideSeriesPanel,
  isLocalJobActive,
  isLocalJobFinished,
  isSeriesMeta,
  labelRoute,
  loadRoxxyUiState,
  magnetHash,
  newAllSearchState,
  openDetail,
  openDownloadDrawer,
  openSettings,
  persistUiState,
  populateCatalogOptions,
  populateSelectedCatalogGenres,
  queueTorboxCacheCheck,
  recordRoxxySearch,
  refreshDetailCloudAction,
  rememberRoxxyFocus,
  renderCatalogCards,
  renderCatalogSearchSummary,
  renderEpisodeBadge,
  renderEpisodeGrid,
  renderMeta,
  renderPlayerSubtitleOptions,
  renderRoxxyMainQueue,
  renderSeries,
  renderSourceOptions,
  renderStreams,
  renderWebPlayer,
  restoreRoxxyFocus,
  roxxyCardCenter,
  roxxyCardRating,
  roxxyCardReleaseTs,
  roxxyCardRuntime,
  roxxyCardSize,
  roxxyCardYear,
  roxxyCategory,
  roxxyFileSizeBytes,
  roxxyFocusCard,
  roxxyHistoryDate,
  roxxyHistoryReason,
  roxxyIsTypingTarget,
  roxxyMoveCardFocus,
  roxxyPlayableSubtitles,
  roxxyPlaybackKind,
  roxxyQuery,
  roxxyTopPanel,
  roxxyTrapModalFocus,
  roxxyVisibleCardButtons,
  searchableCatalogs,
  seasonLabel,
  selectCatalog,
  selectSeason,
  selectSource,
  setCatalogSearchProgress,
  setStatus,
  showDownloadTab,
  sortRoxxyItemsForDisplay,
  sortRoxxySearchResults,
  sourceInfo,
  stageLabelText,
  stopWebPlayer,
  syncEpisodeSelection,
  updateCatalogControls,
  updateDetailHeader,
  updateDownloadBadge,
  updateLibraryRefreshButton,
  updateLoadMoreButton,
  webdlProvider,
});

export const ROXXY_VIEW = Object.freeze({ name: 'roxxy', status: 'native' });

