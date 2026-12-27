"""Phase 7 Server-Sent Events: replay, live delivery and reconnection."""

import asyncio
import json

from memory_store import MemoryStore
from phase7_support import client, new_case, start, wait
from test_runs import queue, seeded

from judge_api.persistence.store import Progress, Terminal
from judge_api.runs.lifecycle import control_event
from judge_api.runs.manager import RunNotifier
from judge_api.runs.stream import event_stream

API = "/api/v1"


def parse(body: str) -> list[dict]:
    """Parse an SSE body into frames of {id, event, data, comment}."""
    frames = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        frame = {}
        for line in block.split("\n"):
            if line.startswith(":"):
                frame["comment"] = line[1:].strip()
            else:
                key, _, value = line.partition(": ")
                frame[key] = value
        if "data" in frame:
            frame["data"] = json.loads(frame["data"])
        frames.append(frame)
    return frames


def test_terminal_run_replays_all_events_and_ends():
    with client() as api:
        case = new_case(api)
        run = wait(api, start(api, case["id"]).json()["id"])
        response = api.get(f"{API}/runs/{run['id']}/stream")
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        frames = parse(response.text)
        assert frames[0] == {"retry": "3000"}
        events = [f for f in frames if "id" in f]
        assert [int(f["id"]) for f in events] == list(
            range(1, run["last_sequence"] + 1)
        )
        assert all(f["data"]["sequence"] == int(f["id"]) for f in events)
        assert events[-1]["data"]["type"] == "workflow.completed"
        end = frames[-1]
        assert end["event"] == "end"
        assert end["data"] == {
            "run_id": run["id"],
            "status": run["status"],
            "last_sequence": run["last_sequence"],
        }


def test_reconnection_resumes_after_last_event_id():
    with client() as api:
        case = new_case(api)
        run = wait(api, start(api, case["id"]).json()["id"])
        url = f"{API}/runs/{run['id']}/stream"
        resumed = parse(api.get(url, headers={"Last-Event-ID": "5"}).text)
        ids = [int(f["id"]) for f in resumed if "id" in f]
        assert ids[0] == 6 and ids[-1] == run["last_sequence"]

        by_query = parse(api.get(url, params={"after": 10}).text)
        assert [int(f["id"]) for f in by_query if "id" in f][0] == 11

        events = api.get(f"{API}/runs/{run['id']}/events", params={"limit": 3}).json()
        uuid_resume = parse(
            api.get(url, headers={"Last-Event-ID": events["items"][2]["event_id"]}).text
        )
        assert [int(f["id"]) for f in uuid_resume if "id" in f][0] == 4

        assert api.get(url, headers={"Last-Event-ID": "nonsense"}).status_code == 400
        unknown = "00000000-0000-0000-0000-000000000000"
        assert api.get(url, headers={"Last-Event-ID": unknown}).status_code == 400
        assert api.get(f"{API}/runs/{unknown}/stream").status_code == 404

        # Duplicate delivery around a reconnection is removed by id.
        overlap = parse(api.get(url, headers={"Last-Event-ID": "3"}).text)
        full = parse(api.get(url).text)
        seen = {}
        for frame in [*full, *overlap]:
            if "id" in frame:
                seen.setdefault(frame["id"], frame["data"]["event_id"])
        assert len(seen) == run["last_sequence"]


def test_event_pages_paginate_deterministically():
    with client() as api:
        case = new_case(api)
        run = wait(api, start(api, case["id"]).json()["id"])
        collected, after = [], 0
        while True:
            page = api.get(
                f"{API}/runs/{run['id']}/events", params={"after": after, "limit": 7}
            ).json()
            collected += page["items"]
            after = page["next_after"]
            assert page["terminal"] is True
            if not page["has_more"]:
                break
        assert [e["sequence"] for e in collected] == list(
            range(1, run["last_sequence"] + 1)
        )


async def collect(stream, frames, stop_after=None):
    async for chunk in stream:
        frames.extend(parse(chunk))
        if stop_after and stop_after(frames):
            return


def test_live_delivery_heartbeats_and_terminal_event():
    store = MemoryStore()
    notifier = RunNotifier()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        claim = await store.claim_next("w", 5)
        disconnected = asyncio.Event()

        async def is_disconnected():
            return disconnected.is_set()

        frames = []
        stream = event_stream(
            store,
            notifier,
            run.id,
            0,
            page=50,
            heartbeat=0.05,
            poll=0.5,
            is_disconnected=is_disconnected,
        )
        task = asyncio.create_task(collect(stream, frames))
        await asyncio.sleep(0.15)  # idle: replayed queued event, then heartbeats
        live = control_event(run.id, 2, "workflow.started", "pending", {})
        await store.save_progress(claim.id, "w", Progress(events=[live]), 5)
        notifier.signal()  # wakes the reader well before its 0.5 s poll
        await asyncio.sleep(0.05)
        delivered_early = any(f.get("id") == "2" for f in frames)
        done = control_event(run.id, 3, "workflow.completed", "report", {})
        await store.finish_run(
            claim.id,
            "w",
            Progress(events=[done]),
            Terminal("completed", "no_further_clarification", None, None, {}),
        )
        notifier.signal()
        await asyncio.wait_for(task, 2)
        return frames, delivered_early

    frames, delivered_early = asyncio.run(scenario())
    assert delivered_early
    assert [f["id"] for f in frames if "id" in f] == ["1", "2", "3"]
    assert any(f.get("comment") == "heartbeat" for f in frames)
    assert frames[-1]["event"] == "end"
    assert frames[-1]["data"]["status"] == "completed"


def test_client_disconnect_stops_the_stream_but_not_the_run():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)

        async def gone():
            return True

        frames = []
        stream = event_stream(
            store,
            RunNotifier(),
            run.id,
            0,
            page=50,
            heartbeat=1,
            poll=1,
            is_disconnected=gone,
        )
        await asyncio.wait_for(collect(stream, frames), 1)
        return run, frames

    run, frames = asyncio.run(scenario())
    assert frames == [{"retry": "3000"}]
    assert store.t.runs[run.id]["status"] == "queued"


def test_slow_consumer_never_blocks_writes_and_memory_is_paged():
    store = MemoryStore()
    reads = []

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        claim = await store.claim_next("w", 5)
        original = store.list_events

        async def counted(run_id, after, limit):
            events, status = await original(run_id, after, limit)
            reads.append(len(events))
            return events, status

        store.list_events = counted

        async def connected():
            return False

        stream = event_stream(
            store,
            RunNotifier(),
            run.id,
            0,
            page=25,
            heartbeat=5,
            poll=0.01,
            is_disconnected=connected,
        )
        first = await stream.__anext__()  # retry header; the reader now stalls
        # The workflow writes 300 events while the subscriber reads nothing.
        batch = [
            control_event(run.id, sequence, "agent.completed", "verification", {})
            for sequence in range(2, 302)
        ]
        await asyncio.wait_for(
            store.save_progress(claim.id, "w", Progress(events=batch), 5), 1
        )
        await store.finish_run(
            claim.id, "w", Progress(), Terminal("completed", None, None, None, {})
        )
        frames = parse(first)
        async for chunk in stream:
            frames.extend(parse(chunk))
        return frames

    frames = asyncio.run(scenario())
    assert [int(f["id"]) for f in frames if "id" in f] == list(range(1, 302))
    assert max(reads) <= 25


def test_multiple_subscribers_receive_the_same_sequence():
    with client() as api:
        case = new_case(api)
        run = wait(api, start(api, case["id"]).json()["id"])
        url = f"{API}/runs/{run['id']}/stream"
        first = [f["id"] for f in parse(api.get(url).text) if "id" in f]
        second = [f["id"] for f in parse(api.get(url).text) if "id" in f]
        assert first == second and first


def test_http_stream_follows_a_live_run_to_its_end():
    from phase7_support import slow_runner

    with client(runner=slow_runner(0.05)) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        body = ""
        with api.stream("GET", f"{API}/runs/{run['id']}/stream") as response:
            for chunk in response.iter_text():
                body += chunk
        frames = parse(body)
        final = api.get(f"{API}/runs/{run['id']}").json()
        ids = [int(f["id"]) for f in frames if "id" in f]
        assert ids == list(range(1, final["last_sequence"] + 1))
        assert frames[-1]["event"] == "end"
        assert frames[-1]["data"]["status"] == final["status"]
