"""The result file each country session must write to /mnt/session/outputs/result.json.

The JSON Schema generated from these models is mounted into the session, so the
agents can check their own output; the same models validate it afterwards.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Observation(_Strict):
    """One published survey marginal for one series."""

    country_key: str = Field(description="Country key exactly as in the brief, e.g. 'France_Pres'.")
    series: str = Field(description="Series code exactly as in the brief, e.g. 'IFOP'.")
    pollster: str = Field(description="Firm or institution that ran the survey.")
    leader: str = Field(description="Name of the leader (or government) the question asked about.")
    question_wording: str = Field(description="Question as published, in the original language.")
    fieldwork_start: dt.date | None = Field(None, description="First day of fieldwork, if published.")
    fieldwork_end: dt.date | None = Field(None, description="Last day of fieldwork, if published.")
    fieldwork_month: str | None = Field(
        None, pattern=r"^\d{4}-\d{2}$",
        description="YYYY-MM when only the month of fieldwork is known (no fieldwork days).",
    )
    publication_date: dt.date | None = Field(None, description="Date the results were first published.")
    sample_size: int | None = Field(None, ge=1, description="Number of respondents, if published.")
    positive: float = Field(ge=0, le=100, description="Percent with a positive rating (approve / good / positive image).")
    neutral: float | None = Field(None, ge=0, le=100, description="Percent in the middle category (regular / neither), if the question has one.")
    negative: float | None = Field(None, ge=0, le=100, description="Percent with a negative rating, if published.")
    other: float | None = Field(None, ge=0, le=100, description="Percent don't know / no answer, if published.")
    categories_as_published: str = Field(description="Every answer category with its percentage, as published.")
    coding_note: str = Field(description="Which published categories were summed into positive, neutral and negative.")
    source_url: str = Field(description="URL of the page or document where these numbers appear.")
    evidence_quote: str = Field(description="Text copied verbatim from the source that contains the numbers.")
    from_image: bool = Field(False, description="True when the numbers were read from a chart or image.")
    confidence: Literal["high", "medium", "low"]
    notes: str = ""


class Coverage(_Strict):
    """What happened for one series of the brief."""

    country_key: str
    series: str
    status: Literal["updated", "no_new_release", "not_found", "paywalled", "discontinued", "blocked"]
    latest_release_seen: dt.date | None = Field(None, description="Fieldwork end (or publication) of the newest release found, even if not new.")
    checked_urls: list[str] = Field(default_factory=list)
    notes: str = ""


class Candidate(_Strict):
    """An approval question about the same leader that the brief does not list."""

    country_key: str = Field(description="Country key the series would belong to.")
    pollster: str
    question_type: str = Field(description="approval, gestión, imagen, performance, trust, ...")
    question_wording: str
    example_url: str
    latest_values: str = Field(description="Latest published values with dates, as text.")
    frequency: str = Field("", description="How often it is published, if known.")
    notes: str = ""


class CountryResult(_Strict):
    country: str
    as_of: dt.date
    observations: list[Observation]
    coverage: list[Coverage]
    new_series_candidates: list[Candidate] = Field(default_factory=list)
    summary: str = Field(description="A few sentences on what was found and what could not be checked.")


def result_json_schema() -> dict:
    schema = CountryResult.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "EAP country collection result"
    return schema


def write_schema(path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result_json_schema(), fh, ensure_ascii=False, indent=2)
