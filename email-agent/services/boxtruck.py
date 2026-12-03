"""Client for the TMS. All calls use the shared internal secret."""
import logging
import time
from typing import Optional

import httpx

from config.settings import config

logger = logging.getLogger(__name__)

# How long a driver or dispatcher looked up for a list response is remembered.
# Only names and the truck shown next to a row come from it, so a minute-old
# answer is fine; the bid email reads the driver with get_driver, uncached.
BULK_CACHE_SECONDS = 60
# Past this many entries the expired ones are dropped on the next store.
BULK_CACHE_MAX = 5000


class BoxTruckError(Exception):
    """A TMS call failed in a way the dispatcher needs to hear about."""


class BoxTruckService:
    def __init__(self):
        self.base_url = config.BOXTRUCK_BASE_URL
        self.headers = {"X-Internal-Secret": config.BOXTRUCK_INTERNAL_SECRET}
        # (kind, id) -> (expires at, row or None when the TMS does not know it)
        self._bulk_cache: dict[tuple[str, int], tuple[float, Optional[dict]]] = {}

    def _json_headers(self) -> dict:
        return {**self.headers, "Content-Type": "application/json"}

    async def get_company(self, company_id: int) -> Optional[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/api/billing/internal/company/{company_id}/",
                headers=self.headers,
            )
            if resp.status_code != 200:
                logger.error(f"get_company {company_id} -> {resp.status_code}")
                return None
            return resp.json()

    async def get_dispatcher(self, user_id: int) -> Optional[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/api/billing/internal/dispatcher/{user_id}/",
                headers=self.headers,
            )
            if resp.status_code != 200:
                logger.error(f"get_dispatcher {user_id} -> {resp.status_code}")
                return None
            return resp.json()

    async def get_driver(self, driver_id: int) -> Optional[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/api/hiring/drivers/{driver_id}/",
                headers=self.headers,
            )
            if resp.status_code != 200:
                logger.error(f"get_driver {driver_id} -> {resp.status_code}")
                return None
            return resp.json()

    async def get_drivers_bulk(self, ids: list[int]) -> dict[int, dict]:
        """Batched driver lookup — one call for every distinct driver_id in a list response."""
        return await self._bulk("drivers", "/api/hiring/drivers-bulk/", ids, "get_drivers_bulk")

    async def get_dispatchers_bulk(self, ids: list[int]) -> dict[int, dict]:
        """Batched dispatcher lookup — one call for every distinct dispatcher_user_id in a list response."""
        return await self._bulk("users", "/api/users/users-bulk/", ids, "get_dispatchers_bulk")

    async def _bulk(self, kind: str, path: str, ids: list[int], label: str) -> dict[int, dict]:
        """
        The bulk lookups behind every list response, remembered per id for
        BULK_CACHE_SECONDS. These only decorate rows with names, and every open
        board tab asked for the same few dozen people on every page, which kept
        the TMS's eight threads busy. An id the TMS does not know is remembered
        as missing too; a failed call is not remembered at all, and still
        returns whatever is.
        """
        if not ids:
            return {}
        now = time.monotonic()
        found: dict[int, dict] = {}
        missing: list[int] = []
        for i in dict.fromkeys(ids):
            hit = self._bulk_cache.get((kind, i))
            if hit is not None and hit[0] > now:
                if hit[1] is not None:
                    found[i] = hit[1]
            else:
                missing.append(i)
        if not missing:
            return found

        fetched = await self._fetch_bulk(path, missing, label)
        if fetched is None:
            return found
        expires = time.monotonic() + BULK_CACHE_SECONDS
        if len(self._bulk_cache) > BULK_CACHE_MAX:
            self._bulk_cache = {k: v for k, v in self._bulk_cache.items() if v[0] > now}
        for i in missing:
            self._bulk_cache[(kind, i)] = (expires, fetched.get(i))
        found.update(fetched)
        return found

    async def _fetch_bulk(self, path: str, ids: list[int], label: str) -> Optional[dict[int, dict]]:
        """One bulk call to the TMS. None when it answered with an error."""
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}{path}",
                params={"ids": ",".join(str(i) for i in ids)},
                headers=self.headers,
            )
            if resp.status_code != 200:
                logger.error(f"{label} -> {resp.status_code}")
                return None
            return {row["id"]: row for row in resp.json()}

    async def resolve_broker(
        self, name: str = "", mc: str = "", email: str = ""
    ) -> Optional[dict]:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(
                f"{self.base_url}/api/billing/internal/brokers/resolve/",
                json={"name": name, "mc": mc, "email": email},
                headers=self._json_headers(),
            )
            if resp.status_code not in (200, 201):
                logger.error(f"resolve_broker -> {resp.status_code}: {resp.text}")
                return None
            return resp.json()

    async def parse_ratecon(
        self, filename: str, content: bytes, broker_id: Optional[int] = None
    ) -> dict:
        """
        Returns the parsed ratecon. Raises BoxTruckError when the document
        could not be read — the caller must surface that to dispatch.
        """
        data = {"broker": str(broker_id)} if broker_id else {}
        async with httpx.AsyncClient(timeout=180) as client:
            resp = await client.post(
                f"{self.base_url}/api/billing/internal/parse-ratecon/",
                files={"file": (filename, content, "application/pdf")},
                data=data,
                headers=self.headers,
            )
        if resp.status_code != 200:
            raise BoxTruckError(f"ratecon parse failed ({resp.status_code}): {resp.text[:500]}")

        parsed = resp.json().get("parsed_data")
        if not parsed:
            raise BoxTruckError("ratecon parse returned no data")
        return parsed

    # -- driver hub relay ---------------------------------------------------

    @staticmethod
    def _bid_status_payload(negotiation, status: str, note: Optional[str] = None) -> dict:
        return {
            "load_id": negotiation.load_uuid,
            "status": status,
            "carrier_amount": negotiation.effective_amount(),
            "driver_amount": negotiation.driver_amount,
            "driver_id": negotiation.driver_id,
            "placed_by_user_id": negotiation.dispatcher_user_id,
            "tenant_bid_id": str(negotiation.id),
            "note": note or "",
        }

    async def report_bid_status(self, negotiation, status: str, note: Optional[str] = None) -> bool:
        """
        Tell the TMS what happened to a dispatcher bid, so a driver who bid on
        the same load from the driver app hears about it. Best effort: the
        negotiation already changed, and a hub outage must not undo that.
        """
        if not self.base_url:
            return False
        payload = self._bid_status_payload(negotiation, status, note)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{self.base_url}/api/hub/bid-status/",
                    json=payload,
                    headers=self._json_headers(),
                )
        except httpx.HTTPError as e:
            logger.warning(f"bid status {status} for load {negotiation.load_uuid} not relayed: {e}")
            return False
        if resp.status_code != 200:
            logger.warning(
                f"bid status {status} for load {negotiation.load_uuid} -> {resp.status_code}: {resp.text[:200]}"
            )
        return resp.status_code == 200


boxtruck = BoxTruckService()
