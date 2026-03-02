# 币安 AI 量化系统 - 前端 API 需求说明文档

本文档旨在为后端工程师提供基于当前前端原型（UI界面与交互逻辑）所需的完整 RESTful API 接口规范与数据结构定义。

## 概览功能模块
当前前端项目划分为三大核心视图，需要对应的 API 服务支持：
1. **实时评级 (Rating)**：包括市场宏观状态（Regime）的获取、Top N 流动性池的实时评分列表查询（含分页与多条件排序）。
2. **价格预测 (Predict)**：支持核心模型的单交易对多时间框架或多交易对多时间框架的灵活并发计算。
3. **系统配置 (Settings)**：前端进行核心算法参数的持久化修改与查询。

---

## 1. 实时评级服务 (Rating API)

### 1.1 获取市场宏观状态 (Market Regime)
> **Endpoint**: `GET /api/v1/rating/regime`
> **描述**: 对应前端“市场状态 (Regime)”和“AI 交易建议”卡片的信息渲染。

**响应体 (Response JSON):**
```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "status": "bullish",                  // 状态类型: bullish, bearish, neutral 等
    "status_label": "多头阶段 (Bullish)", // 状态的中文或展示文本
    "confidence": 0.84,                   // 置信度 (例如: 84%)
    "strength_index": 0.68,               // 强度指数
    "breadth_index": 0.72,                // 广度指数 (72%)
    "volatility_regime": "elevated",      // 波动率级别 (elevated, normal, extreme)
    "trade_recommendation": "long",       // 建议交易方向: long, short, wait
    "recommendation_desc": "市场呈现强劲多头特征，建议配置多头仓位。当前挤压爆仓风险偏低。"
  }
}
```

### 1.2 获取实时评级榜单 (Leaderboard)
> **Endpoint**: `GET /api/v1/rating/leaderboard`
> **描述**: 核心列表数据。不仅用于首屏展示，还要求后端承担基于全市场数据的排序与分页过滤逻辑（前端只负责传参）。
> **查询参数 (Query Params)**:
> - `page`: 当前页码，默认 `1`
> - `size`: 每页获取数，Top N（如 `10`, `50`，传极大的值可视作"全部"）
> - `sort_col`: 排序字段名（例如: `score`, `score_growth`, `predict_surge`, `trend` 等）
> - `sort_desc`: `boolean`，是否降序
> - `filter`: 信号方向过滤（`all`, `long`, `short`）

**响应体 (Response JSON):**
```json
{
  "code": 200,
  "data": {
    "total": 521,            // 全市场标的总数
    "page": 1, 
    "size": 10,
    "items": [
      {
        "rank": 1,                    // 绝对排名（跨页计算的真实排名）
        "symbol": "BTCUSDT",          // 交易对名称
        "score": 85.4,                // 综合总分
        "score_growth": 12.5,         // 总分增长（相对上一统计周期）
        "score_mean": 80.2,           // 近 N 期均分
        "signal_strength": 88,        // 信号强度
        "trend_htf": 0.89,            // 大级别趋势 (对应原型中的 trend)
        "trend_ltf": 0.72,            // 小级别趋势
        "predict_surge": 34.1,        // AI预测暴涨概率 (%)
        "predict_crash": 5.2,         // AI预测暴跌概率 (%)
        "volatility": 0.61,           // 波动率
        "liquidity": 1.0,             // 流动性
        "oi_growth": 12.4,            // 持仓量增长 (%)
        "signal": "long"              // 建议信号 (long|short|neutral)
      }
      // ... 更多标的
    ]
  }
}
```

---

## 2. 价格预测服务 (Price Prediction API)

### 2.1 批量计算价格预测网格
> **Endpoint**: `POST /api/v1/predict/batch`
> **描述**: 接收前端传来的 "NxM" 个并发计算请求。即多个交易对和多个时间框架的组合查询。前端目前支持输入多个币种以及勾选若干个币安规范K线周期。

**请求体 (Request JSON):**
```json
{
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
  "intervals": ["3m", "15m", "1h"]
}
```

**响应体 (Response JSON):**
> 应当返回一个打平（平展）的计算结果数组，前端会在表格中按单行渲染每一条分析记录。

```json
{
  "code": 200,
  "data": [
    {
      "symbol": "BTCUSDT",
      "interval": "15m",
      "surge_prob": 64.2,          // 暴涨概率 (%)
      "crash_prob": 8.4,           // 暴跌概率 (%)
      "risk_level": "SURGE",       // 风险/机会评估结果枚举 (EXTREME=极度暴跌危危, SURGE=极大概率暴涨, NEUTRAL=震荡)
      "rsi": 68.4,                 // 界面参考指标 (RSI)
      "vol_breakout": 1.4,         // 界面参考指标 (Vol Breakout 倍数)
      "hist_confidence": 320       // 历史相似度置信度样本数
    },
    {
      "symbol": "BTCUSDT",
      "interval": "1h",
      "surge_prob": 12.1,
      "crash_prob": 14.5,
      "risk_level": "NEUTRAL",
      "rsi": 45.2,
      "vol_breakout": 0.8,
      "hist_confidence": 150
    }
    // ... 补充其他组合的结果
  ]
}
```

---

## 3. 系统配置服务 (Settings API)

### 3.1 获取所有系统级配置 (Get Config)
> **Endpoint**: `GET /api/v1/config`
> **描述**: 页面初始化时拉取后端设置以回显至 HTML 表单。

**响应体 (Response JSON):**
```json
{
  "code": 200,
  "data": {
    "rating": {
      "auto_analyze_interval_mins": 5,      // 自动评级分析周期间隔 (分钟)
      "score_mean_periods": 12,             // 均分统计期数 (N期)
      "htf_interval": "1h",                 // 大周期K线标识
      "ltf_interval": "15m"                 // 小周期K线标识
    },
    "predict": {
      "look_ahead_bars": 6,                 // 趋势看穿K线根数
      "surge_threshold_pct": 2.0,           // 暴涨判定阈值 (%)
      "crash_threshold_pct": -2.0,          // 暴跌判定阈值 (%)
      "bg_analyze_interval": "15m"          // 默认后台独立运行的时间框架分析周期
    }
  }
}
```

### 3.2 保存/更新系统配置 (Update Config)
> **Endpoint**: `PUT /api/v1/config`
> **描述**: 根据保存按钮所在的 Form 维度，分别或合并提交配置。

**请求体 (Request JSON):**
可以使用与 `GET /api/v1/config` 查询出的 JSON 数据结构一致的 Payload（可按需只传 `rating` 块或 `predict` 块）。

**响应体:**
成功时只需返回类似于 `{ "code": 200, "msg": "Config updated successfully" }`。


---

## 4. 后续前端工程化需注意的关键点
1. **统一异常状态处理**：任何超出范围的接口计算异常或后台未正常捕获的币种数据查询，希望以统一格式 `code: 500` 和 `msg: "后端给出的友好的错误提示"` 返回，前端全局拦截后会展示给用户。
2. **鉴权预留**：如系统有用户层级划分，可能需要统一在 `Request Headers` 加入 `Authorization: Bearer <Token>`。目前需求分析暂不包含登录注册逻辑，但请后端保留扩展接口拦截器权限的能力。
3. **性能建议**：因前台“并发预测接口”可能会存在 `(10个极速挑选交易对 × 5个勾选周期 = 50个查询项)` 的高并发，希望后端在该 Endpoint 上进行适当的并行与缓存优化，避免前端长时间挂起超时 (`timeout` 前端暂定为 `15000ms`)。
