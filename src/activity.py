"""
Module responsible for fetching recent activities and updating activity data.
This includes tracking seen activities to avoid re-fetching.
Also provides the Activity data class for obtaining various activity metrics.
"""
import datetime as dt
import logging
import sqlite3
from dataclasses import dataclass

import dreeve_api
from const import SEEN_ACTIVITIES_FILE, WEATHER_DB_FILE
from utils import haversine_distance


GET_ACTIVITIES_URL = "/api/v1/activities"
GET_ACTIVITY_URL = "/api/v1/activities/{id}"
GET_ACTIVITY_STREAMS_URL = "/api/v1/activities/{id}/streams"
GET_GEARS_URL = "/api/v1/gear"
PATCH_ACTIVITY_URL = "/api/v1/activities/{id}"
# Maximum number of recent activities to scan.
RECENT_ACTIVITIES_COUNT = 5
ACTIVITY_LIST_PAGE_SIZE = 100
# Approximate maximum seen activities to store (may be slightly more).
# This is to prevent the file becoming big over time.
# Recording this many activities as processed is fine because
# reasonable usage of the program will not re-process very old activities.
MAX_SEEN_ACTIVITIES_COUNT = 1000
# Isoformat date length without time zone info.
ISO_DATE_LENGTH = len("YYYY-MM-DDTHH:MM:SS")
# Maximum allowed distance between activity start position
# and weather forecast lat/long.
MAX_WEATHER_DISTANCE = 20
# Weather visibilites int to string as seen in the BBC Weather project.
VISIBILITIES = {
    0: "Very Poor", 1: "Poor", 2: "Moderate",
    3: "Good", 4: "Very Good", 5: "Excellent"
}
# From https://www.metoffice.gov.uk/services/data/datapoint/code-definitions
WEATHER_TYPES = {
    0: "Clear Sky", 1: "Sunny", 2: "Partly Cloudy", 3: "Sunny Intervals",
    5: "Mist", 6: "Fog", 7: "Light Cloud", 8: "Thick Cloud",
    9: "Light Rain Showers", 10: "Light Rain Showers",
    11: "Drizzle", 12: "Light Rain", 13: "Heavy Rain Showers",
    14: "Heavy Rain Showers", 15: "Heavy Rain",
    16: "Sleet Showers", 17: "Sleet Showers", 18: "Sleet",
    19: "Hail Showers", 20: "Hail Showers", 21: "Hail",
    22: "Light Snow Showers", 23: "Light Snow Showers", 24: "Light Snow",
    25: "Heavy Snow Showers", 26: "Heavy Snow Showers", 27: "Heavy Snow",
    28: "Thundery Showers", 29: "Thundery Showers", 30: "Thunder"
}
# Possible auto-generated titles (by time of day, as always seen).
DEFAULT_TITLES = (
    "Morning Run", "Lunch Run", "Afternoon Run", "Evening Run", "Night Run")


@dataclass
class Weather:
    """Weather data class - provides weather info for an activity."""
    weather_type: str
    temperature: int
    feels_like_temperature: int
    wind_speed: int
    wind_direction: str
    humidity: int
    pressure: int
    visibility: str


@dataclass
class Activity:
    """Activity data class - distance, pace, elevation, date/time etc."""
    id: int | str
    title: str
    description: str | None
    type: str
    distance: float
    moving_time: int
    elapsed_time: int
    pace: float
    start_date_time: dt.datetime
    start_lat_long: list[float] | None
    elevation: float | None
    elevation_per_km: float | None
    cadence: float | None
    lat_long_stream: list[list[float]] | None
    heart_rate_stream: list[int] | None
    time_stream: list[int] | None
    weather: Weather | None
    gear_id: str | None = None
    gear_name: str | None = None


def get_seen_activities() -> set[int]:
    """Returns a set of activity IDs already processed by the program."""
    if not SEEN_ACTIVITIES_FILE.is_file():
        return set()
    with SEEN_ACTIVITIES_FILE.open("r", encoding="utf8") as f:
        return set(
            map(str, f.read().splitlines()[-MAX_SEEN_ACTIVITIES_COUNT:]))


def update_seen_activities(seen_activities: set[int]) -> None:
    """Updates the seen activities file."""
    with SEEN_ACTIVITIES_FILE.open("w", encoding="utf8") as f:
        f.write("\n".join(map(str, sorted(seen_activities))))


def get_weather(
    date_time: dt.datetime, latitude: float, longitude: float
) -> Weather | None:
    """Returns weather data for an activity if available, else None."""
    if not WEATHER_DB_FILE.is_file():
        return None
    timestamp = date_time.replace(tzinfo=dt.timezone.utc).timestamp()
    with sqlite3.connect(WEATHER_DB_FILE) as conn:
        cursor = conn.cursor()
        location_records = cursor.execute(
            "SELECT location_id, latitude, longitude FROM locations"
        ).fetchall()
        min_distance = float("inf")
        location_id = None
        for location in location_records:
            distance = haversine_distance(
                latitude, longitude, location[1], location[2])
            if distance <= MAX_WEATHER_DISTANCE and distance < min_distance:
                min_distance = distance
                location_id = location[0]
        if location_id is None:
            # No suitable location in the database found.
            return None
        weather_records = cursor.execute(
            """
            SELECT timestamp, temperature, feels_like_temperature,
            wind_speed, wind_direction, humidity, pressure, visibility,
            weather_type FROM weather_times
            WHERE location_id = ? AND ABS(timestamp - ?) < 3600
            """, (location_id, timestamp)).fetchall()
    if not weather_records:
        # No data for the time of the activity obtained.
        return None
    # Select closest time to the activity, and unpack into variables.
    (
        _, temperature, feels_like_temperature, wind_speed,
        wind_direction, humidity, pressure, visibility, weather_type
    ) = min(weather_records, key=lambda record: abs(timestamp - record[0]))
    visibility = VISIBILITIES[visibility]
    weather_type = WEATHER_TYPES[weather_type]
    return Weather(
        weather_type, temperature, feels_like_temperature,
        wind_speed, wind_direction, humidity, pressure, visibility)


def get_gears(session: dreeve_api.ApiSession) -> list[dict]:
    """Fetches the configured athlete's gear list from Dreeve."""
    data = dreeve_api.get(
        session, GET_GEARS_URL, validate_function=dreeve_api.is_status_200
    ).json()
    gears = data.get("gear") if isinstance(data, dict) else None
    if not isinstance(gears, list):
        raise RuntimeError("Dreeve returned an invalid gear list.")
    if any(
        not isinstance(gear, dict)
        or not isinstance(gear.get(dreeve_api.GEAR_ID_KEY), str)
        or not isinstance(gear.get(dreeve_api.GEAR_NAME_KEY), str)
        for gear in gears
    ):
        raise RuntimeError("Dreeve returned an invalid gear entry.")
    return gears


def get_activity_summaries(session: dreeve_api.ApiSession) -> list[dict]:
    """Fetches all activity summaries for the individual-template selector."""
    summaries = []
    page = 1
    while True:
        params = {
            "pagination[size]": ACTIVITY_LIST_PAGE_SIZE,
            "pagination[page]": page,
        }
        data = dreeve_api.get(
            session, GET_ACTIVITIES_URL, params,
            dreeve_api.is_status_200).json()
        if not isinstance(data, dict):
            raise RuntimeError("Dreeve returned an invalid activity list.")
        activities = data.get("activities")
        pagination = data.get("pagination")
        if not isinstance(activities, list) or not isinstance(pagination, dict):
            raise RuntimeError("Dreeve returned an invalid activity list.")
        total_pages = pagination.get("totalPages")
        if type(total_pages) is not int or total_pages < 0:
            raise RuntimeError("Dreeve returned invalid activity pagination.")
        for item in activities:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get(dreeve_api.ACTIVITY_ID_KEY), str)
                or not isinstance(item.get(dreeve_api.ACTIVITY_NAME_KEY), str)
                or not isinstance(item.get(dreeve_api.ACTIVITY_DISTANCE_KEY), (int, float))
                or not isinstance(item.get(dreeve_api.ACTIVITY_START_DATE_LOCAL_KEY), str)
            ):
                raise RuntimeError("Dreeve returned an invalid activity summary.")
            summaries.append({
                "id": item[dreeve_api.ACTIVITY_ID_KEY],
                "title": item[dreeve_api.ACTIVITY_NAME_KEY],
                "distance_km": item[dreeve_api.ACTIVITY_DISTANCE_KEY] / 1000,
                "start_date_time": item[dreeve_api.ACTIVITY_START_DATE_LOCAL_KEY],
            })
        if page >= total_pages:
            return summaries
        page += 1


def get_activity(
    activity_id: int | str,
    session: dreeve_api.ApiSession,
    gears: list[dict] | None = None,
) -> Activity:
    """Fetches detailed activity info and returns an Activity object."""
    if gears is None:
        gears = get_gears(session)
    gear_by_id = {
        gear[dreeve_api.GEAR_ID_KEY]: gear for gear in gears
    }
    url = GET_ACTIVITY_URL.format(id=activity_id)
    data = dreeve_api.get(
        session, url, validate_function=dreeve_api.is_status_200).json()
    title = data[dreeve_api.ACTIVITY_NAME_KEY]
    description = data[dreeve_api.ACTIVITY_DESCRIPTION_KEY]
    activity_type = data[dreeve_api.ACTIVITY_TYPE_KEY]
    distance = data[dreeve_api.ACTIVITY_DISTANCE_KEY] / 1000 # m to km
    moving_time = data[dreeve_api.ACTIVITY_MOVING_TIME_KEY]
    elapsed_time = data[dreeve_api.ACTIVITY_ELAPSED_TIME_KEY]
    pace = moving_time / distance # s/km
    start_date_time = dt.datetime.fromisoformat(
        data[dreeve_api.ACTIVITY_START_DATE_LOCAL_KEY][:ISO_DATE_LENGTH])
    start_lat_long = data.get(dreeve_api.ACTIVITY_START_LATLNG_KEY)
    elevation = data.get(dreeve_api.ACTIVITY_TOTAL_ELEVATION_GAIN_KEY)
    elevation_per_km = elevation / distance if elevation is not None else None
    cadence = (
        data[dreeve_api.ACTIVITY_AVERAGE_CADENCE_KEY] * 2
        if data.get(dreeve_api.ACTIVITY_AVERAGE_CADENCE_KEY) is not None
        else None) # One -> both feet steps.
    gear_id = data.get(dreeve_api.ACTIVITY_GEAR_ID_KEY)
    gear = gear_by_id.get(gear_id)

    stream_url = GET_ACTIVITY_STREAMS_URL.format(id=activity_id)
    keys = []
    has_location = bool(data.get(dreeve_api.ACTIVITY_START_LATLNG_KEY))
    if has_location:
        keys.append(dreeve_api.ACTIVITY_STREAM_LATLNG_KEY)
    if data[dreeve_api.ACTIVITY_HAS_HEARTRATE_KEY]:
        keys.append(dreeve_api.ACTIVITY_STREAM_HEARTRATE_KEY)
    if keys:
        # Also need time stream if collecting HR stream - for zones duration.
        if dreeve_api.ACTIVITY_STREAM_HEARTRATE_KEY in keys:
            keys.append(dreeve_api.ACTIVITY_STREAM_TIME_KEY)
        params = {
            "keys": ",".join(keys),
            "key_by_type": True
        }
        stream_data = dreeve_api.get(
            session, stream_url, params,
            dreeve_api.is_status_200).json()
        lat_long_stream = stream_data.get(
            dreeve_api.ACTIVITY_STREAM_DATA_KEY, {})
        heart_rate_stream = stream_data.get(
            dreeve_api.ACTIVITY_STREAM_HEARTRATE_KEY, {})
        time_stream = stream_data.get(
            dreeve_api.ACTIVITY_STREAM_TIME_KEY, {})
        # Verify HR stream is the same length as the time stream.
        if (
            heart_rate_stream is not None
            and len(heart_rate_stream) != len(time_stream)
        ):
            heart_rate_stream = None
            time_stream = None
    else:
        lat_long_stream = None
        heart_rate_stream = None
        time_stream = None
    if has_location:
        weather = get_weather(
            start_date_time, *data[dreeve_api.ACTIVITY_START_LATLNG_KEY])
    else:
        weather = None
    return Activity(
        activity_id, title, description, activity_type, distance, moving_time,
        elapsed_time, pace, start_date_time, start_lat_long,elevation, elevation_per_km,
        cadence, lat_long_stream, heart_rate_stream, time_stream, weather,
        gear_id,
        gear.get(dreeve_api.GEAR_NAME_KEY) if gear else None)


def get_activities(
    session: dreeve_api.ApiSession, mark_seen: bool = True
) -> list[Activity]:
    """Returns list of recent activities not already seen by the program."""
    params = {
        "per_page": RECENT_ACTIVITIES_COUNT
    }
    response = dreeve_api.get(
        session, GET_ACTIVITIES_URL, params,
        dreeve_api.is_status_200).json()
    gears = get_gears(session)
    seen_activities = get_seen_activities()
    activities = []
    for activity_dict in response['activities']:
        activity_id = activity_dict["id"]
        if activity_id in seen_activities:
            continue
        seen_activities.add(activity_id)
        activity_data = get_activity(activity_id, session, gears)
        activities.append(activity_data)
    if activities and mark_seen:
        update_seen_activities(seen_activities)
    return activities


def can_process_activity(activity: Activity) -> bool:
    """
    Returns True if an activity can be processed by the program.
    - The activity must be a run.
    - The title must be the default <time_of_day> Run
    - The description must be empty (None).
    """
    if activity.type != "Run":
        logging.info(
            f"Activity {activity.id} will not be processed because "
            f"it is not a Run, but a {activity.type}.")
    elif activity.title not in DEFAULT_TITLES:
        logging.info(
            f"Activity {activity.id} will not be processed because "
            f"it has a non-default title: {activity.title}")
    elif (activity.description or "").strip():
        # Not empty - contains non-whitespace characters.
        logging.info(
            f"Activity {activity.id} will not be processed because "
            "it has a non-empty description.")
    else:
        logging.info(
            f"Activity {activity.id} can be processed by the program."
        )
        return True
    return False


def update_activity(
    activity_id: int | str, title: str, description: str,
    session: dreeve_api.ApiSession, gear_id: str | None = None
) -> None:
    """
    Updates an activity with a given ID by setting its title and description
    to the ones generated by this program.
    """
    url = PATCH_ACTIVITY_URL.format(id=activity_id)
    data = {"name": title, "description": description}
    if gear_id is not None:
        data[dreeve_api.ACTIVITY_GEAR_ID_KEY] = gear_id
    dreeve_api.patch(
        session, url, data, dreeve_api.is_status_200)
    logging.info(
        f"Successfully updated the title/description of activity "
        f"{activity_id}. Title: {title}")
