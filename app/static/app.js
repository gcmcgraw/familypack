// FamilyPack PWA Frontend

const state = {
  view: 'trips',
  people: [],
  trips: [],
  catalog: [],
  currentTrip: null,
  activeBagId: null, // Sticky bag ID for auto-tagging on check-off
  activeFilter: 'all', // 'all', 'by_bag', 'last_minute', 'house_prep', 'Shared', or person_name
  pickerItemId: null,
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
  } else {
    badge.classList.remove('show');
    flushOfflineQueue();
  }
}
window.addEventListener('online', updateOnlineStatus);
window.addEventListener('offline', updateOnlineStatus);

async function api(url, opts = {}) {
  const config = {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  };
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
    if (state.currentTrip) loadTripDetail(state.currentTrip.id);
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

async function loadTripDetail(tripId) {
  state.currentTrip = await api(`/api/trips/${tripId}`);
  if (state.activeBagId && !state.currentTrip.bags.some((b) => b.id === state.activeBagId)) {
    state.activeBagId = null;
  }
  renderTripDetail();
}

function personColor(name) {
  const found = state.people.find((p) => p.name === name);
  if (found) return found.color;
  if (name === 'Shared') return '#475569';
  return '#0f766e';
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
        const count = t.items.filter((i) => i.bag_id === b.id).length;
        return `<button class="bag-pill ${state.activeBagId === b.id ? 'active-target' : ''}" onclick="setActiveBag(${b.id})">
          <span class="dot" style="background:${escapeHtml(b.color)}"></span>
          ${escapeHtml(b.name)} (${count})
        </button>`;
      })
      .join('');

  // Quick Add Person dropdown
  const qSel = document.getElementById('quickItemPerson');
  const travelerNames = [...new Set(t.items.map((i) => i.person_name).filter((n) => n !== 'Shared' && n !== 'House Prep'))];
  qSel.innerHTML =
    `<option value="Shared">Shared</option>` +
    state.people.map((p) => `<option value="${escapeHtml(p.name)}" data-pid="${p.id}">${escapeHtml(p.name)}</option>`).join('');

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

function renderItemRow(it) {
  const bagAssigned = it.bag_id && it.bag_name;
  const carryOnViolation = it.must_be_carry_on && it.bag_type === 'checked';
  return `<div class="item-row ${it.is_packed ? 'packed' : ''}">
    <input type="checkbox" class="item-check" ${it.is_packed ? 'checked' : ''} onchange="togglePack(${it.id}, this.checked)" />
    <div class="item-main">
      <div class="item-name">
        ${escapeHtml(it.name)} ${it.quantity > 1 ? `<span style="color:var(--primary);font-weight:700;">×${it.quantity}</span>` : ''}
      </div>
      <div class="item-meta">
        <span class="badge badge-person" style="background:${personColor(it.person_name)}">${escapeHtml(it.person_name)}</span>
        ${it.is_contingency ? '<span class="badge badge-carryon">✈️ Delay Backup</span>' : ''}
        ${it.must_be_carry_on ? '<span class="badge badge-carryon">Carry-On Only</span>' : ''}
        ${carryOnViolation ? '<span class="badge badge-warn">⚠️ In Checked Bag!</span>' : ''}
        ${it.stage === 'last_minute' ? '<span class="badge" style="background:#e0e7ff;color:#3730a3;">Morning-Of</span>' : ''}
        ${it.notes ? `<span>${escapeHtml(it.notes)}</span>` : ''}
      </div>
    </div>
    ${
      it.stage !== 'house_prep'
        ? `<button class="bag-assign-btn ${bagAssigned ? 'assigned' : ''}" style="${bagAssigned ? `background:${escapeHtml(it.bag_color)};border-color:${escapeHtml(it.bag_color)}` : ''}" onclick="openBagPicker(${it.id})">
            ${bagAssigned ? `🎒 ${escapeHtml(it.bag_name)}` : '+ Bag'}
          </button>`
        : ''
    }
  </div>`;
}

function renderTripItems() {
  const t = state.currentTrip;
  const container = document.getElementById('tripItemsContainer');

  if (state.activeFilter === 'by_bag') {
    const groups = [];
    for (const b of t.bags) {
      const items = t.items.filter((i) => i.bag_id === b.id);
      groups.push({ title: `${b.name} (${b.bag_type.replace('_', ' ')})`, color: b.color, items });
    }
    const unassigned = t.items.filter((i) => !i.bag_id && i.stage !== 'house_prep');
    groups.push({ title: 'Not Yet Assigned to a Bag', color: '#94a3b8', items: unassigned });

    container.innerHTML = groups
      .map(
        (g) => `<div class="card">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">
            <span class="dot" style="background:${escapeHtml(g.color)};width:12px;height:12px;"></span>
            <h3 style="margin:0;font-size:1rem;">${escapeHtml(g.title)} <small style="color:var(--muted)">(${g.items.length})</small></h3>
          </div>
          ${g.items.length ? g.items.map(renderItemRow).join('') : '<div style="font-size:0.84rem;color:var(--muted);">No items in this bag yet.</div>'}
        </div>`
      )
      .join('');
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

  // Group by category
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
        ${byCat[cat].map(renderItemRow).join('')}
      </div>`
    )
    .join('');
}

window.togglePack = async (itemId, checked) => {
  const t = state.currentTrip;
  const item = t.items.find((i) => i.id === itemId);
  if (!item) return;

  const payload = { is_packed: checked };
  // Auto-stamp with Active Bag when checking off (unless it's house_prep or already assigned)
  if (checked && state.activeBagId && item.stage !== 'house_prep' && !item.bag_id) {
    payload.bag_id = state.activeBagId;
  }

  // Optimistic local update
  item.is_packed = checked ? 1 : 0;
  if (payload.bag_id) {
    const b = t.bags.find((x) => x.id === payload.bag_id);
    if (b) {
      item.bag_id = b.id;
      item.bag_name = b.name;
      item.bag_type = b.bag_type;
      item.bag_color = b.color;
    }
  }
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

window.openBagPicker = (itemId) => {
  const t = state.currentTrip;
  const item = t.items.find((i) => i.id === itemId);
  if (!item) return;
  state.pickerItemId = itemId;
  document.getElementById('bagPickerItemTitle').textContent = `${item.name} (${item.person_name})`;
  const opts = document.getElementById('bagPickerOptions');
  opts.innerHTML =
    t.bags
      .map(
        (b) => `<button class="btn btn-secondary" style="justify-content:flex-start;" onclick="assignBagToItem(${itemId}, ${b.id})">
          <span class="dot" style="background:${escapeHtml(b.color)}"></span>
          <span>${escapeHtml(b.name)} <small style="color:var(--muted)">(${b.bag_type.replace('_', ' ')})</small></span>
        </button>`
      )
      .join('') +
    `<button class="btn btn-danger btn-sm" onclick="assignBagToItem(${itemId}, null)">Clear Bag Assignment</button>`;
  openModal('bagPickerModal');
};

window.assignBagToItem = async (itemId, bagId) => {
  const t = state.currentTrip;
  const payload = bagId === null ? { clear_bag: true } : { bag_id: bagId, is_packed: true };
  const updated = await api(`/api/trips/${t.id}/items/${itemId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
  closeModal('bagPickerModal');
  if (updated) {
    const item = t.items.find((i) => i.id === itemId);
    if (item) Object.assign(item, updated);
    if (updated.warning) showToast(updated.warning, true);
    renderTripDetail();
  }
};

// Add Bag Modal
document.getElementById('openAddBagBtn').addEventListener('click', () => openModal('addBagModal'));
document.getElementById('addBagForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const bag = await api(`/api/trips/${state.currentTrip.id}/bags`, {
    method: 'POST',
    body: JSON.stringify({
      name: document.getElementById('newBagName').value,
      bag_type: document.getElementById('newBagType').value,
      color: document.getElementById('newBagColor').value,
      owner_name: 'Shared',
    }),
  });
  state.currentTrip.bags.push(bag);
  state.activeBagId = bag.id;
  e.target.reset();
  closeModal('addBagModal');
  renderTripDetail();
  showToast(`Added "${bag.name}" and set as active bag!`);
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
  // Default trip dates: next Friday to Sunday
  const today = new Date();
  const s = new Date(today.getTime() + 5 * 86400000);
  const e = new Date(today.getTime() + 9 * 86400000);
  document.getElementById('tripStart').value = s.toISOString().slice(0, 10);
  document.getElementById('tripEnd').value = e.toISOString().slice(0, 10);

  await loadPeople();
  await loadTrips();
})();
