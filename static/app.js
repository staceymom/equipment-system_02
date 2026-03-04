const API_BASE = '/api';
const OFFLINE_QUEUE_KEY = 'equip_offline_scan_queue_v1';
const THEME_KEY = 'equip_theme_v1';
const UI_PREFS_KEY = 'equip_ui_prefs_v1';
const SEARCH_PREF_FIELDS = ['search-category', 'search-brand', 'search-model', 'search-asset'];
const ADD_PREF_FIELDS = ['add-category', 'add-brand', 'add-model', 'add-accessories', 'add-note'];
const ERROR_CODE_MAP = {
    UNAUTHORIZED: 'Authentication failed, please login again',
    NOT_FOUND: 'Requested resource was not found',
    CONFLICT: 'Data conflict detected, please refresh and retry',
    UNPROCESSABLE_ENTITY: 'Validation failed, please check input fields',
    INTERNAL_ERROR: 'Server error, please contact administrator'
};

let audioCtx = null;
let scanBuffer = '';
let lastKeyTime = Date.now();
let scanQueue = Promise.resolve();
let batchFlushTimer = null;
const SCAN_THRESHOLD = 50;
const SCAN_BATCH_DELAY_MS = 120;

let state = {
    token: null,
    authMode: null,
    mode: null,
    user: null,
    docId: null,
    items: [],
    activeItem: null,
    equipmentList: [],
    selectedEquipmentIds: new Set(),
    uiPrefs: {
        search: {},
        add: {}
    }
};

const MODE_LABELS = {
    BORROW: '借出',
    RETURN: '歸還',
    REPAIR_OUT: '送修',
    REPAIR_IN: '返修',
    LOST: '遺失',
    SCRAP: '報廢'
};

const ITEM_STATUS_LABELS = {
    IN_STOCK: '在庫',
    CHECKED_OUT: '已借出',
    IN_REPAIR: '維修中',
    LOST: '遺失',
    SCRAPPED: '已報廢'
};

const mainArea = document.getElementById('main-area');
const toastContainer = document.getElementById('toast-container');
const loadingOverlay = document.getElementById('loading-overlay');
const offlineBanner = document.getElementById('offline-banner');
const wedgeInput = document.getElementById('wedge-input');
const ariaLive = document.getElementById('aria-live');

function announce(message) {
    if (ariaLive) ariaLive.textContent = message;
}

function setStep(step) {
    ['login', 'mode', 'user', 'items', 'post'].forEach((name) => {
        const el = document.getElementById(`step-${name}`);
        if (el) el.classList.remove('active');
    });
    const target = document.getElementById(`step-${step}`);
    if (target) target.classList.add('active');
}

function setTheme(theme) {
    document.body.setAttribute('data-theme', theme);
    localStorage.setItem(THEME_KEY, theme);
    const btn = document.getElementById('btn-theme-toggle');
    if (btn) btn.textContent = theme === 'dark' ? '切換淺色模式' : '切換深色模式';
}

function playSound(type) {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    const oscillator = audioCtx.createOscillator();
    const gainNode = audioCtx.createGain();
    oscillator.connect(gainNode);
    gainNode.connect(audioCtx.destination);
    if (type === 'success') {
        oscillator.frequency.setValueAtTime(900, audioCtx.currentTime);
        gainNode.gain.setValueAtTime(0.08, audioCtx.currentTime);
        gainNode.gain.exponentialRampToValueAtTime(0.01, audioCtx.currentTime + 0.1);
        oscillator.start(); oscillator.stop(audioCtx.currentTime + 0.1);
    } else if (type === 'error') {
        oscillator.frequency.setValueAtTime(220, audioCtx.currentTime);
        gainNode.gain.setValueAtTime(0.12, audioCtx.currentTime);
        gainNode.gain.exponentialRampToValueAtTime(0.01, audioCtx.currentTime + 0.2);
        oscillator.start(); oscillator.stop(audioCtx.currentTime + 0.2);
    }
}

function hapticFeedback(type) {
    if (!navigator.vibrate) return;
    if (type === 'success') navigator.vibrate(40);
    if (type === 'error') navigator.vibrate([90, 40, 90]);
}

function setModeStatus(text) {
    const modeStatusEl = document.getElementById('mode-status');
    if (modeStatusEl) modeStatusEl.textContent = text;
}

function isUserTypingElement(el) {
    if (!el || el.id === 'wedge-input') return false;
    const tag = el.tagName;
    if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (tag !== 'INPUT') return false;
    const type = (el.type || '').toLowerCase();
    return ['text', 'search', 'number', 'email', 'password', 'url', 'tel'].includes(type);
}

function keepScannerFocus(force = false) {
    if (!wedgeInput) return;
    const active = document.activeElement;
    if (!force && isUserTypingElement(active)) return;
    wedgeInput.focus({ preventScroll: true });
}

function normalizeScannedCode(code) {
    return String(code || '').trim().toUpperCase();
}

function requiresUserForMode(mode) {
    return ['BORROW', 'REPAIR_OUT', 'REPAIR_IN', 'LOST', 'RETURN'].includes(mode);
}

function shouldShowConditionSection() {
    return ['RETURN', 'REPAIR_OUT', 'REPAIR_IN', 'LOST'].includes(state.mode);
}

function updateNetworkStatus(isOnline) {
    offlineBanner.classList.toggle('hidden', isOnline);
    const networkStatus = document.getElementById('network-status');
    const networkText = document.getElementById('network-text');
    if (networkStatus) {
        networkStatus.className = `status-value network-status ${isOnline ? 'online' : 'offline'}`;
    }
    if (networkText) {
        networkText.textContent = isOnline ? '已連線' : '離線';
    }
}

function getUiPrefsDefault() {
    return { search: {}, add: {} };
}

function loadUiPrefs() {
    const fallback = getUiPrefsDefault();
    try {
        const raw = localStorage.getItem(UI_PREFS_KEY);
        if (!raw) {
            state.uiPrefs = fallback;
            return;
        }
        const parsed = JSON.parse(raw);
        state.uiPrefs = {
            search: parsed?.search && typeof parsed.search === 'object' ? parsed.search : {},
            add: parsed?.add && typeof parsed.add === 'object' ? parsed.add : {}
        };
    } catch (_) {
        state.uiPrefs = fallback;
    }
}

function persistUiPrefs() {
    try {
        localStorage.setItem(UI_PREFS_KEY, JSON.stringify(state.uiPrefs));
    } catch (_) {
        // Ignore quota/security errors.
    }
}

function persistFieldPrefs(section, fieldIds) {
    if (!state.uiPrefs || typeof state.uiPrefs !== 'object') state.uiPrefs = getUiPrefsDefault();
    if (!state.uiPrefs[section] || typeof state.uiPrefs[section] !== 'object') state.uiPrefs[section] = {};

    fieldIds.forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        state.uiPrefs[section][id] = el.value ?? '';
    });
    persistUiPrefs();
}

function restoreFieldPrefs(section, fieldIds) {
    if (!state.uiPrefs || typeof state.uiPrefs !== 'object') return;
    const sectionPrefs = state.uiPrefs[section];
    if (!sectionPrefs || typeof sectionPrefs !== 'object') return;

    fieldIds.forEach((id) => {
        const el = document.getElementById(id);
        if (!el || !(id in sectionPrefs)) return;
        el.value = sectionPrefs[id];
    });
}

function bindFieldPrefs(section, fieldIds) {
    fieldIds.forEach((id) => {
        const el = document.getElementById(id);
        if (!el || el.dataset.prefBound === '1') return;
        const handler = () => persistFieldPrefs(section, fieldIds);
        el.addEventListener('input', handler);
        el.addEventListener('change', handler);
        el.dataset.prefBound = '1';
    });
}

function initializeUiPreferences() {
    loadUiPrefs();
    restoreFieldPrefs('search', SEARCH_PREF_FIELDS);
    restoreFieldPrefs('add', ADD_PREF_FIELDS);
    bindFieldPrefs('search', SEARCH_PREF_FIELDS);
    bindFieldPrefs('add', ADD_PREF_FIELDS);
}

function bindEquipmentSearchSubmitOnEnter() {
    ['search-brand', 'search-model', 'search-asset'].forEach((id) => {
        const el = document.getElementById(id);
        if (!el || el.dataset.enterSearchBound === '1') return;
        el.addEventListener('keydown', (event) => {
            if (event.key !== 'Enter') return;
            event.preventDefault();
            void loadEquipmentList();
        });
        el.dataset.enterSearchBound = '1';
    });
}

function isScreenActive(screenId) {
    const el = document.getElementById(screenId);
    return Boolean(el && el.classList.contains('active'));
}

function updateBatchSelectedCount() {
    const countEl = document.getElementById('batch-selected-count');
    if (countEl) countEl.textContent = `已選取 ${state.selectedEquipmentIds.size} 項`;
}

function syncSelectedEquipmentIdsWithCurrentList() {
    const validIds = new Set(state.equipmentList.map((row) => row.id));
    state.selectedEquipmentIds.forEach((id) => {
        if (!validIds.has(id)) state.selectedEquipmentIds.delete(id);
    });
    updateBatchSelectedCount();
}

function getSelectedEquipmentItems() {
    if (!state.selectedEquipmentIds.size) return [];
    return state.equipmentList.filter((item) => state.selectedEquipmentIds.has(item.id));
}

async function copyTextToClipboard(text) {
    if (navigator.clipboard?.writeText && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return;
    }
    const helper = document.createElement('textarea');
    helper.value = text;
    helper.setAttribute('readonly', '');
    helper.style.position = 'fixed';
    helper.style.opacity = '0';
    document.body.appendChild(helper);
    helper.select();
    const ok = document.execCommand('copy');
    helper.remove();
    if (!ok) throw new Error('copy_failed');
}

window.openHotkeyGuide = () => {
    const modal = document.getElementById('hotkey-modal');
    if (!modal) return;
    modal.classList.remove('hidden');
};

window.closeHotkeyGuide = () => {
    const modal = document.getElementById('hotkey-modal');
    if (!modal) return;
    modal.classList.add('hidden');
    setTimeout(() => keepScannerFocus(), 0);
};

window.toggleEquipmentSelection = (itemId, checked) => {
    const id = Number(itemId);
    if (!Number.isFinite(id)) return;
    if (checked) state.selectedEquipmentIds.add(id);
    else state.selectedEquipmentIds.delete(id);
    updateBatchSelectedCount();
};

window.toggleSelectAllEquipment = (selectAll) => {
    if (!state.equipmentList.length) {
        state.selectedEquipmentIds.clear();
        updateBatchSelectedCount();
        return;
    }
    if (selectAll) {
        state.equipmentList.forEach((item) => state.selectedEquipmentIds.add(item.id));
    } else {
        state.selectedEquipmentIds.clear();
    }
    document.querySelectorAll('.equipment-select-checkbox').forEach((checkbox) => {
        checkbox.checked = Boolean(selectAll);
    });
    updateBatchSelectedCount();
};

window.copySelectedEquipment = async () => {
    const selected = getSelectedEquipmentItems();
    if (!selected.length) {
        showToast('請先選取要複製的設備', 'info');
        return;
    }
    const payload = selected.map((item) => item.asset_no || `${item.name} (ID:${item.id})`).join('\n');
    try {
        await copyTextToClipboard(payload);
        showToast(`已複製 ${selected.length} 筆資料`, 'success');
    } catch (_) {
        showToast('複製失敗，請確認瀏覽器剪貼簿權限', 'error');
    }
};

window.exportSelectedEquipment = () => {
    const selected = getSelectedEquipmentItems();
    if (!selected.length) {
        showToast('請先選取要匯出的設備', 'info');
        return;
    }
    const blob = new Blob([JSON.stringify(selected, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const a = document.createElement('a');
    a.href = url;
    a.download = `equipment-selected-${stamp}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(`已匯出 ${selected.length} 筆資料`, 'success');
};

async function tryAutoSsoSession() {
    if (state.token || state.authMode === 'sso') return false;
    try {
        const identity = await apiCall('/auth/whoami', 'GET');
        state.authMode = 'sso';
        const displayName = identity?.user?.name || 'SSO 使用者';
        const provider = identity?.provider || 'sso';
        document.getElementById('admin-status').textContent = `👤 ${displayName} (${provider})`;
        document.getElementById('btn-logout').classList.remove('hidden');
        document.getElementById('sidebar-nav').style.display = 'flex';
        switchScreen('screen-mode');
        showToast('已透過 SSO 自動登入', 'success');
        return true;
    } catch (_) {
        return false;
    }
}

function showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    const content = document.createElement('span');
    content.textContent = String(message || '');
    toast.appendChild(content);
    toastContainer.appendChild(toast);
    announce(message);
    setTimeout(() => {
        toast.style.animation = 'fadeOut 0.3s forwards';
        setTimeout(() => toast.remove(), 300);
    }, 3200);
}

function parseErrorMessage(payload) {
    const detail = payload?.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    const detailObj = detail && typeof detail === 'object' ? detail : {};
    const code = detailObj.code || payload.code || 'INTERNAL_ERROR';
    const mapped = ERROR_CODE_MAP[code];
    return detailObj.message || payload.message || mapped || '未知錯誤';
}

async function apiCall(endpoint, method = 'GET', body = null) {
    if (!navigator.onLine) throw new Error('目前離線，請先恢復網路後再操作');
    const headers = { 'Content-Type': 'application/json' };
    if (state.token && state.authMode !== 'sso') headers.Authorization = `Bearer ${state.token}`;
    const config = { method, headers };
    if (body) config.body = JSON.stringify(body);
    const res = await fetch(`${API_BASE}${endpoint}`, config);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(parseErrorMessage(data));
    return data;
}

async function apiCallWithRetry(endpoint, method = 'GET', body = null, retries = 2) {
    let lastError = null;
    for (let i = 0; i <= retries; i += 1) {
        try {
            return await apiCall(endpoint, method, body);
        } catch (err) {
            lastError = err;
            if (i === retries) break;
            await new Promise((resolve) => setTimeout(resolve, 200 * (2 ** i)));
        }
    }
    throw lastError;
}

function setLoading(isLoading) {
    loadingOverlay.classList.toggle('hidden', !isLoading);
}

function switchScreen(id) {
    document.querySelectorAll('.screen').forEach((s) => {
        s.classList.remove('active');
        s.style.display = 'none';
    });
    const target = document.getElementById(id);
    if (target) {
        target.classList.add('active');
        target.style.display = 'flex';
    }
    if (id === 'screen-login') setStep('login');
    if (id === 'screen-mode') setStep('mode');
    if (id === 'screen-user') setStep('user');
    if (id === 'screen-items') setStep('items');
    if (id !== 'screen-item-list') hideEquipmentDetail();
    setTimeout(() => keepScannerFocus(), 0);
}

function flashScreen(type) {
    const cls = type === 'success' ? 'flash-success' : 'flash-error';
    mainArea.classList.add(cls);
    setTimeout(() => mainArea.classList.remove(cls), 180);
}

function persistOfflineScan(payload) {
    if (!state.docId) return;
    const queue = JSON.parse(localStorage.getItem(OFFLINE_QUEUE_KEY) || '[]');
    queue.push({ doc_id: state.docId, payload });
    localStorage.setItem(OFFLINE_QUEUE_KEY, JSON.stringify(queue));
}

async function replayOfflineQueue() {
    if (!navigator.onLine || !state.docId) return;
    const queue = JSON.parse(localStorage.getItem(OFFLINE_QUEUE_KEY) || '[]');
    if (!queue.length) return;
    const remain = [];
    for (const record of queue) {
        if (!record || typeof record !== 'object' || !record.payload || !record.doc_id) {
            continue;
        }
        if (record.doc_id !== state.docId) {
            remain.push(record);
            continue;
        }
        try {
            await apiCallWithRetry(`/documents/${state.docId}/lines/scan`, 'POST', record.payload, 1);
        } catch (_) {
            remain.push(record);
        }
    }
    localStorage.setItem(OFFLINE_QUEUE_KEY, JSON.stringify(remain));
    if (!remain.length) showToast('離線資料已同步完成', 'success');
}

async function handleItemScan(barcode) {
    const item = await apiCallWithRetry(`/items/by-identifier/${barcode}`);
    const payload = { item_id: item.id, condition_snapshot: '正常', note: '', accessory_checks: [] };
    let docRes;
    try {
        docRes = await apiCallWithRetry(`/documents/${state.docId}/lines/scan`, 'POST', payload);
    } catch (error) {
        if (!navigator.onLine) {
            persistOfflineScan(payload);
            showToast('目前離線，掃描已暫存，連線後會自動送出', 'info');
            return;
        }
        throw error;
    }

    const line = docRes.lines.find((l) => l.item_id === item.id);
    if (line) {
        item._line_id = line.id;
        item._condition_snapshot = line.condition_snapshot || '正常';
        item._note = line.note || '';
        item._accessory_checks = {};
        (line.accessory_checks || []).forEach((ac) => {
            item._accessory_checks[ac.accessory_name] = ac.qty_missing;
        });
    }
    if (!state.items.some((i) => i.id === item.id)) state.items.push(item);
    state.activeItem = item;
    updateUI();
}

async function processScan(barcode) {
    const isAuthenticated = Boolean(state.token) || state.authMode === 'sso';
    if (!isAuthenticated) {
        try {
            setLoading(true);
            const res = await apiCall(`/auth/scan-admin?employee_code=${barcode}`, 'POST');
            state.token = res.access_token;
            state.authMode = 'token';
            document.getElementById('admin-status').textContent = '👤 管理員（已登入）';
            document.getElementById('btn-logout').classList.remove('hidden');
            document.getElementById('sidebar-nav').style.display = 'flex';
            switchScreen('screen-mode');
            playSound('success');
            announce('管理員登入成功');
        } catch (err) {
            showToast(err.message, 'error');
            playSound('error');
            hapticFeedback('error');
            flashScreen('error');
        } finally {
            setLoading(false);
        }
        return;
    }

    if (!state.mode) {
        showToast('請先選擇作業模式', 'error');
        return;
    }

    if (requiresUserForMode(state.mode) && !state.user) {
        try {
            setLoading(true);
            const user = await apiCallWithRetry(`/users/by-code/${barcode}`);
            state.user = user;
            const doc = await apiCallWithRetry('/documents', 'POST', { user_id: user.id, doc_type: state.mode });
            state.docId = doc.id;
            setModeStatus(`${MODE_LABELS[state.mode] || state.mode} - ${user.name}`);
            document.getElementById('instruction').textContent = `對象: ${user.name}，請繼續掃描設備條碼...`;
            switchScreen('screen-items');
            updateUI();
        } catch (err) {
            showToast(err.message, 'error');
            playSound('error');
        } finally {
            setLoading(false);
        }
        return;
    }

    if (state.mode === 'SCRAP' && !state.docId) {
        try {
            const doc = await apiCallWithRetry('/documents', 'POST', { user_id: null, doc_type: 'SCRAP' });
            state.docId = doc.id;
        } catch (err) {
            showToast(err.message, 'error');
            return;
        }
    }

    if (state.docId) {
        try {
            await handleItemScan(barcode);
            playSound('success');
            hapticFeedback('success');
            flashScreen('success');
        } catch (err) {
            showToast(err.message, 'error');
            playSound('error');
        }
    }
}

function queueScannedCode(code) {
    const normalized = normalizeScannedCode(code);
    if (!normalized) return;
    scanQueue = scanQueue
        .then(() => processScan(normalized))
        .catch((err) => {
            if (err?.message) showToast(err.message, 'error');
        });
}

function flushScanBuffer() {
    if (batchFlushTimer) clearTimeout(batchFlushTimer);
    batchFlushTimer = setTimeout(() => {
        if (scanBuffer.length >= 3) queueScannedCode(scanBuffer.trim());
        scanBuffer = '';
    }, SCAN_BATCH_DELAY_MS);
}

window.addEventListener('keydown', async (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    if (isUserTypingElement(document.activeElement)) return;
    const now = Date.now();
    if (now - lastKeyTime > SCAN_THRESHOLD) scanBuffer = '';
    lastKeyTime = now;
    if (e.key === 'Enter') {
        e.preventDefault();
        if (scanBuffer.length >= 3) queueScannedCode(scanBuffer.trim());
        scanBuffer = '';
        return;
    }
    if (e.key.length === 1) {
        scanBuffer += e.key;
        flushScanBuffer();
    }
}, true);

window.addEventListener('online', async () => {
    updateNetworkStatus(true);
    showToast('網路已恢復，已嘗試同步離線資料', 'success');
    await replayOfflineQueue();
});

window.addEventListener('offline', () => {
    updateNetworkStatus(false);
    showToast('網路中斷，掃描將暫存並於連線後送出', 'error');
});

document.querySelectorAll('.mode-card').forEach((card) => {
    card.addEventListener('click', () => {
        state.mode = card.dataset.mode;
        state.user = null;
        state.docId = null;
        state.items = [];
        state.activeItem = null;
        setModeStatus(MODE_LABELS[state.mode] || state.mode);
        if (state.mode === 'SCRAP') {
            document.getElementById('instruction').textContent = '請掃描要報廢的設備，完成後入帳。';
            switchScreen('screen-items');
            updateUI();
        } else {
            const label = state.mode === 'RETURN' ? '歸還對象' : '借用人/維修對象';
            document.getElementById('user-instruction').textContent = `請先掃描${label}識別碼`;
            switchScreen('screen-user');
        }
    });
});

document.getElementById('btn-cancel-user').addEventListener('click', resetSession);
document.getElementById('btn-post-document').addEventListener('click', postDocument);
document.getElementById('btn-void-document').addEventListener('click', voidDocument);
document.getElementById('btn-theme-toggle').addEventListener('click', () => {
    const theme = document.body.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    setTheme(theme);
});
document.getElementById('btn-logout').addEventListener('click', () => {
    const wasSso = state.authMode === 'sso';
    state.token = null;
    state.authMode = null;
    document.getElementById('admin-status').textContent = '未登入';
    document.getElementById('btn-logout').classList.add('hidden');
    document.getElementById('sidebar-nav').style.display = 'none';
    resetSession();
    switchScreen('screen-login');
    if (wasSso) showToast('已登出本系統；若需完全登出 SSO 請至 IdP 登出', 'info');
});

function updateUI() {
    const listEl = document.getElementById('list-items');
    const emptyEl = document.getElementById('list-empty');
    const countEl = document.getElementById('scan-count');
    const btnPost = document.getElementById('btn-post-document');
    listEl.innerHTML = '';
    countEl.textContent = state.items.length;
    if (!state.items.length) {
        listEl.classList.add('hidden');
        emptyEl.classList.remove('hidden');
        btnPost.disabled = true;
    } else {
        listEl.classList.remove('hidden');
        emptyEl.classList.add('hidden');
        btnPost.disabled = false;
        state.items.slice().reverse().forEach((it) => {
            const li = document.createElement('li');
            li.className = `list-item ${state.activeItem && state.activeItem.id === it.id ? 'active' : ''}`;
            li.innerHTML = `
                <div class="li-info" onclick="selectItem(${it.id})" role="button" tabindex="0" aria-label="選取 ${it.name}">
                    <strong>${it.name}</strong>
                    <small>${it.asset_no || '無財編'}</small>
                </div>
                <button class="btn-remove" onclick="removeItem(${it._line_id}, ${it.id}); event.stopPropagation();" aria-label="移除 ${it.name}">✕</button>`;
            listEl.appendChild(li);
        });
    }

    const emptyState = document.getElementById('item-empty-state');
    const detailView = document.getElementById('item-detail-view');
    if (!state.activeItem) {
        emptyState.classList.remove('hidden');
        detailView.classList.add('hidden');
        return;
    }
    emptyState.classList.add('hidden');
    detailView.classList.remove('hidden');
    document.getElementById('item-name').textContent = state.activeItem.name;
    document.getElementById('item-status').textContent = ITEM_STATUS_LABELS[state.activeItem.status] || state.activeItem.status;
    document.getElementById('item-brand-model').textContent = `${state.activeItem.brand || ''} ${state.activeItem.model || ''}`;
    document.getElementById('item-asset-no').textContent = state.activeItem.asset_no || 'N/A';

    const conditionContainer = document.getElementById('condition-container');
    conditionContainer.classList.toggle('hidden', !shouldShowConditionSection());

    const conditionRadios = document.getElementsByName('item_condition');
    conditionRadios.forEach((r) => { r.checked = (r.value === (state.activeItem._condition_snapshot || '正常')); });
    document.getElementById('item-note').value = state.activeItem._note || '';

    const accContainer = document.getElementById('accessory-check-container');
    const accList = document.getElementById('accessory-list-inputs');
    accList.innerHTML = '';
    if (!state.activeItem.accessory_templates?.length) {
        accContainer.classList.add('hidden');
        return;
    }
    accContainer.classList.remove('hidden');
    const accessoryState = state.activeItem._accessory_checks || {};
    state.activeItem.accessory_templates.forEach((acc) => {
        const existingQty = Number.isInteger(accessoryState[acc.name]) ? accessoryState[acc.name] : 0;
        const row = document.createElement('div');
        row.className = 'acc-item';
        row.innerHTML = `
            <div><span class="acc-name">${acc.name}</span><span class="acc-expected">(應有: ${acc.qty_expected})</span></div>
            <div class="number-input-group">
                <button class="number-btn minus" tabindex="-1" onclick="updateAcc('${acc.name}', -1, ${acc.qty_expected})">-</button>
                <input type="number" class="number-val" id="acc-val-${acc.name}" value="${existingQty}" min="0" max="${acc.qty_expected}" readonly>
                <button class="number-btn plus" tabindex="-1" onclick="updateAcc('${acc.name}', 1, ${acc.qty_expected})">+</button>
            </div>`;
        accList.appendChild(row);
    });
}

window.selectItem = (id) => {
    state.activeItem = state.items.find((i) => i.id === id);
    updateUI();
};

window.removeItem = async (lineId, itemId) => {
    if (!state.docId) return;
    if (!lineId) {
        showToast('找不到此項目的明細資料', 'error');
        return;
    }
    try {
        setLoading(true);
        await apiCallWithRetry(`/documents/${state.docId}/lines/${lineId}`, 'DELETE');
        state.items = state.items.filter((i) => i.id !== itemId);
        if (state.activeItem && state.activeItem.id === itemId) {
            state.activeItem = state.items.length ? state.items[state.items.length - 1] : null;
        }
        updateUI();
    } catch (err) {
        showToast(err.message, 'error');
    } finally {
        setLoading(false);
    }
};

let accUpdateTimeout = null;
window.updateAcc = (name, change, max) => {
    const input = document.getElementById(`acc-val-${name}`);
    if (!input || !state.activeItem) return;
    let val = parseInt(input.value, 10) + change;
    val = Math.max(0, Math.min(max, val));
    input.value = val;
    state.activeItem._accessory_checks = state.activeItem._accessory_checks || {};
    state.activeItem._accessory_checks[name] = val;
    const lineId = state.activeItem._line_id;
    clearTimeout(accUpdateTimeout);
    accUpdateTimeout = setTimeout(async () => {
        if (!state.docId || !lineId) return;
        try {
            await apiCallWithRetry(`/documents/${state.docId}/lines/${lineId}/accessories`, 'POST', {
                accessory_name: name,
                qty_missing: val,
                note: ''
            });
        } catch (e) {
            showToast('配件狀態同步失敗', 'error');
        }
    }, 450);
};

let conditionUpdateTimeout = null;
window.updateConditionNote = () => {
    if (!state.activeItem || !state.docId) return;
    const condition = document.querySelector('input[name="item_condition"]:checked').value;
    const note = document.getElementById('item-note').value;
    state.activeItem._condition_snapshot = condition;
    state.activeItem._note = note;
    const lineId = state.activeItem._line_id;
    clearTimeout(conditionUpdateTimeout);
    conditionUpdateTimeout = setTimeout(async () => {
        if (!lineId) return;
        try {
            await apiCallWithRetry(`/documents/${state.docId}/lines/${lineId}`, 'PUT', { condition_snapshot: condition, note });
        } catch (_) {
            showToast('狀況與備註同步失敗', 'error');
        }
    }, 450);
};

function uuidv4() {
    return '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, (c) =>
        (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16));
}

async function postDocument() {
    if (!state.docId || !state.items.length) return;
    try {
        setLoading(true);
        await apiCallWithRetry(`/documents/${state.docId}/post`, 'POST', { client_request_id: uuidv4() });
        setStep('post');
        showToast('單據入帳成功', 'success');
        resetSession();
    } catch (err) {
        showToast(`入帳失敗: ${err.message}`, 'error');
    } finally {
        setLoading(false);
    }
}

async function voidDocument() {
    if (!state.docId) return resetSession();
    if (!confirm('確定要作廢目前這張單據嗎？')) return;
    try {
        setLoading(true);
        await apiCallWithRetry(`/documents/${state.docId}/void`, 'POST');
        showToast('單據已作廢', 'info');
        resetSession();
    } catch (err) {
        showToast(err.message, 'error');
    } finally {
        setLoading(false);
    }
}

function resetSession() {
    state.mode = null;
    state.user = null;
    state.docId = null;
    state.items = [];
    state.activeItem = null;
    scanBuffer = '';
    setModeStatus('待命');
    switchScreen('screen-mode');
}

window.submitManualInput = async (inputId) => {
    const inputEl = document.getElementById(inputId);
    const val = inputEl.value.trim();
    if (!val) return;
    inputEl.value = '';
    queueScannedCode(val);
    keepScannerFocus(true);
};

document.querySelectorAll('.manual-input-group input').forEach((input) => {
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            submitManualInput(input.id);
        }
    });
});

window.switchNav = (screenId) => {
    if (!state.token && state.authMode !== 'sso') {
        switchScreen('screen-login');
        return;
    }
    document.querySelectorAll('.nav-btn').forEach((btn) => {
        btn.classList.toggle('active', btn.getAttribute('onclick').includes(screenId));
    });
    switchScreen(screenId);
    if (screenId === 'screen-item-list') loadEquipmentList();
    if (screenId === 'screen-events') loadEventTimeline();
};

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

window.hideEquipmentDetail = () => {
    const panel = document.getElementById('equipment-detail-panel');
    const content = document.getElementById('equipment-detail-content');
    if (content) content.innerHTML = '';
    if (panel) panel.classList.add('hidden');
};

function getPrimaryIdentifier(item) {
    const identifiers = item?.identifiers || [];
    if (!identifiers.length) return null;
    return identifiers.find((ident) => ident.is_primary) || identifiers[0];
}

function formatAccessoryTemplatesForInput(templates) {
    if (!Array.isArray(templates) || !templates.length) return '';
    return templates
        .map((acc) => `${acc.name}*${acc.qty_expected}`)
        .join(', ');
}

window.viewEquipmentDetail = (itemId) => {
    const item = state.equipmentList.find((row) => row.id === itemId);
    if (!item) {
        showToast('找不到該設備資料', 'error');
        return;
    }
    const panel = document.getElementById('equipment-detail-panel');
    const content = document.getElementById('equipment-detail-content');
    if (!panel || !content) return;

    const primaryIdentifier = getPrimaryIdentifier(item);
    const statusLabel = ITEM_STATUS_LABELS[item.status] || item.status;
    const accessoryInputValue = formatAccessoryTemplatesForInput(item.accessory_templates);

    content.innerHTML = `
        <div style="grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: 0.75rem; margin-bottom: 0.25rem;">
            <span class="badge" style="display:inline-flex;">ID: ${item.id}</span>
            <span class="badge" style="display:inline-flex;">狀態: ${escapeHtml(statusLabel)}</span>
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">名稱 *</div>
            <input id="detail-name" class="form-input" type="text" value="${escapeHtml(item.name || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">分類 *</div>
            <select id="detail-category" class="form-input" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
                <option value="EQUIP" ${item.category === 'EQUIP' ? 'selected' : ''}>設備</option>
                <option value="BOOK" ${item.category === 'BOOK' ? 'selected' : ''}>書籍</option>
                <option value="SPECIMEN" ${item.category === 'SPECIMEN' ? 'selected' : ''}>標本</option>
            </select>
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">財產編號</div>
            <input id="detail-asset" class="form-input" type="text" value="${escapeHtml(item.asset_no || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">品牌</div>
            <input id="detail-brand" class="form-input" type="text" value="${escapeHtml(item.brand || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">型號</div>
            <input id="detail-model" class="form-input" type="text" value="${escapeHtml(item.model || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">機身序號</div>
            <input id="detail-serial" class="form-input" type="text" value="${escapeHtml(item.serial_no || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">位置</div>
            <input id="detail-location" class="form-input" type="text" value="${escapeHtml(item.location || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div>
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">主要識別碼 *</div>
            <input id="detail-primary-identifier" class="form-input" type="text" value="${escapeHtml(primaryIdentifier?.value || '')}" style="width: 100%; margin-top: 0.2rem; padding: 0.5rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300);">
        </div>
        <div style="grid-column: 1 / -1;">
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">配件（格式：充電器*1, 電池*2）</div>
            <textarea id="detail-accessories" class="form-input" rows="3" style="width: 100%; margin-top: 0.2rem; padding: 0.75rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300); resize: vertical;">${escapeHtml(accessoryInputValue)}</textarea>
        </div>
        <div style="grid-column: 1 / -1;">
            <div style="font-size: 0.8rem; color: var(--color-gray-500);">備註</div>
            <textarea id="detail-note" class="form-input" rows="3" style="width: 100%; margin-top: 0.2rem; padding: 0.75rem; border-radius: var(--radius-md); border: 1px solid var(--color-gray-300); resize: vertical;">${escapeHtml(item.note || '')}</textarea>
        </div>
        <div style="grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 0.5rem;">
            <button class="btn btn-secondary" onclick="viewEquipmentDetail(${item.id})">重設</button>
            <button class="btn btn-success" onclick="saveEquipmentDetail(${item.id})">儲存變更</button>
        </div>`;

    panel.classList.remove('hidden');
};

window.saveEquipmentDetail = async (itemId) => {
    const item = state.equipmentList.find((row) => row.id === itemId);
    if (!item) {
        showToast('找不到該設備資料', 'error');
        return;
    }

    const name = document.getElementById('detail-name')?.value.trim() || '';
    const category = document.getElementById('detail-category')?.value || '';
    const assetNo = document.getElementById('detail-asset')?.value.trim() || '';
    const brand = document.getElementById('detail-brand')?.value.trim() || '';
    const model = document.getElementById('detail-model')?.value.trim() || '';
    const serialNo = document.getElementById('detail-serial')?.value.trim() || '';
    const location = document.getElementById('detail-location')?.value.trim() || '';
    const note = document.getElementById('detail-note')?.value.trim() || '';
    const primaryIdentifierInput = document.getElementById('detail-primary-identifier')?.value || '';
    const primaryIdentifier = normalizeScannedCode(primaryIdentifierInput);
    const accessoriesRaw = document.getElementById('detail-accessories')?.value || '';

    if (!name) return showToast('名稱不可為空', 'error');
    if (!category) return showToast('分類不可為空', 'error');
    if (!primaryIdentifier) return showToast('主要識別碼不可為空', 'error');

    let accessoryTemplates = [];
    try {
        accessoryTemplates = parseAccessoryTemplates(accessoriesRaw);
    } catch (e) {
        return showToast(e.message, 'error');
    }

    const payload = {
        category,
        name,
        asset_no: assetNo || null,
        brand: brand || null,
        model: model || null,
        serial_no: serialNo || null,
        location: location || null,
        note: note || null,
        accessory_templates: accessoryTemplates
    };

    const currentPrimaryIdentifier = normalizeScannedCode(getPrimaryIdentifier(item)?.value || '');
    if (primaryIdentifier !== currentPrimaryIdentifier || !(item.identifiers || []).length) {
        const existingIdentifiers = Array.isArray(item.identifiers) ? item.identifiers : [];
        const fallbackType = existingIdentifiers[0]?.type || 'QR';
        const primaryIndex = existingIdentifiers.findIndex((ident) => ident.is_primary);
        const primaryTargetIndex = primaryIndex >= 0 ? primaryIndex : 0;
        const prepared = (existingIdentifiers.length ? existingIdentifiers : [{ type: fallbackType, value: primaryIdentifier, is_primary: true }])
            .map((ident, idx) => ({
                type: ident.type || fallbackType,
                value: idx === primaryTargetIndex ? primaryIdentifier : normalizeScannedCode(ident.value || ''),
                is_primary: idx === primaryTargetIndex
            }));
        const deduped = [];
        const seen = new Set();
        prepared.forEach((ident) => {
            if (!ident.value || seen.has(ident.value)) return;
            seen.add(ident.value);
            deduped.push(ident);
        });
        if (!deduped.length) {
            deduped.push({ type: fallbackType, value: primaryIdentifier, is_primary: true });
        }
        if (!deduped.some((ident) => ident.is_primary)) {
            deduped[0].is_primary = true;
            deduped[0].value = primaryIdentifier;
        }
        payload.identifiers = deduped;
    }

    try {
        setLoading(true);
        const updated = await apiCallWithRetry(`/items/${itemId}`, 'PUT', payload);
        const idx = state.equipmentList.findIndex((row) => row.id === itemId);
        if (idx >= 0) state.equipmentList[idx] = updated;
        showToast('設備內容已更新', 'success');
        await loadEquipmentList();
        viewEquipmentDetail(itemId);
    } catch (e) {
        showToast(`更新失敗: ${e.message}`, 'error');
    } finally {
        setLoading(false);
    }
};
window.loadEquipmentList = async () => {
    if (!state.token && state.authMode !== 'sso') return;
    const category = document.getElementById('search-category').value;
    const brand = document.getElementById('search-brand').value;
    const model = document.getElementById('search-model').value;
    const asset = document.getElementById('search-asset').value;
    persistFieldPrefs('search', SEARCH_PREF_FIELDS);
    const query = new URLSearchParams();
    if (category) query.append('category', category);
    if (brand) query.append('brand', brand);
    if (model) query.append('model', model);
    if (asset) query.append('asset_no', asset);
    try {
        setLoading(true);
        const items = await apiCallWithRetry(`/items?${query.toString()}`);
        state.equipmentList = items;
        syncSelectedEquipmentIdsWithCurrentList();
        hideEquipmentDetail();
        const tbody = document.getElementById('equipment-list-body');
        tbody.innerHTML = '';
        if (!items.length) {
            tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--color-gray-500);">查無設備</td></tr>';
            return;
        }
        items.forEach((item) => {
            const brandModel = `${item.brand || ''} ${item.model || ''}`.trim();
            const statusClass = item.status === 'IN_STOCK' ? 'bg-green-100 text-green-600' : 'bg-gray-200 text-gray-600';
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td style="text-align: center;">
                    <input
                        type="checkbox"
                        class="equipment-select-checkbox"
                        aria-label="選取 ${escapeHtml(item.name || '')}"
                        ${state.selectedEquipmentIds.has(item.id) ? 'checked' : ''}
                        onchange="toggleEquipmentSelection(${item.id}, this.checked)">
                </td>
                <td style="font-family: monospace;">${item.asset_no || '-'}</td>
                <td style="font-weight: 500;">${item.name}</td>
                <td><span class="badge" style="display:inline-block">${item.category || '-'}</span></td>
                <td><span style="color: var(--color-gray-500); font-size: 0.85rem;">${brandModel || '-'}</span></td>
                <td><span class="badge ${statusClass}" style="display:inline-block">${ITEM_STATUS_LABELS[item.status] || item.status}</span></td>
                <td style="text-align: right;"><button class="btn btn-secondary" onclick="viewEquipmentDetail(${item.id})">內容</button></td>`;
            tbody.appendChild(tr);
        });
        updateBatchSelectedCount();
    } catch (e) {
        state.equipmentList = [];
        syncSelectedEquipmentIdsWithCurrentList();
        hideEquipmentDetail();
        showToast(`無法載入設備清單: ${e.message}`, 'error');
    } finally {
        setLoading(false);
    }
};

window.loadEventTimeline = async () => {
    if (!state.token && state.authMode !== 'sso') return;
    const identifier = (document.getElementById('event-identifier')?.value || '').trim();
    const tbody = document.getElementById('event-list-body');
    if (!tbody) return;
    try {
        setLoading(true);
        let itemId = null;
        if (identifier) {
            const item = await apiCallWithRetry(`/items/by-identifier/${identifier}`);
            itemId = item.id;
        }
        const path = itemId ? `/items/${itemId}/events?limit=50` : '/reports/audit?limit=50';
        const rows = await apiCallWithRetry(path);
        tbody.innerHTML = '';
        const events = Array.isArray(rows) ? rows : (rows.events || []);
        if (!events.length) {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color: var(--color-gray-500);">沒有事件資料</td></tr>';
            return;
        }
        events.forEach((ev) => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td>${new Date(ev.occurred_at).toLocaleString('zh-TW')}</td>
                <td>${ev.item_id}</td>
                <td>${ev.from_status || '-'}</td>
                <td>${ev.to_status}</td>
                <td>${ev.admin_id}</td>
                <td>${ev.note || '-'}</td>`;
            tbody.appendChild(tr);
        });
    } catch (e) {
        showToast(`載入事件失敗: ${e.message}`, 'error');
    } finally {
        setLoading(false);
    }
};

function parseAccessoryTemplates(raw) {
    if (!raw || !raw.trim()) return [];
    const templatesByName = new Map();
    const entries = raw
        .split(/[\n,\uFF0C;\uFF1B]/)
        .map((part) => part.trim())
        .filter(Boolean);

    for (const entry of entries) {
        const matched = entry.match(/^(.+?)(?:\s*[*xX\uFF0A]\s*(\d+))?$/);
        if (!matched) throw new Error(`配件格式錯誤: ${entry}`);

        const name = (matched[1] || '').trim();
        const qtyExpected = matched[2] ? Number.parseInt(matched[2], 10) : 1;
        if (!name) throw new Error(`配件名稱不可為空: ${entry}`);
        if (!Number.isInteger(qtyExpected) || qtyExpected < 1 || qtyExpected > 1000) {
            throw new Error(`配件數量必須是 1-1000: ${entry}`);
        }

        const existing = templatesByName.get(name);
        if (existing) {
            existing.qty_expected += qtyExpected;
        } else {
            templatesByName.set(name, { name, qty_expected: qtyExpected });
        }
    }

    return Array.from(templatesByName.values());
}

window.submitAddEquipment = async () => {
    if (!state.token && state.authMode !== 'sso') return showToast('請先登入管理員', 'error');
    const name = document.getElementById('add-name').value.trim();
    const category = document.getElementById('add-category').value;
    const barcode = document.getElementById('add-barcode').value.trim();
    const asset = document.getElementById('add-asset').value.trim();
    const brand = document.getElementById('add-brand').value.trim();
    const model = document.getElementById('add-model').value.trim();
    const serial = document.getElementById('add-serial').value.trim();
    const accessoriesRaw = document.getElementById('add-accessories').value;
    const note = document.getElementById('add-note').value.trim();
    if (!name || !barcode) return showToast('設備名稱與主要識別碼為必填', 'error');
    let accessoryTemplates = [];
    try {
        accessoryTemplates = parseAccessoryTemplates(accessoriesRaw);
    } catch (e) {
        return showToast(e.message, 'error');
    }
    const payload = {
        category,
        name,
        asset_no: asset || null,
        brand: brand || null,
        model: model || null,
        serial_no: serial || null,
        note: note || null,
        identifiers: [{ type: 'QR', value: barcode, is_primary: true }],
        accessory_templates: accessoryTemplates
    };
    try {
        setLoading(true);
        await apiCallWithRetry('/items', 'POST', payload);
        showToast('設備新增成功', 'success');
        persistFieldPrefs('add', ADD_PREF_FIELDS);
        ['add-name', 'add-barcode', 'add-asset', 'add-serial'].forEach((id) => {
            document.getElementById(id).value = '';
        });
    } catch (e) {
        showToast(`新增失敗: ${e.message}`, 'error');
    } finally {
        setLoading(false);
    }
};

window.submitImportEquipment = async () => {
    if (!state.token && state.authMode !== 'sso') return showToast('請先登入管理員', 'error');
    const jsonStr = document.getElementById('import-json').value;
    let data;
    try {
        data = JSON.parse(jsonStr);
    } catch (_) {
        return showToast('JSON 格式錯誤，請檢查語法', 'error');
    }
    if (!Array.isArray(data)) return showToast('匯入格式必須是 JSON 陣列', 'error');
    try {
        setLoading(true);
        const res = await apiCallWithRetry('/items/bulk', 'POST', { items: data });
        showToast(`成功匯入 ${res.created} 筆設備資料`, 'success');
        document.getElementById('import-json').value = '';
    } catch (e) {
        showToast(`匯入失敗: ${e.message}`, 'error');
    } finally {
        setLoading(false);
    }
};

window.addEventListener('keydown', (e) => {
    const hotkeyModalOpen = !document.getElementById('hotkey-modal')?.classList.contains('hidden');
    const detailModalOpen = !document.getElementById('equipment-detail-panel')?.classList.contains('hidden');

    if (e.key === 'Escape') {
        if (detailModalOpen) {
            e.preventDefault();
            hideEquipmentDetail();
            return;
        }
        if (hotkeyModalOpen) {
            e.preventDefault();
            closeHotkeyGuide();
            return;
        }
        if (isScreenActive('screen-user')) {
            resetSession();
            return;
        }
    }

    if (e.shiftKey && e.key === '?') {
        e.preventDefault();
        openHotkeyGuide();
        return;
    }

    if (e.key === 'F2' && isScreenActive('screen-items')) {
        e.preventDefault();
        postDocument();
        return;
    }
    if (e.key === 'F4' && isScreenActive('screen-items')) {
        e.preventDefault();
        voidDocument();
        return;
    }

    if (!isScreenActive('screen-item-list') || isUserTypingElement(document.activeElement)) return;

    const key = e.key.toLowerCase();
    if (e.altKey && !e.ctrlKey && !e.metaKey && key === 's') {
        e.preventDefault();
        loadEquipmentList();
        return;
    }
    if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && key === 'a') {
        e.preventDefault();
        toggleSelectAllEquipment(true);
        return;
    }
    if (e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && key === 'a') {
        e.preventDefault();
        toggleSelectAllEquipment(false);
        return;
    }
    if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && key === 'c') {
        e.preventDefault();
        void copySelectedEquipment();
        return;
    }
    if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && key === 'e') {
        e.preventDefault();
        exportSelectedEquipment();
    }
});

window.addEventListener('load', async () => {
    const savedTheme = localStorage.getItem(THEME_KEY) || 'light';
    setTheme(savedTheme);
    initializeUiPreferences();
    bindEquipmentSearchSubmitOnEnter();
    updateBatchSelectedCount();
    updateNetworkStatus(navigator.onLine);
    keepScannerFocus(true);
    setStep('login');
    await tryAutoSsoSession();
});
document.addEventListener('click', () => setTimeout(() => keepScannerFocus(), 0));
if (wedgeInput) wedgeInput.addEventListener('blur', () => setTimeout(() => keepScannerFocus(), 0));


