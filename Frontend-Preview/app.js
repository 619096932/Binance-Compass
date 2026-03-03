document.addEventListener('DOMContentLoaded', () => {

    /* =========================================================
       API CONFIGURATION
       ========================================================= */
    // Using relative path assuming Frontend app runs inside FastAPI /preview/ via static mounts
    // or through proxy configuration
    const API_BASE = window.__APP_CONFIG__?.apiBase || '/api/v1';

    /* =========================================================
       GLOBAL UTILS & TOASTS
       ========================================================= */
    function updateTimestamp() {
        const now = new Date();
        document.getElementById('lbl-last-update').innerHTML = `<i class="fa-regular fa-clock"></i> 最后更新: ${now.toLocaleTimeString()}`;
    }

    function showLoading(elementId, text = '加载中...') {
        const el = document.getElementById(elementId);
        if (!el) return;

        // Remove existing if any
        hideLoading(elementId);

        let overlay = document.createElement('div');
        overlay.className = 'loading-overlay';
        overlay.innerHTML = `
            <div class="loading-spinner"></div>
            <div class="loading-text">${text}</div>
        `;
        el.appendChild(overlay);
    }

    function hideLoading(elementId) {
        const el = document.getElementById(elementId);
        if (!el) return;
        const overlay = el.querySelector('.loading-overlay');
        if (overlay) overlay.remove();
    }

    const logStreamBody = document.getElementById('log-stream-body');
    const logStreamStatus = document.getElementById('log-stream-status');
    const logCurrentTask = document.getElementById('log-current-task');
    const logCurrentPhase = document.getElementById('log-current-phase');
    const logCurrentProgress = document.getElementById('log-current-progress');
    const logStreamCard = document.getElementById('log-stream-card');
    const mainContent = document.querySelector('.main-content');
    const toastStack = document.getElementById('app-toast-stack');
    const globalActionBtn = document.getElementById('btn-refresh-global');
    const ratingMobileList = document.getElementById('rating-mobile-list');
    const predictMobileList = document.getElementById('predict-mobile-list');
    const predictMobileSortCol = document.getElementById('predict-mobile-sort-col');
    const predictMobileSortDir = document.getElementById('predict-mobile-sort-dir');
    const ratingToolsSheet = document.querySelector('.rating-tools-sheet');
    const predictToolsSheet = document.querySelector('.predict-tools-sheet');
    const ratingMobileFreshnessPill = document.getElementById('rating-mobile-freshness-pill');
    const ratingMobileCountPill = document.getElementById('rating-mobile-count-pill');
    const viewportQuery = window.matchMedia('(max-width: 820px)');
    const logEntries = [];
    const MAX_LOG_LINES = 240;
    let logEventSource = null;
    let pendingManualPredict = false;
    let currentManualTaskId = null;
    let btnPredictBatch = null;
    let currentViewId = 'rating-view';

    function showToast(title, body, tone = 'info') {
        const item = document.createElement('div');
        item.className = `toast-item ${tone}`;
        const titleEl = document.createElement('div');
        titleEl.className = 'toast-title';
        titleEl.textContent = title;
        const bodyEl = document.createElement('div');
        bodyEl.className = 'toast-body';
        bodyEl.textContent = body;
        item.appendChild(titleEl);
        item.appendChild(bodyEl);
        toastStack.appendChild(item);
        window.setTimeout(() => {
            item.remove();
        }, 5200);
    }

    function updateLogStreamVisibility(viewId) {
        if (!logStreamCard) return;
        logStreamCard.classList.toggle('hidden', viewId === 'rating-view');
    }

    function resetMainContentScroll() {
        if (!mainContent) return;
        mainContent.scrollTop = 0;
        if (typeof mainContent.scrollTo === 'function') {
            mainContent.scrollTo({ top: 0, behavior: 'auto' });
        }
    }

    function buildEmptyTableRow(colspan, html, className = '') {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = colspan;
        cell.className = ['text-center', className].filter(Boolean).join(' ');
        cell.innerHTML = html;
        row.appendChild(cell);
        return row;
    }

    function formatFixed(value, digits, fallback = '0') {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) return fallback;
        return numericValue.toFixed(digits);
    }

    function formatPrice(value, fallback = '--') {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) return fallback;
        const abs = Math.abs(numericValue);
        if (abs >= 1000) return numericValue.toFixed(2);
        if (abs >= 1) return numericValue.toFixed(4);
        return numericValue.toFixed(6);
    }

    function formatPricePair(baseValue, stretchValue) {
        const base = formatPrice(baseValue, '--');
        const stretch = formatPrice(stretchValue, '--');
        return `${base} / ${stretch}`;
    }

    function formatTriggerPair(upValue, downValue) {
        const up = formatPrice(upValue, '--');
        const down = formatPrice(downValue, '--');
        return `${up} / ${down}`;
    }

    function formatRiskReward(value, fallback = '--') {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) return fallback;
        return numericValue.toFixed(2);
    }

    function formatRiskRewardPair(baseValue, stretchValue) {
        return `${formatRiskReward(baseValue)} / ${formatRiskReward(stretchValue)}`;
    }

    function formatGuidanceSource(source) {
        if (source === 'historical_projection') return '历史投影';
        if (source === 'threshold_fallback') return '阈值兜底';
        return '来源未知';
    }

    function formatGuidanceConfidence(level) {
        if (level === 'high') return '高置信';
        if (level === 'medium') return '中置信';
        return '低置信';
    }

    function buildSetupBadge(valid) {
        if (valid) return '<span class="setup-pill valid">可交易</span>';
        return '<span class="setup-pill watch">观察</span>';
    }

    function buildConfidencePill(level) {
        const label = formatGuidanceConfidence(level);
        const tone = level === 'high' ? 'high' : level === 'medium' ? 'medium' : 'low';
        return `<span class="confidence-pill ${tone}">${label}</span>`;
    }

    function buildSourcePill(source) {
        const tone = source === 'historical_projection' ? 'history' : 'fallback';
        return `<span class="source-pill ${tone}">${formatGuidanceSource(source)}</span>`;
    }

    function buildPredictContext(item) {
        const bucket = item.liquidity_bucket ? `Bucket ${item.liquidity_bucket}` : 'Bucket --';
        const upPct = Number.isFinite(Number(item.surge_trigger_pct)) ? formatSigned(item.surge_trigger_pct, 2, '%') : '--';
        const downPct = Number.isFinite(Number(item.crash_trigger_pct)) ? formatSigned(item.crash_trigger_pct, 2, '%') : '--';
        const vr = Number.isFinite(Number(item.volatility_ref)) ? formatFixed(item.volatility_ref * 100, 2, '--') : '--';
        const guidanceSamples = item.guidance_samples ?? '--';
        const confidence = formatGuidanceConfidence(item.guidance_confidence);
        const source = formatGuidanceSource(item.guidance_source);
        return {
            summary: `${confidence} / ${source}`,
            detail: `${bucket} / 多触发 ${formatPrice(item.surge_trigger_price, '--')} / 空触发 ${formatPrice(item.crash_trigger_price, '--')} / 上阈 ${upPct} / 下阈 ${downPct}`,
            extra: `波动参考 ${vr}% / 指导样本 ${guidanceSamples} / 历史置信 ${item.hist_confidence ?? '--'}`,
            trade: item.trade_summary || '观望: 当前没有形成可执行的交易计划'
        };
    }

    function clampPercent(value) {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) return 0;
        return Math.max(0, Math.min(100, numericValue));
    }

    function isMobileViewport() {
        return viewportQuery.matches;
    }

    const PREDICT_INTERVAL_ORDER = [
        '1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '6h', '8h', '12h', '1d', '3d', '1w', '1M'
    ];

    function intervalRank(interval) {
        const index = PREDICT_INTERVAL_ORDER.indexOf(interval);
        return index >= 0 ? index : PREDICT_INTERVAL_ORDER.length + 1;
    }

    function compactSymbol(symbol) {
        if (typeof symbol !== 'string') return '--';
        return symbol.endsWith('USDT') ? symbol.slice(0, -4) : symbol;
    }

    function formatSigned(value, digits = 1, suffix = '') {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) return `0.0${suffix}`;
        return `${numericValue > 0 ? '+' : ''}${numericValue.toFixed(digits)}${suffix}`;
    }

    function buildSignalBadge(signal) {
        if (signal === 'long') return '<span class="signal-badge long">做多</span>';
        if (signal === 'short') return '<span class="signal-badge short">做空</span>';
        return '<span class="signal-badge neutral">观望</span>';
    }

    function buildRiskBadge(level) {
        if (level === 'EXTREME') {
            return '<div class="risk-badge compact extreme animate-pulse">高危 (极端暴跌)</div>';
        }
        if (level === 'SURGE') {
            return '<div class="risk-badge compact safety">极大可能暴涨</div>';
        }
        return '<div class="risk-badge compact neutral">震荡 / 中性</div>';
    }

    function getPredictSortValue(item, column) {
        if (column === 'trade_setup_valid') return item.trade_setup_valid ? 1 : 0;
        if (column === 'interval') return intervalRank(item.interval);
        const value = item[column];
        if (typeof value === 'string') return value;
        const numericValue = Number(value);
        return Number.isFinite(numericValue) ? numericValue : 0;
    }

    function comparePredictItems(a, b) {
        let valA = getPredictSortValue(a, predictSortCol);
        let valB = getPredictSortValue(b, predictSortCol);

        if (typeof valA === 'string' || typeof valB === 'string') {
            valA = String(valA);
            valB = String(valB);
            const cmp = valA.localeCompare(valB);
            if (cmp !== 0) return predictSortAsc ? cmp : -cmp;
        } else {
            if (valA < valB) return predictSortAsc ? -1 : 1;
            if (valA > valB) return predictSortAsc ? 1 : -1;
        }

        const symbolCmp = String(a.symbol || '').localeCompare(String(b.symbol || ''));
        if (symbolCmp !== 0) return symbolCmp;
        return intervalRank(a.interval) - intervalRank(b.interval);
    }

    function collapseRatingToolsOnMobile() {
        if (isMobileViewport() && ratingToolsSheet) {
            ratingToolsSheet.open = false;
        }
    }

    function collapsePredictToolsOnMobile() {
        if (isMobileViewport() && predictToolsSheet) {
            predictToolsSheet.open = false;
        }
    }

    function syncMobileToolSheets() {
        if (ratingToolsSheet) {
            ratingToolsSheet.open = !isMobileViewport();
        }
        if (predictToolsSheet) {
            predictToolsSheet.open = !isMobileViewport();
        }
    }

    function setActiveFilterButtons(filter) {
        document.querySelectorAll('.filter-btn').forEach(button => {
            button.classList.toggle('active', button.getAttribute('data-filter') === filter);
        });
    }

    function updateSortDirButton(button, ascending) {
        if (!button) return;
        const icon = button.querySelector('i');
        const text = button.querySelector('span');
        if (icon) {
            icon.className = ascending
                ? 'fa-solid fa-arrow-up-short-wide'
                : 'fa-solid fa-arrow-down-wide-short';
        }
        if (text) {
            text.textContent = ascending ? '升序' : '降序';
        }
    }

    function updateRatingSortControls() {
        if (ratingMobileSortCol) {
            ratingMobileSortCol.value = ratingSortCol;
        }
        updateSortDirButton(ratingMobileSortDir, ratingSortAsc);
        document.querySelectorAll('#rating-view th.sortable').forEach(th => {
            const column = th.getAttribute('data-col');
            const icon = th.querySelector('i');
            th.classList.toggle('active', column === ratingSortCol);
            if (icon) {
                icon.className = column === ratingSortCol
                    ? (ratingSortAsc ? 'fa-solid fa-sort-up' : 'fa-solid fa-sort-down')
                    : 'fa-solid fa-sort';
            }
        });
    }

    function updatePredictSortControls() {
        if (predictMobileSortCol) {
            predictMobileSortCol.value = predictSortCol;
        }
        updateSortDirButton(predictMobileSortDir, predictSortAsc);
        document.querySelectorAll('#predict-results-container th.sortable').forEach(th => {
            const column = th.getAttribute('data-col');
            const icon = th.querySelector('i');
            th.classList.toggle('active', column === predictSortCol);
            if (icon) {
                icon.className = column === predictSortCol
                    ? (predictSortAsc ? 'fa-solid fa-sort-up' : 'fa-solid fa-sort-down')
                    : 'fa-solid fa-sort';
            }
        });
    }

    function setStreamStatus(text, state) {
        logStreamStatus.textContent = text;
        logStreamStatus.className = 'stream-connection';
        if (state) logStreamStatus.classList.add(state);
    }

    function updateLogSummary(event) {
        logCurrentTask.textContent = `${event.task_type || '--'} / ${event.task_id || '--'}`;
        logCurrentPhase.textContent = event.phase || event.status || '处理中';
        if (event.progress_total) {
            logCurrentProgress.textContent = `${event.progress_current ?? 0} / ${event.progress_total}`;
        } else {
            logCurrentProgress.textContent = '-- / --';
        }
    }

    function normalizeLogLevel(level) {
        if (level === 'error') return 'error';
        if (level === 'warn' || level === 'warning') return 'warn';
        if (level === 'success') return 'success';
        return 'info';
    }

    function createLogLine(event) {
        const line = document.createElement('div');
        const level = normalizeLogLevel(event.level);
        const eventTime = event.ts ? new Date(event.ts).toLocaleTimeString() : '--:--:--';
        const taskLabel = event.meta?.symbol && event.meta?.interval
            ? `${event.task_type}:${event.meta.symbol}/${event.meta.interval}`
            : `${event.task_type || 'task'}:${(event.task_id || '').slice(-6)}`;
        line.className = `log-line ${level}`;
        line.innerHTML = `
            <span class="log-time">${eventTime}</span>
            <span class="log-level">${level}</span>
            <span class="log-task" title="${taskLabel}">${taskLabel}</span>
            <span class="log-message">${event.message || ''}</span>
        `;
        return line;
    }

    function trimLogStreamDom() {
        while (logStreamBody.childElementCount > MAX_LOG_LINES) {
            logStreamBody.removeChild(logStreamBody.firstElementChild);
        }
    }

    function renderLogStream() {
        if (logEntries.length === 0) {
            logStreamBody.innerHTML = '<div class="log-empty">等待后台事件流...</div>';
            return;
        }

        const fragment = document.createDocumentFragment();
        logEntries.forEach(event => {
            fragment.appendChild(createLogLine(event));
        });
        logStreamBody.replaceChildren(fragment);
        logStreamBody.scrollTop = logStreamBody.scrollHeight;
    }

    function appendLogStream(event) {
        if (logEntries.length === 1 || logStreamBody.querySelector('.log-empty')) {
            renderLogStream();
            return;
        }
        logStreamBody.appendChild(createLogLine(event));
        trimLogStreamDom();
        logStreamBody.scrollTop = logStreamBody.scrollHeight;
    }

    function consumeLogEvent(event) {
        logEntries.push(event);
        if (logEntries.length > MAX_LOG_LINES) {
            logEntries.splice(0, logEntries.length - MAX_LOG_LINES);
        }
        updateLogSummary(event);
        appendLogStream(event);

        if (pendingManualPredict && event.source === 'manual_api' && event.task_type === 'predict_batch') {
            if (!currentManualTaskId) {
                currentManualTaskId = event.task_id;
            }
            if (btnPredictBatch && event.task_id === currentManualTaskId && event.progress_total) {
                btnPredictBatch.innerHTML = `<i class="fa-solid fa-wave-square"></i> 执行中 ${event.progress_current ?? 0}/${event.progress_total}`;
            }
        }
    }

    async function loadRecentLogs() {
        try {
            const res = await fetch(`${API_BASE}/logs/recent?limit=60`);
            if (!res.ok) throw new Error('log recent failed');
            const payload = await res.json();
            if (payload.code !== 200 || !Array.isArray(payload.data)) return;
            logEntries.splice(0, logEntries.length, ...payload.data);
            renderLogStream();
            if (payload.data.length > 0) {
                updateLogSummary(payload.data[payload.data.length - 1]);
            }
        } catch (error) {
            console.error('Load recent logs error', error);
        }
    }

    function connectLogStream() {
        if (logEventSource) logEventSource.close();
        setStreamStatus('连接中...', null);
        logEventSource = new EventSource(`${API_BASE}/logs/stream?limit=0`);

        logEventSource.onopen = () => {
            setStreamStatus('已连接', 'connected');
        };

        logEventSource.onmessage = (evt) => {
            try {
                consumeLogEvent(JSON.parse(evt.data));
            } catch (error) {
                console.error('Parse log event failed', error);
            }
        };

        logEventSource.onerror = () => {
            setStreamStatus('已断开，重连中...', 'disconnected');
        };
    }

    document.getElementById('btn-clear-log-stream').addEventListener('click', () => {
        logEntries.length = 0;
        renderLogStream();
        logCurrentTask.textContent = '暂无';
        logCurrentPhase.textContent = '等待中';
        logCurrentProgress.textContent = '-- / --';
    });

    loadRecentLogs();
    connectLogStream();

    function updateGlobalActionLabel(viewId) {
        if (!globalActionBtn) return;
        if (viewId === 'prediction-view') {
            globalActionBtn.innerHTML = '<i class="fa-solid fa-bolt"></i> 手动预测';
            return;
        }
        if (viewId === 'settings-view') {
            globalActionBtn.innerHTML = '<i class="fa-solid fa-rotate-right"></i> 重新加载';
            return;
        }
        globalActionBtn.innerHTML = '<i class="fa-solid fa-rotate-right"></i> 手动分析';
    }

    globalActionBtn.addEventListener('click', () => {
        if (currentViewId === 'prediction-view') {
            if (pendingManualPredict) {
                showToast('任务进行中', '当前预测任务尚未完成。', 'info');
                return;
            }
            btnPredictBatch?.click();
            return;
        }
        if (currentViewId === 'settings-view') {
            fetchConfig();
            showToast('配置已刷新', '已重新加载当前系统配置。', 'info');
            return;
        }
        if (ratingLoadInFlight) {
            showToast('分析进行中', '实时评级正在刷新，请稍候。', 'info');
            return;
        }
        showToast('开始分析', '正在手动刷新实时评级数据。', 'info');
        loadRatingData();
    });

    /* =========================================================
       1. VIEW SWITCHING LOGIC
       ========================================================= */
    const navItems = document.querySelectorAll('.nav-item');
    const views = document.querySelectorAll('.view-section');
    const viewTitle = document.getElementById('view-title');

    function switchView(targetId) {
        currentViewId = targetId;
        navItems.forEach(nav => nav.classList.remove('active'));
        views.forEach(view => view.classList.remove('active'));

        const activeNavs = document.querySelectorAll(`.nav-item[data-target="${targetId}"]`);
        if (activeNavs.length > 0) {
            activeNavs.forEach(nav => nav.classList.add('active'));
            const titleSource = activeNavs[0].querySelector('span');
            if (titleSource) {
                viewTitle.textContent = titleSource.textContent;
            }
        }

        const targetView = document.getElementById(targetId);
        if (targetView) {
            targetView.classList.add('active');
        }
        updateGlobalActionLabel(targetId);
        resetMainContentScroll();
        updateLogStreamVisibility(targetId);

        // Lazy loads when switching tabs
        if (targetId === 'settings-view') {
            fetchConfig();
        } else if (targetId === 'rating-view' && ratingData.length === 0) {
            loadRatingData();
        }
        syncRatingAutoRefreshState();
    }

    document.addEventListener('click', (event) => {
        const navItem = event.target.closest('.nav-item[data-target]');
        if (!navItem) return;
        switchView(navItem.getAttribute('data-target'));
    });

    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const navItem = event.target.closest('.nav-item[data-target]');
        if (!navItem) return;
        event.preventDefault();
        switchView(navItem.getAttribute('data-target'));
    });

    const handleViewportChange = () => {
        syncMobileToolSheets();
        renderRatingTableRows();
        if (predictResultsData.length > 0 || !predictResultsContainer.classList.contains('hidden')) {
            renderPredictResults();
        }
        updateSelectionUI();
    };
    if (typeof viewportQuery.addEventListener === 'function') {
        viewportQuery.addEventListener('change', handleViewportChange);
    } else if (typeof viewportQuery.addListener === 'function') {
        viewportQuery.addListener(handleViewportChange);
    }


    /* =========================================================
       2. REAL-TIME RATING LOGIC & SORTING (WITH API)
       ========================================================= */
    let ratingData = [];
    let ratingSortCol = 'score';
    let ratingSortAsc = false;
    let ratingFilter = 'all'; // all, long, short
    let ratingSymbolsQuery = '';

    // Pagination state (Backend-driven)
    let currentPage = 1;
    let itemsPerPage = 10;
    let totalItems = 0;

    // Selection state
    let selectedSet = new Set();
    let lastRatingSymbolSignature = '';

    const ratingFreshnessBadge = document.getElementById('rating-freshness-badge');
    const ratingGeneratedAt = document.getElementById('rating-generated-at');
    const ratingAvgGap = document.getElementById('rating-avg-gap');
    const ratingLag = document.getElementById('rating-lag');
    const ratingMobileSortCol = document.getElementById('rating-mobile-sort-col');
    const ratingMobileSortDir = document.getElementById('rating-mobile-sort-dir');
    const ratingSymbolsInput = document.getElementById('rating-symbols-query');
    const ratingAutoToggle = document.getElementById('rating-auto-toggle');
    const ratingAutoMinutesInput = document.getElementById('rating-auto-minutes');
    const ratingAlertThresholdInput = document.getElementById('rating-alert-threshold');
    const ratingAutoStatus = document.getElementById('rating-auto-status');
    let ratingLoadInFlight = false;
    let ratingAutoRefreshTimer = null;
    let ratingLastScoreMap = new Map();

    function resetRatingAutoControls() {
        ratingAutoToggle.checked = false;
        clearRatingAutoRefreshTimer();
        updateRatingAutoStatus('自动更新已关闭');
    }

    function formatDateTime(isoText) {
        if (!isoText) return '--';
        const date = new Date(isoText);
        if (Number.isNaN(date.getTime())) return isoText;
        return date.toLocaleString();
    }

    function formatDuration(seconds) {
        if (!Number.isFinite(seconds) || seconds < 0) return '--';
        if (seconds < 60) return `${Math.round(seconds)}秒`;
        if (seconds < 3600) return `${Math.round(seconds / 60)}分钟`;
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.round((seconds % 3600) / 60);
        return minutes > 0 ? `${hours}小时${minutes}分钟` : `${hours}小时`;
    }

    function parsePositiveNumber(rawValue, fallbackValue, minimum = 0) {
        const parsed = Number.parseFloat(rawValue);
        if (!Number.isFinite(parsed)) return fallbackValue;
        return Math.max(parsed, minimum);
    }

    function currentAutoRefreshMinutes() {
        const minutes = parsePositiveNumber(ratingAutoMinutesInput.value, 3, 1);
        ratingAutoMinutesInput.value = String(minutes);
        return minutes;
    }

    function currentAlertThreshold() {
        const threshold = parsePositiveNumber(ratingAlertThresholdInput.value, 3, 0.1);
        ratingAlertThresholdInput.value = String(threshold);
        return threshold;
    }

    function updateRatingAutoStatus(text) {
        ratingAutoStatus.textContent = text;
    }

    function buildRatingScoreMap(items) {
        return new Map(items.map(item => [item.symbol, Number(item.score || 0)]));
    }

    function maybeNotifyScoreJump(nextItems) {
        if (!ratingAutoToggle.checked) return;
        const threshold = currentAlertThreshold();
        if (!(threshold > 0)) return;

        const alerts = nextItems
            .map(item => {
                const previous = ratingLastScoreMap.get(item.symbol);
                if (!Number.isFinite(previous)) return null;
                const delta = Number(item.score || 0) - previous;
                if (delta < threshold) return null;
                return { symbol: item.symbol, delta, score: Number(item.score || 0) };
            })
            .filter(Boolean);

        if (alerts.length === 0) return;

        const preview = alerts
            .slice(0, 3)
            .map(item => `${item.symbol} +${item.delta.toFixed(1)}`)
            .join('，');
        const body = alerts.length > 3 ? `${preview}，另外还有 ${alerts.length - 3} 个交易对` : preview;
        showToast('评分跃升提醒', body, 'warn');

        if ('Notification' in window && Notification.permission === 'granted') {
            new Notification('实时评级提醒', { body });
        }
    }

    function clearRatingAutoRefreshTimer() {
        if (ratingAutoRefreshTimer) {
            window.clearTimeout(ratingAutoRefreshTimer);
            ratingAutoRefreshTimer = null;
        }
    }

    async function requestBrowserNotificationPermission() {
        if (!('Notification' in window)) return;
        if (Notification.permission !== 'default') return;
        try {
            await Notification.requestPermission();
        } catch (error) {
            console.error('Notification permission error', error);
        }
    }

    function scheduleRatingAutoRefresh() {
        clearRatingAutoRefreshTimer();
        if (!ratingAutoToggle.checked) {
            updateRatingAutoStatus('自动更新已关闭');
            return;
        }
        if (currentViewId !== 'rating-view') {
            updateRatingAutoStatus('自动更新已暂停，返回评级页后恢复');
            return;
        }
        if (document.hidden) {
            updateRatingAutoStatus('页面在后台，自动更新已暂停');
            return;
        }
        const minutes = currentAutoRefreshMinutes();
        const threshold = currentAlertThreshold();
        updateRatingAutoStatus(`每 ${minutes} 分钟更新，提醒阈值 ${threshold} 分`);
        ratingAutoRefreshTimer = window.setTimeout(async () => {
            updateRatingAutoStatus('自动更新执行中...');
            await loadRatingData({ isAuto: true });
        }, minutes * 60 * 1000);
    }

    function syncRatingAutoRefreshState() {
        clearRatingAutoRefreshTimer();
        scheduleRatingAutoRefresh();
    }

    function updateLeaderboardFreshness(payload) {
        const freshness = payload?.freshness || {};
        const isStale = !!freshness.is_stale;
        ratingFreshnessBadge.textContent = isStale ? '数据已过期' : '数据新鲜';
        ratingFreshnessBadge.className = `freshness-badge ${isStale ? 'stale' : 'fresh'}`;
        ratingGeneratedAt.textContent = `生成时间 ${formatDateTime(payload.generated_at || freshness.generated_at)}`;
        ratingAvgGap.textContent = `平均间隔 ${formatDuration(freshness.average_gap_seconds)}`;
        ratingLag.textContent = `当前延迟 ${formatDuration(freshness.lag_seconds)} / 阈值 ${formatDuration(freshness.stale_threshold_seconds)}`;
        if (ratingMobileFreshnessPill) {
            ratingMobileFreshnessPill.textContent = isStale ? '已过期' : '新鲜';
            ratingMobileFreshnessPill.className = `mobile-tools-pill ${isStale ? 'stale' : 'fresh'}`;
        }
    }

    function buildScoreSparkline(item) {
        const values = Array.isArray(item.score_history) ? item.score_history : [];
        if (values.length < 2) {
            return '<div class="score-trend-wrap"><span class="score-trend-caption">样本不足</span></div>';
        }

        const width = 108;
        const height = 32;
        const padding = 3;
        const min = Math.min(...values);
        const max = Math.max(...values);
        const span = Math.max(max - min, 1);
        const stepX = values.length > 1 ? (width - padding * 2) / (values.length - 1) : 0;
        const points = values.map((value, index) => {
            const x = padding + stepX * index;
            const y = height - padding - ((value - min) / span) * (height - padding * 2);
            return `${x.toFixed(2)},${y.toFixed(2)}`;
        }).join(' ');
        const growth = Number(item.score_growth || 0);
        const strokeWidth = Math.min(1.4 + Math.max(growth, 0) / 4, 4.8).toFixed(2);
        const strokeColor = growth > 0 ? '#00ff88' : growth < 0 ? '#ff2a5f' : '#94a3b8';
        const lastPoint = points.split(' ').slice(-1)[0].split(',');
        const lastValue = values[values.length - 1].toFixed(1);
        return `
            <div class="score-trend-wrap">
                <svg class="score-sparkline" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true">
                    <polyline points="${points}" fill="none" stroke="${strokeColor}" stroke-width="${strokeWidth}" stroke-linecap="round" stroke-linejoin="round"></polyline>
                    <circle cx="${lastPoint[0]}" cy="${lastPoint[1]}" r="2.6" fill="${strokeColor}"></circle>
                </svg>
                <span class="score-trend-caption">${values[0].toFixed(1)} → ${lastValue}</span>
            </div>
        `;
    }

    function renderMobileRatingCards() {
        if (!ratingMobileList) return;

        if (ratingData.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'mobile-empty-state';
            empty.textContent = '暂无符合条件的数据';
            ratingMobileList.replaceChildren(empty);
            return;
        }

        const fragment = document.createDocumentFragment();
        ratingData.forEach(item => {
            const trendClass = item.trend_htf > 0 ? 'txt-green' : 'txt-red';
            const trendLtfClass = item.trend_ltf > 0 ? 'txt-green' : 'txt-red';
            const growthTone = item.score_growth > 0 ? 'positive' : item.score_growth < 0 ? 'negative' : 'neutral';
            const oiClass = item.oi_growth > 0 ? 'txt-green' : 'txt-red';
            const isChecked = selectedSet.has(item.symbol) ? 'checked' : '';
            const scoreWidth = clampPercent(item.score);
            const card = document.createElement('article');
            card.className = 'mobile-rating-card';
            card.innerHTML = `
                <div class="mobile-card-top">
                    <div class="mobile-card-head">
                        <div class="mobile-card-symbol-row">
                            <span class="mobile-card-rank">#${item.rank}</span>
                            <span class="mobile-card-symbol">${item.symbol}</span>
                            ${buildSignalBadge(item.signal)}
                        </div>
                        <span class="mobile-card-subtitle">
                            均分 ${formatFixed(item.score_mean, 1, '0.0')} · 信号强度 ${formatFixed(item.signal_strength, 1, '0.0')}
                        </span>
                    </div>
                    <label class="mobile-card-select checkbox-col">
                        <input type="checkbox" class="row-checkbox" value="${item.symbol}" ${isChecked}>
                    </label>
                </div>
                <div class="mobile-score-row">
                    <div class="mobile-score-main">
                        <div class="score-value">${formatFixed(item.score, 1, '0.0')}</div>
                        <div class="score-progress"><div class="score-bar" style="width: ${scoreWidth}%"></div></div>
                        <div class="mobile-score-meta">
                            <span class="mobile-score-delta ${growthTone}">${formatSigned(item.score_growth, 1)}</span>
                            <span class="interval-chip">涨 ${formatFixed(item.predict_surge, 1, '0.0')}%</span>
                            <span class="interval-chip">跌 ${formatFixed(item.predict_crash, 1, '0.0')}%</span>
                        </div>
                    </div>
                    <div class="mobile-card-spark">${buildScoreSparkline(item)}</div>
                </div>
                <div class="mobile-card-grid">
                    <div class="mobile-metric">
                        <span class="mobile-metric-label">大级别趋势</span>
                        <span class="mobile-metric-value ${trendClass}">${formatSigned(item.trend_htf, 4)}</span>
                    </div>
                    <div class="mobile-metric">
                        <span class="mobile-metric-label">小级别趋势</span>
                        <span class="mobile-metric-value ${trendLtfClass}">${formatSigned(item.trend_ltf, 4)}</span>
                    </div>
                    <div class="mobile-metric">
                        <span class="mobile-metric-label">波 / 流</span>
                        <span class="mobile-metric-value">${formatFixed(item.volatility, 3, '0.000')} / ${formatFixed(item.liquidity, 3, '0.000')}</span>
                    </div>
                    <div class="mobile-metric">
                        <span class="mobile-metric-label">OI 增长</span>
                        <span class="mobile-metric-value ${oiClass}">${formatSigned(item.oi_growth, 1, '%')}</span>
                    </div>
                </div>
            `;
            fragment.appendChild(card);
        });
        ratingMobileList.replaceChildren(fragment);
    }

    async function loadRatingData(options = {}) {
        if (ratingLoadInFlight) {
            if (options.isAuto) scheduleRatingAutoRefresh();
            return;
        }
        ratingLoadInFlight = true;
        try {
            await Promise.all([
                fetchRegime(),
                fetchLeaderboard(options)
            ]);
            updateTimestamp();
        } finally {
            ratingLoadInFlight = false;
            scheduleRatingAutoRefresh();
        }
    }

    async function fetchRegime() {
        showLoading('regime-glass-card', '分析市场状态...');
        showLoading('rec-glass-card', '生成建议...');
        try {
            const res = await fetch(`${API_BASE}/rating/regime`);
            if (!res.ok) throw new Error('API request failed');
            const data = await res.json();

            if (data.code === 200 && data.data) {
                const r = data.data;
                const statusEl = document.getElementById('regime-status-lbl');
                statusEl.textContent = r.status_label;
                statusEl.className = 'regime-status'; // reset
                if (r.status === 'bullish') statusEl.classList.add('bullish', 'txt-green');
                else if (r.status === 'bearish') statusEl.classList.add('txt-red');
                else statusEl.style.color = 'white';

                document.getElementById('regime-confidence-lbl').textContent = `置信度 ${(r.confidence * 100).toFixed(1)}%`;

                const sEl = document.getElementById('regime-strength');
                sEl.textContent = r.strength_index > 0 ? `+${r.strength_index.toFixed(2)}` : r.strength_index.toFixed(2);
                sEl.className = 'value ' + (r.strength_index > 0 ? 'txt-green' : 'txt-red');

                const bEl = document.getElementById('regime-breadth');
                bEl.textContent = r.breadth_index > 0 ? `+${(r.breadth_index * 100).toFixed(1)}%` : `${(r.breadth_index * 100).toFixed(1)}%`;
                bEl.className = 'value ' + (r.breadth_index > 0 ? 'txt-green' : 'txt-red');

                document.getElementById('regime-vol').textContent = r.volatility_regime;

                const recBadge = document.getElementById('rec-status-badge');
                if (r.trade_recommendation === 'long') {
                    recBadge.textContent = '建议做多 (LONG)';
                    recBadge.className = 'rec-badge trade-long';
                } else if (r.trade_recommendation === 'short') {
                    recBadge.textContent = '建议做空 (SHORT)';
                    recBadge.className = 'rec-badge'; // default style overriding or add custom short style
                    recBadge.style.background = 'var(--red-glow)';
                    recBadge.style.color = 'var(--red-neon)';
                    recBadge.style.borderColor = 'var(--red-neon)';
                } else {
                    recBadge.textContent = '建议观望 (WAIT)';
                    recBadge.className = 'rec-badge';
                    recBadge.style.background = 'rgba(255,255,255,0.1)';
                    recBadge.style.color = 'white';
                    recBadge.style.borderColor = 'gray';
                }

                document.getElementById('rec-status-desc').textContent = r.recommendation_desc || r.summary;
            }
        } catch (e) { console.error('Error fetching regime: ', e); }
        finally {
            hideLoading('regime-glass-card');
            hideLoading('rec-glass-card');
        }
    }

    async function fetchLeaderboard(options = {}) {
        showLoading('leaderboard-glass-card', '拉取 Top 评分数据...');
        try {
            // Un-check select all
            document.getElementById('select-all-rating').checked = false;

            // Re-render empty skeleton
            document.getElementById('rating-table-body').replaceChildren(
                buildEmptyTableRow(15, '<i class="fa-solid fa-spinner fa-spin"></i> 加载中...', 'loading-row')
            );
            if (ratingMobileList && isMobileViewport()) {
                const loadingState = document.createElement('div');
                loadingState.className = 'mobile-empty-state';
                loadingState.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 正在加载榜单...';
                ratingMobileList.replaceChildren(loadingState);
            }
            if (ratingMobileCountPill) {
                ratingMobileCountPill.textContent = '加载中';
            }

            const params = new URLSearchParams({
                page: currentPage,
                size: itemsPerPage,
                sort_col: ratingSortCol,
                sort_desc: !ratingSortAsc,
                filter: ratingFilter
            });
            if (ratingSymbolsQuery.trim().length > 0) {
                params.set('symbols', ratingSymbolsQuery.trim());
            }

            const res = await fetch(`${API_BASE}/rating/leaderboard?${params.toString()}`);
            if (!res.ok) throw new Error('API error');
            const data = await res.json();

            if (data.code === 200 && data.data) {
                totalItems = data.data.total;
                currentPage = data.data.page;
                const nextItems = data.data.items || [];
                const nextSignature = nextItems
                    .map(item => item.symbol)
                    .filter(Boolean)
                    .sort()
                    .join('|');
                if (lastRatingSymbolSignature && lastRatingSymbolSignature !== nextSignature) {
                    clearRatingSelection();
                }
                lastRatingSymbolSignature = nextSignature;
                if (options.isAuto) {
                    maybeNotifyScoreJump(nextItems);
                }
                ratingLastScoreMap = buildRatingScoreMap(nextItems);
                ratingData = nextItems;

                document.getElementById('rating-total-count').textContent = `(共 ${totalItems} 币种)`;
                if (ratingMobileCountPill) {
                    ratingMobileCountPill.textContent = `${totalItems} 币`;
                }
                updateLeaderboardFreshness(data.data);
                renderRatingTableRows();
                updatePaginationInfo();
            }
        } catch (e) {
            console.error('Error fetching leaderboard', e);
            document.getElementById('rating-table-body').replaceChildren(
                buildEmptyTableRow(15, '请求后端失败', 'txt-red')
            );
            if (ratingMobileList) {
                const errorState = document.createElement('div');
                errorState.className = 'mobile-empty-state txt-red';
                errorState.textContent = '请求后端失败';
                ratingMobileList.replaceChildren(errorState);
            }
            if (ratingMobileCountPill) {
                ratingMobileCountPill.textContent = '异常';
            }
        } finally {
            hideLoading('leaderboard-glass-card');
        }
    }

    function renderRatingTableRows() {
        const tbody = document.getElementById('rating-table-body');

        if (isMobileViewport()) {
            tbody.replaceChildren();
            renderMobileRatingCards();
            bindRowCheckboxes();
            updateSelectionUI();
            return;
        }

        if (ratingMobileList) {
            ratingMobileList.replaceChildren();
        }

        if (ratingData.length === 0) {
            tbody.replaceChildren(buildEmptyTableRow(15, '暂无符合条件的数据'));
            return;
        }

        const fragment = document.createDocumentFragment();
        ratingData.forEach(item => {
            const trendClass = item.trend_htf > 0 ? 'txt-green' : 'txt-red';
            const trendLtfClass = item.trend_ltf > 0 ? 'txt-green' : 'txt-red';
            const growthClass = item.score_growth > 0 ? 'txt-green' : 'txt-red';
            const oiClass = item.oi_growth > 0 ? 'txt-green' : 'txt-red';

            const signalBadge = buildSignalBadge(item.signal);

            const isChecked = selectedSet.has(item.symbol) ? 'checked' : '';

            // Guard rails on data formatting based on strict APIs
            const scoreF = formatFixed(item.score, 1, '0.0');
            const scoreGrF = formatFixed(item.score_growth, 1, '0.0');
            const scoreMF = formatFixed(item.score_mean, 1, '0.0');
            const sigStgF = formatFixed(item.signal_strength, 1, '0.0');
            const trdHtF = formatFixed(item.trend_htf, 4, '0.0000');
            const trdLtF = formatFixed(item.trend_ltf, 4, '0.0000');
            const volF = formatFixed(item.volatility, 3, '0.000');
            const liqF = formatFixed(item.liquidity, 3, '0.000');
            const scoreWidth = clampPercent(item.score);

            const row = document.createElement('tr');
            row.innerHTML = `
                <td class="checkbox-col"><input type="checkbox" class="row-checkbox" value="${item.symbol}" ${isChecked}></td>
                <td>#${item.rank}</td>
                <td class="symbol-cell">${item.symbol}</td>
                <td class="text-right">
                    <div class="score-value">${scoreF}</div>
                    <div class="score-progress rating-score-progress"><div class="score-bar" style="width: ${scoreWidth}%"></div></div>
                </td>
                <td class="text-right ${growthClass}">${item.score_growth > 0 ? '+' : ''}${scoreGrF}</td>
                <td class="text-right text-muted">${scoreMF}</td>
                <td class="text-center">${buildScoreSparkline(item)}</td>
                <td class="text-right mono-cell">${sigStgF}</td>
                <td class="text-right ${trendClass}">${item.trend_htf > 0 ? '+' : ''}${trdHtF}</td>
                <td class="text-right ${trendLtfClass}">${item.trend_ltf > 0 ? '+' : ''}${trdLtF}</td>
                <td class="text-right txt-green probability-cell">${formatFixed(item.predict_surge, 1, '0.0')}%</td>
                <td class="text-right txt-red probability-cell">${formatFixed(item.predict_crash, 1, '0.0')}%</td>
                <td class="text-right dim-cell">${volF} / ${liqF}</td>
                <td class="text-right ${oiClass}">${item.oi_growth > 0 ? '+' : ''}${formatFixed(item.oi_growth, 1, '0.0')}%</td>
                <td class="text-right">${signalBadge}</td>
            `;
            fragment.appendChild(row);
        });
        tbody.replaceChildren(fragment);

        bindRowCheckboxes();
        updateSelectionUI();
    }

    // Filters Event logic
    document.querySelectorAll('.filter-btn').forEach(btn => {
        btn.addEventListener('click', (e) => {
            const nextFilter = e.currentTarget.getAttribute('data-filter');
            setActiveFilterButtons(nextFilter);
            ratingFilter = nextFilter;
            currentPage = 1;
            fetchLeaderboard();
            collapseRatingToolsOnMobile();
        });
    });

    function submitRatingSymbolsQuery() {
        ratingSymbolsQuery = ratingSymbolsInput.value.trim();
        currentPage = 1;
        fetchLeaderboard();
        collapseRatingToolsOnMobile();
    }

    document.getElementById('btn-rating-query').addEventListener('click', submitRatingSymbolsQuery);
    document.getElementById('btn-rating-query-reset').addEventListener('click', () => {
        ratingSymbolsInput.value = '';
        ratingSymbolsQuery = '';
        currentPage = 1;
        fetchLeaderboard();
        collapseRatingToolsOnMobile();
    });
    ratingSymbolsInput.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            submitRatingSymbolsQuery();
        }
    });

    ratingAutoToggle.addEventListener('change', async () => {
        if (ratingAutoToggle.checked) {
            await requestBrowserNotificationPermission();
            showToast('自动更新已开启', `实时评级将按 ${currentAutoRefreshMinutes()} 分钟周期刷新`, 'info');
        } else {
            showToast('自动更新已关闭', '已停止周期刷新与分值跃升提醒', 'info');
        }
        syncRatingAutoRefreshState();
    });

    ratingAutoMinutesInput.addEventListener('change', () => {
        currentAutoRefreshMinutes();
        syncRatingAutoRefreshState();
    });

    ratingAlertThresholdInput.addEventListener('change', () => {
        const threshold = currentAlertThreshold();
        updateRatingAutoStatus(
            ratingAutoToggle.checked
                ? `每 ${currentAutoRefreshMinutes()} 分钟更新，提醒阈值 ${threshold} 分`
                : '自动更新已关闭'
        );
    });

    document.addEventListener('visibilitychange', () => {
        syncRatingAutoRefreshState();
    });

    // Pagination Controls
    function updatePaginationInfo() {
        const totalPages = Math.ceil(totalItems / itemsPerPage) || 1;
        document.getElementById('page-indicator').textContent = '第 ' + currentPage + ' / ' + totalPages + ' 页';

        document.getElementById('btn-prev-page').disabled = (currentPage === 1);
        document.getElementById('btn-next-page').disabled = (currentPage === totalPages);
    }

    document.getElementById('rating-page-size').addEventListener('change', (e) => {
        itemsPerPage = parseInt(e.target.value);
        currentPage = 1;
        fetchLeaderboard();
        collapseRatingToolsOnMobile();
    });

    document.getElementById('btn-prev-page').addEventListener('click', () => {
        if (currentPage > 1) { currentPage--; fetchLeaderboard(); }
    });

    document.getElementById('btn-next-page').addEventListener('click', () => {
        const totalPages = Math.ceil(totalItems / itemsPerPage);
        if (currentPage < totalPages) { currentPage++; fetchLeaderboard(); }
    });

    ratingMobileSortCol?.addEventListener('change', (event) => {
        ratingSortCol = event.target.value;
        if (ratingSortCol === 'rank') {
            ratingSortAsc = true;
        }
        updateRatingSortControls();
        currentPage = 1;
        fetchLeaderboard();
        collapseRatingToolsOnMobile();
    });

    ratingMobileSortDir?.addEventListener('click', () => {
        ratingSortAsc = !ratingSortAsc;
        updateRatingSortControls();
        currentPage = 1;
        fetchLeaderboard();
        collapseRatingToolsOnMobile();
    });

    // Bind Sorting Events
    document.querySelectorAll('#rating-view th.sortable').forEach(th => {
        th.addEventListener('click', () => {
            const col = th.getAttribute('data-col');
            if (ratingSortCol === col) {
                ratingSortAsc = !ratingSortAsc;
            } else {
                ratingSortCol = col;
                ratingSortAsc = false;
                if (col === 'rank') ratingSortAsc = true;
            }
            updateRatingSortControls();
            currentPage = 1;
            fetchLeaderboard();
        });
    });

    // Selection / Checkbox logic
    const selectAllCheckbox = document.getElementById('select-all-rating');
    const jumpBtn = document.getElementById('btn-jump-predict');
    const selectCountLabel = document.getElementById('selected-count');

    function updateSelectionUI() {
        if (selectedSet.size > 0) {
            jumpBtn.classList.remove('hidden');
            selectCountLabel.textContent = selectedSet.size;
        } else {
            jumpBtn.classList.add('hidden');
            selectCountLabel.textContent = '0';
        }

        const checkboxes = document.querySelectorAll('.row-checkbox');
        let allChecked = checkboxes.length > 0;
        checkboxes.forEach(cb => { if (!cb.checked) allChecked = false; });
        selectAllCheckbox.checked = allChecked;
    }

    function clearRatingSelection() {
        selectedSet.clear();
        selectAllCheckbox.checked = false;
        updateSelectionUI();
    }

    function bindRowCheckboxes() {
        const checkboxes = document.querySelectorAll('.row-checkbox');
        checkboxes.forEach(cb => {
            cb.addEventListener('change', (e) => {
                if (e.target.checked) selectedSet.add(e.target.value);
                else selectedSet.delete(e.target.value);
                updateSelectionUI();
            });
        });
    }

    selectAllCheckbox.addEventListener('change', (e) => {
        const checkboxes = document.querySelectorAll('.row-checkbox');
        checkboxes.forEach(cb => {
            cb.checked = e.target.checked;
            if (e.target.checked) selectedSet.add(cb.value);
            else selectedSet.delete(cb.value);
        });
        updateSelectionUI();
    });

    jumpBtn.addEventListener('click', () => {
        const symbolArray = Array.from(selectedSet);
        const symbolString = symbolArray.join(' ');

        const predInput = document.getElementById('predict-symbols-input');

        if (predInput.value.trim().length > 0) {
            predInput.value = predInput.value + ' ' + symbolString;
            let uniqueItems = [...new Set(predInput.value.split(/[ ,]+/).filter(x => x))].join(' ');
            predInput.value = uniqueItems;
        } else {
            predInput.value = symbolString;
        }

        switchView('prediction-view');
        if (typeof predInput.focus === 'function') {
            try {
                predInput.focus({ preventScroll: true });
            } catch (error) {
                predInput.focus();
            }
        }
        resetMainContentScroll();

        predInput.style.transition = 'box-shadow 0.3s';
        predInput.style.boxShadow = '0 0 0 4px var(--primary-glow)';
        setTimeout(() => predInput.style.boxShadow = '', 1000);
    });

    // Init UI default sorting style indicator
    setActiveFilterButtons(ratingFilter);
    syncMobileToolSheets();
    updateRatingSortControls();
    updateGlobalActionLabel(currentViewId);
    updateSelectionUI();
    updateLogStreamVisibility(currentViewId);
    resetRatingAutoControls();

    window.addEventListener('pageshow', () => {
        syncMobileToolSheets();
        resetRatingAutoControls();
    });

    // First load
    if (document.getElementById('rating-view').classList.contains('active')) {
        loadRatingData();
    }


    /* =========================================================
       3. PRICE PREDICTION LOGIC (BATCH PROCESSING API)
       ========================================================= */
    btnPredictBatch = document.getElementById('btn-predict-batch');
    const inputSymbolsPred = document.getElementById('predict-symbols-input');
    const predictResultsContainer = document.getElementById('predict-results-container');
    const predictTbody = document.getElementById('predict-table-body');
    const predictBoardContainer = document.getElementById('predict-board-container');
    const predictSymbolTabs = document.getElementById('predict-symbol-tabs');
    const predictViewSwitch = document.getElementById('predict-view-switch');
    const predictResultsMeta = document.getElementById('predict-results-meta');
    const predictDesktopTable = predictResultsContainer?.querySelector('.desktop-table');

    let predictResultsData = [];
    let predictSortCol = 'trade_setup_valid';
    let predictSortAsc = false;
    let predictViewMode = 'table';
    let predictSymbolFilter = 'ALL';
    updatePredictSortControls();

    function getFilteredPredictResults() {
        const filtered = predictSymbolFilter === 'ALL'
            ? predictResultsData
            : predictResultsData.filter(item => item.symbol === predictSymbolFilter);
        return [...filtered].sort(comparePredictItems);
    }

    function renderPredictViewControls(visibleItems = getFilteredPredictResults()) {
        const symbolCounts = new Map();
        predictResultsData.forEach(item => {
            symbolCounts.set(item.symbol, (symbolCounts.get(item.symbol) || 0) + 1);
        });
        const sortedSymbols = [...symbolCounts.keys()].sort((a, b) => a.localeCompare(b));
        if (predictSymbolFilter !== 'ALL' && !symbolCounts.has(predictSymbolFilter)) {
            predictSymbolFilter = 'ALL';
        }

        if (predictViewSwitch) {
            predictViewSwitch.innerHTML = `
                <button type="button" class="predict-view-btn ${predictViewMode === 'table' ? 'active' : ''}" data-predict-view="table">全部表格</button>
                <button type="button" class="predict-view-btn ${predictViewMode === 'board' ? 'active' : ''}" data-predict-view="board">分栏聚合</button>
            `;
        }

        if (predictSymbolTabs) {
            const chips = [
                `<button type="button" class="predict-symbol-chip ${predictSymbolFilter === 'ALL' ? 'active' : ''}" data-predict-symbol="ALL">全部<span class="predict-symbol-chip-count">${predictResultsData.length}</span></button>`
            ];
            sortedSymbols.forEach(symbol => {
                chips.push(
                    `<button type="button" class="predict-symbol-chip ${predictSymbolFilter === symbol ? 'active' : ''}" data-predict-symbol="${symbol}">${symbol}<span class="predict-symbol-chip-count">${symbolCounts.get(symbol)}</span></button>`
                );
            });
            predictSymbolTabs.innerHTML = chips.join('');
        }

        if (predictResultsMeta) {
            if (predictResultsData.length === 0) {
                predictResultsMeta.textContent = '等待预测结果';
                return;
            }
            const symbolScope = predictSymbolFilter === 'ALL'
                ? `全部 ${symbolCounts.size} 个交易对`
                : `${predictSymbolFilter} 多周期视图`;
            const viewLabel = predictViewMode === 'board' ? '分栏聚合' : (isMobileViewport() ? '移动卡片' : '表格总览');
            predictResultsMeta.textContent = `${visibleItems.length} / ${predictResultsData.length} 条结果 · ${symbolScope} · ${viewLabel}`;
        }
    }

    function renderMobilePredictCards(items) {
        if (!predictMobileList) return;

        if (items.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'mobile-empty-state';
            empty.textContent = '当前筛选下没有预测结果';
            predictMobileList.replaceChildren(empty);
            return;
        }

        const fragment = document.createDocumentFragment();
        items.forEach(item => {
            const context = buildPredictContext(item);
            const card = document.createElement('article');
            card.className = 'mobile-predict-card';
            card.innerHTML = `
                <div class="terminal-card-top">
                    <div class="terminal-symbol-stack">
                        <div class="mobile-card-symbol-row">
                            <span class="mobile-card-symbol">${compactSymbol(item.symbol)}</span>
                            <span class="interval-chip">${item.interval}</span>
                        </div>
                        <span class="terminal-card-status">${(item.status || 'ok').toUpperCase()}</span>
                    </div>
                    <div class="terminal-card-actions">
                        ${buildSignalBadge(item.trade_bias)}
                        ${buildSetupBadge(item.trade_setup_valid)}
                    </div>
                </div>
                <div class="terminal-prob-row">
                    <div class="terminal-prob-chip long">
                        <span class="terminal-prob-label">涨</span>
                        <span class="terminal-prob-value">${formatFixed(item.surge_prob, 1, '0.0')}%</span>
                    </div>
                    <div class="terminal-prob-chip short">
                        <span class="terminal-prob-label">跌</span>
                        <span class="terminal-prob-value">${formatFixed(item.crash_prob, 1, '0.0')}%</span>
                    </div>
                </div>
                <div class="terminal-stat-grid">
                    <div class="terminal-stat-cell">
                        <span class="terminal-stat-key">入场</span>
                        <span class="terminal-stat-val">${formatPrice(item.entry_trigger_price, '--')}</span>
                    </div>
                    <div class="terminal-stat-cell">
                        <span class="terminal-stat-key">RR</span>
                        <span class="terminal-stat-val">${formatRiskReward(item.risk_reward_base)}</span>
                    </div>
                    <div class="terminal-stat-cell">
                        <span class="terminal-stat-key">TP1</span>
                        <span class="terminal-stat-val">${formatPrice(item.take_profit_price_base, '--')}</span>
                    </div>
                    <div class="terminal-stat-cell">
                        <span class="terminal-stat-key">SL1</span>
                        <span class="terminal-stat-val">${formatPrice(item.stop_loss_price_base, '--')}</span>
                    </div>
                </div>
                <div class="terminal-card-footer">
                    <span class="mobile-card-meta mobile-pill-row">${buildConfidencePill(item.guidance_confidence)} ${buildSourcePill(item.guidance_source)}</span>
                    <span class="terminal-footer-text">${item.liquidity_bucket ? `Bucket ${item.liquidity_bucket}` : 'Bucket --'} / 样本 ${item.guidance_samples ?? '--'}</span>
                    <span class="terminal-footer-text">${context.trade}</span>
                </div>
            `;
            fragment.appendChild(card);
        });
        predictMobileList.replaceChildren(fragment);
    }

    function renderPredictBoard(items) {
        if (!predictBoardContainer) return;

        if (items.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'mobile-empty-state';
            empty.textContent = '当前筛选下没有预测结果';
            predictBoardContainer.replaceChildren(empty);
            return;
        }

        const order = [];
        items.forEach(item => {
            if (!order.includes(item.symbol)) order.push(item.symbol);
        });
        const grouped = new Map();
        order.forEach(symbol => grouped.set(symbol, []));
        items.forEach(item => grouped.get(item.symbol)?.push(item));

        const fragment = document.createDocumentFragment();
        order.forEach(symbol => {
            const symbolItems = [...(grouped.get(symbol) || [])].sort((a, b) => intervalRank(a.interval) - intervalRank(b.interval));
            const validCount = symbolItems.filter(item => item.trade_setup_valid).length;
            const longCount = symbolItems.filter(item => item.trade_bias === 'long').length;
            const shortCount = symbolItems.filter(item => item.trade_bias === 'short').length;
            const bestItem = [...symbolItems].sort(comparePredictItems)[0];
            const bestContext = bestItem ? buildPredictContext(bestItem) : null;

            const card = document.createElement('section');
            card.className = `predict-board-card ${validCount > 0 ? 'has-valid-setup' : ''}`;
            card.innerHTML = `
                <div class="predict-board-header">
                    <div class="predict-board-symbol">
                        <strong>${symbol}</strong>
                        <span>${symbolItems.length} 个周期 · ${validCount} 个可交易设置</span>
                    </div>
                    <div class="trade-pill-stack">
                        ${bestItem ? buildSignalBadge(bestItem.trade_bias) : ''}
                        ${bestItem ? buildSetupBadge(bestItem.trade_setup_valid) : ''}
                    </div>
                </div>
                <div class="predict-board-overview">
                    <span class="predict-board-overview-chip">多头 ${longCount}</span>
                    <span class="predict-board-overview-chip">空头 ${shortCount}</span>
                    <span class="predict-board-overview-chip">${bestContext ? bestContext.summary : '等待数据'}</span>
                </div>
                <div class="predict-board-rows">
                    ${symbolItems.map(item => {
                        const context = buildPredictContext(item);
                        return `
                            <article class="predict-board-row ${item.trade_setup_valid ? 'is-tradable' : ''}">
                                <div class="predict-board-row-head">
                                    <div class="predict-board-row-left">
                                        <span class="interval-chip">${item.interval}</span>
                                        ${buildSignalBadge(item.trade_bias)}
                                        ${buildSetupBadge(item.trade_setup_valid)}
                                    </div>
                                    <div class="predict-board-row-right">
                                        ${buildConfidencePill(item.guidance_confidence)}
                                        ${buildSourcePill(item.guidance_source)}
                                    </div>
                                </div>
                                <div class="predict-board-metrics">
                                    <div class="predict-board-metric">
                                        <span class="predict-board-metric-label">暴涨 / 暴跌</span>
                                        <span class="predict-board-metric-value txt-green">${formatFixed(item.surge_prob, 1, '0.0')}% / <span class="txt-red">${formatFixed(item.crash_prob, 1, '0.0')}%</span></span>
                                    </div>
                                    <div class="predict-board-metric">
                                        <span class="predict-board-metric-label">入场 / RR</span>
                                        <span class="predict-board-metric-value">${formatPrice(item.entry_trigger_price, '--')} / ${formatRiskRewardPair(item.risk_reward_base, item.risk_reward_stretch)}</span>
                                    </div>
                                    <div class="predict-board-metric">
                                        <span class="predict-board-metric-label">止盈 (TP1 / TP2)</span>
                                        <span class="predict-board-metric-value">${formatPricePair(item.take_profit_price_base, item.take_profit_price_stretch)}</span>
                                    </div>
                                    <div class="predict-board-metric">
                                        <span class="predict-board-metric-label">止损 (SL1 / SL2)</span>
                                        <span class="predict-board-metric-value">${formatPricePair(item.stop_loss_price_base, item.stop_loss_price_hard)}</span>
                                    </div>
                                </div>
                                <div class="predict-board-summary-line">${context.trade}</div>
                            </article>
                        `;
                    }).join('')}
                </div>
            `;
            fragment.appendChild(card);
        });
        predictBoardContainer.replaceChildren(fragment);
    }

    function renderPredictResults() {
        const visibleItems = getFilteredPredictResults();
        renderPredictViewControls(visibleItems);

        if (predictResultsData.length === 0) {
            if (predictBoardContainer) {
                predictBoardContainer.classList.add('hidden');
                predictBoardContainer.replaceChildren();
            }
            if (predictDesktopTable) {
                predictDesktopTable.classList.remove('hidden');
            }
            if (predictMobileList) predictMobileList.replaceChildren();
            if (isMobileViewport()) {
                if (predictMobileList && !predictResultsContainer.classList.contains('hidden')) {
                    renderMobilePredictCards([]);
                }
                predictTbody.replaceChildren();
            } else {
                predictTbody.replaceChildren(buildEmptyTableRow(10, '还没有预测结果'));
            }
            return;
        }

        if (predictViewMode === 'board') {
            if (predictDesktopTable) predictDesktopTable.classList.add('hidden');
            if (predictMobileList) predictMobileList.replaceChildren();
            predictTbody.replaceChildren();
            if (predictBoardContainer) {
                predictBoardContainer.classList.remove('hidden');
                renderPredictBoard(visibleItems);
            }
            predictResultsContainer.classList.remove('hidden');
            return;
        }

        if (predictBoardContainer) {
            predictBoardContainer.classList.add('hidden');
            predictBoardContainer.replaceChildren();
        }
        if (predictDesktopTable) {
            predictDesktopTable.classList.toggle('hidden', isMobileViewport());
        }

        if (isMobileViewport()) {
            predictTbody.replaceChildren();
            renderMobilePredictCards(visibleItems);
            predictResultsContainer.classList.remove('hidden');
            return;
        }

        if (predictMobileList) {
            predictMobileList.replaceChildren();
        }

        const fragment = document.createDocumentFragment();
        visibleItems.forEach(item => {
            const sprob = formatFixed(item.surge_prob, 1, '0.0');
            const cprob = formatFixed(item.crash_prob, 1, '0.0');
            const entryPrice = formatPrice(item.entry_trigger_price, '--');
            const targetPair = formatPricePair(item.take_profit_price_base, item.take_profit_price_stretch);
            const invalidationPair = formatPricePair(item.stop_loss_price_base, item.stop_loss_price_hard);
            const rrPair = formatRiskRewardPair(item.risk_reward_base, item.risk_reward_stretch);
            const context = buildPredictContext(item);

            const row = document.createElement('tr');
            row.innerHTML = `
                <td class="symbol-cell">${item.symbol}</td>
                <td><span class="interval-chip">${item.interval}</span></td>
                <td class="text-center txt-green probability-cell">${sprob}%</td>
                <td class="text-center txt-red probability-cell">${cprob}%</td>
                <td class="text-center">
                    <div class="trade-pill-stack">
                        ${buildSignalBadge(item.trade_bias)}
                        ${buildSetupBadge(item.trade_setup_valid)}
                    </div>
                </td>
                <td class="text-right mono-cell">${entryPrice}</td>
                <td class="text-right mono-cell">${targetPair}</td>
                <td class="text-right mono-cell">${invalidationPair}</td>
                <td class="text-right mono-cell">${rrPair}</td>
                <td class="text-right dim-cell">
                    <div class="predict-context-stack">
                        <strong>${context.summary}</strong>
                        <span class="predict-pill-row">${buildConfidencePill(item.guidance_confidence)} ${buildSourcePill(item.guidance_source)}</span>
                        <span>${context.detail}</span>
                        <span>${context.extra}</span>
                        <span>${context.trade}</span>
                    </div>
                </td>
            `;
            fragment.appendChild(row);
        });
        predictTbody.replaceChildren(fragment);
        predictResultsContainer.classList.remove('hidden');
    }

    btnPredictBatch.addEventListener('click', async function () {
        const rawText = inputSymbolsPred.value;
        const boxes = document.querySelectorAll('input[name="pred_interval"]:checked');
        const intervals = Array.from(boxes).map(b => b.value);

        const parsedSymbols = rawText.split(/[\s,]+/)
            .filter(s => s.trim().length > 0)
            .map(s => {
                let sym = s.toUpperCase();
                if (!sym.endsWith('USDT')) sym += 'USDT';
                return sym;
            });

        if (parsedSymbols.length === 0) {
            showToast('输入不完整', '请至少输入一个交易对，例如 BTC。', 'warn');
            return;
        }
        if (intervals.length === 0) {
            showToast('输入不完整', '请至少选择一个 K 线周期。', 'warn');
            return;
        }

        const btn = this;
        const originalHtml = btn.innerHTML;
        pendingManualPredict = true;
        currentManualTaskId = null;
        btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 已提交请求，等待后台开始...';
        btn.style.opacity = '0.7';
        collapsePredictToolsOnMobile();
        document.getElementById('log-stream-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
        logCurrentTask.textContent = 'predict_batch / 等待下发';
        logCurrentPhase.textContent = '请求已提交';
        logCurrentProgress.textContent = `0 / ${parsedSymbols.length * intervals.length}`;

        // Display overlay on the table container immediately so user sees loading state
        predictResultsContainer.classList.remove('hidden');
        showLoading('predict-results-container', '后台计算预测中，请查看下方日志流...');

        try {
            const res = await fetch(`${API_BASE}/predict/batch`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ symbols: parsedSymbols, intervals: intervals })
            });
            const data = await res.json();
            if (data.meta?.task_id) {
                currentManualTaskId = data.meta.task_id;
            }

            if (data.code === 200) {
                predictResultsData = data.data || [];
                predictSortCol = 'trade_setup_valid';
                predictSortAsc = false;
                predictSymbolFilter = 'ALL';
                predictViewMode = 'table';
                updatePredictSortControls();
                renderPredictResults();
                predictResultsContainer.scrollIntoView({ behavior: 'smooth', block: 'start' });
                logCurrentPhase.textContent = '已完成';
            } else {
                showToast('预测失败', data.msg || '后台计算失败', 'warn');
                logCurrentPhase.textContent = '失败';
            }
        } catch (e) {
            console.error('Batch predict error', e);
            showToast('网络错误', '请求失败或超时，请确认后端服务正常。', 'warn');
            logCurrentPhase.textContent = '网络错误';
        } finally {
            pendingManualPredict = false;
            btn.innerHTML = originalHtml;
            btn.style.opacity = '1';
            hideLoading('predict-results-container');
        }
    });

    document.querySelectorAll('#predict-results-container th.sortable').forEach(th => {
        th.addEventListener('click', () => {
            const col = th.getAttribute('data-col');
            if (predictSortCol === col) { predictSortAsc = !predictSortAsc; }
            else { predictSortCol = col; predictSortAsc = false; }
            updatePredictSortControls();
            renderPredictResults();
        });
    });

    predictMobileSortCol?.addEventListener('change', (event) => {
        predictSortCol = event.target.value;
        updatePredictSortControls();
        renderPredictResults();
    });

    predictMobileSortDir?.addEventListener('click', () => {
        predictSortAsc = !predictSortAsc;
        updatePredictSortControls();
        renderPredictResults();
    });

    predictViewSwitch?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-predict-view]');
        if (!button) return;
        predictViewMode = button.getAttribute('data-predict-view');
        renderPredictResults();
    });

    predictSymbolTabs?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-predict-symbol]');
        if (!button) return;
        predictSymbolFilter = button.getAttribute('data-predict-symbol');
        renderPredictResults();
    });


    /* =========================================================
       4. SYSTEM SETTINGS API
       ========================================================= */
    async function fetchConfig() {
        try {
            const res = await fetch(`${API_BASE}/config`);
            if (!res.ok) throw new Error('config fetch fail');
            const d = await res.json();
            if (d.code === 200 && d.data) {
                const r = d.data.rating;
                if (r) {
                    document.getElementById('cfg_rating_interval').value = r.auto_analyze_interval_mins;
                    document.getElementById('cfg_rating_mean').value = r.score_mean_periods;
                    document.getElementById('cfg_rating_htf').value = r.htf_interval;
                    document.getElementById('cfg_rating_ltf').value = r.ltf_interval;
                }
                const p = d.data.predict;
                if (p) {
                    document.getElementById('cfg_pred_lookahead').value = p.look_ahead_bars;
                    document.getElementById('cfg_pred_surge_pct').value = p.surge_threshold_pct;
                    document.getElementById('cfg_pred_crash_pct').value = p.crash_threshold_pct;
                    document.getElementById('cfg_pred_bg').value = p.bg_analyze_interval;
                    document.getElementById('cfg_pred_dynamic_enabled').checked = Boolean(p.dynamic_threshold_enabled);
                    document.getElementById('cfg_pred_vol_window').value = p.volatility_window;
                    document.getElementById('cfg_pred_liq_high').value = p.liquidity_bucket_high_quote_volume_24h;
                    document.getElementById('cfg_pred_liq_mid').value = p.liquidity_bucket_mid_quote_volume_24h;
                    document.getElementById('cfg_pred_mul_high').value = p.high_liquidity_threshold_multiplier;
                    document.getElementById('cfg_pred_mul_mid').value = p.mid_liquidity_threshold_multiplier;
                    document.getElementById('cfg_pred_mul_low').value = p.low_liquidity_threshold_multiplier;
                }
            }
        } catch (e) {
            console.error('Fetch config error:', e);
        }
    }

    function resetPredictResultsState() {
        predictResultsData = [];
        predictViewMode = 'table';
        predictSymbolFilter = 'ALL';
        if (predictResultsContainer) {
            predictResultsContainer.classList.add('hidden');
        }
        if (predictTbody) {
            predictTbody.replaceChildren();
        }
        if (predictMobileList) {
            predictMobileList.replaceChildren();
        }
        if (predictBoardContainer) {
            predictBoardContainer.classList.add('hidden');
            predictBoardContainer.replaceChildren();
        }
        renderPredictViewControls([]);
    }

    async function saveConfig(blockName) {
        let payload = {};
        if (blockName === 'rating') {
            payload = {
                rating: {
                    auto_analyze_interval_mins: parseInt(document.getElementById('cfg_rating_interval').value) || 5,
                    score_mean_periods: parseInt(document.getElementById('cfg_rating_mean').value) || 12,
                    htf_interval: document.getElementById('cfg_rating_htf').value,
                    ltf_interval: document.getElementById('cfg_rating_ltf').value
                }
            };
        } else if (blockName === 'predict') {
            payload = {
                predict: {
                    look_ahead_bars: parseInt(document.getElementById('cfg_pred_lookahead').value) || 6,
                    surge_threshold_pct: parseFloat(document.getElementById('cfg_pred_surge_pct').value) || 2.0,
                    crash_threshold_pct: parseFloat(document.getElementById('cfg_pred_crash_pct').value) || -2.0,
                    bg_analyze_interval: document.getElementById('cfg_pred_bg').value,
                    dynamic_threshold_enabled: document.getElementById('cfg_pred_dynamic_enabled').checked,
                    volatility_window: parseInt(document.getElementById('cfg_pred_vol_window').value) || 20,
                    liquidity_bucket_high_quote_volume_24h: parseFloat(document.getElementById('cfg_pred_liq_high').value) || 250000000.0,
                    liquidity_bucket_mid_quote_volume_24h: parseFloat(document.getElementById('cfg_pred_liq_mid').value) || 40000000.0,
                    high_liquidity_threshold_multiplier: parseFloat(document.getElementById('cfg_pred_mul_high').value) || 1.8,
                    mid_liquidity_threshold_multiplier: parseFloat(document.getElementById('cfg_pred_mul_mid').value) || 1.6,
                    low_liquidity_threshold_multiplier: parseFloat(document.getElementById('cfg_pred_mul_low').value) || 1.4
                }
            };
        }

        try {
            const res = await fetch(`${API_BASE}/config`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const d = await res.json();
            if (d.code === 200) {
                await fetchConfig();
                if (blockName === 'predict') {
                    resetPredictResultsState();
                    showToast('预测参数已保存', '新参数已生效。旧预测结果已清空，请重新运行预测。', 'success');
                } else {
                    showToast('配置已保存', '新配置已提交，后台将按新参数执行。', 'success');
                    loadRatingData();
                }
            } else {
                showToast('保存失败', d.msg || '配置保存失败', 'warn');
            }
        } catch (e) {
            console.error(e);
            showToast('网络错误', '保存配置时发生网络异常。', 'warn');
        }
    }

    document.getElementById('btn-save-rating-cfg').addEventListener('click', () => saveConfig('rating'));
    document.getElementById('btn-save-predict-cfg').addEventListener('click', () => saveConfig('predict'));

});
