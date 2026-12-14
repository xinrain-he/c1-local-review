(() => {
  const $ = (s) => document.querySelector(s);
  const grid = $('#grid');
  const emptyEl = $('#empty');
  const connEl = $('#conn');
  const folderEl = $('#folder');
  const countEl = $('#count');
  const viewer = $('#viewer');
  const photo = $('#photo');
  const vname = $('#vname');
  const vcounter = $('#vcounter');
  const vfollow = $('#vfollow');

  const state = {
    items: new Map(),
    cards: new Map(),
    sort: 'name',
    follow: false,
    latestId: null,
    viewerId: null,
    seen: new Set(),
    fresh: new Set(),
    rev: '',
  };

  // ---------------------------------------------------------------- utilities
  const imgUrl = (it, size) =>
    `/img/${it.id}?s=${size}&v=${Math.round(it.mtime)}&rot=${it.rotate || 0}` +
    `&r=${encodeURIComponent(state.rev || '')}`;

  function sorted() {
    const arr = [...state.items.values()];
    if (state.sort === 'name') {
      arr.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    } else {
      arr.sort((a, b) => b.mtime - a.mtime);
    }
    return arr;
  }

  function latestItem() {
    if (state.latestId && state.items.has(state.latestId)) {
      return state.items.get(state.latestId);
    }
    let best = null;
    for (const it of state.items.values()) {
      if (!best || it.mtime > best.mtime) best = it;
    }
    return best;
  }

  function syncFollowUi() {
    $('#follow').classList.toggle('on', state.follow);
    vfollow.classList.toggle('on', state.follow);
    vfollow.textContent = state.follow ? '跟随中' : '跟随';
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
        if (state.viewerId === msg.id) closeViewer();
        break;
      case 'latest':
        state.latestId = msg.id;
        if (state.follow && state.items.has(msg.id)) openViewer(msg.id);
        break;
    }
    updateCount();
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
    const markLoaded = () => img.classList.add('loaded');
    img.addEventListener('load', markLoaded);
    img.addEventListener('error', () => { img.style.opacity = .15; });
    img.src = imgUrl(it, 'grid');
    // A cached/fast image can finish before the listener is attached.
    if (img.complete && img.naturalWidth) markLoaded();

    const meta = document.createElement('div');
    meta.className = 'meta';
    const nm = document.createElement('span');
    nm.className = 'nm';
    nm.textContent = it.name;
    meta.append(nm);
    card.append(img, meta);
    if (state.fresh.has(it.id)) paintNew(card);
    card.addEventListener('click', () => openViewer(it.id));
    return card;
  }

  function paintNew(card) {
    if (card.querySelector('.badge-new')) return;
    const b = document.createElement('span');
    b.className = 'badge-new';
    b.textContent = 'NEW';
    card.appendChild(b);
  }

  function upsert(it, isNew) {
    const card = state.cards.get(it.id);
    if (!card) {
      const c = makeCard(it);
      state.cards.set(it.id, c);
      grid.appendChild(c);
      placeCard(it.id);
    } else {
      const img = card.querySelector('img');
      const want = imgUrl(it, 'grid');
      if (img && img.getAttribute('src') !== want) img.src = want;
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
    countEl.textContent = `${state.items.size} 张`;
    emptyEl.classList.toggle('hidden', state.items.size > 0);
    document.title = `C1 Local Review · ${state.items.size}`;
  }

  // ------------------------------------------------------------------- viewer
  function openViewer(id) {
    const it = state.items.get(id);
    if (!it) return;
    state.viewerId = id;
    state.fresh.delete(id);
    const card = state.cards.get(id);
    if (card) card.querySelector('.badge-new')?.remove();
    const latest = latestItem();
    if (state.follow && latest && latest.id !== id) setFollow(false);
    viewer.classList.remove('hidden');
    renderHud(it);
    loadPhoto(it);
    resetZoom();
  }

  function closeViewer() {
    state.viewerId = null;
    viewer.classList.add('hidden');
    photo.removeAttribute('src');
  }

  function renderHud(it) {
    vname.textContent = it.name;
    const list = sorted();
    const idx = list.findIndex((x) => x.id === it.id);
    vcounter.textContent = idx >= 0 ? `${idx + 1} / ${list.length}` : `${list.length} 张`;
    syncFollowUi();
  }

  function loadPhoto(it) {
    photo.src = imgUrl(it, 'full');
  }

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
      loadPhoto(it);
    }
    try {
      await fetch('/api/meta', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...patch }),
      });
    } catch { /* offline: local state still updated */ }
  }

  function step(delta) {
    const list = sorted();
    if (!list.length) return;
    let idx = list.findIndex((x) => x.id === state.viewerId);
    if (idx < 0) idx = 0;
    idx = (idx + delta + list.length) % list.length;
    openViewer(list[idx].id);
  }

  // --------------------------------------------------------------------- zoom
  let zoom = { scale: 1, x: 0, y: 0 };
  function applyZoom() {
    photo.style.transform = `translate(${zoom.x}px, ${zoom.y}px) scale(${zoom.scale})`;
  }
  function resetZoom() { zoom = { scale: 1, x: 0, y: 0 }; applyZoom(); }

  const stage = $('#stage');
  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    zoom.scale = Math.min(8, Math.max(1, zoom.scale * (e.deltaY < 0 ? 1.12 : 0.9)));
    if (zoom.scale === 1) { zoom.x = zoom.y = 0; }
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
      touchSwipe = { x: t.clientX, y: t.clientY, t: Date.now() };
    } else {
      touchSwipe = null;
    }
  }, { passive: true });

  stage.addEventListener('touchmove', (e) => {
    if (touchSwipe && e.touches.length === 1) e.preventDefault();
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
      step(dx < 0 ? 1 : -1);
    }
  }, { passive: true });

  stage.addEventListener('touchcancel', () => { touchSwipe = null; }, { passive: true });
  stage.addEventListener('dblclick', () => {
    if (zoom.scale > 1) resetZoom();
    else { zoom.scale = 2.5; applyZoom(); }
  });

  // ------------------------------------------------------------------ ui wire
  function rotateBy(deg) {
    if (!state.viewerId) return;
    setMeta(state.viewerId, { rotate_by: deg });
  }

  $('#prev').addEventListener('click', (e) => { e.stopPropagation(); step(-1); });
  $('#next').addEventListener('click', (e) => { e.stopPropagation(); step(1); });
  $('#close').addEventListener('click', closeViewer);
  $('#reload').addEventListener('click', () => location.reload());
  $('#rotl').addEventListener('click', () => rotateBy(-90));
  $('#rotr').addEventListener('click', () => rotateBy(90));
  viewer.addEventListener('click', (e) => { if (e.target === viewer) closeViewer(); });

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

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') return closeViewer();
    if (e.key === 'ArrowLeft') return step(-1);
    if (e.key === 'ArrowRight') return step(1);
    if (e.key === 'f' || e.key === 'F') return toggleFollow();
    if (e.key === '[') return rotateBy(90);
    if (e.key === ']') return rotateBy(-90);
  });

  // -------------------------------------------------------------------- start
  fetch('/api/state')
    .then((r) => r.json())
    .then((s) => handle({ ...s, type: 'snapshot' }))
    .catch(() => {})
    .finally(connect);

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
})();
