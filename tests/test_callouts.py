"""LLM callouts: validation, settings, spend cap, fallbacks, the queue, and the transcript.
No network: a fake OpenAI client stands in for the provider."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from jebcom.callouts import (PERSONAS, CalloutRunner, CalloutService, Transcript, build_messages,
                             clean_line, resolve_settings, validate_line)
from jebcom.events import MissionMonitor
from jebcom.prices import SpendLedger
from jebcom.telemetry import interpolate, load_fixture

KEY = "sk-test-SECRET-123456"
EVENT = {"type": "max_q", "caption": "Max-Q: 24.5 kPa at 5.2 km",
         "numbers": {"q_kpa": 24.5, "altitude_km": 5.2, "speed_ms": 312}}


# ---------------------------------------------------------------- fakes

class AuthenticationError(Exception):
    pass


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class BadRequestError(Exception):
    pass


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(list=lambda: [SimpleNamespace(id="b-model"), SimpleNamespace(id="a-model")])

    def _create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        text, pt, ct = r if isinstance(r, tuple) else (r, 400, 30)
        usage = None if pt is None else SimpleNamespace(prompt_tokens=pt, completion_tokens=ct)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))], usage=usage)


def make_service(replies, tmp_path=None, **llm_over):
    llm = {"provider": "deepseek", "model": "deepseek-flash", "api_keys": {"deepseek": KEY},
           "spend_cap_usd": 1.0, "timeout_s": 6.0, "price_table": {}}
    llm.update(llm_over)
    config = {"llm": llm, "persona": "calm_flight_director"}
    client = FakeClient(replies)
    ledger = SpendLedger(tmp_path / "spend.json" if tmp_path else None)
    service = CalloutService(lambda: config, ledger, client_factory=lambda s: client)
    return service, client, ledger, config


# ---------------------------------------------------------------- validation

def test_a_line_using_only_the_given_numbers_passes():
    ok, line, _ = validate_line("Houston, max-Q at 24.5 kPa, 5.2 kilometers. Looking good.", EVENT["caption"], EVENT["numbers"])
    assert ok and line.startswith("Houston")


def test_rounding_a_given_number_is_fine_but_a_new_number_is_not():
    assert validate_line("Max-Q, about 25 kPa.", EVENT["caption"], EVENT["numbers"])[0]
    ok, _, why = validate_line("Max-Q at 31 kPa.", EVENT["caption"], EVENT["numbers"])
    assert not ok and "31" in why
    assert not validate_line("Max-Q at 24.9 kPa.", EVENT["caption"], EVENT["numbers"])[0]   # extra precision invented


def test_km_and_meters_are_interchangeable_for_distance_values_only():
    nums = {"altitude_km": 55.3, "speed_ms": 1654, "to_stage": 2}
    assert validate_line("At 55,300 meters.", "x", nums)[0]
    assert validate_line("Speed 1.65 kilometers per second.", "x", nums)[0]
    assert not validate_line("Stage 2000.", "x", nums)[0]                 # stage numbers are not scaled


def test_spelled_out_numbers_are_checked_too():
    assert validate_line("Max-Q at twenty four point five kilopascals.", "x", {"q": 24.5}) [0] is False  # "point" splits it
    assert validate_line("Stage two, looking good.", "x", {"to_stage": 2})[0]
    ok, _, why = validate_line("Stage three, looking good.", "x", {"to_stage": 2})
    assert not ok and "3" in why
    assert validate_line("One moment, flight. Looking good.", "x", {})[0]    # a lone "one" is just a word
    assert validate_line("Fifty five kilometers.", "x", {"altitude_km": 55.0})[0]


def test_caption_numbers_count_as_given():
    assert validate_line("Max-Q at 24.5 kPa.", "Max-Q: 24.5 kPa at 5.2 km", {})[0]


def test_vessel_name_digits_count_as_given():
    assert validate_line("Rocket 2 is off the pad.", "Liftoff", {"vessel": "Rocket 2"})[0]


def test_empty_too_long_markdown_and_emoji():
    assert validate_line("", "x", {})[0] is False
    assert validate_line("word " * 60, "x", {})[0] is False
    assert clean_line('**"Max-Q, looking good!"** \U0001F680') == "Max-Q, looking good!"


# ---------------------------------------------------------------- prompt and settings

def test_prompt_has_persona_and_numbers_and_personas_differ_but_numbers_do_not():
    a = build_messages("calm_flight_director", EVENT)
    b = build_messages("panicking_intern", EVENT)
    assert "Calm Flight Director" in a[0]["content"] and "Panicking Intern" in b[0]["content"]
    assert a[1]["content"] == b[1]["content"]                           # same numbers either way
    assert "24.5" in a[1]["content"] and "never invent" in a[0]["content"].lower()
    assert set(PERSONAS) == {"calm_flight_director", "panicking_intern"}


def test_base_url_only_applies_to_custom_and_keys_are_per_provider():
    cfg = {"llm": {"provider": "openai", "base_url": "https://evil.example/v1",
                   "api_keys": {"deepseek": "ds-key-abcdef", "openai": "oa-key-abcdef"}}}
    s = resolve_settings(cfg)
    assert s.base_url == "https://api.openai.com/v1" and s.api_key == "oa-key-abcdef"
    cfg["llm"]["provider"] = "gemini"                                     # no Gemini key: must not borrow another
    assert resolve_settings(cfg).api_key == ""
    cfg["llm"]["provider"] = "custom"
    assert resolve_settings(cfg).base_url == "https://evil.example/v1"


def test_local_providers_are_free_without_a_key_and_localhost_custom_counts_as_local():
    s = resolve_settings({"llm": {"provider": "lmstudio"}})
    assert s.local and s.api_key == "lm-studio" and s.base_url == "http://127.0.0.1:1234/v1"
    assert resolve_settings({"llm": {"provider": "ollama"}}).base_url == "http://127.0.0.1:11434/v1"
    assert resolve_settings({"llm": {"provider": "custom", "base_url": "http://localhost:8080/v1"}}).local
    assert not resolve_settings({"llm": {"provider": "custom", "base_url": "https://api.example.com/v1"}}).local


def test_default_is_a_cheap_cloud_preset():
    s = resolve_settings({})
    assert s.provider == "deepseek" and s.model == "deepseek-flash" and not s.local


# ---------------------------------------------------------------- the call

def test_good_reply_is_returned_priced_and_added_to_the_ledger(tmp_path):
    service, client, ledger, _ = make_service(["Max-Q at 24.5 kPa, 5.2 kilometers. Looking good."], tmp_path)
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "ok" and r.text.startswith("Max-Q at 24.5")
    assert r.cost_usd == pytest.approx(400 * 0.30e-6 + 30 * 1.20e-6)
    assert ledger.spent == pytest.approx(r.cost_usd)
    assert client.calls[0]["model"] == "deepseek-flash" and client.calls[0]["max_tokens"] == 120
    assert "temperature" not in client.calls[0]


def test_invented_number_is_discarded_but_still_billed(tmp_path):
    service, _, ledger, _ = make_service(["Max-Q at 31 kPa, flight."], tmp_path)
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "discarded" and r.text is None and "31" in r.note
    assert ledger.spent > 0


def test_no_key_means_no_call_and_no_spend():
    service, client, ledger, _ = make_service([], api_keys={})
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "no_key" and client.calls == [] and ledger.spent == 0
    assert service.state() == "no_key"


def test_unknown_cloud_model_is_refused_until_a_price_is_entered():
    service, client, _, config = make_service(["Max-Q at 24.5 kPa."], model="brand-new-model")
    assert service.call(EVENT, "calm_flight_director").status == "unpriced" and client.calls == []
    config["llm"]["price_table"] = {"brand-new-model": [1.0, 2.0]}
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "ok" and r.cost_usd == pytest.approx(400e-6 + 60e-6)


def test_spend_cap_stops_calls_and_nothing_more_is_billed(tmp_path):
    service, client, ledger, config = make_service(["Max-Q at 24.5 kPa.", "Max-Q at 24.5 kPa."], tmp_path)
    assert service.call(EVENT, "calm_flight_director").status == "ok"
    spent = ledger.spent
    config["llm"]["spend_cap_usd"] = spent + 1e-6                        # next worst case would pass the cap
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "cap" and len(client.calls) == 1 and ledger.spent == spent
    assert service.state() == "cap"
    config["llm"]["spend_cap_usd"] = 1.0                                  # raise the cap: works again
    assert service.state() == "ok"


def test_provider_errors_fall_back_with_a_plain_message_that_never_contains_the_key():
    for exc, expect in [(AuthenticationError(f"Incorrect API key provided: {KEY}"), "rejected the API key"),
                        (APITimeoutError("timed out"), "longer than 6 seconds"),
                        (APIConnectionError("boom"), "Could not reach api.deepseek.com")]:
        service, _, ledger, _ = make_service([exc])
        r = service.call(EVENT, "calm_flight_director")
        assert r.status == "error" and expect in r.note and KEY not in r.note
        assert service.last_error == r.note and service.state() == "error"
        assert ledger.spent == 0


def test_error_clears_after_a_good_call():
    service, _, _, _ = make_service([APITimeoutError("x"), "Max-Q at 24.5 kPa."])
    assert service.call(EVENT, "calm_flight_director").status == "error"
    assert service.call(EVENT, "calm_flight_director").status == "ok" and service.last_error == ""


def test_missing_usage_is_billed_at_the_worst_case():
    service, _, ledger, _ = make_service([("Max-Q at 24.5 kPa.", None, None)])
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "ok" and r.completion_tokens == 120 and ledger.spent > 0


def test_wait_time_is_used_and_limited_to_a_sane_range():
    assert resolve_settings({"llm": {"timeout_s": 20}}).timeout_s == 20
    assert resolve_settings({"llm": {"timeout_s": 0.1}}).timeout_s == 2
    assert resolve_settings({"llm": {"timeout_s": 9999}}).timeout_s == 60
    assert resolve_settings({"llm": {"timeout_s": "junk"}}).timeout_s == 6
    assert resolve_settings({}).timeout_s == 6


def test_reasoning_effort_is_only_sent_to_xai_and_only_when_chosen():
    xai = {"provider": "xai", "model": "grok-4.3", "api_keys": {"xai": KEY}, "reasoning_effort": "none"}
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa."], **xai)
    service.call(EVENT, "calm_flight_director")
    assert client.calls[0]["extra_body"] == {"reasoning_effort": "none"}

    service, client, _, _ = make_service(["Max-Q at 24.5 kPa."], **dict(xai, reasoning_effort=""))
    service.call(EVENT, "calm_flight_director")
    assert "extra_body" not in client.calls[0]                 # model default: nothing is sent

    service, client, _, _ = make_service(["Max-Q at 24.5 kPa."], **dict(xai, provider="deepseek",
                                         model="deepseek-flash", api_keys={"deepseek": KEY}))
    service.call(EVENT, "calm_flight_director")
    assert "extra_body" not in client.calls[0]                 # a setting left over from xAI never leaks out
    assert resolve_settings({"llm": {"provider": "xai", "reasoning_effort": "extreme"}}).reasoning_effort == ""


def test_thinking_tokens_reported_outside_completion_tokens_are_still_billed():
    # xAI can report thinking tokens separately; total_tokens - prompt_tokens covers them.
    service, client, ledger, _ = make_service([])
    resp_usage = SimpleNamespace(prompt_tokens=300, completion_tokens=20, total_tokens=520)
    client.replies = [("Max-Q at 24.5 kPa.", 300, 20)]
    orig = client._create

    def with_total(**kw):
        r = orig(**kw)
        r.usage = resp_usage
        return r

    client.chat.completions.create = with_total
    r = service.call(EVENT, "calm_flight_director")
    assert r.completion_tokens == 220                          # 520 - 300, not 20
    assert r.cost_usd == pytest.approx(300 * 0.30e-6 + 220 * 1.20e-6)


def test_openai_provider_uses_max_completion_tokens_and_retries_the_other_name_on_a_400():
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa."], provider="openai", model="gpt-6-luna",
                                         api_keys={"openai": KEY})
    service.call(EVENT, "calm_flight_director")
    assert "max_completion_tokens" in client.calls[0] and "max_tokens" not in client.calls[0]

    service, client, _, _ = make_service([BadRequestError("Unsupported parameter: 'max_tokens'"), "Max-Q at 24.5 kPa."],
                                         provider="deepseek")
    assert service.call(EVENT, "calm_flight_director").status == "ok"
    assert "max_tokens" in client.calls[0] and "max_completion_tokens" in client.calls[1]


def test_local_model_costs_nothing_needs_no_key_and_is_skipped_while_offline(tmp_path):
    service, client, ledger, _ = make_service(["Max-Q at 24.5 kPa."], tmp_path, provider="lmstudio",
                                              model="qwen-1.5b", api_keys={})
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "ok" and r.cost_usd == 0 and ledger.spent == 0
    assert service.status(False)["spent_usd"] == 0 and not service.status(False)["has_key"]
    service.local_reachable = False
    assert service.call(EVENT, "calm_flight_director").status == "offline" and len(client.calls) == 1


def test_a_local_connection_failure_marks_the_server_offline():
    service, _, _, _ = make_service([APIConnectionError("refused")], provider="ollama", api_keys={})
    r = service.call(EVENT, "calm_flight_director")
    assert r.status == "error" and "Ollama" in r.note and service.local_reachable is False
    assert service.state() == "offline"


def test_vram_warning_only_for_a_local_model_while_krpc_is_connected():
    local, *_ = make_service([], provider="lmstudio", api_keys={})
    cloud, *_ = make_service([])
    assert local.status(True)["vram_warning"] and not local.status(False)["vram_warning"]
    assert not cloud.status(True)["vram_warning"]


def test_persona_changes_the_prompt_but_not_the_numbers():
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa.", "Max-Q at 24.5 kPa."])
    service.call(EVENT, "calm_flight_director")
    service.call(EVENT, "panicking_intern")
    a, b = client.calls
    numbers = lambda call: [ln for ln in call["messages"][1]["content"].splitlines() if ln.startswith("Numbers:")]  # noqa: E731
    assert a["messages"][0] != b["messages"][0]              # a different persona prompt...
    assert numbers(a) == numbers(b) and numbers(a)           # ...but exactly the same numbers


def test_status_never_contains_the_key():
    service, *_ = make_service([])
    assert KEY not in json.dumps(service.status(False))
    assert service.status(False)["has_key"] is True


def test_list_models_needs_a_key_and_is_sorted():
    service, *_ = make_service([])
    assert service.list_models() == ["a-model", "b-model"]
    nokey, *_ = make_service([], api_keys={})
    with pytest.raises(ValueError):
        nokey.list_models()


# ---------------------------------------------------------------- queue, runner, transcript

def liftoff_monitor():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 6.5):
        mon.process(interpolate(samples, t))
    return mon


def entry_of(mon):
    return mon.read(None, 0)[2][0]


def run_runner(runner, seconds=0.3):
    async def go():
        task = asyncio.create_task(runner.run())
        await asyncio.sleep(seconds)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    asyncio.run(go())


def test_runner_attaches_the_radio_line_and_writes_the_transcript(tmp_path):
    mon = liftoff_monitor()
    service, _, _, _ = make_service(["Liftoff, flight. Looking good."])
    runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director")
    entry = entry_of(mon)
    runner.submit(entry, mon.epoch)
    assert entry_of(mon)["callout"]["status"] == "pending"               # caption is already there, radio line pending
    run_runner(runner)
    e = entry_of(mon)
    assert e["callout"]["status"] == "ok" and e["callout"]["text"] == "Liftoff, flight. Looking good."
    lines = [json.loads(x) for x in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [x["kind"] for x in lines] == ["event", "callout"]
    assert lines[0]["caption"] == "Liftoff" and lines[1]["text"] == "Liftoff, flight. Looking good."
    assert KEY not in json.dumps(lines)


def test_runner_without_a_key_logs_the_caption_and_marks_the_line_off(tmp_path):
    mon = liftoff_monitor()
    service, client, _, _ = make_service([], api_keys={})
    runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director")
    runner.submit(entry_of(mon), mon.epoch)
    assert entry_of(mon)["callout"]["status"] == "no_key" and client.calls == []
    assert [json.loads(x)["kind"] for x in next(tmp_path.glob("*.jsonl")).read_text().splitlines()] == ["event"]


def test_runner_drops_the_oldest_when_too_many_pile_up(tmp_path):
    mon = MissionMonitor()
    service, _, _, _ = make_service([])
    runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director")
    samples = load_fixture("launch")
    mon.process(interpolate(samples, 0.0))
    mon.process(interpolate(samples, 6.5))
    # push six fake entries straight into the queue limit
    base = entry_of(mon)
    for i in range(6):
        e = dict(base, id=100 + i)
        mon.entries.append(dict(e, rev=mon.rev + 1, callout=None))
        runner.submit(e, mon.epoch)
    statuses = {e["id"]: e["callout"]["status"] for e in mon.entries if e["id"] >= 100}
    assert [i for i, s in statuses.items() if s == "skipped"] == [100, 101]
    assert [i for i, s in statuses.items() if s == "pending"] == [102, 103, 104, 105]


def test_runner_skips_work_for_a_flight_that_was_cleared(tmp_path):
    mon = liftoff_monitor()
    service, client, _, _ = make_service(["Liftoff, flight."])
    runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director")
    runner.submit(entry_of(mon), mon.epoch)
    mon.reset()
    run_runner(runner)
    assert client.calls == []


def test_transcript_starts_a_new_file_for_each_flight(tmp_path):
    tr = Transcript(tmp_path)
    tr.write(1, {"kind": "event", "id": 1})
    tr.write(1, {"kind": "event", "id": 2})
    tr.write(2, {"kind": "event", "id": 1})
    files = sorted(tmp_path.glob("*.jsonl"))
    assert len(files) == 2
    assert sorted(len(f.read_text().splitlines()) for f in files) == [1, 2]
