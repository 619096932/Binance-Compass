# Binance Perpetual Futures Rating Service

后端包含两条核心链路：

- `Rating`：复刻文档中的币安永续合约实时评级、候选信号和市场状态计算。
- `Predict`：提供 LightGBM 概率预测、配置指纹模型目录、自动重训与批量预测 API。

## 运行

```bash
uvicorn main:app --reload
```

服务启动后会自动进入后台分析循环：

- 进程启动即执行首轮 `Rating` 全市场分析
- 之后按 `rating.auto_analyze_interval_mins` 周期持续刷新
- HTTP 接口默认只读取最近一次分析结果，不负责触发刷新
- 如果首轮分析尚未完成，`/api/v1/rating/*` 会返回 `503`

## Web 预览服务

- 预览首页：`/preview/`
- 预览资源：`/preview/app.js`、`/preview/styles.css`
- 前端运行时配置：`/preview/app-config.js`
- 同域 API 配置说明：`/preview/api-config`

安全策略：

- 只对白名单资源开放 `Frontend-Preview` 文件，不会暴露整个仓库目录。
- 预览路由带 `CSP`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff` 等响应头。
- 当前设计按“同域部署”使用，前端调用 API 直接走相对路径 `/api/v1/...`，不需要 CORS。

## 对接配置

同一服务下前端应这样对接：

- API 基址：`/api/v1`
- Rating Regime：`GET /api/v1/rating/regime`
- Rating Leaderboard：`GET /api/v1/rating/leaderboard`
- Batch Predict：`POST /api/v1/predict/batch`
- Log Recent：`GET /api/v1/logs/recent`
- Log Stream (SSE)：`GET /api/v1/logs/stream`
- Config：`GET /api/v1/config`、`PUT /api/v1/config`

预测阈值约定：

- `surge_threshold_pct` 始终按正数保存，例如 `4.0` 表示未来涨幅至少 `+4%`
- `crash_threshold_pct` 始终按负数保存，例如 `-3.0` 表示未来跌幅至少 `-3%`
- API 如果收到错误符号，会自动归一化到这个规则，避免把“低于 +3%”误标成暴跌

如果挂到反向代理后面，只需要把整个 FastAPI 服务原样反代出去即可，不要再把前端单独配成跨域源。

## 分析服务执行方式

当前设计里，完整数据分析服务是“命令行启动进程后自动执行”的模式，不依赖 HTTP 触发：

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

启动后后台任务会自动运行，逻辑在 `BackgroundScheduler`。HTTP 只用于：

- 读取最近一次分析结果
- 发起显式预测请求
- 修改配置

## Binance TLS 配置

如果服务端访问 Binance 时出现：

```json
{"code":500,"msg":"Network error: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] ...>"}
```

说明当前机器出口链路插入了自签证书，服务端需要显式配置信任链。支持两种方式：

1. 推荐：指定企业/代理 CA 证书

```bash
export BINANCE_CA_BUNDLE=/absolute/path/to/ca.pem
uvicorn main:app --host 0.0.0.0 --port 8000
```

也兼容标准环境变量：

```bash
export SSL_CERT_FILE=/absolute/path/to/ca.pem
```

2. 仅内网排障时临时关闭校验，不建议长期使用

```bash
export BINANCE_SSL_VERIFY=false
uvicorn main:app --host 0.0.0.0 --port 8000
```

优先级：

- `BINANCE_CA_BUNDLE`
- `SSL_CERT_FILE`
- `REQUESTS_CA_BUNDLE`

如果同时设置 `BINANCE_SSL_VERIFY=false`，则会直接关闭 Binance 请求的 TLS 证书校验。

也支持网络超时与重试参数：

```bash
export BINANCE_SSL_VERIFY=true
export BINANCE_CA_BUNDLE=/absolute/path/to/ca.pem
```

服务默认：

- 单次请求超时 `30s`
- 网络重试 `2` 次
- 退避间隔 `0.8s`

## Predict 批量容错

`POST /api/v1/predict/batch` 现在对单个 `symbol + interval` 的网络失败做了容错：

- 优先重试瞬时网络超时
- 若该项仍失败且本地存在最近预测历史，则返回 `status=stale`
- 若该项无历史缓存，则返回 `status=error`
- 不会因为单个组合失败导致整批接口直接 `500`

## 执行日志流

当前服务已经提供统一的后台日志流，网页可以实时看到：

- 手动批量预测的开始、单交易对进度、模型命中或重训、完成状态
- 后台实时评级循环的开始、分析阶段、快照落盘、预测预热
- 后台清理任务的开始、完成和异常

接口：

- 最近日志：`GET /api/v1/logs/recent?limit=120`
- 实时流：`GET /api/v1/logs/stream?limit=60`

`/preview/` 页面已经接入这个 SSE 日志流窗口。

## 关键设计

- 所有历史数据使用 `data/**/*.jsonl` 存储，默认保留 3 天，后台会周期性物理清理过期行。
- 币安访问通过共享限流器、请求去重和本地 JSONL 缓存统一调度，避免 API 请求直接打满外部接口。
- 预测模型按 `symbol + interval + config_hash` 独立存储，配置变化或模型过期会自动重训。
