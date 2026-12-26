"""Cross-check simulated REST jobs and MCP tool results using synthetic inputs."""
import json
from statistics import mean
import unittest

from simulator import Bad, PARAMS, mcp_call, status, submit


def point():
    return {"latitude": 40.71, "longitude": -74.01, "temperature": 32.5,
            "date_time": {"start_date": "2024-07-15", "filter_type": 3}}


def rectangle():
    ring = [[-74.01, 40.71], [-74.005, 40.71], [-74.005, 40.715],
            [-74.01, 40.715], [-74.01, 40.71]]
    return {"polygon_aoi": {"type": "Polygon", "coordinates": [ring]},
            "date_time": point()["date_time"], "granularity": 100}


def complete(name, body):
    job = submit(name, body)
    status(job)
    return status(job)["result"]


class TemperatureTests(unittest.TestCase):
    def test_job_lifecycle(self):
        job = submit("heatmap", rectangle())
        self.assertEqual(status(job)["status"], "Processing")
        finished = status(job)
        self.assertEqual(finished["status"], "Completed")
        self.assertEqual(status(job), finished)

    def test_tile_statistics(self):
        result = complete("heatmap", rectangle())
        features = result["map_data"]["features"]
        values = [f["properties"]["average_temperature"] for f in features]
        self.assertEqual(len(values), 30)
        stats = result["stats_data"]["temperature_stats"]
        self.assertEqual(stats["mean"], round(mean(values), 2))
        self.assertEqual(stats["minimum"], min(values))
        self.assertEqual(stats["maximum"], max(values))
        for tile in features:
            ring = tile["geometry"]["coordinates"][0]
            self.assertEqual(ring[0], ring[-1])

    def test_grid_resolution(self):
        def count(size):
            body = dict(rectangle(), granularity=size)
            return len(complete("heatmap", body)["map_data"]["features"])
        self.assertGreater(count(60), count(100))

    def test_heatmap_tool_matches_job(self):
        expected = complete("heatmap", rectangle())["stats_data"]
        ticket = mcp_call("heatmap", rectangle())["structuredContent"]
        args = {"heatmap_id": ticket["heatmap_id"]}
        self.assertEqual(mcp_call("heatmap_read", args)["structuredContent"]["status"], "processing")
        result = mcp_call("heatmap_read", args)
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], dict(expected, status="completed"))

    def test_full_day(self):
        result = complete("env_params", point())
        self.assertEqual(result["metadata"]["start"], "2024-07-15")
        series = result["parameters"]
        self.assertEqual(set(series), set(PARAMS))
        for values in series.values():
            self.assertEqual(len(values), 24)
            self.assertNotIn(-999, values)
        self.assertTrue(all(0 <= v <= 100 for v in series["relative_humidity_percent"]))

    def test_hourly_subset(self):
        body = dict(point(), analysis=["heat_index_celsius"])
        body["date_time"].update(filter_type=1, start_time="14:00")
        result = mcp_call("env_params", body)
        data = json.loads(result["content"][0]["text"])
        self.assertEqual(data, result["structuredContent"])
        self.assertEqual(data, complete("env_params", body))
        self.assertEqual(list(data["parameters"]), body["analysis"])
        self.assertEqual(len(data["parameters"]["heat_index_celsius"]), 1)

    def test_invalid_shapes(self):
        for issue in ("open", "crossed", "empty"):
            with self.subTest(issue=issue):
                body = rectangle()
                ring = body["polygon_aoi"]["coordinates"][0]
                if issue == "open":
                    ring.pop()
                elif issue == "crossed":
                    ring[1], ring[2] = ring[2], ring[1]
                else:
                    ring.clear()
                with self.assertRaises(Bad) as error:
                    submit("heatmap", body)
                self.assertEqual(error.exception.code, 400)

    def test_invalid_time(self):
        for day, hour in [("2024-02-30", "12:00"), ("2024-07-15", "24:00")]:
            body = point()
            body["date_time"].update(start_date=day, start_time=hour, filter_type=1)
            self.assertTrue(mcp_call("env_params", body)["isError"])

    def test_unknown_activity(self):
        result = mcp_call("heatmap_read", {"heatmap_id": "missing"})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["code"], 404)
