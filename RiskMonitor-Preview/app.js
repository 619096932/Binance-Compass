const APP_CONFIG = window.__APP_CONFIG__ || { apiBase: "/api/v1", previewBase: "/preview" };

const state = {
  manualPaused: false,
  liveActive: false,
  dashboardSource: null,
  fallbackTimer: null,
  activityTimer: null,
  hideLowRisk: false,
  dashboard: null,
  alerts: [],
  events: [],
};

const refs = {
  summaryRail: document.getElementById("summary-rail"),
  refreshButton: document.getElementById("refresh-button"),
  streamToggle: document.getElementById("stream-toggle"),
  serviceDot: document.getElementById("service-dot"),
  serviceStatus: document.getElementById("service-status"),
  summaryCaption: document.getElementById("summary-caption"),
  generatedAt: document.getElementById("generated-at"),
  streamState: document.getElementById("stream-state"),
  equityValue: document.getElementById("equity-value"),
  equityDelta: document.getElementById("equity-delta"),
  equityMeta: document.getElementById("equity-meta"),
  equityChart: document.getElementById("equity-chart"),
  accountMiniGrid: document.getElementById("account-mini-grid"),
  streamStatusList: document.getElementById("stream-status-list"),
  hideLowRisk: document.getElementById("hide-low-risk"),
  positionsGrid: document.getElementById("positions-grid"),
  alertsList: document.getElementById("alerts-list"),
  eventsList: document.getElementById("events-list"),
};

const RISK_LEVEL_TEXT = {
  LOW: "低",
  ELEVATED: "偏高",
  HIGH: "高",
  CRITICAL: "极高",
};

const POSITION_SIDE_TEXT = {
  LONG: "多仓",
  SHORT: "空仓",
  BOTH: "双向",
};

const SIGNAL_TEXT = {
  long: "看多",
  short: "看空",
  neutral: "中性",
  bullish: "偏多",
  bearish: "偏空",
  sideways: "震荡",
  wait: "等待",
  ok: "正常",
  stale: "过期",
  missing: "缺失",
  degraded: "降级",
  error: "异常",
};

const STREAM_NAME_TEXT = {
  futures_market: "合约行情",
  spot_market: "现货行情",
  market_supervisor: "行情监督",
  user_stream: "用户数据流",
  account_snapshot: "账户快照",
  analysis: "分析上下文",
  listen_key_keepalive: "流保活",
  credentials: "凭证状态",
};

const STREAM_STATUS_TEXT = {
  connected: "已连接",
  ok: "正常",
  idle: "空闲",
  error: "异常",
  missing: "缺失",
  stale: "过期",
  degraded: "降级",
  connecting: "连接中",
};

const REASON_TEXT = {
  margin_call: "保证金预警",
  liq_proximity: "接近爆仓",
  stoploss_proximity: "接近止损",
  stop_loss: "接近止损",
  depth_collapse: "盘口塌陷",
  spread_widening: "点差放大",
  basis_dislocation: "价差偏离",
  funding_stress: "资金费率压力",
  drawdown_pressure: "浮亏/回撤压力",
  analysis_conflict: "分析冲突",
  trend_deterioration: "趋势恶化",
  flash_impulse: "瞬时冲击",
  market_data_missing: "行情缺失",
  analysis_missing: "分析缺失",
  analysis_stale: "分析过期",
  rating_missing: "评级缺失",
  rating_stale: "评级过期",
  prediction_error: "预测失败",
  prediction_missing: "预测缺失",
  prediction_service_error: "预测服务异常",
  rating_service_error: "评级服务异常",
  context_degraded: "上下文降级",
  risk_spike: "风险突增",
};

const CATEGORY_TEXT = {
  system: "系统",
  market: "行情",
  analysis: "分析",
  account: "账户",
  stream: "数据流",
  storage: "存储",
  position: "仓位",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatNumber(value, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: 0,
    maximumFractionDigits: digits,
  });
}

function formatSignedNumber(value, digits = 2, suffix = "") {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  const numeric = Number(value);
  const prefix = numeric > 0 ? "+" : "";
  return `${prefix}${formatNumber(numeric, digits)}${suffix}`;
}

function formatTime(value) {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("zh-CN", {
    hour12: false,
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function riskLevelText(level) {
  return RISK_LEVEL_TEXT[String(level || "LOW").toUpperCase()] || String(level || "-");
}

function sideText(value) {
  return POSITION_SIDE_TEXT[String(value || "").toUpperCase()] || String(value || "-");
}

function signalText(value) {
  return SIGNAL_TEXT[String(value || "").toLowerCase()] || String(value || "-");
}

function streamNameText(value) {
  return STREAM_NAME_TEXT[String(value || "")] || String(value || "-");
}

function streamStatusText(value) {
  return STREAM_STATUS_TEXT[String(value || "").toLowerCase()] || String(value || "-");
}

function reasonText(value) {
  return REASON_TEXT[String(value || "")] || String(value || "-");
}

function categoryText(value) {
  return CATEGORY_TEXT[String(value || "")] || String(value || "-");
}

function riskClass(level) {
  const normalized = String(level || "LOW").toUpperCase();
  if (normalized === "CRITICAL") return "risk-critical";
  if (normalized === "HIGH") return "risk-high";
  if (normalized === "ELEVATED") return "risk-elevated";
  return "risk-low";
}

function streamChipClass(status) {
  const normalized = String(status || "").toLowerCase();
  if (normalized === "connected" || normalized === "ok") {
    return "stream-chip-live";
  }
  if (normalized === "error" || normalized === "missing") {
    return "stream-chip-error";
  }
  return "stream-chip-warn";
}

function levelBadgeClass(level) {
  const normalized = String(level || "").toUpperCase();
  if (normalized === "CRITICAL" || normalized === "ERROR") return "alert-critical";
  if (normalized === "WARN" || normalized === "HIGH") return "alert-warn";
  return "alert-info";
}

function scoreZone(score) {
  const numeric = Number(score || 0);
  if (numeric >= 75) return "critical";
  if (numeric >= 50) return "high";
  if (numeric >= 25) return "elevated";
  return "low";
}

function scoreZoneColor(score) {
  const zone = scoreZone(score);
  if (zone === "critical") return "#ff6961";
  if (zone === "high") return "#ff9851";
  if (zone === "elevated") return "#f3cd6e";
  return "#5fd6a4";
}

async function fetchJson(path) {
  const response = await fetch(`${APP_CONFIG.apiBase}${path}`, {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return response.json();
}

async function loadDashboard() {
  const payload = await fetchJson("/risk/dashboard");
  applyDashboard(payload.data || {});
}

async function loadActivity() {
  const [alerts, events] = await Promise.all([
    fetchJson("/risk/alerts/recent?limit=6"),
    fetchJson("/risk/events/recent?limit=6"),
  ]);
  state.alerts = Array.isArray(alerts.data) ? alerts.data.slice(-6) : [];
  state.events = Array.isArray(events.data) ? events.data.slice(-6) : [];
  renderAlerts();
  renderEvents();
}

function applyDashboard(payload) {
  state.dashboard = payload || null;
  renderDashboard();
}

function renderDashboard() {
  const dashboard = state.dashboard || {};
  const account = dashboard.account || {};
  const summary = account.summary || {};
  const positions = Array.isArray(dashboard.positions) ? dashboard.positions : [];
  const streamStatus = account.stream_status || {};

  renderStatus(summary, streamStatus, dashboard.generated_at);
  renderSummaryRail(summary, streamStatus);
  renderAccount(summary, account);
  renderPositions(positions);
}

function renderStatus(summary, streamStatus, generatedAt) {
  const statuses = Object.values(streamStatus || {}).map(item => String(item?.status || "").toLowerCase());
  const hasError = statuses.some(status => status === "error" || status === "missing");
  const hasWarn = statuses.some(status => status === "connecting" || status === "stale" || status === "degraded");
  const serviceText = hasError ? "已降级" : hasWarn ? "波动中" : "在线";
  refs.serviceStatus.textContent = serviceText;
  refs.serviceDot.className = `status-dot ${hasError ? "status-dot-error" : hasWarn ? "status-dot-degraded" : "status-dot-live"}`;
  refs.generatedAt.textContent = generatedAt ? `数据 ${formatTime(generatedAt)}` : "等待数据";
  refs.streamState.textContent = state.liveActive ? "SSE 实时推送中" : state.manualPaused ? "已手动暂停" : document.hidden ? "页面已挂起" : "未连接";

  const aggregate = formatNumber(summary.aggregate_risk_score, 1);
  const riskText = riskLevelText(summary.aggregate_risk_level || "LOW");
  refs.summaryCaption.textContent = `账户总风险 ${aggregate} / ${riskText}`;
}

function renderSummaryRail(summary, streamStatus) {
  const streamCount = Object.keys(streamStatus || {}).length;
  const connectedCount = Object.values(streamStatus || {}).filter(item => ["connected", "ok"].includes(String(item?.status || "").toLowerCase())).length;
  const items = [
    { label: "账户权益", value: formatNumber(summary.account_equity, 2), caption: "30 秒均值权益" },
    { label: "可用余额", value: formatNumber(summary.total_available_balance_realtime ?? summary.total_available_balance, 2), caption: "实时可用资金" },
    { label: "持仓浮盈亏", value: formatSignedNumber(summary.total_unrealized_pnl_realtime ?? summary.total_unrealized_pnl, 2), caption: "实时未实现盈亏" },
    { label: "账户总风险", value: formatNumber(summary.aggregate_risk_score, 1), caption: `${riskLevelText(summary.aggregate_risk_level || "LOW")} · 30 秒均值` },
    { label: "10 分钟均值", value: formatNumber(summary.aggregate_risk_avg_10m, 1), caption: "最近 10 分钟平均风险" },
    { label: "最大单仓", value: formatNumber(summary.max_position_risk, 1), caption: `${summary.critical_positions || 0} 个极高风险` },
    { label: "持仓数量", value: String(summary.position_count || 0), caption: `${summary.high_risk_positions || 0} 个高风险` },
    { label: "数据流", value: `${connectedCount}/${streamCount || 0}`, caption: "连接中的数据流" },
    { label: "分析刷新", value: summary.last_analysis_refresh ? formatTime(summary.last_analysis_refresh) : "-", caption: "主分析服务时间" },
  ];

  refs.summaryRail.innerHTML = items.map(item => `
    <article class="summary-item">
      <span class="summary-label">${escapeHtml(item.label)}</span>
      <div class="summary-value">${escapeHtml(item.value)}</div>
      <div class="summary-caption">${escapeHtml(item.caption)}</div>
    </article>
  `).join("");
}

function renderAccount(summary, account) {
  const curve = Array.isArray(account.curve) ? account.curve : [];
  const lastPoint = curve[curve.length - 1];
  const firstPoint = curve[0];
  refs.equityValue.textContent = `${formatNumber(summary.account_equity, 2)} USDT`;
  refs.equityMeta.textContent = summary.generated_at
    ? `最新 ${formatTime(summary.generated_at)} · 30 秒时间桶均值`
    : "等待账户数据";
  if (lastPoint && firstPoint && curve.length > 1) {
    const delta = Number(lastPoint.equity || 0) - Number(firstPoint.equity || 0);
    refs.equityDelta.textContent = formatSignedNumber(delta, 2);
    refs.equityDelta.className = `curve-delta ${delta >= 0 ? "positive" : "negative"}`;
  } else {
    refs.equityDelta.textContent = "—";
    refs.equityDelta.className = "curve-delta";
  }
  refs.equityChart.innerHTML = renderEquitySparkline(curve);

  const regime = account.market_regime || {};
  const miniItems = [
    {
      label: "行情阶段",
      value: signalText(regime.status || "neutral"),
      caption: regime.status_label || "暂无阶段数据",
    },
    {
      label: "阶段置信度",
      value: regime.confidence === undefined || regime.confidence === null ? "-" : formatNumber(Number(regime.confidence) * 100, 1) + "%",
      caption: signalText(regime.trade_recommendation || "wait"),
    },
    {
      label: "高风险仓位",
      value: String(summary.high_risk_positions || 0),
      caption: `${summary.critical_positions || 0} 个极高风险`,
    },
    {
      label: "10 分钟均值",
      value: formatNumber(summary.aggregate_risk_avg_10m, 1),
      caption: "用于抑制瞬时抖动",
    },
  ];

  refs.accountMiniGrid.innerHTML = miniItems.map(item => `
    <article class="mini-stat">
      <span class="tiny-label">${escapeHtml(item.label)}</span>
      <strong>${escapeHtml(item.value)}</strong>
      <div class="mini-caption">${escapeHtml(item.caption)}</div>
    </article>
  `).join("");

  const chips = Object.entries(account.stream_status || {}).map(([name, payload]) => `
    <span class="stream-chip ${streamChipClass(payload.status)}">
      ${escapeHtml(streamNameText(name))} · ${escapeHtml(streamStatusText(payload.status))}
    </span>
  `);
  refs.streamStatusList.innerHTML = chips.length ? chips.join("") : '<span class="empty-pill">暂无流状态</span>';
}

function renderPositions(rows) {
  const filtered = rows
    .slice()
    .sort((left, right) => Number(right.risk?.risk_score || 0) - Number(left.risk?.risk_score || 0))
    .filter(item => !state.hideLowRisk || ["ELEVATED", "HIGH", "CRITICAL"].includes(String(item.risk?.risk_level || "").toUpperCase()));

  if (!filtered.length) {
    refs.positionsGrid.innerHTML = '<div class="empty-state">当前没有符合条件的仓位。</div>';
    return;
  }

  refs.positionsGrid.innerHTML = filtered.map(item => {
    const risk = item.risk || {};
    const market = item.market || {};
    const analysis = item.analysis || {};
    const history = Array.isArray(item.risk_history) && item.risk_history.length
      ? item.risk_history
      : [{ ts: risk.generated_at || item.update_time || "", score: Number(risk.risk_score || 0), level: risk.risk_level || "LOW" }];
    const reasonItems = mergeReasons(
      Array.isArray(risk.reasons) ? risk.reasons : [],
      Array.isArray(analysis.quality_issues) ? analysis.quality_issues : [],
    );
    const pnlClass = Number(item.unrealized_pnl_pct || 0) >= 0 ? "pnl-positive" : "pnl-negative";
    const sideClass = String(item.position_side || "").toUpperCase() === "SHORT" ? "side-short" : "side-long";
    const signal = analysis.trade_bias || analysis.signal || "neutral";

    return `
      <article class="position-row">
        <section class="position-cell">
          <div class="symbol-line">
            <strong>${escapeHtml(item.symbol)}</strong>
            <span class="side-pill ${sideClass}">${escapeHtml(sideText(item.position_side))}</span>
          </div>
          <div class="cell-subline">名义 ${escapeHtml(formatNumber(item.notional, 2))} USDT</div>
          <div class="cell-subline">仓位 ${escapeHtml(formatNumber(item.position_amt, 4))} · ADL ${escapeHtml(String(item.adl ?? "-"))}</div>
        </section>

        <section class="position-cell">
          <div class="pnl-value ${pnlClass}">${escapeHtml(formatSignedNumber(item.unrealized_pnl_pct, 2, "%"))}</div>
          <div class="cell-subline">标记价 ${escapeHtml(formatNumber(market.mark_price ?? item.mark_price, 6))}</div>
          <div class="cell-subline">开仓价 ${escapeHtml(formatNumber(item.entry_price, 6))}</div>
        </section>

        <section class="position-cell">
          <div class="risk-head">
            <span class="score-value">${escapeHtml(formatNumber(risk.risk_score, 1))}</span>
            <span class="risk-badge ${riskClass(risk.risk_level)}">${escapeHtml(riskLevelText(risk.risk_level || "LOW"))}</span>
          </div>
          <div class="score-chart-box">
            <svg class="score-chart" viewBox="0 0 190 54" preserveAspectRatio="none" aria-label="${escapeHtml(item.symbol)} 风险轨迹">
              ${renderScoreSparkline(history)}
            </svg>
          </div>
          <div class="cell-subline">10 分钟均值 ${escapeHtml(formatNumber(risk.risk_score_avg_10m, 1))}</div>
        </section>

        <section class="position-cell">
          <div class="metric-stack">
            ${metricInline("点差", `${formatNumber(market.spread_bps, 2)} bps`)}
            ${metricInline("价差", `${formatNumber(market.basis_bps, 2)} bps`)}
            ${metricInline("资金费率", formatNumber(market.funding_rate, 6))}
            ${metricInline("5秒冲击", `${formatSignedNumber(market.mark_move_5s_pct, 3, "%")}`)}
          </div>
        </section>

        <section class="position-cell">
          <div class="analysis-head">
            <span class="signal-chip">${escapeHtml(signalText(signal))}</span>
            <span class="analysis-rating">评分 ${escapeHtml(formatNumber(analysis.rating_score, 1))}</span>
          </div>
          <div class="analysis-subline">
            涨 ${escapeHtml(formatNumber(analysis.predict_surge, 1))}% · 跌 ${escapeHtml(formatNumber(analysis.predict_crash, 1))}% · 总分变化 ${escapeHtml(formatSignedNumber(analysis.score_growth, 1))}
          </div>
          <div class="analysis-subline">
            大趋势 ${escapeHtml(formatNumber(analysis.trend_htf, 3))} · 小趋势 ${escapeHtml(formatNumber(analysis.trend_ltf, 3))} · ${escapeHtml(signalText(analysis.context_status || "missing"))}
          </div>
          <p class="analysis-text">${escapeHtml(analysis.trade_summary || "当前没有明确的分析结论。")}</p>
        </section>

        <section class="position-cell">
          <div class="reason-list">
            ${reasonItems.length
              ? reasonItems.map(itemReason => `<span class="reason-chip">${escapeHtml(reasonText(itemReason))}</span>`).join("")
              : '<span class="empty-pill">无显著触发项</span>'}
          </div>
        </section>
      </article>
    `;
  }).join("");
}

function metricInline(label, value) {
  return `
    <div class="metric-inline">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(String(value))}</strong>
    </div>
  `;
}

function mergeReasons(primary, secondary) {
  const merged = [];
  const seen = new Set();
  for (const item of [...primary, ...secondary]) {
    const key = String(item || "").trim();
    if (!key || seen.has(key)) {
      continue;
    }
    seen.add(key);
    merged.push(key);
    if (merged.length >= 4) {
      break;
    }
  }
  return merged;
}

function renderAlerts() {
  const items = state.alerts.slice().reverse();
  refs.alertsList.innerHTML = items.length ? items.map(item => `
    <div class="timeline-row">
      <div class="timeline-copy">
        <strong>${escapeHtml(formatAlertTitle(item))}</strong>
        <p>${escapeHtml(formatAlertMessage(item))}</p>
        <div class="timeline-meta">${escapeHtml(formatTime(item.ts))}</div>
      </div>
      <span class="alert-badge ${levelBadgeClass(item.level)}">${escapeHtml(levelText(item.level))}</span>
    </div>
  `).join("") : '<div class="empty-state">暂无告警。</div>';
}

function renderEvents() {
  const items = state.events.slice().reverse();
  refs.eventsList.innerHTML = items.length ? items.map(item => `
    <div class="timeline-row">
      <div class="timeline-copy">
        <strong>${escapeHtml(categoryText(item.category || "system"))}</strong>
        <p>${escapeHtml(item.message || "")}</p>
        <div class="timeline-meta">${escapeHtml(formatTime(item.ts))}</div>
      </div>
      <span class="level-badge ${levelBadgeClass(item.level)}">${escapeHtml(levelText(item.level))}</span>
    </div>
  `).join("") : '<div class="empty-state">暂无运行状态。</div>';
}

function formatAlertTitle(item) {
  if (item?.category === "position" && item?.symbol) {
    return `${item.symbol} ${sideText(item.position_side)} ${riskLevelText(item.risk_level || item.level)}`;
  }
  return item?.title || reasonText(item?.reason) || "告警";
}

function formatAlertMessage(item) {
  if (item?.category === "position") {
    const reasons = Array.isArray(item.reasons) && item.reasons.length
      ? item.reasons.map(reasonText).join("、")
      : "风险触发";
    return `风险分 ${formatNumber(item.risk_score, 1)}，触发：${reasons}`;
  }
  return item?.message || "";
}

function levelText(value) {
  const normalized = String(value || "").toUpperCase();
  if (normalized === "CRITICAL") return "极高";
  if (normalized === "HIGH") return "高";
  if (normalized === "WARN") return "警告";
  if (normalized === "ERROR") return "异常";
  if (normalized === "INFO") return "提示";
  return riskLevelText(normalized || "LOW");
}

function renderEquitySparkline(points) {
  const samples = Array.isArray(points) ? points : [];
  if (!samples.length) {
    return '<text x="260" y="75" fill="rgba(144,170,186,0.75)" font-size="12" text-anchor="middle">等待账户权益轨迹</text>';
  }

  const width = 520;
  const height = 150;
  const paddingX = 8;
  const paddingY = 12;
  const values = samples.map(item => Number(item.equity || 0));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = Math.max(max - min, Math.max(Math.abs(max), 1) * 0.02, 1);
  const chartWidth = width - paddingX * 2;
  const chartHeight = height - paddingY * 2;

  const pointsText = samples.map((item, index) => {
    const x = paddingX + (samples.length === 1 ? chartWidth : (index / (samples.length - 1)) * chartWidth);
    const normalized = (Number(item.equity || 0) - (min - range * 0.15)) / (range * 1.3);
    const y = paddingY + chartHeight - normalized * chartHeight;
    return `${x.toFixed(2)},${Math.max(paddingY, Math.min(height - paddingY, y)).toFixed(2)}`;
  });

  const line = pointsText.join(" ");
  const area = `0,${height - paddingY} ${line} ${width},${height - paddingY}`;
  const lastValue = values[values.length - 1];
  const change = lastValue - values[0];
  const stroke = change >= 0 ? "#5fd6a4" : "#ff6961";

  return `
    <defs>
      <linearGradient id="equity-area-gradient" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${stroke}" stop-opacity="0.32"></stop>
        <stop offset="100%" stop-color="${stroke}" stop-opacity="0.02"></stop>
      </linearGradient>
    </defs>
    <line x1="0" y1="${height - paddingY}" x2="${width}" y2="${height - paddingY}" stroke="rgba(144,170,186,0.16)" stroke-width="1"></line>
    <polygon points="${area}" fill="url(#equity-area-gradient)"></polygon>
    <polyline points="${line}" fill="none" stroke="${stroke}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"></polyline>
  `;
}

function renderScoreSparkline(points) {
  const samples = Array.isArray(points) ? points : [];
  const width = 190;
  const height = 54;
  const paddingX = 7;
  const paddingY = 5;
  const chartWidth = width - paddingX * 2;
  const chartHeight = height - paddingY * 2;

  const bands = [
    { from: 0, to: 25, color: "rgba(95, 214, 164, 0.08)" },
    { from: 25, to: 50, color: "rgba(243, 205, 110, 0.08)" },
    { from: 50, to: 75, color: "rgba(255, 152, 81, 0.08)" },
    { from: 75, to: 100, color: "rgba(255, 105, 97, 0.08)" },
  ].map(({ from, to, color }) => {
    const top = paddingY + chartHeight - (to / 100) * chartHeight;
    const bandHeight = ((to - from) / 100) * chartHeight;
    return `<rect x="${paddingX}" y="${top.toFixed(2)}" width="${chartWidth}" height="${bandHeight.toFixed(2)}" fill="${color}"></rect>`;
  }).join("");

  if (!samples.length) {
    return `${bands}<text x="95" y="30" fill="rgba(144,170,186,0.65)" font-size="10" text-anchor="middle">暂无轨迹</text>`;
  }

  const coords = samples.map((point, index) => {
    const x = paddingX + (samples.length === 1 ? chartWidth : (index / (samples.length - 1)) * chartWidth);
    const score = Math.max(0, Math.min(100, Number(point.score || 0)));
    const y = paddingY + chartHeight - (score / 100) * chartHeight;
    return { x, y, score };
  });

  const segments = [];
  for (let index = 1; index < coords.length; index += 1) {
    const previous = coords[index - 1];
    const current = coords[index];
    const color = scoreZoneColor((previous.score + current.score) / 2);
    segments.push(`
      <path
        d="M ${previous.x.toFixed(2)} ${previous.y.toFixed(2)} L ${current.x.toFixed(2)} ${current.y.toFixed(2)}"
        fill="none"
        stroke="${color}"
        stroke-width="2.6"
        stroke-linecap="round"
      ></path>
    `);
  }

  const last = coords[coords.length - 1];
  const dotColor = scoreZoneColor(last.score);
  const guideLines = [25, 50, 75].map(level => {
    const y = paddingY + chartHeight - (level / 100) * chartHeight;
    return `<line x1="${paddingX}" y1="${y.toFixed(2)}" x2="${width - paddingX}" y2="${y.toFixed(2)}" stroke="rgba(144,170,186,0.12)" stroke-width="1" stroke-dasharray="2 3"></line>`;
  }).join("");

  return `
    ${bands}
    ${guideLines}
    ${segments.join("")}
    <circle cx="${last.x.toFixed(2)}" cy="${last.y.toFixed(2)}" r="3.5" fill="${dotColor}" stroke="#08151e" stroke-width="1.4"></circle>
  `;
}

function connectDashboardStream() {
  if (state.dashboardSource) {
    return;
  }
  const source = new EventSource(`${APP_CONFIG.apiBase}/risk/dashboard/stream?limit=1`);
  state.dashboardSource = source;
  source.onmessage = event => {
    try {
      const payload = JSON.parse(event.data);
      applyDashboard(payload);
      refs.streamState.textContent = "SSE 实时推送中";
    } catch (error) {
      console.error(error);
    }
  };
  source.onerror = () => {
    if (state.liveActive) {
      refs.streamState.textContent = "SSE 重连中";
    }
  };
}

function startFallbackTimer() {
  clearTimer("fallbackTimer");
  state.fallbackTimer = window.setInterval(() => {
    if (!state.liveActive) {
      return;
    }
    loadDashboard().catch(handleLoadFailure);
  }, 45000);
}

function startActivityTimer() {
  clearTimer("activityTimer");
  state.activityTimer = window.setInterval(() => {
    loadActivity().catch(handleLoadFailure);
  }, 45000);
}

function clearTimer(key) {
  if (state[key]) {
    window.clearInterval(state[key]);
    state[key] = null;
  }
}

function startLiveMode() {
  if (state.liveActive) {
    return;
  }
  state.liveActive = true;
  connectDashboardStream();
  startFallbackTimer();
  startActivityTimer();
  updateLiveUi();
}

function stopLiveMode() {
  if (state.dashboardSource) {
    state.dashboardSource.close();
    state.dashboardSource = null;
  }
  clearTimer("fallbackTimer");
  clearTimer("activityTimer");
  state.liveActive = false;
  updateLiveUi();
}

function updateLiveUi() {
  refs.streamToggle.textContent = state.manualPaused ? "恢复流" : "暂停流";
  if (state.manualPaused) {
    refs.streamState.textContent = "已手动暂停";
  } else if (document.hidden) {
    refs.streamState.textContent = "页面已挂起";
  } else if (state.liveActive) {
    refs.streamState.textContent = "SSE 实时推送中";
  } else {
    refs.streamState.textContent = "未连接";
  }
}

function syncLiveMode({ reload = false } = {}) {
  const shouldRun = !state.manualPaused && !document.hidden;
  if (shouldRun) {
    startLiveMode();
    if (reload) {
      loadDashboard().catch(handleLoadFailure);
      loadActivity().catch(handleLoadFailure);
    }
    return;
  }
  stopLiveMode();
}

function handleLoadFailure(error) {
  const message = String(error?.message || error || "未知错误");
  refs.serviceStatus.textContent = "加载失败";
  refs.streamState.textContent = message;
  refs.summaryCaption.textContent = "当前无法读取风险服务数据";
}

async function refreshAll() {
  await Promise.all([loadDashboard(), loadActivity()]);
}

function destroyLiveResources() {
  stopLiveMode();
}

refs.refreshButton.addEventListener("click", () => {
  refreshAll().catch(handleLoadFailure);
});

refs.streamToggle.addEventListener("click", () => {
  state.manualPaused = !state.manualPaused;
  syncLiveMode({ reload: !state.manualPaused });
});

refs.hideLowRisk.addEventListener("change", event => {
  state.hideLowRisk = Boolean(event.target.checked);
  renderDashboard();
});

document.addEventListener("visibilitychange", () => {
  syncLiveMode({ reload: !document.hidden });
});

window.addEventListener("pagehide", destroyLiveResources);
window.addEventListener("beforeunload", destroyLiveResources);

refreshAll()
  .catch(handleLoadFailure)
  .finally(() => {
    syncLiveMode();
  });
