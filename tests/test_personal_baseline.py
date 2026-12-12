import copy
from datetime import date, timedelta

import pytest

from sleepscape.domain.personal_trend import (
    DAY,
    METRICS,
    SUMMER,
    _digest,
    calculate_trend,
    make_baseline,
    validate_baseline,
)
from sleepscape.services.personal_baseline import generate_baseline


def calendar(start, end):
    return [start + DAY * i for i in range((end - start).days + 1)]


def fixtures():
    first, last = SUMMER
    health = {d.isoformat(): dict.fromkeys(METRICS, 50) for d in calendar(first, last)}
    rest = dict(complete=True, run_km=0, run_count=0, other_minutes=0, steps=7000)
    exercise = {d.isoformat(): dict(rest) for d in calendar(first - DAY * 28, last)}
    return health, exercise


def baseline(h, e):
    return make_baseline(h, e, version=1, generated_at="2026-12-11T00:00:00+00:00")


def test_atomic_private_csv_export(tmp_path):
    h = tmp_path / "h.csv"
    e = tmp_path / "e.csv"
    out = tmp_path / "private" / "baseline.json"
    h.write_text("date,sleep_avg_hr,resting_hr,hrv_ms,stress\n2026-06-01,40,50,60,0\n")
    e.write_text("date,run_count,run_km,other_minutes,steps,complete\n2026-06-01,0,0,0,0,1\n")
    pkg = generate_baseline(h, e, out, version=1)
    validate_baseline(pkg)
    assert pkg["summer"]["metrics"]["stress"]["n"] == 1
    assert pkg["summer"]["metrics"]["stress"]["median"] is None
    assert out.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        generate_baseline(h, e, out, version=2)
    h.write_text(h.read_text() + "2026-06-01,40,50,60,0\n")
    with pytest.raises(ValueError, match="date"):
        generate_baseline(h, e, out, version=2)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(dates=[]),
        lambda p: p.update(version=True),
        lambda p: p.update(timezone="UTC"),
        lambda p: p["summer"]["metrics"]["hrv_ms"].update(n=93),
        lambda p: p["summer"]["metrics"]["hrv_ms"].update(p10=51),
        lambda p: p["summer"]["metrics"]["resting_hr"]["groups"]["0-0-0"].update(weeks=0),
    ],
)
def test_validator_rejects_unknown_or_inconsistent_even_if_rehashed(mutate):
    p = baseline(*fixtures())
    mutate(p)
    p["digest"] = _digest(p)
    with pytest.raises(ValueError):
        validate_baseline(p)


def test_personal_range_roll_and_matched_same_dates():
    h, e = fixtures()
    p = baseline(h, e)
    a = p["summer"]["metrics"]["resting_hr"]
    assert (a["week_windows"], a["week_noise"], a["n"]) == (79, 0, 92)
    assert a["groups"]["0-0-0"]["median"] == 50
    first = date(2026, 11, 18)
    today = date(2026, 12, 16)
    for d in calendar(first, today):
        h[d.isoformat()] = dict.fromkeys(METRICS, 60)
        e[d.isoformat()] = dict(e[SUMMER[0].isoformat()])
    result = calculate_trend(h, e, p, start=first, end=today, today=today)
    last, before = result["days"][-1], result["days"][-2]
    assert last["metrics"]["stress"]["value"] is None
    assert last["metrics"]["stress"]["rolling_n"] == 6
    assert last["metrics"]["resting_hr"]["rolling_n"] == 7
    assert last["metrics"]["resting_hr"]["match_state"] == "available"
    assert before["metrics"]["resting_hr"]["match_state"] == "incomplete_exercise"
    assert before["metrics"]["stress"]["match_state"] == "available"
    m = result["metrics"]["resting_hr"]
    assert m["week_state"] == "within"
    assert m["week_reason"] is None
    assert m["recent"]["high"] == 7
    assert m["recent"]["matches"]["summer"] == dict(n=1, median_delta=None, overall_delta=None)
    assert result["metrics"]["stress"]["recent"]["end"] == "2026-12-15"


def test_small_group_strict_bounds_and_event_windows():
    h, e = fixtures()
    first, last = SUMMER
    for d in calendar(first, last)[::5]:
        e[(d - DAY).isoformat()]["other_minutes"] = 30
    p = baseline(h, e)
    thin = p["summer"]["metrics"]["resting_hr"]["groups"]["0-0-1"]
    assert 12 <= thin["n"] < 30
    assert thin["median"] == 50 and thin["p10"] is None
    event = date(2026, 12, 7)
    for d in calendar(event - DAY * 36, event + DAY * 4):
        h[d.isoformat()] = dict.fromkeys(METRICS, 50 if d < event else 60)
        e[d.isoformat()] = dict(complete=True, run_count=0, run_km=0, other_minutes=35, steps=9000)
    h[event.isoformat()]["resting_hr"] = 120
    end = event + DAY * 4
    r = calculate_trend(h, e, p, start=event - DAY, end=end, today=end, event_date=event)
    m = r["metrics"]["resting_hr"]
    assert (m["event_before"]["median"], m["event_after"]["median"]) == (50, 60)
    assert m["event_after"]["matches"]["summer"]["median_delta"] == 10
    assert r["metrics"]["stress"]["event_after"]["n"] == 3
    point = r["days"][-1]["metrics"]["resting_hr"]
    assert point["position"] == "high" and point["matches"]["summer"]["position"] is None
    assert r["days"][0]["metrics"]["resting_hr"]["position"] == "within"


def test_gap_breaks_line_and_low_running_support():
    h, e = fixtures()
    p = baseline(h, e)
    d = date(2026, 12, 3)
    for day in calendar(d - DAY * 32, d):
        e[day.isoformat()] = dict(
            complete=True, run_count=1, run_km=5, other_minutes=0, steps=10000
        )
        h[day.isoformat()] = dict.fromkeys(METRICS, 65)
    del h[(d - DAY).isoformat()]
    r = calculate_trend(h, e, p, start=d - DAY, end=d, today=d)
    prev, last = [row["metrics"]["hrv_ms"] for row in r["days"]]
    assert prev["rolling"] is None and last["rolling"] == 65
    assert last["rolling_n"] == 6
    assert last["group"] == "2-3-0"
    assert last["match_state"] == "insufficient_history"
    assert r["metrics"]["hrv_ms"]["week_state"] == "insufficient"
    assert r["metrics"]["hrv_ms"]["week_reason"] == "recent_coverage"


def test_future_reference_and_no_package():
    h, e = fixtures()
    day = SUMMER[1] - timedelta(days=1)
    for p in (None, baseline(h, e)):
        r = calculate_trend(h, e, p, start=day, end=day, today=day, event_date=day + DAY)
        assert r["event"] is None
        assert r["event_days"] == []
        assert r["metrics"]["sleep_avg_hr"]["reference"]["median"] is None
        assert r["days"][-1]["metrics"]["sleep_avg_hr"]["position"] is None
    p = copy.deepcopy(baseline(h, e))
    p["version"] = 2
    with pytest.raises(ValueError):
        validate_baseline(p)


def test_extended_period_is_separate_and_repeated_matches_do_not_inflate_samples():
    from sleepscape.domain.personal_trend import EXTENDED

    health, exercise = fixtures()
    for d in calendar(EXTENDED[0] - 28 * DAY, EXTENDED[1]):
        health[d.isoformat()] = dict.fromkeys(METRICS, 40)
        exercise[d.isoformat()] = dict(
            complete=True, run_count=0, run_km=0, other_minutes=30, steps=40
        )
    p = make_baseline(
        health, exercise, version=1, generated_at="2026-12-11T00:00:00+00:00", include_extended=True
    )
    assert p["extended"]["metrics"]["resting_hr"]["n"] > 92
    assert p["prior_year"]["hrv_ms"]["n"] == 30
    assert p["summer"]["metrics"]["hrv_ms"]["median"] == 50
    end = date(2026, 12, 11)
    for d in calendar(end - 35 * DAY, end):
        health[d.isoformat()] = dict.fromkeys(METRICS, 45)
        exercise[d.isoformat()] = dict(
            complete=True, run_count=0, run_km=0, other_minutes=30, steps=40
        )
    r = calculate_trend(health, exercise, p, start=end - DAY, end=end, today=end)
    m = r["metrics"]["sleep_avg_hr"]["recent"]["matches"]
    assert m["extended"] == dict(n=7, median_delta=5, overall_delta=5)
    assert m["summer"]["median_delta"] is None
    assert r["prior_year"]["sleep_avg_hr"]["median"] == 40


@pytest.mark.parametrize(
    ("prior", "recent", "state"),
    [(40, 45, "toward"), (40, 35, "away"), (40, 55, "crossed"), (40, 40, "within")],
)
def test_complete_week_direction_relative_to_summer(prior, recent, state):
    h, e = fixtures()
    p = baseline(h, e)
    end = date(2026, 12, 16)
    for idx, d in enumerate(calendar(end - 13 * DAY, end)):
        h[d.isoformat()] = dict.fromkeys(METRICS, prior if idx < 7 else recent)
    result = calculate_trend(h, e, p, start=end - DAY * 13, end=end, today=end)
    assert result["metrics"]["resting_hr"]["week_state"] == state
    assert all("运动背景" not in line for line in result["summary"])


def test_bad_csv_never_quotes_private_text(tmp_path):
    from sleepscape.services.personal_baseline import _rows

    p = tmp_path / "input.csv"
    for item in ("private-note,50", "2026-07-01,private-note"):
        p.write_text("date,hrv_ms\n" + item + "\n")
        with pytest.raises(ValueError, match="^invalid_baseline_csv_(date|number)$"):
            _rows(p, ["hrv_ms"])


def test_non_running_reference_uses_metric_background_and_excludes_unknown():
    h, e = fixtures()
    e["2026-07-16"].update(run_count=1, run_km=8)
    del e["2026-07-17"]
    for i in range(1, 93):
        d = (SUMMER[0] + (i - 1) * DAY).isoformat()
        h[d] = dict.fromkeys(METRICS, i)
    package = baseline(h, e)
    for k in METRICS:
        excluded = (46, 47) if k == "stress" else (47, 48)
        expected = [i for i in range(1, 93) if i not in excluded]
        ref = package["non_running"]["metrics"][k]
        assert ref["n"] == len(expected)
        assert ref["median"] == (expected[44] + expected[45]) / 2
        assert ref["p10"] == pytest.approx(expected[8] * 0.1 + expected[9] * 0.9)
    package["algorithm"] = "personal-range-1"
    del package["non_running"]
    package["digest"] = _digest(package)
    validate_baseline(package)
    day = date(2026, 12, 11)
    view = calculate_trend(h, e, package, start=day, end=day, today=day)
    assert view["metrics"]["stress"]["reference"]["median"] is None


def test_recent_non_running_filters_only_valid_observations_and_uses_metric_background():
    health, exercise = fixtures()
    package = baseline(health, exercise)
    end = date(2027, 4, 14)
    first = end - 6 * DAY
    for i, value in enumerate((40, 45, 50, 55, 60, None, 70)):
        day = first + i * DAY
        health[day.isoformat()] = dict.fromkeys(METRICS, value)
        exercise[day.isoformat()] = dict(exercise[SUMMER[0].isoformat()])
    exercise[(first - DAY).isoformat()] = dict(exercise[first.isoformat()])
    exercise[first.isoformat()].update(run_count=1, run_km=3)
    exercise[(first + 3 * DAY).isoformat()].update(complete=False)
    result = calculate_trend(health, exercise, package, start=first, end=end, today=end + DAY)
    for k in METRICS:
        recent = result["metrics"][k]["recent"]
        assert (recent["n"], recent["expected"]) == (6, 7)
        assert recent["non_running"] == {
            "n": 4,
            "median": 55 if k == "stress" else 52.5,
            "high": 2,
            "low": 1,
            "excluded_running": 1,
            "unknown_background": 1,
        }
    # An activity with zero distance cannot be classified as a day without running.
    exercise[(first + 5 * DAY).isoformat()].update(run_count=1, run_km=0)
    result = calculate_trend(health, exercise, package, start=first, end=end, today=end + DAY)
    subset = result["metrics"]["resting_hr"]["recent"]["non_running"]
    assert (subset["n"], subset["median"], subset["unknown_background"]) == (3, None, 2)


def test_full_recent_coverage_is_independent_of_historical_week_samples():
    health, exercise = fixtures()
    for day in calendar(*SUMMER)[::7]:
        exercise[day.isoformat()].update(run_count=1, run_km=1)
    package = baseline(health, exercise)
    end = date(2027, 4, 14)
    first = end - 13 * DAY
    for i, d in enumerate(calendar(first, end)):
        health[d.isoformat()] = dict.fromkeys(METRICS, 55 if i < 7 else 53)
    result = calculate_trend(health, exercise, package, start=first, end=end, today=end)
    m = result["metrics"]["resting_hr"]
    assert m["reference"]["week_windows"] == 0
    assert m["week_delta"] == -2
    assert (m["week_state"], m["week_reason"]) == ("insufficient", "history_coverage")
    assert "7/7" in result["summary"][0] and "缺测 0 天" in result["summary"][0]
    del health[end.isoformat()]
    result = calculate_trend(health, exercise, package, start=first, end=end, today=end)
    assert result["metrics"]["resting_hr"]["week_reason"] == "recent_coverage"
    assert "6/6" in result["summary"][0] and "缺测 1 天" in result["summary"][0]


def test_event_points_outside_recent_view_respect_display_boundary_and_short_window():
    health, exercise = fixtures()
    package = baseline(health, exercise)
    event = date(2027, 3, 10)
    end = event + 60 * DAY
    cutoff = event - 4 * DAY
    for day in calendar(event - 8 * DAY, event + 4 * DAY):
        health[day.isoformat()] = dict.fromkeys(METRICS, 50 if day < event else 70)
        exercise[day.isoformat()] = dict(exercise[SUMMER[0].isoformat()])
    exercise[event.isoformat()].update(run_count=1, run_km=3)
    result = calculate_trend(
        health,
        exercise,
        package,
        start=end - 29 * DAY,
        end=end,
        today=end,
        event_date=event,
        display_start=cutoff,
    )
    assert len(result["days"]) == 30
    assert [row["date"] for row in result["event_days"]] == [
        d.isoformat() for d in calendar(cutoff, event + 4 * DAY)
    ]
    first = result["event_days"][0]["metrics"]["sleep_avg_hr"]
    assert first["rolling"] is None and first["rolling_n"] == 1
    assert first["background_run_km"] is None
    m = result["metrics"]["sleep_avg_hr"]
    assert m["event_before"]["n"] == 4
    assert m["event_before"]["outside_display"] == 3
    assert m["event_after"]["outside_display"] == 0
    assert m["event_before"]["non_running"]["median"] == 50
    assert m["event_after"]["non_running"]["n"] == 3
    assert m["event_after"]["non_running"]["median"] == 70
    assert result["metrics"]["stress"]["event_after"]["non_running"]["n"] == 4
    hidden = calculate_trend(
        health,
        exercise,
        package,
        start=end,
        end=end,
        today=end,
        event_date=event,
        display_start=event + DAY,
    )
    assert hidden["event_days"] == [] and hidden["metrics"]["stress"]["event_before"] is None
    partial = calculate_trend(
        health,
        exercise,
        package,
        start=event - 7 * DAY,
        end=event + 3 * DAY,
        today=end,
        event_date=event,
    )
    assert partial["event_days"] == partial["days"]
    after = partial["metrics"]["sleep_avg_hr"]["event_after"]
    assert after["expected"] == 3 and after["non_running"]["median"] is None
    clipped = calculate_trend(
        health,
        exercise,
        package,
        start=cutoff,
        end=event + 4 * DAY,
        today=end,
        display_start=cutoff,
    )
    assert clipped["metrics"]["sleep_avg_hr"]["previous"]["outside_display"] == 5
    assert clipped["metrics"]["sleep_avg_hr"]["recent"]["outside_display"] == 0


def test_whole_history_has_metric_specific_dates_and_fixed_cutoff():
    health, exercise = fixtures()
    for day in ("2023-04-30", "2026-09-30", "2026-10-01"):
        health[day] = {"stress": 22}
        exercise[day] = dict(exercise["2026-06-01"])
    pkg = baseline(health, exercise)
    stress = pkg["non_running"]["metrics"]["stress"]
    assert (stress["first_valid"], stress["last_valid"], stress["n"]) == (
        "2023-04-30",
        "2026-09-30",
        94,
    )
    assert pkg["non_running"]["metrics"]["hrv_ms"]["first_valid"] == "2026-06-01"
    day = date(2026, 9, 5)
    view = calculate_trend(health, exercise, pkg, start=day, end=day, today=day)
    assert view["metrics"]["hrv_ms"]["reference"]["median"] is None
    assert view["days"][0]["metrics"]["hrv_ms"]["position"] is None
    late = date(2027, 1, 1)
    marked = calculate_trend(
        health, exercise, pkg, start=late, end=late, today=late, event_date=date(2026, 9, 30)
    )
    assert marked["event_days"][7]["metrics"]["stress"]["position"] is None
    assert marked["event_days"][8]["metrics"]["stress"]["position"] == "low"


def test_csv_batches_combine_without_overwriting(tmp_path):
    daily = []
    exercise = []
    for i, day in enumerate(("2023-05-01", "2026-09-30")):
        h = tmp_path / f"daily-{i}.csv"
        h.write_text(f"date,sleep_avg_hr,resting_hr,hrv_ms,stress\n{day},,,,\n")
        e = tmp_path / f"exercise-{i}.csv"
        e.write_text(f"date,run_count,run_km,other_minutes,steps,complete\n{day},0,0,0,0,1\n")
        daily.append(h)
        exercise.append(e)
    pkg = generate_baseline(daily, exercise, tmp_path / "result.json", version=3)
    assert pkg["non_running"]["start"] == "2023-05-01"
    assert pkg["non_running"]["metrics"]["stress"]["first_valid"] is None
    with pytest.raises(ValueError, match="overlapping_baseline_csv_dates"):
        generate_baseline(daily * 2, exercise, tmp_path / "unused.json", version=4)
