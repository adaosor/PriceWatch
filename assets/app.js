const PAGE_SIZE = 15;
const APP_TOKEN = document.querySelector('meta[name="app-token"]')?.content || '';
const ALL_SOURCES_LABEL = '\u5168\u90e8\u6765\u6e90';
const PRODUCT_STOCK_FILTERS = ['','available','in_stock','low_stock','out_of_stock'];
const PRODUCT_UPDATE_TIME_FILTERS = ['','today','3days','7days','30days'];
let state = {
    sources: [],
    products: [],
    logs: [],
    settings: { autoRefreshMinutes: 0, refreshConcurrency: 8, desktopAlertEnabled: true, priceAlerts: [] },
    sourceFilter: 'all',
    selectedSourceId: null,
    productPage: 1,
    priceDisplayMode: 'price',
    sortField: '',
    sortOrder: ''
};
let importSelectedFile = null;
let sourceFilterHoldTimer = null;
let sourceFilterHoldTriggered = false;
let activeRefreshTaskId = null;
let refreshPollTimer = null;
let storageWarningShown = false;
let autoRefreshTimer = null;
let autoRefreshNextAt = 0;
let settingsFingerprint = '';
let activeRefreshSilent = false;
let latestRefreshTask = null;
let productFiltersSyncToken = 0;
const activeAlertKeys = new Set(JSON.parse(localStorage.getItem('price-alert-active') || '[]'));
localStorage.removeItem('price-alert-notified');

function uid() { return Date.now().toString(36) + Math.random().toString(36).substr(2, 9); }
function formatPrice(p) { return '¥'+Number(p || 0).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}); }
function getProductUnitCount(name) {
    const match = String(name || '').match(/(\d+(?:\.\d+)?)\s*个/);
    const count = match ? Number(match[1]) : 0;
    return count > 0 ? count : 1;
}
function getUnitPrice(product) {
    const price = Number(product?.price || 0);
    const count = getProductUnitCount(product?.name);
    return count > 0 ? price / count : price;
}
function getDisplayedPrice(product) {
    return state.priceDisplayMode === 'unitPrice' ? getUnitPrice(product) : Number(product?.price || 0);
}
function currentPriceLabel() {
    return state.priceDisplayMode === 'unitPrice' ? '单价' : '标价';
}
function escapeHtml(s) { const d=document.createElement('div'); d.textContent=s ?? ''; return d.innerHTML; }
function isValidUrl(s) { try { new URL(s); return true; } catch { return false; } }
function statusLabel(s) { return {success:'成功',failed:'失败',refreshing:'刷新中',empty:'无商品',pending:'待刷新',idle:'空闲',paused:'暂停中'}[s]||s; }
function stockLabel(s) { return {in_stock:'充足',out_of_stock:'缺货',low_stock:'库存低'}[s]||s; }
function normalizeTime(s) { return (s || '').replace('T', ' ').slice(0, 19); }
function randomizeAutoRefreshDelay(minutes) {
    const baseMs = Math.max(1, Number(minutes || 0)) * 60000;
    const factor = 0.7 + Math.random() * 0.6;
    return Math.max(60000, Math.round(baseMs * factor));
}
function normalizeStoredFilterNumber(value) {
    const text = String(value ?? '').trim();
    if (!text) return '';
    const number = Number(text);
    return Number.isFinite(number) && number >= 0 ? String(number) : '';
}

function normalizeStoredSortField(value) {
    return String(value || '') === 'displayPrice' ? 'displayPrice' : '';
}

function normalizeStoredSortOrder(value) {
    const order = String(value || '');
    return order === 'asc' || order === 'desc' ? order : '';
}

function normalizeStoredProductFilters(filters={}) {
    const sortField = normalizeStoredSortField(filters.sortField);
    const sortOrder = normalizeStoredSortOrder(filters.sortOrder);
    return {
        source: String(filters.source || '').trim(),
        stock: PRODUCT_STOCK_FILTERS.includes(String(filters.stock || '')) ? String(filters.stock || '') : '',
        updateTime: PRODUCT_UPDATE_TIME_FILTERS.includes(String(filters.updateTime || '')) ? String(filters.updateTime || '') : '',
        min: normalizeStoredFilterNumber(filters.min),
        max: normalizeStoredFilterNumber(filters.max),
        keyword: String(filters.keyword || '').trim(),
        priceDisplayMode: normalizeAlertPriceMode(filters.priceDisplayMode || 'price'),
        sortField,
        sortOrder: sortField ? sortOrder : '',
    };
}

function readProductFiltersFromForm() {
    return normalizeStoredProductFilters({
        source: document.getElementById('f-source')?.value || state.selectedSourceId || '',
        stock: document.getElementById('f-stock')?.value || '',
        updateTime: document.getElementById('f-update-time')?.value || '',
        min: document.getElementById('f-price-min')?.value || '',
        max: document.getElementById('f-price-max')?.value || '',
        keyword: document.getElementById('f-keyword')?.value || '',
        priceDisplayMode: state.priceDisplayMode,
        sortField: state.sortField,
        sortOrder: state.sortOrder,
    });
}

function shouldRememberProductFilters() {
    return state.settings?.rememberProductFiltersEnabled !== false;
}

function clearProductFiltersPersistence() {
    if (!state.settings) return;
    state.settings.storedProductFilters = normalizeStoredProductFilters({});
}

async function persistProductFilters() {
    if (!shouldRememberProductFilters()) {
        clearProductFiltersPersistence();
        return;
    }
    if (!state.settings) return;
    const nextFilters = readProductFiltersFromForm();
    const previousFilters = normalizeStoredProductFilters(state.settings.storedProductFilters || {});
    if (JSON.stringify(previousFilters) === JSON.stringify(nextFilters)) return;
    state.settings.storedProductFilters = nextFilters;
    const requestToken = ++productFiltersSyncToken;
    try {
        const settings = { ...state.settings, storedProductFilters: nextFilters };
        const res = await api('/api/settings', { method: 'POST', body: { settings } });
        if (requestToken !== productFiltersSyncToken) return;
        applyData(res.data || { settings: res.settings }, { checkAlerts: false });
    } catch {}
}

function restoreProductFilters() {
    if (!shouldRememberProductFilters()) {
        clearProductFiltersPersistence();
        return;
    }
    try {
        const filters = normalizeStoredProductFilters(state.settings?.storedProductFilters || {});
        state.selectedSourceId = filters.source || null;
        state.priceDisplayMode = normalizeAlertPriceMode(filters.priceDisplayMode || 'price');
        state.sortField = filters.sortField;
        state.sortOrder = filters.sortOrder;
        const stock = document.getElementById('f-stock');
        const updateTime = document.getElementById('f-update-time');
        const min = document.getElementById('f-price-min');
        const max = document.getElementById('f-price-max');
        const keyword = document.getElementById('f-keyword');
        if (stock) stock.value = filters.stock;
        if (updateTime) updateTime.value = filters.updateTime;
        if (min) min.value = filters.min;
        if (max) max.value = filters.max;
        if (keyword) keyword.value = filters.keyword;
    } catch {
        clearProductFiltersPersistence();
    }
}
async function handleImportFile(input) {
    const file = input.files && input.files[0];
    const fileNameEl = document.getElementById('modal-import-file-name');
    const textEl = document.getElementById('modal-import-text');
    if (!file) {
        importSelectedFile = null;
        if (fileNameEl) fileNameEl.textContent = '未选择文件';
        return;
    }
    importSelectedFile = file;
    if (fileNameEl) fileNameEl.textContent = `已选择：${file.name}`;
    try {
        const text = await file.text();
        if (importSelectedFile === file && textEl) {
            textEl.value = text;
        }
    } catch (e) {
        toast('读取导入文件失败','error');
    }
}

async function api(path, options={}) {
    const init = { headers: { 'Content-Type': 'application/json' }, ...options };
    init.headers = { ...init.headers, 'X-App-Token': APP_TOKEN };
    if (init.body && typeof init.body !== 'string') init.body = JSON.stringify(init.body);
    const res = await fetch(path, init);
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = {}; }
    if (!res.ok || data.ok === false) throw new Error(data.error || `请求失败: ${res.status}`);
    return data;
}

function authPath(path) {
    const joiner = path.includes('?') ? '&' : '?';
    return `${path}${joiner}token=${encodeURIComponent(APP_TOKEN)}`;
}

function normalizeSettings(settings={}) {
    const interval = Math.max(0, Math.min(1440, parseInt(settings.autoRefreshMinutes || 0, 10) || 0));
    const concurrency = Math.max(1, Math.min(32, parseInt(settings.refreshConcurrency || 8, 10) || 8));
    const desktopAlertEnabled = settings.desktopAlertEnabled !== false;
    const rememberProductFiltersEnabled = settings.rememberProductFiltersEnabled !== false;
    const storedProductFilters = normalizeStoredProductFilters(settings.storedProductFilters || {});
    const randomizeRefreshInterval = settings.randomizeRefreshInterval !== false;
    const batchRefreshEnabled = settings.batchRefreshEnabled !== false;
    const failureBackoffEnabled = settings.failureBackoffEnabled !== false;
    const pauseOnVerificationEnabled = settings.pauseOnVerificationEnabled !== false;
    const priceAlerts = Array.isArray(settings.priceAlerts) ? settings.priceAlerts
        .map((alert, index) => ({
            id: String(alert.id || `alert-${Date.now()}-${index}`),
            keyword: String(alert.keyword || '').trim(),
            targetPrice: Number(alert.targetPrice || 0),
            priceMode: normalizeAlertPriceMode(alert.priceMode || 'price'),
            stockStatus: normalizeAlertStockStatus(alert.stockStatus || 'any'),
            enabled: alert.enabled !== false,
        }))
        .filter(alert => alert.keyword && alert.targetPrice > 0)
        : [];
    return {
        autoRefreshMinutes: interval,
        refreshConcurrency: concurrency,
        desktopAlertEnabled,
        rememberProductFiltersEnabled,
        storedProductFilters,
        randomizeRefreshInterval,
        batchRefreshEnabled,
        failureBackoffEnabled,
        pauseOnVerificationEnabled,
        priceAlerts
    };
}

function normalizeAlertStockStatus(status='any') {
    const value = String(status || 'any');
    return ['any','available','in_stock','low_stock','out_of_stock'].includes(value) ? value : 'any';
}

function normalizeAlertPriceMode(mode='price') {
    const value = String(mode || 'price');
    return ['price','unitPrice'].includes(value) ? value : 'price';
}

function alertStockLabel(status='any') {
    return {
        any: '任意',
        available: '有货',
        in_stock: '充足',
        low_stock: '库存低',
        out_of_stock: '缺货',
    }[normalizeAlertStockStatus(status)] || '任意';
}

function alertPriceModeLabel(mode='price') {
    return normalizeAlertPriceMode(mode) === 'unitPrice' ? '单价' : '标价';
}

function applyData(data, options={}) {
    const previousSettings = JSON.stringify(state.settings);
    state.sources = data.sources || [];
    state.products = data.products || [];
    state.logs = data.logs || [];
    if (data.settings) state.settings = normalizeSettings(data.settings);
    const nextSettings = JSON.stringify(state.settings);
    if (nextSettings !== previousSettings || nextSettings !== settingsFingerprint) {
        settingsFingerprint = nextSettings;
        configureAutoRefresh();
    }
    if (!shouldRememberProductFilters()) {
        clearProductFiltersPersistence();
    }
    if (options.checkAlerts !== false) {
        checkPriceAlerts({ force: options.forceAlerts === true });
    }
}

async function loadData() {
    try {
        const data = await api('/api/data');
        applyData(data);
        if (!storageWarningShown && data.storage?.loadError) {
            storageWarningShown = true;
            toast(`数据文件读取失败，已使用空数据启动${data.storage.backupPath ? '，原文件已备份' : ''}`,'warning');
        }
    } catch (e) {
        toast('无法连接本地后端，请用 python server.py 启动', 'error');
    }
}

function toast(msg, type='info') {
    const c = document.getElementById('toast-container');
    const icons = { success:'fa-circle-check', error:'fa-circle-xmark', warning:'fa-triangle-exclamation', info:'fa-circle-info' };
    const el = document.createElement('div');
    el.className = `toast-item ${type}`;
    el.innerHTML = `<i class="fa-solid ${icons[type]||icons.info}"></i><span>${escapeHtml(msg)}</span>`;
    c.appendChild(el);
    setTimeout(() => { el.classList.add('out'); setTimeout(()=>el.remove(),300); }, 3500);
}

function alertRuleRow(alert={}) {
    const id = escapeHtml(alert.id || '');
    const keyword = escapeHtml(alert.keyword || '');
    const targetPrice = alert.targetPrice ? String(alert.targetPrice) : '';
    const priceMode = normalizeAlertPriceMode(alert.priceMode || 'price');
    const stockStatus = normalizeAlertStockStatus(alert.stockStatus || 'any');
    const checked = alert.enabled !== false ? 'checked' : '';
    const priceModeOptions = ['price','unitPrice']
        .map(value => `<option value="${value}" ${value === priceMode ? 'selected' : ''}>${alertPriceModeLabel(value)}</option>`)
        .join('');
    const stockOptions = ['any','available','in_stock','low_stock','out_of_stock']
        .map(value => `<option value="${value}" ${value === stockStatus ? 'selected' : ''}>${alertStockLabel(value)}</option>`)
        .join('');
    return `
        <div class="alert-rule-row settings-alert-row" data-alert-id="${id}">
            <input class="input alert-keyword" placeholder="关键词" value="${keyword}">
            <input class="input alert-price" type="number" min="0" step="0.01" placeholder="预期价格" value="${escapeHtml(targetPrice)}">
            <select class="input alert-price-mode">${priceModeOptions}</select>
            <select class="input alert-stock">${stockOptions}</select>
            <label class="settings-alert-check" title="启用提醒">
                <input class="alert-enabled" type="checkbox" ${checked}>
            </label>
            <button class="btn btn-ghost btn-sm settings-alert-delete" type="button" onclick="removeAlertRuleRow(this)" title="删除">
                <i class="fa-solid fa-trash-can text-[11px]"></i>
            </button>
        </div>`;
}

function addAlertRuleRow() {
    const list = document.getElementById('settings-alert-list');
    if (!list) return;
    list.insertAdjacentHTML('beforeend', alertRuleRow({ enabled: true }));
}

function removeAlertRuleRow(button) {
    button.closest('.alert-rule-row')?.remove();
}

function readSettingsForm() {
    const interval = parseInt(document.getElementById('settings-refresh-minutes')?.value || '0', 10) || 0;
    const concurrency = parseInt(document.getElementById('settings-refresh-concurrency')?.value || '8', 10) || 8;
    const desktopAlertEnabled = document.getElementById('settings-desktop-alert-enabled')?.checked !== false;
    const rememberProductFiltersEnabled = document.getElementById('settings-remember-product-filters-enabled')?.checked !== false;
    const randomizeRefreshInterval = document.getElementById('settings-randomize-refresh-interval')?.checked !== false;
    const batchRefreshEnabled = document.getElementById('settings-batch-refresh-enabled')?.checked !== false;
    const failureBackoffEnabled = document.getElementById('settings-failure-backoff-enabled')?.checked !== false;
    const pauseOnVerificationEnabled = document.getElementById('settings-pause-on-verification-enabled')?.checked !== false;
    const priceAlerts = [...document.querySelectorAll('.alert-rule-row')].map((row, index) => {
        const keyword = row.querySelector('.alert-keyword')?.value.trim() || '';
        const targetPrice = parseFloat(row.querySelector('.alert-price')?.value || '0') || 0;
        const priceMode = normalizeAlertPriceMode(row.querySelector('.alert-price-mode')?.value || 'price');
        const stockStatus = normalizeAlertStockStatus(row.querySelector('.alert-stock')?.value || 'any');
        const enabled = row.querySelector('.alert-enabled')?.checked !== false;
        return {
            id: row.dataset.alertId || `alert-${Date.now()}-${index}`,
            keyword,
            targetPrice,
            priceMode,
            stockStatus,
            enabled,
        };
    }).filter(alert => alert.keyword && alert.targetPrice > 0);
    return normalizeSettings({
        autoRefreshMinutes: interval,
        refreshConcurrency: concurrency,
        desktopAlertEnabled,
        rememberProductFiltersEnabled,
        storedProductFilters: rememberProductFiltersEnabled ? state.settings?.storedProductFilters || {} : {},
        randomizeRefreshInterval,
        batchRefreshEnabled,
        failureBackoffEnabled,
        pauseOnVerificationEnabled,
        priceAlerts
    });
}

function showModal(type, data) {
    const overlay = document.getElementById('modal-overlay');
    const box = document.getElementById('modal-box');
    let html = '';
    if (type === 'add' || type === 'edit') {
        const isEdit = type === 'edit';
        html = `
            <div class="flex items-center justify-between mb-6">
                <h3 class="text-xl font-bold">${isEdit?'编辑来源':'添加来源'}</h3>
                <button onclick="hideModal()" class="text-muted hover:text-txt"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <div class="space-y-4">
                <div>
                    <label class="block text-sm text-txtSec mb-2">来源名称</label>
                    <input id="modal-name" class="input" placeholder="可留空，默认显示网址" value="${escapeHtml(data?.name||'')}">
                </div>
                <div>
                    <label class="block text-sm text-txtSec mb-2">来源网址</label>
                    <input id="modal-url" class="input" placeholder="https://example.com/shop" value="${escapeHtml(data?.url||'')}">
                </div>
                <div class="flex justify-end gap-3 pt-4">
                    <button class="btn btn-ghost" onclick="hideModal()">取消</button>
                    <button class="btn btn-primary" onclick="${isEdit?`submitEdit('${data.id}')`:'submitAdd()'}">${isEdit?'保存':'添加'}</button>
                </div>
            </div>`;
    } else if (type === 'import') {
        importSelectedFile = null;
        html = `
            <div class="flex items-center justify-between mb-6">
                <h3 class="text-xl font-bold">批量导入来源</h3>
                <button onclick="hideModal()" class="text-muted hover:text-txt"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <div class="space-y-3">
                <div>
                    <label class="block text-sm text-txtSec mb-2">导入文件</label>
                    <input id="modal-import-file" class="input" type="file" accept=".csv,.txt,text/csv" onchange="handleImportFile(this)">
                    <p id="modal-import-file-name" class="text-xs text-txtDim mt-2">未选择文件</p>
                </div>
                <div>
                    <label class="block text-sm text-txtSec mb-2">导入内容</label>
                    <textarea id="modal-import-text" class="input min-h-[220px]" placeholder="每行一个网址，或粘贴导出的 CSV"></textarea>
                </div>
                <p class="text-xs text-txtDim">支持格式：网址；名称,网址；名称&lt;Tab&gt;网址；导出的 CSV 模板（含表头和多列）。重复网址会自动跳过。</p>
            </div>
            <div class="flex justify-end gap-3 pt-6">
                <button class="btn btn-ghost" onclick="hideModal()">取消</button>
                <button class="btn btn-primary" onclick="submitImport()">导入</button>
            </div>`;
    } else if (type === 'logs') {
        const logHtml = state.logs.length === 0
            ? '<div class="empty-state"><i class="fa-solid fa-clipboard-list"></i><p>暂无日志记录</p></div>'
            : state.logs.map(l => `
                <div class="p-4 rounded-lg bg-bg border border-border mb-3">
                    <div class="text-xs text-txtDim mb-2">${escapeHtml(normalizeTime(l.time))}</div>
                    <div class="text-sm text-txtSec mb-1"><i class="fa-solid fa-store mr-1"></i>${escapeHtml(l.sourceName)}</div>
                    <div class="text-xs text-txtDim mb-2 break-all"><i class="fa-solid fa-link mr-1"></i>${escapeHtml(l.url)}</div>
                    <div class="text-sm text-danger">${escapeHtml(l.reason)}</div>
                </div>`).join('');
        html = `
            <div class="flex items-center justify-between mb-6">
                <h3 class="text-xl font-bold">错误日志</h3>
                <button onclick="hideModal()" class="text-muted hover:text-txt"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <div class="max-h-[50vh] overflow-y-auto">${logHtml}</div>
            <div class="flex justify-end gap-3 pt-4">
                <button class="btn btn-danger" onclick="clearLogs()">清空日志</button>
            </div>`;
    } else if (type === 'settings') {
        const settings = normalizeSettings(state.settings);
        const alertRows = settings.priceAlerts.length
            ? settings.priceAlerts.map(alert => alertRuleRow(alert)).join('')
            : alertRuleRow({ enabled: true });
        html = `
            <div class="settings-modal settings-modal-split">
                <div class="settings-modal-header">
                    <div>
                        <h3 class="settings-modal-title">设置</h3>
                        <p class="settings-modal-subtitle">左侧管理刷新策略，右侧管理提醒方式与关键价格提醒。</p>
                    </div>
                    <button onclick="hideModal()" class="settings-modal-close" type="button" aria-label="关闭设置">
                        <i class="fa-solid fa-xmark"></i>
                    </button>
                </div>
                <div class="settings-columns">
                    <div class="settings-pane">
                        <section class="settings-panel">
                            <h4 class="settings-panel-title">刷新设置</h4>
                            <div class="settings-field-grid">
                                <div class="settings-field-card">
                                    <label class="settings-field-label" for="settings-refresh-minutes">自动刷新间隔</label>
                                    <input id="settings-refresh-minutes" class="input settings-number-input" type="number" min="0" max="1440" step="1" value="${settings.autoRefreshMinutes}">
                                    <p class="settings-field-help">单位分钟，填 0 表示关闭自动刷新。</p>
                                </div>
                                <div class="settings-field-card">
                                    <label class="settings-field-label" for="settings-refresh-concurrency">批量刷新并发数</label>
                                    <input id="settings-refresh-concurrency" class="input settings-number-input" type="number" min="1" max="32" step="1" value="${settings.refreshConcurrency}">
                                    <p class="settings-field-help">建议 4-12，过高更容易触发站点限制。</p>
                                </div>
                            </div>
                        </section>
                        <section class="settings-panel">
                            <h4 class="settings-panel-title">刷新策略</h4>
                            <div class="settings-toggle-list settings-toggle-list-compact">
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>随机化刷新间隔</span>
                                    <input id="settings-randomize-refresh-interval" type="checkbox" ${settings.randomizeRefreshInterval !== false ? 'checked' : ''}>
                                </label>
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>分批轮询</span>
                                    <input id="settings-batch-refresh-enabled" type="checkbox" ${settings.batchRefreshEnabled !== false ? 'checked' : ''}>
                                </label>
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>失败后指数退避</span>
                                    <input id="settings-failure-backoff-enabled" type="checkbox" ${settings.failureBackoffEnabled !== false ? 'checked' : ''}>
                                </label>
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>命中验证后暂停来源</span>
                                    <input id="settings-pause-on-verification-enabled" type="checkbox" ${settings.pauseOnVerificationEnabled !== false ? 'checked' : ''}>
                                </label>
                            </div>
                        </section>
                    </div>
                    <div class="settings-pane">
                        <section class="settings-panel">
                            <h4 class="settings-panel-title">保存筛选</h4>
                            <div class="settings-toggle-list settings-toggle-list-compact">
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>记住商品筛选和价格显示</span>
                                    <input id="settings-remember-product-filters-enabled" type="checkbox" ${settings.rememberProductFiltersEnabled !== false ? 'checked' : ''}>
                                </label>
                            </div>
                        </section>
                        <section class="settings-panel settings-panel-fill">
                            <div class="flex items-center justify-between mb-3">
                                <h4 class="settings-panel-title !mb-0">关键词价格提醒</h4>
                                <button class="btn btn-ghost btn-sm settings-add-btn" type="button" onclick="addAlertRuleRow()">
                                    <i class="fa-solid fa-plus text-[10px]"></i>添加
                                </button>
                            </div>
                            <div class="settings-toggle-list settings-toggle-list-compact mb-3">
                                <label class="settings-switch-row settings-switch-row-compact">
                                    <span>桌面右下角提醒</span>
                                    <input id="settings-desktop-alert-enabled" type="checkbox" ${settings.desktopAlertEnabled !== false ? 'checked' : ''}>
                                </label>
                            </div>
                            <div class="settings-alert-head">
                                <span>关键词</span><span>预期价格</span><span>比较</span><span>库存状态</span><span class="text-center">启用</span><span></span>
                            </div>
                            <div id="settings-alert-list" class="space-y-2 settings-alert-list-compact">${alertRows}</div>
                            <p class="settings-alert-note">刷新后商品名称或来源名称包含关键词，按所选标价或单价小于等于预期价格，且库存状态匹配时会提醒；同一规则和商品只提醒一次。</p>
                        </section>
                    </div>
                </div>
                <div class="settings-actions">
                    <button class="btn btn-ghost settings-footer-btn" type="button" onclick="hideModal()">取消</button>
                    <button class="btn btn-primary settings-footer-btn" type="button" onclick="saveSettings()">保存设置</button>
                </div>
            </div>`;    } else if (type === 'delete-confirm') {
        html = `
            <div class="flex items-center gap-3 mb-4 text-danger"><i class="fa-solid fa-triangle-exclamation text-2xl"></i><h3 class="text-xl font-bold">确认删除</h3></div>
            <p class="text-txtSec mb-2">确定要删除「${escapeHtml(data.name)}」吗？</p>
            <p class="text-xs text-txtDim mb-6">关联商品数据也会一并删除。</p>
            <div class="flex justify-end gap-3">
                <button class="btn btn-ghost" onclick="hideModal()">取消</button>
                <button class="btn btn-danger" onclick="confirmDelete('${data.id}')">删除</button>
            </div>`;
    } else if (type === 'bulk-delete-confirm') {
        const filtered = getFilteredSources();
        const label = getSourceFilterLabel();
        html = `
            <div class="flex items-center gap-3 mb-4 text-danger"><i class="fa-solid fa-triangle-exclamation text-2xl"></i><h3 class="text-xl font-bold">确认批量删除</h3></div>
            <p class="text-txtSec mb-2">确定要删除当前筛选「${escapeHtml(label)}」下的 ${filtered.length} 个来源吗？</p>
            <p class="text-xs text-txtDim mb-6">这些来源关联的商品数据也会一并删除，删除后无法撤销。</p>
            <div class="flex justify-end gap-3">
                <button class="btn btn-ghost" onclick="hideModal()">取消</button>
                <button class="btn btn-danger" onclick="confirmBulkDeleteSources()">确认删除</button>
            </div>`;
    }
    box.innerHTML = html;
    overlay.classList.add('active');
    setTimeout(() => { const fi = box.querySelector('input,textarea'); if(fi) fi.focus(); }, 100);
}
function hideModal() { document.getElementById('modal-overlay').classList.remove('active'); }

function getFilteredSources() {
    return state.sourceFilter === 'all' ? state.sources : state.sources.filter(s => s.status === state.sourceFilter);
}

function getSourceFilterLabel() {
    return { all: '全部', success: '成功', empty: '无商品', failed: '失败' }[state.sourceFilter] || '当前筛选';
}

function renderSourceTabs() {
    const tabs = document.getElementById('source-tabs');
    const counts = { all: state.sources.length };
    ['success','empty','failed'].forEach(s => counts[s] = state.sources.filter(x => x.status === s).length);
    const items = [['all','全部',counts.all],['success','成功',counts.success],['empty','无商品',counts.empty],['failed','失败',counts.failed]];
    tabs.innerHTML = items.map(([k,l,c]) => `<button class="tab-btn ${state.sourceFilter===k?'active':''}" onclick="setSourceFilter('${k}')" onpointerdown="startSourceFilterHold(event,'${k}')" onpointerup="cancelSourceFilterHold()" onpointerleave="cancelSourceFilterHold()" onpointercancel="cancelSourceFilterHold()" oncontextmenu="event.preventDefault()" title="点击筛选，长按 1 秒删除该筛选下所有来源">${l} <span class="ml-0.5 opacity-60">${c}</span></button>`).join('');
}

function renderSourceList() {
    const list = document.getElementById('source-list');
    const filtered = getFilteredSources();
    if (filtered.length === 0) { list.innerHTML = '<div class="empty-state"><i class="fa-solid fa-satellite-dish"></i><p>暂无匹配的监控来源</p></div>'; return; }
    list.innerHTML = filtered.map(s => {
        const pCount = state.products.filter(p => p.sourceId === s.id).length;
        const isSelected = state.selectedSourceId === s.id;
        const statusBadge = s.status === 'refreshing'
            ? `<span class="badge badge-refreshing"><span class="pulse-dot"></span>刷新中</span>`
            : `<span class="badge badge-${s.status}">${statusLabel(s.status)}</span>`;
        return `
            <div class="src-item rounded-lg px-3 py-3 mb-1.5 cursor-pointer ${isSelected?'selected':''}" data-status="${s.status}" onclick="selectSource('${s.id}')">
                <div class="flex items-start justify-between gap-2 mb-1.5">
                    <div class="min-w-0">
                        <div class="font-semibold text-sm truncate" title="${escapeHtml(s.name)}">${escapeHtml(s.name)}</div>
                        <div class="text-xs text-txtDim truncate mt-0.5" title="${escapeHtml(s.url)}">${escapeHtml(s.url)}</div>
                    </div>
                    ${statusBadge}
                </div>
                ${s.failReason ? `<div class="text-xs text-danger/80 mb-2 truncate" title="${escapeHtml(s.failReason)}"><i class="fa-solid fa-circle-exclamation mr-1"></i>${escapeHtml(s.failReason)}</div>` : ''}
                <div class="flex items-center justify-between mt-2">
                    <div class="flex items-center gap-3 text-xs text-txtDim">
                        <span><i class="fa-solid fa-box mr-1"></i>${pCount}</span>
                        ${s.lastRefresh ? `<span><i class="fa-regular fa-clock mr-1"></i>${escapeHtml(normalizeTime(s.lastRefresh).slice(0,10))}</span>` : ''}
                    </div>
                    <div class="flex items-center gap-1" onclick="event.stopPropagation()">
                        ${s.status !== 'refreshing' ? `<button class="btn btn-ghost btn-sm px-2 py-1" onclick="refreshSource('${s.id}')" title="刷新"><i class="fa-solid fa-arrows-rotate text-[11px]"></i></button>` : ''}
                        <button class="btn btn-ghost btn-sm px-2 py-1" onclick="showModal('edit', state.sources.find(x=>x.id==='${s.id}'))" title="编辑"><i class="fa-solid fa-pen text-[11px]"></i></button>
                        <button class="btn btn-ghost btn-sm px-2 py-1 hover:!text-danger hover:!border-danger/30" onclick="showModal('delete-confirm', state.sources.find(x=>x.id==='${s.id}'))" title="删除"><i class="fa-solid fa-trash-can text-[11px]"></i></button>
                        <a href="${escapeHtml(s.url)}" target="_blank" rel="noopener" class="btn btn-ghost btn-sm px-2 py-1" title="打开网址"><i class="fa-solid fa-arrow-up-right-from-square text-[11px]"></i></a>
                    </div>
                </div>
            </div>`;
    }).join('');
}

function renderSourceStats() {
    const el = document.getElementById('source-stats');
    const total = state.sources.length;
    const success = state.sources.filter(s => s.status === 'success').length;
    const failed = state.sources.filter(s => s.status === 'failed').length;
    el.innerHTML = `<span>共 ${total} 个来源</span><span><span class="text-accent">${success} 成功</span> / <span class="text-danger">${failed} 失败</span> / ${state.products.length} 商品</span>`;
}

function renderSourceDropdown() {
    const sel = document.getElementById('f-source');
    const cv = sel.value;
    sel.innerHTML = '<option value="">全部来源</option>' + state.sources.map(s => `<option value="${s.id}" ${s.id===cv?'selected':''}>${escapeHtml(s.name)}</option>`).join('');
}

function getFilteredProducts() {
    const f = {
        source: document.getElementById('f-source').value,
        stock: document.getElementById('f-stock').value,
        updateTime: document.getElementById('f-update-time').value,
        min: parseFloat(document.getElementById('f-price-min').value),
        max: parseFloat(document.getElementById('f-price-max').value),
        keyword: document.getElementById('f-keyword').value.trim().toLowerCase(),
    };
    const nowMs = Date.now();
    let result = state.products.filter(p => {
        if (f.source && p.sourceId !== f.source) return false;
        if (f.stock === 'available') { if (p.stockStatus !== 'in_stock' && p.stockStatus !== 'low_stock') return false; }
        else if (f.stock && p.stockStatus !== f.stock) return false;
        if (!Number.isNaN(f.min) && Number(p.price) < f.min) return false;
        if (!Number.isNaN(f.max) && Number(p.price) > f.max) return false;
        if (f.updateTime) {
            const pt = new Date(String(p.updateTime || '').replace(/-/g,'/').replace('T',' ')).getTime();
            const days = {today:1,'3days':3,'7days':7,'30days':30};
            if (!pt || nowMs - pt > (days[f.updateTime]||999)*86400000) return false;
        }
        if (f.keyword && !p.name.toLowerCase().includes(f.keyword) && !p.sourceName.toLowerCase().includes(f.keyword)) return false;
        return true;
    });
    if (state.sortField === 'displayPrice' && state.sortOrder === 'asc') result.sort((a,b)=>getDisplayedPrice(a)-getDisplayedPrice(b));
    if (state.sortField === 'displayPrice' && state.sortOrder === 'desc') result.sort((a,b)=>getDisplayedPrice(b)-getDisplayedPrice(a));
    return result;
}

function renderPriceDisplayToggle() {
    const root = document.getElementById('price-display-toggle');
    if (!root) return;
    const priceButton = root.querySelector('[data-mode="price"]');
    const unitPriceButton = root.querySelector('[data-mode="unitPrice"]');
    if (priceButton) priceButton.classList.toggle('active', state.priceDisplayMode === 'price');
    if (unitPriceButton) unitPriceButton.classList.toggle('active', state.priceDisplayMode === 'unitPrice');
}

function renderRefreshProgress(task = latestRefreshTask) {
    const root = document.getElementById('refresh-progress');
    const bar = document.getElementById('refresh-progress-bar');
    const text = document.getElementById('refresh-progress-text');
    if (!root || !bar || !text) return;
    const total = Math.max(0, Number(task?.total || 0));
    const completed = Math.max(0, Math.min(total, Number(task?.completed || 0)));
    const running = Boolean(task) && task.status === 'running' && total > 0;
    if (!running) {
        root.hidden = true;
        bar.style.width = '0%';
        text.textContent = '刷新中 0/0';
        return;
    }
    const percent = total > 0 ? Math.max(4, Math.round((completed / total) * 100)) : 0;
    root.hidden = false;
    bar.style.width = `${percent}%`;
    text.textContent = `刷新中 ${completed}/${total}`;
}

function renderProductTable() {
    const wrap = document.getElementById('product-table-wrap');
    const filtered = getFilteredProducts();
    const showUnitMeta = state.priceDisplayMode === 'unitPrice';
    renderPriceDisplayToggle();
    renderRefreshProgress();
    document.getElementById('product-count').textContent = filtered.length + ' 件';
    const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    if (state.productPage > totalPages) state.productPage = totalPages;
    const start = (state.productPage - 1) * PAGE_SIZE;
    const pageItems = filtered.slice(start, start + PAGE_SIZE);
    if (pageItems.length === 0) { wrap.innerHTML = '<div class="empty-state"><i class="fa-solid fa-box-open"></i><p>暂无匹配商品</p></div>'; renderPagination(0,1); return; }
    const priceSortClass = state.sortField === 'displayPrice' && state.sortOrder
        ? 'active' + (state.sortOrder === 'desc' ? ' desc' : '')
        : '';
    wrap.innerHTML = `
        <table class="w-full text-sm">
            <thead class="sticky top-0 bg-bg z-10">
                <tr class="text-left text-txtSec border-b border-border">
                    <th class="py-3 pr-4 font-medium">商品名称</th>
                    <th class="py-3 pr-4 font-medium sort-th ${priceSortClass}" onclick="toggleProductSort('displayPrice')" title="点击切换价格排序">${currentPriceLabel()} <i class="fa-solid fa-arrow-up sort-icon"></i></th>
                    ${showUnitMeta ? '<th class="py-3 pr-4 font-medium">个数</th>' : ''}
                    <th class="py-3 pr-4 font-medium">库存</th>
                    <th class="py-3 pr-4 font-medium">来源</th>
                    <th class="py-3 pr-4 font-medium">更新时间</th>
                    <th class="py-3 font-medium text-center">操作</th>
                </tr>
            </thead>
            <tbody>
                ${pageItems.map(p => `
                    <tr class="tbl-row border-b border-border/60">
                        <td class="py-3 pr-4"><div class="truncate max-w-[340px]" title="${escapeHtml(p.name)}">${escapeHtml(p.name)}</div></td>
                        <td class="py-3 pr-4 font-medium text-accent whitespace-nowrap">${formatPrice(getDisplayedPrice(p))}</td>
                        ${showUnitMeta ? `<td class="py-3 pr-4 font-medium text-txt whitespace-nowrap">${getProductUnitCount(p.name)}</td>` : ''}
                        <td class="py-3 pr-4"><span class="badge badge-${p.stockStatus==='in_stock'?'instock':p.stockStatus==='out_of_stock'?'outstock':'lowstock'}">${stockLabel(p.stockStatus)}</span></td>
                        <td class="py-3 pr-4"><div class="truncate max-w-[160px] text-txtSec" title="${escapeHtml(p.sourceName)}">${escapeHtml(p.sourceName)}</div></td>
                        <td class="py-3 pr-4 text-txtDim text-xs whitespace-nowrap">${escapeHtml(normalizeTime(p.updateTime))}</td>
                        <td class="py-3 text-center">
                            <a href="${escapeHtml(p.sourceUrl)}" target="_blank" rel="noopener" class="text-muted hover:text-accent transition-colors" title="打开来源网址"><i class="fa-solid fa-arrow-up-right-from-square"></i></a>
                        </td>
                    </tr>`).join('')}
            </tbody>
        </table>`;
    renderPagination(filtered.length, totalPages);
}

function toggleProductSort(field) {
    if (state.sortField !== field) {
        state.sortField = field;
        state.sortOrder = 'asc';
    } else if (state.sortOrder === 'asc') {
        state.sortOrder = 'desc';
    } else if (state.sortOrder === 'desc') {
        state.sortField = '';
        state.sortOrder = '';
    } else {
        state.sortOrder = 'asc';
    }
    state.productPage = 1;
    persistProductFilters();
    renderProductTable();
}

function setPriceDisplayMode(mode) {
    if (!['price', 'unitPrice'].includes(mode) || state.priceDisplayMode === mode) return;
    state.priceDisplayMode = mode;
    state.productPage = 1;
    persistProductFilters();
    renderProductTable();
}

function togglePriceDisplayMode() {
    setPriceDisplayMode(state.priceDisplayMode === 'price' ? 'unitPrice' : 'price');
}

function handlePriceDisplayToggleKeydown(event) {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    togglePriceDisplayMode();
}

function renderPagination(total, totalPages) {
    const bar = document.getElementById('pagination-bar');
    if (total === 0) { bar.innerHTML = ''; return; }
    const start = (state.productPage-1)*PAGE_SIZE+1;
    const end = Math.min(state.productPage*PAGE_SIZE, total);
    let pagesHtml = '';
    if (totalPages <= 7) for (let i=1;i<=totalPages;i++) pagesHtml += pageBtn(i);
    else {
        pagesHtml += pageBtn(1);
        if (state.productPage > 3) pagesHtml += '<span class="text-txtDim px-1">...</span>';
        const s = Math.max(2, state.productPage-1), e = Math.min(totalPages-1, state.productPage+1);
        for (let i=s;i<=e;i++) pagesHtml += pageBtn(i);
        if (state.productPage < totalPages-2) pagesHtml += '<span class="text-txtDim px-1">...</span>';
        pagesHtml += pageBtn(totalPages);
    }
    bar.innerHTML = `<span class="text-xs text-txtDim">显示 ${start}-${end}，共 ${total} 条</span><div class="flex items-center gap-1"><button class="btn btn-ghost btn-sm px-2 py-1 ${state.productPage<=1?'opacity-30 pointer-events-none':''}" onclick="goPage(${state.productPage-1})"><i class="fa-solid fa-chevron-left text-[10px]"></i></button>${pagesHtml}<button class="btn btn-ghost btn-sm px-2 py-1 ${state.productPage>=totalPages?'opacity-30 pointer-events-none':''}" onclick="goPage(${state.productPage+1})"><i class="fa-solid fa-chevron-right text-[10px]"></i></button></div>`;
}
function pageBtn(n) { return `<button class="btn btn-sm px-2.5 py-1 ${n===state.productPage?'btn-primary':'btn-ghost'}" onclick="goPage(${n})">${n}</button>`; }

function render() { renderSourceTabs(); renderSourceList(); renderSourceStats(); renderSourceDropdown(); renderProductTable(); }
function startSourceFilterHold(event, filter) {
    if (event.button !== undefined && event.button !== 0) return;
    cancelSourceFilterHold();
    sourceFilterHoldTriggered = false;
    sourceFilterHoldTimer = setTimeout(() => {
        sourceFilterHoldTimer = null;
        sourceFilterHoldTriggered = true;
        state.sourceFilter = filter;
        renderSourceTabs();
        renderSourceList();
        if (getFilteredSources().length === 0) {
            toast('当前筛选下没有可删除的来源','warning');
            setTimeout(() => { sourceFilterHoldTriggered = false; }, 800);
            return;
        }
        showModal('bulk-delete-confirm');
        setTimeout(() => { sourceFilterHoldTriggered = false; }, 800);
    }, 1000);
}
function cancelSourceFilterHold() {
    if (sourceFilterHoldTimer) {
        clearTimeout(sourceFilterHoldTimer);
        sourceFilterHoldTimer = null;
    }
}
function setSourceFilter(f) {
    if (sourceFilterHoldTriggered) {
        sourceFilterHoldTriggered = false;
        return;
    }
    state.sourceFilter = f;
    renderSourceTabs();
    renderSourceList();
}
function goPage(n) { const totalPages = Math.max(1, Math.ceil(getFilteredProducts().length / PAGE_SIZE)); if (n < 1 || n > totalPages) return; state.productPage = n; renderProductTable(); document.getElementById('product-table-wrap').scrollTop = 0; }

function renderSourceDropdown() {
    const sel = document.getElementById('f-source');
    const hasSelectedSource = state.selectedSourceId && state.sources.some(s => s.id === state.selectedSourceId);
    const previousSelectedSourceId = state.selectedSourceId;
    const selectedSourceId = hasSelectedSource ? state.selectedSourceId : null;
    state.selectedSourceId = selectedSourceId;
    sel.innerHTML = `<option value="">${ALL_SOURCES_LABEL}</option>` + state.sources.map(s => `<option value="${s.id}" ${s.id===selectedSourceId?'selected':''}>${escapeHtml(s.name)}</option>`).join('');
    sel.value = selectedSourceId || '';
    if (previousSelectedSourceId !== state.selectedSourceId) {
        persistProductFilters();
    }
}

function selectSource(id) {
    state.selectedSourceId = state.selectedSourceId === id ? null : id;
    document.getElementById('f-source').value = state.selectedSourceId || '';
    state.productPage = 1;
    persistProductFilters();
    renderSourceList();
    renderProductTable();
}

function onProductFilterChange() {
    state.productPage = 1;
    state.selectedSourceId = document.getElementById('f-source').value || null;
    persistProductFilters();
    renderSourceList();
    renderProductTable();
}

function resetProductFilters() {
    ['f-source','f-stock','f-update-time','f-price-min','f-price-max','f-keyword'].forEach(id => document.getElementById(id).value = '');
    state.selectedSourceId = null;
    state.sortField = '';
    state.sortOrder = '';
    state.productPage = 1;
    persistProductFilters();
    renderSourceList();
    renderProductTable();
}

async function submitAdd() {
    const name = document.getElementById('modal-name').value.trim();
    const url = document.getElementById('modal-url').value.trim();
    if (!url) { toast('请输入来源网址','warning'); return; }
    if (!isValidUrl(url)) { toast('网址格式不正确','error'); return; }
    try {
        const res = await api('/api/sources', {method:'POST', body:{name, url}});
        applyData(res.data);
        hideModal();
        render();
        if (!res.created) toast('来源已存在','info');
        else if (res.refreshOk) toast('来源已添加并刷新成功','success');
        else toast(`来源已添加，自动刷新失败：${res.refreshError || '未识别到商品信息'}`,'warning');
    }
    catch(e) { toast(e.message,'error'); }
}

async function submitEdit(id) {
    const name = document.getElementById('modal-name').value.trim();
    const url = document.getElementById('modal-url').value.trim();
    if (!url) { toast('请输入来源网址','warning'); return; }
    if (!isValidUrl(url)) { toast('网址格式不正确','error'); return; }
    try { const res = await api('/api/sources', {method:'PUT', body:{id, name, url}}); applyData(res.data); hideModal(); render(); toast('来源已更新','success'); }
    catch(e) { toast(e.message,'error'); }
}

async function confirmDelete(id) { try { const res = await api('/api/sources', {method:'DELETE', body:{id}}); applyData(res.data); hideModal(); render(); toast('来源已删除','success'); } catch(e) { toast(e.message,'error'); } }

async function confirmBulkDeleteSources() {
    const urls = getFilteredSources().map(s => s.url).filter(Boolean);
    if (urls.length === 0) { hideModal(); toast('当前筛选下没有可删除的来源','warning'); return; }
    try {
        const res = await api('/api/sources', {method:'DELETE', body:{urls}});
        applyData(res.data);
        if (state.selectedSourceId && !state.sources.some(s => s.id === state.selectedSourceId)) {
            state.selectedSourceId = null;
            const sourceFilter = document.getElementById('f-source');
            if (sourceFilter) sourceFilter.value = '';
        }
        hideModal();
        render();
        toast(`已删除 ${res.removed || urls.length} 个来源`,'success');
    } catch(e) {
        toast(e.message,'error');
    }
}

async function saveSettings() {
    const settings = readSettingsForm();
    try {
        const res = await api('/api/settings', {method:'POST', body:{settings}});
        applyData(res.data || { settings: res.settings });
        hideModal();
        render();
        maybeRequestNotificationPermission();
        toast('设置已保存','success');
    } catch(e) {
        toast(e.message,'error');
    }
}

function configureAutoRefresh() {
    if (autoRefreshTimer) {
        clearTimeout(autoRefreshTimer);
        autoRefreshTimer = null;
    }
    autoRefreshNextAt = 0;
    const minutes = Number(state.settings?.autoRefreshMinutes || 0);
    if (minutes > 0) {
        const delay = randomizeAutoRefreshDelay(minutes);
        autoRefreshNextAt = Date.now() + delay;
        autoRefreshTimer = setTimeout(async () => {
            autoRefreshTimer = null;
            await refreshAll(true);
            configureAutoRefresh();
        }, delay);
    }
}

function maybeRequestNotificationPermission() {
    if (!('Notification' in window)) return;
    if (
        Notification.permission === 'default' &&
        state.settings.desktopAlertEnabled !== false &&
        (state.settings.priceAlerts || []).some(alert => alert.enabled)
    ) {
        Notification.requestPermission().catch(() => {});
    }
}

function persistActiveAlertKeys() {
    const values = [...activeAlertKeys].slice(-500);
    localStorage.setItem('price-alert-active', JSON.stringify(values));
}

function getAlertComparePrice(alert, product) {
    return normalizeAlertPriceMode(alert.priceMode || 'price') === 'unitPrice'
        ? getUnitPrice(product)
        : Number(product?.price || 0);
}

function alertInstanceKey(alert, product) {
    const alertId = String(alert.id || `${alert.keyword}|${alert.targetPrice}|${alert.priceMode || 'price'}`).trim().toLowerCase();
    const productId = String(product.id || `${product.sourceUrl || product.source || ''}|${product.name || ''}|${product.price || 0}`).trim().toLowerCase();
    return `${alertId}::${productId}`;
}

function notifyPriceAlert(alert, products) {
    const matchedProducts = [...products].sort((a,b) => getAlertComparePrice(alert, a) - getAlertComparePrice(alert, b));
    const product = matchedProducts[0];
    if (!product) return;
    const title = '价格提醒';
    const countText = matchedProducts.length > 1 ? `等 ${matchedProducts.length} 个商品` : '';
    const compareLabel = alertPriceModeLabel(alert.priceMode || 'price');
    const currentPrice = getAlertComparePrice(alert, product);
    const body = `${product.name}${countText} ${compareLabel}已到 ${formatPrice(currentPrice)}，目标 ${formatPrice(alert.targetPrice)}，库存：${stockLabel(product.stockStatus)}`;
    toast(`${alert.keyword} 到价：${product.name}${countText} ${compareLabel} ${formatPrice(currentPrice)}`, 'warning');
    if (state.settings.desktopAlertEnabled !== false) {
        api('/api/notify', {method:'POST', body:{title, message: body}}).catch(() => {});
        if (!('Notification' in window)) return;
        if (Notification.permission === 'granted') {
            new Notification(title, { body });
        } else if (Notification.permission === 'default') {
            Notification.requestPermission().then(permission => {
                if (permission === 'granted') new Notification(title, { body });
            }).catch(() => {});
        }
    }
}

function alertMatchesStock(alert, product) {
    const status = normalizeAlertStockStatus(alert.stockStatus || 'any');
    if (status === 'any') return true;
    if (status === 'available') return product.stockStatus === 'in_stock' || product.stockStatus === 'low_stock';
    return product.stockStatus === status;
}

function checkPriceAlerts(options={}) {
    const alerts = state.settings?.priceAlerts || [];
    if (!alerts.length || !state.products.length) {
        activeAlertKeys.clear();
        persistActiveAlertKeys();
        return;
    }
    const currentlyMatchedKeys = new Set();
    for (const alert of alerts) {
        if (!alert.enabled || !alert.keyword || !(Number(alert.targetPrice) > 0)) continue;
        const keyword = alert.keyword.toLowerCase();
        const matches = [];
        const newMatches = [];
        for (const product of state.products) {
            const haystack = `${product.name || ''} ${product.sourceName || ''}`.toLowerCase();
            if (!haystack.includes(keyword)) continue;
            if (getAlertComparePrice(alert, product) > Number(alert.targetPrice)) continue;
            if (!alertMatchesStock(alert, product)) continue;
            matches.push(product);
            const matchKey = alertInstanceKey(alert, product);
            currentlyMatchedKeys.add(matchKey);
            if (!activeAlertKeys.has(matchKey)) {
                newMatches.push(product);
            }
        }
        if (newMatches.length > 0) {
            notifyPriceAlert(alert, newMatches);
        }
    }
    activeAlertKeys.clear();
    for (const key of currentlyMatchedKeys) {
        activeAlertKeys.add(key);
    }
    persistActiveAlertKeys();
}

async function refreshSource(id) {
    const source = state.sources.find(s => s.id === id);
    if (!source || source.status === 'refreshing') return;
    source.status = 'refreshing'; source.failReason = ''; render();
    try { const res = await api('/api/refresh', {method:'POST', body:{id}}); applyData(res.data); render(); toast(res.ok ? `「${source.name}」刷新成功` : `「${source.name}」刷新失败`, res.ok ? 'success' : 'error'); }
    catch(e) { toast(e.message,'error'); await init(); }
}

function clearRefreshPoll() {
    if (refreshPollTimer) {
        clearTimeout(refreshPollTimer);
        refreshPollTimer = null;
    }
}

function summarizeRefreshTaskWithSkipped(task) {
    const skipped = Number(task?.skipped || 0);
    return `成功 ${task.ok || 0}，失败 ${task.failed || 0}${skipped ? `，跳过 ${skipped}` : ''}`;
}

async function pollRefreshTask(taskId) {
    clearRefreshPoll();
    try {
        const res = await api(`/api/refresh_task?id=${encodeURIComponent(taskId)}`);
        const task = res.task;
        latestRefreshTask = task || null;
        const running = task && task.status === 'running';
        applyData(res.data, {checkAlerts: !running});
        render();
        if (task && task.status === 'running') {
            activeRefreshTaskId = task.id;
            refreshPollTimer = setTimeout(() => pollRefreshTask(task.id), 1200);
            return;
        }
        activeRefreshTaskId = null;
        latestRefreshTask = null;
        renderRefreshProgress(null);
        if (task && !activeRefreshSilent) toast(`批量刷新完成：${summarizeRefreshTaskWithSkipped(task)}`, task.failed ? 'warning' : 'success');
        activeRefreshSilent = false;
    } catch(e) {
        activeRefreshTaskId = null;
        latestRefreshTask = null;
        renderRefreshProgress(null);
        if (!activeRefreshSilent) toast(e.message, 'error');
        activeRefreshSilent = false;
    }
}

async function refreshAll(silent=false) {
    if (activeRefreshTaskId) {
        if (!silent) toast('批量刷新仍在后台运行','info');
        return;
    }
    try {
        activeRefreshSilent = silent;
        if (!silent) toast('批量刷新已在后台开始','info');
        const res = await api('/api/refresh_all', {method:'POST', body:{}});
        const task = res.task;
        latestRefreshTask = task || null;
        const running = task && task.status === 'running';
        const hasRefreshWork = task && Number(task.total || 0) > 0;
        applyData(res.data, {checkAlerts: hasRefreshWork && !running});
        render();
        if (!task || task.total === 0) {
            latestRefreshTask = null;
            renderRefreshProgress(null);
            activeRefreshSilent = false;
            if (!silent) toast('没有可刷新的来源','info');
            return;
        }
        activeRefreshTaskId = task.id;
        if (task.status === 'running') {
            renderRefreshProgress(task);
            refreshPollTimer = setTimeout(() => pollRefreshTask(task.id), 1200);
        } else {
            activeRefreshTaskId = null;
            latestRefreshTask = null;
            renderRefreshProgress(null);
            if (!silent) toast(`批量刷新完成：${summarizeRefreshTaskWithSkipped(task)}`, task.failed ? 'warning' : 'success');
            activeRefreshSilent = false;
        }
    } catch(e) {
        activeRefreshTaskId = null;
        latestRefreshTask = null;
        renderRefreshProgress(null);
        activeRefreshSilent = false;
        if (!silent) toast(e.message,'error');
    }
}
async function submitImport() {
    try {
        let text = document.getElementById('modal-import-text').value.trim();
        if (!text && importSelectedFile) {
            text = (await importSelectedFile.text()).trim();
            const textEl = document.getElementById('modal-import-text');
            if (textEl) textEl.value = text;
        }
        if (!text) { toast('请输入导入内容','warning'); return; }
        const res = await api('/api/import', {method:'POST', body:{text}});
        applyData(res.data);
        hideModal();
        render();
        importSelectedFile = null;
        toast(`成功导入 ${res.added || 0} 个来源`,'success');
    } catch(e) {
        toast(e.message,'error');
    }
}
async function exportSources() {
    try {
        const res = await api('/api/export', {method:'POST', body:{}});
        toast(`已导出 ${res.filename || 'monitor_urls_export.csv'}`,'success');
    } catch(e) {
        window.location.href = authPath('/api/export');
    }
}
async function clearLogs() { try { const res = await api('/api/logs/clear', {method:'POST', body:{}}); applyData(res.data); showModal('logs'); toast('日志已清空','success'); } catch(e) { toast(e.message,'error'); } }

document.addEventListener('keydown', e => { if (e.key === 'Escape') hideModal(); if ((e.ctrlKey||e.metaKey) && e.key === 'n') { e.preventDefault(); showModal('add'); } });
async function init() {
    await loadData();
    restoreProductFilters();
    render();
}
init();
