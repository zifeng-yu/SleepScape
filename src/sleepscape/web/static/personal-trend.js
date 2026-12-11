/* Read-only presentation. Comparisons, window boundaries and coverage come from the API. */
import { el, add, factList } from "./dom.js";
import { svgEl, range, pathFor } from "./trend-chart.js";

const METRICS = [
    ["sleep_avg_hr", "睡眠平均心率", "次/分"],
    ["resting_hr", "静息心率", "次/分"],
    ["hrv_ms", "夜间 HRV", "毫秒"],
    ["stress", "全天压力", "分"],
];
const NUM = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const fmt = (n) => Number.isFinite(n) ? NUM.format(n) : "—";
const signed = (n) => Number.isFinite(n) && n > 0 ? "+" + fmt(n) : fmt(n);
const band = (r) => Number.isFinite(r?.p10) && Number.isFinite(r?.p90)
    ? `${fmt(r.p10)}–${fmt(r.p90)}` : "范围不足";
const positionLabel = { high: "高于参照", low: "低于参照", within: "参照范围内" };
const weekLabel = { within: "在历史周波动内", toward: "靠近历史中位数", away: "远离历史中位数",
    crossed: "跨过历史中位数", unchanged: "持平", insufficient: "周覆盖不足" };
const sourceLabel = {
    sleep: "Garmin 睡眠详情", sleep_summaries: "Garmin 睡眠摘要", hrv: "Garmin 夜间 HRV",
    hrv_summaries: "Garmin HRV 摘要", daily: "Garmin 逐日详情", heart_rate: "Garmin 心率摘要",
    daily_summaries: "Garmin 日摘要", stress: "Garmin 压力摘要",
};
const packLabel = {
    not_initialized: "本机历史基线尚未导入。已采入的每日值仍可查看。",
    not_imported: "尚无启用的个人统计包。导入基线后可查看参照范围。",
    incompatible: "当前统计包无法用于比较。请核对统计包版本。",
};

function shortWindow(w) {
    return w?.expected ? `${w.start} 至 ${w.end} · ${w.n}/${w.expected} 天` : "尚未进入窗口";
}

function table(headers, rows, label) {
    const node = el("table", "personal-table");
    node.setAttribute("aria-label", label);
    const head = el("tr");
    headers.forEach((h) => { const th = el("th", "", h); th.scope = "col"; head.append(th); });
    node.append(add(el("thead"), head));
    const body = el("tbody");
    rows.forEach((row) => {
        const tr = el("tr");
        row.forEach((value, index) => {
            const cell = el(index ? "td" : "th", "", value);
            if (!index) cell.scope = "row";
            tr.append(cell);
        });
        body.append(tr);
    });
    node.append(body);
    return add(el("div", "personal-table-scroll"), node);
}

function legend(entries) {
    const root = el("div", "personal-legend");
    for (const [type, name] of entries) root.append(el("span", `key-${type}`, name));
    return root;
}

function refFor(data, key, mode, point, day) {
    const ref = data.metrics[key].reference;
    return mode === "all" ? (day > ref.end ? ref : null) : point?.matches?.[mode];
}

// The same date can be inspected by touch, click, arrow keys, or the date control.
function plot(host, days, series, refs, positions, marker, select, signal) {
    let selected = days.length - 1;
    const svg = svgEl("svg", { role: "group", tabindex: 0,
        "aria-label": `${host.getAttribute("aria-label")}。左右方向键切换查看日期` });
    host.append(svg);
    const left = 41, top = 16, bottom = 154, h = 187;
    let width = 320, cross;
    const x = (i) => left + (width - left - 12) * (days.length === 1 ? 0.5 : i / (days.length - 1));
    function cursor(index) {
        selected = index;
        if (cross) {
            cross.setAttribute("x1", x(index));
            cross.setAttribute("x2", x(index));
        }
        if (days[index]) svg.setAttribute("aria-description", days[index].date);
    }
    function draw() {
        width = Math.max(160, Math.floor(host.clientWidth));
        svg.setAttribute("viewBox", `0 0 ${width} ${h}`);
        svg.setAttribute("height", h);
        svg.replaceChildren();
        if (!days.length) return;
        const values = series.flatMap((s) => s.values);
        for (const r of refs) if (r) values.push(r.p10, r.median, r.p90);
        const scale = range(values);
        const y = (val) => bottom - (val - scale.min) * (bottom - top) / (scale.max - scale.min);
        refs.forEach((r, i) => {
            if (!r || !Number.isFinite(r.median)) return;
            const a = i ? (x(i - 1) + x(i)) / 2 : left;
            const b = i + 1 < days.length ? (x(i) + x(i + 1)) / 2 : width - 12;
            if (Number.isFinite(r.p10) && Number.isFinite(r.p90)) {
                svg.append(svgEl("rect", { x: a, y: y(r.p90), width: b-a, height: y(r.p10)-y(r.p90),
                    fill: "#dfefeb", class: "personal-band" }));
            }
            svg.append(svgEl("line", { x1: a, x2: b, y1: y(r.median), y2: y(r.median),
                stroke: "#63988c", "stroke-dasharray": "3 3" }));
        });
        function label(tx, ty, value, anchor) {
            const t = svgEl("text", { x: tx, y: ty, "text-anchor": anchor, class: "trend-axis" });
            t.textContent = value;
            svg.append(t);
        }
        for (const tick of scale.ticks) {
            svg.append(svgEl("line", { x1: left, x2: width-12, y1: y(tick), y2: y(tick), class: "trend-grid" }));
            label(left-7, y(tick)+4, fmt(tick), "end");
        }
        series.forEach((s) => svg.append(...pathFor(s.values, x, y, s.color, s.width, 1)));
        const first = series[0].values;
        first.forEach((v, i) => {
            if (!Number.isFinite(v)) return;
            const outside = ["high", "low"].includes(positions[i]);
            svg.append(svgEl("circle", { cx: x(i), cy: y(v), r: outside ? 3.5 : 2,
                fill: outside ? "#ac4c36" : series[0].color, class: outside ? "personal-outside" : "personal-point" }));
        });
        const markIndex = marker ? days.findIndex((d) => d.date === marker.date) : -1;
        if (markIndex >= 0) {
            svg.append(svgEl("line", { x1:x(markIndex), x2:x(markIndex), y1:top, y2:bottom,
                stroke:"#913a72", "stroke-dasharray":"5 3" }));
            svg.append(svgEl("circle", {cx:x(markIndex), cy:top, r:3.5, fill:"#913a72", class:"personal-marker"}));
        }
        label(left, h-6, days[0].date.slice(5), "start");
        if (days.length>1) label(width-12, h-6, days.at(-1).date.slice(5), "end");
        cross = svgEl("line", { y1:top, y2:bottom, class:"trend-cross" });
        svg.append(cross);
        cursor(selected);
    }
    const ro = new ResizeObserver(draw);
    ro.observe(host);
    signal.addEventListener("abort", () => ro.disconnect(), { once:true });
    svg.addEventListener("click", (event) => {
        const relative = (event.clientX - svg.getBoundingClientRect().left - left) / (width - left - 12);
        select(Math.max(0, Math.min(days.length-1, Math.round(relative*(days.length-1)))));
    });
    svg.addEventListener("keydown", (event) => {
        const next = { ArrowLeft:selected-1, ArrowRight:selected+1, Home:0, End:days.length-1 }[event.key];
        if (next !== undefined) { event.preventDefault(); select(Math.max(0, Math.min(days.length-1,next))); }
    });
    return cursor;
}

function metricPanel(data, key, title, unit, mode, select, signal) {
    const days = data.days;
    const info = data.metrics[key];
    const recent = info.recent;
    const section = el("section", "card personal-card");
    const head = el("div", "personal-heading");
    add(head, el("h2", "", title), el("span", "personal-unit", unit));
    const graph = el("div", "personal-plot");
    graph.setAttribute("aria-label", title);
    const points = days.map((d) => d.metrics[key]);
    const refs = points.map((p, i) => refFor(data, key, mode, p, days[i].date));
    const pos = points.map((p, i) => mode === "all" ? p.position : refs[i]?.position);
    const serials = [
        {values: points.map((p) => p.value), width:1.6, color:"#708a9c"},
        {values: points.map((p) => p.rolling), width:3, color:"#11796d"},
    ];
    const entries = [["line","每日值"], ["roll","7 日中位数"], ["band","P10–P90"], ["mid","参照中位数"], ["dot","超出参照"]];
    add(section, head, legend(entries), graph);
    const cursor = plot(graph, days, serials, refs, pos, data.event, select, signal);
    const detail = el("div", "personal-readout");
    section.append(detail);
    const labels = [
        ["近 7 日中位数", `${fmt(recent?.median)} ${unit} · ${shortWindow(recent)}`],
        ["与前 7 日相比", `${signed(info.week_delta)} ${unit} · ${weekLabel[info.week_state] || "覆盖不足"}（历史周波动 ${fmt(info.reference?.week_noise)} ${unit}）`],
        ["近 7 日高于 / 低于总体范围", Number.isFinite(info.reference?.p10) ? `${fmt(recent?.high)} / ${fmt(recent?.low)} 天` : "总体参照不足"],
    ];
    if (mode !== "all") {
        const period = data.reference_periods?.[mode];
        if (period) labels.push(["所选比较期", `${period.start} 至 ${period.end}`]);
        const m = recent?.matches?.[mode];
        labels.push(["可比日 · 分组差值 / 总体差值", `${fmt(m?.n)}/${fmt(recent?.n)} 天 · ${signed(m?.median_delta)} / ${signed(m?.overall_delta)} ${unit}`]);
    }
    section.append(factList(labels,"personal-facts"));
    const details = add(el("details","source-details"),el("summary","","逐日数据与窗口对照"));
    const ref = info.reference;
    if (ref?.start && ref?.end) details.append(el("p","",`总体参照 ${ref.start} 至 ${ref.end} · ${ref.n} 个有效日 · 中位数 ${fmt(ref.median)} · ${band(ref)} ${unit}`));
    const windows = [["近 7 日",recent],["前 7 日",info.previous],["标记前一周",info.event_before],["标记后最初四日",info.event_after]];
    details.append(table(["窗口","日期与覆盖","中位数","匹配日","分组差值","同批总体差值"],windows.filter(([,w])=>w).map(([l,w])=>{
        const match = w.matches?.[mode === "all" ? "summer" : mode];
        return [l,shortWindow(w),fmt(w.median),fmt(match?.n),signed(match?.median_delta),signed(match?.overall_delta)];
    }),title+"窗口对照"));
    const prior = data.prior_year?.[key];
    if (prior?.n) details.append(el("p","",`历史月份参考 ${prior.start} 至 ${prior.end} · ${prior.n} 天 · 中位数 ${fmt(prior.median)} ${unit}`));
    details.append(table(["日期","观测","7 日中位","参照中位","P10–P90","来源"],points.map((p,i)=>
        [days[i].date,fmt(p.value),fmt(p.rolling),fmt(refs[i]?.median),band(refs[i]),sourceLabel[p.source?.split(".")[0]] || p.source || "—"]),title+"逐日数据"));
    section.append(details);
    function inspect(i) {
        cursor(i);
        const point = points[i], r = refs[i];
        if (!point) return;
        const parts = [days[i].date, `${fmt(point.value)} ${unit}`, `7 日中位 ${fmt(point.rolling)}`];
        if (Number.isFinite(r?.median)) parts.push(`参照中位 ${fmt(r.median)}（${band(r)}）`);
        if (pos[i]) parts.push(positionLabel[pos[i]]);
        if (!Number.isFinite(point.value)) parts.push("当日暂无有效观测");
        if (point.source) parts.push(sourceLabel[point.source.split(".")[0]] || point.source);
        if (point.stale) parts.push("最近更新失败，保留已知读数");
        if (mode !== "all") {
            parts.push(`历史同组 ${fmt(r?.n)} 天 / ${fmt(r?.weeks)} 周`);
            if (!Number.isFinite(r?.median)) parts.push(point.match_state === "incomplete_exercise" ? "运动覆盖不足" : "可比历史不足");
            if (Number.isFinite(r?.run_km_median)) parts.push(`组内背景日跑量中位 ${fmt(r.run_km_median)} 公里`);
        }
        parts.push(`运动背景日 ${point.background_date || "—"} · 跑步 ${fmt(point.background_run_km)} 公里 · 其他运动 ${fmt(point.background_other_minutes)} 分钟`);
        if (point.background_missing_dates?.length) parts.push(`运动缺测 ${point.background_missing_dates.length} 日（${point.background_missing_dates[0]} 至 ${point.background_missing_dates.at(-1)} 之间）`);
        detail.textContent = parts.join(" · ");
    }
    return {section,inspect};
}

function exercisePanel(data, select, signal) {
    const section = el("section","card personal-card");
    const graph = el("div","personal-plot");
    graph.setAttribute("aria-label", "已记录跑量");
    add(section, el("h2","","运动背景"), legend([["line","每日跑量（公里）"],["roll","近 28 日平均周跑量（公里/周）"]]),graph);
    const series = [
        {values:data.days.map((d)=>d.exercise?.run_km),color:"#708a9c",width:1.6},
        {values:data.days.map((d)=>d.exercise?.weekly_km),color:"#11796d",width:3},
    ];
    const cursor = plot(graph,data.days,series,[],[],data.event,select,signal);
    const readout = el("p","personal-readout");
    section.append(readout);
    function inspect(i) {
        cursor(i);
        const d = data.days[i], e = d.exercise || {};
        readout.textContent = `${d.date} · 跑步 ${fmt(e.run_km)} 公里 · 近 7 日 ${fmt(e.week_km)} 公里 · 近 28 日平均每周 ${fmt(e.weekly_km)} 公里 · 其他运动 ${fmt(e.other_minutes)} 分钟 · 步数 ${fmt(e.steps)}${e.complete ? "" : " · 当日运动覆盖不足"}`;
    }
    return {section,inspect};
}

export function personalTrendView(data, days, change, signal) {
    const shell = el("div","personal-view");
    const controls = el("div","personal-controls toolbar");
    const input = el("input"); input.type="date"; input.value=data.window.end; input.max=data.today;
    if (data.display_start) input.min=data.display_start;
    input.addEventListener("change",()=>{if(input.value && input.validity.valid) change(input.value,days);});
    const period = el("select");
    period.setAttribute("aria-label", "范围");
    for (const n of [30,90]) period.add(new Option(`近 ${n} 日`,String(n),false,days===n));
    period.addEventListener("change",()=>change(input.value,Number(period.value)));
    add(controls,add(el("label","","截止日期 "),input),add(el("label","","范围 "),period));
    const summary = el("section","card personal-summary");
    add(summary,el("h2","","近期观察"),el("p","personal-caption",`${data.window.start} 至 ${data.window.end} · ${data.window.days} 个自然日`));
    for (const line of data.summary || []) summary.append(el("p","",line));
    if (data.event) summary.append(el("p","personal-caption",`时间标记 · ${data.event.date} · ${data.event.label}`));
    add(shell,controls,summary);
    if (packLabel[data.baseline_state]) shell.append(el("p","notice",packLabel[data.baseline_state]));
    if (!data.days.length) { shell.append(el("p","empty-state","此范围暂无可见观测。")); return shell; }
    const mode = el("select");
    mode.setAttribute("aria-label", "比较方式");
    mode.add(new Option("全部参照日","all")); mode.add(new Option("相似跑量背景 · 夏季","summer"));
    if (Object.values(data.metrics).some((m)=>m.recent?.matches?.extended)) mode.add(new Option("相似跑量背景 · 扩展历史期","extended"));
    controls.append(add(el("label","","比较方式 "),mode));
    const picker = el("select");
    picker.setAttribute("aria-label", "查看日值");
    data.days.forEach((d)=>picker.add(new Option(d.date,d.date)));
    controls.append(add(el("label","","查看日值 "),picker));
    const charts = el("div","personal-charts");
    shell.append(charts);
    let panels, selected = data.days.length-1, drawing;
    const abortDrawing = () => drawing?.abort();
    signal.addEventListener("abort",abortDrawing,{once:true});
    function inspect(i) {
        selected=i;
        picker.selectedIndex=i;
        for (const p of panels) p.inspect(i);
    }
    function draw() {
        abortDrawing();
        drawing = new AbortController();
        panels = METRICS.map(([key,title,unit])=>metricPanel(data,key,title,unit,mode.value,inspect,drawing.signal));
        panels.push(exercisePanel(data,inspect,drawing.signal));
        charts.replaceChildren(...panels.map((p)=>p.section));
        inspect(selected);
    }
    picker.addEventListener("change",()=>inspect(picker.selectedIndex));
    mode.addEventListener("change",draw);
    draw();
    return shell;
}
