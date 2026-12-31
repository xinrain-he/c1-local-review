(() => {
  const $ = (s) => document.querySelector(s);
  const grid = $('#grid');
  const emptyEl = $('#empty');
  const connEl = $('#conn');
  const folderEl = $('#folder');
  const countEl = $('#count');
  const viewer = $('#viewer');
  const stage = $('#stage');
  const photo = $('#photo');
  const heat = $('#heat');
  const clip = $('#clip');
  const vname = $('#vname');
  const vcounter = $('#vcounter');
  const vfollow = $('#vfollow');
  const histoPanel = $('#histo-panel');
  const histoCanvas = $('#histo');
  const heatLegend = $('#heat-legend');
  const heatScale = $('#heat-scale');
  const btnLum = $('#hlum');
  const btnRgb = $('#hrgb');
  const btnHeat = $('#hheat');
  const btnClip = $('#hclip');

  const state = {
    items: new Map(),
    cards: new Map(),
    sort: 'name',
    follow: false,
    filterRating: 0,     // show items with rating >= this (0 = all)
    filterColor: -1,     // -1 = any, 0 = none, 1..5 = colour label
    latestId: null,
    viewerId: null,
    seen: new Set(),
    fresh: new Set(),
    rev: '',
    srev: 0,
    histMode: 'none',   // 'none' | 'lum' | 'rgb'
    heat: false,
    highlight: false,
  };

  // ---------------------------------------------------------------- utilities
  const imgUrl = (it, size) =>
    `/img/${it.id}?s=${size}&v=${Math.round(it.mtime)}` +
    `&r=${encodeURIComponent(state.rev || '')}`;

  function sorted() {
    const arr = [...state.items.values()].filter(visible);
    if (state.sort === 'name') {
      arr.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    } else {
      arr.sort((a, b) => b.mtime - a.mtime);
    }
    return arr;
  }

  function visible(it) {
    if (Number(it.rating || 0) < state.filterRating) return false;
    if (state.filterColor >= 0 && Number(it.color || 0) !== state.filterColor) return false;
    return true;
  }

  function latestItem() {
    if (state.latestId && state.items.has(state.latestId)) {
      return state.items.get(state.latestId);
    }
    let best = null;
    let bestKey = -Infinity;
    for (const it of state.items.values()) {
      const key = Math.max(it.seen || 0, it.mtime);
      if (!best || key > bestKey) { best = it; bestKey = key; }
    }
    return best;
  }

  function syncFollowUi() {
    $('#follow').classList.toggle('on', state.follow);
    vfollow.classList.toggle('on', state.follow);
  }

  function setFollow(on) {
    state.follow = !!on;
    syncFollowUi();
  }

  // ------------------------------------------------------------------- events
  let banner = null;

  function showBanner(text) {
    if (!banner) {
      banner = document.createElement('div');
      banner.id = 'offline';
      document.body.appendChild(banner);
    }
    banner.textContent = text;
    banner.style.display = 'block';
  }

  function hideBanner() {
    if (banner) banner.style.display = 'none';
  }

  function connect() {
    const es = new EventSource('/events');
    es.onopen = () => { connEl.className = 'dot on'; hideBanner(); };
    es.onerror = () => {
      connEl.className = 'dot off';
      showBanner('连接断开，正在重连…（服务重启后会自动恢复）');
    };
    es.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      hideBanner();
      handle(msg);
    };
  }

  function handle(msg) {
    switch (msg.type) {
      case 'snapshot':
        state.items.clear();
        state.rev = msg.rev || '';
        state.srev = msg.srev || 0;
        state.latestId = msg.latest || null;
        msg.items.forEach((it) => state.items.set(it.id, it));
        state.seen = new Set(msg.items.map((it) => it.id));
        folderEl.textContent = msg.folder || '';
        rebuild();
        break;
      case 'added':
        state.items.set(msg.item.id, msg.item);
        if (!state.seen.has(msg.item.id)) { state.fresh.add(msg.item.id); state.seen.add(msg.item.id); }
        upsert(msg.item, true);
        break;
      case 'updated':
        if (state.items.has(msg.item.id)) {
          state.items.set(msg.item.id, msg.item);
          upsert(msg.item, false);
          if (state.viewerId === msg.item.id) renderHud(msg.item);
        }
        break;
      case 'removed':
        state.items.delete(msg.id);
        removeCard(msg.id);
        if (state.viewerId === msg.id) {
          if (state.follow) {
            // Keep the viewer open while following; jump to the newest
            // remaining photo instead of dropping back to the grid.
            const next = latestItem();
            if (next) openViewer(next.id);
          } else {
            closeViewer();
          }
        }
        break;
      case 'latest':
        state.latestId = msg.id;
        if (state.follow && state.items.has(msg.id)) openViewer(msg.id);
        break;
      case 'resync':
        // The server's event backlog no longer covers us: refetch everything.
        state.srev = msg.srev || state.srev;
        resyncFromServer();
        break;
      case 'preview_ready':
        // A server-side thumbnail finished; nothing to redraw unless the grid
        // image previously errored.
        break;
    }
    if (typeof msg.srev === 'number' && msg.srev > state.srev) state.srev = msg.srev;
    updateCount();
  }

  async function resyncFromServer() {
    try {
      const r = await fetch('/api/state', { cache: 'no-store' });
      if (r.ok) handle(await r.json());
    } catch { /* stay offline; EventSource keeps retrying */ }
  }

  // --------------------------------------------------------------------- grid
  function rebuild() {
    grid.innerHTML = '';
    state.cards.clear();
    sorted().forEach((it) => {
      const card = makeCard(it);
      state.cards.set(it.id, card);
      grid.appendChild(card);
    });
    updateCount();
  }

  function makeCard(it) {
    const card = document.createElement('div');
    card.className = 'card';
    card.dataset.id = it.id;
    const img = document.createElement('img');
    img.loading = 'lazy';
    img.decoding = 'async';
    img.alt = it.name;
    img.draggable = false;
    const markLoaded = () => img.classList.add('loaded');
    img.addEventListener('load', markLoaded);
    img.addEventListener('error', () => { img.style.opacity = .15; });
    img.src = imgUrl(it, 'thumb');
    // A cached/fast image can finish before the listener is attached.
    if (img.complete && img.naturalWidth) markLoaded();

    const meta = document.createElement('div');
    meta.className = 'meta';
    const nm = document.createElement('span');
    nm.className = 'nm';
    nm.textContent = it.name;
    meta.append(nm);
    card.append(img, meta);
    paintBadges(card, it);
    if (state.fresh.has(it.id)) paintNew(card);
    card.addEventListener('click', () => openViewer(it.id));
    return card;
  }

  const COLOR_NAMES = ['', 'red', 'yellow', 'green', 'blue', 'purple'];

  function paintBadges(card, it) {
    let b = card.querySelector('.badges');
    if (!b) {
      b = document.createElement('span');
      b.className = 'badges';
      card.appendChild(b);
    }
    const stars = Number(it.rating || 0);
    const color = Number(it.color || 0);
    b.textContent = '';
    if (stars > 0) {
      const s = document.createElement('span');
      s.className = 'stars-mini';
      s.textContent = '★'.repeat(Math.min(5, stars));
      b.appendChild(s);
    }
    if (color > 0 && COLOR_NAMES[color]) {
      const d = document.createElement('span');
      d.className = 'color-dot tag-' + COLOR_NAMES[color];
      b.appendChild(d);
    }
    b.classList.toggle('hidden', stars === 0 && color === 0);
  }

  function paintNew(card) {
    if (card.querySelector('.badge-new')) return;
    const b = document.createElement('span');
    b.className = 'badge-new';
    b.textContent = 'NEW';
    card.appendChild(b);
  }

  function upsert(it, isNew) {
    let card = state.cards.get(it.id);
    if (!visible(it)) {
      if (card) {
        card.remove();
        state.cards.delete(it.id);
      }
      return;
    }
    if (!card) {
      const c = makeCard(it);
      state.cards.set(it.id, c);
      grid.appendChild(c);
      placeCard(it.id);
      card = c;
    } else {
      const img = card.querySelector('img');
      const want = imgUrl(it, 'thumb');
      if (img && img.getAttribute('src') !== want) img.src = want;
      paintBadges(card, it);
    }
  }

  function placeCard(id) {
    const card = state.cards.get(id);
    if (!card) return;
    const list = sorted().filter((x) => state.cards.has(x.id));
    const idx = list.findIndex((x) => x.id === id);
    const ref = grid.children[idx];
    if (ref && ref !== card) grid.insertBefore(card, ref);
    else if (!ref) grid.appendChild(card);
  }

  function removeCard(id) {
    const c = state.cards.get(id);
    if (c) c.remove();
    state.cards.delete(id);
  }

  function updateCount() {
    const shown = sorted().length;
    countEl.textContent = shown === state.items.size
      ? `${state.items.size} 张`
      : `${shown} / ${state.items.size} 张`;
    emptyEl.classList.toggle('hidden', state.items.size > 0);
    document.title = `CL Review · ${state.items.size}`;
  }

  // ------------------------------------------------------------------ history
  // Analysed from the currently displayed preview (the same pixels on screen).
  let histCache = null;      // { lum, r, g, b }
  let histFor = null;        // viewerId (or url) the cache belongs to
  let heatLut = null;

  function refreshHistogram() {
    histCache = computeHistogram();
    histFor = state.viewerId;
    drawHistogram();
  }

  function invalidateAnalysis() {
    histCache = null;
    histFor = null;
  }

  function computeHistogram() {
    if (!photo.naturalWidth || !photo.naturalHeight) return null;
    const maxSide = 400;
    const k = Math.min(1, maxSide / Math.max(photo.naturalWidth, photo.naturalHeight));
    const w = Math.max(1, Math.round(photo.naturalWidth * k));
    const h = Math.max(1, Math.round(photo.naturalHeight * k));
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(photo, 0, 0, w, h);
    let d;
    try { d = ctx.getImageData(0, 0, w, h).data; } catch { return null; }
    const lum = new Uint32Array(256), r = new Uint32Array(256),
          g = new Uint32Array(256), b = new Uint32Array(256);
    for (let i = 0; i < d.length; i += 4) {
      const rr = d[i], gg = d[i + 1], bb = d[i + 2];
      r[rr]++; g[gg]++; b[bb]++;
      const l = Math.min(255, (rr * 0.299 + gg * 0.587 + bb * 0.114) | 0);
      lum[l]++;
    }
    return { lum, r, g, b };
  }

  function smoothBins(bins) {
    const out = new Float32Array(256);
    for (let i = 0; i < 256; i++) {
      const a = bins[Math.max(0, i - 1)], b = bins[i], c = bins[Math.min(255, i + 1)];
      out[i] = (a + 2 * b + c) / 4;
    }
    return out;
  }

  function histCap(bins) {
    let cap = 0;
    for (let i = 4; i <= 251; i++) if (bins[i] > cap) cap = bins[i];
    if (cap <= 0) {
      for (let i = 0; i < 256; i++) if (bins[i] > cap) cap = bins[i];
    }
    return cap || 1;
  }

  function areaPath(ctx, bins, cap, W, H, fill, line) {
    const pad = 8;
    const usable = H - pad * 2;
    ctx.beginPath();
    ctx.moveTo(0, H - pad);
    for (let i = 0; i < 256; i++) {
      const x = (i / 255) * W;
      const y = H - pad - Math.min(1, bins[i] / cap) * usable;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(W, H - pad);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = line;
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  function drawHistogram() {
    const W = histoCanvas.width, H = histoCanvas.height;
    const ctx = histoCanvas.getContext('2d');
    if (state.histMode === 'none' || !histCache) {
      ctx.clearRect(0, 0, W, H);
      histoPanel.classList.add('hidden');
      return;
    }
    histoPanel.classList.remove('hidden');
    ctx.clearRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'source-over';
    // quarter grid lines
    ctx.strokeStyle = 'rgba(255,255,255,.12)';
    ctx.lineWidth = 1;
    for (let i = 1; i < 4; i++) {
      const x = Math.round((W * i) / 4) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, 8); ctx.lineTo(x, H - 8); ctx.stroke();
    }
    if (state.histMode === 'lum') {
      const bins = smoothBins(histCache.lum);
      const cap = histCap(bins);
      areaPath(ctx, bins, cap, W, H, 'rgba(232,236,242,.22)', 'rgba(232,236,242,.95)');
    } else {
      const sr = smoothBins(histCache.r);
      const sg = smoothBins(histCache.g);
      const sb = smoothBins(histCache.b);
      const cap = Math.max(histCap(sr), histCap(sg), histCap(sb));
      ctx.globalCompositeOperation = 'lighter';
      areaPath(ctx, sr, cap, W, H, 'rgba(255,80,80,.22)', 'rgba(255,96,96,.95)');
      areaPath(ctx, sg, cap, W, H, 'rgba(70,255,120,.18)', 'rgba(86,255,140,.95)');
      areaPath(ctx, sb, cap, W, H, 'rgba(80,140,255,.24)', 'rgba(100,160,255,.95)');
      ctx.globalCompositeOperation = 'source-over';
    }
  }

  function getHeatLut() {
    if (heatLut) return heatLut;
    const stops = [
      [0.00, 0, 0, 8],
      [0.12, 12, 16, 84],
      [0.28, 0, 72, 176],
      [0.45, 0, 172, 204],
      [0.58, 64, 224, 120],
      [0.70, 244, 236, 0],
      [0.82, 255, 132, 0],
      [0.92, 252, 32, 0],
      [1.00, 255, 255, 255],
    ];
    const lut = new Uint8Array(256 * 3);
    for (let i = 0; i < 256; i++) {
      const t = i / 255;
      let a = stops[0], b = stops[stops.length - 1];
      for (let k = 0; k < stops.length - 1; k++) {
        if (t >= stops[k][0] && t <= stops[k + 1][0]) { a = stops[k]; b = stops[k + 1]; break; }
      }
      const span = (b[0] - a[0]) || 1;
      const f = Math.min(1, Math.max(0, (t - a[0]) / span));
      lut[i * 3] = Math.round(a[1] + (b[1] - a[1]) * f);
      lut[i * 3 + 1] = Math.round(a[2] + (b[2] - a[2]) * f);
      lut[i * 3 + 2] = Math.round(a[3] + (b[3] - a[3]) * f);
    }
    heatLut = lut;
    return lut;
  }

  function drawHeatScale() {
    if (!heatScale) return;
    const w = heatScale.width, h = heatScale.height;
    const ctx = heatScale.getContext('2d');
    const img = ctx.createImageData(w, h);
    const lut = getHeatLut();
    for (let x = 0; x < w; x++) {
      const l = Math.round(x * 255 / (w - 1));
      const r = lut[l * 3], g = lut[l * 3 + 1], b = lut[l * 3 + 2];
      for (let y = 0; y < h; y++) {
        const i = (y * w + x) * 4;
        img.data[i] = r; img.data[i + 1] = g; img.data[i + 2] = b; img.data[i + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
  }

  function heatBox() {
    const sw = stage.clientWidth, sh = stage.clientHeight;
    const nw = photo.naturalWidth, nh = photo.naturalHeight;
    if (!sw || !sh || !nw || !nh) return null;
    const k = Math.min(sw / nw, sh / nh, 1);
    const dw = Math.max(1, Math.round(nw * k));
    const dh = Math.max(1, Math.round(nh * k));
    return {
      sw, sh, dw, dh,
      left: Math.round((sw - dw) / 2),
      top: Math.round((sh - dh) / 2),
    };
  }

  function renderHeatmap() {
    if (!state.heat || !photo.naturalWidth) {
      heat.classList.add('hidden');
      return;
    }
    const box = heatBox();
    if (!box) return;
    const { dw, dh, left, top } = box;
    const bscale = Math.min(1, 1000 / Math.max(dw, dh));
    const cw = Math.max(1, Math.round(dw * bscale));
    const ch = Math.max(1, Math.round(dh * bscale));

    heat.style.left = left + 'px';
    heat.style.top = top + 'px';
    heat.style.width = dw + 'px';
    heat.style.height = dh + 'px';
    heat.width = cw;
    heat.height = ch;

    const ctx = heat.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(photo, 0, 0, cw, ch);
    let img;
    try { img = ctx.getImageData(0, 0, cw, ch); } catch { return; }
    const d = img.data;
    const lut = getHeatLut();
    for (let i = 0; i < d.length; i += 4) {
      const l = Math.min(255, (d[i] * 0.299 + d[i + 1] * 0.587 + d[i + 2] * 0.114) | 0);
      const j = l * 3;
      d[i] = lut[j];
      d[i + 1] = lut[j + 1];
      d[i + 2] = lut[j + 2];
      d[i + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    heat.classList.remove('hidden');
    heat.style.transform = photo.style.transform;
  }

  // Highlight warning: areas whose luminance exceeds 250 flash red on top of
  // the photo (a separate overlay so it can stack with the heatmap).
  const CLIP_THRESHOLD = 250;

  function renderHighlight() {
    if (!state.highlight || !photo.naturalWidth) {
      clip.classList.add('hidden');
      return;
    }
    const box = heatBox();
    if (!box) return;
    const { dw, dh, left, top } = box;
    const bscale = Math.min(1, 1200 / Math.max(dw, dh));
    const cw = Math.max(1, Math.round(dw * bscale));
    const ch = Math.max(1, Math.round(dh * bscale));

    clip.style.left = left + 'px';
    clip.style.top = top + 'px';
    clip.style.width = dw + 'px';
    clip.style.height = dh + 'px';
    clip.width = cw;
    clip.height = ch;

    const ctx = clip.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(photo, 0, 0, cw, ch);
    let img;
    try { img = ctx.getImageData(0, 0, cw, ch); } catch { return; }
    const d = img.data;
    let clipped = 0;
    for (let i = 0; i < d.length; i += 4) {
      const l = (d[i] * 0.299 + d[i + 1] * 0.587 + d[i + 2] * 0.114);
      if (l > CLIP_THRESHOLD) {
        d[i] = 255; d[i + 1] = 0; d[i + 2] = 0; d[i + 3] = 235;
        clipped++;
      } else {
        d[i + 3] = 0;
      }
    }
    ctx.putImageData(img, 0, 0);
    clip.classList.toggle('empty', clipped === 0);
    clip.classList.remove('hidden');
    clip.style.transform = photo.style.transform;
  }

  function ensureAnalysis(force) {
    if (!photo.naturalWidth) return;
    if (state.histMode !== 'none') {
      if (force || histFor !== state.viewerId || !histCache) refreshHistogram();
      else drawHistogram();
    } else {
      drawHistogram();
    }
    if (state.heat) renderHeatmap();
    else heat.classList.add('hidden');
    if (state.highlight) renderHighlight();
    else clip.classList.add('hidden');
  }

  function syncAnalysisUi() {
    btnLum.classList.toggle('on', state.histMode === 'lum');
    btnRgb.classList.toggle('on', state.histMode === 'rgb');
    btnHeat.classList.toggle('on', state.heat);
    btnClip.classList.toggle('on', state.highlight);
    histoPanel.classList.toggle('hidden', state.histMode === 'none');
    heatLegend.classList.toggle('hidden', !state.heat);
    if (state.heat) drawHeatScale();
  }

  function toggleHist(mode) {
    if (!state.viewerId) return;
    state.histMode = state.histMode === mode ? 'none' : mode;
    syncAnalysisUi();
    if (state.histMode !== 'none') {
      if (histFor !== state.viewerId || !histCache) refreshHistogram();
      else drawHistogram();
    } else {
      drawHistogram();
    }
  }

  function toggleHeat() {
    if (!state.viewerId) return;
    state.heat = !state.heat;
    syncAnalysisUi();
    if (state.heat) renderHeatmap();
    else heat.classList.add('hidden');
  }

  function toggleHighlight() {
    if (!state.viewerId) return;
    state.highlight = !state.highlight;
    syncAnalysisUi();
    if (state.highlight) renderHighlight();
    else clip.classList.add('hidden');
  }

  // ------------------------------------------------------------------- viewer
  const SLIDE_MS = 190;
  let stepping = false;
  let viewToken = 0;
  let dragDx = 0;            // finger-follow offset while swiping at 1x
  let snapTimer = 0;
  const preloads = new Map();

  function preloadImage(url) {
    const cached = preloads.get(url);
    if (cached) return cached.promise;
    const img = new Image();
    img.decoding = 'async';
    const promise = new Promise((resolve) => {
      img.onload = () => {
        if (img.decode) img.decode().then(() => resolve(img)).catch(() => resolve(img));
        else resolve(img);
      };
      img.onerror = () => resolve(img);
      img.src = url;
    });
    preloads.set(url, { img, promise });
    if (preloads.size > 6) {
      preloads.delete(preloads.keys().next().value);
    }
    return promise;
  }

  function preloadNeighbors() {
    const list = sorted();
    const idx = list.findIndex((x) => x.id === state.viewerId);
    if (idx < 0 || list.length < 2) return;
    [1, -1].forEach((d) => {
      const it = list[(idx + d + list.length) % list.length];
      if (it) preloadImage(imgUrl(it, 'full'));
    });
  }

  function openViewer(id) {
    const it = state.items.get(id);
    if (!it) return;
    viewToken++;
    stepping = false;
    dragDx = 0;
    clearTimeout(snapTimer);
    state.viewerId = id;
    state.fresh.delete(id);
    const card = state.cards.get(id);
    if (card) card.querySelector('.badge-new')?.remove();
    const latest = latestItem();
    if (state.follow && latest && latest.id !== id) setFollow(false);
    viewer.classList.remove('hidden');
    document.body.classList.add('viewing');
    setTransitions(0);
    resetZoom();
    renderHud(it);
    loadPhoto(it);
    preloadNeighbors();
  }

  function closeViewer() {
    viewToken++;
    stepping = false;
    dragDx = 0;
    clearTimeout(snapTimer);
    state.viewerId = null;
    viewer.classList.add('hidden');
    document.body.classList.remove('viewing');
    photo.removeAttribute('src');
    heat.classList.add('hidden');
    clip.classList.add('hidden');
    histoPanel.classList.add('hidden');
    heatLegend.classList.add('hidden');
    $('#exif-panel').classList.add('hidden');
  }

  function renderHud(it) {
    vname.textContent = it.name;
    const list = sorted();
    const idx = list.findIndex((x) => x.id === it.id);
    vcounter.textContent = idx >= 0 ? `${idx + 1} / ${list.length}` : `${list.length} 张`;
    syncFollowUi();
    syncAnalysisUi();
    syncSelectionUi(it);
    if (!$('#exif-panel').classList.contains('hidden')) renderExif(it);
  }

  function fmtShutter(v) {
    const s = Number(v);
    if (!s || !isFinite(s) || s <= 0) return '';
    return s >= 1 ? `${s} s` : `1/${Math.round(1 / s)} s`;
  }

  function exifRows(it) {
    const rows = [];
    const push = (k, v) => {
      if (v === undefined || v === null || v === '') return;
      rows.push([k, String(v)]);
    };
    push('文件', it.name);
    push('相机', [it.make, it.model].filter(Boolean).join(' '));
    push('镜头', it.lens);
    push('ISO', it.iso);
    push('快门', fmtShutter(it.shutter_s));
    push('光圈', it.aperture ? `f/${it.aperture}` : '');
    push('焦距', it.focal_mm ? `${it.focal_mm} mm` : '');
    push('拍摄时间', it.taken_at);
    push('方向', it.orientation);
    push('星级', Number(it.rating || 0));
    push('颜色', ['无', '红', '黄', '绿', '蓝', '紫'][Number(it.color || 0)] || '无');
    push('XMP', ({ pending: '写入中', written: '已写入', error: '写入失败',
                   local: '仅本地' })[it.xmp_status || 'local'] || '仅本地');
    return rows;
  }

  function renderExif(it) {
    const list = $('#exif-list');
    if (!list) return;
    list.textContent = '';
    exifRows(it).forEach(([k, v]) => {
      const dt = document.createElement('dt');
      dt.textContent = k;
      const dd = document.createElement('dd');
      dd.textContent = v;
      list.append(dt, dd);
    });
  }

  function syncSelectionUi(it) {
    document.querySelectorAll('[data-rating]').forEach((b) => b.classList.toggle('on', Number(b.dataset.rating) === Number(it.rating || 0)));
    document.querySelectorAll('[data-color]').forEach((b) => b.classList.toggle('on', Number(b.dataset.color) === Number(it.color || 0)));
    const status = $('#xmp-status');
    if (status) status.textContent = ({pending:'XMP写入中', written:'XMP已写入', error:'XMP写入失败', local:'仅本地保存'})[it.xmp_status || 'local'] || '仅本地保存';
  }

  function loadPhoto(it) {
    invalidateAnalysis();
    setTransitions(0);
    photo.src = imgUrl(it, 'full');
  }

  photo.addEventListener('load', () => {
    invalidateAnalysis();
    if (stepping) return;          // animation end will refresh once settled
    ensureAnalysis(true);
  });
  photo.addEventListener('error', () => {
    if (stepping) return;
    ensureAnalysis(true);
  });

  async function setMeta(id, patch) {
    const it = state.items.get(id);
    if (!it) return;
    if (patch.rotate_by !== undefined) {
      it.rotate = ((it.rotate || 0) + patch.rotate_by + 360) % 360;
      patch = { rotate: it.rotate };
    }
    Object.assign(it, patch);
    upsert(it, false);
    if (state.viewerId === id) {
      renderHud(it);
      if (patch.rotate !== undefined || patch.rotate_by !== undefined) loadPhoto(it);
    }
    try {
      await fetch('/api/meta', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...patch }),
      });
    } catch { /* offline: local state still updated */ }
  }

  function snapBack() {
    dragDx = 0;
    setTransitions(160, 'cubic-bezier(.22,.61,.36,1)');
    applyTransform(0);
    clearTimeout(snapTimer);
    snapTimer = setTimeout(() => {
      setTransitions(0);
      applyTransform(0);
    }, 190);
  }

  function step(delta) {
    if (!state.viewerId) return false;
    if (stepping) { snapBack(); return false; }
    const list = sorted();
    if (!list.length) return false;
    let idx = list.findIndex((x) => x.id === state.viewerId);
    if (idx < 0) idx = 0;
    const next = list[(idx + delta + list.length) % list.length];
    if (!next || next.id === state.viewerId) return false;

    const url = imgUrl(next, 'full');
    const token = ++viewToken;
    const startX = zoom.scale > 1 ? 0 : dragDx;
    stepping = true;
    clearTimeout(snapTimer);

    preloadImage(url).then(() => {
      if (token !== viewToken) return;
      const dir = delta > 0 ? 1 : -1;
      const w = Math.max(window.innerWidth || 0, 320);
      const outX = dir > 0 ? -w : w;
      const inX = dir > 0 ? w : -w;

      if (zoom.scale > 1) {
        zoom = { scale: 1, x: 0, y: 0 };
        setTransitions(0);
        applyTransform(0);
      } else {
        setTransitions(0);
        applyTransform(startX);
      }
      dragDx = 0;

      // 1) slide the current photo out
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          if (token !== viewToken) return;
          setTransitions(SLIDE_MS, 'cubic-bezier(.22,.61,.36,1)');
          const t = `translate(${outX}px, 0px) scale(1)`;
          photo.style.transform = t;
          heat.style.transform = t;
          clip.style.transform = t;
        });
      });

      setTimeout(() => {
        if (token !== viewToken) return;
        // 2) swap to the next photo while it is off-screen
        state.viewerId = next.id;
        state.fresh.delete(next.id);
        const card = state.cards.get(next.id);
        if (card) card.querySelector('.badge-new')?.remove();
        const latest = latestItem();
        if (state.follow && latest && latest.id !== next.id) setFollow(false);
        renderHud(next);
        invalidateAnalysis();

        setTransitions(0);
        zoom = { scale: 1, x: 0, y: 0 };
        const startTransform = `translate(${inX}px, 0px) scale(1)`;
        photo.style.transform = startTransform;
        heat.style.transform = startTransform;
        clip.style.transform = startTransform;
        heat.classList.add('hidden');
        clip.classList.add('hidden');
        photo.src = url;

        // 3) slide the new photo in
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            if (token !== viewToken) return;
            setTransitions(SLIDE_MS, 'cubic-bezier(.22,.61,.36,1)');
            applyTransform(0);
          });
        });

        setTimeout(() => {
          if (token !== viewToken) return;
          setTransitions(0);
          applyTransform(0);
          stepping = false;
          ensureAnalysis(true);
          preloadNeighbors();
        }, SLIDE_MS + 20);
      }, SLIDE_MS + 15);
    });
    return true;
  }

  // --------------------------------------------------------------------- zoom
  let zoom = { scale: 1, x: 0, y: 0 };

  function setTransitions(ms, easing) {
    const v = ms > 0 ? `transform ${ms}ms ${easing || 'ease'}` : 'none';
    photo.style.transition = v;
    heat.style.transition = v;
    clip.style.transition = v;
  }

  function applyTransform(extraX) {
    const t = `translate(${zoom.x + (extraX || 0)}px, ${zoom.y}px) scale(${zoom.scale})`;
    photo.style.transform = t;
    heat.style.transform = t;
    clip.style.transform = t;
  }

  function applyZoom() {
    applyTransform(zoom.scale > 1 ? 0 : dragDx);
  }
  function resetZoom() {
    zoom = { scale: 1, x: 0, y: 0 };
    dragDx = 0;
    applyTransform(0);
  }

  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    clearTimeout(snapTimer);
    setTransitions(0);
    zoom.scale = Math.min(8, Math.max(1, zoom.scale * (e.deltaY < 0 ? 1.12 : 0.9)));
    if (zoom.scale === 1) { zoom.x = zoom.y = 0; dragDx = 0; }
    applyZoom();
  }, { passive: false });

  let gesture = null;
  stage.addEventListener('pointerdown', (e) => {
    stage.setPointerCapture(e.pointerId);
    if (!gesture) {
      gesture = { pts: new Map(), startDist: 0, startScale: 1, panX: 0, panY: 0, swipe: null };
    }
    gesture.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (gesture.pts.size === 1) {
      gesture.swipe = { id: e.pointerId, x0: e.clientX, y0: e.clientY };
      gesture.panX = zoom.x;
      gesture.panY = zoom.y;
    } else if (gesture.pts.size === 2) {
      gesture.swipe = null;
      dragDx = 0;
      setTransitions(0);
      const [a, b] = [...gesture.pts.values()];
      gesture.startDist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      gesture.startScale = zoom.scale;
    }
  });

  stage.addEventListener('pointermove', (e) => {
    if (!gesture || !gesture.pts.has(e.pointerId)) return;
    gesture.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (gesture.pts.size === 2) {
      const [a, b] = [...gesture.pts.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      zoom.scale = Math.min(8, Math.max(1, gesture.startScale * (d / gesture.startDist)));
      applyZoom();
      return;
    }
    const s = gesture.swipe;
    if (s && s.id === e.pointerId && zoom.scale > 1) {
      zoom.x = gesture.panX + (e.clientX - s.x0);
      zoom.y = gesture.panY + (e.clientY - s.y0);
      applyZoom();
    }
  });

  const endPointer = (e) => {
    if (!gesture) return;
    gesture.pts.delete(e.pointerId);
    if (gesture.pts.size === 0) gesture = null;
  };
  stage.addEventListener('pointerup', endPointer);
  stage.addEventListener('pointercancel', endPointer);

  // Swipe navigation uses touch events: mobile browsers cancel the pointer
  // stream as soon as they think the gesture might be a scroll.
  let touchSwipe = null;
  const swipeThreshold = () => Math.max(40, Math.min(120, window.innerWidth * 0.08));

  stage.addEventListener('touchstart', (e) => {
    if (e.touches.length === 1 && zoom.scale <= 1) {
      const t = e.touches[0];
      touchSwipe = { x: t.clientX, y: t.clientY, t: Date.now(), horizontal: null };
      clearTimeout(snapTimer);
      setTransitions(0);
    } else {
      touchSwipe = null;
      dragDx = 0;
    }
  }, { passive: true });

  stage.addEventListener('touchmove', (e) => {
    if (!touchSwipe || e.touches.length !== 1) return;
    const t = e.touches[0];
    const dx = t.clientX - touchSwipe.x;
    const dy = t.clientY - touchSwipe.y;
    if (touchSwipe.horizontal === null && (Math.abs(dx) > 5 || Math.abs(dy) > 5)) {
      touchSwipe.horizontal = Math.abs(dx) > Math.abs(dy);
    }
    if (touchSwipe.horizontal) {
      e.preventDefault();               // don't let the browser page-scroll
      dragDx = dx * 0.6;                // photo follows the finger
      applyTransform(dragDx);
    }
  }, { passive: false });

  stage.addEventListener('touchend', (e) => {
    if (!touchSwipe) return;
    const start = touchSwipe;
    touchSwipe = null;
    const t = e.changedTouches[0];
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    const elapsed = Date.now() - start.t;
    if (elapsed < 1200 && Math.abs(dx) > swipeThreshold() &&
        Math.abs(dx) > Math.abs(dy) * 1.2) {
      dragDx = dx * 0.6;
      if (!step(dx < 0 ? 1 : -1)) snapBack();
    } else {
      snapBack();
    }
  }, { passive: true });

  stage.addEventListener('touchcancel', () => {
    touchSwipe = null;
    snapBack();
  }, { passive: true });

  stage.addEventListener('dblclick', () => {
    setTransitions(0);
    if (zoom.scale > 1) resetZoom();
    else { zoom.scale = 2.5; zoom.x = 0; zoom.y = 0; dragDx = 0; applyZoom(); }
  });

  window.addEventListener('resize', () => {
    if (!state.viewerId) return;
    renderHeatmap();
    renderHighlight();
  });

  // ------------------------------------------------------------------ ui wire
  function rotateBy(deg) {
    if (!state.viewerId) return;
    setMeta(state.viewerId, { rotate_by: deg });
  }

  document.querySelectorAll('[data-rating]').forEach((b) => b.addEventListener('click', (e) => {
    e.stopPropagation(); if (state.viewerId) setMeta(state.viewerId, { rating: Number(b.dataset.rating) });
  }));
  document.querySelectorAll('[data-color]').forEach((b) => b.addEventListener('click', (e) => {
    e.stopPropagation(); if (state.viewerId) setMeta(state.viewerId, { color: Number(b.dataset.color) });
  }));
  $('#close').addEventListener('click', closeViewer);
  const exifPanel = $('#exif-panel');
  $('#exifBtn').addEventListener('click', (e) => {
    e.stopPropagation();
    const show = exifPanel.classList.contains('hidden');
    exifPanel.classList.toggle('hidden', !show);
    if (show && state.viewerId) renderExif(state.items.get(state.viewerId));
  });
  $('#exifClose').addEventListener('click', (e) => {
    e.stopPropagation();
    exifPanel.classList.add('hidden');
  });

  // V5 filters: rating threshold + colour label. Filtering only changes what
  // the grid/viewer lists; selection data is never modified here.
  const filtersEl = $('#filters');
  $('#filter').addEventListener('click', (e) => {
    e.stopPropagation();
    filtersEl.classList.toggle('hidden');
  });
  const rateChips = document.querySelectorAll('.f-rate');
  const colorChips = document.querySelectorAll('.f-color');
  const syncFilterChips = () => {
    rateChips.forEach((b) => b.classList.toggle('on', Number(b.dataset.min) === state.filterRating));
    colorChips.forEach((b) => b.classList.toggle('on', Number(b.dataset.color) === state.filterColor));
  };
  rateChips.forEach((b) => b.addEventListener('click', () => {
    state.filterRating = Number(b.dataset.min);
    syncFilterChips();
    rebuild();
  }));
  colorChips.forEach((b) => b.addEventListener('click', () => {
    state.filterColor = Number(b.dataset.color);
    syncFilterChips();
    rebuild();
  }));
  syncFilterChips();

  $('#reload').addEventListener('click', () => {
    if (window.C1Host && typeof window.C1Host.reloadUi === 'function') {
      window.C1Host.reloadUi();
    } else {
      location.reload();
    }
  });
  viewer.addEventListener('click', (e) => { if (e.target === viewer) closeViewer(); });

  btnLum.addEventListener('click', (e) => { e.stopPropagation(); toggleHist('lum'); });
  btnRgb.addEventListener('click', (e) => { e.stopPropagation(); toggleHist('rgb'); });
  btnHeat.addEventListener('click', (e) => { e.stopPropagation(); toggleHeat(); });
  btnClip.addEventListener('click', (e) => { e.stopPropagation(); toggleHighlight(); });
  const serverBtn = $('#server');
  if (serverBtn && window.C1Host && typeof window.C1Host.openSetup === 'function') {
    serverBtn.classList.remove('hidden');
    serverBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      window.C1Host.openSetup();
    });
  }
  // Raw original download is deliberately only in the high-spec APK.
  const rawDlBtn = $('#rawdl');
  if (rawDlBtn && window.C1Host && typeof window.C1Host.isPro === 'function'
      && window.C1Host.isPro() && typeof window.C1Host.downloadRaw === 'function') {
    rawDlBtn.classList.remove('hidden');
    rawDlBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!state.viewerId) return;
      const it = state.items.get(state.viewerId);
      if (it) window.C1Host.downloadRaw(it.id, it.name);
    });
  }

  $('#sort').addEventListener('click', () => {
    state.sort = state.sort === 'name' ? 'date' : 'name';
    $('#sort').textContent = state.sort === 'name' ? '名称 ↑' : '时间 ↓';
    rebuild();
  });

  function toggleFollow() {
    if (state.follow) { setFollow(false); return; }
    setFollow(true);
    const latest = latestItem();
    if (latest) openViewer(latest.id);
  }
  $('#follow').addEventListener('click', toggleFollow);
  vfollow.addEventListener('click', (e) => { e.stopPropagation(); toggleFollow(); });

  // View-only UI: suppress long-press/right-click image menus, image dragging
  // and page-save shortcuts. (Network-level copy protection is not possible.)
  const blockImageAction = (e) => { e.preventDefault(); };
  document.addEventListener('contextmenu', blockImageAction);
  document.addEventListener('dragstart', blockImageAction);
  document.addEventListener('selectstart', (e) => {
    if (e.target && e.target.closest && e.target.closest('#grid, #viewer, #stage')) {
      e.preventDefault();
    }
  });

  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S')) {
      e.preventDefault();
      return;
    }
    if (e.key === 'Escape') return closeViewer();
    if (e.key === 'f' || e.key === 'F') return toggleFollow();
    if (e.key === 'h' || e.key === 'H') return toggleHist('lum');
    if (e.key === 'r' || e.key === 'R') return toggleHist('rgb');
    if (e.key === 't' || e.key === 'T') return toggleHeat();
    if (e.key === 'c' || e.key === 'C') return toggleHighlight();
  });

  // -------------------------------------------------------------------- start
  fetch('/api/state')
    .then((r) => r.json())
    .then((s) => handle({ ...s, type: 'snapshot' }))
    .catch(() => {})
    .finally(connect);

  if ('serviceWorker' in navigator && !window.C1_NO_SW) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
})();
