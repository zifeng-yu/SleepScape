/* Presentation metadata comes from the server registry; this module owns no metric list. */
const registry = new Map();
const MAX_SERIES = 80;
const MAX_ID_LENGTH = 220;
const validID = value => typeof value === "string" && value.length <= MAX_ID_LENGTH && /^[a-z0-9_:-]+$/.test(value);
const word = (value, max) => typeof value === "string" && value.length <= max &&
    !/[<>\u0000-\u001f\u007f]/.test(value);

function configureMetrics(payload) {
    const values = Array.isArray(payload?.items) ? payload.items : [];
    const next = new Map();
    for (const item of values.slice(0, 32)) {
        if (!item || typeof item !== "object" ||
            !/^[a-z][a-z0-9_]{0,39}$/.test(item.id || "") ||
            !word(item.label, 40) || !word(item.unit, 16) ||
            !["garmin", "environment"].includes(item.source) ||
            !/^#[0-9a-fA-F]{6}$/.test(item.color || "")) continue;
        const axis = {};
        for (const key of ["min", "max"])
            if (Number.isFinite(item.axis?.[key])) axis[key] = item.axis[key];
        next.set(item.id, {
            id: item.id, label: item.label, unit: item.unit, source: item.source,
            color: item.color, default_visible: item.default_visible === true,
            precision: Number.isInteger(item.precision) && item.precision >= 0 && item.precision <= 3
                ? item.precision : 1,
            aggregation: item.aggregation === "minute" ? "minute" : "sample",
            series_types: Array.isArray(item.series_types)
                ? item.series_types.filter((value) => /^[a-z_]{1,30}$/.test(value)).slice(0, 8) : [],
            axis,
        });
    }
    if (!next.size) throw new Error("METRIC_REGISTRY_UNAVAILABLE");
    registry.clear();
    for (const [key, value] of next) registry.set(key, Object.freeze(value));
}
function metricInfo(id) { return registry.get(id); }
function metricItems() { return [...registry.values()]; }
function validSeriesID(value, allowGroup = false) {
    if (!validID(value)) return false;
    const parts = value.split(":"), [metric, type] = parts;
    const item = registry.get(metric);
    if (!item || !/^[a-z_]{1,30}$/.test(type || "") ||
        (item.series_types.length && !item.series_types.includes(type))) return false;
    if (allowGroup && item.source === "environment" && parts.length === 2)
        return item.series_types.includes(type);
    return item.source === "environment"
        ? parts.length === 4 && /^source-[a-f0-9]{24}$/.test(parts[2]) && /^boot-[a-f0-9]{24}$/.test(parts[3])
        : parts.length === 2;
}
function defaultVisible(series) {
    return typeof series.default_visible === "boolean"
        ? series.default_visible : registry.get(series.metric)?.default_visible === true;
}
function validPreferenceID(value) { return validSeriesID(value, true); }
function readPreferences(raw, metricsLoaded) {
    // Allow one separator per ID. Recheck against the registry once it arrives.
    const bounded = (raw || "").slice(0, MAX_SERIES * (MAX_ID_LENGTH + 1));
    return new Set(bounded.split(",", MAX_SERIES).filter(metricsLoaded ? validPreferenceID : validID));
}
function metricColor(id) { return registry.get(id)?.color || "#8b9ca5"; }
function metricLabel(id) { return registry.get(id)?.label || "未知指标"; }
function registeredSeries(values) {
    return (Array.isArray(values) ? values : []).filter((item) =>
        item && validSeriesID(item.id) && registry.has(item.metric) && item.id.split(":")[0] === item.metric,
    ).slice(0, MAX_SERIES);
}

export { configureMetrics, metricInfo, metricItems, readPreferences, validPreferenceID, defaultVisible,
    metricColor, metricLabel, registeredSeries };
