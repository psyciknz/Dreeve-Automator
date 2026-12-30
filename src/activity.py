"""
Module responsible for fetching recent activities and updating activity data.
This includes tracking seen activities to avoid re-fetching.
Also provides the Activity data class for obtaining various activity metrics.
"""
import datetime as dt
import logging
import math
from dataclasses import dataclass

import requests as rq

import dreeve_api
from const import SEEN_ACTIVITIES_FILE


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
WEATHER_API_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_API_TIMEOUT = 15
WEATHER_HISTORY_DAYS = 92
WEATHER_API_FIELDS = (
    "temperature_2m", "apparent_temperature", "wind_speed_10m",
    "wind_direction_10m", "relative_humidity_2m", "surface_pressure",
    "weather_code", "visibility",
)
WEATHER_CODES = {
    0: "Clear Sky", 1: "Mainly Clear", 2: "Partly Cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime Fog",
    51: "Light Drizzle", 53: "Moderate Drizzle", 55: "Dense Drizzle",
    56: "Light Freezing Drizzle", 57: "Dense Freezing Drizzle",
    61: "Slight Rain", 63: "Moderate Rain", 65: "Heavy Rain",
    66: "Light Freezing Rain", 67: "Heavy Freezing Rain",
    71: "Slight Snowfall", 73: "Moderate Snowfall", 75: "Heavy Snowfall",
    77: "Snow Grains", 80: "Slight Rain Showers",
    81: "Moderate Rain Showers", 82: "Violent Rain Showers",
    85: "Slight Snow Showers", 86: "Heavy Snow Showers",
    95: "Thunderstorm", 96: "Thunderstorm with Slight Hail",
    99: "Thunderstorm with Heavy Hail",
}
WIND_DIRECTIONS = (
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
)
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
    temperature_value: float | None = None
    wind_speed_value: float | None = None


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
    location_city: str | None = None
    location_state: str | None = None
    location_country: str | None = None
    weather_loaded: bool = False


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
    """Fetches the closest hourly Open-Meteo record within one hour."""
    days_ago = (
        dt.datetime.now(dt.timezone.utc).date() - date_time.date()).days
    if days_ago > WEATHER_HISTORY_DAYS:
        logging.info(
            "Weather is unavailable for activity date %s; Open-Meteo's "
            "free forecast history covers only the past %s days.",
            date_time.date(), WEATHER_HISTORY_DAYS)
        return None

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "hourly": ",".join(WEATHER_API_FIELDS),
        "temperature_unit": "celsius",
        "wind_speed_unit": "mph",
        "timezone": "auto",
        "past_days": min(WEATHER_HISTORY_DAYS, max(0, days_ago + 2)),
        "forecast_days": 1,
    }
    try:
        response = rq.get(
            WEATHER_API_URL, params=params, timeout=WEATHER_API_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except rq.RequestException as error:
        logging.warning(
            "Open-Meteo weather request failed for activity time %s: %s",
            date_time.isoformat(), error)
        return None

    hourly = data.get("hourly") if isinstance(data, dict) else None
    times = hourly.get("time") if isinstance(hourly, dict) else None
    if not isinstance(times, list):
        raise RuntimeError("Open-Meteo returned invalid hourly weather data.")
    values = {}
    for field in WEATHER_API_FIELDS:
        field_values = hourly.get(field)
        if not isinstance(field_values, list) or len(field_values) != len(times):
            raise RuntimeError(
                f"Open-Meteo returned invalid hourly data for {field}.")
        values[field] = field_values

    activity_time = date_time.replace(tzinfo=None)
    closest = None
    for index, value in enumerate(times):
        if not isinstance(value, str):
            raise RuntimeError("Open-Meteo returned an invalid hourly timestamp.")
        try:
            sample_time = dt.datetime.fromisoformat(value).replace(tzinfo=None)
        except ValueError as error:
            raise RuntimeError(
                "Open-Meteo returned an invalid hourly timestamp.") from error
        time_difference = abs((sample_time - activity_time).total_seconds())
        if time_difference >= 3600:
            continue
        sample = tuple(values[field][index] for field in WEATHER_API_FIELDS)
        if any(value is None for value in sample):
            continue
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in sample
        ):
            raise RuntimeError("Open-Meteo returned invalid weather values.")
        if closest is None or time_difference < closest[0]:
            closest = time_difference, sample
    if closest is None:
        return None

    (
        temperature, feels_like_temperature, wind_speed, wind_direction,
        humidity, pressure, weather_code, visibility,
    ) = closest[1]
    if not isinstance(weather_code, int) or weather_code not in WEATHER_CODES:
        raise RuntimeError("Open-Meteo returned an unknown weather code.")
    wind_direction_index = int((wind_direction % 360 + 11.25) // 22.5) % 16
    weather_type = WEATHER_CODES[weather_code]
    visibility_km = visibility / 1000
    return Weather(
        weather_type, round(temperature), round(feels_like_temperature),
        round(wind_speed), WIND_DIRECTIONS[wind_direction_index],
        round(humidity), round(pressure), f"{visibility_km:g} km",
        temperature_value=temperature, wind_speed_value=wind_speed)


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
    location = data.get(dreeve_api.ACTIVITY_LOCATION_KEY)
    if location is not None and not isinstance(location, dict):
        raise RuntimeError("Dreeve returned an invalid activity location.")
    location = location or {}
    location_city = location.get(dreeve_api.LOCATION_CITY_KEY)
    location_state = location.get(dreeve_api.LOCATION_STATE_KEY)
    location_country = location.get(dreeve_api.LOCATION_COUNTRY_CODE_KEY)
    if any(
        value is not None and not isinstance(value, str)
        for value in (location_city, location_state, location_country)
    ):
        raise RuntimeError("Dreeve returned an invalid activity location.")
    if location_country is not None:
        location_country = location_country.upper()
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
    return Activity(
        activity_id, title, description, activity_type, distance, moving_time,
        elapsed_time, pace, start_date_time, start_lat_long,elevation, elevation_per_km,
        cadence, lat_long_stream, heart_rate_stream, time_stream, None,
        gear_id, gear.get(dreeve_api.GEAR_NAME_KEY) if gear else None,
        location_city, location_state, location_country,
        weather_loaded=False)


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
