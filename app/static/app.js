// FamilyPack PWA Frontend (v2 — Split Quantities, Enhanced Bag IDs, Live SSE Sync)

const state = {
  view: 'trips',
  people: [],
  trips: [],
  catalog: [],
  currentTrip: null,
  activeBagId: null, // Sticky bag ID for auto-tagging on check-off
  activeFilter: 'all', // 'all', 'by_bag', 'last_minute', 'house_prep', 'Shared', or person_name
  pickerItemId: null,
  selectedBagIcon: '🧳',
  eventSource: null,
  lastLocalMutationAt: 0,
};

const QUEUE_KEY = 'familypack_offline_queue';

// ---------- Service Worker & Offline Queue ----------

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}

function updateOnlineStatus() {
  const badge = document.getElementById('offlineBadge');
  if (!navigator.onLine) {
    badge.classList.add('show');
    disconnectLiveSync();
  } else {
    badge.classList.remove('show');
    flushOfflineQueue();
    if (state.view === 'trip-detail' && state.currentTrip) {
      connectLiveSync(state.currentTrip.id);
    }
  }
}
window.addEventListener('online', updateOnlineStatus);
window.addEventListener('offline', updateOnlineStatus);

// Refresh active trip when unlocking phone / returning to PWA tab
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && state.view === 'trip-detail' && state.currentTrip && navigator.onLine) {
    loadTripDetail(state.currentTrip.id, { preserveScroll: true });
    connectLiveSync(state.currentTrip.id);
  }
});

// ---------- Live Multi-User Sync (SSE) ----------

function setLiveBadge(mode) {
  const badge = document.getElementById('liveBadge');
  const text = document.getElementById('liveBadgeText');
  if (!badge) return;
  if (mode === 'off') {
    badge.classList.remove('show', 'reconnecting');
    return;
  }
  badge.classList.add('show');
  if (mode === 'connected') {
    badge.classList.remove('reconnecting');
    text.textContent = 'Live';
  } else {
    badge.classList.add('reconnecting');
    text.textContent = 'Syncing…';
  }
}

function disconnectLiveSync() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  setLiveBadge('off');
}

function connectLiveSync(tripId) {
  disconnectLiveSync();
  if (!navigator.onLine || typeof EventSource === 'undefined') return;

  setLiveBadge('reconnecting');
  const es = new EventSource(`/api/trips/${tripId}/events`);
  state.eventSource = es;

  es.onopen = () => setLiveBadge('connected');

  es.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.event === 'connected') {
        setLiveBadge('connected');
        if (state.currentTrip && msg.version > (state.currentTrip.version || 0)) {
          await loadTripDetail(tripId, { preserveScroll: true });
        }
        return;
      }
      if (state.currentTrip && msg.version > (state.currentTrip.version || 0)) {
        const isRemote = Date.now() - state.lastLocalMutationAt > 1200;
        await loadTripDetail(tripId, { preserveScroll: true });
        if (isRemote) showToast('Synced update from another device');
      }
    } catch {
      // Ignore malformed/keepalive chunks
    }
  };

  es.onerror = () => {
    setLiveBadge('reconnecting');
  };
}

async function api(url, opts = {}) {
  const config = {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  };
  if (opts.method && opts.method !== 'GET') {
    state.lastLocalMutationAt = Date.now();
  }
  try {
    const res = await fetch(url, config);
    if (!res.ok) throw new Error(await res.text());
    return await res.json();
  } catch (err) {
    if (!navigator.onLine && opts.method && opts.method !== 'GET') {
      const q = JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]');
      q.push({ url, opts });
      localStorage.setItem(QUEUE_KEY, JSON.stringify(q));
      showToast('Saved offline — will sync when back online');
      return null;
    }
    throw err;
  }
}

async function flushOfflineQueue() {
  const q = JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]');
  if (!q.length) return;
  const remaining = [];
  for (const job of q) {
    try {
      await fetch(job.url, { headers: { 'Content-Type': 'application/json' }, ...job.opts });
    } catch {
      remaining.push(job);
    }
  }
  localStorage.setItem(QUEUE_KEY, JSON.stringify(remaining));
  if (remaining.length === 0) {
    showToast('Offline changes synced!');
    if (state.currentTrip) loadTripDetail(state.currentTrip.id, { preserveScroll: true });
  }
}

function showToast(msg, isWarn = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'toast show' + (isWarn ? ' warn' : '');
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.remove('show'), 3600);
}

function openModal(id) { document.getElementById(id).classList.add('open'); }
function closeModal(id) { document.getElementById(id).classList.remove('open'); }
window.closeModal = closeModal;

function escapeHtml(s) {
  return String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// ---------- Navigation ----------

function switchView(name) {
  state.view = name;
  if (name !== 'trip-detail') disconnectLiveSync();
  ['trips', 'trip-detail', 'people', 'catalog'].forEach((v) => {
    document.getElementById(`view-${v}`).classList.toggle('hidden', v !== name);
  });
  document.querySelectorAll('nav.bottom-nav button').forEach((btn) => {
    const target = btn.dataset.nav;
    btn.classList.toggle('active', target === name || (name === 'trip-detail' && target === 'trips'));
  });
  if (name === 'trips') loadTrips();
  if (name === 'people') loadPeople();
  if (name === 'catalog') loadCatalog();
}
window.switchView = switchView;

document.querySelectorAll('nav.bottom-nav button').forEach((btn) => {
  btn.addEventListener('click', () => switchView(btn.dataset.nav));
});

// ---------- People ----------

async function loadPeople() {
  state.people = await api('/api/people');
  renderTravelerChips();
  renderPeopleList();
}

function renderTravelerChips() {
  const container = document.getElementById('travelerChips');
  if (!container) return;
  if (!state.people.length) {
    container.innerHTML = `<span style="font-size:0.84rem;color:var(--muted);">No travelers yet. <a href="#" onclick="event.preventDefault();switchView('people')" style="color:var(--primary);font-weight:600;">Add family members in the Family tab →</a></span>`;
    return;
  }
  container.innerHTML = state.people
    .map(
      (p) => `<span class="chip selected" data-person-id="${p.id}" style="border-left:5px solid ${escapeHtml(p.color)}">
        ${escapeHtml(p.name)} <small style="opacity:0.8">(${escapeHtml(p.role)})</small>
      </span>`
    )
    .join('');
  container.querySelectorAll('.chip').forEach((chip) => {
    chip.addEventListener('click', () => chip.classList.toggle('selected'));
  });
}

function renderPeopleList() {
  const el = document.getElementById('peopleList');
  if (!el) return;
  if (!state.people.length) {
    el.innerHTML = `<div style="font-size:0.86rem;color:var(--muted);padding:6px 0;">No travelers added yet. Use the form below to add your family members.</div>`;
    return;
  }
  el.innerHTML = state.people
    .map(
      (p) => `<div class="item-row">
        <span class="dot" style="background:${escapeHtml(p.color)};width:14px;height:14px;"></span>
        <div class="item-main">
          <div class="item-name">${escapeHtml(p.name)} <span style="font-weight:400;color:var(--muted)">— ${escapeHtml(p.role)}</span></div>
          <div class="item-meta">Age Group: ${escapeHtml(p.age_group)}</div>
        </div>
        <button class="btn btn-danger btn-sm" onclick="removePerson(${p.id})">Remove</button>
      </div>`
    )
    .join('');
}

window.removePerson = async (id) => {
  if (!confirm('Remove this traveler from future trips?')) return;
  await api(`/api/people/${id}`, { method: 'DELETE' });
  await loadPeople();
  showToast('Traveler removed');
};

document.getElementById('addPersonForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  await api('/api/people', {
    method: 'POST',
    body: JSON.stringify({
      name: document.getElementById('personName').value,
      role: document.getElementById('personRole').value,
      age_group: document.getElementById('personAgeGroup').value,
      color: document.getElementById('personColor').value,
    }),
  });
  e.target.reset();
  await loadPeople();
  showToast('Traveler added!');
});

// ---------- Trips List & Creation ----------

document.getElementById('toggleNewTripBtn').addEventListener('click', () => {
  document.getElementById('newTripForm').classList.toggle('hidden');
});
document.getElementById('cancelNewTripBtn').addEventListener('click', () => {
  document.getElementById('newTripForm').classList.add('hidden');
});

document.querySelectorAll('#optionalTagChips .chip').forEach((chip) => {
  chip.addEventListener('click', () => chip.classList.toggle('selected'));
});

document.getElementById('newTripForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = document.getElementById('createTripSubmit');
  btn.disabled = true;
  btn.textContent = 'Fetching Weather & Building...';
  try {
    const traveler_ids = [...document.querySelectorAll('#travelerChips .chip.selected')].map((c) => Number(c.dataset.personId));
    const optional_tags = [...document.querySelectorAll('#optionalTagChips .chip.selected')].map((c) => c.dataset.tag);
    const trip = await api('/api/trips', {
      method: 'POST',
      body: JSON.stringify({
        name: document.getElementById('tripName').value,
        destination: document.getElementById('tripDestination').value,
        start_date: document.getElementById('tripStart').value,
        end_date: document.getElementById('tripEnd').value,
        transport_mode: document.getElementById('tripTransport').value,
        lodging_type: document.getElementById('tripLodging').value,
        laundry_available: document.getElementById('tripLaundry').checked,
        traveler_ids,
        optional_tags,
      }),
    });
    document.getElementById('newTripForm').reset();
    document.getElementById('newTripForm').classList.add('hidden');
    await openTrip(trip.id);
    showToast('Packing list generated!');
  } catch (err) {
    showToast('Error creating trip: ' + err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Generate Packing List';
  }
});

async function loadTrips() {
  state.trips = await api('/api/trips');
  const el = document.getElementById('tripsList');
  if (!state.trips.length) {
    el.innerHTML = `<div class="card" style="text-align:center;color:var(--muted);">No trips yet. Tap <b>+ New Trip</b> above to generate your first family packing list!</div>`;
    return;
  }
  el.innerHTML = state.trips
    .map((t) => {
      const pct = t.total_items ? Math.round((t.packed_items / t.total_items) * 100) : 0;
      const wSum = t.weather && t.weather.summary ? t.weather.summary : '';
      return `<div class="card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div style="cursor:pointer;flex:1;" onclick="openTrip(${t.id})">
            <div style="font-weight:700;font-size:1.05rem;">${escapeHtml(t.name)} ${t.status === 'completed' ? '<span class="badge" style="background:#dcfce7;color:#166534;">Completed</span>' : ''}</div>
            <div style="font-size:0.84rem;color:var(--muted);">📍 ${escapeHtml(t.destination)} • ${t.start_date} to ${t.end_date} (${t.days}d)</div>
            ${wSum ? `<div style="font-size:0.8rem;color:#1d4ed8;margin-top:3px;">🌤 ${escapeHtml(wSum)}</div>` : ''}
          </div>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-secondary btn-sm" onclick="duplicateTrip(${t.id})">Copy</button>
            <button class="btn btn-danger btn-sm" onclick="deleteTrip(${t.id})">✕</button>
          </div>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
        <div style="display:flex;justify-content:space-between;font-size:0.78rem;color:var(--muted);">
          <span>${t.packed_items} / ${t.total_items} packed (${pct}%)</span>
          <a href="#" onclick="event.preventDefault();openTrip(${t.id})" style="color:var(--primary);font-weight:600;text-decoration:none;">Open Checklist →</a>
        </div>
      </div>`;
    })
    .join('');
}

window.openTrip = async (tripId) => {
  await loadTripDetail(tripId);
  switchView('trip-detail');
  connectLiveSync(tripId);
};

window.duplicateTrip = async (tripId) => {
  const copy = await api(`/api/trips/${tripId}/duplicate`, { method: 'POST' });
  showToast('Trip copied!');
  await openTrip(copy.id);
};

window.deleteTrip = async (tripId) => {
  if (!confirm('Delete this trip?')) return;
  await api(`/api/trips/${tripId}`, { method: 'DELETE' });
  await loadTrips();
  showToast('Trip deleted');
};

// ---------- Active Trip Detail ----------

document.getElementById('backToTripsBtn').addEventListener('click', () => switchView('trips'));
document.getElementById('printListBtn').addEventListener('click', () => window.print());

document.getElementById('refreshWeatherBtn').addEventListener('click', async () => {
  if (!state.currentTrip) return;
  showToast('Refreshing forecast...');
  const updated = await api(`/api/trips/${state.currentTrip.id}/refresh-weather`, { method: 'POST' });
  state.currentTrip = updated;
  renderTripDetail();
  const added = updated.newly_added_weather_items || 0;
  showToast(added ? `Forecast updated! Added ${added} new weather item(s).` : 'Forecast updated!');
});

async function loadTripDetail(tripId, opts = {}) {
  const y = opts.preserveScroll ? window.scrollY : 0;
  state.currentTrip = await api(`/api/trips/${tripId}`);
  if (state.activeBagId && !state.currentTrip.bags.some((b) => b.id === state.activeBagId)) {
    state.activeBagId = null;
  }
  renderTripDetail();
  if (opts.preserveScroll) window.scrollTo(0, y);
}

function personColor(name) {
  const found = state.people.find((p) => p.name === name);
  if (found) return found.color;
  if (name === 'Shared') return '#475569';
  return '#0f766e';
}

function bagItemCount(bagId) {
  if (!state.currentTrip) return 0;
  return state.currentTrip.items.reduce((acc, it) => {
    const a = (it.allocations || []).find((x) => x.bag_id === bagId);
    return acc + (a ? 1 : 0);
  }, 0);
}

function renderTripDetail() {
  const t = state.currentTrip;
  if (!t) return;

  const total = t.items.length;
  const packed = t.items.filter((i) => i.is_packed).length;
  const pct = total ? Math.round((packed / total) * 100) : 0;

  // Header
  document.getElementById('tripHeaderCard').innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
      <div>
        <h2 style="margin:0;font-size:1.2rem;">${escapeHtml(t.name)}</h2>
        <div style="font-size:0.85rem;color:var(--muted);">
          📍 ${escapeHtml(t.weather.destination_resolved || t.destination)} • ${t.start_date} → ${t.end_date} (${t.days} days)
          ${t.laundry_available ? ' • 🧺 Laundry' : ''}
        </div>
      </div>
      <div style="font-weight:700;color:var(--primary);font-size:1rem;">${packed}/${total} (${pct}%)</div>
    </div>
    <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
  `;

  // Weather Box
  const w = t.weather || {};
  document.getElementById('tripWeatherCard').innerHTML = w.summary
    ? `<div class="weather-box">
        <h4>🌤 ${escapeHtml(w.summary)} ${w.is_historical_estimate ? '<span class="badge" style="background:#dbeafe;color:#1e40af;">Historical Estimate — Refresh closer to departure</span>' : ''}</h4>
        ${w.recommendations && w.recommendations.length ? `<ul>${w.recommendations.map((r) => `<li>${escapeHtml(r)}</li>`).join('')}</ul>` : ''}
      </div>`
    : '';

  // Air-Travel Contingency Banner
  document.getElementById('tripContingencyBanner').innerHTML =
    t.transport_mode === 'fly_checked'
      ? `<div class="contingency-banner">
          ✈️ <b>Carry-On Delay Contingency Active:</b> An extra outfit (plus 24-hour essentials for toddlers) has been added for every traveler and pre-tagged for Carry-On in case checked luggage is delayed overnight.
        </div>`
      : '';

  // Sticky Active Bag Pills
  const pillsEl = document.getElementById('activeBagPills');
  pillsEl.innerHTML =
    `<button class="bag-pill ${state.activeBagId === null ? 'active-target' : ''}" onclick="setActiveBag(null)">No Auto-Tag</button>` +
    t.bags
      .map((b) => {
        const count = bagItemCount(b.id);
        return `<button class="bag-pill ${state.activeBagId === b.id ? 'active-target' : ''}" onclick="setActiveBag(${b.id})">
          <span class="dot" style="background:${escapeHtml(b.color)}"></span>
          <span>${escapeHtml(b.icon || '🧳')}</span>
          ${b.tag_code ? `<span class="tag-code">${escapeHtml(b.tag_code)}</span>` : ''}
          <span>${escapeHtml(b.name)} (${count})</span>
        </button>`;
      })
      .join('');

  const activeBag = t.bags.find((b) => b.id === state.activeBagId);
  const hintEl = document.getElementById('activeBagHint');
  if (activeBag) {
    hintEl.innerHTML = `Active: <b>${escapeHtml(activeBag.icon || '🧳')} ${escapeHtml(activeBag.name)}</b>${activeBag.notes ? ` — ${escapeHtml(activeBag.notes)}` : ''} <a href="#" onclick="event.preventDefault();openEditBag(${activeBag.id})" style="color:var(--primary);font-weight:700;margin-left:6px;">Edit Bag</a>`;
  } else {
    hintEl.textContent = 'Tip: Pick a bag above to auto-tag items as you check them off, or tap any item’s bag pill to split quantities.';
  }

  // Quick Add Person dropdown
  const qSel = document.getElementById('quickItemPerson');
  const prevSel = qSel.value;
  const travelerNames = [...new Set(t.items.map((i) => i.person_name).filter((n) => n !== 'Shared' && n !== 'House Prep'))];
  qSel.innerHTML =
    `<option value="Shared">Shared</option>` +
    state.people.map((p) => `<option value="${escapeHtml(p.name)}" data-pid="${p.id}">${escapeHtml(p.name)}</option>`).join('');
  if (prevSel) qSel.value = prevSel;

  // Filter Tabs
  const tabs = [
    { id: 'all', label: `All (${total})` },
    { id: 'by_bag', label: '🎒 By Bag' },
    ...travelerNames.map((n) => ({ id: n, label: n })),
    { id: 'Shared', label: 'Shared' },
    { id: 'last_minute', label: '⏰ Last-Minute' },
    { id: 'house_prep', label: '🏠 House Prep' },
  ];
  document.getElementById('filterTabs').innerHTML = tabs
    .map(
      (tb) => `<span class="chip ${state.activeFilter === tb.id ? 'selected' : ''}" onclick="setFilter('${escapeHtml(tb.id)}')">${escapeHtml(tb.label)}</span>`
    )
    .join('');

  renderTripItems();
}

window.setActiveBag = (bagId) => {
  state.activeBagId = bagId;
  renderTripDetail();
  if (bagId) {
    const b = state.currentTrip.bags.find((x) => x.id === bagId);
    showToast(`Auto-tagging checked items into "${b.name}"`);
  }
};

window.setFilter = (f) => {
  state.activeFilter = f;
  renderTripDetail();
};

function renderItemBagChips(it) {
  if (it.stage === 'house_prep') return '';
  const allocs = it.allocations || [];
  if (!allocs.length) {
    return `<div class="bag-chips-col"><button class="bag-assign-btn" onclick="openBagPicker(${it.id})">+ Bag</button></div>`;
  }
  const pills = allocs
    .map((a) => {
      const qtyPart = it.quantity > 1 || allocs.length > 1 ? ` ×${a.quantity}` : '';
      const label = a.bag_tag_code ? `<span class="tag-code">${escapeHtml(a.bag_tag_code)}</span>` : escapeHtml(a.bag_name);
      return `<button class="bag-assign-btn assigned" style="background:${escapeHtml(a.bag_color)};border-color:${escapeHtml(a.bag_color)}" onclick="openBagPicker(${it.id})" title="${escapeHtml(a.bag_name)}">
        <span>${escapeHtml(a.bag_icon || '🧳')}</span> ${label}${qtyPart}
      </button>`;
    })
    .join('');
  return `<div class="bag-chips-col">${pills}</div>`;
}

function renderItemRow(it, opts = {}) {
  const allocQty = it.allocated_qty || 0;
  const isPartial = !it.is_packed && allocQty > 0 && allocQty < it.quantity;
  const qtyDisplay = opts.bagQtyOverride
    ? `<span style="color:var(--primary);font-weight:700;">×${opts.bagQtyOverride}</span> <small style="color:var(--muted)">(of ${it.quantity})</small>`
    : it.quantity > 1
    ? `<span style="color:var(--primary);font-weight:700;">×${it.quantity}</span>`
    : '';

  return `<div class="item-row ${it.is_packed ? 'packed' : ''}">
    <input type="checkbox" class="item-check" ${it.is_packed ? 'checked' : ''} onchange="togglePack(${it.id}, this.checked)" />
    <div class="item-main">
      <div class="item-name">
        ${escapeHtml(it.name)} ${qtyDisplay}
      </div>
      <div class="item-meta">
        <span class="badge badge-person" style="background:${personColor(it.person_name)}">${escapeHtml(it.person_name)}</span>
        ${isPartial ? `<span class="badge badge-partial">${allocQty}/${it.quantity} packed</span>` : ''}
        ${it.is_contingency ? '<span class="badge badge-carryon">✈️ Delay Backup</span>' : ''}
        ${it.must_be_carry_on ? '<span class="badge badge-carryon">Carry-On Only</span>' : ''}
        ${it.carry_on_violation ? '<span class="badge badge-warn">⚠️ In Checked Bag!</span>' : ''}
        ${it.stage === 'last_minute' ? '<span class="badge" style="background:#e0e7ff;color:#3730a3;">Morning-Of</span>' : ''}
        ${it.notes ? `<span>${escapeHtml(it.notes)}</span>` : ''}
      </div>
    </div>
    ${renderItemBagChips(it)}
  </div>`;
}

function renderTripItems() {
  const t = state.currentTrip;
  const container = document.getElementById('tripItemsContainer');

  if (state.activeFilter === 'by_bag') {
    const bagCards = t.bags.map((b) => {
      const entries = [];
      for (const it of t.items) {
        const a = (it.allocations || []).find((x) => x.bag_id === b.id);
        if (a) entries.push({ item: it, qty: a.quantity });
      }
      return `<div class="card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px;">
          <div>
            <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;">
              <span class="dot" style="background:${escapeHtml(b.color)};width:12px;height:12px;"></span>
              <span style="font-size:1.1rem;">${escapeHtml(b.icon || '🧳')}</span>
              <h3 style="margin:0;font-size:1rem;">${escapeHtml(b.name)}</h3>
              ${b.tag_code ? `<span class="tag-code">${escapeHtml(b.tag_code)}</span>` : ''}
              <small style="color:var(--muted)">(${b.bag_type.replace('_', ' ')} • ${entries.length} item${entries.length === 1 ? '' : 's'})</small>
            </div>
            ${b.notes ? `<div style="font-size:0.8rem;color:var(--muted);margin-top:3px;">${escapeHtml(b.notes)}</div>` : ''}
          </div>
          <button class="btn btn-secondary btn-sm no-print" onclick="openEditBag(${b.id})">Edit</button>
        </div>
        ${
          entries.length
            ? entries.map((e) => renderItemRow(e.item, { bagQtyOverride: e.item.quantity > 1 && e.qty !== e.item.quantity ? e.qty : null })).join('')
            : '<div style="font-size:0.84rem;color:var(--muted);">No items packed in this bag yet.</div>'
        }
      </div>`;
    });

    // Unallocated or partially unallocated items
    const unassigned = t.items.filter((i) => i.stage !== 'house_prep' && (i.allocated_qty || 0) < i.quantity);
    bagCards.push(`<div class="card">
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">
        <span class="dot" style="background:#94a3b8;width:12px;height:12px;"></span>
        <h3 style="margin:0;font-size:1rem;">Not Yet Assigned to a Bag <small style="color:var(--muted)">(${unassigned.length})</small></h3>
      </div>
      ${
        unassigned.length
          ? unassigned
              .map((it) => {
                const rem = Math.max(1, it.quantity - (it.allocated_qty || 0));
                return renderItemRow(it, { bagQtyOverride: (it.allocated_qty || 0) > 0 ? rem : null });
              })
              .join('')
          : '<div style="font-size:0.84rem;color:var(--muted);">Every item is assigned to a bag!</div>'
      }
    </div>`);

    container.innerHTML = bagCards.join('');
    return;
  }

  let filtered = t.items;
  if (state.activeFilter === 'last_minute') {
    filtered = t.items.filter((i) => i.stage === 'last_minute');
  } else if (state.activeFilter === 'house_prep') {
    filtered = t.items.filter((i) => i.stage === 'house_prep');
  } else if (state.activeFilter !== 'all') {
    filtered = t.items.filter((i) => i.person_name === state.activeFilter);
  }

  const byCat = {};
  for (const it of filtered) {
    if (!byCat[it.category]) byCat[it.category] = [];
    byCat[it.category].push(it);
  }

  const keys = Object.keys(byCat);
  if (!keys.length) {
    container.innerHTML = `<div class="card" style="text-align:center;color:var(--muted);">No items match this filter.</div>`;
    return;
  }

  container.innerHTML = keys
    .map(
      (cat) => `<div class="card">
        <h3 style="margin:0 0 8px;font-size:0.98rem;color:var(--primary-dark);">${escapeHtml(cat)}</h3>
        ${byCat[cat].map((it) => renderItemRow(it)).join('')}
      </div>`
    )
    .join('');
}

window.togglePack = async (itemId, checked) => {
  const t = state.currentTrip;
  const item = t.items.find((i) => i.id === itemId);
  if (!item) return;

  const payload = { is_packed: checked };
  if (checked && state.activeBagId && item.stage !== 'house_prep' && (item.allocated_qty || 0) < item.quantity) {
    payload.bag_id = state.activeBagId;
  }

  item.is_packed = checked ? 1 : 0;
  renderTripDetail();

  const updated = await api(`/api/trips/${t.id}/items/${itemId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
  if (updated) {
    Object.assign(item, updated);
    if (updated.warning) showToast(updated.warning, true);
    renderTripDetail();
  }
};

// ---------- Split / Assign Bags Modal ----------

function updateSplitSummary() {
  const t = state.currentTrip;
  const item = t.items.find((i) => i.id === state.pickerItemId);
  if (!item) return;
  const inputs = [...document.querySelectorAll('.split-qty-input')];
  const assigned = inputs.reduce((s, el) => s + Math.max(0, Number(el.value) || 0), 0);
  const remaining = item.quantity - assigned;
  const bar = document.getElementById('splitSummaryBar');
  if (remaining > 0) {
    bar.textContent = `Need: ${item.quantity}  •  Assigned: ${assigned}  •  Remaining: ${remaining}`;
    bar.style.background = '#ffedd5';
    bar.style.color = '#9a3412';
  } else if (remaining === 0) {
    bar.textContent = `All ${item.quantity} assigned across bags ✓`;
    bar.style.background = '#dcfce7';
    bar.style.color = '#166534';
  } else {
    bar.textContent = `Assigned ${assigned} (extra ${Math.abs(remaining)} above ${item.quantity})`;
    bar.style.background = '#e0e7ff';
    bar.style.color = '#3730a3';
  }
}

window.stepSplitQty = (bagId, delta) => {
  const input = document.getElementById(`split-bag-${bagId}`);
  if (!input) return;
  input.value = Math.max(0, (Number(input.value) || 0) + delta);
  updateSplitSummary();
};

window.putRemainingInBag = (bagId) => {
  const item = state.currentTrip.items.find((i) => i.id === state.pickerItemId);
  if (!item) return;
  const inputs = [...document.querySelectorAll('.split-qty-input')];
  const others = inputs
    .filter((el) => Number(el.dataset.bagId) !== bagId)
    .reduce((s, el) => s + Math.max(0, Number(el.value) || 0), 0);
  const input = document.getElementById(`split-bag-${bagId}`);
  if (input) {
    input.value = Math.max(0, item.quantity - others);
    updateSplitSummary();
  }
};

window.openBagPicker = (itemId) => {
  const t = state.currentTrip;
  const item = t.items.find((i) => i.id === itemId);
  if (!item) return;
  state.pickerItemId = itemId;
  document.getElementById('bagPickerItemTitle').textContent = `${item.name} (${item.person_name}) — Quantity: ${item.quantity}`;

  const existingMap = {};
  for (const a of item.allocations || []) existingMap[a.bag_id] = a.quantity;

  const opts = document.getElementById('bagPickerOptions');
  opts.innerHTML = t.bags
    .map((b) => {
      const val = existingMap[b.id] || 0;
      return `<div class="split-row">
        <div class="split-bag-info">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-weight:700;font-size:0.88rem;">
            <span class="dot" style="background:${escapeHtml(b.color)}"></span>
            <span>${escapeHtml(b.icon || '🧳')}</span>
            <span>${escapeHtml(b.name)}</span>
            ${b.tag_code ? `<span class="tag-code">${escapeHtml(b.tag_code)}</span>` : ''}
          </div>
          <div style="font-size:0.74rem;color:var(--muted);">${escapeHtml(b.notes || b.bag_type.replace('_', ' '))}</div>
        </div>
        <div class="split-controls">
          <button type="button" class="stepper-btn" onclick="stepSplitQty(${b.id}, -1)">−</button>
          <input type="number" id="split-bag-${b.id}" class="split-qty-input" data-bag-id="${b.id}" min="0" value="${val}" oninput="updateSplitSummary()" />
          <button type="button" class="stepper-btn" onclick="stepSplitQty(${b.id}, 1)">+</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="putRemainingInBag(${b.id})">Rest</button>
        </div>
      </div>`;
    })
    .join('');

  updateSplitSummary();
  openModal('bagPickerModal');
};
window.updateSplitSummary = updateSplitSummary;

document.getElementById('saveAllocationsBtn').addEventListener('click', async () => {
  const t = state.currentTrip;
  const itemId = state.pickerItemId;
  const allocations = [...document.querySelectorAll('.split-qty-input')]
    .map((el) => ({ bag_id: Number(el.dataset.bagId), quantity: Math.max(0, Number(el.value) || 0) }))
    .filter((a) => a.quantity > 0);

  const updated = await api(`/api/trips/${t.id}/items/${itemId}/allocations`, {
    method: 'PUT',
    body: JSON.stringify({ allocations }),
  });
  closeModal('bagPickerModal');
  if (updated) {
    const item = t.items.find((i) => i.id === itemId);
    if (item) Object.assign(item, updated);
    if (updated.warning) showToast(updated.warning, true);
    else showToast('Bag split saved!');
    renderTripDetail();
  }
});

document.getElementById('clearAllocationsBtn').addEventListener('click', async () => {
  const t = state.currentTrip;
  const itemId = state.pickerItemId;
  const updated = await api(`/api/trips/${t.id}/items/${itemId}/allocations`, {
    method: 'PUT',
    body: JSON.stringify({ allocations: [] }),
  });
  closeModal('bagPickerModal');
  if (updated) {
    const item = t.items.find((i) => i.id === itemId);
    if (item) Object.assign(item, updated);
    renderTripDetail();
    showToast('Bag assignments cleared');
  }
});

// ---------- Add / Edit Bag Modal ----------

document.querySelectorAll('#bagIconPicker .icon-opt').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#bagIconPicker .icon-opt').forEach((b) => b.classList.remove('selected'));
    btn.classList.add('selected');
    state.selectedBagIcon = btn.dataset.icon;
  });
});

function selectBagIcon(icon) {
  state.selectedBagIcon = icon || '🧳';
  document.querySelectorAll('#bagIconPicker .icon-opt').forEach((b) => {
    b.classList.toggle('selected', b.dataset.icon === state.selectedBagIcon);
  });
}

document.getElementById('openAddBagBtn').addEventListener('click', () => {
  document.getElementById('bagFormTitle').textContent = 'Add Bag to Trip';
  document.getElementById('editBagId').value = '';
  document.getElementById('bagForm').reset();
  document.getElementById('bagColorInput').value = '#0f766e';
  selectBagIcon('🧳');
  document.getElementById('deleteBagBtn').classList.add('hidden');
  openModal('bagFormModal');
});

window.openEditBag = (bagId) => {
  const b = state.currentTrip.bags.find((x) => x.id === bagId);
  if (!b) return;
  document.getElementById('bagFormTitle').textContent = 'Edit Bag Details';
  document.getElementById('editBagId').value = String(b.id);
  document.getElementById('bagNameInput').value = b.name;
  document.getElementById('bagTypeInput').value = b.bag_type;
  document.getElementById('bagTagCodeInput').value = b.tag_code || '';
  document.getElementById('bagNotesInput').value = b.notes || '';
  document.getElementById('bagColorInput').value = b.color || '#475569';
  selectBagIcon(b.icon || '🧳');
  document.getElementById('deleteBagBtn').classList.remove('hidden');
  openModal('bagFormModal');
};

document.getElementById('bagForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const editId = document.getElementById('editBagId').value;
  const payload = {
    name: document.getElementById('bagNameInput').value,
    bag_type: document.getElementById('bagTypeInput').value,
    tag_code: document.getElementById('bagTagCodeInput').value,
    notes: document.getElementById('bagNotesInput').value,
    icon: state.selectedBagIcon,
    color: document.getElementById('bagColorInput').value,
    owner_name: 'Shared',
  };

  if (editId) {
    await api(`/api/trips/${state.currentTrip.id}/bags/${editId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    showToast('Bag updated!');
  } else {
    const bag = await api(`/api/trips/${state.currentTrip.id}/bags`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    if (bag) state.activeBagId = bag.id;
    showToast(`Added "${payload.name}"!`);
  }
  closeModal('bagFormModal');
  await loadTripDetail(state.currentTrip.id, { preserveScroll: true });
});

document.getElementById('deleteBagBtn').addEventListener('click', async () => {
  const editId = document.getElementById('editBagId').value;
  if (!editId || !confirm('Delete this bag? Items inside will become unassigned.')) return;
  await api(`/api/trips/${state.currentTrip.id}/bags/${editId}`, { method: 'DELETE' });
  closeModal('bagFormModal');
  await loadTripDetail(state.currentTrip.id, { preserveScroll: true });
  showToast('Bag deleted');
});

// Quick Add Item
document.getElementById('quickAddForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const sel = document.getElementById('quickItemPerson');
  const opt = sel.options[sel.selectedIndex];
  const person_id = opt.dataset.pid ? Number(opt.dataset.pid) : null;
  const item = await api(`/api/trips/${state.currentTrip.id}/items`, {
    method: 'POST',
    body: JSON.stringify({
      name: document.getElementById('quickItemName').value,
      person_id,
      person_name: sel.value,
      quantity: Number(document.getElementById('quickItemQty').value) || 1,
      save_to_catalog: document.getElementById('quickSaveCatalog').checked,
    }),
  });
  state.currentTrip.items.push(item);
  e.target.reset();
  renderTripDetail();
  showToast('Item added!');
});

// Post-Trip Review
document.getElementById('openReviewBtn').addEventListener('click', () => {
  const packed = state.currentTrip.items.filter((i) => i.is_packed && i.stage !== 'house_prep');
  const el = document.getElementById('reviewUnusedList');
  el.innerHTML = packed.length
    ? packed
        .map(
          (i) => `<label style="display:flex;align-items:center;gap:8px;padding:5px 0;font-size:0.86rem;">
            <input type="checkbox" class="unused-cb" value="${i.id}" />
            <span>${escapeHtml(i.name)} <small style="color:var(--muted)">(${escapeHtml(i.person_name)})</small></span>
          </label>`
        )
        .join('')
    : '<div style="font-size:0.84rem;color:var(--muted);">No packed items yet.</div>';
  openModal('reviewModal');
});

document.getElementById('submitReviewBtn').addEventListener('click', async () => {
  const unused_item_ids = [...document.querySelectorAll('.unused-cb:checked')].map((c) => Number(c.value));
  const rawForgotten = document.getElementById('reviewForgotten').value;
  const forgotten_items = rawForgotten
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((name) => ({ name, category: 'General', owner_scope: 'shared' }));

  await api(`/api/trips/${state.currentTrip.id}/review`, {
    method: 'POST',
    body: JSON.stringify({ unused_item_ids, forgotten_items, mark_completed: true }),
  });
  document.getElementById('reviewForgotten').value = '';
  closeModal('reviewModal');
  showToast('Post-trip feedback saved to Master Catalog!');
  switchView('trips');
});

// ---------- Master Catalog ----------

async function loadCatalog() {
  state.catalog = await api('/api/catalog');
  document.getElementById('catalogCount').textContent = state.catalog.length;
  const el = document.getElementById('catalogList');
  el.innerHTML = state.catalog
    .map(
      (c) => `<div class="item-row">
        <div class="item-main">
          <div class="item-name">${escapeHtml(c.name)}</div>
          <div class="item-meta">
            <span>${escapeHtml(c.category)}</span> •
            <span>Scope: ${escapeHtml(c.owner_scope)} (${escapeHtml(c.age_group)})</span> •
            <span>Rule: ${escapeHtml(c.qty_rule)}</span>
            ${c.weather_trigger ? `<span class="badge" style="background:#dbeafe;color:#1e40af;">🌤 ${escapeHtml(c.weather_trigger)}</span>` : ''}
            ${c.optional_tag ? `<span class="badge" style="background:#f3e8ff;color:#6b21a8;">Tag: ${escapeHtml(c.optional_tag)}</span>` : ''}
            ${c.must_be_carry_on ? `<span class="badge badge-carryon">Carry-On</span>` : ''}
            ${c.unused_count > 0 ? `<span class="badge badge-warn">Unused ${c.unused_count}×</span>` : ''}
          </div>
        </div>
        <button class="btn btn-danger btn-sm" onclick="deleteCatalogItem(${c.id})">✕</button>
      </div>`
    )
    .join('');
}

window.deleteCatalogItem = async (id) => {
  await api(`/api/catalog/${id}`, { method: 'DELETE' });
  await loadCatalog();
  showToast('Catalog item deleted');
};

document.getElementById('addCatalogForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  await api('/api/catalog', {
    method: 'POST',
    body: JSON.stringify({
      name: document.getElementById('catName').value,
      category: document.getElementById('catCategory').value,
      owner_scope: document.getElementById('catScope').value,
      age_group: document.getElementById('catAgeGroup').value,
      qty_rule: document.getElementById('catQtyRule').value,
      weather_trigger: document.getElementById('catWeather').value,
      optional_tag: document.getElementById('catOptional').value,
      stage: document.getElementById('catStage').value,
      must_be_carry_on: document.getElementById('catCarryOn').checked,
      laundry_capped: document.getElementById('catLaundryCap').checked,
    }),
  });
  e.target.reset();
  await loadCatalog();
  showToast('Added to Master Catalog!');
});

// ---------- Init ----------

(async function init() {
  updateOnlineStatus();
  const today = new Date();
  const s = new Date(today.getTime() + 5 * 86400000);
  const e = new Date(today.getTime() + 9 * 86400000);
  document.getElementById('tripStart').value = s.toISOString().slice(0, 10);
  document.getElementById('tripEnd').value = e.toISOString().slice(0, 10);

  await loadPeople();
  await loadTrips();
})();
