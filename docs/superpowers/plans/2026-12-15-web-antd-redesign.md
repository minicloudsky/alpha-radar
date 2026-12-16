# Plan: Web Ant Design Redesign

**Spec:** `docs/superpowers/specs/2026-12-15-web-antd-redesign.md`

## Done

1. Scaffold `web/` Vite + React + TS; deps antd / icons / router / lightweight-charts / dayjs
2. App shell + 7 routes (dash/rec/universe/detail/spot/portfolio/sync)
3. API client + format/bars helpers; K-line D/W/M + range presets
4. Instruments API `total` for table pagination
5. Compose mount `web/dist`; Makefile `web-install|web-dev|web-build|web-up`
6. Legacy snapshot at `web/legacy-public/`

## Verify

```bash
make web-build
make web-dev   # :5173
# or
make web-up    # :3000 nginx
curl -s 'http://127.0.0.1:8080/api/v1/instruments?page=1&page_size=2' | jq '.data.total'
```
