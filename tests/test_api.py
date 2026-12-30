import datetime as dt
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ui import create_app
from ui.config_store import SECRET_SENTINEL
from ui.settings import Settings

# The upstream const module is re-rooted once per process, so all tests share
# one data directory and reset it between tests.
DATA_DIR = Path(tempfile.mkdtemp(prefix="dreeve-ui-test-"))


def tearDownModule():
    shutil.rmtree(DATA_DIR, ignore_errors=True)


def make_settings(**overrides):
    base = dict(data_dir=DATA_DIR, username="", password="", map_lat=0.0,
                map_lon=0.0, map_zoom=2, max_backups=3)
    base.update(overrides)
    return Settings(**base)


MARKERS = {
    "distance": {"category": [[0, 5, "Short"], [5, None, "Long"]]},
    "start_time": {"time_of_day": [["0500", "1200", "Morning"], [None, None, "Day"]]},
    "counters": ["total"],
}


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        for child in DATA_DIR.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        self.app = create_app(make_settings())
        self.client = self.app.test_client()
        self.store = self.app.extensions["dreeve_ui"].store

    # helpers
    def rev(self):
        return self.client.get("/api/status").get_json()["revision"]

    def put(self, url, body, **kw):
        return self.client.put(url, json=body, headers={"X-Config-Revision": self.rev()}, **kw)

    def post(self, url, body):
        return self.client.post(url, json=body, headers={"X-Config-Revision": self.rev()})

    def seed(self, validate=True, **extra):
        data = {"dreeve_url": "http://x", "dreeve_api_key": "secret-key", "refresh_minutes": 5,
                "markers": MARKERS, "templates": [], "route_templates": []}
        data.update(extra)
        self.store.write_text(json.dumps(data), validate=validate)


class StatusAndGeneral(ApiTestCase):
    def test_missing_file_gives_valid_default(self):
        body = self.client.get("/api/status").get_json()
        self.assertFalse(body["exists"])
        self.assertTrue(body["valid"])
        self.assertEqual(body["revision"], "none")

    def test_activity_logs_are_empty_until_an_update_succeeds(self):
        response = self.client.get("/api/activity-logs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["entries"], [])
        self.assertEqual(response.get_json()["retention_days"], 30)
        self.assertFalse((DATA_DIR / "activity-logs").exists())

    def test_corrupt_activity_log_returns_json_error(self):
        log_dir = DATA_DIR / "activity-logs"
        log_dir.mkdir()
        (log_dir / f"{dt.date.today().isoformat()}.json").write_text(
            "not json", encoding="utf8")

        response = self.client.get("/api/activity-logs")

        self.assertEqual(response.status_code, 500)
        self.assertIn("Could not read activity history", response.get_json()["error"])

    def test_meta_comes_from_upstream_constants(self):
        body = self.client.get("/api/meta").get_json()
        self.assertEqual(body["default_point_radius"], 25)
        self.assertEqual(body["refresh_minutes"]["max"], 60)
        self.assertIn("counters", body["metrics"])
        self.assertTrue(body["paths"]["config"].startswith(str(DATA_DIR.resolve())))

    def test_general_update_creates_file_and_keeps_key_hidden(self):
        r = self.put("/api/general", {"dreeve_url": "http://dreeve", "dreeve_api_key": "abc",
                                      "refresh_minutes": 10})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["dreeve_api_key_set"])
        self.assertNotIn("abc", r.get_data(as_text=True))
        self.assertEqual(json.loads(self.store.read_text())["dreeve_api_key"], "abc")
        # blank key keeps the existing one
        self.put("/api/general", {"dreeve_api_key": "", "refresh_minutes": 11})
        self.assertEqual(json.loads(self.store.read_text())["dreeve_api_key"], "abc")

    def test_activity_log_retention_can_be_saved_and_must_be_positive(self):
        self.assertEqual(
            self.client.get("/api/general").get_json()["activity_log_retention_days"],
            30,
        )
        response = self.put("/api/general", {"activity_log_retention_days": 45})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["activity_log_retention_days"], 45)
        self.assertEqual(
            json.loads(self.store.read_text())["activity_log_retention_days"], 45)
        invalid = self.put("/api/general", {"activity_log_retention_days": 0})
        self.assertEqual(invalid.status_code, 422)
        self.assertIn("positive integer", invalid.get_json()["error"])
        self.assertEqual(
            json.loads(self.store.read_text())["activity_log_retention_days"], 45)

    def test_activity_log_retention_setting_controls_history_pruning(self):
        self.seed(activity_log_retention_days=1)
        log_dir = DATA_DIR / "activity-logs"
        log_dir.mkdir()
        yesterday = dt.date.today() - dt.timedelta(days=1)
        (log_dir / f"{yesterday.isoformat()}.json").write_text(
            '[{"activity_id":"expired"}]', encoding="utf8")
        (log_dir / f"{dt.date.today().isoformat()}.json").write_text(
            '[{"activity_id":"recent"}]', encoding="utf8")

        response = self.client.get("/api/activity-logs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [entry["activity_id"] for entry in response.get_json()["entries"]],
            ["recent"],
        )
        self.assertFalse((log_dir / f"{yesterday.isoformat()}.json").exists())

    def test_refresh_minutes_out_of_range_rejected_with_upstream_message(self):
        r = self.put("/api/general", {"refresh_minutes": 1})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Refresh minutes", r.get_json()["error"])
        self.assertFalse(self.store.exists())

    def test_hr_zones_round_trip_and_removal(self):
        zones = {"1": 100, "2": 120, "3": 140, "4": 160, "5": 180}
        self.assertEqual(self.put("/api/general", {"hr_zones": zones}).status_code, 200)
        self.assertEqual(json.loads(self.store.read_text())["hr_zones"], zones)
        self.put("/api/general", {"hr_zones": None})
        self.assertNotIn("hr_zones", json.loads(self.store.read_text()))
        bad = self.put("/api/general", {"hr_zones": {"1": 100, "2": 90, "3": 140, "4": 160, "5": 180}})
        self.assertEqual(bad.status_code, 422)


class Markers(ApiTestCase):
    def test_marker_save_validate_and_clear(self):
        self.seed(markers={})
        r = self.put("/api/markers/distance", {"value": MARKERS["distance"]})
        self.assertEqual(r.status_code, 200)
        bad = self.put("/api/markers/distance", {"value": {"k": [[5, 1, "x"]]}})
        self.assertEqual(bad.status_code, 422)
        self.put("/api/markers/distance", {"value": None})
        self.assertNotIn("distance", json.loads(self.store.read_text())["markers"])

    def test_marker_rename_can_be_confirmed_when_template_reference_breaks(self):
        self.seed(
            markers={"counters": ["old"]},
            templates=[{"title": "{counters.old}", "description": ""}],
        )
        rejected = self.put("/api/markers/counters", {"value": ["new"]})
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("Invalid placeholder", rejected.get_json()["error"])
        self.assertTrue(rejected.get_json()["can_force"])

        saved = self.put("/api/markers/counters", {"value": ["new"], "force": True})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(json.loads(self.store.read_text())["markers"]["counters"], ["new"])
        names = [p["placeholder"] for p in self.client.get("/api/placeholders").get_json()["placeholders"]]
        self.assertIn("counters.new", names)
        self.assertNotIn("counters.old", names)

    def test_counter_markers_accept_integer_base_values(self):
        names = [
            "parkrun-total",
            "parkrun-lowerhutt",
            "parkrun-napier",
            "parkrun-wellington",
        ]
        self.seed(
            markers={"counters": names},
            templates=[{
                "title": "{counters.parkrun-total}",
                "description": "",
            }],
        )
        self.assertTrue(self.client.get("/api/status").get_json()["valid"])

        valid = self.put("/api/markers/counters", {
            "value": {
                "parkrun-total": 99,
                "parkrun-lowerhutt": 0,
                "parkrun-napier": 0,
                "parkrun-wellington": 1,
            },
        })
        self.assertEqual(valid.status_code, 200, valid.get_json())
        placeholders = {
            item["placeholder"]
            for item in self.client.get("/api/placeholders").get_json()["placeholders"]
        }
        self.assertIn("counters.parkrun-total", placeholders)

        invalid = self.put("/api/markers/counters", {
            "value": {"parkrun-total": True},
        })
        self.assertEqual(invalid.status_code, 422)

    def test_counter_bases_initialize_missing_values_only(self):
        import configure

        with (
            patch.object(
                configure.counters, "get_counters",
                return_value={"existing": 5},
            ),
            patch.object(configure.counters, "update_counters") as update,
        ):
            configure.validate_counters({"existing": 99, "new": 8})

        update.assert_called_once_with({"existing": 5, "new": 8})

    def test_confirmed_marker_save_still_rejects_invalid_marker_data(self):
        self.seed(markers={})
        response = self.put(
            "/api/markers/distance",
            {"value": {"bad": [[5, 1, "invalid"]]}, "force": True},
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.get_json().get("can_force", False))

    def test_unknown_metric_404(self):
        self.assertEqual(self.put("/api/markers/nope", {"value": {}}).status_code, 404)


class Templates(ApiTestCase):
    def test_crud(self):
        self.seed()
        item = {"title": "{distance.category} Run", "description": "", "priority": 1,
                "restrict": {"distance": [[1, 30]]}}
        r = self.post("/api/templates", item)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["index"], 0)
        item["title"] = ["{start_time.time_of_day} Run", "Run"]
        self.assertEqual(self.put("/api/templates/0", item).status_code, 200)
        listing = self.client.get("/api/templates").get_json()
        self.assertEqual(listing["items"][0]["title"], ["{start_time.time_of_day} Run", "Run"])
        self.assertEqual(listing["errors"], [None])
        self.assertEqual(self.put("/api/templates/5", item).status_code, 404)
        r = self.client.delete("/api/templates/0", headers={"X-Config-Revision": self.rev()})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/api/templates").get_json()["items"], [])

    def test_unknown_placeholder_rejected(self):
        self.seed()
        r = self.post("/api/templates", {"title": "{distance.nope}", "description": ""})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Invalid placeholder", r.get_json()["error"])

    def test_list_reports_per_item_errors(self):
        self.seed(validate=False, templates=[{"title": "{distance.nope}", "description": ""}])
        errors = self.client.get("/api/templates").get_json()["errors"]
        self.assertIn("Invalid placeholder", errors[0])

    def test_placeholders_follow_markers(self):
        self.seed()
        names = [p["placeholder"] for p in self.client.get("/api/placeholders").get_json()["placeholders"]]
        self.assertIn("distance.category", names)
        self.assertIn("counters.total", names)
        self.assertIn("gear.name", names)
        self.assertIn("weather", names)
        self.assertNotIn("hr_zones", names)

    def test_unmatched_date_placeholder_returns_empty_without_using_next_option(self):
        import generate

        activity_data = SimpleNamespace(
            start_date_time=dt.datetime(2026, 12, 31, 5, 15))
        config = SimpleNamespace(markers=SimpleNamespace(date={
            "dates": [["2026-12-25", "Christmas", "Christmas description"]],
        }))

        description = generate.generate_text(
            activity_data, ["{date.dates}", "Fallback"], config)

        self.assertEqual(description, "")

    def test_gear_restrictions_and_assignment_are_validated(self):
        self.seed()
        item = {
            "title": "Run",
            "description": "",
            "gear_id": "gear-assignment",
            "restrict": {"gear": [None, "gear-allowed"]},
        }

        created = self.post("/api/templates", item)

        self.assertEqual(created.status_code, 201, created.get_json())
        self.assertEqual(
            self.client.get("/api/templates").get_json()["items"][0], item)
        invalid = self.post("/api/templates", {
            "title": "Invalid", "description": "",
            "restrict": {"gear": [""]},
        })
        self.assertEqual(invalid.status_code, 422)


class GearApi(ApiTestCase):
    def test_gear_list_uses_configured_dreeve_session(self):
        self.seed()
        import activity

        gears = [{"id": "gear-one", "name": "Daily shoes", "type": "imported"}]
        with patch.object(activity, "get_gears", return_value=gears) as get_gears:
            response = self.client.get("/api/gears")

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["gears"], gears)
        self.assertEqual(get_gears.call_count, 1)


class LocationPlaceholders(ApiTestCase):
    def test_location_placeholders_are_advertised_and_validate(self):
        self.seed(markers={})

        placeholders = {
            item["placeholder"]
            for item in self.client.get("/api/placeholders").get_json()["placeholders"]
        }
        self.assertTrue({
            "location.city", "location.state", "location.country",
        }.issubset(placeholders))

        response = self.post("/api/templates", {
            "title": "{location.city}",
            "description": "{location.state}, {location.country}",
        })
        self.assertEqual(response.status_code, 201, response.get_json())

    def test_location_data_generates_values_and_falls_back_when_missing(self):
        import activity
        import dreeve_api
        import generate

        def activity_response(location):
            return SimpleNamespace(json=lambda: {
                "name": "Morning Run",
                "description": "",
                "sportType": "Run",
                "distanceInMeter": 5000,
                "movingTimeInSeconds": 1800,
                "elapsedTimeInSeconds": 1800,
                "startDateLocal": "2026-12-31T07:15:00",
                "startLatLng": None,
                "elevationInMeter": None,
                "averageCadence": None,
                "averageHeartRate": None,
                "location": location,
            })

        session = dreeve_api.ApiSession("http://dreeve.local")
        config = SimpleNamespace()
        with (
            patch.object(activity, "get_gears", return_value=[]),
            patch.object(dreeve_api, "get", return_value=activity_response({
                "city": "Wellington",
                "state": "Wellington Region",
                "countryCode": "nz",
            })),
        ):
            activity_data = activity.get_activity("activity-sample", session)

        self.assertEqual(
            generate.generate_text(
                activity_data,
                "{location.city}, {location.state}, {location.country}",
                config,
            ),
            "Wellington, Wellington Region, NZ",
        )

        with (
            patch.object(activity, "get_gears", return_value=[]),
            patch.object(dreeve_api, "get", return_value=activity_response({
                "city": None, "state": None, "countryCode": None,
            })),
        ):
            activity_without_location = activity.get_activity(
                "activity-sample", session)

        self.assertEqual(
            generate.generate_text(
                activity_without_location,
                ["City: {location.city}", "Location unavailable"],
                config,
            ),
            "Location unavailable",
        )


class WeatherApi(unittest.TestCase):
    def test_weather_uses_nearest_open_meteo_hour(self):
        import activity

        activity_time = dt.datetime.now(dt.timezone.utc).replace(
            tzinfo=None, hour=7, minute=20, second=0, microsecond=0)
        date = activity_time.date().isoformat()
        response_data = {
            "hourly": {
                "time": [
                    f"{date}T06:00", f"{date}T07:00", f"{date}T08:00",
                ],
                "temperature_2m": [11, 12.4, 13],
                "apparent_temperature": [10, 10.6, 11],
                "wind_speed_10m": [4, 6.8, 8],
                "wind_direction_10m": [0, 45, 180],
                "relative_humidity_2m": [80, 72, 60],
                "surface_pressure": [1000, 1005.5, 1012],
                "weather_code": [3, 61, 0],
                "visibility": [10000, 2500, 50000],
            },
        }
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: response_data,
        )

        with patch.object(activity.rq, "get", return_value=response) as request:
            weather = activity.get_weather(activity_time, -41.2, 174.8)

        self.assertEqual(weather, activity.Weather(
            "Slight Rain", 12, 11, 7, "NE", 72, 1006, "2.5 km",
            temperature_value=12.4, wind_speed_value=6.8))
        import generate
        self.assertIn(
            "Weather data by Open-Meteo (rounded/converted): https://open-meteo.com/",
            generate.get_weather_text(weather),
        )
        request.assert_called_once()
        self.assertEqual(request.call_args.args[0], activity.WEATHER_API_URL)
        params = request.call_args.kwargs["params"]
        self.assertEqual(params["latitude"], -41.2)
        self.assertEqual(params["longitude"], 174.8)
        self.assertEqual(params["timezone"], "auto")
        self.assertEqual(params["forecast_days"], 1)
        self.assertLessEqual(params["past_days"], activity.WEATHER_HISTORY_DAYS)
        self.assertIn("visibility", params["hourly"])

    def test_weather_unavailable_beyond_free_history_window(self):
        import activity

        activity_time = (
            dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            - dt.timedelta(days=93))
        with patch.object(activity.rq, "get") as request:
            self.assertIsNone(activity.get_weather(activity_time, 0, 0))
        request.assert_not_called()

    def test_weather_request_failure_is_logged_and_optional(self):
        import activity

        with (
            self.assertLogs(level="WARNING"),
            patch.object(activity.rq, "get", side_effect=activity.rq.Timeout("timeout")),
        ):
            self.assertIsNone(activity.get_weather(
                dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), 0, 0))


class WeatherMarkers(ApiTestCase):
    def test_weather_ranges_and_special_placeholders_validate(self):
        ranges = {
            "temperature": [
                [-100, 8, "Cold"], [8, 18, "Cool"], [18, 30, "Warm"],
            ],
            "wind_speed": [[0, 10, "Calm"], [10, None, "Windy"]],
        }
        self.seed(markers={"weather": ranges})

        placeholders = {
            item["placeholder"]
            for item in self.client.get("/api/placeholders").get_json()["placeholders"]
        }
        self.assertTrue({
            "weather.temperature", "weather.wind_speed", "weather.weather",
            "weather.attribution", "weather.temperature_value",
            "weather.wind_speed_value",
        }.issubset(placeholders))
        response = self.post("/api/templates", {
            "title": "{weather.temperature} {weather.weather}",
            "description": (
                "{weather.temperature_value}°C, "
                "{weather.wind_speed_value}mph ({weather.wind_speed})"),
        })
        self.assertEqual(response.status_code, 201, response.get_json())

    def test_weather_marker_ranges_reject_negative_wind(self):
        self.seed(markers={})

        response = self.put("/api/markers/weather", {
            "value": {
                "temperature": [[-10, 0, "Cold"]],
                "wind_speed": [[-1, 10, "Windy"]],
            },
        })

        self.assertEqual(response.status_code, 422)
        self.assertIn("non-negative", response.get_json()["error"])

    def test_title_only_weather_range_title_is_used_as_description_fallback(self):
        import generate

        config = SimpleNamespace(markers=SimpleNamespace(weather={
            "temperature": [[15, 18, "Cool"]],
        }))

        self.assertEqual(
            generate.get_numeric_text(
                17.0, "weather.temperature", config, False),
            "Cool",
        )
        self.assertEqual(
            generate.get_numeric_text(
                17.0, "weather.temperature", config, True),
            "Cool",
        )


class WeatherPlaceholderGeneration(unittest.TestCase):
    def test_activity_fetch_does_not_eagerly_request_weather(self):
        import activity
        import dreeve_api

        data = {
            "name": "Morning Run",
            "description": "",
            "sportType": "Run",
            "distanceInMeter": 5000,
            "movingTimeInSeconds": 1800,
            "elapsedTimeInSeconds": 1800,
            "startDateLocal": "2026-12-31T07:15:00",
            "startLatLng": [-41.2, 174.8],
            "elevationInMeter": None,
            "averageCadence": None,
            "averageHeartRate": None,
        }
        responses = [
            SimpleNamespace(json=lambda: data),
            SimpleNamespace(json=lambda: {"latLng": [[-41.2, 174.8]]}),
        ]
        session = dreeve_api.ApiSession("http://dreeve.local")

        with (
            patch.object(activity, "get_gears", return_value=[]),
            patch.object(dreeve_api, "get", side_effect=responses),
            patch.object(activity, "get_weather") as get_weather,
        ):
            activity_data = activity.get_activity("activity-sample", session)

        self.assertIsNone(activity_data.weather)
        self.assertFalse(activity_data.weather_loaded)
        get_weather.assert_not_called()

    def test_weather_values_condition_and_ranges_load_weather_once(self):
        import activity
        import generate

        weather = activity.Weather(
            "Light Rain", 18, 17, 13, "NE", 72, 1006, "2.5 km",
            temperature_value=18.4, wind_speed_value=12.5)
        activity_data = SimpleNamespace(
            weather=None,
            weather_loaded=False,
            start_date_time=dt.datetime(2026, 12, 31, 7, 20),
            start_lat_long=[-41.2, 174.8],
        )
        config = SimpleNamespace(markers=SimpleNamespace(weather={
            "temperature": [
                [-100, 18, "Cool"], [18, 25, "Warm", "Just right"],
            ],
            "wind_speed": [[0, 10, "Calm"], [10, 20, "Breezy"]],
        }))

        with patch.object(activity, "get_weather", return_value=weather) as fetch:
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.weather", config, False), "Light Rain")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.temperature", config, False), "Warm")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.temperature", config, True), "Just right")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.wind_speed", config, False), "Breezy")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.temperature_value", config, False), "18.4")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.wind_speed_value", config, False), "12.5")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather.attribution", config, False),
                "Weather data by Open-Meteo (rounded/converted): https://open-meteo.com/")
            self.assertEqual(generate.get_placeholder_value(
                activity_data, "weather", config, True),
                generate.get_weather_text(weather))

        fetch.assert_called_once_with(
            activity_data.start_date_time, -41.2, 174.8)


class HeartRatePlaceholderGeneration(ApiTestCase):
    def test_hr_zones_skip_zero_duration_samples(self):
        import generate

        result = generate.get_heart_rate_text(
            [140, 150], [0, 10],
            {1: 100, 2: 120, 3: 140, 4: 160, 5: 180},
        )

        self.assertIn("Zone 3: 00:10 (100%)", result)

    def test_hr_zones_with_no_elapsed_time_show_zero_percent(self):
        import generate

        result = generate.get_heart_rate_text(
            [140, 150], [0, 0],
            {1: 100, 2: 120, 3: 140, 4: 160, 5: 180},
        )

        self.assertIn("Zone 3: 00:00 (0%)", result)


class TemplateAlternativeDiagnostics(ApiTestCase):
    def test_unavailable_placeholder_is_logged_when_using_fallback(self):
        import generate

        activity_data = SimpleNamespace(weather=None, weather_loaded=True)

        with self.assertLogs(level="WARNING") as logs:
            result = generate.generate_text(
                activity_data, ["Weather: {weather}", "Fallback"],
                SimpleNamespace())

        self.assertEqual(result, "Fallback")
        self.assertIn("Placeholder {weather}", logs.output[0])
        self.assertIn("Weather data is unavailable", logs.output[0])


class ActivitySelector(ApiTestCase):
    def test_activity_selector_returns_url_and_display_summary(self):
        self.seed()
        import activity

        with patch.object(activity, "get_activity_summaries", return_value=[{
            "id": "activity-sample",
            "title": "Morning Run",
            "distance_km": 5.26,
            "start_date_time": "2026-12-31T07:15:00",
        }]):
            response = self.client.get("/api/activities")

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["activities"], [{
            "url": "http://x/activities/activity-sample",
            "label": "Morning Run - 5.3 km - 2026-12-31T07:15:00",
        }])

    def test_activity_summaries_fetch_all_pages(self):
        import activity
        import dreeve_api

        def page(activity_id, title, page_number, total_pages):
            return SimpleNamespace(json=lambda: {
                "activities": [{
                    "id": activity_id,
                    "name": title,
                    "distanceInMeter": 5000,
                    "startDateLocal": "2026-12-31T07:15:00",
                }],
                "pagination": {"page": page_number, "totalPages": total_pages},
            })

        with patch.object(
            dreeve_api, "get",
            side_effect=[
                page("activity-one", "First", 1, 2),
                page("activity-two", "Second", 2, 2),
            ],
        ) as get_page:
            summaries = activity.get_activity_summaries(
                dreeve_api.ApiSession("http://dreeve.local"))

        self.assertEqual([item["id"] for item in summaries], [
            "activity-one", "activity-two"])
        self.assertEqual(get_page.call_count, 2)
        self.assertEqual(
            [call.args[2]["pagination[page]"] for call in get_page.call_args_list],
            [1, 2],
        )


class RouteTemplates(ApiTestCase):
    def test_underscore_api_path_lists_route_templates(self):
        self.seed(route_templates=[{
            "title": "Loop",
            "description": "",
            "restrict": {},
            "points": [[-41.2, 174.8, 25]],
        }])

        response = self.client.get("/api/route_templates")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["items"][0]["title"], "Loop")

    def test_restrict_is_always_written(self):
        self.seed()
        r = self.post("/api/route-templates", {"title": "Loop", "description": "",
                                               "points": [[-41.2, 174.8, 40]]})
        self.assertEqual(r.status_code, 201)
        saved = json.loads(self.store.read_text())["route_templates"][0]
        self.assertEqual(saved["restrict"], {})
        self.assertEqual(saved["points"], [[-41.2, 174.8, 40]])

    def test_two_templates_without_restrict_do_not_crash_the_parser(self):
        self.seed()
        for name in ("A", "B"):
            self.assertEqual(self.post("/api/route-templates", {
                "title": name, "description": "", "points": [[1, 2]]}).status_code, 201)

    def test_blacklist_and_validation(self):
        self.seed()
        ok = self.post("/api/route-templates", {
            "title": "Loop", "description": "", "points": [[1, 2, 30]],
            "restrict": {"blacklist": [[3, 4, 10]]}})
        self.assertEqual(ok.status_code, 201)
        bad = self.post("/api/route-templates", {
            "title": "Bad", "description": "", "points": [[95, 2, 30]]})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("latitude out of range", bad.get_json()["error"])

    def test_empty_points_is_a_warning_not_an_error(self):
        self.seed()
        self.assertEqual(self.post("/api/route-templates", {
            "title": "Any", "description": ""}).status_code, 201)
        warnings = self.client.get("/api/status").get_json()["warnings"]
        self.assertTrue(any("no route points" in w for w in warnings))


class SingleTemplateRun(ApiTestCase):
    activity_url = (
        "https://dreeve.internal.andc.nz/activities/"
        "activity-d9576eb5-fa69-48d3-b350-bdfb4343420b"
    )

    def fake_activity(self, route=None):
        return SimpleNamespace(
            id="activity-d9576eb5-fa69-48d3-b350-bdfb4343420b",
            title="Morning Run",
            description="",
            distance=5.0,
            pace=360.0,
            start_date_time=dt.datetime(2026, 1, 1, 7),
            lat_long_stream=route,
        )

    def test_test_uses_selected_template_without_patching_or_saving_counters(self):
        self.seed(
            markers={"counters": {"total": 99}},
            templates=[
                {"title": "First", "description": ""},
                {"title": "{counters.total}", "description": "{counters.total}"},
            ],
        )
        import activity

        with (
            patch.object(activity, "get_activity", return_value=self.fake_activity()) as get_activity,
            patch.object(activity, "update_activity") as update_activity,
        ):
            response = self.post("/api/run", {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 1,
                "action": "test",
            })

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["proposed"], {"title": "100", "description": "100"})
        self.assertFalse(response.get_json()["applied"])
        self.assertEqual(
            get_activity.call_args.args[0],
            "activity-d9576eb5-fa69-48d3-b350-bdfb4343420b",
        )
        update_activity.assert_not_called()
        self.assertFalse((DATA_DIR / "counters.json").exists())
        self.assertFalse((DATA_DIR / "activity-logs").exists())

    def test_run_increments_reused_counter_once_per_generation(self):
        self.seed(
            markers={"counters": {"total": 99}},
            templates=[{
                "title": "{counters.total}",
                "description": "{counters.total}",
            }],
        )
        import activity

        with (
            patch.object(activity, "get_activity", return_value=self.fake_activity()),
            patch.object(activity, "update_activity") as update_activity,
        ):
            first = self.post("/api/run", {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 0,
                "action": "run",
            })
            second = self.post("/api/run", {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 0,
                "action": "run",
            })

        self.assertEqual(
            first.get_json()["proposed"], {"title": "100", "description": "100"})
        self.assertEqual(
            second.get_json()["proposed"], {"title": "101", "description": "101"})
        self.assertEqual(
            json.loads((DATA_DIR / "counters.json").read_text()), {"total": 101})
        self.assertEqual(update_activity.call_count, 2)

    def test_run_patches_selected_template_title_and_description(self):
        self.seed(templates=[{
            "title": "Updated title",
            "description": "Updated description",
        }])
        import activity

        with (
            patch.object(activity, "get_activity", return_value=self.fake_activity()),
            patch.object(activity, "update_activity") as update_activity,
        ):
            response = self.post("/api/run", {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 0,
                "action": "run",
            })

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertTrue(response.get_json()["applied"])
        self.assertEqual(
            update_activity.call_args.args[:3],
            (
                "activity-d9576eb5-fa69-48d3-b350-bdfb4343420b",
                "Updated title",
                "Updated description",
            ),
        )
        history = self.client.get("/api/activity-logs").get_json()
        self.assertEqual(history["retention_days"], 30)
        self.assertEqual(history["entries"][0], {
            "date": dt.date.today().isoformat(),
            "activity_id": "activity-d9576eb5-fa69-48d3-b350-bdfb4343420b",
            "old_title": "Morning Run",
            "old_description": "",
            "new_title": "Updated title",
            "new_description": "Updated description",
        })

    def test_gear_placeholder_and_assignment_apply_only_when_unassigned(self):
        self.seed(templates=[{
            "title": "{gear.name}",
            "description": "",
            "gear_id": "gear-template",
        }])
        import activity

        unassigned = self.fake_activity()
        unassigned.gear_name = "Trail shoes"
        assigned = self.fake_activity()
        assigned.gear_id = "gear-existing"
        assigned.gear_name = "Old shoes"
        with (
            patch.object(
                activity, "get_activity", side_effect=[unassigned, assigned]),
            patch.object(activity, "update_activity") as update_activity,
        ):
            request = {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 0,
                "action": "run",
            }
            first = self.post("/api/run", request)
            second = self.post("/api/run", request)

        self.assertEqual(first.status_code, 200, first.get_json())
        self.assertEqual(first.get_json()["proposed"]["title"], "Trail shoes")
        self.assertEqual(second.status_code, 200, second.get_json())
        self.assertEqual(second.get_json()["proposed"]["title"], "Old shoes")
        self.assertEqual(
            [call.kwargs["gear_id"] for call in update_activity.call_args_list],
            ["gear-template", None],
        )

    def test_existing_gear_restriction_controls_template_match(self):
        self.seed(templates=[{
            "title": "Allowed gear",
            "description": "",
            "restrict": {"gear": ["gear-allowed"]},
        }])
        import activity

        rejected = self.fake_activity()
        rejected.gear_id = "gear-other"
        accepted = self.fake_activity()
        accepted.gear_id = "gear-allowed"
        with patch.object(
            activity, "get_activity", side_effect=[rejected, accepted],
        ):
            request = {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 0,
                "action": "test",
            }
            not_matched = self.post("/api/run", request)
            matched = self.post("/api/run", request)

        self.assertEqual(not_matched.status_code, 422)
        self.assertEqual(matched.status_code, 200, matched.get_json())
        self.assertEqual(matched.get_json()["proposed"]["title"], "Allowed gear")

    def test_batch_test_previews_unseen_activities_without_side_effects(self):
        self.seed(
            markers={"counters": {"total": 99}},
            templates=[{"title": "{counters.total}", "description": ""}],
        )
        import activity

        eligible = self.fake_activity()
        eligible.type = "Run"
        eligible.lat_long_stream = None
        ineligible = self.fake_activity()
        ineligible.type = "Ride"
        with (
            patch.object(
                activity, "get_activities", return_value=[eligible, ineligible]
            ) as get_activities,
            patch.object(activity, "update_activity") as update_activity,
        ):
            response = self.post("/api/run-all", {"action": "test"})

        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body["scanned_count"], 2)
        self.assertEqual(body["eligible_count"], 1)
        self.assertEqual(body["processed_count"], 1)
        self.assertEqual(body["results"][0]["proposed"]["title"], "100")
        self.assertEqual(body["results"][0]["status"], "preview")
        self.assertEqual(body["results"][1]["status"], "skipped")
        self.assertFalse(get_activities.call_args.kwargs["mark_seen"])
        update_activity.assert_not_called()
        self.assertFalse((DATA_DIR / "counters.json").exists())

    def test_batch_run_updates_eligible_activities_and_marks_seen(self):
        self.seed(
            markers={"counters": {"total": 99}},
            templates=[{"title": "{counters.total}", "description": ""}],
        )
        import activity

        candidate = self.fake_activity()
        candidate.type = "Run"
        candidate.lat_long_stream = None
        with (
            patch.object(
                activity, "get_activities", return_value=[candidate]
            ) as get_activities,
            patch.object(activity, "update_activity") as update_activity,
        ):
            response = self.post("/api/run-all", {"action": "run"})

        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body["processed_count"], 1)
        self.assertEqual(body["results"][0]["status"], "applied")
        self.assertTrue(get_activities.call_args.kwargs["mark_seen"])
        update_activity.assert_called_once()
        self.assertEqual(json.loads((DATA_DIR / "counters.json").read_text()), {"total": 100})
        history = self.client.get("/api/activity-logs").get_json()
        self.assertEqual(history["entries"][0]["activity_id"], candidate.id)
        self.assertEqual(history["entries"][0]["new_title"], "100")

    def test_batch_run_rejects_unknown_action(self):
        response = self.post("/api/run-all", {"action": "preview"})
        self.assertEqual(response.status_code, 422)

    def test_route_template_checks_the_selected_route(self):
        self.seed(route_templates=[{
            "title": "Route title",
            "description": "Route description",
            "restrict": {},
            "points": [[-41.2, 174.8, 25]],
        }])
        import activity

        with patch.object(
            activity, "get_activity",
            side_effect=[
                self.fake_activity([[0, 0]]),
                self.fake_activity([[-41.2, 174.8]]),
            ],
        ):
            request = {
                "activity_url": self.activity_url,
                "template_type": "route_templates",
                "template_index": 0,
                "action": "test",
            }
            rejected = self.post("/api/run", request)
            response = self.post("/api/run", request)

        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["proposed"]["title"], "Route title")

    def test_invalid_activity_url_is_rejected(self):
        response = self.post("/api/run", {
            "activity_url": "https://dreeve.internal.andc.nz/activities/123",
            "template_type": "templates",
            "template_index": 0,
            "action": "test",
        })
        self.assertEqual(response.status_code, 422)

    def test_valid_template_can_run_while_another_template_is_invalid(self):
        self.seed(
            validate=False,
            templates=[
                {"title": "{distance.missing}", "description": ""},
                {"title": "Valid template", "description": ""},
            ],
        )
        import activity

        with patch.object(activity, "get_activity", return_value=self.fake_activity()):
            response = self.post("/api/run", {
                "activity_url": self.activity_url,
                "template_type": "templates",
                "template_index": 1,
                "action": "test",
            })

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["proposed"]["title"], "Valid template")

    def test_activity_patch_sends_name_and_description(self):
        import activity
        import dreeve_api

        session = dreeve_api.ApiSession("http://dreeve.local")
        with patch.object(dreeve_api, "patch") as patch_activity:
            activity.update_activity(
                "activity-sample", "New title", "New description", session)
            activity.update_activity(
                "activity-sample", "New title", "New description", session,
                gear_id="gear-sample")

        calls = patch_activity.call_args_list
        self.assertEqual(
            calls[0].args[1:3],
            (
                "/api/v1/activities/activity-sample",
                {"name": "New title", "description": "New description"},
            ),
        )
        self.assertEqual(
            calls[1].args[2],
            {"name": "New title", "description": "New description",
             "gearId": "gear-sample"},
        )


class RawAndBackups(ApiTestCase):
    def test_raw_view_hides_key_and_save_restores_it(self):
        self.seed()
        text = self.client.get("/api/raw").get_json()["text"]
        self.assertNotIn("secret-key", text)
        self.assertIn(SECRET_SENTINEL, text)
        self.assertEqual(self.put("/api/raw", {"text": text}).status_code, 200)
        self.assertEqual(json.loads(self.store.read_text())["dreeve_api_key"], "secret-key")

    def test_raw_validation_can_be_forced(self):
        self.seed()
        data = json.loads(self.store.read_text())
        data["refresh_minutes"] = 1
        text = json.dumps(data)
        self.assertEqual(self.put("/api/raw", {"text": text}).status_code, 422)
        self.assertEqual(self.put("/api/raw", {"text": text, "force": True}).status_code, 200)
        self.assertEqual(self.put("/api/raw", {"text": "{nope", "force": True}).status_code, 422)

    def test_validate_endpoint(self):
        ok = self.client.post("/api/validate", json={"text": json.dumps(
            {"dreeve_url": "u", "dreeve_api_key": "k"})}).get_json()
        self.assertTrue(ok["valid"])
        bad = self.client.post("/api/validate", json={"text": "{}"}).get_json()
        self.assertFalse(bad["valid"])
        self.assertIn("dreeve url", bad["error"])

    def test_backups_are_created_pruned_and_restorable(self):
        self.seed()
        for minutes in (6, 7, 8, 9, 10):
            self.put("/api/general", {"refresh_minutes": minutes})
        backups = self.client.get("/api/backups").get_json()["backups"]
        self.assertEqual(len(backups), 3)  # max_backups=3
        name = backups[0]["name"]
        self.assertEqual(self.post(f"/api/backups/{name}/restore", {}).status_code, 200)
        self.assertEqual(self.post("/api/backups/config-19990101-000000.json/restore", {}).status_code, 404)
        self.assertEqual(self.post("/api/backups/..%2Fconfig.json/restore", {}).status_code, 404)

    def test_stale_revision_is_rejected(self):
        self.seed()
        r = self.client.put("/api/general", json={"refresh_minutes": 9},
                            headers={"X-Config-Revision": "deadbeef"})
        self.assertEqual(r.status_code, 409)

    def test_counters_file_is_not_created_by_validation(self):
        self.seed()
        self.assertFalse((DATA_DIR / "counters.json").exists())

    def test_non_json_body_is_a_json_error(self):
        r = self.client.put("/api/general", data="x", content_type="text/plain")
        self.assertEqual(r.status_code, 415)
        self.assertIn("error", r.get_json())


class Auth(unittest.TestCase):
    def test_basic_auth_when_configured(self):
        app = create_app(make_settings(username="me", password="pw"))
        client = app.test_client()
        self.assertEqual(client.get("/").status_code, 401)
        self.assertEqual(client.get("/healthz").status_code, 200)
        import base64
        good = {"Authorization": "Basic " + base64.b64encode(b"me:pw").decode()}
        bad = {"Authorization": "Basic " + base64.b64encode(b"me:no").decode()}
        self.assertEqual(client.get("/api/status", headers=good).status_code, 200)
        self.assertEqual(client.get("/api/status", headers=bad).status_code, 401)


class Pages(ApiTestCase):
    def test_pages_render(self):
        for url in ("/", "/markers", "/templates", "/route-templates", "/raw", "/run", "/logs"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        overview = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="g-log-retention"', overview)


if __name__ == "__main__":
    unittest.main()
