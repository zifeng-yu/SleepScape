/* Pure presentation helpers. Time conversion always has an explicit timezone. */
import { metricLabel } from "./metrics.js";
export const asObject = (value) =>
    value && typeof value === "object" && !Array.isArray(value) ? value : {};
export const knownLabel = (table, value, fallback = "未知") =>
    typeof value === "string" && Object.hasOwn(table, value) ? table[value] : fallback;
export const validCount = (value, max = Number.MAX_SAFE_INTEGER) =>
    Number.isSafeInteger(value) && value >= 0 && value <= max;

const number = (value) => typeof value === "number" && Number.isFinite(value);
const text = (value, fallback = "—") =>
    value === null || value === undefined || value === ""
        ? fallback
        : String(value);
const STATE_NAMES = {
    available: "已记录",
    missing: "未记录",
    stale: "旧值保留",
    pending: "暂未就绪",
    invalid: "需核对",
    unavailable: "暂不可用",
    failed: "请求失败",
    ok: "正常",
    empty: "无记录",
    partial: "部分完成",
    completed: "已完成",
    running: "采集中",
    interrupted: "已中断",
    unknown: "未知",
    not_configured: "未配置",
};
const REASONS = {
    insufficient_baseline: "近30日有效记录不足",
    incomplete_baseline: "近30日有效记录不足",
    baseline_incomplete: "近30日有效记录不足",
    zero_baseline: "基线为零，无法计算变化",
    baseline_zero: "基线为零，无法计算变化",
    target_missing: "目标日负荷缺失",
    target_load_missing: "目标日负荷缺失",
    missing_training_load: "部分活动未提供负荷",
    activity_day_not_finished: "当天活动尚未结束，全天负荷未统计",
    activity_scope_incomplete: "活动记录尚未收集完整",
    partial_activity_load: "部分运动缺少训练负荷，暂不计算全天总量",
    no_recorded_activity: "已完成当日查询，未记录运动",
    daily_summary_missing: "缺少当日汇总，暂不能确认是否无运动",
    source_unavailable: "来源未提供此字段",
    latest_request_failed: "最近请求失败，保留旧记录",
    current_day_provisional: "本次观测仍标记为暂定",
    end_at_derived: "结束时间由已记录经过时长计算",
    stored_observations: "已有本地观测记录",
    not_collected: "尚未采集",
    requires_source_intervals: "来源尚未提供分期起止区间",
    environment_view_not_implemented: "环境看板尚未接入",
    stored_source_intervals: "已有来源提供的真实分期区间",
    sleep_stage_timeline_unavailable: "未提供分期时间线",
    sample_series_unavailable: "原生时间序列不可用",
    negative_or_sentinel: "无效读数已保留为缺失",
    source_not_plottable: "来源标记该序列不宜绘图",
    collection_not_recent: "最近采集需要更新",
    sleep_summary_minute_rounding_consistent:
        "阶段按分钟汇总，与秒级总量存在精度差异",
    activity_source_date_differs_from_configured_date:
        "活动源日期与当前时区日期不同",
    activity_source_date_unavailable: "活动源日期缺失，采用配置时区",
    no_sleep_record: "该日尚无睡眠记录",
    no_records: "尚无记录",
    request_failed: "最近请求失败",
    retry_after_deferred: "服务限流，等待下次尝试",
};
const reason = (code) => REASONS[code] || text(code, "来源尚未提供记录");
const seriesLabel = (series, includeSource = true) => {
    const typeLabel = { hourly_average: "小时均值", minute_mean: "分钟均值", minute_peak: "1秒峰值" }[series.series_type];
    const base = `${metricLabel(series.metric)}${typeLabel ? ` · ${typeLabel}` : ""}`;
    if (!includeSource || series.source !== "environment") return base;
    const ref = (value) => /^(source|boot)-[a-f0-9]{24}$/.test(value || "") ? value.slice(-8) : "未知";
    return `${base} · 配置${ref(series.source_ref)} / 启动${ref(series.boot_ref)}`;
};
const stateName = (value) => STATE_NAMES[value] || text(value, "未知");
const STAGE_COLORS = {
    deep: "#8674b4",
    light: "#b8a7d7",
    rem: "#d9d0ea",
    awake: "#e7cbb6",
    unmeasurable: "#dbe2e6",
};
function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return false;
    const instant = new Date(`${value}T12:00:00Z`);
    return (
        Number.isFinite(+instant) &&
        instant.toISOString().slice(0, 10) === value
    );
}
export const validTaskDate = (value) => typeof value === "string" && value.startsWith("20") && validDate(value);
export const validTaskTime = (value) => typeof value === "string" && value.length <= 40 &&
    /^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value) &&
    Number.isFinite(Date.parse(value));

function shiftDate(value, days) {
    const d = new Date(`${value}T12:00:00Z`);
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
}
export function offsetClock(seconds) {
    const day = Math.floor(seconds / 86400);
    const minute = Math.floor((seconds - day * 86400) / 60);
    const hours = String(Math.floor(minute / 60)).padStart(2, "0");
    const minutes = String(minute % 60).padStart(2, "0");
    const prefix = day === -1 ? "前日 " : day < -1 ? `前${-day}日 ` : "";
    return `${prefix}${hours}:${minutes}`;
}

function duration(seconds) {
    if (!number(seconds)) return "未记录";
    const minutes = Math.floor(seconds / 60),
        hours = Math.floor(minutes / 60);
    return hours
        ? `${hours}小时${minutes % 60 ? ` ${minutes % 60}分` : ""}`
        : `${minutes}分`;
}
const numberFormats = new Map();
function numericText(value, digits = 0) {
    if (!number(value)) return "—";
    if (!numberFormats.has(digits))
        numberFormats.set(digits, new Intl.NumberFormat("zh-CN", { maximumFractionDigits: digits }));
    return numberFormats.get(digits).format(value);
}

// Tiny observations must stay distinguishable from a true zero.
export function evidenceNumber(value) {
    if (!number(value)) return "未知";
    if (value !== 0 && Math.abs(value) < 0.01) return value > 0 ? "<0.01" : ">-0.01";
    return numericText(value, 2);
}

export function signedNumericText(value, digits = 1) {
    return (number(value) && value > 0 ? "+" : "") + numericText(value, digits);
}

export function createTimeFormatter(timezone) {
    const clock = { timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
    const short = { ...clock, month: "2-digit", day: "2-digit" };
    const full = { ...short, year: "numeric", second: "2-digit" };
    const partsFormat = new Intl.DateTimeFormat("en-CA", full);
    const clockFormat = new Intl.DateTimeFormat("zh-CN", clock);
    const shortFormat = new Intl.DateTimeFormat("zh-CN", short);
    const fullFormat = new Intl.DateTimeFormat("zh-CN", full);
    function parts(instant) {
        return Object.fromEntries(
            partsFormat.formatToParts(new Date(instant)).map((p) => [p.type, p.value]),
        );
    }
    function localInput(instant) {
        const p = parts(instant);
        return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
    }
    function localToUTC(value) {
        if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return NaN;
        const wall = Date.parse(`${value}:00Z`);
        if (!Number.isFinite(wall)) return NaN;
        let guess = wall;
        for (let i = 0; i < 3; i++) {
            const p = parts(guess);
            const observed = Date.parse(
                `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}Z`,
            );
            guess += wall - observed;
        }
        return localInput(guess) === value ? guess : NaN;
    }
    function render(value, formatter) {
        if (!value || !Number.isFinite(Date.parse(value))) return "—";
        return formatter.format(new Date(value));
    }
    const dateTime = (value, withSeconds = false) => render(value, withSeconds ? fullFormat : shortFormat);
    const clockTime = (value) => render(value, clockFormat);
    return { timezone, localInput, localToUTC, dateTime, clockTime };
}

export const shanghaiTime = createTimeFormatter("Asia/Shanghai");

export {
    number,
    text,
    STATE_NAMES,
    reason,
    stateName,
    seriesLabel,
    STAGE_COLORS,
    validDate,
    shiftDate,
    duration,
    numericText,
};
