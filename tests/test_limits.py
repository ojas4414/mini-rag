from types import SimpleNamespace as NS

import pytest

from app import limits
from app.errors import AppError


def test_visitor_is_limited_per_minute_and_recovers(monkeypatch):
    clock = NS(now=100.0)
    monkeypatch.setattr(limits.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(limits, "VISITOR_PER_MINUTE", 2)
    limits.limit_visitor("a")
    clock.now += 20
    limits.limit_visitor("a")
    with pytest.raises(AppError, match="Try again in 41 seconds"):
        limits.limit_visitor("a")
    limits.limit_visitor("b")
    clock.now += 41
    limits.limit_visitor("a")


def test_visitor_daily_limit_resets_next_day(monkeypatch):
    monkeypatch.setattr(limits, "VISITOR_PER_DAY", 2)
    monkeypatch.setattr(limits, "today", lambda: "2026-01-01")
    limits.limit_visitor("a")
    limits.limit_visitor("a")
    with pytest.raises(AppError, match="2 requests a day"):
        limits.limit_visitor("a")
    monkeypatch.setattr(limits, "today", lambda: "2026-01-02")
    limits.limit_visitor("a")


def test_limited_visitor_gets_429_without_provider_calls(ask, co, monkeypatch):
    monkeypatch.setattr(limits, "VISITOR_PER_MINUTE", 1)
    assert ask("").status_code == 400
    response = ask("refunds")
    assert response.status_code == 429
    assert "too many requests" in response.json()["detail"]
    assert co.calls == []


def test_cohere_cap_stops_ingest_and_questions(ingest, ask, co, llm, monkeypatch):
    monkeypatch.setitem(limits.DAILY_CAPS, "cohere", 2)
    assert ingest("refunds take 30 days").status_code == 200
    assert ask("refunds take").status_code == 429
    assert len(co.calls) == 1
    assert ingest("another note").status_code == 200
    response = ingest("a third note")
    assert response.status_code == 429
    assert "shared limit for today" in response.json()["detail"]
    assert len(co.calls) == 2


def test_already_stored_text_still_works_at_the_cap(ingest, co, monkeypatch):
    monkeypatch.setitem(limits.DAILY_CAPS, "cohere", 1)
    ingest("refunds take 30 days")
    assert ingest("refunds take 30 days").json()["embedded"] == 0


def test_llm_cap_stops_a_question_before_cohere_is_used(ingest, ask, co, monkeypatch):
    monkeypatch.setitem(limits.DAILY_CAPS, "llm", 0)
    ingest("refunds take 30 days")
    assert ask("refunds take").status_code == 429
    assert len(co.calls) == 1


def test_daily_count_survives_a_restart_and_resets_next_day(index, monkeypatch):
    monkeypatch.setitem(limits.DAILY_CAPS, "llm", 1)
    monkeypatch.setattr(limits, "today", lambda: "2026-01-01")
    limits.spend("llm")
    limits.usage.update(day=None, counts={})
    with pytest.raises(AppError):
        limits.spend("llm")
    monkeypatch.setattr(limits, "today", lambda: "2026-01-02")
    limits.spend("llm")


def test_failed_save_does_not_break_the_request(index, monkeypatch):
    monkeypatch.setattr(index, "upsert", lambda **kwargs: 1 / 0)
    limits.spend("llm")
    assert limits.usage["counts"]["llm"] == 1


@pytest.mark.parametrize("on_render, headers, host, expected", [
    ("", {"cf-connecting-ip": "9.9.9.9"}, "1.1.1.1", "1.1.1.1"),
    ("true", {"cf-connecting-ip": "9.9.9.9", "x-forwarded-for": "5.5.5.5"}, "10.0.0.1", "9.9.9.9"),
    ("true", {"x-forwarded-for": "5.5.5.5"}, "10.0.0.1", "10.0.0.1"),
    ("true", {"cf-connecting-ip": "2001:db8::1"}, "10.0.0.1", "2001:db8::/64"),
])
def test_visitor_address(monkeypatch, on_render, headers, host, expected):
    monkeypatch.setenv("RENDER", on_render)
    assert limits.visitor_address(NS(headers=headers, client=NS(host=host))) == expected
