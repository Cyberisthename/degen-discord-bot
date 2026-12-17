"""PFP transform / Reroll fix (Dec 17 2026): anonymous retry when HF_TOKEN's ZeroGPU quota is gone, CPU SDXL fallback, cooldowns."""
import io

import pytest
from PIL import Image

from lannerbot import memegen as mg


def _png(size=(512, 512), color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _clear():
    mg._COOLDOWN.clear()
    yield
    mg._COOLDOWN.clear()


async def test_space_retries_anonymously_when_token_call_fails(monkeypatch):
    seen = []

    async def once(session, host, payload, headers, end, upload, endpoint="infer"):
        seen.append("Authorization" in headers)
        if "Authorization" in headers:
            return None, "failed"       # live behaviour: "event: error / data: null"
        return _png(), None
    monkeypatch.setattr(mg, "_space_call_once", once)
    monkeypatch.setenv("HF_TOKEN", "hf_dummy")
    data, reason = await mg._space_call(None, "black-forest-labs/FLUX.1-Kontext-Dev", ["p"], upload=_png())
    assert data and reason is None and seen == [True, False]


async def test_space_no_anon_retry_after_timeout_or_when_disabled(monkeypatch):
    seen = []

    async def once(session, host, payload, headers, end, upload, endpoint="infer"):
        seen.append("Authorization" in headers)
        return None, "timeout"
    monkeypatch.setattr(mg, "_space_call_once", once)
    monkeypatch.setenv("HF_TOKEN", "hf_dummy")
    assert await mg._space_call(None, "x/y", ["p"]) == (None, "timeout")
    assert seen == [True]
    seen.clear()
    assert await mg._space_call(None, "x/y", ["p"], token="", anon_fallback=False) == (None, "timeout")
    assert seen == [False]


async def test_failed_kontext_cools_down_and_reroll_skips_it(monkeypatch):
    calls = []

    async def call(*a, **k):
        calls.append(1)
        return None, "failed"
    monkeypatch.setattr(mg, "_space_call", call)
    assert await mg.hfspace_transform(None, _png(), "as a pirate") == (None, "failed")
    assert await mg.hfspace_transform(None, _png(), "as a pirate") == (None, "cooling")
    assert len(calls) == 1


async def test_cpu_fallback_payload_and_chain(monkeypatch):
    got = {}

    async def space(*a, **k): return None, "failed"
    async def call(session, space, payload, **k):
        got.update(space=space, payload=payload, k=k)
        return _png(), None
    monkeypatch.setattr(mg, "hfspace_transform", space)
    monkeypatch.setattr(mg, "_space_call", call)
    data, backend, trail = await mg.transform_chain(None, _png(), "as a pirate", seed=7)
    assert backend == "sdxlcpu" and data and trail == [("hfspace", "failed")]
    assert got["space"] == mg.SDXL_CPU_SPACE and got["k"]["endpoint"] == "predict" and got["k"]["token"] == ""
    assert got["payload"][0].endswith("fully clothed, SFW.") and got["payload"][2] == 7 and isinstance(got["payload"][2], int) and got["payload"][3] == mg.SDXL_CPU_STRENGTH
    assert "SDXL" in mg.BACKEND_LABELS["sdxlcpu"]


async def test_hf_402_is_remembered(monkeypatch):
    mg._cool("hf402", mg.HF_402_COOLDOWN)
    monkeypatch.setenv("HF_TOKEN", "hf_dummy")
    assert await mg.hf_transform(None, _png(), "as a pirate") == (None, "http_402")
