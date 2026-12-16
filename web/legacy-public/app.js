const API = (window.AR_API_BASE || (location.port === "3000"
  ? "http://127.0.0.1:8080/api/v1"
  : "/api/v1")).replace(/\/$/, "");

const state = {
  view: "dash",
  assetClass: "stock",
  recs: [],
  selected: null,
  period: "D",
  series: [],
  kind: "stock",
  industries: [],
  industryMap: {}, // L2 → L1
  recIndustry: "",
  uniIndustry: "",
  chartPreset: "1Y", // 1M/3M/6M/1Y/3Y/YTD/ALL/custom
  chartFrom: "",
  chartTo: "",
};

async function api(path, opts) {
  const headers = { "Content-Type": "application/json" };
  const tok = (window.AR_API_TOKEN || localStorage.getItem("AR_API_TOKEN") || "").trim();
  if (tok) headers["Authorization"] = `Bearer ${tok}`;
  const res = await fetch(`${API}${path}`, {
    headers,
    ...opts,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok || (typeof body.code === "number" && body.code !== 0)) {
    throw new Error(body.message || res.statusText || "request failed");
  }
  return body.data;
}

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

function parseJSON(v, fallback) {
  if (v == null) return fallback;
  if (typeof v === "object") return v;
  try { return JSON.parse(v); } catch { return fallback; }
}

function fmtDate(v) { return v ? String(v).slice(0, 10) : "—"; }
function num(v, d = 2) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toLocaleString("zh-CN", { maximumFractionDigits: d, minimumFractionDigits: 0 });
}
function pct(v) { return v == null || Number.isNaN(Number(v)) ? "—" : `${Number(v).toFixed(1)}%`; }
function money(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  const abs = Math.abs(n);
  if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万`;
  return n.toFixed(2);
}

const FORMULA = {
  val: "行业内排名：z = 0.55×行业百分位(EP) + 0.45×行业百分位(1/PB)。EP=100/PE。同行业相对便宜才得高分。贡献 = 权重 × z",
  qual: "行业内排名：z = 0.70×行业百分位(ROE) + 0.30×行业百分位(毛利率)。金融等无毛利率时权重转移。贡献 = 权重 × z",
  growth: "行业内排名：z = 0.40×行业百分位(营收同比) + 0.60×行业百分位(净利同比)。极端同比按排名而非线性加分。贡献 = 权重 × z",
  mom: "全市场标准化：z = 0.20×z(5日) + 0.45×z(20日) + 0.35×z(60日)。2%–98% 缩尾。贡献 = 权重 × z",
  liq: "全市场标准化：z = z(20日均成交额)。贡献 = 权重 × z",
  risk: "全市场：z = 0.50×(−z(20日年化波动)) + 0.50×z(60日最大回撤)。波动低、回撤浅得分高。贡献 = 权重 × z",
  估值: "行业内排名：PE/PB 相对同业。贡献 = 权重 × z",
  质量: "行业内排名：ROE + 毛利率。贡献 = 权重 × z",
  成长: "行业内排名：营收/净利同比。贡献 = 权重 × z",
  动量: "全市场 z：近 5/20/60 日收益。贡献 = 权重 × z",
  流动性: "全市场 z：20 日均成交额。贡献 = 权重 × z",
  风险: "全市场：低波动、浅回撤。贡献 = 权重 × z",
  业绩: "基金业绩 z = 0.25×z(20日) + 0.25×z(60日) + 0.25×z(半年) + 0.25×z(1年)。贡献 = 权重 × z",
};

const VIEWS = new Set(["dash", "rec", "universe", "detail", "spot", "portfolio", "sync"]);

function viewFromHash() {
  const raw = (location.hash || "").replace(/^#\/?/, "").split("?")[0].trim();
  return VIEWS.has(raw) ? raw : "dash";
}

function show(view, { persist = true } = {}) {
  if (!VIEWS.has(view)) view = "dash";
  state.view = view;
  $$(".nav").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  if (persist) {
    const next = `#${view}`;
    if (location.hash !== next) {
      history.replaceState(null, "", next);
    }
  }
  if (view === "dash") loadDash();
  if (view === "rec") loadRec();
  if (view === "universe") loadUniverse();
  if (view === "detail") loadHotPicks();
  if (view === "spot") loadSpot();
  if (view === "portfolio") loadPortfolio();
  if (view === "sync") {
    loadSyncPage();
  } else {
    stopJobPoll();
  }
}

$$(".nav").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
window.addEventListener("hashchange", () => {
  const v = viewFromHash();
  if (v !== state.view) show(v, { persist: false });
});

async function ensureIndustries() {
  if (state.industries.length) return state.industries;
  try {
    const [inds, map] = await Promise.all([
      api("/meta/industries"),
      api("/meta/industry-map").catch(() => ({ items: [] })),
    ]);
    state.industries = inds.items || [];
    state.industryMap = {};
    for (const it of map.items || []) {
      if (it.industry) state.industryMap[it.industry] = it.industry_l1 || "未分类";
    }
  } catch {
    state.industries = [];
  }
  fillIndustryPickers();
  return state.industries;
}

function fillIndustryPickers() {
  bindIndustryPicker("rec", () => {
    const visible = filteredRecs();
    if (!visible.find((r) => r.symbol === state.selected?.symbol)) {
      state.selected = visible[0] || null;
      if (state.selected) selectRec(state.selected.symbol);
      else {
        $("#rec-detail").innerHTML = `<p class="muted">没有匹配项。</p>`;
        renderRecList();
      }
    } else renderRecList();
  });
  bindIndustryPicker("uni", () => loadUniverse());
}

function bindIndustryPicker(prefix, onChange) {
  const btn = $(`#${prefix}-industry-btn`);
  const panel = $(`#${prefix}-industry-panel`);
  if (!btn || !panel) return;
  const cur = prefix === "rec" ? state.recIndustry : state.uniIndustry;
  const label = cur
    ? (state.industries.find((x) => x.industry === cur)
      ? `${cur}（${state.industries.find((x) => x.industry === cur).count}）`
      : cur)
    : "全部板块";
  btn.dataset.value = cur || "";
  btn.textContent = label;
  panel.innerHTML = [
    `<button type="button" data-value="">全部板块</button>`,
    ...state.industries.map((it) =>
      `<button type="button" data-value="${escapeAttr(it.industry)}" class="${it.industry === cur ? "active" : ""}">${it.industry}<span class="muted"> ${it.count}</span></button>`),
  ].join("");
  btn.onclick = (ev) => {
    ev.stopPropagation();
    panel.hidden = !panel.hidden;
  };
  panel.querySelectorAll("button").forEach((b) => {
    b.onclick = (ev) => {
      ev.stopPropagation();
      const v = b.dataset.value || "";
      if (prefix === "rec") state.recIndustry = v;
      else state.uniIndustry = v;
      btn.dataset.value = v;
      btn.textContent = v
        ? `${v}${state.industries.find((x) => x.industry === v) ? `（${state.industries.find((x) => x.industry === v).count}）` : ""}`
        : "全部板块";
      panel.hidden = true;
      onChange();
    };
  });
}

document.addEventListener("click", (ev) => {
  if (!ev.target.closest(".industry-picker")) {
    ["#rec-industry-panel", "#uni-industry-panel"].forEach((s) => {
      const el = $(s);
      if (el) el.hidden = true;
    });
  }
});

function escapeAttr(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

async function loadDash() {
  const box = $("#dash-stats");
  const doc = $("#dash-doctor");
  const icBox = $("#dash-ic");
  const btBox = $("#dash-backtest");
  try {
    const d = await api("/dashboard");
    const cells = [
      ["股票", d.instruments],
      ["日线", d.daily_bars_count],
      ["日线截止", fmtDate(d.daily_bars_max_date)],
      ["ETF", d.etf_count],
      ["场外基金", d.open_fund_count],
      ["净值", d.fund_nav_count],
      ["推荐条数", d.recommendation_count],
      ["推荐日", fmtDate(d.recommendation_max_date)],
    ];
    box.innerHTML = cells.map(([k, v]) => `<div class="stat"><div class="k">${k}</div><div class="v">${v ?? "—"}</div></div>`).join("");
    let report = null;
    try {
      const latest = await api("/doctor/latest");
      report = latest.report || latest;
      if (typeof report === "string") {
        try { report = JSON.parse(report); } catch { /* keep */ }
      }
    } catch { report = null; }
    const level = report?.level || "—";
    const warnings = report?.warnings || [];
    const gaps = report?.hist_gaps || {};
    const covPct = gaps.stock_coverage_pct ?? report?.hist_gaps?.stock_coverage_pct ?? report?.stock_cov_pct;
    const alignPct = gaps.stock_list_align_pct ?? report?.hist_gaps?.stock_list_align_pct;
    const gapCnt = gaps.stock_gap_count ?? report?.hist_gaps?.stock_gap_count ?? report?.stock_gap;
    const noBars = gaps.stock_no_bars ?? report?.hist_gaps?.stock_no_bars;
    const gapLine = covPct != null
      ? `日历覆盖 ${covPct}%${alignPct != null ? ` · 上市对齐 ${alignPct}%` : ""} · 缺口>5日 ${gapCnt ?? "—"} · 无K线 ${noBars ?? "—"}`
      : "";
    doc.innerHTML = `
      <h2>体检 <span class="badge ${level === "green" ? "ok" : "risk"}">${level}</span></h2>
      <p class="muted">覆盖 ${report?.daily_bars_symbols_on_max_date ?? "—"} / ${report?.instruments ?? "—"} 只股票有最新日线</p>
      ${gapLine ? `<p class="muted">${gapLine}</p>` : ""}
      ${warnings.length ? `<ul>${warnings.map((w) => `<li>${w}</li>`).join("")}</ul>` : `<p>未发现覆盖告警。</p>`}
    `;
  } catch (e) {
    box.innerHTML = `<div class="stat"><div class="k">错误</div><div class="v">${e.message}</div></div>`;
  }
  if (icBox) {
    try {
      const ic = await api("/factors/ic-summary?horizon=20&lookback=120");
      const rows = (ic.factors || []).slice(0, 8).map((f) => `
        <tr>
          <td>${f.name || f.factor_code}<div class="muted">${f.factor_code}</div></td>
          <td>${Number(f.mean_ic).toFixed(3)}</td>
          <td>${Number(f.icir).toFixed(2)}</td>
          <td>${pct(Number(f.hit_rate) * 100)}</td>
          <td>${f.n}</td>
        </tr>`).join("");
      const alerts = (ic.alerts || []).slice(0, 4);
      icBox.innerHTML = `
        <h2>因子 IC 摘要</h2>
        <p class="muted">horizon=${ic.horizon} · 研究用 Rank IC，非收益承诺</p>
        <div class="table-wrap"><table><thead><tr><th>因子</th><th>Mean IC</th><th>ICIR</th><th>胜率</th><th>N</th></tr></thead><tbody>${rows || "<tr><td colspan=5>暂无 IC，先跑因子截面/IC</td></tr>"}</tbody></table></div>
        ${alerts.length ? `<ul class="muted">${alerts.map((a) => `<li>${a}</li>`).join("")}</ul>` : ""}
      `;
    } catch (e) {
      icBox.innerHTML = `<h2>因子 IC 摘要</h2><p class="muted">${e.message}</p>`;
    }
  }
  if (btBox) {
    try {
      const bt = await api("/backtests/latest");
      const m = bt.metrics || {};
      const yr = m.yearly_returns || {};
      const yrLine = Object.keys(yr).length
        ? Object.entries(yr).map(([y, r]) => `${y}: ${pct(Number(r) * 100)}`).join(" · ")
        : "";
      const reg = m.regime_returns || {};
      const regLine = reg.bull || reg.bear
        ? `牛/${reg.bull?.years ?? 0}年均 ${pct(Number(reg.bull?.avg_return || 0) * 100)} · 熊/${reg.bear?.years ?? 0}年均 ${pct(Number(reg.bear?.avg_return || 0) * 100)}`
        : "";
      const execNote = (bt.params && bt.params.execution) || (m.execution) || "next_open";
      const nav = bt.nav || [];
      btBox.innerHTML = `
        <h2>纸面回测 Tear Sheet</h2>
        <p class="muted">${bt.model_version || ""} · ${fmtDate(bt.start_date)} → ${fmtDate(bt.end_date)} · ${bt.status || ""} · 成交=${execNote === "next_open" ? "下一开盘" : execNote} · run=${bt.run_id || "—"}</p>
        <div class="stat-grid compact">
          <div class="stat"><div class="k">累计</div><div class="v">${m.total_return != null ? pct(m.total_return * 100) : "—"}</div></div>
          <div class="stat"><div class="k">年化</div><div class="v">${m.ann_return != null ? pct(m.ann_return * 100) : "—"}</div></div>
          <div class="stat"><div class="k">最大回撤</div><div class="v">${m.max_drawdown != null ? pct(m.max_drawdown * 100) : "—"}</div></div>
          <div class="stat"><div class="k">夏普</div><div class="v">${m.sharpe != null ? Number(m.sharpe).toFixed(2) : "—"}</div></div>
          ${m.excess_return != null ? `<div class="stat"><div class="k">超额</div><div class="v">${pct(m.excess_return * 100)}</div></div>` : ""}
          ${m.excess_sharpe != null ? `<div class="stat"><div class="k">超额夏普</div><div class="v">${Number(m.excess_sharpe).toFixed(2)}</div></div>` : ""}
          ${m.calmar != null ? `<div class="stat"><div class="k">Calmar</div><div class="v">${Number(m.calmar).toFixed(2)}</div></div>` : ""}
          ${m.win_rate != null ? `<div class="stat"><div class="k">胜率</div><div class="v">${pct(Number(m.win_rate) * 100)}</div></div>` : ""}
        </div>
        ${nav.length ? `<div class="chart-box mini"><canvas id="bt-nav-chart" height="180"></canvas></div>` : ""}
        ${yrLine ? `<p class="muted">分年：${yrLine}</p>` : ""}
        ${regLine ? `<p class="muted">牛熊：${regLine}</p>` : ""}
        <p class="muted">${m.disclaimer || "研究用纸面回测，不构成投资建议。"}</p>
      `;
      if (nav.length) {
        const series = nav.map((x) => ({
          trade_date: x.trade_date,
          close: Number(x.nav),
          bench: x.benchmark_nav != null ? Number(x.benchmark_nav) : null,
        }));
        requestAnimationFrame(() => drawMiniSeries($("#bt-nav-chart"), series, { digits: 3, label: "nav" }));
      }
    } catch {
      btBox.innerHTML = `<h2>纸面回测 Tear Sheet</h2><p class="muted">尚未运行。可在「数据同步」触发纸面回测。</p>`;
    }
  }
  const rsBox = $("#dash-research");
  if (rsBox) {
    try {
      const rs = await api("/research/latest");
      const ml = rs.ml || {};
      const sb = rs.sandbox || {};
      const qe = rs.qlib_export || {};
      rsBox.innerHTML = `
        <h2>研究旁路</h2>
        <p class="muted">与 rules-v4 主轨隔离 · ${rs.disclaimer || ""}</p>
        <div class="stat-grid compact">
          <div class="stat"><div class="k">LGB valid IC</div><div class="v">${ml.rank_ic_valid != null ? Number(ml.rank_ic_valid).toFixed(3) : "—"}</div></div>
          <div class="stat"><div class="k">沙箱通过</div><div class="v">${sb.n_passed ?? "—"} / ${sb.n_candidates ?? "—"}</div></div>
          <div class="stat"><div class="k">Qlib 行数</div><div class="v">${qe.n_rows ?? "—"}</div></div>
          <div class="stat"><div class="k">Qlib 日期</div><div class="v">${qe.n_dates ?? "—"}</div></div>
        </div>
      `;
    } catch {
      rsBox.innerHTML = `<h2>研究旁路</h2><p class="muted">尚未导出/训练。可在同步页触发 Qlib导出 / LGB训练 / 因子沙箱。</p>`;
    }
  }
}

function confidenceOf(item) {
  const detail = parseJSON(item.score_detail, {});
  if (typeof detail.confidence === "number") return detail.confidence;
  const process = detail.process || [];
  if (!process.length) return null;
  const hit = process.filter((p) => p.present !== false).length;
  return hit / process.length;
}

function industryOf(item) {
  const detail = parseJSON(item.score_detail, {});
  return detail.raw?.industry || detail.industry || "";
}

function industryL1Of(item) {
  const detail = parseJSON(item.score_detail, {});
  const raw = detail.raw || {};
  if (raw.industry_l1) return raw.industry_l1;
  const l2 = industryOf(item);
  return state.industryMap[l2] || l2 || "";
}

function peerBadge(item) {
  const raw = parseJSON(item.score_detail, {}).raw || {};
  if (raw.peer_pct == null || Number.isNaN(Number(raw.peer_pct))) return "";
  const label = raw.peer_label || raw.peer_bucket || "同类";
  return `<span class="badge ok" title="同类池内业绩分位">同类 ${Math.round(Number(raw.peer_pct) * 100)}% · ${label}</span>`;
}

function industryRelBlock(raw, detail) {
  const pe = raw.pe_vs_ind;
  const pb = raw.pb_vs_ind;
  const roe = raw.roe_vs_ind;
  const disclose = (detail && detail.disclose) || {};
  const neut = disclose.score_neutral ?? raw.score_neutral;
  const expo = disclose.industry_exposure ?? raw.industry_exposure;
  const zNeut = disclose.z_val_neutral ?? detail?.z?.val;
  const zMkt = disclose.z_val_mkt ?? raw.z_val_mkt ?? detail?.z?.val_mkt;
  const hasRel = pe != null || pb != null || roe != null;
  const hasDual = neut != null || expo != null || zNeut != null || zMkt != null;
  if (!hasRel && !hasDual) return "";
  const fmtPct = (v) => (v == null ? "—" : `${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(0)}%`);
  const fmtPp = (v) => (v == null ? "—" : `${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(1)} pct`);
  const fmtZ = (v) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(3));
  return `
    <h2>行业中性 vs 择时暴露</h2>
    <p class="formula">排序用行业中性分；行业择时暴露 = 估值全市场 z − 行业中性 z，避免把行业 beta 伪装成 alpha。</p>
    <div class="industry-rel">
      ${neut != null ? `<div class="stat"><div class="k">行业中性综合分</div><div class="v">${fmtZ(neut)}</div></div>` : ""}
      ${expo != null ? `<div class="stat"><div class="k">行业择时暴露</div><div class="v">${fmtZ(expo)}</div></div>` : ""}
      ${zNeut != null ? `<div class="stat"><div class="k">估值中性 z</div><div class="v">${fmtZ(zNeut)}</div></div>` : ""}
      ${zMkt != null ? `<div class="stat"><div class="k">估值全市场 z</div><div class="v">${fmtZ(zMkt)}</div></div>` : ""}
      ${pe != null ? `<div class="stat"><div class="k">相对行业 PE</div><div class="v">${fmtPct(pe)}</div></div>` : ""}
      ${pb != null ? `<div class="stat"><div class="k">相对行业 PB</div><div class="v">${fmtPct(pb)}</div></div>` : ""}
      ${roe != null ? `<div class="stat"><div class="k">相对行业 ROE</div><div class="v">${fmtPp(roe)}</div></div>` : ""}
    </div>`;
}

function histMetaBlock(raw) {
  if (!raw.hist_start && !raw.list_date && raw.bar_count == null) return "";
  return `<p class="muted">历史起点 <strong>${fmtDate(raw.hist_start)}</strong> · 上市日 ${fmtDate(raw.list_date)} · 当期打分 K 线样本 ${raw.bar_count ?? "—"} 根（因子窗内，不等于全历史根数）。</p>`;
}

function riskText(item) {
  const risks = parseJSON(item.risk_notes, []);
  if (risks.length) return risks.join(" ");
  return deriveRisks(parseJSON(item.score_detail, {}).raw || {}).join(" ");
}

function renderProcess(item, opts = {}) {
  const embedMarket = !!opts.embedMarket;
  const detail = parseJSON(item.score_detail, {});
  const process = detail.process || [];
  const reasons = parseJSON(item.reasons, []);
  const risks = parseJSON(item.risk_notes, []);
  const conf = confidenceOf(item);
  const confText = conf == null ? "—" : `${Math.round(conf * 100)}%`;
  const cov = detail.coverage_of_factors;
  const icSuff = detail.ic_sample_sufficiency;
  const confExplain =
    cov != null && icSuff != null
      ? `（覆盖 ${Math.round(cov * 100)}% × IC样本 ${Math.round(icSuff * 100)}%）`
      : "";
  const sum = process.reduce((acc, p) => acc + Number(p.contrib || 0), 0);
  const covered = process.filter((p) => p.present !== false).length;
  const rows = process.map((p) => {
    const c = Number(p.contrib || 0);
    const z = Number(p.z);
    const formula = FORMULA[p.key] || FORMULA[p.dim] || "贡献 = 权重 × z";
    return `<tr>
      <td>${p.dim}<div class="formula">${formula}</div></td>
      <td>${pct((p.weight || 0) * 100)}</td>
      <td>${Number.isFinite(z) ? z.toFixed(3) : "—"}</td>
      <td class="${c >= 0 ? "pos" : "neg"}">${c >= 0 ? "+" : ""}${c.toFixed(3)}</td>
      <td>${p.present === false ? "缺原始输入，权重已转移" : (p.inputs || "—")}</td>
    </tr>`;
  }).join("");
  const derivedRisks = risks.length ? risks : deriveRisks(detail.raw || {});
  const raw = detail.raw || {};
  const ind = industryL1Of(item) || industryOf(item);
  const asset = opts.assetClass || state.assetClass;
  const marketTitle = asset === "fund" ? "历史净值" : asset === "etf" ? "历史行情" : "历史股价";
  const marketBlock = embedMarket
    ? `<div class="rec-market" id="rec-market">
      <h2>${marketTitle}</h2>
      <p id="rec-chart-meta" class="muted">加载行情与基本面…</p>
      <div class="chart-box mini"><canvas id="rec-chart" height="220"></canvas></div>
      <div id="rec-fundamentals" class="kv"></div>
      <div id="rec-fin-table" class="table-wrap"></div>
    </div>`
    : "";
  return `
    <h2>${item.name} <span class="muted">${item.symbol}</span></h2>
    <p>${ind ? `<span class="badge">${ind}</span>` : ""}
      综合分 <strong>${Number(item.score).toFixed(3)}</strong>
      = Σ贡献 ${sum.toFixed(3)}
      · 置信度 <span class="conf">${confText}</span>${confExplain}（${covered}/${process.length || "—"} 维有原始输入）
      · ${item.model_version || detail.model || ""}</p>
    ${histMetaBlock(raw)}
    ${industryRelBlock(raw, detail)}
    ${marketBlock}
    <p class="formula">rules-v4：估值行业+市值中性；质量/成长申万一级；动量/流动/风险全市场 z；权重滚动 ICIR（缺省先验）。综合分 = Σ(w×z)，不是涨跌预测。${detail.confidence_formula ? ` 置信度 = ${detail.confidence_formula}。` : ""}</p>
    ${process.length ? `<table class="process"><thead><tr><th>维度与公式</th><th>权重</th><th>z</th><th>贡献</th><th>原始输入</th></tr></thead><tbody>${rows}</tbody></table>` : `<p class="muted">旧快照没有过程明细，请点「重算推荐」。</p>`}
    ${extremeYoY(detail) ? `<p class="muted">净利或营收同比超过 300%：打分用横截面排名，原始百分比只作披露。</p>` : ""}
    <h2>结论</h2>
    <p>${reasons.map((x) => `<span class="badge ok">${x}</span>`).join("") || "—"}</p>
    <h2>风险</h2>
    <p>${derivedRisks.map((x) => `<span class="badge risk">${x}</span>`).join("") || "—"}</p>
    <p class="formula">波动分档：20日收益标准差 × √252。&lt;22% 偏低，&lt;38% 中等，否则偏高。回撤分档：近60日收盘最大回撤。高于 −8% 为浅，高于 −18% 为中等，否则为深。${raw.vol_20 != null ? ` 本次波动 ${Number(raw.vol_20).toFixed(1)}%。` : ""}${raw.mdd_60 != null ? ` 本次回撤 ${Number(raw.mdd_60).toFixed(1)}%。` : ""}${raw.pe_vs_ind != null ? ` 相对行业 PE ${Number(raw.pe_vs_ind).toFixed(0)}%。` : ""}${raw.pb_vs_ind != null ? ` PB ${Number(raw.pb_vs_ind).toFixed(0)}%。` : ""}${raw.roe_vs_ind != null ? ` ROE ${Number(raw.roe_vs_ind).toFixed(1)} pct。` : ""}</p>
    ${embedMarket ? `<button type="button" class="btn primary" id="open-chart">打开完整 K 线页</button>` : ""}
  `;
}

function extremeYoY(detail) {
  const raw = detail.raw || {};
  return [raw.n_income_yoy, raw.revenue_yoy].some((v) => v != null && Math.abs(Number(v)) > 300);
}

function deriveRisks(raw) {
  const notes = [];
  if (raw.vol_20 != null) {
    const v = Number(raw.vol_20);
    const band = v < 22 ? "偏低" : v < 38 ? "中等" : "偏高";
    notes.push(`波动${band}：20日年化 ${v.toFixed(1)}%`);
  }
  if (raw.mdd_60 != null) {
    const m = Number(raw.mdd_60);
    const band = m > -8 ? "浅" : m > -18 ? "中等" : "深";
    notes.push(`回撤${band}：近60日 ${m.toFixed(1)}%`);
  }
  if (raw.pe_ttm != null && Number(raw.pe_ttm) < 0) notes.push("PE 为负");
  if (raw.pe_ttm != null && Number(raw.pe_ttm) > 60) notes.push(`PE ${Number(raw.pe_ttm).toFixed(1)} 偏贵`);
  return notes;
}

function filteredRecs() {
  const q = ($("#rec-q")?.value || "").trim().toLowerCase();
  const ind = state.recIndustry || "";
  const risk = $("#rec-risk")?.value || "";
  const scoreMin = Number($("#rec-score")?.value || 0);
  return state.recs.filter((r) => {
    if (q && !`${r.symbol} ${r.name}`.toLowerCase().includes(q)) return false;
    if (ind) {
      const ri = industryL1Of(r);
      if (!ri || ri !== ind) return false;
    }
    if (risk) {
      const text = riskText(r);
      if (!text.includes(risk)) return false;
    }
    if (scoreMin && !(Number(r.score) >= scoreMin)) return false;
    return true;
  });
}

function renderRecList() {
  const items = filteredRecs();
  const el = $("#rec-list");
  if (!items.length) {
    el.innerHTML = `<p class="muted">没有匹配的推荐。可清空下拉筛选，或切换资产类别。</p>`;
    return;
  }
  const max = Math.max(...items.map((r) => Math.abs(Number(r.score) || 0)), 0.01);
  el.innerHTML = `<table><thead><tr>
    <th>#</th><th>标的</th><th>板块</th><th>得分</th><th>置信度</th><th>理由</th><th>风险</th>
  </tr></thead><tbody>
  ${items.map((r) => {
    const reasons = parseJSON(r.reasons, []);
    const risks = parseJSON(r.risk_notes, []);
    const shown = risks.length ? risks : deriveRisks(parseJSON(r.score_detail, {}).raw || {});
    const conf = confidenceOf(r);
    const w = Math.min(100, Math.abs(Number(r.score)) / max * 100);
    const ind = industryOf(r) || "—";
    const peer = state.assetClass === "fund" || state.assetClass === "etf" ? peerBadge(r) : "";
    return `<tr class="clickable ${state.selected?.symbol === r.symbol ? "selected" : ""}" data-symbol="${r.symbol}">
      <td>${r.rank_no}</td>
      <td><strong>${r.name}</strong><div class="muted">${r.symbol}</div>${peer}</td>
      <td>${industryL1Of(r) || ind}</td>
      <td><div class="bar"><span style="width:${w}%"></span></div>${Number(r.score).toFixed(3)}</td>
      <td>${conf == null ? "—" : Math.round(conf * 100) + "%"}</td>
      <td>${reasons.slice(0, 3).map((x) => `<span class="badge">${x}</span>`).join("")}</td>
      <td>${shown.slice(0, 2).map((x) => `<span class="badge risk">${x}</span>`).join("") || "—"}</td>
    </tr>`;
  }).join("")}
  </tbody></table>`;
  $$("#rec-list tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => selectRec(tr.dataset.symbol));
  });
}

function selectRec(symbol) {
  state.selected = state.recs.find((r) => r.symbol === symbol) || null;
  renderRecList();
  const box = $("#rec-detail");
  if (!state.selected) return;
  const token = `${state.selected.symbol}:${state.assetClass}:${Date.now()}`;
  state.recMarketToken = token;
  box.innerHTML = renderProcess(state.selected, { embedMarket: true, assetClass: state.assetClass });
  $("#open-chart")?.addEventListener("click", () => openDetail(state.selected.symbol, state.assetClass));
  loadRecMarket(state.selected.symbol, state.assetClass, token);
}

function drawMiniSeries(canvas, series, opts = {}) {
  if (!canvas || !series?.length) return;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 360;
  const h = canvas.clientHeight || 220;
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const pad = { l: 44, r: 12, t: 14, b: 28 };
  const closes = series.map((b) => Number(b.close)).filter((x) => Number.isFinite(x));
  if (closes.length < 2) {
    ctx.fillStyle = "#5d6b7c";
    ctx.font = "12px Sora, sans-serif";
    ctx.fillText("暂无足够历史点", pad.l, h / 2);
    return;
  }
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const span = Math.max(max - min, 1e-9);
  const x0 = pad.l;
  const y0 = pad.t;
  const pw = w - pad.l - pad.r;
  const ph = h - pad.t - pad.b;
  const xAt = (i) => x0 + (i / (closes.length - 1)) * pw;
  const yAt = (v) => y0 + (1 - (v - min) / span) * ph;
  // grid
  ctx.strokeStyle = "#e3ebf3";
  ctx.lineWidth = 1;
  for (let i = 0; i < 4; i++) {
    const y = y0 + (ph * i) / 3;
    ctx.beginPath();
    ctx.moveTo(x0, y);
    ctx.lineTo(x0 + pw, y);
    ctx.stroke();
  }
  // area + line
  const up = closes.at(-1) >= closes[0];
  const stroke = up ? "#1f7a4d" : "#c23b32";
  const fill = up ? "rgba(31,122,77,0.12)" : "rgba(194,59,50,0.12)";
  ctx.beginPath();
  closes.forEach((v, i) => {
    const x = xAt(i);
    const y = yAt(v);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = stroke;
  ctx.lineWidth = 1.8;
  ctx.stroke();
  ctx.lineTo(xAt(closes.length - 1), y0 + ph);
  ctx.lineTo(xAt(0), y0 + ph);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  // labels
  ctx.fillStyle = "#5d6b7c";
  ctx.font = "11px Sora, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText(num(max, opts.digits ?? 2), x0 - 6, y0 + 4);
  ctx.fillText(num(min, opts.digits ?? 2), x0 - 6, y0 + ph);
  ctx.textAlign = "left";
  ctx.fillText(series[0].date || "", x0, h - 8);
  ctx.textAlign = "right";
  ctx.fillText(series.at(-1).date || "", x0 + pw, h - 8);
  const chg = ((closes.at(-1) / closes[0]) - 1) * 100;
  ctx.textAlign = "left";
  ctx.fillStyle = stroke;
  ctx.font = "600 12px Sora, sans-serif";
  ctx.fillText(`${opts.label || "区间"} ${chg >= 0 ? "+" : ""}${chg.toFixed(1)}%`, x0 + 4, y0 + 14);
}

function renderRecFundamentalsHTML(cells, extra = "") {
  return cells.map(([k, v]) => `<div><span class="k">${k}</span>${v ?? "—"}</div>`).join("") + extra;
}

async function loadRecMarket(symbol, kind, token) {
  const meta = $("#rec-chart-meta");
  const fundEl = $("#rec-fundamentals");
  const finEl = $("#rec-fin-table");
  const canvas = $("#rec-chart");
  if (!meta || !canvas) return;
  try {
    let series = [];
    let digits = 2;
    let label = "区间涨跌";
    if (kind === "stock") {
      const p = await api(`/instruments/${encodeURIComponent(symbol)}/profile`);
      if (state.recMarketToken !== token) return;
      const bars = (p.bars || []).slice().reverse();
      series = bars.map((b) => ({
        date: fmtDate(b.trade_date),
        close: +b.close,
      })).filter((b) => Number.isFinite(b.close));
      const first = series[0]?.date || "—";
      const last = series.at(-1)?.date || "—";
      meta.textContent = `收盘价 · ${series.length} 根 · ${first} → ${last}`;
      const fin = p.financial || {};
      const val = p.valuation || {};
      const inst = p.instrument || {};
      const gm = fin.gross_margin;
      const grossProfit = fin.revenue != null && gm != null ? Number(fin.revenue) * Number(gm) / 100 : null;
      fundEl.innerHTML = renderRecFundamentalsHTML([
        ["上市日", fmtDate(inst.list_date)],
        ["申万一级", inst.industry_l1 || "—"],
        ["报告期", fmtDate(fin.end_date)],
        ["营收", money(fin.revenue)],
        ["净利润", money(fin.n_income)],
        ["毛利润", grossProfit != null ? money(grossProfit) : "—"],
        ["毛利率", gm != null ? pct(gm) : "—"],
        ["ROE", fin.roe != null ? pct(fin.roe) : "—"],
        ["营收同比", fin.revenue_yoy != null ? pct(fin.revenue_yoy) : "—"],
        ["净利同比", fin.n_income_yoy != null ? pct(fin.n_income_yoy) : "—"],
        ["资产负债率", fin.debt_to_asset != null ? pct(fin.debt_to_asset) : "—"],
        ["PE TTM", num(val.pe_ttm, 2)],
        ["PB", num(val.pb, 2)],
        ["总市值", val.total_mv != null ? money(val.total_mv) : "—"],
        ["最新价", num(series.at(-1)?.close, 2)],
      ], inst.main_business ? `<div class="biz"><span class="k">主营业务</span>${inst.main_business}</div>` : "");
      const rows = (p.financials || []).slice(0, 6);
      finEl.innerHTML = rows.length
        ? `<table><thead><tr><th>报告期</th><th>营收</th><th>净利润</th><th>毛利率</th><th>ROE</th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td>${fmtDate(r.end_date)}</td><td>${money(r.revenue)}</td><td>${money(r.n_income)}</td><td>${r.gross_margin != null ? pct(r.gross_margin) : "—"}</td><td>${r.roe != null ? pct(r.roe) : "—"}</td></tr>`).join("")}
        </tbody></table>`
        : "";
      label = "股价区间";
      digits = 2;
    } else if (kind === "etf") {
      const [data, profile] = await Promise.all([
        api(`/funds/${encodeURIComponent(symbol)}/bars?limit=1500`),
        api(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
      ]);
      if (state.recMarketToken !== token) return;
      const bars = (data.items || []).slice().reverse();
      series = bars.map((b) => ({
        date: fmtDate(b.trade_date),
        close: +b.close,
      })).filter((b) => Number.isFinite(b.close));
      meta.textContent = `ETF 收盘 · ${series.length} 根 · ${(series[0]?.date || "—")} → ${(series.at(-1)?.date || "—")}`;
      const raw = parseJSON(state.selected?.score_detail, {}).raw || {};
      fundEl.innerHTML = renderRecFundamentalsHTML([
        ["类型", profile?.fund_type || "场内基金"],
        ["管理人", profile?.management || "—"],
        ["最新价", num(series.at(-1)?.close, 3)],
        ["管理费", profile?.m_fee != null ? `${Number(profile.m_fee).toFixed(2)}%` : "—"],
        ["近20日", raw.ret_20 != null ? pct(raw.ret_20) : "—"],
        ["近60日", raw.ret_60 != null ? pct(raw.ret_60) : "—"],
        ["近1年", raw.ret_250 != null ? pct(raw.ret_250) : "—"],
        ["同类池", raw.peer_label || raw.peer_bucket || "—"],
        ["同类分位", raw.peer_pct != null ? `${Math.round(Number(raw.peer_pct) * 100)}%` : "—"],
        ["跟踪误差代理", raw.track_err_proxy != null ? num(raw.track_err_proxy, 3) : "—"],
        ["折溢价代理", raw.premium_proxy != null ? num(raw.premium_proxy, 3) : "—"],
      ]);
      finEl.innerHTML = "";
      label = "ETF区间";
      digits = 3;
    } else {
      const [data, profile] = await Promise.all([
        api(`/funds/${encodeURIComponent(symbol)}/nav?limit=1500`),
        api(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
      ]);
      if (state.recMarketToken !== token) return;
      const items = (data.items || []).slice().reverse();
      series = items.map((b) => ({
        date: fmtDate(b.nav_date),
        close: +b.unit_nav,
        daily: b.daily_return,
      })).filter((b) => Number.isFinite(b.close));
      meta.textContent = `单位净值 · ${series.length} 点 · ${(series[0]?.date || "—")} → ${(series.at(-1)?.date || "—")}`;
      const raw = parseJSON(state.selected?.score_detail, {}).raw || {};
      fundEl.innerHTML = renderRecFundamentalsHTML([
        ["成立日", fmtDate(profile?.found_date)],
        ["类型", profile?.fund_type || "—"],
        ["管理人", profile?.management || "—"],
        ["基金经理", profile?.fund_manager || "—"],
        ["最新净值", num(series.at(-1)?.close, 4)],
        ["最新日增", series.at(-1)?.daily != null ? pct(series.at(-1).daily) : "—"],
        ["净资产规模", profile?.asset_scale || "—"],
        ["管理费", profile?.m_fee != null ? `${Number(profile.m_fee).toFixed(2)}%` : (raw.m_fee != null ? `${Number(raw.m_fee).toFixed(2)}%` : "—")],
        ["近20日", raw.ret_20 != null ? pct(raw.ret_20) : "—"],
        ["近60日", raw.ret_60 != null ? pct(raw.ret_60) : "—"],
        ["近1年", raw.ret_250 != null ? pct(raw.ret_250) : "—"],
        ["同类池", raw.peer_label || raw.peer_bucket || "—"],
        ["同类分位", raw.peer_pct != null ? `${Math.round(Number(raw.peer_pct) * 100)}%` : "—"],
      ], profile?.benchmark ? `<div class="biz"><span class="k">业绩比较基准</span>${profile.benchmark}</div>` : "");
      finEl.innerHTML = series.length
        ? `<table><thead><tr><th>日期</th><th>单位净值</th><th>日增</th></tr></thead><tbody>
          ${series.slice(-10).reverse().map((r) => `<tr><td>${r.date}</td><td>${num(r.close, 4)}</td><td>${r.daily != null ? pct(r.daily) : "—"}</td></tr>`).join("")}
        </tbody></table>`
        : "";
      label = "净值区间";
      digits = 4;
    }
    if (state.recMarketToken !== token) return;
    // keep chart readable: last ~2y trading days
    const view = series.length > 520 ? series.slice(-520) : series;
    drawMiniSeries(canvas, view, { digits, label });
  } catch (e) {
    if (state.recMarketToken !== token) return;
    meta.textContent = `行情加载失败：${e.message}`;
    if (fundEl) fundEl.innerHTML = "";
    if (finEl) finEl.innerHTML = "";
  }
}

async function loadRec() {
  $("#rec-list").innerHTML = "加载中…";
  await ensureIndustries();
  try {
    const data = await api(`/recommendations/latest?asset_class=${state.assetClass}&limit=40`);
    state.recs = data.items || [];
    fillIndustryPickers();
    $("#rec-lead").textContent = state.recs[0]
      ? `${state.recs[0].model_version || "rules"} · 基准日 ${fmtDate(state.recs[0].as_of_date)} · 下拉筛选板块/风险/得分`
      : "暂无推荐";
    const visible = filteredRecs();
    if (!visible.find((r) => r.symbol === state.selected?.symbol)) {
      state.selected = visible[0] || state.recs[0] || null;
    }
    renderRecList();
    if (state.selected) selectRec(state.selected.symbol);
  } catch (e) {
    $("#rec-list").innerHTML = `<p>${e.message}</p>`;
  }
}

let _recRerunTimer = null;
let _recRerunBusy = false;

function setRecRerunStatus(text, { show = true } = {}) {
  const el = $("#rec-rerun-status");
  if (!el) return;
  if (!show || !text) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = text;
}

async function pollAnalyzeJob(jobId) {
  const btn = $("#rec-rerun");
  const started = Date.now();
  const maxMs = 20 * 60 * 1000;
  while (Date.now() - started < maxMs) {
    await new Promise((r) => {
      _recRerunTimer = setTimeout(r, 2500);
    });
    _recRerunTimer = null;
    let job;
    try {
      job = await api(`/sync/jobs/${jobId}`);
    } catch (e) {
      setRecRerunStatus(`查询任务失败：${e.message}`);
      continue;
    }
    const st = job.status || "";
    const msg = (job.message || "").slice(0, 100);
    setRecRerunStatus(`重算中 ${job.progress ?? 0}% · ${st}${msg ? ` · ${msg}` : ""}`);
    if (st === "success") {
      setRecRerunStatus(`重算完成 · ${msg || "已写入推荐快照"}，正在刷新列表…`);
      await loadRec();
      setRecRerunStatus(`已更新 · 基准日见上方说明（${new Date().toLocaleTimeString()}）`);
      return;
    }
    if (st === "failed" || st === "cancelled") {
      setRecRerunStatus(`重算${st}：${job.error_detail || msg || "无详情"}`);
      return;
    }
  }
  setRecRerunStatus("重算超时，可到「数据同步」查看任务进度后手动刷新本页。");
  if (btn) btn.disabled = false;
}

async function rerunRecommendations() {
  const btn = $("#rec-rerun");
  if (_recRerunBusy) return;
  _recRerunBusy = true;
  if (btn) btn.disabled = true;
  setRecRerunStatus("正在提交 analyze_daily…");
  try {
    const job = await api("/sync/jobs", {
      method: "POST",
      body: JSON.stringify({
        job_type: "analyze_daily",
        payload: {
          limit: 0,
          asset_classes: ["stock", "etf", "fund"],
        },
        created_by: "web-rec-rerun",
      }),
    });
    const jobId = job.job_id;
    setRecRerunStatus(`已入队 ${String(jobId).slice(0, 8)}…，等待 analyzer 打分写快照`);
    await pollAnalyzeJob(jobId);
  } catch (e) {
    setRecRerunStatus(`提交失败：${e.message || e}`);
  } finally {
    _recRerunBusy = false;
    if (btn) btn.disabled = false;
  }
}

const recRerunBtn = $("#rec-rerun");
if (recRerunBtn) {
  recRerunBtn.addEventListener("click", () => {
    rerunRecommendations();
  });
}

$$("#rec-tabs .tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    $$("#rec-tabs .tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    state.assetClass = tab.dataset.class;
    state.selected = null;
    loadRec();
  });
});
["#rec-q", "#rec-risk", "#rec-score"].forEach((sel) => {
  const el = $(sel);
  if (!el) return;
  el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
    const visible = filteredRecs();
    if (!visible.find((r) => r.symbol === state.selected?.symbol)) {
      state.selected = visible[0] || null;
      if (state.selected) selectRec(state.selected.symbol);
      else {
        $("#rec-detail").innerHTML = `<p class="muted">没有匹配项。</p>`;
        renderRecList();
      }
    } else renderRecList();
  });
});

async function loadUniverse() {
  await ensureIndustries();
  const el = $("#uni-list");
  el.innerHTML = "加载中…";
  const q = ($("#uni-q")?.value || "").trim();
  const ind = state.uniIndustry || "";
  try {
    const params = new URLSearchParams({ page_size: "80", page: "1" });
    if (q) params.set("q", q);
    if (ind) params.set("industry", ind);
    const data = await api(`/instruments?${params}`);
    const items = data.items || [];
    if (!items.length) {
      el.innerHTML = `<p class="muted">没有匹配标的。可换板块或清空名称。</p>`;
      return;
    }
    el.innerHTML = `<table><thead><tr><th>名称</th><th>代码</th><th>申万一级</th><th>二级</th><th>交易所</th><th>上市</th><th></th></tr></thead><tbody>
      ${items.map((it) => `<tr class="clickable" data-symbol="${it.symbol}" data-name="${escapeAttr(it.name)}">
        <td><strong>${it.name}</strong></td>
        <td>${it.symbol}</td>
        <td>${it.industry_l1 || "—"}</td>
        <td>${it.industry || "—"}</td>
        <td>${it.exchange || "—"}</td>
        <td>${fmtDate(it.list_date)}</td>
        <td><button type="button" class="btn" data-open="${it.symbol}">行情</button></td>
      </tr>`).join("")}
    </tbody></table>`;
    $$("#uni-list tr.clickable").forEach((tr) => {
      tr.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-open]") || ev.target.tagName === "BUTTON") return;
        openDetail(tr.dataset.symbol, "stock");
      });
    });
    $$("#uni-list [data-open]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openDetail(btn.dataset.open, "stock");
      });
    });
  } catch (e) {
    el.innerHTML = `<p>${e.message}</p>`;
  }
}

$("#uni-search")?.addEventListener("click", loadUniverse);
$("#uni-q")?.addEventListener("keydown", (ev) => { if (ev.key === "Enter") loadUniverse(); });

function openDetail(symbol, kind) {
  show("detail");
  state.kind = kind === "etf" ? "etf" : kind === "fund" ? "fund" : "stock";
  $$("#kind-seg .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.kind === state.kind));
  const rec = state.recs.find((r) => r.symbol === symbol);
  $("#picker-q").value = rec ? `${rec.name}  ${symbol}` : symbol;
  $("#picker-list").hidden = true;
  loadDetail(symbol, state.kind);
}

let pickerTimer = 0;
$("#picker-q").addEventListener("input", () => {
  clearTimeout(pickerTimer);
  pickerTimer = setTimeout(searchPicker, 180);
});
$("#picker-q").addEventListener("focus", searchPicker);
document.addEventListener("click", (ev) => {
  if (!ev.target.closest(".search-wrap")) $("#picker-list").hidden = true;
});
$$("#kind-seg .seg-btn").forEach((b) => {
  b.addEventListener("click", () => {
    $$("#kind-seg .seg-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.kind = b.dataset.kind;
    $("#picker-q").value = "";
    loadHotPicks();
    searchPicker();
  });
});

function bindPickButtons(root) {
  root.querySelectorAll("[data-symbol]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const symbol = btn.dataset.symbol;
      const name = btn.dataset.name || btn.textContent.trim();
      $("#picker-q").value = `${name}  ${symbol}`;
      $("#picker-list").hidden = true;
      loadDetail(symbol, state.kind);
      $$("#hot-picks .chip").forEach((c) => c.classList.toggle("active", c.dataset.symbol === symbol));
    });
  });
}

async function loadHotPicks() {
  const box = $("#hot-picks");
  if (!box) return;
  box.innerHTML = `<span class="muted">加载名单…</span>`;
  try {
    let items = [];
    if (state.kind === "stock") {
      // full-market sample, not only recommendations
      const [uni, rec] = await Promise.all([
        api("/instruments?page_size=16"),
        api(`/recommendations/latest?asset_class=stock&limit=8`).catch(() => ({ items: [] })),
      ]);
      const seen = new Set();
      for (const it of [...(rec.items || []), ...(uni.items || [])]) {
        if (seen.has(it.symbol)) continue;
        seen.add(it.symbol);
        items.push({ symbol: it.symbol, name: it.name });
        if (items.length >= 16) break;
      }
    } else {
      const market = state.kind === "etf" ? "E" : "O";
      const [funds, rec] = await Promise.all([
        api(`/funds?market=${market}&page_size=16`),
        api(`/recommendations/latest?asset_class=${encodeURIComponent(state.kind)}&limit=8`).catch(() => ({ items: [] })),
      ]);
      const seen = new Set();
      for (const it of [...(rec.items || []), ...(funds.items || [])]) {
        if (seen.has(it.symbol)) continue;
        seen.add(it.symbol);
        items.push({ symbol: it.symbol, name: it.name });
        if (items.length >= 16) break;
      }
    }
    if (!items.length) {
      box.innerHTML = `<span class="muted">暂无名单，可在上方输入名称筛选全市场。</span>`;
      return;
    }
    box.innerHTML = items.map((it) =>
      `<button type="button" class="chip" data-symbol="${it.symbol}" data-name="${escapeAttr(it.name)}">${it.name}<span class="muted">${it.symbol}</span></button>`
    ).join("");
    bindPickButtons(box);
  } catch (e) {
    box.innerHTML = `<span class="muted">${e.message}</span>`;
  }
}

async function searchPicker() {
  const q = $("#picker-q").value.trim();
  const box = $("#picker-list");
  try {
    let items = [];
    if (q.length < 1) {
      if (state.kind === "stock") {
        const data = await api("/instruments?page_size=12");
        items = data.items || [];
      } else {
        const market = state.kind === "etf" ? "E" : "O";
        const data = await api(`/funds?market=${market}&page_size=12`);
        items = data.items || [];
      }
    } else {
      const data = state.kind === "stock"
        ? await api(`/instruments?q=${encodeURIComponent(q)}&page_size=12`)
        : await api(`/funds?q=${encodeURIComponent(q)}&market=${state.kind === "etf" ? "E" : "O"}&page_size=12`);
      items = data.items || [];
    }
    if (!items.length) {
      box.innerHTML = `<button type="button" disabled>没有匹配的名称</button>`;
      box.hidden = false;
      return;
    }
    const label = q.length < 1
      ? `<div class="muted" style="padding:0.4rem 0.7rem">全市场名单，点名称打开</div>`
      : "";
    box.innerHTML = label + items.map((it) =>
      `<button type="button" data-symbol="${it.symbol}" data-name="${escapeAttr(it.name)}">${it.name} <span class="muted">${it.symbol}</span></button>`
    ).join("");
    box.hidden = false;
    bindPickButtons(box);
  } catch (e) {
    box.innerHTML = `<button type="button" disabled>${e.message}</button>`;
    box.hidden = false;
  }
}

$$("#range-seg .seg-btn").forEach((b) => {
  b.addEventListener("click", () => setChartPreset(b.dataset.range));
});

$("#chart-range-apply")?.addEventListener("click", () => {
  const from = $("#chart-from")?.value || "";
  const to = $("#chart-to")?.value || "";
  if (!from && !to) {
    setChartPreset("ALL");
    return;
  }
  state.chartPreset = "custom";
  state.chartFrom = from;
  state.chartTo = to;
  $$("#range-seg .seg-btn").forEach((x) => x.classList.remove("active"));
  syncChartRangeUI();
  if (state.series.length) paintChart();
});

["#chart-from", "#chart-to"].forEach((sel) => {
  const el = $(sel);
  if (!el) return;
  el.addEventListener("change", () => {
    state.chartPreset = "custom";
    state.chartFrom = $("#chart-from")?.value || "";
    state.chartTo = $("#chart-to")?.value || "";
    $$("#range-seg .seg-btn").forEach((x) => x.classList.remove("active"));
    if (state.series.length) paintChart();
  });
});

$$("#period-seg .seg-btn").forEach((b) => {
  b.addEventListener("click", () => {
    $$("#period-seg .seg-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.period = b.dataset.period;
    paintChart();
  });
});

async function findRec(symbol, kind) {
  if (state.assetClass === kind) {
    const local = state.recs.find((r) => r.symbol === symbol);
    if (local) return local;
  }
  try {
    const data = await api(`/recommendations/latest?asset_class=${encodeURIComponent(kind)}&limit=40`);
    return (data.items || []).find((r) => r.symbol === symbol) || null;
  } catch {
    return null;
  }
}

function periodLabel() {
  return state.period === "W" ? "周K" : state.period === "M" ? "月K" : "日K";
}

function addMonths(iso, months) {
  const d = new Date(`${iso}T00:00:00`);
  d.setMonth(d.getMonth() + months);
  return d.toISOString().slice(0, 10);
}

function seriesDateBounds(series) {
  if (!series.length) return { min: "", max: "" };
  return { min: series[0].date, max: series[series.length - 1].date };
}

function chartRangeBounds(series = state.series) {
  const { min, max } = seriesDateBounds(series);
  if (!min || !max) return { from: "", to: "" };
  const preset = state.chartPreset || "1Y";
  if (preset === "custom") {
    let from = state.chartFrom || min;
    let to = state.chartTo || max;
    if (from > to) [from, to] = [to, from];
    return { from: from < min ? min : from, to: to > max ? max : to };
  }
  if (preset === "ALL") return { from: min, to: max };
  let from = min;
  if (preset === "YTD") {
    from = `${max.slice(0, 4)}-01-01`;
  } else {
    const months = { "1M": 1, "3M": 3, "6M": 6, "1Y": 12, "3Y": 36 }[preset] || 12;
    from = addMonths(max, -months);
  }
  if (from < min) from = min;
  return { from, to: max };
}

function filterSeriesByRange(series) {
  const { from, to } = chartRangeBounds(series);
  if (!from || !to) return series.slice();
  return series.filter((b) => b.date >= from && b.date <= to);
}

function syncChartRangeUI() {
  const { min, max } = seriesDateBounds(state.series);
  const fromEl = $("#chart-from");
  const toEl = $("#chart-to");
  if (fromEl) {
    fromEl.min = min || "";
    fromEl.max = max || "";
  }
  if (toEl) {
    toEl.min = min || "";
    toEl.max = max || "";
  }
  const { from, to } = chartRangeBounds();
  if (fromEl && document.activeElement !== fromEl) fromEl.value = from || "";
  if (toEl && document.activeElement !== toEl) toEl.value = to || "";
  $$("#range-seg .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.range === state.chartPreset);
  });
}

function setChartPreset(preset) {
  state.chartPreset = preset;
  if (preset !== "custom") {
    const bounds = chartRangeBounds();
    state.chartFrom = bounds.from;
    state.chartTo = bounds.to;
  }
  syncChartRangeUI();
  if (state.series.length) paintChart();
}

function ema(values, n) {
  const k = 2 / (n + 1);
  const out = [];
  let prev = 0;
  values.forEach((v, i) => {
    prev = i === 0 ? v : v * k + prev * (1 - k);
    out.push(prev);
  });
  return out;
}

function indicators(series) {
  if (!series.length) return null;
  const closes = series.map((b) => b.close);
  const e12 = ema(closes, 12);
  const e26 = ema(closes, 26);
  const dif = closes.map((_, i) => e12[i] - e26[i]);
  const dea = ema(dif, 9);
  const hist = dif.map((d, i) => (d - dea[i]) * 2);
  let k = 50;
  let d = 50;
  const K = [];
  const D = [];
  const J = [];
  series.forEach((b, i) => {
    const win = series.slice(Math.max(0, i - 8), i + 1);
    const hh = Math.max(...win.map((x) => x.high));
    const ll = Math.min(...win.map((x) => x.low));
    const rsv = hh === ll ? 50 : ((b.close - ll) / (hh - ll)) * 100;
    k = (k * 2) / 3 + rsv / 3;
    d = (d * 2) / 3 + k / 3;
    K.push(k);
    D.push(d);
    J.push(3 * k - 2 * d);
  });
  return { dif, dea, hist, k: K, d: D, j: J };
}

function renderTech(ind) {
  const el = $("#tech");
  if (!el) return;
  if (!ind || !ind.dif.length) {
    el.innerHTML = "";
    return;
  }
  const i = ind.dif.length - 1;
  const cells = [
    ["DIF", ind.dif[i].toFixed(3)],
    ["DEA", ind.dea[i].toFixed(3)],
    ["MACD柱", ind.hist[i].toFixed(3)],
    ["MACD", ind.dif[i] >= ind.dea[i] ? "DIF 在 DEA 上" : "DIF 在 DEA 下"],
    ["K", ind.k[i].toFixed(1)],
    ["D", ind.d[i].toFixed(1)],
    ["J", ind.j[i].toFixed(1)],
    ["KDJ", ind.k[i] >= ind.d[i] ? "K 在 D 上" : "K 在 D 下"],
  ];
  el.innerHTML = cells.map(([k, v]) => `<div><span class="k">${k}</span>${v}</div>`).join("");
}

function paintChart() {
  syncChartRangeUI();
  const sliced = filterSeriesByRange(state.series);
  const view = aggregate(sliced, state.period);
  const base = state.metaBase || "";
  const { from, to } = chartRangeBounds();
  const range = view.length
    ? `${view[0].date} → ${view.at(-1).date}（${view.length}根）`
    : from && to
      ? `${from} → ${to} 无数据`
      : "";
  const presetLabel = state.chartPreset === "custom" ? "自定义" : (state.chartPreset || "");
  $("#detail-meta").textContent = [base, periodLabel(), presetLabel, range].filter(Boolean).join(" · ");
  const ind = indicators(view);
  drawChart($("#chart"), view, ind);
  renderTech(ind);
  renderOHLCTable(sliced, state.kind === "fund");
}

async function loadDetail(symbol, kind) {
  $("#detail-title").textContent = symbol;
  $("#detail-meta").textContent = "加载中…";
  $("#fundamentals").innerHTML = "";
  $("#detail-table").innerHTML = "";
  try {
    const rec = await findRec(symbol, kind);
    if (kind === "stock") {
      const p = await api(`/instruments/${encodeURIComponent(symbol)}/profile`);
      const bars = (p.bars || []).slice().reverse();
      state.series = bars.map((b) => ({
        date: fmtDate(b.trade_date), open: +b.open, high: +b.high, low: +b.low, close: +b.close, vol: b.amount,
      }));
      $("#detail-title").textContent = `${p.instrument.name} ${symbol}`;
      const first = state.series[0]?.date || "—";
      const last = state.series.at(-1)?.date || "—";
      const l1 = p.instrument.industry_l1 || "";
      const l2 = p.instrument.industry || "行业未标注";
      state.metaBase = `${p.instrument.exchange} · ${l1 ? `${l1} / ${l2}` : l2}`;
      renderFundamentals(p.financial, p.valuation, p.instrument, p.financials || []);
      renderOHLCTable(state.series);
    } else if (kind === "etf") {
      const [data, profile] = await Promise.all([
        api(`/funds/${encodeURIComponent(symbol)}/bars?limit=1500`),
        api(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
      ]);
      const bars = (data.items || []).slice().reverse();
      state.series = bars.map((b) => ({
        date: fmtDate(b.trade_date), open: +b.open, high: +b.high, low: +b.low, close: +b.close, vol: b.amount,
      }));
      $("#detail-title").textContent = `${profile?.name || rec?.name || "ETF"} ${symbol}`;
      state.metaBase = `ETF · ${profile?.fund_type || "场内基金"}`;
      renderFundProfile(profile, rec, state.series.at(-1)?.close, 3);
      $("#fin-table").innerHTML = "";
      renderOHLCTable(state.series);
    } else {
      const [data, profile] = await Promise.all([
        api(`/funds/${encodeURIComponent(symbol)}/nav?limit=1500`),
        api(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
      ]);
      const items = (data.items || []).slice().reverse();
      state.series = items.map((b) => ({
        date: fmtDate(b.nav_date), open: +b.unit_nav, high: +b.unit_nav, low: +b.unit_nav, close: +b.unit_nav, vol: b.daily_return,
      }));
      $("#detail-title").textContent = `${profile?.name || rec?.name || "基金"} ${symbol}`;
      state.metaBase = `场外基金 · ${profile?.fund_type || "单位净值"}`;
      renderFundProfile(profile, rec, state.series.at(-1)?.close, 4);
      const daily = items.at(-1)?.daily_return;
      if (daily != null) $("#fundamentals").insertAdjacentHTML("beforeend", `<div><span class="k">最新日增</span>${pct(daily)}</div>`);
      $("#fin-table").innerHTML = "";
      renderOHLCTable(state.series, true);
    }
    paintChart();
    $("#detail-process").innerHTML = rec
      ? renderProcess(rec)
      : `<p class="muted">该标的不在最新推荐前 40。打分过程只覆盖当期入选名单。可从全市场页浏览任意股票。</p>`;
  } catch (e) {
    $("#detail-meta").textContent = e.message;
  }
}

function renderFundamentals(fin, val, inst, history) {
  const gm = fin?.gross_margin;
  const grossProfit = fin?.revenue != null && gm != null ? Number(fin.revenue) * Number(gm) / 100 : null;
  const cells = [
    ["成立日期", fmtDate(inst?.found_date)],
    ["上市日期", fmtDate(inst?.list_date)],
    ["申万一级", inst?.industry_l1 || "—"],
    ["行业", inst?.industry || "—"],
    ["报告期", fmtDate(fin?.end_date)],
    ["营业收入", money(fin?.revenue)],
    ["净利润", money(fin?.n_income)],
    ["毛利润", grossProfit != null ? money(grossProfit) : (inst?.industry && /银行|保险|证券/.test(inst.industry) ? "金融业报表不含该项" : "—")],
    ["毛利率", gm != null ? pct(gm) : "—"],
    ["ROE", fin?.roe != null ? pct(fin.roe) : "—"],
    ["营收同比", fin?.revenue_yoy != null ? pct(fin.revenue_yoy) : "—"],
    ["净利同比", fin?.n_income_yoy != null ? pct(fin.n_income_yoy) : "—"],
    ["资产负债率", fin?.debt_to_asset != null ? pct(fin.debt_to_asset) : "—"],
    ["PE TTM", num(val?.pe_ttm, 2)],
    ["PB", num(val?.pb, 2)],
    ["总市值", val?.total_mv != null ? money(val.total_mv) : "—"],
  ];
  const biz = inst?.main_business ? `<div class="biz"><span class="k">主营业务</span>${inst.main_business}</div>` : "";
  const scope = inst?.business_scope ? `<div class="biz"><span class="k">经营范围</span>${inst.business_scope}</div>` : "";
  $("#fundamentals").innerHTML = cells.map(([k, v]) => `<div><span class="k">${k}</span>${v ?? "—"}</div>`).join("") + biz + scope;
  const rows = (history || []).slice(0, 6);
  $("#fin-table").innerHTML = rows.length ? `<table><thead><tr><th>报告期</th><th>营收</th><th>净利润</th><th>毛利率</th><th>ROE</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td>${fmtDate(r.end_date)}</td><td>${money(r.revenue)}</td><td>${money(r.n_income)}</td><td>${r.gross_margin != null ? pct(r.gross_margin) : "—"}</td><td>${r.roe != null ? pct(r.roe) : "—"}</td></tr>`).join("")}
  </tbody></table>` : "";
}

function renderFundProfile(profile, rec, last, digits) {
  const raw = parseJSON(rec?.score_detail, {}).raw || {};
  const cells = [
    ["成立日期", fmtDate(profile?.found_date)],
    ["类型", profile?.fund_type || "—"],
    ["管理人", profile?.management || "—"],
    ["基金经理", profile?.fund_manager || "—"],
    ["托管人", profile?.custodian || "—"],
    ["最新净值", num(last, digits)],
    ["净资产规模", profile?.asset_scale || "—"],
    ["管理费", profile?.m_fee != null ? `${Number(profile.m_fee).toFixed(2)}%` : (raw.m_fee != null ? `${Number(raw.m_fee).toFixed(2)}%` : "—")],
    ["托管费", profile?.c_fee != null ? `${Number(profile.c_fee).toFixed(2)}%` : "—"],
    ["近20日", raw.ret_20 != null ? pct(raw.ret_20) : "—"],
    ["近60日", raw.ret_60 != null ? pct(raw.ret_60) : "—"],
    ["近1年", raw.ret_250 != null ? pct(raw.ret_250) : "—"],
    ["同类池", raw.peer_label || raw.peer_bucket || "—"],
    ["同类业绩分位", raw.peer_pct != null ? `${Math.round(Number(raw.peer_pct) * 100)}%` : "—"],
  ];
  const bench = profile?.benchmark ? `<div class="biz"><span class="k">业绩比较基准</span>${profile.benchmark}</div>` : "";
  const holds = profile?.top_holdings ? `<div class="biz"><span class="k">前十大持仓</span>${profile.top_holdings}</div>` : "";
  $("#fundamentals").innerHTML = cells.map(([k, v]) => `<div><span class="k">${k}</span>${v ?? "—"}</div>`).join("") + bench + holds;
}

function renderOHLCTable(series, nav = false) {
  const rows = series.slice(-12).reverse();
  $("#detail-table").innerHTML = `<table><thead><tr><th>日期</th><th>${nav ? "净值" : "开"}</th>${nav ? "" : "<th>高</th><th>低</th>"}<th>${nav ? "日增" : "收"}</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td>${r.date}</td><td>${num(r.open, 3)}</td>${nav ? "" : `<td>${num(r.high, 3)}</td><td>${num(r.low, 3)}</td>`}<td>${nav ? pct(r.vol) : num(r.close, 3)}</td></tr>`).join("")}
  </tbody></table>`;
}

function bucketKey(dateStr, period) {
  const d = new Date(dateStr + "T00:00:00");
  if (period === "M") return dateStr.slice(0, 7);
  if (period === "W") {
    const day = (d.getDay() + 6) % 7;
    d.setDate(d.getDate() - day);
    return d.toISOString().slice(0, 10);
  }
  return dateStr;
}

function aggregate(series, period) {
  if (period === "D") return series;
  const map = new Map();
  for (const b of series) {
    const k = bucketKey(b.date, period);
    const cur = map.get(k);
    if (!cur) map.set(k, { date: k, open: b.open, high: b.high, low: b.low, close: b.close, vol: Number(b.vol) || 0 });
    else {
      cur.high = Math.max(cur.high, b.high);
      cur.low = Math.min(cur.low, b.low);
      cur.close = b.close;
      cur.vol += Number(b.vol) || 0;
      cur.date = b.date;
    }
  }
  return [...map.values()];
}

function drawChart(canvas, series, ind) {
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 640;
  const h = canvas.clientHeight || 460;
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, w, h);
  if (!series.length) {
    state.layout = null;
    return;
  }
  const padL = 52, padR = 12, padT = 16, padB = 22;
  const inner = h - padT - padB;
  const priceH = inner * 0.56;
  const volTop = padT + priceH + 8;
  const volH = inner * 0.10;
  const macdTop = volTop + volH + 16;
  const macdH = inner * 0.14;
  const kdjTop = macdTop + macdH + 16;
  const kdjH = h - padB - kdjTop;
  const highs = series.map((s) => s.high);
  const lows = series.map((s) => s.low);
  const max = Math.max(...highs);
  const min = Math.min(...lows);
  const span = max - min || 1;
  const n = series.length;
  const slot = (w - padL - padR) / n;
  const yOf = (p) => padT + ((max - p) / span) * priceH;
  const flat = series.every((b) => b.high === b.low);
  ctx.strokeStyle = "#c9d5e2";
  ctx.strokeRect(padL, padT, w - padL - padR, priceH);
  ctx.fillStyle = "#5d6b7c";
  ctx.font = "11px Sora, sans-serif";
  ctx.fillText(max.toFixed(2), 2, padT + 10);
  ctx.fillText(min.toFixed(2), 2, padT + priceH);
  ctx.fillText(periodLabel(), w - padR - 28, 12);
  const volMax = Math.max(...series.map((s) => Math.abs(Number(s.vol) || 0)), 1);
  if (flat) {
    ctx.strokeStyle = "#0f766e";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    series.forEach((b, i) => {
      const x = padL + i * slot + slot / 2;
      if (i === 0) ctx.moveTo(x, yOf(b.close));
      else ctx.lineTo(x, yOf(b.close));
    });
    ctx.stroke();
    ctx.lineWidth = 1;
  }
  series.forEach((b, i) => {
    const x = padL + i * slot + slot / 2;
    const bw = Math.max(2, slot * 0.56);
    if (!flat) {
      const up = b.close >= b.open;
      ctx.strokeStyle = up ? "#c23b32" : "#1f7a4d";
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.moveTo(x, yOf(b.high));
      ctx.lineTo(x, yOf(b.low));
      ctx.stroke();
      const top = yOf(Math.max(b.open, b.close));
      const bot = yOf(Math.min(b.open, b.close));
      ctx.fillRect(x - bw / 2, top, bw, Math.max(1, bot - top));
    }
    const upv = Number(b.vol) >= 0;
    ctx.fillStyle = upv ? "#c23b32" : "#1f7a4d";
    ctx.globalAlpha = 0.45;
    const vh = (Math.abs(Number(b.vol) || 0) / volMax) * volH;
    ctx.fillRect(x - bw / 2, volTop + volH - vh, bw, vh);
    ctx.globalAlpha = 1;
  });
  if (ind) {
    const macdAbs = Math.max(...ind.hist.map((v) => Math.abs(v)), ...ind.dif.map((v) => Math.abs(v)), 0.0001);
    const yMacd = (v) => macdTop + macdH / 2 - (v / macdAbs) * (macdH / 2 - 2);
    ctx.strokeStyle = "#c9d5e2";
    ctx.beginPath();
    ctx.moveTo(padL, macdTop + macdH / 2);
    ctx.lineTo(w - padR, macdTop + macdH / 2);
    ctx.stroke();
    ctx.fillStyle = "#5d6b7c";
    ctx.fillText("MACD", 2, macdTop + 10);
    ind.hist.forEach((v, i) => {
      const x = padL + i * slot + slot / 2;
      ctx.fillStyle = v >= 0 ? "#c23b32" : "#1f7a4d";
      const y = yMacd(v);
      ctx.fillRect(x - Math.max(1, slot * 0.28), Math.min(y, macdTop + macdH / 2), Math.max(2, slot * 0.5), Math.abs(yMacd(0) - y) || 1);
    });
    strokeLine(ctx, ind.dif, yMacd, padL, slot, "#132033");
    strokeLine(ctx, ind.dea, yMacd, padL, slot, "#a16207");
    const kAll = [...ind.k, ...ind.d, ...ind.j];
    const kMax = Math.max(...kAll, 100);
    const kMin = Math.min(...kAll, 0);
    const kSpan = kMax - kMin || 1;
    const yK = (v) => kdjTop + ((kMax - v) / kSpan) * kdjH;
    ctx.fillStyle = "#5d6b7c";
    ctx.fillText("KDJ", 2, kdjTop + 10);
    ctx.strokeStyle = "#c9d5e2";
    ctx.strokeRect(padL, kdjTop, w - padL - padR, kdjH);
    strokeLine(ctx, ind.k, yK, padL, slot, "#c23b32");
    strokeLine(ctx, ind.d, yK, padL, slot, "#1f7a4d");
    strokeLine(ctx, ind.j, yK, padL, slot, "#a16207");
  }
  ctx.fillStyle = "#5d6b7c";
  ctx.fillText(series[0].date, padL, h - 6);
  ctx.fillText(series[series.length - 1].date, w - padR - 72, h - 6);
  state.layout = { series, ind, padL, slot };
}

function strokeLine(ctx, values, yOf, padL, slot, color) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  values.forEach((v, i) => {
    const x = padL + i * slot + slot / 2;
    if (i === 0) ctx.moveTo(x, yOf(v));
    else ctx.lineTo(x, yOf(v));
  });
  ctx.stroke();
  ctx.lineWidth = 1;
}

function onChartMove(ev) {
  const g = state.layout;
  const tip = $("#chart-tip");
  const cross = $("#chart-cross");
  if (!g || !g.series.length) return;
  const rect = ev.currentTarget.getBoundingClientRect();
  const x = ev.clientX - rect.left;
  let i = Math.round((x - g.padL) / g.slot - 0.5);
  i = Math.max(0, Math.min(g.series.length - 1, i));
  const b = g.series[i];
  const flat = b.high === b.low;
  const cx = g.padL + i * g.slot + g.slot / 2;
  if (cross) {
    cross.hidden = false;
    cross.style.left = `${cx}px`;
  }
  const lines = flat
    ? [`${b.date}`, `净值 ${Number(b.close).toFixed(4)}`, `涨跌 ${pct(b.vol)}`]
    : [`${b.date}`, `开 ${num(b.open, 2)}　高 ${num(b.high, 2)}`, `低 ${num(b.low, 2)}　收 ${num(b.close, 2)}`];
  if (!flat && b.vol != null) lines.push(`成交额 ${money(b.vol)}`);
  if (g.ind) {
    lines.push(`DIF ${g.ind.dif[i].toFixed(3)}　DEA ${g.ind.dea[i].toFixed(3)}`);
    lines.push(`MACD柱 ${g.ind.hist[i].toFixed(3)}`);
    lines.push(`K ${g.ind.k[i].toFixed(1)}　D ${g.ind.d[i].toFixed(1)}　J ${g.ind.j[i].toFixed(1)}`);
  }
  tip.innerHTML = lines.join("<br>");
  tip.hidden = false;
  tip.style.left = `${Math.min(rect.width - 200, Math.max(8, cx + 12))}px`;
  tip.style.top = "18px";
}

$("#chart").addEventListener("mousemove", onChartMove);
$("#chart").addEventListener("mouseleave", () => {
  $("#chart-tip").hidden = true;
  const cross = $("#chart-cross");
  if (cross) cross.hidden = true;
});

let _jobPollTimer = null;

function stopJobPoll() {
  if (_jobPollTimer) {
    clearInterval(_jobPollTimer);
    _jobPollTimer = null;
  }
  const hint = $("#job-poll-hint");
  if (hint) hint.textContent = "";
}

function startJobPoll(hasActive) {
  stopJobPoll();
  const hint = $("#job-poll-hint");
  if (!hasActive) {
    if (hint) hint.textContent = "无进行中任务";
    return;
  }
  if (hint) hint.textContent = "自动刷新中 · 3s";
  _jobPollTimer = setInterval(() => {
    if (state.view === "sync") loadSyncPage();
    else stopJobPoll();
  }, 3000);
}

function statusPill(status) {
  const s = String(status || "");
  return `<span class="status-pill ${s}">${s}</span>`;
}

function progBar(pct, cls = "") {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  return `<div class="job-prog"><div class="bar ${cls}"><span style="width:${p}%"></span></div><span class="pct">${p}%</span></div>`;
}

function parseJobFraction(msg) {
  const m = String(msg || "").match(/(\d+)\s*\/\s*(\d+)/);
  if (!m) return null;
  return { done: Number(m[1]), total: Number(m[2]) };
}

async function loadSyncPage() {
  await Promise.all([loadSyncProgress(), loadJobs()]);
}

async function loadSyncProgress() {
  const el = $("#sync-progress");
  if (!el) return;
  try {
    const data = await api("/sync/progress");
    const cov = data.coverage || {};
    const active = data.active_jobs || [];
    const align = cov.stock_list_align_pct;
    const gap = cov.stock_gap_count;
    const noBars = cov.stock_no_bars;
    const barsRows = cov.daily_bars_rows_approx ?? cov.daily_bars_rows;
    const alignNum = align == null ? null : Number(align);
    const remain = gap == null ? null : Number(gap);
    const workers = data.bars_fetch_workers || "—";
    const replicas = data.sync_replicas || "—";
    const runningN = active.filter((j) => j.status === "running").length;
    const src = cov.live ? "实时统计" : (cov.source === "hist_gaps" ? "缺口缓存" : (cov.source || "—"));
    const refreshed = cov.refreshed_at
      ? `${String(cov.refreshed_at).slice(0, 10)} ${String(cov.refreshed_at).slice(11, 19)}`
      : "—";

    const cards = `
      <div class="prog-grid">
        <div class="prog-card">
          <div class="label">上市日对齐</div>
          <div class="value">${alignNum == null ? "—" : `${alignNum.toFixed(1)}%`}</div>
          <div class="sub">目标 ≥ 98% · ${src}</div>
          ${alignNum == null ? "" : `<div style="margin-top:0.45rem">${progBar(alignNum, "lg")}</div>`}
        </div>
        <div class="prog-card">
          <div class="label">未对齐 / 无日线</div>
          <div class="value">${remain == null ? "—" : num(remain, 0)}</div>
          <div class="sub">无日线 ${noBars == null ? "—" : num(noBars, 0)}</div>
        </div>
        <div class="prog-card">
          <div class="label">日线库（约）</div>
          <div class="value">${barsRows == null ? "—" : num(barsRows, 0)}</div>
          <div class="sub">更新于 ${refreshed}</div>
        </div>
        <div class="prog-card">
          <div class="label">并行任务 · 拉数并发</div>
          <div class="value">${runningN}/${replicas}</div>
          <div class="sub">sync副本=${replicas} · 每任务workers=${workers}</div>
        </div>
      </div>`;

    const activeHtml = active.length
      ? `<div class="sync-active">${active.map((j) => {
          const frac = parseJobFraction(j.message);
          const pctVal = frac && frac.total
            ? Math.round((100 * frac.done) / frac.total)
            : (j.progress ?? 0);
          return `<div class="job-card">
            <div class="top">
              <strong>${j.job_type}</strong>
              ${statusPill(j.status)}
            </div>
            <p class="msg">${(j.message || "等待中…").slice(0, 160)}</p>
            ${progBar(pctVal, "lg")}
            <p class="muted" style="margin:0.4rem 0 0;font-size:0.72rem">
              ${j.created_by || "—"} · 更新 ${fmtDate(j.updated_at)} ${String(j.updated_at || "").slice(11, 19)}
              ${frac ? ` · ${frac.done}/${frac.total}` : ""}
            </p>
          </div>`;
        }).join("")}</div>`
      : `<p class="muted">当前没有进行中的同步任务。</p>`;

    el.innerHTML = `${cards}<div><h2 style="margin:0.2rem 0 0.55rem;font-size:1rem">进行中</h2>${activeHtml}</div>`;
    startJobPoll(active.length > 0);
  } catch (e) {
    el.innerHTML = `<p class="muted">进度加载失败：${e.message}</p>`;
    startJobPoll(false);
  }
}

async function cancelJob(jobId) {
  if (!jobId) return;
  if (!confirm(`取消任务 ${String(jobId).slice(0, 8)}…？`)) return;
  try {
    await api(`/sync/jobs/${jobId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason: "cancelled by web" }),
    });
    await loadSyncPage();
  } catch (e) {
    alert(e.message || String(e));
  }
}

async function loadJobs() {
  const el = $("#job-list");
  try {
    const data = await api("/sync/jobs?page_size=20");
    const items = data.items || [];
    el.innerHTML = `<table><thead><tr><th>类型</th><th>状态</th><th>进度</th><th>摘要</th><th>更新</th><th></th></tr></thead><tbody>
      ${items.map((j) => {
        const frac = parseJobFraction(j.message);
        const pctVal = frac && frac.total
          ? Math.round((100 * frac.done) / frac.total)
          : (j.progress ?? 0);
        const canCancel = j.status === "pending" || j.status === "running";
        const cancelBtn = canCancel
          ? `<button type="button" class="btn-cancel" data-cancel-job="${j.job_id}">取消</button>`
          : "";
        return `<tr>
          <td>${j.job_type}</td>
          <td>${statusPill(j.status)}</td>
          <td>${progBar(pctVal)}</td>
          <td>${(j.message || "").slice(0, 88)}</td>
          <td>${fmtDate(j.updated_at)} ${String(j.updated_at || "").slice(11, 19)}</td>
          <td>${cancelBtn}</td>
        </tr>`;
      }).join("")}
    </tbody></table>`;
    el.querySelectorAll("[data-cancel-job]").forEach((btn) => {
      btn.addEventListener("click", () => cancelJob(btn.getAttribute("data-cancel-job")));
    });
  } catch (e) {
    el.innerHTML = `<p>${e.message}</p>`;
  }
}

$$("[data-job]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const jobType = btn.dataset.job;
    let payload = {};
    if (jobType === "fund_nav") payload = { limit: 40 };
    if (jobType === "factor_compute") payload = { limit: 400, lookback_days: 120, step: 5 };
    if (jobType === "factor_ic") payload = { horizon: 20, lookback_days: 120 };
    if (jobType === "debt_fill") payload = { limit: 300 };
    if (jobType === "financials") payload = { fill_debt: true, debt_limit: 150 };
    if (jobType === "paper_backtest") {
      const d = new Date();
      d.setFullYear(d.getFullYear() - 3);
      payload = {
        limit: 400,
        top_n: 40,
        cost_bps: 20,
        max_per_industry: 3,
        start_date: d.toISOString().slice(0, 10),
      };
    }
    if (jobType === "analyze_daily") payload = { limit: 0, asset_classes: ["stock", "etf", "fund"] };
    if (jobType === "ml_train") payload = { horizon: 20, purge_days: 20 };
    if (jobType === "ml_score") payload = { top_n: 40 };
    if (jobType === "factor_sandbox") payload = { horizon: 20, min_mean_ic: 0.02, min_icir: 0.3 };
    if (jobType === "research_export") payload = { horizon: 20 };
    try {
      await api("/sync/jobs", { method: "POST", body: JSON.stringify({ job_type: jobType, payload, created_by: "web" }) });
      await loadSyncPage();
    } catch (e) { alert(e.message); }
  });
});

$("#manual-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const payload = { datasets: String(fd.get("datasets") || "").split(/[,\s]+/).filter(Boolean) };
  const symbols = String(fd.get("symbols") || "").trim();
  if (symbols) payload.symbols = symbols.split(/[,\s]+/).filter(Boolean);
  if (fd.get("start_date")) payload.start_date = fd.get("start_date");
  if (fd.get("end_date")) payload.end_date = fd.get("end_date");
  if (fd.get("limit")) payload.limit = Number(fd.get("limit"));
  payload.force = !!fd.get("force");
  try {
    await api("/sync/jobs", { method: "POST", body: JSON.stringify({ job_type: "manual_sync", payload, created_by: "web" }) });
    await loadSyncPage();
  } catch (e) { alert(e.message); }
});

async function enqueueHistBatch(limit, createdBy, gapOffset = 0) {
  const today = new Date().toISOString().slice(0, 10);
  return api("/sync/jobs", {
    method: "POST",
    body: JSON.stringify({
      job_type: "manual_sync",
      payload: {
        datasets: ["daily_bars"],
        start_date: "1990-01-01",
        end_date: today,
        force: true,
        prefer_gaps: true,
        limit,
        gap_offset: gapOffset,
      },
      created_by: createdBy,
    }),
  });
}

async function loadSpot() {
  const meta = $("#spot-meta");
  const board = $("#spot-board");
  if (!board) return;
  board.innerHTML = `<p class="muted">加载中…</p>`;
  try {
    const d = await api("/spot?asset_class=stock&limit=80");
    const items = d.items || [];
    if (meta) {
      meta.textContent = `快照 ${d.snap_time ? new Date(d.snap_time).toLocaleString("zh-CN") : "—"} · ${d.count ?? items.length} 条`;
    }
    if (!items.length) {
      board.innerHTML = `<p class="muted">暂无盘中快照。交易时段会由 scheduler 入队 intraday_spot，也可在同步中心手动触发。</p>`;
      return;
    }
    const sorted = [...items].sort((a, b) => Number(b.pct_chg || 0) - Number(a.pct_chg || 0));
    const gainers = sorted.slice(0, 15);
    const losers = [...sorted].reverse().slice(0, 15);
    const row = (x) => {
      const chg = Number(x.pct_chg);
      const cls = chg > 0 ? "pos" : chg < 0 ? "neg" : "";
      let nm = "";
      try {
        const ex = typeof x.extra_json === "string" ? JSON.parse(x.extra_json) : x.extra_json;
        nm = ex?.name || ex?.名称 || "";
      } catch { /* ignore */ }
      return `<tr class="clickable" data-symbol="${x.symbol}">
        <td><strong>${nm || x.symbol}</strong>${nm ? `<div class="muted">${x.symbol}</div>` : ""}</td>
        <td>${num(x.price, 2)}</td>
        <td class="${cls}">${chg >= 0 ? "+" : ""}${Number.isFinite(chg) ? chg.toFixed(2) : "—"}%</td>
        <td>${money(x.amount)}</td>
      </tr>`;
    };
    board.innerHTML = `
      <div class="split">
        <div class="grow"><h2>涨幅榜</h2><div class="table-wrap"><table><thead><tr><th>标的</th><th>价</th><th>涨跌</th><th>额</th></tr></thead><tbody>${gainers.map(row).join("")}</tbody></table></div></div>
        <div class="grow"><h2>跌幅榜</h2><div class="table-wrap"><table><thead><tr><th>标的</th><th>价</th><th>涨跌</th><th>额</th></tr></thead><tbody>${losers.map(row).join("")}</tbody></table></div></div>
      </div>`;
    board.querySelectorAll("tr.clickable").forEach((tr) => {
      tr.addEventListener("click", () => openDetail(tr.dataset.symbol, "stock"));
    });
  } catch (e) {
    board.innerHTML = `<p class="muted">${e.message}</p>`;
  }
}

async function loadPortfolio() {
  const sum = $("#port-summary");
  const table = $("#port-table");
  if (!sum || !table) return;
  try {
    const d = await api("/portfolio/sim");
    sum.innerHTML = [
      ["权益", money(d.total_equity)],
      ["市值", money(d.market_value)],
      ["现金", money(d.cash)],
      ["成本", money(d.cost_basis)],
      ["收益", `${Number(d.return_pct || 0).toFixed(2)}%`],
      ["持仓数", d.position_count],
    ].map(([k, v]) => `<div class="stat"><div class="k">${k}</div><div class="v">${v ?? "—"}</div></div>`).join("");
    const rows = (d.positions || []).map((p) => {
      const cls = Number(p.pnl) >= 0 ? "pos" : "neg";
      return `<tr class="clickable" data-symbol="${p.symbol}" data-ac="${p.asset_class || "stock"}">
        <td><strong>${p.name || "—"}</strong><div class="muted">${p.symbol}</div></td>
        <td>${num(p.qty, 2)}</td>
        <td>${num(p.entry_price, 3)}</td>
        <td>${num(p.last_price, 3)}</td>
        <td class="${cls}">${money(p.pnl)} (${Number(p.pnl_pct || 0).toFixed(2)}%)</td>
        <td>${fmtDate(p.entry_date)}</td>
      </tr>`;
    }).join("");
    const curve = d.equity_curve || [];
    table.innerHTML = `
      <h2>持仓明细</h2>
      <p class="muted">${d.disclaimer || ""}</p>
      ${curve.length ? `<div class="chart-box mini"><canvas id="port-equity-chart" height="160"></canvas></div>` : ""}
      <div class="table-wrap"><table><thead><tr><th>标的</th><th>数量</th><th>成本</th><th>现价</th><th>盈亏</th><th>建仓日</th></tr></thead>
      <tbody>${rows || "<tr><td colspan=6>暂无持仓，点「股票 Top20 建仓」</td></tr>"}</tbody></table></div>`;
    table.querySelectorAll("tr.clickable").forEach((tr) => {
      tr.addEventListener("click", () => openDetail(tr.dataset.symbol, tr.dataset.ac || "stock"));
    });
    if (curve.length) {
      const series = curve.map((x) => ({ trade_date: x.trade_date, close: Number(x.equity) }));
      requestAnimationFrame(() => drawMiniSeries($("#port-equity-chart"), series, { digits: 0, label: "equity" }));
    }
  } catch (e) {
    sum.innerHTML = "";
    table.innerHTML = `<p class="muted">${e.message}（若缺表请执行 deploy/mysql/init/04_portfolio_sim.sql）</p>`;
  }
}

$("#spot-refresh")?.addEventListener("click", () => loadSpot());
$("#port-refresh")?.addEventListener("click", () => loadPortfolio());
$("#port-from-recs")?.addEventListener("click", async () => {
  try {
    await api("/portfolio/sim/from-recs", {
      method: "POST",
      body: JSON.stringify({ asset_class: "stock", top_n: 20, notional: 1000000 }),
    });
    await loadPortfolio();
  } catch (e) {
    alert(e.message);
  }
});

$("#btn-dv-basic")?.addEventListener("click", async () => {
  try {
    await api("/sync/jobs", {
      method: "POST",
      body: JSON.stringify({
        job_type: "manual_sync",
        payload: { datasets: ["daily_basic"], dv_ttm_max: 800, dv_ttm_offset: 0 },
        created_by: "web-dv",
      }),
    });
    await loadSyncPage();
  } catch (e) {
    alert(e.message);
  }
});

const histBatchBtn = $("#btn-hist-batch");
if (histBatchBtn) {
  histBatchBtn.addEventListener("click", async () => {
    histBatchBtn.disabled = true;
    try {
      await enqueueHistBatch(120, "web-hist-batch");
      await loadSyncPage();
    } catch (e) {
      alert(e.message);
    } finally {
      histBatchBtn.disabled = false;
    }
  });
}

const histQueueBtn = $("#btn-hist-queue");
if (histQueueBtn) {
  histQueueBtn.addEventListener("click", async () => {
    histQueueBtn.disabled = true;
    try {
      // Disjoint slices so parallel sync workers do not refetch the same names.
      for (let i = 0; i < 5; i++) {
        await enqueueHistBatch(120, `web-hist-queue-${i + 1}`, i * 120);
      }
      await loadSyncPage();
    } catch (e) {
      alert(e.message);
    } finally {
      histQueueBtn.disabled = false;
    }
  });
}

ensureIndustries().then(() => show(viewFromHash()));
window.addEventListener("resize", () => {
  if (state.view === "detail" && state.series.length) paintChart();
});
