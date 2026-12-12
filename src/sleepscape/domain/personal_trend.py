"""Personal Garmin reference distributions and descriptive comparisons."""

import hashlib
import math
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import cache
from statistics import median

from sleepscape.domain.calendar import dates as calendar_dates
from sleepscape.domain.dashboard_dates import visible_start
from sleepscape.json_codec import canonical_json

METRICS = ("sleep_avg_hr", "resting_hr", "hrv_ms", "stress")
LABELS = dict(zip(METRICS, ("睡眠平均心率", "静息心率", "夜间 HRV", "全天压力"), strict=True))
SUMMER = (date(2026, 6, 1), date(2026, 8, 31))
HISTORY_THROUGH = date(2026, 9, 30)
EXTENDED = (date(2025, 9, 1), date(2026, 5, 31))
PRIOR_YEAR = (date(2025, 11, 1), date(2025, 11, 30))
DAY = timedelta(days=1)
ALGORITHM = "personal-range-2"
SOURCE = "garmin-daily-observations-1"
MIN_GROUP_BAND_DAYS = 30
MIN_WEEK_WINDOWS = 28


def _baseline_coverage(n, months):
    return n >= 70 and min(months.values()) >= 15


def _group_coverage(n, weeks):
    return n >= 12 and weeks >= 4


def _run_distance_group(km):
    return 0 if km == 0 else 1 + bisect_right([5, 10], km)


def _finite(v):
    return type(v) in (int, float) and -1e15 < v < 1e15


def valid_metric_value(k, v):
    return _finite(v) and (0 <= v <= 100 if k == "stress" else v > 0)


def _health(health, d, k):
    v = health.get(d.isoformat(), {}).get(k)
    return v if valid_metric_value(k, v) else None


def _quantile(values, p):
    ordered = sorted(values)
    i = (len(ordered) - 1) * p
    a = math.floor(i)
    return ordered[a] + (ordered[math.ceil(i)] - ordered[a]) * (i - a)


def _band(values, can_median, can_band):
    return {
        "median": median(values) if can_median else None,
        "p10": _quantile(values, 0.1) if can_band else None,
        "p90": _quantile(values, 0.9) if can_band else None,
    }


def _exercise_value(exercise, d):
    row = exercise.get(d.isoformat(), {})
    # Completeness is established by source coverage, never inferred from an empty list.
    complete = row.get("complete") is True
    count = row.get("run_count")
    km = row.get("run_km")
    if not (
        complete
        and type(count) is int
        and count >= 0
        and _finite(km)
        and ((km == 0 and count == 0) or (km > 0 and count > 0))
    ):
        km = None
    other = row.get("other_minutes")
    steps = row.get("steps")
    return {
        "complete": complete,
        "run_km": km,
        "other_minutes": other if complete and _finite(other) and other >= 0 else None,
        "steps": steps if complete and type(steps) is int and steps >= 0 else None,
    }


def _exercise_reader(exercise):
    daily = cache(lambda d: _exercise_value(exercise, d))

    @cache
    def read(d):
        row = daily(d)
        dates = calendar_dates(d - DAY * 27, d)
        missing = [x.isoformat() for x in dates if daily(x)["run_km"] is None]
        week = [daily(x)["run_km"] for x in dates[-7:]]
        week_km = sum(week) if None not in week else None
        weekly_km = None if missing else sum(daily(x)["run_km"] for x in dates) / 4
        group = None
        if weekly_km is not None and row["other_minutes"] is not None:
            acute = _run_distance_group(row["run_km"])
            chronic = bisect_right([5, 15, 30, 50], weekly_km)
            group = f"{acute}-{chronic}-{int(row['other_minutes'] >= 30)}"
        return {
            **row,
            "week_km": week_km,
            "weekly_km": weekly_km,
            "missing_dates": missing,
            "group": group,
        }

    return read


def _background(d, k):
    return d if k == "stress" else d - DAY


def _reference(health, read_exercise, span, *, non_running=False):
    start, end = span
    dates = calendar_dates(start, end)
    metrics = {}
    for k in METRICS:
        values = {d: v for d in dates if (v := _health(health, d, k)) is not None}
        if non_running:
            values = {
                d: v for d, v in values.items() if read_exercise(_background(d, k))["run_km"] == 0
            }
        month_counts = {d.isoformat()[:7]: 0 for d in dates}
        groups = defaultdict(list)
        for d, v in values.items():
            month_counts[d.isoformat()[:7]] += 1
            bg = read_exercise(_background(d, k))
            if not non_running and bg["group"] is not None:
                groups[bg["group"]].append((d, v, bg["run_km"]))
        group_stats = {}
        for key, rows in groups.items():
            n = len(rows)
            weeks = len({d.isocalendar()[:2] for d, _, _ in rows})
            allowed = _group_coverage(n, weeks)
            group_stats[key] = {
                "n": n,
                "weeks": weeks,
                **_band([v for _, v, _ in rows], allowed, allowed and n >= MIN_GROUP_BAND_DAYS),
                "run_km_median": median(km for _, _, km in rows) if allowed else None,
            }
        differences = []
        for d in dates[13:]:
            recent = [values.get(x) for x in calendar_dates(d - DAY * 13, d)]
            if None not in recent:
                differences.append(abs(median(recent[7:]) - median(recent[:7])))
        enough = (
            len(values) >= MIN_GROUP_BAND_DAYS
            if non_running
            else _baseline_coverage(len(values), month_counts)
        )
        metrics[k] = {
            "n": len(values),
            "months": month_counts,
            **_band(values.values(), enough, enough),
            "week_windows": len(differences),
            "week_noise": _quantile(differences, 0.9)
            if len(differences) >= MIN_WEEK_WINDOWS
            else None,
            "groups": group_stats,
        }
        if non_running:
            metrics[k]["first_valid"] = min(values).isoformat() if values else None
            metrics[k]["last_valid"] = max(values).isoformat() if values else None
    return {"start": start.isoformat(), "end": end.isoformat(), "metrics": metrics}


def _digest(package):
    body = {k: v for k, v in package.items() if k != "digest"}
    encoded = canonical_json(body, ensure_ascii=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def make_baseline(health, exercise, *, version, generated_at, include_extended=False):
    read_exercise = _exercise_reader(exercise)
    start, end = PRIOR_YEAR
    prior_year = {}
    for k in METRICS:
        sample = [v for d in calendar_dates(start, end) if (v := _health(health, d, k)) is not None]
        prior_year[k] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "n": len(sample),
            "median": median(sample) if len(sample) >= 15 else None,
        }
    first = min(
        (date.fromisoformat(d) for d in health if d <= HISTORY_THROUGH.isoformat()),
        default=HISTORY_THROUGH,
    )
    package = {
        "algorithm": ALGORITHM,
        "source_version": SOURCE,
        "timezone": "Asia/Shanghai",
        "version": version,
        "generated_at": generated_at,
        "summer": _reference(health, read_exercise, SUMMER),
        "non_running": _reference(
            health, read_exercise, (first, HISTORY_THROUGH), non_running=True
        ),
        "extended": _reference(health, read_exercise, EXTENDED) if include_extended else None,
        "prior_year": prior_year,
    }
    package["digest"] = _digest(package)
    validate_baseline(package)
    return package


def _check(condition):
    if not condition:
        raise ValueError("invalid_personal_baseline")


def _keys(obj, keys):
    _check(type(obj) is dict and obj.keys() == set(keys))


def _count(v, maximum):
    _check(type(v) is int and 0 <= v <= maximum)


def _check_band(obj, k, center, band):
    for key in ("median", "p10", "p90"):
        present = center if key == "median" else band
        _check(valid_metric_value(k, obj[key]) if present else obj[key] is None)
    if band:
        _check(obj["p10"] <= obj["median"] <= obj["p90"])


def _check_reference(ref, span, *, non_running=False, dated=False):
    _keys(ref, ("start", "end", "metrics"))
    start, end = span
    _check((ref["start"], ref["end"]) == (start.isoformat(), end.isoformat()))
    _keys(ref["metrics"], METRICS)
    dates = calendar_dates(start, end)
    month_max = defaultdict(int)
    for d in dates:
        month_max[d.isoformat()[:7]] += 1
    week_max = len({d.isocalendar()[:2] for d in dates})
    for k, agg in ref["metrics"].items():
        fields = {"n", "months", "p10", "p90", "median", "week_noise", "week_windows", "groups"}
        if dated:
            fields.update(("first_valid", "last_valid"))
        _keys(agg, fields)
        _keys(agg["months"], month_max.keys())
        for m, v in agg["months"].items():
            _count(v, month_max[m])
        _count(agg["n"], len(dates))
        _check(sum(agg["months"].values()) == agg["n"])
        if dated:
            if agg["n"]:
                first, last = (
                    date.fromisoformat(agg[key]) for key in ("first_valid", "last_valid")
                )
                _check(start <= first <= last <= end and agg["n"] <= (last - first).days + 1)
                present = sorted(m for m, n in agg["months"].items() if n)
                _check([first.isoformat()[:7], last.isoformat()[:7]] == [present[0], present[-1]])
            else:
                _check(agg["first_valid"] is None and agg["last_valid"] is None)
        enough = (
            agg["n"] >= MIN_GROUP_BAND_DAYS
            if non_running
            else _baseline_coverage(agg["n"], agg["months"])
        )
        _check_band(agg, k, enough, enough)
        _count(agg["week_windows"], max(0, agg["n"] - 13))
        noise = agg["week_noise"]
        _check(
            (_finite(noise) and noise >= 0)
            if agg["week_windows"] >= MIN_WEEK_WINDOWS
            else noise is None
        )
        valid_groups = {f"{a}-{b}-{c}" for a in range(4) for b in range(5) for c in range(2)}
        _check(type(agg["groups"]) is dict and agg["groups"].keys() <= valid_groups)
        for group_id, group in agg["groups"].items():
            _keys(group, ("n", "weeks", "median", "p10", "p90", "run_km_median"))
            _count(group["n"], agg["n"])
            _count(group["weeks"], min(week_max, group["n"]))
            _check(0 < group["n"] <= group["weeks"] * 7)
            enough = _group_coverage(group["n"], group["weeks"])
            _check_band(group, k, enough, enough and group["n"] >= MIN_GROUP_BAND_DAYS)
            km = group["run_km_median"]
            _check((_finite(km) and km >= 0) if enough else km is None)
            if enough:
                implied_acute = _run_distance_group(km)
                _check(group_id.startswith(f"{implied_acute}-"))
        _check(sum(g["n"] for g in agg["groups"].values()) <= agg["n"])


def validate_baseline(package):
    """Reject even correctly hashed documents containing unexpected/private fields."""
    _keys(
        package,
        (
            "algorithm",
            "source_version",
            "timezone",
            "version",
            "generated_at",
            *(("non_running",) if "non_running" in package else ()),
            "summer",
            "extended",
            "prior_year",
            "digest",
        ),
    )
    _check(
        package["algorithm"] in (ALGORITHM, "personal-range-1")
        and package["source_version"] == SOURCE
    )
    _check(package["timezone"] == "Asia/Shanghai")
    _count(package["version"], 2**31 - 1)
    _check(package["version"] > 0)
    try:
        stamp = datetime.fromisoformat(package["generated_at"])
    except (ValueError, TypeError):
        raise ValueError("invalid_personal_baseline") from None
    _check(stamp.tzinfo is not None)
    if package["algorithm"] == ALGORITHM:
        ref = package["non_running"]
        first = date.fromisoformat(ref["start"])
        _check(date(1970, 1, 1) <= first <= HISTORY_THROUGH)
        _check_reference(ref, (first, HISTORY_THROUGH), non_running=True, dated=True)
    elif "non_running" in package:
        _check_reference(package["non_running"], SUMMER, non_running=True)
    _check_reference(package["summer"], SUMMER)
    if package["extended"] is not None:
        _check_reference(package["extended"], EXTENDED)
    _keys(package["prior_year"], METRICS)
    for k, agg in package["prior_year"].items():
        _keys(agg, ("start", "end", "n", "median"))
        _check((agg["start"], agg["end"]) == tuple(d.isoformat() for d in PRIOR_YEAR))
        _count(agg["n"], 30)
        _check(valid_metric_value(k, agg["median"]) if agg["n"] >= 15 else agg["median"] is None)
    _check(package["digest"] == _digest(package))


def _position(value, reference):
    if value is None or reference.get("p10") is None:
        return None
    if value < reference["p10"]:
        return "low"
    if value > reference["p90"]:
        return "high"
    return "within"


def _empty_group():
    return {"n": 0, "weeks": 0, "median": None, "p10": None, "p90": None, "run_km_median": None}


def _week_comparison(prior, recent, reference, delta):
    if delta is None or prior["n"] != 7 or recent["n"] != 7:
        return "insufficient", "recent_coverage"
    if reference["week_noise"] is None or reference["median"] is None:
        return "insufficient", "history_coverage"
    if abs(delta) <= reference["week_noise"]:
        return "within", None
    prev = prior["median"] - reference["median"]
    now = recent["median"] - reference["median"]
    if prev * now < 0:
        return "crossed", None
    return ("toward" if abs(now) < abs(prev) else "away"), None


def _point_reader(health, exercise_for, cohorts, today, baseline):
    @cache
    def read(d, k):
        day = d.isoformat()
        row = health.get(day, {})
        value = None if (k == "stress" and d >= today) else _health(health, d, k)
        bg_day = _background(d, k)
        bg = exercise_for(bg_day)
        values = [
            v
            for x in calendar_dates(d - DAY * 6, d)
            if (k != "stress" or x < today) and (v := _health(health, x, k)) is not None
        ]
        matches = {}
        position = (
            _position(value, baseline["metrics"][k]) if baseline and day > baseline["end"] else None
        )
        state = "unavailable"
        for name, ref in cohorts.items():
            eligible = ref is not None and day > ref["end"]
            agg = ref["metrics"][k] if eligible else {}
            group = agg.get("groups", {}).get(bg["group"], _empty_group())
            matches[name] = {**group, "position": _position(value, group)}
            if name == "summer" and eligible:
                if bg["group"] is None:
                    state = "incomplete_exercise"
                elif group["median"] is None:
                    state = "insufficient_history"
                else:
                    state = "available"
        return {
            "value": value,
            "rolling": median(values) if value is not None and len(values) >= 4 else None,
            "rolling_n": len(values),
            "source": row.get("sources", {}).get(k),
            "stale": row.get("stale", {}).get(k, False),
            "position": position,
            "background_date": bg_day.isoformat(),
            "background_run_km": bg["run_km"],
            "background_other_minutes": bg["other_minutes"],
            "background_complete": bg["complete"],
            "background_weekly_km": bg["weekly_km"],
            "background_week_km": bg["week_km"],
            "background_missing_dates": bg["missing_dates"],
            "group": bg["group"],
            "match_state": state,
            "matches": matches,
        }

    return read


def _window_stats(points, minimum):
    return {
        "n": len(points),
        "median": median(p["value"] for p in points) if len(points) >= minimum else None,
        "high": sum(p["position"] == "high" for p in points),
        "low": sum(p["position"] == "low" for p in points),
    }


def _window(point, k, start, end, cohorts, minimum, display_start):
    dates = calendar_dates(start, end)
    observed = [p for d in dates if (p := point(d, k))["value"] is not None]
    # _exercise_value exposes zero only for a complete day with no recorded runs.
    non_running = [p for p in observed if p["background_run_km"] == 0]
    unknown = sum(p["background_run_km"] is None for p in observed)
    matches = {}
    for name, ref in cohorts.items():
        matched = [p for p in observed if p["matches"][name]["median"] is not None]
        delta = [p["value"] - p["matches"][name]["median"] for p in matched]
        overall = ref["metrics"][k]["median"] if ref else None
        matches[name] = {
            "n": len(delta),
            "median_delta": median(delta) if len(delta) >= 3 else None,
            "overall_delta": median(p["value"] - overall for p in matched)
            if len(delta) >= 3 and overall is not None
            else None,
        }
    return {
        "start": start.isoformat(),
        "end": end.isoformat() if dates else None,
        "expected": len(dates),
        "outside_display": sum(d < display_start for d in dates) if display_start else 0,
        **_window_stats(observed, minimum),
        "non_running": {
            **_window_stats(non_running, minimum),
            "excluded_running": len(observed) - len(non_running) - unknown,
            "unknown_background": unknown,
        },
        "exercise_covered_n": sum(p["group"] is not None for p in observed),
        "matches": matches,
    }


def _summary(metrics):
    if not any(m["recent"]["n"] for m in metrics.values()):
        return ["最近一周缺少有效观测。"]
    if not any(m["reference"]["median"] is not None for m in metrics.values()):
        return ["历史未跑步日参照尚不可用，可查看每日实测值。"]
    priority = ("resting_hr", "sleep_avg_hr")
    chosen = max(
        priority,
        key=lambda k: (
            max(metrics[k]["recent"]["high"], metrics[k]["recent"]["low"]),
            metrics[k]["reference"]["median"] is not None,
            metrics[k]["recent"]["n"],
        ),
    )
    m = metrics[chosen]
    rec = m["recent"]
    label = LABELS[chosen]
    high = rec["high"] >= rec["low"]
    count = max(rec["high"], rec["low"])
    if count >= 5:
        outside = rec["outside_display"]
        missing = rec["expected"] - rec["n"] - outside
        clipped = f"展示范围外 {outside} 天，" if outside else ""
        first = (
            f"{label}近一周有 {count}/{rec['n']} 个有效日偏{'高' if high else '低'}，"
            f"{clipped}缺测 {missing} 天。"
        )
    elif all(
        metrics[k]["recent"]["n"] >= 5 and metrics[k]["reference"]["median"] is not None
        for k in priority
    ):
        first = "两项心率近一周均未达到多日同侧偏离的门槛。"
    else:
        first = "近一周心率或参照覆盖不足以完整判断多日偏离。"
    state = m["week_state"]
    change = {
        "within": "变化在历史周波动内",
        "toward": "向历史中位数靠近",
        "away": "与历史中位数的距离扩大",
        "crossed": "跨过历史中位数",
    }.get(state)
    if change:
        first += f"{label}较前一周{change}。"
    return [first]


def calculate_trend(
    health, exercise, package, *, start, end, today, event_date=None, display_start=None
):
    """Project recent and marked windows without using observations before the display cutoff."""
    if end > today:
        raise ValueError("invalid_personal_trend_end")
    if display_start:
        first_visible = display_start.isoformat()
        health = {d: row for d, row in health.items() if d >= first_visible}
        exercise = {d: row for d, row in exercise.items() if d >= first_visible}
    exercise_for = _exercise_reader(exercise)
    cohorts = {"summer": package["summer"] if package else None}
    if package and package["extended"]:
        cohorts["extended"] = package["extended"]
    baseline = package.get("non_running") if package else None
    point = _point_reader(health, exercise_for, cohorts, today, baseline)

    def daily_rows(first, last):
        return [
            {
                "date": d.isoformat(),
                "exercise": exercise_for(d),
                "metrics": {k: point(d, k) for k in METRICS},
            }
            for d in calendar_dates(visible_start(first, display_start), last)
        ]

    days = daily_rows(start, end)
    event_days = []
    if event_date and (event_date > end or (display_start and event_date < display_start)):
        event_date = None
    if event_date:
        event_days = daily_rows(event_date - DAY * 7, min(end, event_date + DAY * 4))
    metrics = {}
    for k in METRICS:
        cutoff = min(end, today - DAY) if k == "stress" else end
        ref = baseline
        available = ref and cutoff.isoformat() > ref["end"]
        agg = ref["metrics"][k] if available else {}
        reference = {f: agg.get(f) for f in ("median", "p10", "p90", "week_noise")}
        reference.update(
            start=ref["start"] if ref else None,
            end=ref["end"] if ref else None,
            first_valid=agg.get("first_valid"),
            last_valid=agg.get("last_valid"),
            n=agg.get("n", 0),
            week_windows=agg.get("week_windows", 0),
        )
        recent = _window(point, k, cutoff - DAY * 6, cutoff, cohorts, 4, display_start)
        previous = _window(point, k, cutoff - DAY * 13, cutoff - DAY * 7, cohorts, 4, display_start)
        delta = None
        if previous["median"] is not None and recent["median"] is not None:
            delta = recent["median"] - previous["median"]
        week_state, week_reason = _week_comparison(previous, recent, reference, delta)
        before, after = None, None
        if event_date:
            before = _window(
                point,
                k,
                event_date - DAY * 7,
                min(cutoff, event_date - DAY),
                cohorts,
                3,
                display_start,
            )
            after = _window(
                point,
                k,
                event_date + DAY,
                min(cutoff, event_date + DAY * 4),
                cohorts,
                3,
                display_start,
            )
        metrics[k] = {
            "reference": reference,
            "latest_date": next(
                (r["date"] for r in reversed(days) if r["metrics"][k]["value"] is not None), None
            ),
            "recent": recent,
            "previous": previous,
            "week_delta": delta,
            "week_state": week_state,
            "week_reason": week_reason,
            "event_before": before,
            "event_after": after,
        }
    prior_year = package["prior_year"] if package and end > PRIOR_YEAR[1] else {}
    return {
        "days": days,
        "event_days": event_days,
        "metrics": metrics,
        "summary": _summary(metrics),
        "prior_year": prior_year,
        "reference_periods": {
            name: {"start": ref["start"], "end": ref["end"]}
            for name, ref in cohorts.items()
            if ref and end.isoformat() > ref["end"]
        },
        "event": {"date": event_date.isoformat(), "label": "时间标记"} if event_date else None,
    }
