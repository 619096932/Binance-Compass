# 风险监控页面 API 说明

本文档描述 `8010` 风险监控页面实际使用的接口、查询参数、返回值结构与字段含义。

适用页面：

- `http://127.0.0.1:8010/preview/`

服务入口：

- 风险服务：`uvicorn risk_monitor_main:app --host 0.0.0.0 --port 8010`

---

## 1. 基础约定

### 1.1 基础地址

- 页面地址基准：`http://127.0.0.1:8010`
- API 基准：`http://127.0.0.1:8010/api/v1`

### 1.2 JSON 返回包裹格式

所有普通 JSON 接口统一返回：

```json
{
  "code": 200,
  "msg": "success",
  "data": {}
}
```

说明：

- `code`：业务状态码，`200` 表示成功
- `msg`：状态描述
- `data`：实际业务数据

### 1.3 时间与排序

- 所有时间字段统一使用 ISO 8601 UTC 字符串，例如：`2026-03-03T09:51:24.641386+00:00`
- 列表中的历史序列默认按时间正序排列，越后面的点越新

### 1.4 SSE 格式

流接口返回 `text/event-stream`，事件体格式如下：

```text
data: {"ts":"2026-03-03T09:51:24.641386+00:00", ...}

```

服务空闲时会周期发送心跳：

```text
: ping

```

---

## 2. 页面实际使用的接口

当前 `RiskMonitor-Preview` 页面实际依赖以下接口：

### 2.1 静态页面资源

```text
GET /preview/
GET /preview/app.js
GET /preview/styles.css
GET /preview/app-config.js
GET /preview/api-config
```

用途：

- 加载页面 HTML、样式、脚本
- 注入运行时 API 基址配置

### 2.2 核心看板快照

```text
GET /api/v1/risk/dashboard
```

用途：

- 页面初始化时拉取完整看板快照
- 作为 SSE 中断时的兜底重载接口

### 2.3 核心看板 SSE

```text
GET /api/v1/risk/dashboard/stream?limit=1
```

用途：

- 页面主数据流
- 推送账户摘要、资金曲线、持仓列表、每个持仓的风险轨迹

说明：

- 当前看板展示采用“高频计算、低频下发”模式
- 服务端内部仍实时计算风险
- 页面数据默认每 `30` 秒生成一个时间桶并下发
- 这个时间桶内会对风险相关字段做均值统计，避免页面数值频繁抖动

### 2.4 最近告警

```text
GET /api/v1/risk/alerts/recent?limit=6
```

用途：

- 页面右侧“最近告警”初始化数据

### 2.5 最近运行事件

```text
GET /api/v1/risk/events/recent?limit=6
```

用途：

- 页面右侧“运行状态”初始化数据

---

## 3. 核心接口详细说明

## 3.1 `GET /api/v1/risk/dashboard`

### 3.1.1 查询参数

无。

### 3.1.2 返回结构

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "generated_at": "2026-03-03T09:51:24.641386+00:00",
    "account": {
      "summary": {},
      "curve": [],
      "stream_status": {},
      "market_regime": {},
      "last_analysis_refresh": "2026-03-03T09:51:26.135307+00:00"
    },
    "positions": []
  }
}
```

### 3.1.3 `data.generated_at`

整个看板快照生成时间。

### 3.1.4 `data.account.summary`

账户级摘要字段。

| 字段 | 类型 | 含义 |
|---|---:|---|
| `aggregate_risk_score` | `float` | 当前页面展示用的账户风险分。来自最近一个 `30 秒时间桶` 的均值。 |
| `aggregate_risk_level` | `string` | 账户风险等级：`LOW / ELEVATED / HIGH / CRITICAL` |
| `aggregate_risk_score_realtime` | `float` | 最新实时账户风险分，不做 30 秒均值 |
| `aggregate_risk_avg_10m` | `float` | 最近 10 分钟账户风险均值 |
| `position_count` | `int` | 当前活跃持仓数量 |
| `high_risk_positions` | `int` | `HIGH + CRITICAL` 持仓数量 |
| `critical_positions` | `int` | `CRITICAL` 持仓数量 |
| `max_position_risk` | `float` | 当前看板下发结果中，风险最高的单仓分值 |
| `total_wallet_balance` | `float` | 钱包总余额 |
| `total_cross_wallet_balance` | `float` | 跨仓钱包余额 |
| `total_available_balance` | `float` | 页面显示用的实时可用余额 |
| `total_available_balance_realtime` | `float` | 实时可用余额 |
| `total_available_balance_sampled` | `float` | 当前 30 秒时间桶里的可用余额均值，仅用于后端留档和调试 |
| `total_unrealized_pnl` | `float` | 页面显示用的实时未实现盈亏 |
| `total_unrealized_pnl_realtime` | `float` | 实时未实现盈亏 |
| `total_unrealized_pnl_sampled` | `float` | 当前 30 秒时间桶里的未实现盈亏均值 |
| `account_equity` | `float` | 页面展示用的账户权益，来自最近 30 秒时间桶均值 |
| `account_equity_realtime` | `float` | 实时账户权益 |
| `account_equity_avg_10m` | `float` | 最近 10 分钟账户权益均值 |
| `generated_at` | `string` | 当前摘要生成时间 |
| `last_analysis_refresh` | `string` | 主分析服务上一次刷新时间 |
| `stream_status` | `object` | 各内部流状态快照 |

说明：

- 风险分、账户权益使用“30 秒时间桶均值”
- 可用余额、未实现盈亏为实时值，不做页面均值显示

### 3.1.5 `data.account.curve`

账户资金曲线数组，按时间正序排列。

单个元素结构：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `ts` | `string` | 时间桶时间 |
| `equity` | `float` | 该时间桶账户权益均值 |
| `available_balance` | `float` | 该时间桶可用余额采样值 |
| `unrealized_pnl` | `float` | 该时间桶未实现盈亏采样值 |
| `risk_score` | `float` | 该时间桶账户风险分均值 |

### 3.1.6 `data.account.stream_status`

内部流状态对象，键为流名称，值为状态对象。

常见键：

- `futures_market`
- `spot_market`
- `market_supervisor`
- `user_stream`
- `account_snapshot`
- `analysis`
- `listen_key_keepalive`
- `credentials`

单个状态对象的常见字段：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `status` | `string` | `connected / ok / idle / connecting / stale / degraded / error / missing` |
| `connected` | `bool` | 是否已连接 |
| `ts` | `string` | 状态记录时间 |
| `last_error` | `string` | 最近错误信息，可能不存在 |
| `symbols` | `array` | 当前订阅的 symbol，部分流存在 |
| `reason` | `string` | 状态原因，部分流存在 |

### 3.1.7 `data.account.market_regime`

来自主分析服务的市场状态。

常见字段：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `status` | `string` | 市场阶段，如 `bullish / bearish / sideways` |
| `status_label` | `string` | 中文标签 |
| `confidence` | `float` | 置信度 |
| `trade_recommendation` | `string` | 建议方向 |
| `recommendation_desc` | `string` | 建议说明 |
| `summary` | `string` | 简要摘要 |
| `diagnostics` | `object` | 宽度、趋势、波动等诊断字段 |

### 3.1.8 `data.positions`

当前持仓列表，按风险分降序排列。

每个元素由以下部分组成：

- 仓位基础字段
- `risk`
- `analysis`
- `market`
- `risk_history`

#### A. 仓位基础字段

| 字段 | 类型 | 含义 |
|---|---:|---|
| `symbol` | `string` | 交易对 |
| `position_side` | `string` | `LONG / SHORT / BOTH` |
| `position_amt` | `float` | 持仓数量 |
| `entry_price` | `float` | 开仓价 |
| `break_even_price` | `float` | 保本价 |
| `mark_price` | `float` | 标记价 |
| `liquidation_price` | `float` | 爆仓价 |
| `unrealized_pnl` | `float` | 未实现盈亏 |
| `unrealized_pnl_pct` | `float` | 未实现盈亏百分比 |
| `notional` | `float` | 名义价值 |
| `margin_type` | `string` | 保证金模式 |
| `isolated_wallet` | `float` | 逐仓钱包余额 |
| `margin_asset` | `string` | 保证金币种 |
| `initial_margin` | `float` | 初始保证金 |
| `maint_margin` | `float` | 维持保证金 |
| `position_initial_margin` | `float` | 仓位初始保证金 |
| `open_order_initial_margin` | `float` | 挂单初始保证金 |
| `leverage` | `float|null` | 杠杆 |
| `adl` | `int|null` | ADL 档位 |
| `update_time` | `int` | Binance 原始更新时间 |
| `last_margin_call_at` | `string|null` | 最近 margin call 时间 |

#### B. `risk`

当前持仓的风控结果。

| 字段 | 类型 | 含义 |
|---|---:|---|
| `risk_score` | `float` | 页面展示用的 30 秒均值风险分 |
| `risk_score_realtime` | `float` | 最新实时风险分 |
| `risk_score_avg_10m` | `float` | 最近 10 分钟平均风险分 |
| `risk_level` | `string` | `LOW / ELEVATED / HIGH / CRITICAL` |
| `reasons` | `array[string]` | 当前触发原因 |
| `factor_scores` | `object` | 各风控因子分值 |
| `metrics` | `object` | 风险计算时的辅助指标 |
| `generated_at` | `string` | 风险快照生成时间 |
| `unrealized_pnl_pct_sampled` | `float` | 当前时间桶的盈亏百分比采样值 |

`factor_scores` 常见键：

- `liquidation`
- `stop_loss`
- `depth`
- `spread`
- `basis`
- `funding`
- `impulse`
- `position_performance`
- `analysis_conflict`
- `analysis_trend`
- `margin_call`
- `data_quality`

其中：

- `position_performance`：当前仓位的浮亏/回撤压力。当前浮亏越深，分值越高。
- `analysis_trend`：来自 `8000` 主分析服务的趋势恶化风险。会综合 `score_growth / score_mean / rating_score / signal_strength / trend_htf / trend_ltf`。

`metrics` 常见键：

- `liquidation_buffer_pct`
- `stop_buffer_pct`
- `spread_bps`
- `basis_bps`
- `mark_basis_bps`
- `top5_imbalance`
- `mark_move_5s_pct`
- `mark_move_15s_pct`
- `aggressive_buy_share_10s`
- `aggressive_sell_share_10s`
- `volume_spike_ratio_10s`
- `bid_depth_drop_ratio`
- `ask_depth_drop_ratio`
- `funding_rate`
- `mark_index_bps`
- `rating_score`
- `score_growth`
- `score_mean`
- `signal`
- `signal_strength`
- `trend_htf`
- `trend_ltf`
- `predict_surge`
- `predict_crash`
- `trade_bias`
- `analysis_context_status`
- `rating_status`
- `prediction_status`
- `quality_issues`

#### C. `analysis`

来自主分析服务的上下文结果。

| 字段 | 类型 | 含义 |
|---|---:|---|
| `rating_score` | `float` | 评级分值 |
| `score_growth` | `float` | 近期分值变化 |
| `score_mean` | `float` | 均值分 |
| `signal` | `string` | 信号方向 |
| `signal_strength` | `float` | 信号强度 |
| `trend_htf` | `float` | 高周期趋势 |
| `trend_ltf` | `float` | 低周期趋势 |
| `predict_surge` | `float` | 暴涨概率 |
| `predict_crash` | `float` | 暴跌概率 |
| `trade_bias` | `string|null` | 交易偏向 |
| `trade_setup_valid` | `bool|null` | 是否满足交易 setup |
| `entry_trigger_price` | `float|null` | 入场触发价 |
| `take_profit_price_base` | `float|null` | 基础止盈价 |
| `take_profit_price_stretch` | `float|null` | 延展止盈价 |
| `stop_loss_price_base` | `float|null` | 基础止损价 |
| `stop_loss_price_hard` | `float|null` | 强止损价 |
| `risk_reward_base` | `float|null` | 基础盈亏比 |
| `risk_reward_stretch` | `float|null` | 延展盈亏比 |
| `trade_summary` | `string|null` | 页面展示的分析摘要 |
| `market_regime_status` | `string|null` | 当前市场阶段 |
| `market_regime_recommendation` | `string|null` | 当前市场建议方向 |
| `market_regime_confidence` | `float|null` | 市场阶段置信度 |
| `context_status` | `string` | 总体上下文状态 |
| `rating_status` | `string` | 评级状态 |
| `prediction_status` | `string` | 预测状态 |
| `rating_generated_at` | `string|null` | 评级数据时间 |
| `prediction_generated_at` | `string|null` | 预测数据时间 |
| `prediction_error` | `string|null` | 预测失败原因 |
| `quality_issues` | `array[string]` | 数据质量问题 |
| `fetched_at` | `string|null` | 风险服务抓取分析数据的时间 |

补充说明：

- 当前风险引擎已经显式区分多仓和空仓。
- `trend_htf / trend_ltf` 在风险评估里不是只用于展示，已经实际参与 `analysis_trend` 因子计算。
- `score_growth` 为负、`rating_score` 走弱、`signal_strength` 下降时，会抬高减仓/平仓风险。

#### D. `market`

当前 symbol 的市场快照。

| 字段 | 类型 | 含义 |
|---|---:|---|
| `mark_price` | `float` | 标记价 |
| `index_price` | `float` | 指数价 |
| `funding_rate` | `float` | 资金费率 |
| `next_funding_time` | `int|null` | 下次资金费率时间 |
| `futures_bid` / `futures_ask` | `float` | 合约买一卖一 |
| `futures_bid_qty` / `futures_ask_qty` | `float` | 合约买一卖一量 |
| `spot_bid` / `spot_ask` | `float` | 现货买一卖一 |
| `spot_bid_qty` / `spot_ask_qty` | `float` | 现货买一卖一量 |
| `spot_quote_volume_24h` | `float` | 现货 24h 成交额 |
| `top5_bid_qty` / `top5_ask_qty` | `float` | 前五档买卖量 |
| `top5_bid_notional` / `top5_ask_notional` | `float` | 前五档买卖名义价值 |
| `top5_imbalance` | `float` | 前五档不平衡度 |
| `spread_bps` | `float` | 点差 bps |
| `basis_bps` | `float` | 合约对现货基差 bps |
| `mark_basis_bps` | `float` | 标记价对现货基差 bps |
| `mark_move_5s_pct` | `float` | 5 秒价格变化百分比 |
| `mark_move_15s_pct` | `float` | 15 秒价格变化百分比 |
| `aggressive_buy_share_10s` | `float` | 10 秒主动买比例 |
| `aggressive_sell_share_10s` | `float` | 10 秒主动卖比例 |
| `trade_notional_10s` | `float` | 10 秒成交额 |
| `trade_notional_60s` | `float` | 60 秒成交额 |
| `volume_spike_ratio_10s` | `float` | 10 秒量能异常比率 |
| `bid_depth_drop_ratio` | `float` | 买盘深度下降率 |
| `ask_depth_drop_ratio` | `float` | 卖盘深度下降率 |
| `last_market_event_ts` | `string|null` | 最近行情事件时间 |

#### E. `risk_history`

持仓风险轨迹，按时间正序排列。

单个元素结构：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `ts` | `string` | 时间桶时间 |
| `score` | `float` | 该时间桶持仓风险均值 |
| `level` | `string` | 该时间桶风险等级 |
| `pnl_pct` | `float` | 该时间桶持仓盈亏百分比采样值 |

---

## 3.2 `GET /api/v1/risk/dashboard/stream`

### 3.2.1 查询参数

| 参数 | 类型 | 默认值 | 说明 |
|---|---:|---:|---|
| `limit` | `int` | `1` | 建立连接时先回放最近多少个 dashboard 事件 |

### 3.2.2 返回格式

SSE 单条事件的 `data` 结构与 `GET /api/v1/risk/dashboard` 的 `data` 完全一致。

也就是说：

- 页面初始化可以用 `/risk/dashboard`
- 页面增量更新可以用 `/risk/dashboard/stream`
- 两者字段结构是同一套

---

## 3.3 `GET /api/v1/risk/alerts/recent`

### 3.3.1 查询参数

| 参数 | 类型 | 默认值 | 范围 | 说明 |
|---|---:|---:|---:|---|
| `limit` | `int` | `100` | `0-500` | 返回最近多少条告警 |

### 3.3.2 返回结构

`data` 是数组。

单条告警字段：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `alert_id` | `string` | 告警唯一 ID |
| `category` | `string` | `system / position` |
| `level` | `string` | `INFO / WARN / CRITICAL` |
| `reason` | `string` | 主原因码 |
| `title` | `string` | 标题 |
| `message` | `string` | 详细说明 |
| `symbol` | `string` | 仓位告警时存在 |
| `position_side` | `string` | 仓位方向 |
| `risk_score` | `float` | 触发时风险分 |
| `risk_level` | `string` | 触发时风险等级 |
| `reasons` | `array[string]` | 多个原因 |
| `metrics` | `object` | 触发时的度量数据 |
| `meta` | `object` | 系统级告警附加信息 |
| `ts` | `string` | 告警时间 |

---

## 3.4 `GET /api/v1/risk/events/recent`

### 3.4.1 查询参数

| 参数 | 类型 | 默认值 | 范围 | 说明 |
|---|---:|---:|---:|---|
| `limit` | `int` | `100` | `0-500` | 返回最近多少条运行事件 |

### 3.4.2 返回结构

`data` 是数组。

单条运行事件字段：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `level` | `string` | `info / warn / error` |
| `category` | `string` | `system / stream / account / analysis / market / storage / position` |
| `message` | `string` | 事件说明 |
| `meta` | `object` | 附加上下文 |
| `ts` | `string` | 事件时间 |

---

## 4. 辅助接口

这些接口不一定由当前页面直接请求，但常用于调试、联调或单仓查看。

### 4.1 `GET /api/v1/risk/account`

返回：

- `balances`
- `positions`
- `summary`
- `curve`
- `stream_status`
- `market_regime`
- `last_analysis_refresh`

适合做原始账户快照核对。

### 4.2 `GET /api/v1/risk/positions`

返回完整持仓数组，结构与 `dashboard.positions` 基本一致。

### 4.3 `GET /api/v1/risk/positions/{symbol}`

支持按 `symbol` 查询单个交易对持仓。

额外查询参数：

| 参数 | 类型 | 默认值 | 说明 |
|---|---:|---:|---|
| `position_side` | `string` | 空 | 可选，进一步过滤 `LONG / SHORT / BOTH` |

### 4.4 `GET /api/v1/risk/metrics`

返回：

- `stream_status`
- `active_symbol_count`
- `position_count`
- `last_analysis_refresh`
- `account_summary`

适合做探针和健康监控。

### 4.5 SSE 调试接口

```text
GET /api/v1/risk/alerts/stream
GET /api/v1/risk/events/stream
```

用途：

- 直接订阅告警和运行事件
- 页面当前没有直接使用这两条 SSE，页面只使用 `dashboard/stream`

---

## 5. 页面字段显示规则

当前页面内各模块的数据来源如下：

| 页面区域 | 主要接口 | 主要字段 |
|---|---|---|
| 顶部摘要行 | `/risk/dashboard` / `/risk/dashboard/stream` | `account.summary.*` |
| 账户资金曲线 | `/risk/dashboard` / `/risk/dashboard/stream` | `account.curve[]` |
| 流状态 | `/risk/dashboard` / `/risk/dashboard/stream` | `account.stream_status` |
| 持仓风险列表 | `/risk/dashboard` / `/risk/dashboard/stream` | `positions[]` |
| 持仓风险轨迹 | `/risk/dashboard` / `/risk/dashboard/stream` | `positions[].risk_history[]` |
| 最近告警 | `/risk/alerts/recent` | 告警数组 |
| 最近运行状态 | `/risk/events/recent` | 事件数组 |

---

## 6. 数值语义说明

为避免误读，页面字段建议按下面规则理解：

### 6.1 实时字段

这些字段用于展示最新账户真实状态，不做页面均值：

- `total_available_balance`
- `total_available_balance_realtime`
- `total_unrealized_pnl`
- `total_unrealized_pnl_realtime`
- `aggregate_risk_score_realtime`
- `account_equity_realtime`
- `positions[].risk.risk_score_realtime`

### 6.2 30 秒采样字段

这些字段是页面主展示值，用于降低抖动：

- `aggregate_risk_score`
- `account_equity`
- `account.curve[]`
- `positions[].risk.risk_score`
- `positions[].risk_history[]`

### 6.3 10 分钟平均字段

这些字段用于辅助决策，避免只看瞬时值：

- `aggregate_risk_avg_10m`
- `account_equity_avg_10m`
- `positions[].risk.risk_score_avg_10m`

---

## 7. 建议的联调顺序

如果你要验证页面数据链路，建议按这个顺序检查：

1. `GET /health`
2. `GET /api/v1/risk/account`
3. `GET /api/v1/risk/dashboard`
4. `GET /api/v1/risk/alerts/recent?limit=6`
5. `GET /api/v1/risk/events/recent?limit=6`
6. `GET /api/v1/risk/dashboard/stream?limit=1`

---

## 8. 当前页面最少依赖清单

如果只想保页面可用，最少需要这些接口正常：

- `GET /preview/`
- `GET /preview/app.js`
- `GET /preview/styles.css`
- `GET /preview/app-config.js`
- `GET /api/v1/risk/dashboard`
- `GET /api/v1/risk/dashboard/stream?limit=1`
- `GET /api/v1/risk/alerts/recent?limit=6`
- `GET /api/v1/risk/events/recent?limit=6`

---

## 9. 文档维护说明

如果后续页面再新增排序、筛选、单仓详情抽屉或更多图表，请优先更新本文件，而不是把说明继续散落到 `README.md`。
