"""Run or preview one selected template against one Dreeve activity."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

import requests

from . import bridge
from .config_store import ConfigInvalid
from .validation import config_from_data

_ACTIVITY_SLUG = re.compile(r"activity-[A-Za-z0-9-]+$")


class DreeveApiError(Exception):
    """A request to the configured Dreeve API failed."""


def activity_id_from_url(activity_url: str) -> str:
    """Extract the full activity slug from a Dreeve activity URL."""
    parsed = urlsplit(activity_url.strip())
    segments = [unquote(segment) for segment in parsed.path.rstrip("/").split("/")]
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or len(segments) < 2
        or segments[-2] != "activities"
        or not _ACTIVITY_SLUG.fullmatch(segments[-1])
    ):
        raise ConfigInvalid(
            "Enter a Dreeve URL ending in /activities/activity-<id>.")
    return segments[-1]


def list_gears(data: dict) -> list[dict]:
    """Fetch Dreeve gear for the template editor."""
    url = data.get("dreeve_url")
    api_key = data.get("dreeve_api_key")
    if not isinstance(url, str) or not url.strip():
        raise ConfigInvalid("Set the Dreeve URL before loading gear.")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ConfigInvalid("Set the Dreeve API key before loading gear.")

    import activity
    import dreeve_api

    session = dreeve_api.create_session(url, api_key)
    try:
        return activity.get_gears(session)
    except (requests.RequestException, RuntimeError) as exc:
        raise DreeveApiError(f"Could not fetch gear: {exc}") from exc


def get_activities_for_selector(data: dict) -> list[dict]:
    """Fetch all activities and format editable selector options."""
    url = data.get("dreeve_url")
    api_key = data.get("dreeve_api_key")
    if not isinstance(url, str) or not url.strip():
        raise ConfigInvalid("Set the Dreeve URL before loading activities.")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ConfigInvalid("Set the Dreeve API key before loading activities.")

    import activity
    import dreeve_api

    session = dreeve_api.create_session(url, api_key)
    try:
        summaries = activity.get_activity_summaries(session)
    except (requests.RequestException, RuntimeError) as exc:
        raise DreeveApiError(f"Could not fetch activities: {exc}") from exc

    base_url = url.rstrip("/")
    return [{
        "url": f"{base_url}/activities/{summary['id']}",
        "label": (
            f"{summary['title']} - {summary['distance_km']:.1f} km - "
            f"{summary['start_date_time']}")
    } for summary in summaries]


def run_template(
    data: dict,
    activity_url: str,
    collection: str,
    index: int,
    action: str,
) -> dict:
    """Generate an update for one template and optionally patch the activity."""
    activity_id = activity_id_from_url(activity_url)
    raw_templates = data.get(collection)
    if not isinstance(raw_templates, list) or not 0 <= index < len(raw_templates):
        raise ConfigInvalid("The selected template no longer exists.")
    config_data = dict(data)
    config_data["templates"] = (
        [raw_templates[index]] if collection == "templates" else [])
    config_data["route_templates"] = (
        [raw_templates[index]] if collection == "route_templates" else [])
    config = config_from_data(config_data)
    template = getattr(config, collection)[0]

    import activity
    import dreeve_api
    import generate

    session = dreeve_api.create_session(config.dreeve_url, config.dreeve_api_key)
    try:
        activity_data = activity.get_activity(activity_id, session)
    except (requests.RequestException, RuntimeError) as exc:
        raise DreeveApiError(f"Could not fetch activity: {exc}") from exc
    counter_values = (
        bridge.configure.counters.get_counters() if action == "test" else None)
    try:
        title, description = generate.generate_for_template(
            activity_data, template, config, counter_values)
    except RuntimeError as exc:
        raise ConfigInvalid(
            str(exc) or "The selected template cannot generate an update for this activity."
        ) from exc

    if action == "run":
        try:
            activity.update_activity(
                activity_id, title, description, session,
                gear_id=(
                    template.gear_id
                    if not getattr(activity_data, "gear_id", None) else None))
        except (requests.RequestException, RuntimeError) as exc:
            raise DreeveApiError(f"Could not update activity: {exc}") from exc

    return {
        "activity_id": activity_id,
        "template_type": collection,
        "template_index": index,
        "action": action,
        "applied": action == "run",
        "current": {
            "title": activity_data.title,
            "description": activity_data.description,
        },
        "proposed": {"title": title, "description": description},
    }


def run_all_activities(data: dict, action: str) -> dict:
    """Run or preview configured templates for all newly detected activities."""
    if action not in ("test", "run"):
        raise ConfigInvalid("'action' must be test or run.")
    config = config_from_data(data)

    import activity
    import dreeve_api
    import generate

    session = dreeve_api.create_session(config.dreeve_url, config.dreeve_api_key)
    try:
        activities = activity.get_activities(session, mark_seen=action == "run")
    except (requests.RequestException, RuntimeError) as exc:
        raise DreeveApiError(f"Could not fetch activities: {exc}") from exc

    counter_values = (
        bridge.configure.counters.get_counters() if action == "test" else None)
    results = []
    eligible_count = 0
    processed_count = 0
    for activity_data in activities:
        result = {
            "activity_id": activity_data.id,
            "status": "skipped",
            "current": {
                "title": activity_data.title,
                "description": activity_data.description,
            },
        }
        if not activity.can_process_activity(activity_data):
            result["reason"] = "Activity does not meet the main.py processing criteria."
            results.append(result)
            continue

        eligible_count += 1
        try:
            title, description, template = (
                generate.generate_title_description_and_template(
                    activity_data, config, counter_values))
        except RuntimeError as exc:
            result["reason"] = str(exc) or "No suitable template could generate an update."
            results.append(result)
            continue

        result["proposed"] = {"title": title, "description": description}
        if action == "run":
            try:
                activity.update_activity(
                    activity_data.id, title, description, session,
                    gear_id=(
                        template.gear_id
                        if not getattr(activity_data, "gear_id", None) else None))
            except (requests.RequestException, RuntimeError) as exc:
                result["status"] = "error"
                result["reason"] = f"Could not update activity: {exc}"
                results.append(result)
                continue
            result["status"] = "applied"
        else:
            result["status"] = "preview"
        processed_count += 1
        results.append(result)

    return {
        "action": action,
        "scanned_count": len(activities),
        "eligible_count": eligible_count,
        "processed_count": processed_count,
        "results": results,
    }
