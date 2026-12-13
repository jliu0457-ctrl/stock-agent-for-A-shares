"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const state = { config: null, analysis: null, snapshotId: null, sessionId: null, loading: false, chatting: false, hoverIndex: null, chartBars: [], chartLayout: null };
  const colors = { ink: "#536d7b", muted: "#99a9b1", grid: "#edf2f4", up: "#d95e58", down: "#278f7b", ma5: "#da9e43", ma10: "#6395c7", ma20: "#a081c3" };
  const providerNames = { demo: "演示数据（合成）", akshare: "AKShare 公开行情", hithink: "同花顺 Financial-API", csv: "本地 CSV" };
  const numberFormatter = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
  const finite = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
  const number = (v, digits = 2) => finite(v) ? Number(v).toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits }) : "—";
  const percent = (v) => finite(v) ? `${Number(v) > 0 ? "+" : ""}${number(v)}%` : "—";
  const compact = (v) => !finite(v) ? "—" : Math.abs(v) >= 1e8 ? `${number(v / 1e8)}亿` : Math.abs(v) >= 1e4 ? `${number(v / 1e4)}万` : number(v, 0);

  async function api(path, options = {}, timeout = 120000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(path, { ...options, signal: controller.signal, headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers } });
      let data;
      try { data = await response.json(); } catch { throw new Error(`服务返回了无法读取的结果（HTTP ${response.status}）。请检查本地后台。`); }
      if (!response.ok || data.error) throw new Error(typeof data.error === "string" ? data.error : data.detail || data.message || `请求失败（HTTP ${response.status}）`);
      return data;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("请求超时，请稍后重试；如果正在使用外部接口，请检查网络和接口配置。");
      if (error instanceof TypeError) throw new Error("无法连接本地服务，请确认启动窗口仍在运行。");
      throw error;
    } finally { clearTimeout(timer); }
  }

  function showError(message, target = "pageError") {
    $(target).textContent = message || "";
    $(target).hidden = !message;
  }

  function signedClass(element, value) {
    element.classList.remove("up", "down");
    if (finite(value) && Number(value) !== 0) element.classList.add(Number(value) > 0 ? "up" : "down");
  }

  function updateControls() {
    const busy = state.loading || state.chatting;
    $("analyzeButton").disabled = busy;
    $("providerSelect").disabled = busy;
    $("symbolInput").disabled = busy;
    $("lookbackSelect").disabled = busy;
    $("importButton").disabled = busy;
    $("resetChatButton").disabled = busy;
    $("messageInput").disabled = busy || !state.snapshotId;
    $("sendButton").disabled = busy || !state.snapshotId || !$("messageInput").value.trim();
    document.querySelectorAll("[data-question]").forEach((button) => { button.disabled = busy || !state.snapshotId; });
    $("queryForm").classList.toggle("is-loading", state.loading);
    $("analyzeButton").querySelector("span").textContent = state.loading ? "正在读取…" : "读取行情";
  }

  function addMessage(role, content, options = {}) {
    const message = document.createElement("div");
    message.className = `message ${role}${options.pending ? " pending" : ""}${options.error ? " error" : ""}`;
    const label = document.createElement("div");
    label.className = "message-label";
    label.textContent = role === "user" ? "你" : options.pending ? "正在分析" : options.mode === "deepseek" ? "观市 · DeepSeek" : "观市 · 规则解读";
    const text = document.createElement("div");
    text.className = "message-content";
    text.textContent = content;
    message.append(label, text);
    if (Array.isArray(options.trace) && options.trace.length) {
      const trace = document.createElement("div");
      trace.className = "message-tools";
      const toolNames = { get_evidence: "核对指标依据", get_analysis: "读取股票行情" };
      trace.textContent = `本次查询：${options.trace.map((item) => `${toolNames[item.name] || "数据查询"} · ${item.status === "error" ? "失败" : "完成"}`).join("　/　")}`;
      message.append(trace);
    }
    $("chatMessages").append(message);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
    return message;
  }

  function resetChat(showWelcome = true) {
    state.sessionId = null;
    $("chatMessages").replaceChildren();
    $("messageInput").value = "";
    if (showWelcome) {
      const isDemo = Boolean(state.analysis?.meta?.is_demo);
      const intro = state.snapshotId
        ? `${isDemo ? "当前是合成演示行情。\n\n" : ""}已载入 ${state.analysis.stock.name} 的行情。你可以问我近期走势、成交量变化，或继续追问某个判断的依据。${state.config?.llm?.configured ? "" : "\n\nDeepSeek 尚未配置，当前使用程序规则解读。"}`
        : "先选择股票和数据来源，再点击「读取行情」。\n\n我会围绕这份数据回答问题，并指出计算区间和具体依据。";
      addMessage("assistant", intro);
    }
    updateControls();
  }

  function renderBanner(analysis) {
    const meta = analysis?.meta;
    const selectedProvider = $("providerSelect").value || "demo";
    const demo = meta ? Boolean(meta.is_demo) : selectedProvider === "demo";
    const banner = $("dataBanner");
    banner.classList.toggle("demo", demo);
    banner.classList.toggle("real", !demo);
    banner.querySelector("strong").textContent = meta ? meta.is_demo ? "演示数据模式" : meta.provider === "csv" ? "本地文件数据" : "外部行情数据" : demo ? "演示数据模式" : "等待载入行情";
    $("bannerDescription").textContent = demo
      ? "图表为合成数据，仅用于体验界面与问答流程，不代表真实行情。"
      : meta ? `来源：${meta.source || providerNames[meta.provider] || meta.provider}。行情截止 ${meta.as_of || "待确认"}，请以页面所示时间与口径核对。` : "请读取所选来源的数据；查询失败时会显示错误，不会自动替换为演示数据。";
    banner.querySelector(".banner-label").textContent = demo ? "DEMO" : meta?.provider === "csv" || selectedProvider === "csv" ? "CSV" : "MARKET DATA";
  }

  function visibleBars(analysis) {
    if (!analysis || !Array.isArray(analysis.bars)) return [];
    const count = Number(analysis.meta?.lookback || $("lookbackSelect").value || 20);
    return analysis.bars.slice(-Math.max(1, count));
  }

  function safeTime(value) {
    if (!value) return "未提供";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN", { hour12: false });
  }

  function renderEvidence(analysis) {
    const meta = analysis?.meta || {};
    const items = analysis ? [
      ["数据来源", meta.source || providerNames[meta.provider] || meta.provider],
      ["行情截止", meta.as_of || "未提供"],
      ["复权口径", meta.adjustment || "未提供"],
      ["本地获取时间", safeTime(meta.fetched_at)],
      ["成交量单位", meta.volume_unit || "股"],
      ["成交额单位", meta.amount_unit || "元"],
    ] : [];
    $("metadataGrid").replaceChildren();
    for (const [label, value] of items) {
      const group = document.createElement("div");
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      group.append(term, description);
      $("metadataGrid").append(group);
    }
    $("dataWarnings").replaceChildren();
    for (const warning of meta.warnings || []) {
      const item = document.createElement("li");
      item.textContent = String(warning);
      $("dataWarnings").append(item);
    }
    const rows = visibleBars(analysis).slice().reverse();
    $("rawDataBody").replaceChildren();
    for (const bar of rows) {
      const row = document.createElement("tr");
      const values = [bar.date, number(bar.open), number(bar.high), number(bar.low), number(bar.close), number(bar.volume, 0), number(bar.amount), number(bar.ma20)];
      for (let i = 0; i < values.length; i++) {
        const cell = document.createElement("td");
        cell.textContent = values[i];
        if (i === 4) signedClass(cell, Number(bar.close) - Number(bar.open));
        row.append(cell);
      }
      $("rawDataBody").append(row);
    }
    if (!rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 8;
      cell.className = "empty-cell";
      cell.textContent = "暂无数据";
      row.append(cell);
      $("rawDataBody").append(row);
    }
    $("tableCaption").textContent = `所选区间 · ${rows.length} 根日 K（最新在前）`;
    $("exportLink").setAttribute("aria-disabled", state.snapshotId ? "false" : "true");
    $("exportLink").href = state.snapshotId ? `/api/export?snapshot_id=${encodeURIComponent(state.snapshotId)}` : "#";
  }

  function renderAnalysis(analysis, options = {}) {
    state.analysis = analysis;
    state.snapshotId = analysis?.snapshot_id || null;
    state.hoverIndex = null;
    $("chartTooltip").hidden = true;
    const stock = analysis?.stock || {};
    const metrics = analysis?.metrics || {};
    const meta = analysis?.meta || {};
    const bars = visibleBars(analysis);
    state.chartBars = bars;
    $("stockName").textContent = stock.name || "等待载入行情";
    $("stockCode").textContent = stock.code ? `${stock.code}${stock.exchange ? `.${stock.exchange}` : ""}` : "—";
    $("stockMeta").textContent = analysis ? `${meta.is_demo ? "合成演示行情" : meta.source || providerNames[meta.provider] || "行情数据"}　·　截止 ${meta.as_of || "未提供"}` : "选择一只股票开始观察";
    $("lastPrice").textContent = number(metrics.last_close ?? analysis?.bars?.at(-1)?.close);
    $("periodChange").textContent = `区间表现 ${percent(metrics.period_return_pct)}`;
    signedClass($("periodChange"), metrics.period_return_pct);
    $("return5").textContent = percent(metrics.return_5d_pct);
    signedClass($("return5"), metrics.return_5d_pct);
    $("ma20").textContent = number(metrics.ma20);
    $("volumeMultiple").textContent = finite(metrics.volume_multiple) ? `${number(metrics.volume_multiple)}×` : "—";
    $("trendLabel").textContent = metrics.trend || "—";
    $("intervalLabel").textContent = analysis ? `所选区间 · ${bars.length} 根日 K` : "等待分析";
    for (const period of [5, 10, 20]) $("legendMa" + period).textContent = number(metrics["ma" + period]);
    $("chartStatus").textContent = analysis ? meta.is_demo ? "合成数据 / DEMO" : "完整日 K" : "无行情";
    $("chartStatus").classList.toggle("demo", Boolean(meta.is_demo));
    $("chartRange").textContent = bars.length ? `${bars[0].date} — ${bars.at(-1).date}` : "—";
    $("chartEmpty").hidden = bars.length > 0;
    $("analysisSummary").textContent = analysis?.summary || "读取行情后，将展示程序基于量价与均线计算的观察结果。";
    $("trendReasons").replaceChildren();
    for (const reason of metrics.trend_reasons || []) {
      const item = document.createElement("li");
      item.textContent = typeof reason === "string" ? reason : JSON.stringify(reason);
      $("trendReasons").append(item);
    }
    $("chatContext").textContent = analysis ? `${stock.name} · ${stock.code} · ${bars.length} 日观察 · 截止 ${meta.as_of || "未提供"}${meta.is_demo ? " · 演示" : ""}` : "等待载入股票数据";
    if (options.syncControls && analysis) {
      $("symbolInput").value = stock.code || stock.name || $("symbolInput").value;
      if (meta.provider && [...$("providerSelect").options].some((o) => o.value === meta.provider)) $("providerSelect").value = meta.provider;
      if (finite(meta.lookback) && Number(meta.lookback) > 0) {
        const count = Math.round(Number(meta.lookback));
        [...$("lookbackSelect").options].filter((option) => option.dataset.custom === "true" && Number(option.value) !== count).forEach((option) => option.remove());
        if (![...$("lookbackSelect").options].some((option) => Number(option.value) === count)) {
          const option = new Option(`最近 ${count} 根日 K`, String(count));
          option.dataset.custom = "true";
          $("lookbackSelect").append(option);
        }
        $("lookbackSelect").value = String(count);
      }
    }
    renderBanner(analysis);
    renderEvidence(analysis);
    drawChart();
    updateControls();
  }

  function invalidateAnalysis(event) {
    if (state.loading || state.chatting) return;
    renderAnalysis(null);
    resetChat();
    showError("");
    if (event?.target?.id === "providerSelect" && $("providerSelect").value === "csv") openImport();
  }

  async function loadAnalysis(event) {
    event?.preventDefault();
    if (state.loading || state.chatting) return;
    const symbol = $("symbolInput").value.trim();
    if (!symbol) { $("symbolInput").focus(); return; }
    state.loading = true;
    showError("");
    updateControls();
    try {
      const params = new URLSearchParams({ symbol, provider: $("providerSelect").value, lookback: $("lookbackSelect").value });
      const analysis = await api(`/api/analyze?${params}`);
      renderAnalysis(analysis, { syncControls: true });
      resetChat();
      $("connectionState").textContent = "本地服务已连接";
    } catch (error) {
      renderAnalysis(null);
      resetChat();
      showError(error.message);
    } finally { state.loading = false; updateControls(); }
  }

  async function sendMessage(event) {
    event?.preventDefault();
    const message = $("messageInput").value.trim();
    if (!message || !state.snapshotId || state.chatting || state.loading) return;
    state.chatting = true;
    addMessage("user", message);
    $("messageInput").value = "";
    $("messageInput").style.height = "";
    const pending = addMessage("assistant", "正在核对当前行情与计算依据…", { pending: true });
    updateControls();
    try {
      const result = await api("/api/chat", { method: "POST", body: JSON.stringify({ message, snapshot_id: state.snapshotId, ...(state.sessionId ? { session_id: state.sessionId } : {}) }) });
      pending.remove();
      state.sessionId = result.session_id || state.sessionId;
      if (result.analysis) renderAnalysis({ ...result.analysis, snapshot_id: result.snapshot_id || result.analysis.snapshot_id }, { syncControls: true });
      else if (result.snapshot_id) state.snapshotId = result.snapshot_id;
      addMessage("assistant", result.reply || "本次请求没有返回分析内容，请重试。", { mode: result.mode, trace: result.tool_trace });
      $("chatMode").textContent = result.mode === "deepseek" ? "DeepSeek · 基于行情工具解读" : "规则解读 · DeepSeek 待配置";
    } catch (error) {
      pending.remove();
      addMessage("assistant", error.message, { error: true });
    } finally { state.chatting = false; updateControls(); $("messageInput").focus(); }
  }

  function openImport() {
    $("importSymbol").value = state.analysis?.stock?.code || $("symbolInput").value;
    $("importName").value = "";
    showError("", "importError");
    if (typeof $("importDialog").showModal === "function") $("importDialog").showModal();
    else $("importDialog").setAttribute("open", "");
  }

  function closeImport() {
    if (typeof $("importDialog").close === "function") $("importDialog").close();
    else $("importDialog").removeAttribute("open");
  }

  async function importCsv(event) {
    event.preventDefault();
    const file = $("csvFile").files[0];
    if (!file) { showError("请先选择一个 CSV 文件。", "importError"); return; }
    if (file.size > 2 * 1024 * 1024) { showError("文件超过 2 MB，请缩小范围后重试。", "importError"); return; }
    const button = $("confirmImportButton");
    button.disabled = true;
    button.textContent = "正在导入…";
    showError("", "importError");
    try {
      const content = await file.text();
      const analysis = await api("/api/import", { method: "POST", body: JSON.stringify({ content, symbol: $("importSymbol").value.trim(), name: $("importName").value.trim(), filename: file.name, volume_unit: $("importVolumeUnit").value, amount_unit: $("importAmountUnit").value, adjustment: $("importAdjustment").value }) });
      if (![...$("providerSelect").options].some((o) => o.value === "csv")) {
        const option = new Option(providerNames.csv, "csv");
        $("providerSelect").append(option);
      }
      $("providerSelect").value = "csv";
      $("symbolInput").value = analysis.stock.code;
      renderAnalysis(analysis, { syncControls: true });
      resetChat();
      closeImport();
      showError("");
    } catch (error) { showError(error.message, "importError"); }
    finally { button.disabled = false; button.textContent = "导入并分析"; }
  }

  function drawChart() {
    const canvas = $("marketChart");
    const context = canvas.getContext("2d");
    if (!context) return;
    const box = $("chartWrap").getBoundingClientRect();
    if (!box.width || !box.height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 3);
    canvas.width = Math.round(box.width * ratio);
    canvas.height = Math.round(box.height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    const width = box.width;
    const height = box.height;
    context.clearRect(0, 0, width, height);
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, width, height);
    const bars = state.chartBars;
    if (!bars.length) return;
    const layout = { left: 7, right: width < 450 ? 48 : 58, top: 13, priceBottom: height * 0.69, volumeTop: height * 0.77, bottom: height - 22 };
    layout.plotRight = width - layout.right;
    layout.plotWidth = layout.plotRight - layout.left;
    layout.step = layout.plotWidth / bars.length;
    state.chartLayout = layout;
    const prices = bars.flatMap((bar) => [bar.high, bar.low, bar.ma5, bar.ma10, bar.ma20]).filter(finite).map(Number);
    if (!prices.length) return;
    let minimum = Math.min(...prices);
    let maximum = Math.max(...prices);
    const padding = Math.max((maximum - minimum) * 0.12, maximum * 0.002, 0.01);
    minimum -= padding;
    maximum += padding;
    const y = (value) => layout.top + (maximum - value) / (maximum - minimum) * (layout.priceBottom - layout.top);
    const x = (index) => layout.left + (index + 0.5) * layout.step;
    const maxVolume = Math.max(1, ...bars.map((bar) => finite(bar.volume) ? Number(bar.volume) : 0));
    const volumeY = (value) => layout.bottom - value / maxVolume * (layout.bottom - layout.volumeTop);
    context.font = '9px "Segoe UI", "Microsoft YaHei", sans-serif';
    context.lineWidth = 1;
    context.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const py = layout.top + (layout.priceBottom - layout.top) * i / 4;
      context.strokeStyle = colors.grid;
      context.beginPath(); context.moveTo(layout.left, py); context.lineTo(layout.plotRight, py); context.stroke();
      context.fillStyle = colors.muted;
      context.textAlign = "left";
      context.fillText(number(maximum - (maximum - minimum) * i / 4), layout.plotRight + 8, py);
    }
    const datePositions = [...new Set([0, Math.floor((bars.length - 1) / 2), bars.length - 1])];
    for (const index of datePositions) {
      const px = x(index);
      context.strokeStyle = "#f2f5f6";
      context.beginPath(); context.moveTo(px, layout.top); context.lineTo(px, layout.bottom); context.stroke();
      context.fillStyle = colors.muted;
      context.textAlign = index === 0 ? "left" : index === bars.length - 1 ? "right" : "center";
      const label = String(bars[index].date).slice(5);
      context.fillText(label, index === 0 ? layout.left : index === bars.length - 1 ? layout.plotRight : px, height - 8);
    }
    context.fillStyle = colors.muted;
    context.textAlign = "left";
    context.font = '8px "Segoe UI", "Microsoft YaHei", sans-serif';
    context.fillText("成交量", layout.left + 1, layout.volumeTop - 9);
    context.fillText(compact(maxVolume), layout.plotRight + 8, layout.volumeTop + 3);
    context.strokeStyle = colors.grid;
    context.beginPath(); context.moveTo(layout.left, layout.bottom); context.lineTo(layout.plotRight, layout.bottom); context.stroke();
    const bodyWidth = Math.max(1.3, Math.min(11, layout.step * 0.61));
    bars.forEach((bar, index) => {
      const px = x(index);
      const rising = Number(bar.close) >= Number(bar.open);
      const color = rising ? colors.up : colors.down;
      context.strokeStyle = color;
      context.fillStyle = color;
      context.lineWidth = 1;
      context.beginPath(); context.moveTo(px, y(Number(bar.high))); context.lineTo(px, y(Number(bar.low))); context.stroke();
      const bodyTop = y(Math.max(Number(bar.open), Number(bar.close)));
      const bodyBottom = y(Math.min(Number(bar.open), Number(bar.close)));
      context.fillRect(px - bodyWidth / 2, bodyTop, bodyWidth, Math.max(1.2, bodyBottom - bodyTop));
      context.globalAlpha = 0.62;
      const vy = volumeY(Number(bar.volume) || 0);
      context.fillRect(px - bodyWidth / 2, vy, bodyWidth, Math.max(0, layout.bottom - vy));
      context.globalAlpha = 1;
    });
    for (const key of ["ma5", "ma10", "ma20"]) {
      context.beginPath();
      context.strokeStyle = colors[key];
      context.lineWidth = 1.25;
      let drawing = false;
      bars.forEach((bar, index) => {
        if (!finite(bar[key])) { drawing = false; return; }
        if (!drawing) { context.moveTo(x(index), y(Number(bar[key]))); drawing = true; }
        else context.lineTo(x(index), y(Number(bar[key])));
      });
      context.stroke();
    }
    if (state.hoverIndex !== null && bars[state.hoverIndex]) {
      const index = state.hoverIndex;
      const px = x(index);
      const py = y(Number(bars[index].close));
      context.setLineDash([3, 3]);
      context.strokeStyle = "#a8b7be";
      context.lineWidth = 0.8;
      context.beginPath(); context.moveTo(px, layout.top); context.lineTo(px, layout.bottom); context.moveTo(layout.left, py); context.lineTo(layout.plotRight, py); context.stroke();
      context.setLineDash([]);
      context.fillStyle = "#536f7d";
      context.beginPath(); context.arc(px, py, 2.6, 0, Math.PI * 2); context.fill();
    }
  }

  function chartPointer(event) {
    const layout = state.chartLayout;
    const bars = state.chartBars;
    if (!layout || !bars.length) return;
    const box = $("chartWrap").getBoundingClientRect();
    const px = event.clientX - box.left;
    const py = event.clientY - box.top;
    if (px < layout.left || px > layout.plotRight || py < 0 || py > layout.bottom + 5) { clearHover(); return; }
    const index = Math.min(bars.length - 1, Math.max(0, Math.floor((px - layout.left) / layout.step)));
    if (state.hoverIndex !== index) { state.hoverIndex = index; drawChart(); }
    const bar = bars[index];
    const tooltip = $("chartTooltip");
    tooltip.replaceChildren();
    const title = document.createElement("strong");
    title.textContent = bar.date;
    tooltip.append(title);
    const rows = [["开盘", number(bar.open)], ["最高", number(bar.high)], ["最低", number(bar.low)], ["收盘", number(bar.close)], ["成交量（股）", compact(bar.volume)], ["成交额（元）", compact(bar.amount)]];
    for (const [label, value] of rows) {
      const row = document.createElement("div");
      row.className = "tooltip-line";
      const term = document.createElement("span");
      const result = document.createElement("span");
      term.textContent = label;
      result.textContent = value;
      row.append(term, result);
      tooltip.append(row);
    }
    tooltip.hidden = false;
    const tooltipWidth = tooltip.offsetWidth;
    tooltip.style.left = `${Math.max(3, Math.min(box.width - tooltipWidth - 3, px > box.width * 0.55 ? px - tooltipWidth - 15 : px + 15))}px`;
    tooltip.style.top = `${Math.max(3, Math.min(box.height - tooltip.offsetHeight - 3, py - 40))}px`;
  }

  function clearHover() {
    if (state.hoverIndex !== null) { state.hoverIndex = null; drawChart(); }
    $("chartTooltip").hidden = true;
  }

  async function initialize() {
    resetChat();
    renderAnalysis(null);
    try {
      const config = await api("/api/config", {}, 15000);
      state.config = config;
      $("providerSelect").replaceChildren();
      const providers = Array.isArray(config.providers) && config.providers.length ? config.providers : [{ id: "demo", label: providerNames.demo, available: true }];
      for (const provider of providers) {
        const option = new Option(provider.label || providerNames[provider.id] || provider.id, provider.id);
        if (provider.id !== "demo" && provider.id !== "csv" && (provider.available === false || provider.configured === false)) { option.disabled = true; option.textContent += "（待配置）"; }
        $("providerSelect").append(option);
      }
      const defaultProvider = config.default_provider || "demo";
      $("providerSelect").value = [...$("providerSelect").options].some((option) => option.value === defaultProvider && !option.disabled) ? defaultProvider : "demo";
      const ready = Boolean(config.llm?.configured);
      $("llmStatus").textContent = ready ? "DeepSeek 已配置" : "DeepSeek 待配置";
      $("llmStatus").classList.toggle("ready", ready);
      $("chatMode").textContent = ready ? "DeepSeek · 基于行情工具解读" : "规则解读 · API 留空也可体验";
      $("connectionState").textContent = "本地服务已连接";
      await loadAnalysis();
    } catch (error) {
      $("llmStatus").textContent = "服务未连接";
      $("chatMode").textContent = "等待本地服务";
      $("connectionState").textContent = "请检查启动窗口";
      showError(error.message);
    }
    updateControls();
  }

  $("queryForm").addEventListener("submit", loadAnalysis);
  $("providerSelect").addEventListener("change", invalidateAnalysis);
  $("lookbackSelect").addEventListener("change", invalidateAnalysis);
  $("symbolInput").addEventListener("change", invalidateAnalysis);
  $("chatForm").addEventListener("submit", sendMessage);
  $("messageInput").addEventListener("input", () => { updateControls(); $("messageInput").style.height = ""; $("messageInput").style.height = `${Math.min(130, $("messageInput").scrollHeight)}px`; });
  $("messageInput").addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendMessage(); } });
  $("resetChatButton").addEventListener("click", () => resetChat());
  document.querySelectorAll("[data-question]").forEach((button) => button.addEventListener("click", () => { $("messageInput").value = button.dataset.question; sendMessage(); }));
  $("importButton").addEventListener("click", openImport);
  $("closeImportButton").addEventListener("click", closeImport);
  $("cancelImportButton").addEventListener("click", closeImport);
  $("importForm").addEventListener("submit", importCsv);
  $("csvFile").addEventListener("change", () => { $("fileLabel").textContent = $("csvFile").files[0]?.name || "选择 CSV 文件"; showError("", "importError"); });
  $("importDialog").addEventListener("click", (event) => { if (event.target === $("importDialog")) { const rect = $("importDialog").getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closeImport(); } });
  $("marketChart").addEventListener("pointermove", chartPointer);
  $("marketChart").addEventListener("pointerleave", clearHover);
  window.addEventListener("blur", clearHover);
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(drawChart).observe($("chartWrap"));
  else window.addEventListener("resize", drawChart);
  initialize();
})();
