"""Smoke test for the Prometheus + Grafana stack (run after `docker compose ... up`).

Sends real traffic to the API, then checks, through each tool's HTTP API, that
Prometheus scrapes it and loaded the rules with no alert firing, and that every
panel query on the provisioned Grafana dashboard returns data.

    python observability/check_stack.py

Standard library only, so CI doesn't need to install anything.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.getenv("API_URL", "http://127.0.0.1:8000")
PROM = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090")
GRAFANA = os.getenv("GRAFANA_URL", "http://127.0.0.1:3001")
GRAFANA_AUTH = "Basic " + base64.b64encode(
    f"admin:{os.getenv('GRAFANA_ADMIN_PASSWORD', 'admin')}".encode()
).decode()

SCREENING = {
    "age": 54, "sex": "male", "bmi": 29.1, "systolic_bp": 142, "diastolic_bp": 88,
    "total_cholesterol": 230, "hdl_cholesterol": 41, "current_smoker": True, "diabetes": False,
}
EXPECTED_ALERTS = {"ScreenerApiDown", "ScreenerModelNotLoaded", "ScreenerHighErrorRate", "ScreenerSlowScreenings"}


def parse(raw: bytes):
    # Some endpoints (Prometheus /-/ready) answer in plain text; only JSON is parsed.
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | list | None]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, parse(res.read())
    except urllib.error.HTTPError as err:
        return err.code, parse(err.read())


def wait_for(what: str, check, timeout: float = 180, every: float = 3):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                print(f"ok   {what}")
                return result
        except (urllib.error.URLError, ConnectionError, OSError) as err:
            last = err
        time.sleep(every)
    sys.exit(f"FAIL {what} (gave up after {timeout:.0f}s; last error: {last})")


def prom_query(expr: str) -> list:
    status, body = call("GET", f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
    assert status == 200 and body["status"] == "success", body
    return body["data"]["result"]


def grafana(method: str, path: str, body: dict | None = None):
    return call(method, GRAFANA + path, body, {"Authorization": GRAFANA_AUTH})


def main() -> None:
    wait_for("API healthy with a model", lambda: (call("GET", f"{API}/api/health")[1] or {}).get("model_loaded"))
    wait_for("Prometheus ready", lambda: call("GET", f"{PROM}/-/ready")[0] == 200)
    wait_for("Grafana healthy", lambda: call("GET", f"{GRAFANA}/api/health")[0] == 200)

    # rate() needs a counter to *increase* between scrapes. A series' first sample
    # already holds its count, so traffic sent in one burst before the first scrape
    # reads as a rate of 0. Wait for a scrape, then send traffic in waves.
    wait_for("Prometheus target up", lambda: any(r["value"][1] == "1" for r in prom_query('up{job="screener-api"}')))
    for wave in range(3):
        for _ in range(7):
            assert call("POST", f"{API}/api/screenings", SCREENING)[0] == 201
        for _ in range(2):
            assert call("POST", f"{API}/api/screenings", {**SCREENING, "age": 5})[0] == 422
            assert call("GET", f"{API}/api/screenings/999999/fhir")[0] == 404
        if wave < 2:
            time.sleep(10)
    print("ok   sent 33 requests in 3 waves")

    wait_for("screenings counted in Prometheus",
             lambda: sum(float(r["value"][1]) for r in prom_query("screenings_created_total")) >= 21)
    def positive(expr: str) -> bool:
        return any(float(r["value"][1]) > 0 for r in prom_query(expr))

    wait_for("recording rules see the traffic", lambda: positive("route:http_requests:rate5m")
             and positive("route:http_request_duration_seconds:p95_5m"), timeout=90)

    _, rules = call("GET", f"{PROM}/api/v1/rules?type=alert")
    loaded = {r["name"]: r for g in rules["data"]["groups"] for r in g["rules"]}
    missing = EXPECTED_ALERTS - loaded.keys()
    assert not missing, f"alert rules not loaded: {missing}"
    unhealthy = [n for n, r in loaded.items() if r["health"] != "ok"]
    assert not unhealthy, f"alert rules failing to evaluate: {unhealthy}"
    firing = [n for n, r in loaded.items() if r["state"] != "inactive"]
    assert not firing, f"alerts pending/firing on a healthy stack: {firing}"
    print(f"ok   {len(loaded)} alert rules loaded, evaluating, none firing")

    status, ds = grafana("GET", "/api/datasources/uid/prometheus/health")
    assert status == 200 and ds.get("status") == "OK", (status, ds)
    print("ok   Grafana datasource reaches Prometheus")

    status, dash = grafana("GET", "/api/dashboards/uid/screener-api")
    assert status == 200, (status, dash)
    panels = dash["dashboard"]["panels"]
    assert len(panels) == 8, len(panels)
    print(f"ok   dashboard provisioned with {len(panels)} panels")

    # Run every panel's query through Grafana, as the browser would. Grafana aligns
    # range queries to the step, so series that started seconds ago only show up
    # after the next step boundary: retry each panel for a while before failing.
    def panel_points(panel: dict) -> int:
        total = 0
        for t in panel["targets"]:
            query = {
                "refId": t["refId"], "datasource": t["datasource"], "expr": t["expr"],
                "range": True, "instant": False, "intervalMs": 5000, "maxDataPoints": 200,
            }
            status, res = grafana("POST", "/api/ds/query", {"queries": [query], "from": "now-10m", "to": "now"})
            assert status == 200, (panel["title"], status, res)
            frames = res["results"][t["refId"]].get("frames", [])
            total += sum(
                sum(v is not None for v in f["data"]["values"][1]) for f in frames if len(f["data"]["values"]) > 1
            )
        return total

    for panel in panels:
        try:
            points = wait_for(f"panel '{panel['title']}' has data", lambda: panel_points(panel), timeout=90, every=5)
        except SystemExit:
            # Show what Prometheus and Grafana each return for this panel, then fail.
            t = panel["targets"][0]
            print("     prometheus instant:", json.dumps(prom_query(t["expr"]))[:600])
            _, res = grafana("POST", "/api/ds/query", {"queries": [{
                "refId": t["refId"], "datasource": t["datasource"], "expr": t["expr"],
                "range": True, "instant": False, "intervalMs": 5000, "maxDataPoints": 200,
            }], "from": "now-10m", "to": "now"})
            print("     grafana raw:", json.dumps(res)[:1500])
            raise
        print(f"     {points} points")
    print("ok   every dashboard panel returns data")


if __name__ == "__main__":
    main()
