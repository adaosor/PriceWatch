const APP_TOKEN = document.querySelector('meta[name="app-token"]')?.content || '';
const defaultSettings = {
    autoRefreshMinutes: 0,
    refreshConcurrency: 8,
    desktopAlertEnabled: true,
    randomizeRefreshInterval: true,
    batchRefreshEnabled: true,
    failureBackoffEnabled: true,
    pauseOnVerificationEnabled: true,
    priceAlerts: []
};
let savedSettings = structuredClone(defaultSettings);
let isSaving = false;

function escapeHtml(value) {
    const div = document.createElement('div');
    div.textContent = value ?? '';
    return div.innerHTML;
}

function toast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const icons = {
        success: 'fa-circle-check',
        error: 'fa-circle-xmark',
        warning: 'fa-triangle-exclamation',
        info: 'fa-circle-info'
    };
    const el = document.createElement('div');
    el.className = `toast-item ${type}`;
    el.innerHTML = `<i class="fa-solid ${icons[type] || icons.info}"></i><span>${escapeHtml(message)}</span>`;
    container.appendChild(el);
    setTimeout(() => {
        el.classList.add('out');
        setTimeout(() => el.remove(), 300);
    }, 3500);
}

async function api(path, options = {}) {
    const init = { headers: { 'Content-Type': 'application/json' }, ...options };
    init.headers = { ...init.headers, 'X-App-Token': APP_TOKEN };
    if (init.body && typeof init.body !== 'string') init.body = JSON.stringify(init.body);
    const response = await fetch(path, init);
    const text = await response.text();
    let data = {};
    try {
        data = text ? JSON.parse(text) : {};
    } catch {
        data = {};
    }
    if (!response.ok || data.ok === false) {
        throw new Error(data.error || `请求失败: ${response.status}`);
    }
    return data;
}

function normalizeAlertStockStatus(status = 'any') {
    const value = String(status || 'any');
    return ['any', 'available', 'in_stock', 'low_stock', 'out_of_stock'].includes(value) ? value : 'any';
}

function alertStockLabel(status = 'any') {
    return {
        any: '任意',
        available: '有货',
        in_stock: '充足',
        low_stock: '库存低',
        out_of_stock: '缺货'
    }[normalizeAlertStockStatus(status)] || '任意';
}

function normalizeSettings(settings = {}) {
    const autoRefreshMinutes = Math.max(0, Math.min(1440, parseInt(settings.autoRefreshMinutes || 0, 10) || 0));
    const refreshConcurrency = Math.max(1, Math.min(32, parseInt(settings.refreshConcurrency || 8, 10) || 8));
    const desktopAlertEnabled = settings.desktopAlertEnabled !== false;
    const randomizeRefreshInterval = settings.randomizeRefreshInterval !== false;
    const batchRefreshEnabled = settings.batchRefreshEnabled !== false;
    const failureBackoffEnabled = settings.failureBackoffEnabled !== false;
    const pauseOnVerificationEnabled = settings.pauseOnVerificationEnabled !== false;
    const priceAlerts = Array.isArray(settings.priceAlerts)
        ? settings.priceAlerts
            .map((alert, index) => ({
                id: String(alert.id || `alert-${Date.now()}-${index}`),
                keyword: String(alert.keyword || '').trim(),
                targetPrice: Number(alert.targetPrice || 0),
                stockStatus: normalizeAlertStockStatus(alert.stockStatus || 'any'),
                enabled: alert.enabled !== false
            }))
            .filter(alert => alert.keyword && alert.targetPrice > 0)
        : [];
    return {
        autoRefreshMinutes,
        refreshConcurrency,
        desktopAlertEnabled,
        randomizeRefreshInterval,
        batchRefreshEnabled,
        failureBackoffEnabled,
        pauseOnVerificationEnabled,
        priceAlerts
    };
}

function alertRuleRow(alert = {}) {
    const id = escapeHtml(alert.id || '');
    const keyword = escapeHtml(alert.keyword || '');
    const targetPrice = alert.targetPrice ? String(alert.targetPrice) : '';
    const stockStatus = normalizeAlertStockStatus(alert.stockStatus || 'any');
    const checked = alert.enabled !== false ? 'checked' : '';
    const stockOptions = ['any', 'available', 'in_stock', 'low_stock', 'out_of_stock']
        .map(value => `<option value="${value}" ${value === stockStatus ? 'selected' : ''}>${alertStockLabel(value)}</option>`)
        .join('');
    return `
        <div class="alert-rule-row rounded-2xl border border-border bg-surfaceAlt p-4 md:p-3" data-alert-id="${id}">
            <div class="grid grid-cols-1 md:grid-cols-[minmax(0,1.4fr)_130px_140px_72px_48px] gap-3 items-center">
                <div>
                    <label class="block text-xs uppercase tracking-[0.14em] text-txtDim mb-2 md:hidden">关键字</label>
                    <input class="input alert-keyword" placeholder="例如 iPhone、RTX 5070" value="${keyword}">
                </div>
                <div>
                    <label class="block text-xs uppercase tracking-[0.14em] text-txtDim mb-2 md:hidden">目标价格</label>
                    <input class="input alert-price" type="number" min="0" step="0.01" placeholder="目标价格" value="${escapeHtml(targetPrice)}">
                </div>
                <div>
                    <label class="block text-xs uppercase tracking-[0.14em] text-txtDim mb-2 md:hidden">库存条件</label>
                    <select class="input alert-stock">${stockOptions}</select>
                </div>
                <label class="flex items-center gap-2 md:justify-center rounded-xl border border-border bg-white px-3 py-2 md:border-0 md:bg-transparent md:px-0 md:py-0">
                    <span class="text-xs uppercase tracking-[0.14em] text-txtDim md:hidden">启用</span>
                    <input class="alert-enabled h-4 w-4" type="checkbox" ${checked}>
                </label>
                <button class="btn btn-ghost btn-sm justify-center" type="button" onclick="removeAlertRuleRow(this)" title="删除规则">
                    <i class="fa-solid fa-trash-can text-[11px]"></i>
                </button>
            </div>
        </div>`;
}

function updateAlertEmptyState() {
    const list = document.getElementById('settings-alert-list');
    const empty = document.getElementById('settings-alert-empty');
    const hasRows = !!list.querySelector('.alert-rule-row');
    empty.classList.toggle('hidden', hasRows);
}

function bindDirtyTracking(scope = document) {
    scope.querySelectorAll('input, select, textarea').forEach(element => {
        if (element.dataset.settingsBound === '1') return;
        element.dataset.settingsBound = '1';
        element.addEventListener('input', updateStatusSummary);
        element.addEventListener('change', updateStatusSummary);
    });
}

function permissionText() {
    if (!('Notification' in window)) return '当前环境不支持浏览器通知';
    if (Notification.permission === 'granted') return '已授权浏览器通知';
    if (Notification.permission === 'denied') return '通知权限已被拒绝';
    return '尚未授予通知权限';
}

function updatePermissionStatus() {
    const indicator = document.getElementById('permission-indicator');
    if (indicator) indicator.textContent = permissionText();
}

function renderSettingsForm(settings) {
    document.getElementById('settings-refresh-minutes').value = String(settings.autoRefreshMinutes);
    document.getElementById('settings-refresh-concurrency').value = String(settings.refreshConcurrency);
    const desktopAlertToggle = document.getElementById('settings-desktop-alert-enabled');
    if (desktopAlertToggle) desktopAlertToggle.checked = settings.desktopAlertEnabled !== false;
    const randomizeToggle = document.getElementById('settings-randomize-refresh-interval');
    if (randomizeToggle) randomizeToggle.checked = settings.randomizeRefreshInterval !== false;
    const batchToggle = document.getElementById('settings-batch-refresh-enabled');
    if (batchToggle) batchToggle.checked = settings.batchRefreshEnabled !== false;
    const backoffToggle = document.getElementById('settings-failure-backoff-enabled');
    if (backoffToggle) backoffToggle.checked = settings.failureBackoffEnabled !== false;
    const verificationToggle = document.getElementById('settings-pause-on-verification-enabled');
    if (verificationToggle) verificationToggle.checked = settings.pauseOnVerificationEnabled !== false;
    const list = document.getElementById('settings-alert-list');
    list.innerHTML = settings.priceAlerts.length ? settings.priceAlerts.map(alertRuleRow).join('') : '';
    bindDirtyTracking(document);
    updateAlertEmptyState();
    updatePermissionStatus();
    updateStatusSummary();
}

function readSettingsForm() {
    const autoRefreshMinutes = parseInt(document.getElementById('settings-refresh-minutes')?.value || '0', 10) || 0;
    const refreshConcurrency = parseInt(document.getElementById('settings-refresh-concurrency')?.value || '8', 10) || 8;
    const desktopAlertEnabled = document.getElementById('settings-desktop-alert-enabled')?.checked !== false;
    const randomizeRefreshInterval = document.getElementById('settings-randomize-refresh-interval')?.checked !== false;
    const batchRefreshEnabled = document.getElementById('settings-batch-refresh-enabled')?.checked !== false;
    const failureBackoffEnabled = document.getElementById('settings-failure-backoff-enabled')?.checked !== false;
    const pauseOnVerificationEnabled = document.getElementById('settings-pause-on-verification-enabled')?.checked !== false;
    const priceAlerts = [...document.querySelectorAll('.alert-rule-row')].map((row, index) => {
        const keyword = row.querySelector('.alert-keyword')?.value.trim() || '';
        const targetPrice = parseFloat(row.querySelector('.alert-price')?.value || '0') || 0;
        const stockStatus = normalizeAlertStockStatus(row.querySelector('.alert-stock')?.value || 'any');
        const enabled = row.querySelector('.alert-enabled')?.checked !== false;
        return {
            id: row.dataset.alertId || `alert-${Date.now()}-${index}`,
            keyword,
            targetPrice,
            stockStatus,
            enabled
        };
    }).filter(alert => alert.keyword && alert.targetPrice > 0);
    return normalizeSettings({
        autoRefreshMinutes,
        refreshConcurrency,
        desktopAlertEnabled,
        randomizeRefreshInterval,
        batchRefreshEnabled,
        failureBackoffEnabled,
        pauseOnVerificationEnabled,
        priceAlerts
    });
}

function addAlertRuleRow() {
    const list = document.getElementById('settings-alert-list');
    list.insertAdjacentHTML('beforeend', alertRuleRow({ enabled: true }));
    const row = list.lastElementChild;
    if (row) bindDirtyTracking(row);
    updateAlertEmptyState();
    updateStatusSummary();
}

function removeAlertRuleRow(button) {
    button.closest('.alert-rule-row')?.remove();
    updateAlertEmptyState();
    updateStatusSummary();
}

function settingsEqual(a, b) {
    return JSON.stringify(normalizeSettings(a)) === JSON.stringify(normalizeSettings(b));
}

function updateStatusSummary() {
    const current = readSettingsForm();
    const dirty = !settingsEqual(current, savedSettings);
    const enabledCount = current.priceAlerts.filter(alert => alert.enabled).length;
    const autoRefreshText = current.autoRefreshMinutes > 0 ? `${current.autoRefreshMinutes} 分钟一次` : '已关闭自动刷新';
    const concurrencyText = `${current.refreshConcurrency} 并发`;
    const desktopText = current.desktopAlertEnabled ? '桌面提醒开' : '桌面提醒关';
    const strategyText = [
        current.randomizeRefreshInterval ? '随机间隔开' : '随机间隔关',
        current.batchRefreshEnabled ? '分批轮询开' : '分批轮询关',
        current.failureBackoffEnabled ? '指数退避开' : '指数退避关',
        current.pauseOnVerificationEnabled ? '验证暂停开' : '验证暂停关'
    ].join('，');

    document.getElementById('dirty-indicator').textContent = dirty ? '有未保存修改' : '否';
    document.getElementById('enabled-alert-count').textContent = `${enabledCount} 条`;
    document.getElementById('refresh-summary').textContent = `${autoRefreshText}，${concurrencyText}，${desktopText}，${strategyText}`;
    document.title = dirty ? 'PriceWatch 设置 *' : 'PriceWatch 设置';
    window.onbeforeunload = dirty ? () => '设置尚未保存，确定要离开吗？' : null;
}

async function requestNotificationPermission() {
    if (!('Notification' in window)) {
        updatePermissionStatus();
        toast('当前环境不支持浏览器通知', 'warning');
        return;
    }
    try {
        const permission = await Notification.requestPermission();
        updatePermissionStatus();
        if (permission === 'granted') toast('通知权限已开启', 'success');
        else if (permission === 'denied') toast('通知权限被拒绝', 'warning');
        else toast('通知权限保持未授权状态', 'info');
    } catch (error) {
        updatePermissionStatus();
        toast(error.message || '通知授权失败', 'error');
    }
}

async function sendTestNotification() {
    try {
        await api('/api/notify', {
            method: 'POST',
            body: {
                title: 'PriceWatch 测试通知',
                message: '桌面通知通道正常，可用于价格提醒。'
            }
        });
        if ('Notification' in window) {
            if (Notification.permission === 'granted') {
                new Notification('PriceWatch 测试通知', { body: '浏览器通知通道正常。' });
            } else if (Notification.permission === 'default') {
                await requestNotificationPermission();
                if (Notification.permission === 'granted') {
                    new Notification('PriceWatch 测试通知', { body: '浏览器通知通道正常。' });
                }
            }
        }
        updatePermissionStatus();
        toast('测试通知已发送', 'success');
    } catch (error) {
        toast(error.message, 'error');
    }
}

async function saveSettingsPage() {
    if (isSaving) return;
    isSaving = true;
    const saveButtons = [document.getElementById('save-button-top'), ...document.querySelectorAll('button[onclick="saveSettingsPage()"]')];
    saveButtons.forEach(button => button?.setAttribute('disabled', 'disabled'));
    try {
        const settings = readSettingsForm();
        const response = await api('/api/settings', { method: 'POST', body: { settings } });
        savedSettings = normalizeSettings(response.data?.settings || response.settings || settings);
        renderSettingsForm(savedSettings);
        updateStatusSummary();
        toast('设置已保存', 'success');
    } catch (error) {
        toast(error.message, 'error');
    } finally {
        isSaving = false;
        saveButtons.forEach(button => button?.removeAttribute('disabled'));
    }
}

function resetSettingsPage() {
    renderSettingsForm(savedSettings);
    toast('已恢复为最近一次保存的设置', 'info');
}

async function init() {
    try {
        const response = await api('/api/settings');
        savedSettings = normalizeSettings(response.settings || defaultSettings);
        renderSettingsForm(savedSettings);
        updatePermissionStatus();
        updateStatusSummary();
    } catch (error) {
        toast(error.message, 'error');
    }
}

init();
