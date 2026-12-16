# Alpha Radar Web — Vite + React + Ant Design

**Date:** 2026-12-15  
**Decision:** Option A (user confirmed)

## Goal

Replace vanilla `web/public` SPA with a tech dark console using Vite + React + TypeScript + Ant Design + lightweight-charts. Keep existing Go API contracts and view set.

## Stack

- Vite 6 + React 18 + TypeScript
- Ant Design 5 (dark algorithm + custom tokens)
- react-router-dom
- lightweight-charts (TradingView) for K-line
- dayjs for dates

## Views (parity)

| Route | Page | Notes |
|-------|------|-------|
| `/` `#/dash` | Dashboard | stats, doctor, IC, backtest, research |
| `/rec` | Recommendations | stock/etf/fund tabs, industry/risk filters, rerun |
| `/universe` | Universe | searchable table + **pagination** |
| `/detail/:symbol` | Detail | profile + **K D/W/M + range presets** |
| `/spot` | Spot | intraday board |
| `/portfolio` | Portfolio | sim positions + from-recs |
| `/sync` | Sync | progress, jobs, cancel, enqueue |

## K-line (industry standard)

- Candlestick + volume via lightweight-charts
- Period: D / W / M (client aggregate from daily bars)
- Range: 1M / 3M / 6M / 1Y / 3Y / YTD / ALL + custom from–to
- Optional MACD/KDJ readout (same formulas as legacy)

## Deploy

- Dev: `npm run dev` → `:5173`, proxy `/api` → `:8080`
- Prod: `npm run build` → `web/dist`; nginx mounts `web/dist` (compose update)
- Legacy snapshot kept at `web/legacy-public/` for reference only

## Out of scope

- API schema changes
- Auth UI beyond existing Bearer token localStorage
- Next.js / SSR
