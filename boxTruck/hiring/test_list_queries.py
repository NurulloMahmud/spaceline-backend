"""The driver list and the vehicle dropdown cost a fixed number of queries, however many rows.

Every load board tab asks for both. Read row by row they cost two queries a driver or truck,
which kept the API's threads busy for seconds whenever a dispatcher reopened several tabs.
"""

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from hiring.models import CompanyFile, Driver, DriverCompany, DriverStatus, Vehicle
from users.models import Company, CustomUser


class ListQueryTests(TestCase):
    def setUp(self) -> None:
        Company.objects.create(name="Space Line LLC", shipment_number="10001")
        self.active = DriverStatus.objects.create(name="Active")
        self.user = CustomUser.objects.create_user(username="sarah", password="x")
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.n = 0

    def _company(self, files: int) -> DriverCompany:
        company = DriverCompany.objects.create(
            mc="1", employer_id="1", name=f"Co {self.n}", phone_number="1", business_as="x",
            business_type="llc", zipcode="60601", state="IL", city="Chicago", address="1 Main",
        )
        for i in range(files):
            CompanyFile.objects.create(company=company, name=f"doc {i}", document=f"driver_files/{self.n}-{i}.pdf")
        return company

    def _driver(self, files: int | None) -> Driver:
        self.n += 1
        company = self._company(files) if files is not None else None
        return Driver.objects.create(
            full_name=f"Driver {self.n}", status=self.active, manager=self.user, driver_company=company
        )

    def _truck(self) -> Vehicle:
        return Vehicle.objects.create(
            driver=self._driver(0), second_driver=self._driver(None), make="Isuzu", model="NPR",
            payload=5000, gvw=14500,
        )

    def _queries(self, url: str) -> tuple[int, dict]:
        with CaptureQueriesContext(connection) as ctx:
            res = self.api.get(url)
        self.assertEqual(res.status_code, 200, res.content)
        return len(ctx.captured_queries), res.json()

    def test_driver_list_counts_company_files_in_the_list_query(self) -> None:
        url = "/api/hiring/driver-list/?page=1&page_size=500&status=%d" % self.active.id
        none, two, three = self._driver(None), self._driver(2), self._driver(3)
        few, body = self._queries(url)
        docs = {row["id"]: row["docs_count"] for row in body["results"]}
        self.assertEqual(docs, {none.id: 0, two.id: 2, three.id: 3})

        for files in (0, 1, 4, None, 2):
            self._driver(files)
        many, body = self._queries(url)
        self.assertEqual(len(body["results"]), 8)
        self.assertEqual(many, few)

    def test_vehicle_dropdown_joins_both_drivers(self) -> None:
        first = self._truck()
        few, body = self._queries("/api/hiring/vehicle-dropdown/")
        self.assertEqual(body[0]["driver"]["full_name"], first.driver.full_name)
        self.assertEqual(body[0]["second_driver"]["full_name"], first.second_driver.full_name)

        for _ in range(4):
            self._truck()
        many, body = self._queries("/api/hiring/vehicle-dropdown/")
        self.assertEqual(len(body), 5)
        self.assertEqual(many, few)
