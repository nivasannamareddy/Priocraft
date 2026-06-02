from __future__ import annotations

import os
import random
import uuid

from locust import HttpUser, between, task

JOB_TYPES = ["ETL", "REPORT", "NOTIFICATION", "SYNC", "CLEANUP"]


class QueueUser(HttpUser):
    wait_time = between(0.05, 0.5)

    def on_start(self) -> None:
        self.token = os.environ.get("LOAD_TEST_JWT", "")

    @task(8)
    def submit_job(self) -> None:
        self.client.post(
            "/api/v1/jobs",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Idempotency-Key": str(uuid.uuid4()),
            },
            json={
                "job_type": random.choice(JOB_TYPES),
                "payload": {"tenant": random.randint(1, 100), "trace": str(uuid.uuid4())},
                "priority_hint": random.randint(1, 5),
                "estimated_duration": random.uniform(0.1, 3.0),
            },
        )

    @task(2)
    def list_jobs(self) -> None:
        self.client.get("/api/v1/jobs?page=1&page_size=20", headers={"Authorization": f"Bearer {self.token}"})

    @task(1)
    def metrics(self) -> None:
        self.client.get("/api/v1/metrics", headers={"Authorization": f"Bearer {self.token}"})
