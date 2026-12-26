"""In-memory temperature API simulator for the two public demo scenarios."""
import datetime as dt
import json
import math
import random
import re
import threading
import uuid

JOBS, LOCK = {}, threading.Lock()
POLLS_TO_COMPLETE = 2
PARAMS = ["heat_index_celsius", "apparent_temperature_celsius", "relative_humidity_percent"]
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class Bad(Exception):
    def __init__(self, code, msg):
        self.code, self.msg = code, msg


def in_us(lat, lon):
    return 24 <= lat <= 50 and -125 <= lon <= -66


def check_date(d, field="start_date"):
    if not isinstance(d, str) or not DATE.match(d):
        raise Bad(400, f"date_time.{field} must be YYYY-MM-DD")
    try:
        v = dt.date.fromisoformat(d)
    except ValueError:
        raise Bad(400, f"date_time.{field} is not a real date")
    if v < dt.date(2019, 1, 1):
        raise Bad(400, f"date_time.{field} is before the earliest supported date 2019-01-01")
    if v > dt.date.today():
        raise Bad(400, f"date_time.{field} is in the future; no forecast coverage")
    return v


def check_dt(d, allow4=True):
    if not isinstance(d, dict):
        raise Bad(400, "date_time is required")
    ft = d.get("filter_type")
    if type(ft) is not int or ft not in ((1, 2, 3, 4) if allow4 else (1, 2, 3)):
        raise Bad(400, "date_time.filter_type must be one of " + ("1, 2, 3, 4" if allow4 else "1, 2, 3"))
    sd = check_date(d.get("start_date"))
    for f in ("start_time", "end_time"):
        if f in d and (not isinstance(d[f], str) or not TIME.match(d[f])):
            raise Bad(400, f"date_time.{f} must be HH:MM 24-hour")
    if ft in (1, 2) and "start_time" not in d:
        raise Bad(400, "date_time.start_time is required for filter_type 1 and 2")
    if ft == 2:
        if "end_time" not in d:
            raise Bad(400, "date_time.end_time is required for filter_type 2")
        if d["end_time"] <= d["start_time"]:
            raise Bad(400, "date_time.end_time must be after start_time")
    if ft == 4:
        if "end_date" not in d:
            raise Bad(400, "date_time.end_date is required for filter_type 4")
        ed = check_date(d["end_date"], "end_date")
        if ed < sd or (ed - sd).days > 31:
            raise Bad(400, "date_time.end_date must be within 31 days after start_date")
    return ft


def ring_of(aoi):
    if not isinstance(aoi, dict):
        raise Bad(400, "polygon_aoi is required")
    g = aoi
    if aoi.get("type") == "FeatureCollection":
        try:
            g = aoi["features"][0]["geometry"]
        except (KeyError, IndexError, TypeError):
            raise Bad(400, "polygon_aoi FeatureCollection has no geometry")
    if g.get("type") != "Polygon":
        raise Bad(400, "polygon_aoi geometry must be a Polygon")
    rings = g.get("coordinates")
    if not rings or len(rings) != 1 or len(rings[0]) < 4:
        raise Bad(400, "expected one polygon ring with at least four positions")
    ring = rings[0]
    if ring[0] != ring[-1]:
        raise Bad(400, "polygon_aoi ring is not closed (first and last coordinates differ)")
    for lon, lat in ring:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise Bad(400, "polygon_aoi coordinates out of range; use [longitude, latitude]")
        if not in_us(lat, lon):
            raise Bad(400, "polygon_aoi is outside the demo bounding box")
    # bow-tie check: segments 0 and 2 crossing
    def cross(a, b, c, d):
        o = lambda p, q, r: (q[0]-p[0])*(r[1]-p[1]) - (q[1]-p[1])*(r[0]-p[0])
        return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0
    if len(ring) == 5 and cross(ring[0], ring[1], ring[2], ring[3]):
        raise Bad(400, "polygon_aoi is self-intersecting")
    return ring


def area_mi2(ring):
    lat0 = math.radians(sum(p[1] for p in ring) / len(ring))
    xs = [math.radians(p[0]) * 6371 * math.cos(lat0) for p in ring]
    ys = [math.radians(p[1]) * 6371 for p in ring]
    return abs(sum(xs[i]*ys[i+1] - xs[i+1]*ys[i] for i in range(len(ring)-1))) / 2 / 2.58999


def validate(endpoint, b):
    if endpoint == "heatmap":
        ring = ring_of(b.get("polygon_aoi"))
        check_dt(b.get("date_time"))
        g = b.get("granularity", 100)
        if g not in (60, 80, 100):
            raise Bad(400, "unsupported grid size")
        xs, ys = zip(*ring)
        if max(xs) - min(xs) > .05 or max(ys) - min(ys) > .05:
            raise Bad(400, "use a smaller demo rectangle")
        if area_mi2(ring) < 1e-8:
            raise Bad(400, "empty polygon")
        return {"ring": ring, "g": g}
    if endpoint != "env_params":
        raise Bad(404, "unknown operation")
    lat, lon = b.get("latitude"), b.get("longitude")
    if not all(type(x) in (int, float) for x in (lat, lon)) or not in_us(lat, lon):
        raise Bad(400, "point outside the demo bounding box")
    if type(b.get("temperature")) not in (int, float):
        raise Bad(400, "temperature is required")
    check_dt(b.get("date_time"), allow4=False)
    if b["date_time"]["filter_type"] not in (1, 3):
        raise Bad(400, "choose a single hour or a full day")
    if any(p not in PARAMS for p in b.get("analysis", [])):
        raise Bad(400, "unknown series")
    return {}


def result_for(endpoint, b, info):
    rnd = random.Random(json.dumps(b, sort_keys=True))  # deterministic per input
    if endpoint == "heatmap":
        ring, g = info["ring"], info["g"]
        w, s = min(p[0] for p in ring), min(p[1] for p in ring)
        e, n = max(p[0] for p in ring), max(p[1] for p in ring)
        dy = g / 111_000
        dx = g / (111_000 * math.cos(math.radians((s + n) / 2)))
        feats, vals = [], []
        y = s
        while y < n:
            x = w
            while x < e:
                v = round(27 + rnd.uniform(-2.5, 2.5), 2)
                props = {"tile_id": len(feats), "average_temperature": v, "min_temperature": v - 0.4,
                         "max_temperature": v + 0.4}
                vals.append(v)
                feats.append({"type": "Feature", "properties": props, "geometry": {"type": "Polygon", "coordinates": [[
                    [x, y], [x + dx, y], [x + dx, y + dy], [x, y + dy], [x, y]]]}})
                x += dx
            y += dy
        mean = sum(vals) / len(vals)
        sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        stats = {"temperature_stats": {"minimum": min(vals), "maximum": max(vals), "mean": round(mean, 2),
                                       "standard_deviation": round(sd, 2)}}
        return {"map_data": {"type": "FeatureCollection", "features": feats}, "stats_data": stats,
                "metadata": {"start_date": b["date_time"]["start_date"], "timezone": "America/New_York"}}
    if endpoint == "env_params":
        ft = b["date_time"]["filter_type"]
        hours = 24 if ft == 3 else 1
        names = b.get("analysis") or PARAMS
        params = {}
        for p in names:
            base = {"relative_humidity_percent": 60}.get(p, b["temperature"])
            params[p] = [round(base + rnd.uniform(-3, 3), 2) for _ in range(hours)]
        return {"metadata": {"timezone": "America/New_York", "start": b["date_time"]["start_date"]},
                "locations": [{"latitude": b["latitude"], "longitude": b["longitude"]}], "parameters": params}


def submit(endpoint, body):
    info = validate(endpoint, body)
    aid = str(uuid.uuid4())
    with LOCK:
        JOBS[aid] = {"endpoint": endpoint, "body": body, "info": info, "polls": 0}
    return aid


def status(aid):
    with LOCK:
        j = JOBS.get(aid)
        if not j:
            raise Bad(404, "activity not found")
        j["polls"] += 1
        if j["polls"] < POLLS_TO_COMPLETE:
            return {"activity_id": aid, "status": "Processing"}
        if "result" not in j:
            j["result"] = result_for(j["endpoint"], j["body"], j["info"])
        return {"activity_id": aid, "status": "Completed", "result": j["result"]}


def tool_text(obj, err=False):
    return {"content": [{"type": "text", "text": json.dumps(obj)}], "structuredContent": obj, "isError": err}


def mcp_call(name, args):
    """Model a tools/call result without opening a connection."""
    try:
        if name == "heatmap_read":
            state = status(args.get("heatmap_id"))
            data = {"status": state["status"].lower()}
            if "result" in state:
                data.update(state["result"]["stats_data"])
            return tool_text(data)
        aid = submit(name, args)
        if name == "heatmap":
            return tool_text({"status": "processing", "heatmap_id": aid})
        status(aid)
        return tool_text(status(aid)["result"])
    except Bad as error:
        return tool_text({"error": error.msg, "code": error.code}, err=True)
