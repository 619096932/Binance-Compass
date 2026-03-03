# Binance Perpetual Futures Rating & Risk Monitor Service

币安永续合约数据分析与持仓风险服务。当前仓库当前包含三类核心能力：

- `Rating`：全市场实时评级、做多/做空候选、市场状态 `market_regime`
- `Predict`：基于 LightGBM 的暴涨/暴跌概率预测
- `Risk Monitor`：独立进程持仓风险评估器，实时跟踪单账户仓位、盘口、现货/合约价差和告警状态

本项目不是交易执行系统，不包含下单、仓位管理、止盈止损执行。  
它的职责是稳定地产出“可用于其他系统消费”的分析结果和预测结果。

## 1. 项目目标

这套服务是围绕以下约束设计的：

- 数据来源是 Binance USDT 永续合约公开接口
- 历史数据统一使用 `JSONL`，保持轻量
- 历史数据默认只保留 `3` 天，并且会做物理清理
- `Rating` 必须是后台自动分析，不依赖 HTTP 触发
- `Predict` 必须复用历史训练样本和模型 profile，而不是复用上一次预测值
- API 层同时服务外部系统和同域预览 Web 页面

## 2. 当前功能概览

### 2.1 Rating 核心能力

- 自动构建 `USDT + PERPETUAL + TRADING` 的 universe
- 按 `24h quoteVolume` 排序并取前 `universe_size`
- 并发抓取每个交易对的：
  - HTF K 线
  - LTF K 线
  - Funding
  - OI 历史
- 计算横截面评分：
  - `score`
  - `score_growth`
  - `score_mean`
  - `signal_strength`
  - `trend_htf`
  - `trend_ltf`
  - `volatility`
  - `liquidity`
  - `oi_growth`
- 生成：
  - `long_candidates`
  - `short_candidates`
  - `market_regime`
- 写入评分历史 JSONL
- 为榜单补充默认预测周期下的 `predict_surge / predict_crash`

### 2.2 Predict 核心能力

- 每个 `symbol + interval + config_hash` 独立维护一套模型 profile
- 每个 profile 内有两个 LightGBM 二分类模型：
  - `crash_model.pkl`
  - `surge_model.pkl`
- 同时保存一个标准化器：
  - `scaler.pkl`
- 保存 `manifest.json`，记录训练窗口、阈值、样本截止时间、有效期等元数据
- profile 过期后自动重建历史样本并重训
- 每次实际预测都会重新拉取“最新 K 线”做实时推理
- 预测结果写入 JSONL 历史

### 2.3 API / Web 层能力

- 提供标准 API 给外部系统调用
- 提供同域 `/preview/` Web 预览页面
- 提供后台执行日志流：
  - 最近日志接口
  - SSE 实时流接口

## 3. 目录结构

```text
.
├── main.py
├── risk_monitor_main.py
├── pyproject.toml
├── Frontend-Preview/
├── Docs/
├── src/binance_perpetual_rating_service/
│   ├── app.py
│   ├── config.py
│   ├── scheduler.py
│   ├── execution_logs.py
│   ├── analytics/
│   │   ├── rating_service.py
│   │   ├── prediction_service.py
│   │   ├── lightgbm_model.py
│   │   └── indicators.py
│   ├── clients/
│   │   └── binance.py
│   ├── storage/
│   │   └── jsonl_store.py
│   └── api/
│       ├── routes.py
│       ├── schemas.py
│       └── preview.py
├── src/binance_perpetual_risk_monitor/
│   ├── app.py
│   ├── monitor.py
│   ├── config.py
│   ├── state.py
│   ├── risk_engine.py
│   ├── alerts.py
│   ├── telemetry.py
│   ├── storage.py
│   ├── event_streams.py
│   ├── clients/
│   │   ├── binance_private.py
│   │   └── analysis_client.py
│   └── api/
│       ├── routes.py
│       └── schemas.py
└── tests/
```

核心入口：

- 应用入口：[main.py](main.py)
- 风险服务入口：[risk_monitor_main.py](risk_monitor_main.py)
- FastAPI 组装：[src/binance_perpetual_rating_service/app.py](src/binance_perpetual_rating_service/app.py)
- 风险服务 FastAPI 组装：[src/binance_perpetual_risk_monitor/app.py](src/binance_perpetual_risk_monitor/app.py)
- 评级服务：[src/binance_perpetual_rating_service/analytics/rating_service.py](src/binance_perpetual_rating_service/analytics/rating_service.py)
- 预测服务：[src/binance_perpetual_rating_service/analytics/prediction_service.py](src/binance_perpetual_rating_service/analytics/prediction_service.py)
- 风险监控编排：[src/binance_perpetual_risk_monitor/monitor.py](src/binance_perpetual_risk_monitor/monitor.py)

## 4. 安装与启动

## 4.1 环境要求

- Python `>= 3.10`
- 需要能访问 Binance 公共接口
- 不需要 Binance API Key

## 4.2 安装依赖

推荐先创建虚拟环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

如果你使用 `uv`，也可以：

```bash
uv venv
source .venv/bin/activate
uv pip install -e .
```

## 4.3 启动主分析服务

开发模式：

```bash
uvicorn main:app --reload
```

服务模式：

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

说明：

- `main.py` 会自动把仓库下的 `src/` 注入 `sys.path`
- 因此默认不需要手动设置 `PYTHONPATH=src`
- 访问健康检查：

```bash
curl http://127.0.0.1:8000/health
```

## 4.4 启动独立持仓风险服务

风险服务是独立进程，不挂在主分析服务内部。

开发模式：

```bash
uvicorn risk_monitor_main:app --reload --port 8010
```

服务模式：

```bash
uvicorn risk_monitor_main:app --host 0.0.0.0 --port 8010
```

健康检查：

```bash
curl http://127.0.0.1:8010/health
```

重要说明：

- 风险服务依赖主分析服务 API，默认读取 `http://127.0.0.1:8000/api/v1`
- 正常启动顺序应为：先主分析服务，后风险服务
- 风险服务只写入 `data/risk_monitor/**`，不会改动主分析服务的数据结构

## 5. 启动后的自动行为

服务不是“等 HTTP 来触发分析”，而是进程启动后自动进入后台调度。

启动后会发生三件事：

1. 清理旧预测产物和非法缓存记录
2. 立即执行首轮 `Rating` 全市场分析
3. 启动两个后台循环
   - `rating loop`
   - `cleanup loop`

### 5.1 Rating 调度行为

- 启动后立即跑首轮实时评级
- 之后按 `rating.auto_analyze_interval_mins` 周期持续刷新
- 每次刷新完成后，如果 `warm_prediction_enabled=true`，会后台预热默认预测周期下的 universe

重要语义：

- `Rating` 的自动分析是命令行启动后自动运行的
- `/api/v1/rating/*` 只读取最近一次分析结果
- `HTTP` 不负责触发新的全市场评级刷新

如果首轮分析还没完成：

- `GET /api/v1/rating/regime`
- `GET /api/v1/rating/leaderboard`

会返回 `503`

### 5.2 Cleanup 调度行为

按 `storage.sweep_interval_mins` 周期执行：

- 遍历 `data/**/*.jsonl`
- 根据时间戳裁剪过期记录
- 物理重写 JSONL 文件
- 删除过期 profile
- 清理非法预测历史记录

默认保留期是 `3` 天。

## 6. 配置体系

配置分成两类：

- 启动时加载的运行环境配置
- 可通过 API 动态修改的业务配置

## 6.1 持久化配置文件

路径：

```text
data/config/system_config.json
```

这个文件只保存可编辑业务配置，不保存网络 TLS 等进程级配置。

## 6.2 可通过 API 动态修改的配置

接口：

- `GET /api/v1/config`
- `PUT /api/v1/config`

当前可编辑字段：

### Rating

- `auto_analyze_interval_mins`
- `score_mean_periods`
- `htf_interval`
- `ltf_interval`

### Predict

- `look_ahead_bars`
- `surge_threshold_pct`
- `crash_threshold_pct`
- `bg_analyze_interval`
- `max_age_bars`

### 阈值规则

预测阈值有固定语义：

- `surge_threshold_pct` 必须是正数
- `crash_threshold_pct` 必须是负数

例如：

- `surge_threshold_pct = 6.0` 表示未来涨幅至少 `+6%` 才记为暴涨样本
- `crash_threshold_pct = -3.0` 表示未来跌幅至少 `-3%` 才记为暴跌样本

接口层会自动归一符号，避免把错误阈值写入配置。

## 6.3 进程级网络配置

这些配置通过环境变量提供，修改后需要重启服务：

- `BINANCE_SSL_VERIFY`
- `BINANCE_CA_BUNDLE`
- `SSL_CERT_FILE`
- `REQUESTS_CA_BUNDLE`

例如：

```bash
export BINANCE_CA_BUNDLE=/absolute/path/to/ca.pem
uvicorn main:app --host 0.0.0.0 --port 8000
```

临时关闭 TLS 校验排障：

```bash
export BINANCE_SSL_VERIFY=false
uvicorn main:app --host 0.0.0.0 --port 8000
```

默认网络参数：

- 请求超时 `30s`
- 自动重试 `2` 次
- 退避间隔 `0.8s`

## 7. Binance 并发、限流与缓存设计

这个项目没有采用“为每个交易对串行请求一次 Binance”的方式，也没有采用“完全放开并发”去撞流控。

当前客户端策略：

- 一个共享的加权限流器 `WeightedRateLimiter`
- 一个并发信号量限制最大并发请求数
- 一个 inflight 去重表，避免同一时刻重复打相同请求
- 一个本地 JSONL 市场缓存目录 `data/market_cache/**`

默认限流参数：

- `max_weight_per_minute = 900`
- `max_parallel_requests = 6`

不同接口使用不同权重：

- `exchangeInfo = 5`
- `ticker_24h = 5`
- `klines = 2`
- `funding = 1`
- `open_interest = 1`

K 线缓存策略：

- 默认只做短 TTL 去重
- 不是长时间复用旧行情
- 实时预测使用的最新 K 线缓存 TTL 只有 `3s`
- 训练阶段的大样本 K 线拉取缓存 TTL 为 `15s`

当 K 线请求 `limit > 1500` 时，客户端会自动分页拆请求并按时间顺序合并，避免触发 Binance 的 `limit` 参数错误。

## 8. Rating 详细说明

## 8.1 Universe 构建规则

服务先从 Binance `exchangeInfo` 筛出：

- `status == TRADING`
- `quoteAsset == USDT`
- `contractType == PERPETUAL`

再结合 `24h ticker.quoteVolume`：

- 小于 `min_quote_volume` 的过滤掉
- 按成交额倒序
- 取前 `universe_size`

## 8.2 单币种分析输入

每个交易对会并发抓取：

- HTF K 线：默认 `1h`
- LTF K 线：默认 `15m`
- Funding：最近 `1` 条
- OI 历史：默认 `1h * 25`

如果 HTF 或 LTF K 线不足 `30` 条，该交易对不会进入本轮有效分析结果。

## 8.3 榜单字段说明

`GET /api/v1/rating/leaderboard` 返回统一包装：

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "total": 120,
    "page": 1,
    "size": 10,
    "generated_at": "2026-03-03T10:00:00+00:00",
    "stale": false,
    "freshness": {
      "generated_at": "2026-03-03T10:00:00+00:00",
      "lag_seconds": 31.2,
      "average_gap_seconds": 300.0,
      "stale_threshold_seconds": 600.0,
      "sample_size": 11,
      "is_stale": false
    },
    "requested_symbols": ["BTCUSDT", "ETHUSDT"],
    "items": [
      {
        "rank": 1,
        "symbol": "BTCUSDT",
        "score": 83.2,
        "score_growth": 4.1,
        "score_mean": 79.5,
        "signal_strength": 61.4,
        "trend_htf": 0.008312,
        "trend_ltf": 0.003911,
        "predict_surge": 37.6,
        "predict_crash": 9.8,
        "volatility": 0.731221,
        "liquidity": 0.982341,
        "oi_growth": 12.4,
        "signal": "long",
        "score_history": [71.2, 73.1, 74.8],
        "score_history_ts": ["2026-03-03T09:30:00+00:00"]
      }
    ]
  }
}
```

### 关键字段

- `generated_at`：最近这批评分快照的生成时间
- `freshness`：新鲜度统计
- `stale`：是否过期
- `requested_symbols`：本次 `symbols` 过滤后的标准化结果
- `score_history`：最近最多 `12` 个历史评分
- `score_history_ts`：评分时间点

### 过期判断逻辑

系统不是简单按固定分钟判断，而是按最近样本平均间隔动态判断：

```text
stale_threshold_seconds = max(average_gap_seconds * 2, 60)
is_stale = lag_seconds > stale_threshold_seconds
```

也就是说：

- 如果当前数据延迟超过“平均生成间隔的 2 倍”
- 则视为过期数据

## 8.4 symbols 查询

`leaderboard` 支持 `symbols` 查询。

支持两种写法：

```text
symbols=BTCUSDT,ETHUSDT
symbols=BTC,ETH
```

系统会自动归一成 `USDT` 永续格式。

## 8.5 Regime 接口

接口：

```text
GET /api/v1/rating/regime
```

返回市场状态，包括：

- `status`
- `status_label`
- `confidence`
- `strength_index`
- `breadth_index`
- `volatility_regime`
- `trade_recommendation`
- `recommendation_desc`
- `summary`

## 9. Predict 详细说明

## 9.1 模型语义

每个 `symbol + interval` 独立训练两个二分类模型：

- `crash_model.pkl`
- `surge_model.pkl`

并保存一个：

- `scaler.pkl`

模型目录按 `config_hash` 分桶：

```text
data/models/<SYMBOL>/<INTERVAL>/profile_<config_hash>/
```

例如：

```text
data/models/ARCUSDT/15m/profile_14ceab4bf729/
```

目录内文件：

- `manifest.json`
- `scaler.pkl`
- `crash_model.pkl`
- `surge_model.pkl`

## 9.2 config_hash 参与字段

`config_hash` 与以下参数绑定：

- `symbol`
- `interval`
- `look_ahead_bars`
- `surge_threshold_pct`
- `crash_threshold_pct`
- `train_window_bars`
- `max_age_bars`
- `feature_version`
- `label_version`
- `conditional_scenarios`

因此，配置变化不会复用旧模型。

## 9.3 profile 过期语义

profile 的有效期不是按“训练时间 + 固定分钟”算，而是按训练样本的末尾行情时间算：

```text
profile_valid_until = train_data_end_time + interval_minutes * max_age_bars
```

例如：

- 周期 `15m`
- `max_age_bars = 40`

则 profile 最大有效期约为：

```text
15m * 40 = 600 分钟
```

超过这个时间后，会重新构建历史样本并重训。

## 9.4 训练与预测的真实语义

训练阶段：

- 拉取 `train_window_bars + look_ahead_bars + 80` 根 K 线
- 构建历史样本集
- 按未来收益率打暴涨/暴跌标签
- 训练两个 LightGBM 模型

推理阶段：

- 不复用上一次预测值
- 每次重新取当前最新 K 线
- 用当前最新特征做实时推理

这点非常重要：

- 缓存的是“历史样本与模型 profile”
- 不是“上一次预测结果”

## 9.5 样本不足时的回退策略

如果有效训练样本少于 `100` 条：

- 不训练 LightGBM
- 回退到规则模型 `rule_fallback`
- 仍可返回预测结果

如果 LightGBM 正样本过少：

- 模型会退化为 placeholder 概率模型
- 不会直接报错中断整批任务

## 9.6 批量预测接口

接口：

```text
POST /api/v1/predict/batch
```

请求示例：

```json
{
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
  "intervals": ["15m", "1h"]
}
```

返回示例：

```json
{
  "code": 200,
  "msg": "success",
  "meta": {
    "task_id": "predict_batch:abc123"
  },
  "data": [
    {
      "symbol": "BTCUSDT",
      "interval": "15m",
      "surge_prob": 27.14,
      "crash_prob": 8.91,
      "risk_level": "SURGE",
      "rsi": 58.42,
      "vol_breakout": 1.2734,
      "hist_confidence": 116,
      "status": "ok",
      "generated_at": "2026-03-03T10:00:00+00:00",
      "feature_open_time": "2026-03-03T09:45:00+00:00",
      "feature_close_time": "2026-03-03T10:00:00+00:00",
      "profile_trained_at": "2026-03-03T08:12:00+00:00",
      "profile_data_end_time": "2026-03-03T09:45:00+00:00",
      "profile_valid_until": "2026-03-03T19:45:00+00:00"
    }
  ]
}
```

### 结果字段

- `status`：`ok` / `error`
- `generated_at`：本次预测生成时间
- `feature_open_time`：用于推理的最新 K 线开盘时间
- `feature_close_time`：用于推理的最新 K 线收盘时间
- `profile_trained_at`：当前模型 profile 训练时间
- `profile_data_end_time`：训练样本最后一根 K 线的 close 时间
- `profile_valid_until`：当前 profile 到期时间

### 容错语义

`predict/batch` 不会因为单个 `symbol + interval` 失败就整批 `500`：

- 每个子任务独立执行
- 单项失败时，该项返回 `status=error`
- 整批接口仍然返回 `200`

## 10. API 总览

## 10.1 健康检查

```text
GET /health
```

## 10.2 Rating

```text
GET /api/v1/rating/regime
GET /api/v1/rating/leaderboard?page=1&size=10&sort_col=score&sort_desc=true&filter=all
GET /api/v1/rating/leaderboard?...&symbols=BTC,ETH
```

支持的常用排序列：

- `rank`
- `score`
- `score_growth`
- `score_mean`
- `signal_strength`
- `trend_htf`
- `trend_ltf`
- `predict_surge`
- `predict_crash`
- `volatility`
- `liquidity`
- `oi_growth`

`filter` 支持：

- `all`
- `long`
- `short`
- `neutral`

## 10.3 Predict

```text
POST /api/v1/predict/batch
```

## 10.4 Logs

```text
GET /api/v1/logs/recent?limit=120
GET /api/v1/logs/stream?limit=60
```

SSE 调试示例：

```bash
curl -N http://127.0.0.1:8000/api/v1/logs/stream
```

## 10.5 Config

```text
GET /api/v1/config
PUT /api/v1/config
```

示例：

```bash
curl -X PUT 'http://127.0.0.1:8000/api/v1/config' \
  -H 'Content-Type: application/json' \
  -d '{
    "rating": {
      "auto_analyze_interval_mins": 5,
      "score_mean_periods": 12,
      "htf_interval": "1h",
      "ltf_interval": "15m"
    },
    "predict": {
      "look_ahead_bars": 6,
      "surge_threshold_pct": 6.0,
      "crash_threshold_pct": -3.0,
      "bg_analyze_interval": "15m",
      "max_age_bars": 40
    }
  }'
```

注意：

- 改 `rating` 配置后，下一轮后台自动分析会用新参数
- 改 `predict` 配置后，后续预测请求会立刻切到新的 `config_hash`
- 非法旧 profile 会被清理

## 11. 数据目录与文件说明

默认数据根目录：

```text
data/
```

主要子目录：

```text
data/
├── config/system_config.json
├── rating/snapshots.jsonl
├── rating/history/<SYMBOL>.jsonl
├── predict/history/<SYMBOL>__<INTERVAL>.jsonl
├── models/<SYMBOL>/<INTERVAL>/profile_<config_hash>/
├── market_cache/<namespace>/<cache_key>.jsonl
└── logs/execution_events.jsonl
```

### 11.1 Rating 快照

路径：

```text
data/rating/snapshots.jsonl
```

用途：

- 保存每一轮完整评级快照
- `leaderboard` 与 `regime` 默认基于这里的最近快照

### 11.2 Rating 历史

路径：

```text
data/rating/history/<SYMBOL>.jsonl
```

用途：

- 保存单个交易对的历史评分轨迹
- 用于：
  - `score_growth`
  - `score_mean`
  - `score_history`
  - 候选行为判断

### 11.3 Prediction 历史

路径：

```text
data/predict/history/<SYMBOL>__<INTERVAL>.jsonl
```

用途：

- 保存每次预测的结果历史
- 用于留档和给 `Rating` 榜单补充最近预测概率

注意：

- 它不是模型本体
- 也不是下一次预测的直接缓存值

### 11.4 市场短缓存

路径：

```text
data/market_cache/<namespace>/<cache_key>.jsonl
```

用途：

- 存放 Binance 公共接口的短时缓存
- 主要作用是去重与削峰

### 11.5 执行日志

路径：

```text
data/logs/execution_events.jsonl
```

用途：

- 给 `/api/v1/logs/recent`
- 给 `/api/v1/logs/stream`
- 给 `/preview/` 页面日志流

## 12. JSONL 保留与清理策略

所有 JSONL 都由 `JsonlStore` 统一管理。

规则：

- 每条记录必须带时间戳
- 超过保留期的记录会被裁掉
- 裁剪不是逻辑删除，而是重写文件
- 如果文件被裁到空，会直接删除该文件

默认保留期：

```text
storage.retention_days = 3
```

因此：

- 不会无限追加
- 不会因为历史行数不清理而炸盘

## 13. Web 预览服务

预览页用于本地调试和 API 联调，不是生产正式前端。

路径：

- `/preview/`
- `/preview/app.js`
- `/preview/styles.css`
- `/preview/app-config.js`
- `/preview/api-config`

特点：

- 与 API 同域部署
- 前端直接请求 `/api/v1/...`
- 不需要 CORS

## 13.1 预览页安全策略

预览路由只开放白名单文件，不暴露整个目录。  
同时附带以下安全头：

- `Content-Security-Policy`
- `X-Frame-Options: DENY`
- `X-Content-Type-Options: nosniff`
- `Cross-Origin-Resource-Policy: same-origin`
- `Referrer-Policy: strict-origin-when-cross-origin`

## 13.2 反向代理部署建议

不要把预览页和 API 拆成两个域名。  
直接把整个 FastAPI 服务原样反向代理即可。

示例：

```nginx
server {
    listen 80;
    server_name your-domain;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## 14. 常见问题

## 14.1 为什么 `Rating` 不是通过 HTTP 触发更新？

因为设计目标就是“命令行启动即进入后台分析循环”。  
否则每次读接口都现场分析，会导致：

- API 变慢
- 调度不可控
- 对 Binance 压力更不稳定

因此现在的语义是：

- 命令行启动进程 = 开始自动分析
- HTTP = 读取最新结果

## 14.2 为什么 `predict/batch` 首次调用很慢？

首次慢通常是因为：

- 需要拉取大量训练 K 线
- 需要构建训练样本
- 需要训练两个 LightGBM 模型
- 还要经过 Binance 限流器

后续同 `symbol + interval + config_hash` 命中有效 profile 时会快很多。

## 14.3 为什么评分榜单里有 `stale=true`？

因为当前快照生成间隔已经明显落后于历史平均节奏。  
系统判断条件是：

- 当前延迟 `lag_seconds`
- 是否超过最近平均间隔的 `2` 倍

## 14.4 为什么会出现 TLS 证书错误？

常见于公司代理、网关或自签 CA 场景。  
解决方式：

- 给 `BINANCE_CA_BUNDLE`
- 或临时 `BINANCE_SSL_VERIFY=false`

## 15. 验证与测试

语法/编译检查：

```bash
python3 -m compileall src main.py tests
```

单元测试：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

简单导入检查：

```bash
python3 -c 'from main import app; print(app.title)'
```

## 16. 当前实现边界

当前版本已经实现：

- 自动 `Rating`
- LightGBM `Predict`
- JSONL 轻量存储
- 3 天 TTL 物理清理
- 同域 API + 预览 Web
- 日志流
- 配置热更新

当前没有实现：

- 实盘下单
- 账户仓位与订单管理
- 多交易所支持
- 完整生产鉴权体系

如果后续要接入真实交易系统，建议把本服务作为“只读分析层”，由上层交易系统消费它的 API 结果。

## 17. 独立持仓风险服务

`Risk Monitor` 是一个独立于主分析服务的 FastAPI 进程，目标是解决“持仓实时风控”问题，而不是重复实现一套评分或预测系统。

### 17.1 设计定位

- 单个 Binance `UM Futures` 账户
- 通过 Binance 私有 API 和用户数据流跟踪账户与持仓
- 通过 Futures / Spot 市场流跟踪盘口、标记价、成交和价差
- 通过主分析服务 API 复用 `Rating + Predict` 结论
- 输出实时仓位风险、账户总风险、告警历史和 SSE 告警流

### 17.2 为什么独立成单独服务

- 主分析服务只消费公开市场数据，不应该承担私有账户鉴权和用户数据流状态机
- 持仓风险服务是高频事件驱动，生命周期和主分析服务不同
- 两个服务独立后，可以分别重启、分别扩容、分别对接不同上层系统

## 18. 风险服务的数据源与评估逻辑

### 18.1 Binance 私有账户数据

风险服务使用以下私有能力：

- REST 冷启动：
  - `/fapi/v3/balance`
  - `/fapi/v3/positionRisk`
- User Data Stream：
  - `ACCOUNT_UPDATE`
  - `ORDER_TRADE_UPDATE`
  - `MARGIN_CALL`
  - `listenKeyExpired`

### 18.2 Binance 实时市场数据

为了识别“突然砸盘、盘口抽空、深度异常”，风险服务订阅的是“当前持仓 symbol”对应的这些流：

Futures：

- `markPrice@1s`
- `depth5@100ms`
- `aggTrade`

Spot：

- `bookTicker`
- `miniTicker`

### 18.3 主分析服务复用方式

风险服务不会直接 import 主分析服务内部对象，而是通过 HTTP 调下面这些接口：

- `GET /api/v1/rating/regime`
- `GET /api/v1/rating/leaderboard?symbols=...`
- `POST /api/v1/predict/batch`

默认主分析服务地址：

```bash
export RISK_ANALYSIS_BASE_URL=http://127.0.0.1:8000/api/v1
```

### 18.4 当前风险因子

每个持仓当前会综合计算这些风险因子：

- `liquidation`：距离爆仓价的缓冲
- `stop_loss`：距离分析器给出的止损位缓冲
- `depth`：top5 深度失衡、买盘/卖盘塌缩
- `spread`：买卖点差异常放大
- `basis`：现货/合约价差、标记价偏离
- `funding`：资金费率对当前持仓方向是否不利
- `impulse`：短时价格冲击、主动买卖流、成交额激增
- `analysis_conflict`：持仓方向是否与 `Rating/Predict/market_regime` 冲突
- `margin_call`：近期是否触发 Binance 保证金预警

### 18.5 当前风险等级

- `LOW`
- `ELEVATED`
- `HIGH`
- `CRITICAL`

账户总风险按仓位名义价值加权汇总，不是简单平均。

## 19. 风险服务目录与数据落盘

风险服务只写自己的目录：

```text
data/risk_monitor/
├── alerts/alerts.jsonl
├── logs/risk_events.jsonl
└── state/
    ├── latest_positions.json
    ├── latest_account.json
    └── latest_metrics.json
```

语义：

- `alerts.jsonl`：高风险、爆仓接近、Margin Call 等告警事件
- `risk_events.jsonl`：服务执行日志、流连接、分析刷新、清理记录
- `latest_positions.json`：最新仓位风险快照
- `latest_account.json`：最新账户视图和聚合风险
- `latest_metrics.json`：当前服务指标和流状态

与主服务一致：

- 默认只保留 `3` 天
- 超过保留期会物理清理
- 高频 WS 原始事件不会逐条全量落盘，避免 JSONL 爆炸

## 20. 风险服务配置与环境变量

### 20.1 Binance 账户凭证

推荐直接使用模板文件：

```bash
cp .env.risk-monitor.example .env.risk-monitor
```

然后填写：

```bash
BINANCE_FUTURES_API_KEY=your_api_key_here
BINANCE_FUTURES_API_SECRET=your_api_secret_here
```

风险服务启动时会自动按以下顺序加载本地环境文件：

- `RISK_MONITOR_ENV_FILE` 指向的文件
- `.env.risk-monitor`
- `.env`

如果你不用文件，也可以直接导出环境变量。

至少配置：

```bash
export BINANCE_FUTURES_API_KEY=xxxx
export BINANCE_FUTURES_API_SECRET=xxxx
```

兼容变量名：

```bash
export BINANCE_API_KEY=xxxx
export BINANCE_API_SECRET=xxxx
```

### 20.2 主分析服务地址

如果主分析服务不在本机 `8000`，需要改：

```bash
export RISK_ANALYSIS_BASE_URL=http://127.0.0.1:8000/api/v1
```

### 20.3 TLS 与网络

风险服务同样支持：

- `BINANCE_SSL_VERIFY`
- `BINANCE_CA_BUNDLE`
- `SSL_CERT_FILE`
- `REQUESTS_CA_BUNDLE`
- `RISK_MONITOR_TIMEOUT_SECONDS`

如果你的运行环境存在企业代理、自签证书链或中间人证书，优先给：

```bash
BINANCE_CA_BUNDLE=/absolute/path/to/ca.pem
```

只有临时排障时才建议：

```bash
BINANCE_SSL_VERIFY=false
```

### 20.4 典型启动顺序

先启动主分析服务：

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

再启动风险服务：

```bash
uvicorn risk_monitor_main:app --host 0.0.0.0 --port 8010
```

## 21. 风险服务 API

### 21.1 健康检查

```text
GET /health
```

### 21.2 账户与持仓

```text
GET /api/v1/risk/account
GET /api/v1/risk/positions
GET /api/v1/risk/positions/{symbol}
GET /api/v1/risk/metrics
```

### 21.3 告警与事件流

```text
GET /api/v1/risk/alerts/recent
GET /api/v1/risk/alerts/stream
GET /api/v1/risk/events/recent
GET /api/v1/risk/events/stream
```

### 21.4 风险服务可视化页面

`8010` 现在自带独立预览页，不依赖主服务的 `Frontend-Preview`：

```text
GET /preview/
GET /preview/app.js
GET /preview/styles.css
GET /preview/app-config.js
GET /preview/api-config
```

页面接口与返回字段的完整说明见：

- [Docs/风险监控页面API说明.md](Docs/风险监控页面API说明.md)

页面用途：

- 账户总风险、最大单仓风险、流状态概览
- 当前持仓风险卡片
- 实时告警流
- 运行事件流

访问示例：

```bash
open http://127.0.0.1:8010/preview/
```

SSE 示例：

```bash
curl -N http://127.0.0.1:8010/api/v1/risk/alerts/stream
curl -N http://127.0.0.1:8010/api/v1/risk/events/stream
```

## 22. 风险服务当前实现边界

当前版本已经实现：

- 单账户 `UM Futures` 持仓跟踪
- Binance 用户数据流
- Futures `markPrice + depth5 + aggTrade`
- Spot `bookTicker + miniTicker`
- 复用主分析服务 `Rating + Predict`
- 仓位风险评分与账户总风险
- JSONL 告警历史和 SSE 告警流
- 独立 `8010` 风格 API 服务

当前仍未实现：

- 多账户
- 更深盘口本地 order book
- webhook / Telegram / 企业微信告警
- 自动平仓或交易执行
- 多交易所
