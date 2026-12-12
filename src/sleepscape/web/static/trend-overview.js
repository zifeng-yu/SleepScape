/* Compact, aligned date tracks. Window statistics and eligibility come from the API. */
import { add, button, el, svgEl } from "./dom.js";
import { numericText } from "./format.js";
import { axisLabel, range } from "./trend-chart.js";

const fmt = (value) => numericText(value, 1);
const short = (date) => date.slice(5).replace("-", "/");
const position = { high: "偏高", low: "偏低", within: "范围内" };
const LEFT = 42, RIGHT = 12, TOP = 9, BOTTOM = 72;

function dateSpan(window) {
    return window?.expected ? `${short(window.start)}–${short(window.end)}` : "尚未开始";
}

function coverage(window, filtered) {
    if (!window?.expected) return "尚未开始";
    const sample = filtered ? window.non_running : window;
    const parts = [`${sample.n}/${window.expected} 天`];
    const missing = window.expected - window.n - (window.outside_display || 0);
    if (window.outside_display) parts.push(`展示范围外 ${window.outside_display}`);
    if (missing) parts.push(`缺测 ${missing}`);
    if (sample.excluded_running) parts.push(`跑步 ${sample.excluded_running}`);
    if (sample.unknown_background) parts.push(`背景未知 ${sample.unknown_background}`);
    return parts.join(" · ");
}

function exerciseText(point) {
    const km = point?.background_run_km;
    if (!Number.isFinite(km)) return "跑步记录未知";
    return km === 0 ? "未跑步" : `跑步 ${numericText(km, 2)} km`;
}

function dayValue(day, key, filtered, today) {
    const point = day.metrics[key];
    if (key === "stress" && day.date === today) return "全天未结束";
    if (!Number.isFinite(point.value)) return "缺测";
    const labels = [fmt(point.value), position[point.position] || "无参照"];
    if (filtered && point.background_run_km !== 0) labels.push("已排除");
    if (point.stale) labels.push("旧值");
    return labels.join(" · ");
}

function drawLane(svg, width, days, key, reference, periods, eventDate, labDates, filtered) {
    const points = days.map(day => day.metrics[key]);
    const right = width - RIGHT;
    const step = (right - LEFT) / Math.max(days.length - 1, 1);
    const x = i => days.length === 1 ? (LEFT + right) / 2 : LEFT + step * i;
    const bandStart = days.findIndex(day => day.date > reference?.end);
    const hasBand = bandStart >= 0 && Number.isFinite(reference.p10) && Number.isFinite(reference.p90);
    const values = points.map(point => point.value);
    if (hasBand) values.push(reference.p10, reference.p90);
    const scale = range(values);
    const y = value => BOTTOM - (value - scale.min) * (BOTTOM - TOP) / (scale.max - scale.min);
    svg.setAttribute("viewBox", `0 0 ${width} 98`);
    svg.replaceChildren();
    if (hasBand) {
        const left = bandStart ? x(bandStart) - step / 2 : LEFT;
        svg.append(svgEl("rect", { class:"overview-band", x:left, y:y(reference.p90),
            width:right-left, height:y(reference.p10)-y(reference.p90) }));
    }
    if (values.some(Number.isFinite)) {
        const ticks = hasBand && y(reference.p10) - y(reference.p90) > 17
            ? [reference.p10, reference.p90] : scale.ticks;
        let lastY = Infinity;
        for (const tick of ticks) {
            if (lastY - y(tick) < 17) continue;
            svg.append(axisLabel(fmt(tick), LEFT - 7, y(tick) + 4, "end"));
            lastY = y(tick);
        }
    }
    const steps = Math.min(6, days.length - 1, Math.max(1, Math.floor((right - LEFT) / 88)));
    for (let n = 0; n <= steps; n++) {
        const i = steps ? Math.round(n * (days.length - 1) / steps) : 0;
        const anchor = !steps ? "middle" : n === 0 ? "start" : n === steps ? "end" : "middle";
        svg.append(svgEl("line", {x1:x(i), x2:x(i), y1:TOP, y2:BOTTOM, class:"trend-grid"}),
            axisLabel(short(days[i].date), x(i), 93, anchor));
    }
    days.forEach(({date}, i) => {
        if (date === eventDate) svg.append(svgEl("line", {
            x1:x(i), x2:x(i), y1:TOP - 3, y2:BOTTOM + 2, class:"overview-event",
        }));
        if (labDates.has(date)) {
            const marker = svgEl("rect", {x:x(i) - 3, y:1, width:6, height:6, class:"overview-lab"});
            marker.append(add(svgEl("title"), `${date} 甲功检查`));
            svg.append(marker);
        }
    });
    for (const window of periods) {
        const value = filtered ? window?.non_running?.median : window?.median;
        if (!Number.isFinite(value)) continue;
        const start = days.findIndex(day => day.date >= window.start && day.date <= window.end);
        if (start < 0) continue;
        const end = days.findLastIndex(day => day.date <= window.end);
        svg.append(svgEl("line", {class:"overview-median",
            x1:x(start), x2:x(end), y1:y(value), y2:y(value)}));
    }
    const cursor = svgEl("line", {y1:TOP - 2, y2:BOTTOM + 3, class:"overview-cursor"});
    svg.append(cursor);
    const dots = points.map((point, i) => {
        if (!Number.isFinite(point.value)) return null;
        const dot = svgEl("circle", {cx:x(i), cy:y(point.value), r:3, class:"overview-point"});
        dot.classList.toggle("excluded", filtered && point.background_run_km !== 0);
        svg.append(dot);
        return dot;
    });
    return index => {
        cursor.style.display = index < 0 ? "none" : "";
        cursor.setAttribute("x1", x(index));
        cursor.setAttribute("x2", x(index));
        dots.forEach((dot,i) => {
            dot?.classList.toggle("selected", i === index);
            dot?.setAttribute("r", i === index ? 4.5 : 3);
        });
    };
}

export function trendOverview(data, metrics, select, signal) {
    const section = el("section", "card trend-overview");
    const heading = el("div", "overview-heading");
    const controls = el("div", "overview-controls");
    const weeks = button("相邻两周", () => show(false));
    const event = button("标记前后", () => show(true));
    const hasEvent = data.event && data.event_days?.length;
    if (hasEvent) controls.append(add(el("div", "segmented"), weeks, event));
    const filter = el("input");
    filter.type = "checkbox";
    controls.append(add(el("label", "overview-filter"), filter, "仅比较未跑步日"));
    add(heading, el("h2", "", "综合趋势"), controls);
    const intervals = el("div", "overview-intervals");
    const legend = el("div", "personal-legend");
    const readout = el("p", "overview-readout");
    readout.setAttribute("aria-live", "polite");
    const tracks = el("div", "overview-tracks");
    const note = el("p", "personal-caption");
    add(section, heading, intervals, legend, readout, tracks, note);
    const labDates = new Set((data.thyroid?.samples ?? []).map(sample => sample.date));
    const first = metrics.map(([key]) => data.metrics[key].previous.start).sort()[0];
    const weeklyDays = data.days.filter(day => day.date >= first);
    let days = weeklyDays;
    let selected = days.at(-1);
    let eventMode = false;
    let width = 0;

    const lanes = metrics.map(([key,title,unit]) => {
        const row = el("div", "overview-lane");
        const label = add(el("h3"), title, el("span", "personal-unit", unit));
        const change = el("strong", "overview-change");
        const daily = el("span", "overview-value");
        const counts = el("p", "overview-coverage");
        const svg = svgEl("svg", {tabindex:0, role:"group",
            "aria-label":`${title}（${unit}），左右方向键查看日期`});
        add(row, add(el("div", "overview-lane-head"), label, change, daily),
            counts, add(el("div","overview-plot"), svg));
        tracks.append(row);
        svg.addEventListener("click", e => {
            const rect = svg.getBoundingClientRect();
            const offset = (e.clientX - rect.left) * width / rect.width - LEFT;
            const index = Math.round(offset * (days.length - 1) / (width - LEFT - RIGHT));
            select(days[Math.max(0, Math.min(days.length-1,index))].date);
        });
        svg.addEventListener("keydown", e => {
            const i = days.findIndex(day => day.date === selected.date);
            const next = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:days.length-1}[e.key];
            if (next === undefined) return;
            e.preventDefault();
            select(days[Math.max(0, Math.min(days.length-1,next))].date);
        });
        return {key, change, daily, counts, svg};
    });
    function inspect(day) {
        selected = day;
        const index = days.findIndex(d => d.date === day.date);
        const details = [day.date, index < 0 ? "图外日期" : "",
            `前日${exerciseText(day.metrics.sleep_avg_hr)}`,
            day.date === data.today ? "当日未结束" : `当日${exerciseText(day.metrics.stress)}`,
            day.date === data.event?.date ? data.event.label : "",
            labDates.has(day.date) ? "甲功检查" : ""];
        readout.textContent = details.filter(Boolean).join(" · ");
        for (const lane of lanes) {
            lane.cursor?.(index);
            lane.daily.textContent = dayValue(day, lane.key, filter.checked, data.today);
            lane.svg.setAttribute("aria-description", `${day.date}，${lane.daily.textContent}`);
        }
    }
    function draw() {
        for (const lane of lanes) {
            lane.cursor = drawLane(lane.svg, width, days, lane.key, data.metrics[lane.key].reference,
                lane.periods, data.event?.date, labDates, filter.checked);
        }
        inspect(selected);
    }
    function show(useEvent) {
        eventMode = useEvent;
        weeks.setAttribute("aria-pressed", String(!useEvent));
        event.setAttribute("aria-pressed", String(useEvent));
        days = useEvent ? data.event_days : weeklyDays;
        const periods = info => useEvent ? [info.event_before, info.event_after] : [info.previous, info.recent];
        filter.disabled = lanes.some(({key}) => periods(data.metrics[key]).some(w => !w?.non_running));
        if (filter.disabled) filter.checked = false;
        const spans = info => periods(info).map(dateSpan).join(" → ");
        const main = spans(data.metrics.sleep_avg_hr);
        const stress = spans(data.metrics.stress);
        intervals.textContent = stress === main ? main : `心率和 HRV ${main}　压力 ${stress}`;
        legend.replaceChildren(el("span","key-daily","日值"), el("span","key-roll","两段中位数"),
            el("span","key-band","历史未跑步日中间 80%"));
        if (data.event) legend.append(el("span","key-event",`${short(data.event.date)} ${data.event.label}`));
        if (days.some(d => labDates.has(d.date))) legend.append(el("span","key-lab","甲功检查"));
        for (const lane of lanes) {
            lane.periods = periods(data.metrics[lane.key]);
            const samples = lane.periods.map(w => filter.checked ? w?.non_running : w);
            const pair = samples.map(s => fmt(s?.median));
            const comparable = samples.every(s => Number.isFinite(s?.median));
            lane.change.textContent = comparable ? pair.join(" → ") : `前 ${pair[0]} · 后 ${pair[1]}`;
            lane.counts.textContent = lane.periods.map((w,i) =>
                `${i ? "后" : "前"} ${coverage(w,filter.checked)}`).join("　");
        }
        const minimum = useEvent ? "标记日不参与比较，前 7 日和后 4 日各需至少 3 天。" : "相邻两周各需至少 4 天。";
        note.textContent = minimum + "心率和 HRV 按前一天、压力按当天筛选。"
            + (filter.checked ? "淡色点为排除的跑步或背景未知日。" : "")
            + "仅供观察时间关联，不能据此判断病因或疗效。";
        if (!days.some(d => d.date === selected.date)) select(days.at(-1).date);
        if (width) draw();
    }
    filter.addEventListener("change", () => show(eventMode));
    show(false);
    const observer = new ResizeObserver(() => {
        const next = tracks.clientWidth;
        if (next > LEFT + RIGHT && next !== width) {
            width = next;
            draw();
        }
    });
    observer.observe(tracks);
    signal.addEventListener("abort", () => observer.disconnect(), {once:true});
    return {section,inspect};
}
