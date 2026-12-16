# Alpha Radar（阿尔法雷达）

A 股 / 公募基金 / ETF 数据同步与投研推荐平台。

> **免责声明**：本项目仅供学习与研究，输出的标的推荐不构成投资建议。

需求开发状态与验收记录见 [`docs/REQUIREMENT_STATUS.md`](docs/REQUIREMENT_STATUS.md)（对照技术方案与推荐改造方案）。

## 当前进度

| 阶段 | 状态 |
|------|------|
| **P0** | ✅ 骨架、Compose、任务链路 |
| **P1** | ✅ instruments / daily_bars / calendar / ETF / doctor / scheduler |
| **P2** | ✅ 公募净值、**rules-v4** 多因子推荐、推荐/基金 API、简易 Web |
| **数据** | ✅ 主板日线 hist 对齐 100%（上市日起） |

### P2 能力

| 能力 | 说明 |
|------|------|
| `fund_nav` / `open_fund_basic` | 天天基金主动股混净值同步 |
| `financials` / `daily_basic` | 业绩快报（ROE/同比等）+ 估值（PE/PB） |
| `analyze_daily` | **rules-v4**：申万一级中性 + ICIR 滚动加权；估值/质量/成长/动量/流动性/风险 |
| API | `/funds` `/funds/{symbol}/nav|bars` `/recommendations` `/dashboard`；任务可 `POST /sync/jobs/{id}/cancel` |
| Web | http://localhost:3000 （同步中心 / 推荐 / 标的图） |
| scheduler | 交易日 16:30 `daily_eod`(全市场) → 成功后链式 `analyze_daily`；21:00 fund_nav；周日 22:00 financials；22:30 doctor |

### 手动同步示例

```bash
# 公募列表 + 净值（limit 控制数量）
curl -X POST localhost:8080/api/v1/sync/jobs -H 'Content-Type: application/json' \
  -d '{"job_type":"fund_nav","payload":{"limit":40,"start_date":"2025-01-01"}}'

# 跑推荐
curl -X POST localhost:8080/api/v1/sync/jobs -H 'Content-Type: application/json' \
  -d '{"job_type":"analyze_daily","payload":{"limit":800}}'

# 最新推荐
curl 'localhost:8080/api/v1/recommendations/latest?asset_class=stock&limit=20'

# 体检 / 仪表盘
curl localhost:8080/api/v1/doctor/latest
curl localhost:8080/api/v1/dashboard
```

> 本机若开了坏掉的 `HTTPS_PROXY`，sync-worker 已内置临时去代理；启动前也可 `unset HTTPS_PROXY`。

## 技术栈

| 层 | 选型 |
|----|------|
| API | Go 1.21+（chi） |
| 同步 / 分析 | Python 3.11+ |
| 数据库 | MySQL 8 |
| 队列 | Redis Streams（无 Celery） |
| 部署 | Docker Compose + `data/` 持久化 |
| Web | Vite + React + Ant Design + lightweight-charts（nginx profile `web`） |

## 快速启动（Docker）

```bash
make env data
make up
# Web（先 build 再起 nginx）
make web-up
make health
```

## 本地联调（无 Docker）

```bash
export MYSQL_DSN='alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4'
export REDIS_ADDR=127.0.0.1:6379
export REDIS_PASSWORD=redis123
export API_ADDR=:8080

# API
cd services/api && go run ./cmd/server

# sync-worker / analyzer（另开终端）
cd services/sync-worker && python3.12 -m app.worker
cd services/analyzer && PYTHONPATH=. python3.12 -m app.worker

# Web（Vite 开发服，代理 API → :8080）
make web-install
make web-dev
# 浏览器打开 http://127.0.0.1:5173
# 生产静态：make web-build → web/dist，再 make web-up（:3000）
```

## 文档

- [完整技术方案](docs/TECH_DESIGN.md)
- [开源调研摘要](docs/RESEARCH.md)
- [Web 改造规格](docs/superpowers/specs/2026-12-15-web-antd-redesign.md)

## 目录

```
alpha-radar/
├── docs/
├── deploy/                 # compose + mysql init + nginx + .env.example
├── data/                   # 持久化（gitignore）
├── web/                    # Vite + React + antd 前端（build → dist）
│   └── legacy-public/      # 旧版 vanilla SPA 快照
├── services/
│   ├── api/                # Go API
│   ├── sync-worker/        # Python 同步
│   ├── analyzer/           # Python 分析 / 推荐
│   └── scheduler/          # Go 定时投递
└── scripts/
```
