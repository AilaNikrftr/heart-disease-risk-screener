"""Writes dashboards/screener-api.json. Edit the panel list here, not the JSON.

    python observability/grafana/build_dashboard.py
"""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}


def target(expr: str, legend: str, ref: str = "A") -> dict:
    return {"refId": ref, "datasource": DS, "expr": expr, "legendFormat": legend, "range": True}


def timeseries(pid, title, targets, x, y, unit="short", w=12, h=8, description=""):
    return {
        "id": pid,
        "type": "timeseries",
        "title": title,
        "description": description,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
        "targets": targets,
    }


def stat(pid, title, expr, x, y, unit="short", thresholds=None, mappings=None, w=6, h=4):
    return {
        "id": pid,
        "type": "stat",
        "title": title,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "mappings": mappings or [],
                "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]},
            },
            "overrides": [],
        },
        "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background"},
        "targets": [target(expr, title)],
    }


panels = [
    stat(1, "API up", 'up{job="screener-api"}', 0, 0,
         thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
         mappings=[{"type": "value", "options": {"0": {"text": "DOWN"}, "1": {"text": "UP"}}}]),
    stat(2, "Model loaded", "model_loaded", 6, 0,
         thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
         mappings=[{"type": "value", "options": {"0": {"text": "NO"}, "1": {"text": "YES"}}}]),
    stat(3, "5xx ratio (5m)", "job:http_5xx_ratio:rate5m", 12, 0, unit="percentunit",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 0.01}, {"color": "red", "value": 0.05}]),
    stat(4, "Screenings (last hour)", "sum(increase(screenings_created_total[1h]))", 18, 0),
    timeseries(5, "Requests per second by route", [target("route:http_requests:rate5m", "{{route}}")], 0, 4,
               unit="reqps", description="Recording rule route:http_requests:rate5m; /metrics scrapes excluded."),
    timeseries(6, "p95 latency by route", [target("route:http_request_duration_seconds:p95_5m", "{{route}}")], 12, 4,
               unit="s", description="From the request-duration histogram; the slow-screening alert fires above 1 s."),
    timeseries(7, "Responses by status", [target('sum by (status) (rate(http_requests_total{route!="/metrics"}[5m]))', "{{status}}")],
               0, 12, unit="reqps"),
    timeseries(8, "Screenings by risk band", [target("sum by (band) (rate(screenings_created_total[5m]))", "{{band}}")],
               12, 12, unit="reqps"),
]

dashboard = {
    "uid": "screener-api",
    "title": "Heart Risk Screener — API",
    "tags": ["screener", "fastapi"],
    "timezone": "browser",
    "schemaVersion": 39,
    "refresh": "10s",
    "time": {"from": "now-30m", "to": "now"},
    "panels": panels,
}

out = Path(__file__).parent / "dashboards" / "screener-api.json"
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n")
print(f"wrote {out} ({len(panels)} panels)")
