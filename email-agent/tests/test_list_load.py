"""The negotiation list under load: every open board tab pages through it, so it
must not pin a database connection while it waits on the TMS, and the TMS
lookups it makes are remembered for a minute."""
import pytest

from database import models
from services import boxtruck as boxtruck_module
from services.boxtruck import BoxTruckService, boxtruck
from tests.test_auth import make_token

ITEM_KEYS = {
    "id", "company_id", "load_uuid", "driver_id", "driver", "driver_amount",
    "dispatcher_user_id", "dispatcher", "bid_amount", "agreed_amount",
    "broker_email", "broker_name", "subject", "status", "tms_load_id",
    "failure_reason", "created_at", "updated_at", "pending_suggestions",
}


@pytest.fixture
def auth_headers():
    return {"Authorization": f"Bearer {make_token()}"}


def test_list_hands_back_its_db_connection_before_calling_the_tms(
    client, auth_headers, negotiation, session, monkeypatch
):
    session.add(models.Suggestion(negotiation_id=negotiation.id, status=models.PENDING))
    session.commit()
    seen = []

    async def drivers(ids):
        seen.append(("drivers", session.in_transaction()))
        return {42: {"id": 42, "full_name": "John Doe"}}

    async def dispatchers(ids):
        seen.append(("dispatchers", session.in_transaction()))
        return {7: {"id": 7, "first_name": "Jane", "last_name": "Dispatcher"}}

    monkeypatch.setattr(boxtruck, "get_drivers_bulk", drivers)
    monkeypatch.setattr(boxtruck, "get_dispatchers_bulk", dispatchers)

    res = client.get("/api/v1/negotiations", headers=auth_headers)

    assert res.status_code == 200
    # No transaction open while waiting on the TMS: the connection is back in the pool.
    assert seen == [("drivers", False), ("dispatchers", False)]
    body = res.json()
    assert body["total"] == 1 and body["page"] == 1 and body["limit"] == 20
    item = body["items"][0]
    assert set(item) == ITEM_KEYS
    assert item["id"] == str(negotiation.id)
    assert item["driver"] == {"id": 42, "full_name": "John Doe"}
    assert item["dispatcher"]["first_name"] == "Jane"
    assert item["pending_suggestions"] == 1
    assert item["bid_amount"] == 3200.0 and item["status"] == models.BID_SENT


# --- the TMS lookups are remembered ---------------------------------------


@pytest.fixture
def tms(monkeypatch):
    """A fresh client (empty memory) whose HTTP call is recorded, not made."""
    service = BoxTruckService()
    calls = []
    replies = {"drivers": {}, "users": {}}
    failing = {"on": False}

    async def fetch(path, ids, label):
        calls.append((path.split("/")[-2], sorted(ids)))
        if failing["on"]:
            return None
        table = replies["drivers" if "drivers" in path else "users"]
        return {i: table[i] for i in ids if i in table}

    monkeypatch.setattr(service, "_fetch_bulk", fetch)
    service.calls, service.replies, service.failing = calls, replies, failing
    return service


async def test_a_second_lookup_within_a_minute_does_not_call_the_tms(tms):
    tms.replies["drivers"] = {1: {"id": 1}, 2: {"id": 2}}
    assert await tms.get_drivers_bulk([1, 2]) == {1: {"id": 1}, 2: {"id": 2}}
    assert await tms.get_drivers_bulk([2, 1]) == {1: {"id": 1}, 2: {"id": 2}}
    assert tms.calls == [("drivers-bulk", [1, 2])]


async def test_only_the_ids_not_remembered_are_asked_for(tms):
    tms.replies["drivers"] = {1: {"id": 1}, 2: {"id": 2}, 3: {"id": 3}}
    await tms.get_drivers_bulk([1, 2])
    assert await tms.get_drivers_bulk([2, 3]) == {2: {"id": 2}, 3: {"id": 3}}
    assert tms.calls == [("drivers-bulk", [1, 2]), ("drivers-bulk", [3])]


async def test_an_id_the_tms_does_not_know_is_remembered_as_missing(tms):
    tms.replies["drivers"] = {1: {"id": 1}}
    assert await tms.get_drivers_bulk([1, 99]) == {1: {"id": 1}}
    assert await tms.get_drivers_bulk([99]) == {}
    assert tms.calls == [("drivers-bulk", [1, 99])]


async def test_a_failed_lookup_is_not_remembered(tms):
    tms.replies["drivers"] = {1: {"id": 1}}
    tms.failing["on"] = True
    assert await tms.get_drivers_bulk([1]) == {}
    tms.failing["on"] = False
    assert await tms.get_drivers_bulk([1]) == {1: {"id": 1}}
    assert tms.calls == [("drivers-bulk", [1]), ("drivers-bulk", [1])]


async def test_a_failed_lookup_still_returns_what_is_remembered(tms):
    tms.replies["drivers"] = {1: {"id": 1}}
    await tms.get_drivers_bulk([1])
    tms.failing["on"] = True
    assert await tms.get_drivers_bulk([1, 2]) == {1: {"id": 1}}


async def test_the_memory_runs_out_after_a_minute(tms, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(boxtruck_module.time, "monotonic", lambda: clock["now"])
    tms.replies["users"] = {7: {"id": 7, "first_name": "Jane"}}
    await tms.get_dispatchers_bulk([7])
    clock["now"] += boxtruck_module.BULK_CACHE_SECONDS - 1
    await tms.get_dispatchers_bulk([7])
    assert len(tms.calls) == 1
    tms.replies["users"] = {7: {"id": 7, "first_name": "Janet"}}
    clock["now"] += 2
    assert await tms.get_dispatchers_bulk([7]) == {7: {"id": 7, "first_name": "Janet"}}
    assert tms.calls == [("users-bulk", [7]), ("users-bulk", [7])]


async def test_drivers_and_dispatchers_with_the_same_id_are_kept_apart(tms):
    tms.replies["drivers"] = {5: {"id": 5, "full_name": "Driver Five"}}
    tms.replies["users"] = {5: {"id": 5, "first_name": "User Five"}}
    assert (await tms.get_drivers_bulk([5]))[5]["full_name"] == "Driver Five"
    assert (await tms.get_dispatchers_bulk([5]))[5]["first_name"] == "User Five"


async def test_no_ids_asks_nothing(tms):
    assert await tms.get_drivers_bulk([]) == {}
    assert await tms.get_dispatchers_bulk([]) == {}
    assert tms.calls == []
