"""Dated thyroid observations and their same-date wearable context."""

import math
from datetime import date as CalendarDate
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Reading = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Unit = Literal["pmol/L", "pg/mL", "ng/dL", "ng/L", "pg/dL", "nmol/L"]


class ThyroidSample(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    date: CalendarDate
    ft3: Reading | None = None
    ft4: Reading | None = None
    ft3_range: tuple[Reading, Reading] | None = None
    ft4_range: tuple[Reading, Reading] | None = None
    ft3_unit: Unit | None = None
    ft4_unit: Unit | None = None

    @field_validator("date", mode="before")
    @classmethod
    def check_date(cls, value):
        if not isinstance(value, str) or CalendarDate.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid_sample_date")
        return value

    @model_validator(mode="after")
    def check_measurements(self) -> Self:
        if self.ft3 is None and self.ft4 is None:
            raise ValueError("empty_sample")
        for value, reference, unit in (
            (self.ft3, self.ft3_range, self.ft3_unit),
            (self.ft4, self.ft4_range, self.ft4_unit),
        ):
            if value is None and (reference or unit):
                raise ValueError("missing_measurement")
            if reference and (
                reference[0] >= reference[1] or not math.isfinite(value / reference[1])
            ):
                raise ValueError("invalid_reference_range")
        return self


class ThyroidHistory(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    samples: list[ThyroidSample] = Field(max_length=512)

    @field_validator("samples")
    @classmethod
    def unique_dates(cls, samples):
        if len({row.date for row in samples}) != len(samples):
            raise ValueError("duplicate_sample_date")
        return sorted(samples, key=lambda row: row.date)

    def project(self, days: list[dict]) -> list[dict]:
        """Use the same rolling observations as the detailed plots, including their gaps."""
        by_date = {day["date"]: day["metrics"] for day in days}
        result = []
        for sample in self.samples:
            points = by_date.get(sample.date.isoformat())
            if points is None:
                continue
            context = {
                key: {
                    "median": points[key]["rolling"],
                    "n": points[key]["rolling_n"],
                    "observed": points[key]["value"] is not None,
                }
                for key in ("sleep_avg_hr", "resting_hr", "hrv_ms")
            }
            result.append({**sample.model_dump(mode="json"), "context": context})
        return result
