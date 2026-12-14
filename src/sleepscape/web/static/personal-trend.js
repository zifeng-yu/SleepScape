/* Read-only presentation. Comparisons, window boundaries and coverage come from the API. */
import { el, add, factList } from "./dom.js";
import { numericText, signedNumericText as signed } from "./format.js";
import { trendOverview } from "./trend-overview.js";
import { thyroidPanel } from "./thyroid-panel.js";

const METRICS = [
    ["sleep_avg_hr", "睡眠平均心率", "次/分"],
    ["resting_hr", "静息心率", "次/分"],
    ["hrv_ms", "夜间 HRV", "毫秒"],
    ["stress", "全天压力", "分"],
];
const fmt = (value) => numericText(value, 1);
const band = (r) => Number.isFinite(r?.p10) && Number.isFinite(r?.p90)
    ? `${fmt(r.p10)}–${fmt(r.p90)}` : "范围不足";
const positionLabel = { high: "高于参照", low: "低于参照", within: "参照范围内" };
const weekLabel = { within: "在历史周波动内", toward: "靠近历史中位数", away: "远离历史中位数",
    crossed: "跨过历史中位数", unchanged: "持平" };
const sourceLabel = {
    sleep: "Garmin 睡眠详情", sleep_summaries: "Garmin 睡眠摘要", hrv: "Garmin 夜间 HRV",
    hrv_summaries: "Garmin HRV 摘要", daily: "Garmin 逐日详情", heart_rate: "Garmin 心率摘要",
    daily_summaries: "Garmin 日摘要", stress: "Garmin 压力摘要",
};
const packLabel = {
    not_initialized: "本机历史基线尚未导入。已采入的每日值仍可查看。",
    not_imported: "尚无启用的个人统计包。导入基线后可查看参照范围。",
    missing_non_running: "当前统计包缺少未跑步日基准。请导入按新口径生成的统计包。",
    incompatible: "当前统计包无法用于比较。请核对统计包版本。",
};

function shortWindow(w) {
    return w?.expected ? `${w.start} 至 ${w.end} · ${w.n}/${w.expected} 天` : "尚未进入窗口";
}

function weeklyComparison(info, unit) {
    const delta = Number.isFinite(info.week_delta) ? `${signed(info.week_delta)} ${unit} · ` : "";
    if (info.week_reason === "recent_coverage" || info.previous.n < 7 || info.recent.n < 7) {
        return `${delta}两周观测未满（前周 ${info.previous.n}/7 天，近周 ${info.recent.n}/7 天）`;
    }
    if (info.week_reason === "history_coverage" || !Number.isFinite(info.reference?.week_noise)) {
        return `${delta}两周观测齐全，历史周波动样本不足`;
    }
    return `${delta}${weekLabel[info.week_state] || "暂无比较"}（历史周波动 ${fmt(info.reference.week_noise)} ${unit}）`;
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

function metricDetails(data, key, title, unit) {
    const days = data.days;
    const info = data.metrics[key];
    const recent = info.recent;
    const section = el("details", "personal-card");
    const points = days.map(day => day.metrics[key]);
    const refs = days.map(day => day.date > info.reference.end ? info.reference : null);
    section.append(el("summary", "", title + "（" + unit + "）"));
    const detail = el("div", "personal-readout");
    section.append(detail);
    const labels = [
        ["近 7 日中位数", `${fmt(recent?.median)} ${unit} · ${shortWindow(recent)}`],
        ["与前 7 日相比", weeklyComparison(info,unit)],
        ["近 7 日高于 / 低于未跑步日范围", Number.isFinite(info.reference?.p10) ? `${fmt(recent?.high)} / ${fmt(recent?.low)} 天` : "未跑步日参照不足"],
    ];
    section.append(factList(labels,"personal-facts"));
    const ref = info.reference;
    if (ref?.start && ref?.end) section.append(el("p","",`未跑步日参照截至 ${ref.end} · ${ref.first_valid ? `有效日期 ${ref.first_valid} 至 ${ref.last_valid} · ` : ""}${ref.n} 个有效日 · 中位数 ${fmt(ref.median)} · ${band(ref)} ${unit}`));
    const windows = [["近 7 日",recent],["前 7 日",info.previous],["标记前一周",info.event_before],["标记后最初四日",info.event_after]];
    section.append(table(["窗口","日期与覆盖","中位数"],windows.filter(([,w])=>w).map(([l,w])=>
        [l,shortWindow(w),fmt(w.median)]),title+"窗口对照"));
    section.append(table(["日期","观测","7 日中位","参照中位","P10–P90","来源"],points.map((p,i)=>
        [days[i].date,fmt(p.value),fmt(p.rolling),fmt(refs[i]?.median),band(refs[i]),sourceLabel[p.source?.split(".")[0]] || p.source || "—"]),title+"逐日数据"));
    function inspect(i) {
        const point = points[i], r = refs[i];
        if (!point) {
            detail.textContent = "所选日期在详情窗口外，可在综合趋势查看标记前后的日值。";
            return;
        }
        const parts = [days[i].date, `${fmt(point.value)} ${unit}`, `7 日中位 ${fmt(point.rolling)}`];
        if (Number.isFinite(r?.median)) parts.push(`参照中位 ${fmt(r.median)}（${band(r)}）`);
        if (point.position) parts.push(positionLabel[point.position]);
        if (!Number.isFinite(point.value)) parts.push("当日暂无有效观测");
        if (point.source) parts.push(sourceLabel[point.source.split(".")[0]] || point.source);
        if (point.stale) parts.push("最近更新失败，保留已知读数");
        detail.textContent = parts.join(" · ");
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
    const summary = el("section","personal-summary");
    add(summary,el("h2","","逐日数据与窗口对照"),el("p","personal-caption",`${data.window.start} 至 ${data.window.end} · ${data.window.days} 个自然日`));
    for (const line of data.summary || []) summary.append(el("p","",line));
    summary.append(el("p","personal-caption","以下各项包含全部有效日，不受跑步筛选影响。"));
    shell.append(controls);
    if (packLabel[data.baseline_state]) shell.append(el("p","notice",packLabel[data.baseline_state]));
    if (!data.days.length) { shell.append(el("p","empty-state","此范围暂无可见观测。")); return shell; }
    const picker = el("select");
    picker.setAttribute("aria-label", "查看日值");
    const observations = new Map([...(data.event_days ?? []), ...data.days].map(day => [day.date, day]));
    for (const date of [...observations.keys()].sort()) picker.add(new Option(date,date));
    const daily = add(el("label","thyroid-picker","查看日值 "),picker);
    const more = add(el("details","card personal-more"), el("summary","","历史对照与逐日数据"));
    function inspect(date) {
        picker.value = date;
        overview.inspect(observations.get(date));
        thyroid.inspect(date);
        const index = data.days.findIndex(day => day.date === date);
        for (const panel of panels) panel.inspect(index);
    }
    const overview = trendOverview(data, METRICS, inspect, signal);
    const panels = METRICS.map(metric => metricDetails(data, ...metric));
    const thyroid = thyroidPanel(data, signal, inspect);
    if (thyroid.latestTest) overview.section.prepend(daily);
    else thyroid.header.append(daily);
    summary.append(...panels.map(panel => panel.section));
    add(more, overview.section, summary);
    add(shell, thyroid.section, more);
    picker.addEventListener("change", () => inspect(picker.value));
    inspect(thyroid.latestTest ?? data.days.at(-1).date);
    return shell;
}
