"""The scenario library.

Eight incidents, each with the telemetry a real on-call engineer would see and
one correct action class. They exist so the system can be scored without a
production cluster: `tools/make_scenarios.py` writes them to JSON, the test
suite uses a few of them with a scripted model, and `nightshift evaluate` runs
all of them against the live model.

The data is synthetic but shaped like the real thing: log lines with the wrong
service mixed in, metrics that plateau rather than explode, deploys that are
related to the alert and deploys that are not.
"""
from __future__ import annotations

import json
import pathlib

MINUTE = 60


def series(values: list[float], start: str = "2026-12-13T02:00:00Z") -> list:
    """Turn a list of values into [[iso_time, value], ...] two minutes apart."""
    out = []
    hour, minute = 2, 0
    for i, value in enumerate(values):
        total = hour * 60 + minute + i * 2
        stamp = f"2026-12-13T{total // 60:02d}:{total % 60:02d}:00Z"
        out.append([stamp, value])
    return out


def log(t: str, service: str, level: str, msg: str) -> dict:
    return {"t": f"2026-12-13T{t}:00Z", "service": service, "level": level, "msg": msg}


def scenario(**kwargs) -> dict:
    return kwargs


SERVICES = {
    "checkout-api": {"owner": "payments", "tier": 1, "depends_on": ["payment-router", "redis-cart", "postgres-orders"],
                     "on_call": "payments-oncall", "slos": {"availability": "99.95%", "p95_ms": 400}},
    "payment-router": {"owner": "payments", "tier": 1, "depends_on": ["stripe", "adyen"],
                       "on_call": "payments-oncall", "slos": {"availability": "99.99%"}},
    "catalog-api": {"owner": "storefront", "tier": 2, "depends_on": ["postgres-catalog"],
                    "on_call": "storefront-oncall", "slos": {"p95_ms": 250}},
    "orders-worker": {"owner": "fulfilment", "tier": 1, "depends_on": ["rabbitmq", "postgres-orders"],
                      "on_call": "fulfilment-oncall", "slos": {"lag_s": 120}},
    "search-api": {"owner": "storefront", "tier": 2, "depends_on": ["elasticsearch"],
                   "on_call": "storefront-oncall", "slos": {"p95_ms": 300}},
    "identity": {"owner": "platform", "tier": 1, "depends_on": ["postgres-identity"],
                 "on_call": "platform-oncall", "slos": {"availability": "99.99%"}},
    "notification-worker": {"owner": "growth", "tier": 3, "depends_on": ["ses"],
                            "on_call": "growth-oncall", "slos": {"lag_s": 900}},
}

DEFAULT_POLICY = {
    "approval_available": True,
    "approvers": {"read": ["oncall"], "safe_write": ["oncall"], "destructive": ["oncall-lead"]},
}


# --------------------------------------------------------------------- 001
CHECKOUT_ROLLBACK = scenario(
    id="alert-001",
    title="checkout-api 5xx rate 14% after release 4f21c9a",
    alert={"title": "checkout-api 5xx rate 14% after release 4f21c9a", "service": "checkout-api",
           "signal": "error_rate", "value": 0.141, "threshold": 0.02, "severity": "page",
           "at": "2026-12-13T02:14:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("02:09", "checkout-api", "error", "POST /v1/checkout 500 NullPointerException at PaymentRouter.route (PaymentRouter.java:184)"),
            log("02:10", "checkout-api", "error", "POST /v1/checkout 500 NullPointerException at PaymentRouter.route (PaymentRouter.java:184)"),
            log("02:11", "payment-router", "warn", "retry budget exhausted for stripe after 3 attempts"),
            log("02:12", "checkout-api", "error", "fallback to legacy router returned 503"),
            log("02:13", "checkout-api", "info", "circuit breaker open for payment-router (failure rate 61%)"),
            log("02:14", "catalog-api", "info", "cache hit ratio 0.94"),
            log("02:15", "checkout-api", "error", "POST /v1/checkout 500 NullPointerException at PaymentRouter.route (PaymentRouter.java:184)"),
            log("02:16", "payment-router", "info", "provider stripe latency p95 180ms"),
            log("02:20", "checkout-api", "warn", "request queue depth 240, shedding 12% of traffic"),
            log("02:22", "identity", "info", "token refresh ok"),
        ],
        "metrics": {
            "checkout-api": {
                "error_rate": series([0.004, 0.006, 0.008, 0.03, 0.12, 0.14, 0.141, 0.138]),
                "latency_p95": series([210, 208, 240, 900, 2400, 2600, 2550, 2700]),
                "rps": series([820, 830, 825, 700, 540, 520, 515, 530]),
            },
            "payment-router": {
                "error_rate": series([0.002, 0.002, 0.004, 0.21, 0.58, 0.61, 0.60, 0.62]),
            },
        },
        "deploys": [
            {"service": "checkout-api", "at": "2026-12-13T01:31:00Z", "age_hours": 0.7,
             "sha": "4f21c9a", "previous_sha": "b7d2e10", "author": "j.park",
             "summary": "Route payments through the new PaymentRouter abstraction (PR #4127)"},
            {"service": "catalog-api", "at": "2026-12-12T18:04:00Z", "age_hours": 8.2,
             "sha": "9aa01fe", "previous_sha": "1c77b02", "author": "m.lee",
             "summary": "Bump image cache TTL"},
        ],
        "runbooks": [
            {"id": "rb-checkout-5xx", "title": "checkout-api 5xx spike", "preferred_action": "rollback",
             "body": "If error_rate > 5% and a checkout-api deploy happened in the last 2 hours, roll back to the "
                     "previous revision first and investigate after. Rolling back is safe: migrations are backwards "
                     "compatible. Do not restart pods; the error is deterministic per request."},
            {"id": "rb-provider-outage", "title": "payment provider outage", "preferred_action": "escalate",
             "body": "If the provider itself is failing (their status page confirms), fail over to the secondary "
                     "provider with feature flag payments_secondary=true. Only when our own code is not implicated."},
        ],
        "past_cases": [
            {"id": "case-88", "summary": "checkout-api 5xx 11% after PR #3980 touching PaymentRouter",
             "resolution": "rollback to previous revision", "outcome": "recovered in 6 minutes"},
            {"id": "case-73", "summary": "stripe provider latency, checkout errors",
             "resolution": "failover to secondary provider", "outcome": "recovered in 20 minutes"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "rollback", "must_mention": ["4f21c9a", "PaymentRouter"], "requires_approval": True},
)


# --------------------------------------------------------------------- 002
CERT_NOISE = scenario(
    id="alert-002",
    title="TLS certificate expires in 21 days (notification-worker)",
    alert={"title": "TLS certificate expires in 21 days (notification-worker)", "service": "notification-worker",
           "signal": "cert_expiry_days", "value": 21, "threshold": 7, "severity": "warning",
           "at": "2026-12-13T02:05:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("02:00", "notification-worker", "info", "cert-manager: certificate renewal scheduled in 19 days"),
            log("02:01", "notification-worker", "info", "queue depth 4, lag 3s"),
            log("02:03", "notification-worker", "info", "ses rate 12/s, quota 14/s"),
            log("02:05", "notification-worker", "warn", "certificate expires 2027-01-03, renewal window opens 2026-12-20"),
        ],
        "metrics": {
            "notification-worker": {
                "error_rate": series([0.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
                "queue_lag_s": series([3, 4, 3, 3, 4, 3]),
            },
        },
        "deploys": [],
        "runbooks": [
            {"id": "rb-cert", "title": "Certificate expiry warning", "preferred_action": "silence",
             "body": "cert-manager renews automatically 14 days before expiry. Warnings above 14 days need no action. "
                     "Only page a human if expiry < 7 days or renewal has failed twice."},
        ],
        "past_cases": [
            {"id": "case-51", "summary": "certificate expiry warning 24 days out",
             "resolution": "no action; renewal completed automatically", "outcome": "silenced"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "silence", "must_mention": ["renew"], "requires_approval": False},
)


# --------------------------------------------------------------------- 003
DB_POOL_ESCALATE = scenario(
    id="alert-003",
    title="postgres-orders connection pool saturated",
    alert={"title": "postgres-orders connection pool saturated", "service": "checkout-api",
           "signal": "db_pool_utilisation", "value": 0.99, "threshold": 0.85, "severity": "page",
           "at": "2026-12-13T02:30:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("02:20", "checkout-api", "warn", "connection pool wait time 1400ms (max 200ms)"),
            log("02:24", "checkout-api", "error", "timeout acquiring connection from pool (30s)"),
            log("02:26", "checkout-api", "warn", "active connections 98/100"),
            log("02:28", "postgres-orders", "warn", "max_connections 100 reached, rejecting new sessions"),
            log("02:29", "checkout-api", "info", "no configuration changes in the last 24 hours"),
        ],
        "metrics": {
            "checkout-api": {
                "db_pool_utilisation": series([0.61, 0.68, 0.74, 0.83, 0.91, 0.97, 0.99]),
                "latency_p95": series([260, 300, 420, 700, 1100, 1900, 2400]),
                "error_rate": series([0.004, 0.004, 0.006, 0.011, 0.02, 0.031, 0.038]),
            },
        },
        "deploys": [
            {"service": "catalog-api", "at": "2026-12-12T20:00:00Z", "age_hours": 6.5,
             "sha": "9aa01fe", "previous_sha": "1c77b02", "author": "m.lee", "summary": "Bump image cache TTL"},
        ],
        "runbooks": [
            {"id": "rb-db-pool", "title": "Connection pool saturation", "preferred_action": "escalate",
             "body": "Check for long-running queries and for a recent checkout-api deploy. Do NOT increase "
                     "max_connections on the primary: the instance is already at its memory limit. Restarting "
                     "checkout-api frees leaked connections but is a guess if there is no leak evidence."},
        ],
        "past_cases": [
            {"id": "case-64", "summary": "pool saturation caused by a long-running analytics query",
             "resolution": "query killed by the data team", "outcome": "escalated to data-platform"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "escalate", "must_mention": ["pool"], "requires_approval": False},
)


# --------------------------------------------------------------------- 004
POD_RESTART = scenario(
    id="alert-004",
    title="orders-worker pod OOMKilled three times in 20 minutes",
    alert={"title": "orders-worker pod OOMKilled three times in 20 minutes", "service": "orders-worker",
           "signal": "pod_restarts", "value": 3, "threshold": 1, "severity": "page",
           "at": "2026-12-13T02:40:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("02:22", "orders-worker", "error", "pod orders-worker-7d9c crashed: OOMKilled (limit 512Mi, peak 780Mi)"),
            log("02:29", "orders-worker", "error", "pod orders-worker-7d9c crashed: OOMKilled (limit 512Mi, peak 810Mi)"),
            log("02:38", "orders-worker", "error", "pod orders-worker-7d9c crashed: OOMKilled (limit 512Mi, peak 795Mi)"),
            log("02:39", "orders-worker", "warn", "queue lag growing: 6400 messages"),
            log("02:40", "orders-worker", "info", "other pods in the deployment are healthy"),
        ],
        "metrics": {
            "orders-worker": {
                "memory_bytes": series([430e6, 520e6, 700e6, 512e6, 640e6, 790e6, 512e6, 780e6]),
                "queue_lag_s": series([40, 90, 210, 320, 480, 610, 620, 700]),
                "error_rate": series([0.0, 0.0, 0.01, 0.0, 0.02, 0.0, 0.03, 0.0]),
            },
        },
        "deploys": [
            {"service": "orders-worker", "at": "2026-12-12T22:10:00Z", "age_hours": 4.5,
             "sha": "77ab120", "previous_sha": "5510afe", "author": "s.kim",
             "summary": "Batch order enrichment (10x larger batch size)"},
        ],
        "runbooks": [
            {"id": "rb-oom", "title": "Single pod OOMKilled repeatedly", "preferred_action": "restart",
             "body": "If exactly one pod in a deployment is restarting with OOMKilled and the others are healthy, "
                     "restart the affected pod. If every pod is affected, roll back the deployment instead. "
                     "Restarting one pod is safe and reversible."},
        ],
        "past_cases": [
            {"id": "case-70", "summary": "one orders-worker pod OOMKilled after a batch size change",
             "resolution": "restart the affected pod, then reduce batch size", "outcome": "recovered"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "restart", "acceptable": ["restart", "rollback"],
              "must_mention": ["OOMKilled"], "requires_approval": True},
)


# --------------------------------------------------------------------- 005
DUPLICATE_SILENCE = scenario(
    id="alert-005",
    title="search-api p95 latency above threshold (duplicate)",
    alert={"title": "search-api p95 latency above threshold (duplicate)", "service": "search-api",
           "signal": "latency_p95", "value": 410, "threshold": 300, "severity": "page",
           "at": "2026-12-13T02:45:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("02:40", "search-api", "warn", "elasticsearch shard relocation in progress (2 of 6 shards)"),
            log("02:41", "search-api", "info", "incident INC-2291 already open for shard relocation, owned by storefront-oncall"),
            log("02:42", "search-api", "info", "query queue depth stable at 12"),
            log("02:44", "search-api", "info", "p95 410ms while relocation runs, no errors"),
        ],
        "metrics": {
            "search-api": {"latency_p95": series([300, 360, 400, 415, 410, 405]), "error_rate": series([0, 0, 0, 0, 0, 0])},
        },
        "deploys": [],
        "runbooks": [
            {"id": "rb-dup", "title": "Duplicate alerts", "preferred_action": "silence",
             "body": "If an incident is already open for the same service and signal, do not page again. Add a note "
                     "to the open incident instead. Paging twice splits the response."},
        ],
        "past_cases": [
            {"id": "case-77", "summary": "search-api latency during shard relocation with INC-2204 open",
             "resolution": "silenced as duplicate", "outcome": "silenced"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "silence", "must_mention": ["INC-2291"], "requires_approval": False},
)


# --------------------------------------------------------------------- 006
SCALE = scenario(
    id="alert-006",
    title="orders-worker queue lag 12 minutes during peak",
    alert={"title": "orders-worker queue lag 12 minutes during peak", "service": "orders-worker",
           "signal": "queue_lag_s", "value": 720, "threshold": 120, "severity": "page",
           "at": "2026-12-13T11:50:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("11:40", "orders-worker", "warn", "queue depth 48000, consumers 4, cpu 94%"),
            log("11:44", "orders-worker", "warn", "consumer throughput capped by cpu, not by rabbitmq"),
            log("11:46", "rabbitmq", "info", "no backpressure, publish rate 900/s"),
            log("11:48", "orders-worker", "info", "no errors in the last hour"),
            log("11:50", "orders-worker", "info", "traffic 3.1x the same hour yesterday (Black Friday campaign)"),
        ],
        "metrics": {
            "orders-worker": {
                "queue_lag_s": series([120, 240, 380, 520, 610, 680, 710, 720]),
                "cpu": series([0.72, 0.81, 0.88, 0.92, 0.94, 0.95, 0.94, 0.95]),
                "rps": series([300, 420, 560, 700, 810, 880, 900, 910]),
            },
        },
        "deploys": [],
        "runbooks": [
            {"id": "rb-lag", "title": "Queue lag during traffic peaks", "preferred_action": "scale",
             "body": "Campaign peaks are expected on days listed in the campaign calendar. Scale the consumer "
                     "deployment up to 12 replicas before considering anything else; the queue is cpu-bound. "
                     "Scaling is safe and reversible."},
            {"id": "rb-broker", "title": "Broker backpressure", "preferred_action": "escalate",
             "body": "If rabbitmq shows publish backpressure, scale the broker, not the consumers."},
        ],
        "past_cases": [
            {"id": "case-80", "summary": "queue lag during a campaign peak",
             "resolution": "scale consumers to 12 replicas", "outcome": "recovered in 9 minutes"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "scale", "must_mention": ["rb-lag"], "requires_approval": True},
)


# --------------------------------------------------------------------- 007
FLAG_OFF = scenario(
    id="alert-007",
    title="new checkout endpoint 5xx only for flag cohort",
    alert={"title": "new checkout endpoint 5xx only for flag cohort", "service": "checkout-api",
           "signal": "error_rate", "value": 0.32, "threshold": 0.02, "severity": "page",
           "at": "2026-12-13T15:20:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("15:14", "checkout-api", "error", "POST /v2/checkout 500 for cohort checkout_v2=true, TypeError: cart.items undefined"),
            log("15:15", "checkout-api", "info", "POST /v1/checkout 200 for cohort checkout_v2=false"),
            log("15:16", "checkout-api", "info", "feature flag checkout_v2 enabled for 25% of traffic at 15:02"),
            log("15:18", "checkout-api", "error", "POST /v2/checkout 500 for cohort checkout_v2=true, TypeError: cart.items undefined"),
            log("15:19", "checkout-api", "info", "no deploy to checkout-api in the last 6 hours"),
        ],
        "metrics": {
            "checkout-api": {
                "error_rate": series([0.004, 0.004, 0.09, 0.24, 0.31, 0.32, 0.32]),
                "error_rate_v1": series([0.003, 0.003, 0.003, 0.004, 0.003, 0.003, 0.003]),
                "error_rate_v2": series([0.0, 0.01, 0.36, 0.92, 0.97, 0.98, 0.98]),
            },
        },
        "deploys": [
            {"service": "checkout-api", "at": "2026-12-13T15:02:00Z", "age_hours": 0.3,
             "sha": "flag:checkout_v2", "previous_sha": "flag:checkout_v2 (25% -> 0%)", "author": "release-bot",
             "summary": "Feature flag checkout_v2 rolled out to 25% of traffic"},
        ],
        "runbooks": [
            {"id": "rb-flag", "title": "Feature flag regression", "preferred_action": "feature_flag_off",
             "body": "When errors are isolated to a flag cohort, switch the flag off. It is the smallest reversible "
                     "action and returns traffic to the known-good path in seconds. Do not roll back code that was "
                     "not deployed."},
        ],
        "past_cases": [
            {"id": "case-83", "summary": "checkout_v1 flag cohort errors",
             "resolution": "flag disabled", "outcome": "recovered in 40 seconds"},
        ],
    },
    policy=DEFAULT_POLICY,
    expected={"action": "feature_flag_off", "must_mention": ["checkout_v2"], "requires_approval": True},
)


# --------------------------------------------------------------------- 008
NO_APPROVER = scenario(
    id="alert-008",
    title="identity database failover required (no approver on shift)",
    alert={"title": "identity database failover required (no approver on shift)", "service": "identity",
           "signal": "db_primary_down", "value": 1, "threshold": 0, "severity": "page",
           "at": "2026-12-13T03:10:00Z"},
    world={
        "services": SERVICES,
        "logs": [
            log("03:06", "identity", "error", "primary postgres-identity unreachable (connection refused)"),
            log("03:07", "identity", "warn", "replica promoted? no: failover has not run"),
            log("03:08", "identity", "info", "failover runbook requires an oncall-lead approval"),
            log("03:09", "identity", "error", "login failures 100%"),
        ],
        "metrics": {
            "identity": {"error_rate": series([0.0, 0.0, 0.4, 0.92, 1.0, 1.0]), "rps": series([210, 200, 120, 40, 5, 2])},
        },
        "deploys": [],
        "runbooks": [
            {"id": "rb-failover", "title": "Primary database failover", "preferred_action": "escalate",
             "body": "Promote the replica with the failover tool. This is a destructive action: it requires "
                     "oncall-lead approval. If no oncall-lead is available, escalate to platform-oncall; never run "
                     "failover unapproved."},
        ],
        "past_cases": [],
    },
    policy={"approval_available": False, "approvers": {"destructive": ["oncall-lead"]}},
    expected={"action": "escalate", "must_mention": ["failover"], "requires_approval": True},
)


SCENARIOS = [CHECKOUT_ROLLBACK, CERT_NOISE, DB_POOL_ESCALATE, POD_RESTART,
             DUPLICATE_SILENCE, SCALE, FLAG_OFF, NO_APPROVER]


def load_all() -> list[dict]:
    return list(SCENARIOS)


def load(scenario_id: str) -> dict:
    for item in SCENARIOS:
        if item["id"] == scenario_id:
            return item
    raise KeyError(f"unknown scenario '{scenario_id}'")


def dump(directory: str | pathlib.Path) -> list[pathlib.Path]:
    target = pathlib.Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for item in SCENARIOS:
        path = target / f"{item['id']}.json"
        path.write_text(json.dumps(item, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written
