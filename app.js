(() => {
  'use strict';

  const PAGE_SIZE = 60;
  const TIMELINE_MONTH_BATCH = 6;

  const state = {
    data: null,
    gameMap: new Map(),
    genreMap: new Map(),
    colMap: new Map(),
    shotsByGame: new Map(),

    // Filters
    view: 'games',       // 'games' | 'shots' | 'timeline'
    genre: 'all',
    platform: 'all',
    collection: 'all',
    sort: 'count',       // 'count' | 'latest' | 'oldest' | 'name'
    query: '',
    activeGame: null,    // game slug when viewing single game detail
    detailCollection: 'all',

    // Pagination
    filteredShots: [],
    renderedShotsCount: 0,
    timelineGroups: [],
    renderedMonthsCount: 0,

    // Lightbox
    lbList: [],
    lbIndex: -1,
    lbZoomed: false,
    heroIdx: 0,
    heroTimer: null,
    toastTimer: null,
  };

  const els = {};
  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function showToast(msg) {
    clearTimeout(state.toastTimer);
    els.toast.textContent = msg;
    els.toast.classList.add('show');
    state.toastTimer = setTimeout(() => els.toast.classList.remove('show'), 2200);
  }

  function formatMonthLabel(ym) {
    const [y, m] = ym.split('-');
    return `${y} 年 ${Number(m)} 月`;
  }

  function debounce(fn, ms) {
    let t;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  }

  function cacheElements() {
    for (const id of [
      'hero-backdrop', 'hero-credit', 'stat-games', 'stat-shots', 'stat-genres', 'stat-span',
      'btn-explore-games', 'btn-explore-shots', 'btn-explore-timeline', 'btn-random-shot',
      'genre-rail', 'search-input', 'search-clear', 'platform-select', 'collection-select', 'sort-select',
      'loading-state', 'error-state', 'empty-state', 'empty-reset-btn',
      'result-bar', 'result-summary', 'reset-filters',
      'game-detail', 'games-view', 'shots-view', 'shots-grid', 'shots-load-more-wrap', 'btn-load-more',
      'timeline-view', 'footer-meta', 'sticky-nav',
      'lightbox', 'lb-counter', 'lb-title-inline', 'lb-zoom', 'lb-info-toggle', 'lb-fullscreen', 'lb-close',
      'lb-stage', 'lb-img-wrap', 'lb-img', 'lb-prev', 'lb-next', 'lb-sidebar',
      'lb-genre', 'lb-game-zh', 'lb-game-en', 'lb-meta-list', 'lb-tags',
      'lb-goto-game', 'lb-open-raw', 'lb-download', 'lb-copy-link', 'lb-filmstrip',
      'toast',
    ]) {
      els[id] = $(id);
    }
  }

  async function init() {
    cacheElements();
    bindEvents();

    try {
      const resp = await fetch('data/library.json');
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.data = await resp.json();
    } catch (err) {
      console.error('Failed to load library.json:', err);
      els['loading-state'].hidden = true;
      els['error-state'].hidden = false;
      return;
    }

    // Index lookups
    for (const g of state.data.genres) state.genreMap.set(g.id, g);
    for (const c of state.data.collections) state.colMap.set(c.id, c);
    for (const gm of state.data.games) {
      state.gameMap.set(gm.slug, gm);
      state.shotsByGame.set(gm.slug, []);
    }
    for (const s of state.data.shots) {
      const arr = state.shotsByGame.get(s.g);
      if (arr) arr.push(s);
    }

    // Hero & stats
    const st = state.data.stats;
    els['stat-games'].textContent = st.total_games.toLocaleString();
    els['stat-shots'].textContent = st.total_shots.toLocaleString();
    els['stat-genres'].textContent = st.total_genres.toLocaleString();
    const y1 = (st.earliest_date || '').slice(0, 4);
    const y2 = (st.latest_date || '').slice(0, 4);
    els['stat-span'].textContent = y1 && y2 ? (y1 === y2 ? y1 : `${y1}–${y2}`) : '—';
    els['footer-meta'].textContent = `共 ${st.total_games} 款游戏 · ${st.total_shots} 张截图 · 更新于 ${state.data.updated_at}`;

    initHeroSlideshow();
    populateSelectors();
    renderGenreRail();

    els['loading-state'].hidden = true;
    applyHashFromUrl();
    render();
  }

  function initHeroSlideshow() {
    const heroList = state.data.hero || [];
    if (!heroList.length) return;
    els['hero-backdrop'].innerHTML = heroList
      .map((item, i) => `<div class="hero-slide${i === 0 ? ' active' : ''}" style="background-image:url('${escapeHtml(item.f)}')"></div>`)
      .join('');
    const slides = [...els['hero-backdrop'].querySelectorAll('.hero-slide')];
    const setActive = (idx) => {
      slides.forEach((s, i) => s.classList.toggle('active', i === idx));
      els['hero-credit'].textContent = `当前背景：${heroList[idx].name}`;
    };
    setActive(0);
    if (slides.length > 1) {
      state.heroTimer = setInterval(() => {
        state.heroIdx = (state.heroIdx + 1) % slides.length;
        setActive(state.heroIdx);
      }, 6500);
    }
  }

  function populateSelectors() {
    for (const p of state.data.platforms) {
      const opt = document.createElement('option');
      opt.value = p;
      opt.textContent = p;
      els['platform-select'].appendChild(opt);
    }
    for (const c of state.data.collections) {
      const opt = document.createElement('option');
      opt.value = c.id;
      opt.textContent = c.name;
      els['collection-select'].appendChild(opt);
    }
  }

  function renderGenreRail() {
    const counts = new Map();
    const gameCounts = new Map();
    for (const g of state.data.games) {
      counts.set(g.genre, (counts.get(g.genre) || 0) + g.count);
      gameCounts.set(g.genre, (gameCounts.get(g.genre) || 0) + 1);
    }

    const pills = [
      { id: 'all', name: '全部', color: '#e8a849', count: state.data.stats.total_games },
      ...state.data.genres
        .filter((g) => gameCounts.get(g.id) > 0)
        .map((g) => ({ id: g.id, name: g.name, color: g.color, count: gameCounts.get(g.id) })),
    ];

    els['genre-rail'].innerHTML = pills.map((p) => `
      <button type="button" role="tab" aria-selected="${state.genre === p.id}"
        class="genre-pill${state.genre === p.id ? ' active' : ''}"
        style="--pill-color:${escapeHtml(p.color)}" data-genre="${escapeHtml(p.id)}">
        ${p.id === 'all' ? '' : '<span class="swatch"></span>'}
        <span>${escapeHtml(p.name)}</span>
        <span class="pill-count">${p.count}</span>
      </button>
    `).join('');
  }

  function getFilteredGames() {
    const q = state.query.trim().toLowerCase();
    const list = state.data.games.filter((g) => {
      if (state.genre !== 'all' && g.genre !== state.genre) return false;
      if (state.platform !== 'all' && !g.platforms.includes(state.platform)) return false;
      if (state.collection !== 'all' && !g.collections.includes(state.collection)) return false;
      if (q) {
        const hay = `${g.name_zh} ${g.name_en} ${g.platform} ${g.tags.join(' ')} ${state.genreMap.get(g.genre)?.name || ''} ${g.first_date} ${g.last_date}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      switch (state.sort) {
        case 'latest': return b.last_date.localeCompare(a.last_date) || b.count - a.count;
        case 'oldest': return a.first_date.localeCompare(b.first_date) || b.count - a.count;
        case 'name': return a.name_zh.localeCompare(b.name_zh, 'zh-CN');
        case 'count':
        default: return b.count - a.count || b.last_date.localeCompare(a.last_date);
      }
    });
    return list;
  }

  function getFilteredShots() {
    const q = state.query.trim().toLowerCase();
    const list = state.data.shots.filter((s) => {
      const g = state.gameMap.get(s.g);
      if (!g) return false;
      if (state.genre !== 'all' && g.genre !== state.genre) return false;
      if (state.platform !== 'all' && s.p !== state.platform) return false;
      if (state.collection !== 'all' && s.c !== state.collection) return false;
      if (q) {
        const hay = `${g.name_zh} ${g.name_en} ${s.p} ${s.d} ${g.tags.join(' ')} ${state.genreMap.get(g.genre)?.name || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (state.sort === 'oldest') {
      list.sort((a, b) => a.d.localeCompare(b.d));
    } else if (state.sort === 'name') {
      list.sort((a, b) => {
        const ga = state.gameMap.get(a.g)?.name_zh || '';
        const gb = state.gameMap.get(b.g)?.name_zh || '';
        return ga.localeCompare(gb, 'zh-CN') || b.d.localeCompare(a.d);
      });
    } else {
      list.sort((a, b) => b.d.localeCompare(a.d));
    }
    return list;
  }

  function hasActiveFilter() {
    return state.genre !== 'all' || state.platform !== 'all' || state.collection !== 'all' || state.query.trim() !== '';
  }

  function syncUrlHash(replace = true) {
    const params = new URLSearchParams();
    if (state.activeGame) {
      params.set('game', state.activeGame);
    } else {
      if (state.view !== 'games') params.set('view', state.view);
      if (state.genre !== 'all') params.set('genre', state.genre);
      if (state.platform !== 'all') params.set('platform', state.platform);
      if (state.collection !== 'all') params.set('col', state.collection);
      if (state.sort !== 'count') params.set('sort', state.sort);
      if (state.query.trim()) params.set('q', state.query.trim());
    }
    if (state.lbIndex >= 0 && state.lbList[state.lbIndex]) {
      params.set('shot', state.lbList[state.lbIndex].id);
    }
    const qs = params.toString();
    const target = qs ? `#${qs}` : location.pathname + location.search;
    if (replace) history.replaceState(null, '', target);
    else history.pushState(null, '', target);
  }

  function applyHashFromUrl() {
    const raw = location.hash.replace(/^#/, '');
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const v = params.get('view');
    if (v && ['games', 'shots', 'timeline'].includes(v)) state.view = v;
    const gn = params.get('genre');
    if (gn && (gn === 'all' || state.genreMap.has(gn))) state.genre = gn;
    const pl = params.get('platform');
    if (pl && (pl === 'all' || state.data.platforms.includes(pl))) state.platform = pl;
    const col = params.get('col');
    if (col && (col === 'all' || state.colMap.has(col))) state.collection = col;
    const so = params.get('sort');
    if (so && ['count', 'latest', 'oldest', 'name'].includes(so)) state.sort = so;
    const q = params.get('q');
    if (q) state.query = q;
    const gm = params.get('game');
    if (gm && state.gameMap.has(gm)) state.activeGame = gm;

    // Reflect inputs
    els['search-input'].value = state.query;
    els['search-clear'].hidden = !state.query;
    els['platform-select'].value = state.platform;
    els['collection-select'].value = state.collection;
    els['sort-select'].value = state.sort;
    updateViewButtons();
    renderGenreRail();

    const shotId = params.get('shot');
    if (shotId) {
      const idxAll = state.data.shots.findIndex((s) => s.id === shotId);
      if (idxAll >= 0) {
        const targetShot = state.data.shots[idxAll];
        const list = state.activeGame
          ? (state.shotsByGame.get(state.activeGame) || [])
          : (state.shotsByGame.get(targetShot.g) || state.data.shots);
        const idx = list.findIndex((s) => s.id === shotId);
        setTimeout(() => openLightbox(list, Math.max(0, idx)), 80);
      }
    }
  }

  function updateViewButtons() {
    document.querySelectorAll('.segmented button').forEach((btn) => {
      btn.classList.toggle('active', !state.activeGame && btn.dataset.view === state.view);
    });
  }

  function render() {
    syncUrlHash(true);
    updateViewButtons();
    renderGenreRail();

    els['game-detail'].hidden = true;
    els['games-view'].hidden = true;
    els['shots-view'].hidden = true;
    els['timeline-view'].hidden = true;
    els['empty-state'].hidden = true;
    els['result-bar'].hidden = true;

    if (state.activeGame && state.gameMap.has(state.activeGame)) {
      renderGameDetail(state.activeGame);
      return;
    }

    if (state.view === 'games') {
      const games = getFilteredGames();
      const totalShots = games.reduce((acc, g) => acc + g.count, 0);
      els['result-bar'].hidden = false;
      els['result-summary'].innerHTML = `共找到 <strong>${games.length}</strong> 款游戏 · <strong>${totalShots.toLocaleString()}</strong> 张画面`;
      els['reset-filters'].hidden = !hasActiveFilter();

      if (!games.length) {
        els['empty-state'].hidden = false;
        return;
      }
      renderGamesGrid(games);
      els['games-view'].hidden = false;
    } else if (state.view === 'shots') {
      const shots = getFilteredShots();
      state.filteredShots = shots;
      state.renderedShotsCount = 0;
      els['result-bar'].hidden = false;
      els['result-summary'].innerHTML = `当前筛选共 <strong>${shots.length.toLocaleString()}</strong> 张画面`;
      els['reset-filters'].hidden = !hasActiveFilter();

      if (!shots.length) {
        els['empty-state'].hidden = false;
        return;
      }
      els['shots-grid'].innerHTML = '';
      appendMoreShots();
      els['shots-view'].hidden = false;
    } else {
      const shots = getFilteredShots();
      const groupsMap = new Map();
      for (const s of shots) {
        const ym = s.d.slice(0, 7);
        if (!groupsMap.has(ym)) groupsMap.set(ym, []);
        groupsMap.get(ym).push(s);
      }
      const sortedEntries = [...groupsMap.entries()].sort((a, b) =>
        state.sort === 'oldest' ? a[0].localeCompare(b[0]) : b[0].localeCompare(a[0])
      );
      state.timelineGroups = sortedEntries;
      state.renderedMonthsCount = 0;

      els['result-bar'].hidden = false;
      els['result-summary'].innerHTML = `时光轴共 <strong>${sortedEntries.length}</strong> 个月份 · <strong>${shots.length.toLocaleString()}</strong> 张画面`;
      els['reset-filters'].hidden = !hasActiveFilter();

      if (!sortedEntries.length) {
        els['empty-state'].hidden = false;
        return;
      }
      els['timeline-view'].innerHTML = '';
      appendMoreMonths();
      els['timeline-view'].hidden = false;
    }
  }

  function renderGamesGrid(games) {
    els['games-view'].innerHTML = games.map((g) => {
      const genre = state.genreMap.get(g.genre) || { name: g.genre, color: '#e8a849' };
      const dateStr = g.first_date === g.last_date ? g.first_date : `${g.first_date} — ${g.last_date}`;
      return `
        <button type="button" class="game-card" data-game="${escapeHtml(g.slug)}">
          <div class="game-card-media">
            <img src="${escapeHtml(g.cover)}" alt="${escapeHtml(g.name_zh)}" loading="lazy" decoding="async" />
            <span class="card-count">${g.count} 张</span>
            <span class="card-genre-badge" style="--g-color:${escapeHtml(genre.color)}"><i></i>${escapeHtml(genre.name)}</span>
          </div>
          <div class="game-card-body">
            <h3 class="game-card-title">${escapeHtml(g.name_zh)}</h3>
            <p class="game-card-en">${escapeHtml(g.name_en)}</p>
            <div class="game-card-foot">
              <span class="plat-chip">${escapeHtml(g.platform)}</span>
              <span>${escapeHtml(dateStr)}</span>
            </div>
          </div>
        </button>
      `;
    }).join('');
  }

  function shotTileHtml(shot, index, showGame = true) {
    const g = state.gameMap.get(shot.g);
    const colLabel = shot.c !== 'screenshot' ? (state.colMap.get(shot.c)?.name || '') : '';
    const alt = g ? `${g.name_zh} · ${shot.d}` : shot.d;
    return `
      <button type="button" class="shot-tile" data-shot-idx="${index}" data-shot-id="${escapeHtml(shot.id)}" aria-label="${escapeHtml(alt)}">
        <img src="${escapeHtml(shot.t)}" alt="${escapeHtml(alt)}" loading="lazy" decoding="async" />
        ${colLabel ? `<span class="shot-tile-badge">${escapeHtml(colLabel)}</span>` : ''}
        <div class="shot-tile-caption">
          <strong>${escapeHtml(showGame && g ? g.name_zh : shot.d)}</strong>
          <span>${escapeHtml(showGame ? `${shot.d} · ${shot.w}×${shot.h}` : `${shot.w}×${shot.h} · ${shot.p}`)}</span>
        </div>
      </button>
    `;
  }

  function appendMoreShots() {
    const next = state.filteredShots.slice(state.renderedShotsCount, state.renderedShotsCount + PAGE_SIZE);
    if (!next.length) return;
    const html = next.map((s, i) => shotTileHtml(s, state.renderedShotsCount + i, true)).join('');
    els['shots-grid'].insertAdjacentHTML('beforeend', html);
    state.renderedShotsCount += next.length;
    const remaining = state.filteredShots.length - state.renderedShotsCount;
    els['shots-load-more-wrap'].hidden = remaining <= 0;
    if (remaining > 0) {
      els['btn-load-more'].textContent = `加载更多（剩余 ${remaining.toLocaleString()} 张）`;
    }
  }

  function appendMoreMonths() {
    const next = state.timelineGroups.slice(state.renderedMonthsCount, state.renderedMonthsCount + TIMELINE_MONTH_BATCH);
    if (!next.length) return;
    const parts = next.map(([ym, shots]) => {
      const gameCounts = new Map();
      for (const s of shots) gameCounts.set(s.g, (gameCounts.get(s.g) || 0) + 1);
      const chips = [...gameCounts.entries()]
        .sort((a, b) => b[1] - a[1])
        .map(([slug, cnt]) => {
          const g = state.gameMap.get(slug);
          return `<button type="button" class="timeline-game-chip" data-game="${escapeHtml(slug)}">${escapeHtml(g ? g.name_zh : slug)} · ${cnt}</button>`;
        }).join('');
      const grid = shots.map((s, i) => shotTileHtml(s, i, true)).join('');
      return `
        <article class="timeline-month" data-ym="${escapeHtml(ym)}">
          <div class="timeline-head">
            <h2>${escapeHtml(formatMonthLabel(ym))}</h2>
            <span class="timeline-count">${shots.length} 张画面 · ${gameCounts.size} 款游戏</span>
          </div>
          <div class="timeline-games">${chips}</div>
          <div class="shots-grid">${grid}</div>
        </article>
      `;
    });
    els['timeline-view'].insertAdjacentHTML('beforeend', parts.join(''));
    state.renderedMonthsCount += next.length;

    const existing = els['timeline-view'].querySelector('.timeline-more');
    if (existing) existing.remove();
    const remaining = state.timelineGroups.length - state.renderedMonthsCount;
    if (remaining > 0) {
      els['timeline-view'].insertAdjacentHTML(
        'beforeend',
        `<div class="load-more-wrap timeline-more"><button class="btn btn-ghost" type="button" id="btn-more-months">展开更早月份（剩余 ${remaining} 个月）</button></div>`
      );
      $('btn-more-months').addEventListener('click', appendMoreMonths);
    }
  }

  function renderGameDetail(slug) {
    const g = state.gameMap.get(slug);
    const genre = state.genreMap.get(g.genre) || { name: g.genre, color: '#e8a849' };
    const allShots = state.shotsByGame.get(slug) || [];

    // Prev/Next game in current filtered games order
    const siblings = getFilteredGames();
    const sibIdx = siblings.findIndex((x) => x.slug === slug);
    const pool = sibIdx >= 0 ? siblings : state.data.games;
    const idx = pool.findIndex((x) => x.slug === slug);
    const prevG = idx > 0 ? pool[idx - 1] : null;
    const nextG = idx >= 0 && idx < pool.length - 1 ? pool[idx + 1] : null;

    // Collection tabs if game has > 1 collection type
    const colCounts = new Map();
    for (const s of allShots) colCounts.set(s.c, (colCounts.get(s.c) || 0) + 1);
    if (state.detailCollection !== 'all' && !colCounts.has(state.detailCollection)) {
      state.detailCollection = 'all';
    }
    const visibleShots = state.detailCollection === 'all'
      ? allShots
      : allShots.filter((s) => s.c === state.detailCollection);

    const tabsHtml = colCounts.size > 1 ? `
      <div class="collection-tabs">
        <button type="button" class="genre-pill${state.detailCollection === 'all' ? ' active' : ''}" data-dcol="all" style="--pill-color:#e8a849">
          全部内容 <span class="pill-count">${allShots.length}</span>
        </button>
        ${[...colCounts.entries()].map(([cid, cnt]) => `
          <button type="button" class="genre-pill${state.detailCollection === cid ? ' active' : ''}" data-dcol="${escapeHtml(cid)}" style="--pill-color:${escapeHtml(genre.color)}">
            ${escapeHtml(state.colMap.get(cid)?.name || cid)} <span class="pill-count">${cnt}</span>
          </button>
        `).join('')}
      </div>
    ` : '';

    const dateStr = g.first_date === g.last_date ? g.first_date : `${g.first_date} — ${g.last_date}`;
    const bannerShot = allShots.find((s) => s.c === 'screenshot') || allShots[0];

    els['game-detail'].innerHTML = `
      <div class="detail-banner">
        <div class="detail-banner-bg" style="background-image:url('${escapeHtml(bannerShot ? bannerShot.f : g.cover)}')"></div>
        <div class="detail-banner-scrim"></div>
        <div class="detail-banner-inner">
          <div>
            <button type="button" class="detail-back" id="detail-back-btn">← 返回游戏陈列馆</button>
            <h2 class="detail-title">${escapeHtml(g.name_zh)}</h2>
            <p class="detail-en">${escapeHtml(g.name_en)}</p>
            <div class="detail-meta">
              <span class="detail-chip" style="--g-color:${escapeHtml(genre.color)}"><i class="dot"></i>${escapeHtml(genre.name)}</span>
              <span class="detail-chip">${escapeHtml(g.platform)}</span>
              <span class="detail-chip">${allShots.length} 张画面</span>
              <span class="detail-chip">${escapeHtml(dateStr)}</span>
              ${g.tags.map((t) => `<span class="detail-chip">${escapeHtml(t)}</span>`).join('')}
            </div>
          </div>
          <div class="detail-nav-btns">
            ${prevG ? `<button type="button" class="btn btn-ghost btn-sm" data-nav-game="${escapeHtml(prevG.slug)}">← ${escapeHtml(prevG.name_zh)}</button>` : ''}
            ${nextG ? `<button type="button" class="btn btn-ghost btn-sm" data-nav-game="${escapeHtml(nextG.slug)}">${escapeHtml(nextG.name_zh)} →</button>` : ''}
          </div>
        </div>
      </div>
      ${tabsHtml}
      <div class="shots-grid" id="detail-shots-grid">
        ${visibleShots.map((s, i) => shotTileHtml(s, i, false)).join('')}
      </div>
    `;
    els['game-detail'].hidden = false;

    $('detail-back-btn').addEventListener('click', () => {
      state.activeGame = null;
      state.detailCollection = 'all';
      render();
      scrollToContent();
    });

    els['game-detail'].querySelectorAll('[data-nav-game]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeGame = btn.dataset.navGame;
        state.detailCollection = 'all';
        render();
        scrollToContent();
      });
    });

    els['game-detail'].querySelectorAll('[data-dcol]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.detailCollection = btn.dataset.dcol;
        renderGameDetail(slug);
      });
    });

    $('detail-shots-grid').addEventListener('click', (e) => {
      const tile = e.target.closest('.shot-tile');
      if (!tile) return;
      openLightbox(visibleShots, Number(tile.dataset.shotIdx));
    });
  }

  function scrollToContent() {
    const top = els['sticky-nav'].offsetTop;
    if (window.scrollY > top) {
      window.scrollTo({ top, behavior: 'smooth' });
    }
  }

  function openGame(slug) {
    if (!state.gameMap.has(slug)) return;
    state.activeGame = slug;
    state.detailCollection = 'all';
    render();
    scrollToContent();
  }

  function resetAllFilters() {
    state.genre = 'all';
    state.platform = 'all';
    state.collection = 'all';
    state.sort = 'count';
    state.query = '';
    state.activeGame = null;
    els['search-input'].value = '';
    els['search-clear'].hidden = true;
    els['platform-select'].value = 'all';
    els['collection-select'].value = 'all';
    els['sort-select'].value = 'count';
    render();
  }

  /* ==================== LIGHTBOX ==================== */
  function openLightbox(list, index) {
    if (!list || !list.length) return;
    state.lbList = list;
    state.lbIndex = Math.max(0, Math.min(index, list.length - 1));
    state.lbZoomed = false;
    els['lb-img-wrap'].classList.remove('zoomed');
    els['lightbox'].hidden = false;
    document.body.style.overflow = 'hidden';
    renderLightboxCurrent();
  }

  function closeLightbox() {
    els['lightbox'].hidden = true;
    document.body.style.overflow = '';
    state.lbIndex = -1;
    state.lbZoomed = false;
    els['lb-img-wrap'].classList.remove('zoomed');
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
    syncUrlHash(true);
  }

  function stepLightbox(delta) {
    if (state.lbIndex < 0 || !state.lbList.length) return;
    state.lbIndex = (state.lbIndex + delta + state.lbList.length) % state.lbList.length;
    state.lbZoomed = false;
    els['lb-img-wrap'].classList.remove('zoomed');
    renderLightboxCurrent();
  }

  function toggleZoom() {
    state.lbZoomed = !state.lbZoomed;
    els['lb-img-wrap'].classList.toggle('zoomed', state.lbZoomed);
  }

  function renderLightboxCurrent() {
    const shot = state.lbList[state.lbIndex];
    if (!shot) return;
    const g = state.gameMap.get(shot.g) || { name_zh: shot.g, name_en: '', genre: 'action-adventure', tags: [] };
    const genre = state.genreMap.get(g.genre) || { name: g.genre, color: '#e8a849' };
    const colName = state.colMap.get(shot.c)?.name || shot.c;

    els['lb-counter'].textContent = `${state.lbIndex + 1} / ${state.lbList.length}`;
    els['lb-title-inline'].textContent = `${g.name_zh} · ${shot.d}`;
    els['lb-img'].src = shot.f;
    els['lb-img'].alt = `${g.name_zh} ${shot.d}`;

    // Preload neighbors
    const prevS = state.lbList[(state.lbIndex - 1 + state.lbList.length) % state.lbList.length];
    const nextS = state.lbList[(state.lbIndex + 1) % state.lbList.length];
    if (prevS) new Image().src = prevS.f;
    if (nextS) new Image().src = nextS.f;

    els['lb-genre'].style.setProperty('--g-color', genre.color);
    els['lb-genre'].innerHTML = `<i></i>${escapeHtml(genre.name)}`;
    els['lb-game-zh'].textContent = g.name_zh;
    els['lb-game-en'].textContent = g.name_en;

    els['lb-meta-list'].innerHTML = `
      <dt>拍摄时间</dt><dd>${escapeHtml(shot.d)}</dd>
      <dt>原始尺寸</dt><dd>${shot.w} × ${shot.h}</dd>
      <dt>来源平台</dt><dd>${escapeHtml(shot.p)}</dd>
      <dt>内容分类</dt><dd>${escapeHtml(colName)}</dd>
      <dt>编号</dt><dd><code>${escapeHtml(shot.id)}</code></dd>
    `;
    els['lb-tags'].innerHTML = (g.tags || []).map((t) => `<span>${escapeHtml(t)}</span>`).join('');
    els['lb-open-raw'].href = shot.f;
    els['lb-download'].href = shot.f;
    els['lb-download'].download = `${shot.g}_${shot.d.replace(/[: ]/g, '-')}.webp`;
    els['lb-goto-game'].onclick = () => {
      closeLightbox();
      openGame(shot.g);
    };

    // Filmstrip window (up to 15 thumbs around active shot)
    const half = 7;
    const start = Math.max(0, state.lbIndex - half);
    const end = Math.min(state.lbList.length, start + half * 2 + 1);
    els['lb-filmstrip'].innerHTML = state.lbList.slice(start, end).map((s, offset) => {
      const idx = start + offset;
      return `
        <button type="button" class="film-thumb${idx === state.lbIndex ? ' active' : ''}" data-fidx="${idx}" aria-label="第 ${idx + 1} 张">
          <img src="${escapeHtml(s.t)}" alt="" loading="lazy" decoding="async" />
        </button>
      `;
    }).join('');
    const activeThumb = els['lb-filmstrip'].querySelector('.film-thumb.active');
    if (activeThumb) activeThumb.scrollIntoView({ inline: 'center', block: 'nearest' });

    syncUrlHash(true);
  }

  /* ==================== EVENTS ==================== */
  function bindEvents() {
    els['btn-explore-games'].addEventListener('click', () => {
      state.activeGame = null;
      state.view = 'games';
      render();
      scrollToContent();
    });
    els['btn-explore-shots'].addEventListener('click', () => {
      state.activeGame = null;
      state.view = 'shots';
      render();
      scrollToContent();
    });
    els['btn-explore-timeline'].addEventListener('click', () => {
      state.activeGame = null;
      state.view = 'timeline';
      render();
      scrollToContent();
    });
    els['btn-random-shot'].addEventListener('click', () => {
      const pool = state.data?.shots.filter((s) => s.c === 'screenshot') || [];
      if (!pool.length) return;
      const idx = Math.floor(Math.random() * pool.length);
      openLightbox(pool, idx);
    });

    els['genre-rail'].addEventListener('click', (e) => {
      const btn = e.target.closest('.genre-pill');
      if (!btn) return;
      state.genre = btn.dataset.genre;
      state.activeGame = null;
      render();
    });

    const onSearch = debounce(() => {
      state.query = els['search-input'].value;
      els['search-clear'].hidden = !state.query;
      state.activeGame = null;
      render();
    }, 150);
    els['search-input'].addEventListener('input', onSearch);
    els['search-clear'].addEventListener('click', () => {
      els['search-input'].value = '';
      els['search-clear'].hidden = true;
      state.query = '';
      render();
    });

    els['platform-select'].addEventListener('change', (e) => {
      state.platform = e.target.value;
      state.activeGame = null;
      render();
    });
    els['collection-select'].addEventListener('change', (e) => {
      state.collection = e.target.value;
      state.activeGame = null;
      render();
    });
    els['sort-select'].addEventListener('change', (e) => {
      state.sort = e.target.value;
      state.activeGame = null;
      render();
    });

    document.querySelectorAll('.segmented button').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.view = btn.dataset.view;
        state.activeGame = null;
        render();
      });
    });

    els['reset-filters'].addEventListener('click', resetAllFilters);
    els['empty-reset-btn'].addEventListener('click', resetAllFilters);

    els['games-view'].addEventListener('click', (e) => {
      const card = e.target.closest('.game-card');
      if (card) openGame(card.dataset.game);
    });

    els['shots-grid'].addEventListener('click', (e) => {
      const tile = e.target.closest('.shot-tile');
      if (!tile) return;
      openLightbox(state.filteredShots, Number(tile.dataset.shotIdx));
    });

    els['btn-load-more'].addEventListener('click', appendMoreShots);

    // Timeline clicks
    els['timeline-view'].addEventListener('click', (e) => {
      const chip = e.target.closest('.timeline-game-chip');
      if (chip) {
        openGame(chip.dataset.game);
        return;
      }
      const tile = e.target.closest('.shot-tile');
      if (tile) {
        const monthEl = tile.closest('.timeline-month');
        const ym = monthEl?.dataset.ym;
        const entry = state.timelineGroups.find((x) => x[0] === ym);
        if (entry) openLightbox(entry[1], Number(tile.dataset.shotIdx));
      }
    });

    // Infinite scroll convenience for shots view
    if ('IntersectionObserver' in window) {
      const io = new IntersectionObserver((entries) => {
        if (entries[0].isIntersecting && !els['shots-view'].hidden && !els['shots-load-more-wrap'].hidden) {
          appendMoreShots();
        }
      }, { rootMargin: '360px' });
      io.observe(els['shots-load-more-wrap']);
    }

    // Lightbox controls
    els['lb-close'].addEventListener('click', closeLightbox);
    els['lb-prev'].addEventListener('click', () => stepLightbox(-1));
    els['lb-next'].addEventListener('click', () => stepLightbox(1));
    els['lb-zoom'].addEventListener('click', toggleZoom);
    els['lb-img'].addEventListener('click', toggleZoom);
    els['lb-info-toggle'].addEventListener('click', () => {
      els['lightbox'].classList.toggle('hide-info');
    });
    els['lb-fullscreen'].addEventListener('click', () => {
      if (!document.fullscreenElement) {
        els['lightbox'].requestFullscreen?.().catch(() => {});
      } else {
        document.exitFullscreen?.().catch(() => {});
      }
    });
    els['lb-copy-link'].addEventListener('click', async () => {
      syncUrlHash(true);
      try {
        await navigator.clipboard.writeText(location.href);
        showToast('已复制分享链接');
      } catch {
        showToast('请直接复制地址栏链接');
      }
    });
    els['lb-filmstrip'].addEventListener('click', (e) => {
      const btn = e.target.closest('.film-thumb');
      if (!btn) return;
      state.lbIndex = Number(btn.dataset.fidx);
      state.lbZoomed = false;
      els['lb-img-wrap'].classList.remove('zoomed');
      renderLightboxCurrent();
    });

    // Backdrop click on stage closes lightbox (only direct empty stage click)
    els['lb-img-wrap'].addEventListener('click', (e) => {
      if (e.target === els['lb-img-wrap'] && !state.lbZoomed) closeLightbox();
    });

    // Touch swipe in lightbox
    let touchStartX = 0;
    els['lb-stage'].addEventListener('touchstart', (e) => {
      touchStartX = e.changedTouches[0].screenX;
    }, { passive: true });
    els['lb-stage'].addEventListener('touchend', (e) => {
      if (state.lbZoomed) return;
      const dx = e.changedTouches[0].screenX - touchStartX;
      if (Math.abs(dx) > 55) stepLightbox(dx < 0 ? 1 : -1);
    }, { passive: true });

    // Keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if (els['lightbox'].hidden) return;
      if (e.key === 'Escape') closeLightbox();
      else if (e.key === 'ArrowLeft') stepLightbox(-1);
      else if (e.key === 'ArrowRight') stepLightbox(1);
      else if (e.key === 'z' || e.key === 'Z') toggleZoom();
      else if (e.key === 'i' || e.key === 'I') els['lightbox'].classList.toggle('hide-info');
      else if (e.key === 'f' || e.key === 'F') els['lb-fullscreen'].click();
    });

    window.addEventListener('hashchange', () => {
      if (els['lightbox'].hidden) {
        applyHashFromUrl();
        render();
      }
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
