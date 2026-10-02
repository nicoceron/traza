"""Typed appendix copy can be verified independently of native PDF libraries."""

import json
from pathlib import Path

import pytest

from cpdi_contracts import IntegrityFailure
from cpdi_reports.consumer_briefs import consumer_brief_report_section

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/surveys/enut-care-comparable.json"


def test_published_interval_units_and_unknown_participants_are_human_readable():
    payload = json.loads(FIXTURE.read_text())
    section = consumer_brief_report_section(payload)
    text = "\n".join(entry["text"] for entry in section["entries"])
    assert "9.9 a 10.6 %" in text
    assert "94 a 100 minutos por participante y día" in text
    assert "Número de participantes no publicado; no se ha calculado" in text
    assert "44014.456 miles de personas" in text
    assert "1:37 hh:mm" in text
    assert "minutes_per_participant_day" not in text
    assert f"Dominio: {payload['annex_label']}" in text
    assert section["entries"][0]["record"]["preview_sha256"] == payload["sha256"]


def test_report_refuses_changed_retained_cells_before_rendering():
    payload = json.loads(FIXTURE.read_text())
    payload["snapshot"]["cells_json"][0] = "{}"
    with pytest.raises(IntegrityFailure):
        consumer_brief_report_section(payload)
