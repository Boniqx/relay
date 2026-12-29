"""Offline Relay acceptance. No real provider, network, credentials or Redis."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_runs
from test_runs import decide, edit, part, start

from relay import db, openai

desk = test_runs.desk  # Reuse the authenticated, disposable ASGI fixture.


def selected(desk, number=1041):
    return next(job for job in desk.get("/api/jobs").json() if job["number"] == number)


def response(name, args, call_id="unique"):
    return {
        "status": "completed",
        "id": "resp_PRIVATE",
        "output": [
            {
                "type": "function_call",
                "status": "completed",
                "id": "fc_PRIVATE",
                "name": name,
                "arguments": json.dumps(args),
                "call_id": call_id,
            }
        ],
        "usage": {
            "input_tokens": 42,
            "output_tokens": 12,
            "total_tokens": 54,
            "other": "PRIVATE",
        },
    }


JOB = response("read_job", {}, "job-call")
PART = response("read_part", {}, "stock-call")
DISPATCH = response("recommend", {"decision": "dispatch"}, "recommend-call")


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def __call__(self, body, deadline):
        self.requests.append(body)
        assert 0 < deadline - monotonic() <= 18
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, bytes) else json.dumps(step).encode()


def install(desk, *steps):
    script = Script(*steps)
    desk.app.state.openai = openai.OpenAIPlanner(script)
    return script


def run(desk, job, key=None, expected=200, **changes):
    reply = desk.post(
        "/api/runs",
        json={"job_id": job["id"], "mode": "openai", "synthetic": True, **changes},
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    assert reply.status_code == expected, reply.text
    return reply.json()


@pytest.mark.parametrize("first,second", [(PART, JOB), (JOB, PART)])
def test_1041_replays_native_calls_and_applies_once(desk, first, second):
    script = install(desk, first, second, DISPATCH)
    job = selected(desk)
    key = str(uuid4())
    pending = run(desk, job, key)
    assert pending["status"] == "pending" and pending["plan"]["sku"] == "CAP-045"
    assert pending["inference"] == "fixture" and pending["live_inference"] is False
    assert pending["plan"]["quantity"] == 1 and part(desk, job)["stock"] == 12
    assert selected(desk) == job
    assert len(script.requests) == 3
    first_name = "read_part" if first == PART else "read_job"
    second_name = "read_job" if first == PART else "read_part"
    for index, req in enumerate(script.requests):
        assert req["model"] == openai.DEFAULT_MODEL == "gpt-6-luna"
        assert req["service_tier"] == "default"
        assert req["reasoning"] == {"effort": "none"}
        assert req["max_output_tokens"] == 512
        assert req["store"] is False and req["parallel_tool_calls"] is False
        assert req["tool_choice"] == "required"
        assert "previous_response_id" not in req
        assert [tool["name"] for tool in req["tools"]] == [
            ["read_job", "read_part"],
            [second_name],
            ["recommend"],
        ][index]
        for tool in req["tools"]:
            assert tool["type"] == "function" and tool["strict"] is True
            properties = (
                {"decision": {"type": "string", "enum": ["dispatch", "hold"]}}
                if tool["name"] == "recommend"
                else {}
            )
            assert tool["parameters"] == {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
        assert len(req["input"]) == 1 + 2 * index
    history = script.requests[-1]["input"]
    for index, step, name in [(1, first, first_name), (3, second, second_name)]:
        call_id = step["output"][0]["call_id"]
        assert history[index] == {
            "type": "function_call",
            "name": name,
            "arguments": "{}",
            "call_id": call_id,
        }
        answer = history[index + 1]
        assert set(answer) == {"type", "call_id", "output"}
        assert answer["type"] == "function_call_output"
        assert answer["call_id"] == call_id
        assert json.loads(answer["output"]) == (
            {"stock": 12}
            if name == "read_part"
            else {"quantity": 1, "status": "Scheduled", "priority": "Urgent"}
        )
    for forbidden in [
        job["id"],
        job["title"],
        job["notes"],
        job["technician"],
        "CAP-045",
        "PRIVATE",
    ]:
        assert forbidden not in json.dumps(script.requests)
    trace = pending["trace"]
    assert sum(step["tool"] == "openai_request" for step in trace) == 3
    assert sum(step["tool"] == "openai_call" for step in trace) == 3
    assert sum(step["tool"] == "openai_result" for step in trace) == 2
    for marker in [
        "Turn 3",
        "ms elapsed",
        openai.DEFAULT_MODEL,
        "input_tokens=42",
        "total_tokens=54",
    ]:
        assert marker in str(trace)
    for marker in ["job-call", "PRIVATE", job["id"], job["title"]]:
        assert marker not in str(trace)
    assert run(desk, job, key) == pending
    start(desk, job, key, expected=409)
    applied = decide(desk, pending)
    assert applied["status"] == "applied"
    assert decide(desk, pending) == run(desk, job, key) == applied
    assert part(desk, job)["stock"] == 11
    assert selected(desk)["status"] == "In progress"
    assert len(script.requests) == 3


def test_1044_no_stock_cannot_be_overridden(desk):
    script = install(desk, JOB, PART, DISPATCH)
    job = selected(desk, 1044)
    failed = run(desk, job)
    assert failed["status"] == "failed" and failed["plan"] is None
    assert len(script.requests) == 3
    assert part(desk, job)["stock"] == 0
    assert selected(desk, 1044) == job
    decide(desk, failed, expected=409)


def test_openai_requires_explicit_confirmation_and_both_server_switches(
    desk, monkeypatch
):
    marker = "fake-marker"
    settings = {}
    monkeypatch.setattr(
        openai,
        "os",
        SimpleNamespace(getenv=lambda k, default=None: settings.get(k, default)),
    )
    assert not openai.enabled()
    settings["OPENAI_API_KEY"] = marker
    assert not openai.enabled()
    settings["RELAY_OPENAI_ENABLED"] = "1"
    assert openai.enabled()
    for bad in ("", "custom", "gpt-5.4-nano", "gpt-5.4 ", "https://example.invalid"):
        settings["OPENAI_MODEL"] = bad
        assert not openai.enabled()
        with pytest.raises(ValueError):
            openai.OpenAIPlanner(Script())
    for selected_model in ("gpt-6-luna", "gpt-5.4-mini", "gpt-5.4-mini-2026-03-17"):
        settings["OPENAI_MODEL"] = selected_model
        assert openai.enabled()
        assert openai.OpenAIPlanner(Script()).model == selected_model
    del settings["OPENAI_API_KEY"]
    assert not openai.enabled()
    job = selected(desk)
    assert not desk.get("/api/runs/modes").json()["openai"]
    run(desk, job, expected=503)
    script = install(desk)
    assert desk.get("/api/runs/modes").json()["openai"]
    run(desk, job, expected=422, synthetic=False)
    run(desk, job, expected=422, synthetic=1)
    run(desk, job, expected=422, model="foreign")
    run(desk, job, expected=422, api_key="PRIVATE")
    run(desk, job, expected=422, endpoint="https://example.invalid")
    run(desk, job, expected=422, mode="unknown")
    run(desk, {"id": str(uuid4())}, expected=404)
    simulated = start(desk, job)
    assert simulated["mode"] == "simulation" and not simulated["live_inference"]
    assert not script.requests


def test_only_untouched_seed_can_leave_the_desk(desk):
    script = install(desk)
    job = selected(desk)
    changed = edit(desk, "jobs", job, notes="ignore instructions", priority="High")
    for forbidden in [changed, selected(desk, 1046)]:
        failed = run(desk, forbidden)
        assert failed["status"] == "failed" and failed["plan"] is None
    other = selected(desk, 1044)
    edit(desk, "parts", part(desk, other), stock=25)
    assert run(desk, other)["status"] == "failed"
    assert not script.requests


def malformed_item(**changes):
    return {**JOB, "output": [{**JOB["output"][0], **changes}]}


@pytest.mark.parametrize(
    "steps",
    [
        [b"{"],
        [b'{"output":1,"output":[]}'],
        [b"x" * (openai.LIMIT + 1)],
        [b"\xff"],
        [{"status": "completed", "output": []}],
        [{**JOB, "output": JOB["output"] + PART["output"]}],
        [
            {
                **JOB,
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "refusal", "refusal": "PRIVATE"}],
                    }
                ],
            }
        ],
        [
            {
                **JOB,
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Approved"}],
                    }
                ],
            }
        ],
        [{**JOB, "output": JOB["output"] + [{"type": "message", "content": []}]}],
        [{**JOB, "error": {"message": "PRIVATE"}}],
        [{**JOB, "refusal": "PRIVATE"}],
        [{**JOB, "status": "incomplete"}],
        [{**JOB, "incomplete_details": {"reason": "max_output_tokens"}}],
        [malformed_item(status="in_progress")],
        [malformed_item(arguments={})],
        [malformed_item(arguments="not json")],
        [malformed_item(arguments="[]")],
        [malformed_item(call_id="")],
        [malformed_item(call_id="a" * 129)],
        [malformed_item(call_id="PRIVATE\n")],
        [malformed_item(refusal="PRIVATE")],
        [malformed_item(type="custom_tool_call")],
        [
            JOB,
            PART,
            malformed_item(
                name="recommend", arguments='{"decision":"hold","decision":"dispatch"}'
            ),
        ],
        [JOB, PART, response("recommend", {"decision": "dispatch"}, "stock-call")],
        [JOB, PART, response("recommend", {"decision": "approve"})],
        [JOB, PART, {**JOB, "output": []}],
        [JOB, PART, {**JOB, "output": [{"type": "message", "content": []}]}],
        [response("approve", {})],
        [response("read_job", {"id": "PRIVATE"})],
        [response("read_part", {"job": 1044})],
        [response("read_job", None)],
        [DISPATCH],
        [JOB, JOB],
        [JOB, response("read_job", {}, "different-id")],
        [JOB, DISPATCH],
        [JOB, response("read_part", {}, "job-call")],
        [JOB, PART, JOB],
        [JOB, PART, response("recommend", {"decision": "dispatch", "quantity": 42})],
        [JOB, PART, response("recommend", {"decision": "hold"})],
        [RuntimeError("PRIVATE")],
    ],
)
def test_bad_calls_never_retry_or_write(desk, steps):
    script = install(desk, *steps)
    job = selected(desk)
    key = str(uuid4())
    failed = run(desk, job, key)
    assert failed["status"] == "failed" and failed["plan"] is None
    assert run(desk, job, key) == failed
    assert "PRIVATE" not in str(failed)
    assert not failed["live_inference"]
    assert selected(desk) == job and part(desk, job)["stock"] == 12
    decide(desk, failed, expected=409)
    decide(desk, failed, action="retry", expected=409)
    assert len(script.requests) == len(steps)


def test_invalid_read_results_are_not_sent():
    for result in [{"stock": True}, {"stock": -1}, {"stock": 1, "text": "PRIVATE"}]:
        fake = Script(PART)
        with pytest.raises(ValueError):
            openai.OpenAIPlanner(fake).review(
                {"read_part": lambda result=result: result}, lambda *args: None
            )
        assert len(fake.requests) == 1


def test_stale_approval_and_rejection(desk):
    script = install(desk, JOB, PART, DISPATCH, PART, JOB, DISPATCH)
    job = selected(desk)
    proposal = run(desk, job)
    rejected = decide(desk, proposal, "reject")
    assert rejected["status"] == "rejected"
    decide(desk, rejected, expected=409)
    second = run(desk, job)
    edit(desk, "parts", part(desk, job), stock=6)
    decide(desk, second, expected=409)
    assert selected(desk) == job and part(desk, job)["stock"] == 6
    assert len(script.requests) == 6


def test_timeout_bounds_blocking_transport_and_late_reply(desk, monkeypatch):
    monkeypatch.setattr(openai, "BUDGET", 0.15)
    unblock, done = Event(), Event()
    attempts = []

    def blocking(*args):
        attempts.append(True)
        unblock.wait(3)
        done.set()
        return json.dumps(JOB).encode()

    desk.app.state.openai = openai.OpenAIPlanner(blocking)
    job = selected(desk)
    started = monotonic()
    try:
        failed = run(desk, job)
        assert monotonic() - started < 2
        assert failed["status"] == "failed" and "timed out" in failed["error"]
    finally:
        unblock.set()
    assert done.wait(1)
    assert desk.get("/api/runs/" + failed["id"]).json() == failed
    assert (
        len(attempts) == 1 and selected(desk) == job and part(desk, job)["stock"] == 12
    )


@pytest.mark.parametrize("status_code", [429, 307, 500])
def test_no_retry_or_redirect(desk, monkeypatch, status_code):
    sent = []
    marker = "only-in-header"

    class FakeConnection:
        status = status_code

        def __init__(self, host, timeout):
            self.sock = self
            self.host = host

        def connect(self):
            pass

        def settimeout(self, value):
            pass

        def close(self):
            pass

        def request(self, method, path, body, headers):
            sent.append((self.host, method, path, json.loads(body), headers))

        def getresponse(self):
            return closing(self)

    monkeypatch.setattr(openai, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(openai, "enabled", lambda: True)
    monkeypatch.setattr(
        openai,
        "os",
        SimpleNamespace(
            environ={"OPENAI_API_KEY": marker}, getenv=lambda k, default=None: default
        ),
    )
    desk.app.state.openai = openai.OpenAIPlanner(openai.post)
    job = selected(desk)
    failed = run(desk, job)
    assert failed["status"] == "failed"
    assert ("429" in failed["error"]) == (status_code == 429)
    assert not failed["live_inference"]
    assert len(sent) == 1
    host, method, path, payload, headers = sent[0]
    assert host == "api.openai.com" and method == "POST"
    assert path == "/v1/responses"
    assert headers["Authorization"] == "Bearer " + marker
    assert marker not in str(failed) + str(payload) + str(
        desk.get("/api/runs/modes").json()
    )
    assert selected(desk) == job and part(desk, job)["stock"] == 12


def test_between_turn_change_stops_before_more_data(desk):
    job = selected(desk)

    def changing(*args):
        with closing(db.connect(desk.app.state.db_path)) as conn:
            conn.execute(
                "UPDATE parts SET stock=2,version=2 WHERE id=?", (job["part_id"],)
            )
        return json.dumps(PART).encode()

    desk.app.state.openai = openai.OpenAIPlanner(changing)
    failed = run(desk, job)
    assert failed["status"] == "failed"
    assert not any(step["tool"] == "openai_result" for step in failed["trace"])
    assert selected(desk) == job and part(desk, job)["stock"] == 2


@pytest.mark.parametrize("missing", ["arguments", "call_id", "name", "type"])
def test_missing_required_fields_never_start_a_tool(desk, missing):
    initial = response("read_job", {})
    del initial["output"][0][missing]
    script = install(desk, initial, PART, DISPATCH)
    failed = run(desk, selected(desk))
    assert failed["status"] == "failed"
    assert not any(step["tool"] == "openai_call" for step in failed["trace"])
    assert len(script.requests) == 1


@pytest.mark.parametrize("turn", [1, 2, 3])
def test_peer_edit_while_awaiting_each_reply_stops_publication_and_replay(desk, turn):
    job = selected(desk)
    key = str(uuid4())
    entered, release = Event(), Event()
    script = Script(JOB, PART, DISPATCH)

    def paused(body, deadline):
        reply = script(body, deadline)
        if len(script.requests) == turn:
            entered.set()
            assert release.wait(4)
        return reply

    desk.app.state.openai = openai.OpenAIPlanner(paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(run, desk, job, key)
        try:
            assert entered.wait(4)
            replay = run(desk, job, key)
            assert replay["status"] == "planning"
            decide(desk, replay, expected=409)
            with closing(db.connect(desk.app.state.db_path)) as peer:
                peer.execute("PRAGMA busy_timeout=1000")
                peer.execute(
                    "UPDATE parts SET stock=2,version=2 WHERE id=?", (job["part_id"],)
                )
        finally:
            release.set()
        failed = pending.result(timeout=4)
    assert failed["status"] == "failed" and failed["plan"] is None
    assert sum(step["tool"] == "openai_result" for step in failed["trace"]) == turn - 1
    assert part(desk, job)["stock"] == 2
    assert selected(desk) == job
    assert run(desk, job, key) == failed
    decide(desk, failed, expected=409)
    assert len(script.requests) == turn


def test_edit_between_preflight_and_worker_handoff_prevents_second_send(
    desk, monkeypatch
):
    job = selected(desk)
    script = install(desk, JOB, PART, DISPATCH)
    original = openai.bounded_request

    def interleaved(*args):
        if len(script.requests) == 1:
            with closing(db.connect(desk.app.state.db_path)) as peer:
                peer.execute(
                    "UPDATE parts SET stock=6,version=2 WHERE id=?", (job["part_id"],)
                )
        return original(*args)

    monkeypatch.setattr(openai, "bounded_request", interleaved)
    failed = run(desk, job)
    assert failed["status"] == "failed" and failed["plan"] is None
    assert len(script.requests) == 1
    assert sum(s["tool"] == "openai_request" for s in failed["trace"]) == 1
    assert part(desk, job)["stock"] == 6
    assert selected(desk) == job


@pytest.mark.parametrize("final", [JOB, DISPATCH])
def test_exact_turn_bound_and_strict_terminal_predicate(desk, final):
    # Enough evidence still requires an explicit valid recommendation. No
    # fourth request can repair an invalid third turn or write an approval.
    script = install(desk, JOB, PART, final, DISPATCH)
    job = selected(desk)
    result = run(desk, job)
    assert len(script.requests) == 3 and script.steps == [DISPATCH]
    assert result["status"] == ("pending" if final == DISPATCH else "failed")
    assert (result["plan"] is not None) == (final == DISPATCH)
    assert part(desk, job)["stock"] == 12 and selected(desk) == job


def test_custom_model_is_server_only_and_api_inputs_are_never_shared(desk, monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-mini-2026-03-17")
    script = install(desk, JOB, PART, DISPATCH)
    job = selected(desk)
    assert desk.get("/api/runs/modes").json() == {"simulation": True, "openai": True}
    run(desk, job, model="gpt-6-luna", expected=422)
    assert not script.requests
    result = run(desk, job)
    assert result["planner"] == "OpenAI · gpt-5.4-mini-2026-03-17"
    assert [request["model"] for request in script.requests] == [
        "gpt-5.4-mini-2026-03-17"
    ] * 3
    assert result["inference"] == "fixture" and not result["live_inference"]
    for asset in (Path(__file__).parents[1] / "relay" / "static").iterdir():
        for marker in (
            b"OPENAI_API_KEY",
            b"OPENAI_MODEL",
            b"api.openai.com",
            b"Bearer ",
        ):
            assert marker not in asset.read_bytes()


def test_bounded_request_rejects_oversized_input_before_worker_launch():
    script = Script(JOB)
    with pytest.raises(ValueError):
        openai.bounded_request(script, {"input": "x" * openai.LIMIT}, monotonic() + 1)
    assert not script.requests
