"""QWeather current alerts for the selected forecast point, not a route advisory."""
import gzip
import io
import json
import zlib
import math
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener

from config import QWEATHER_API_HOST, QWEATHER_API_KEY

HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+qweatherapi\.com", re.I | re.ASCII)
MAX_BYTES = 1024 * 1024
TIMEOUT = 3


class NoRedirect(HTTPRedirectHandler):
    """Do not forward the private credential to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _parse_time(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.utcoffset() is not None:
                return stamp
        except ValueError:
            pass
    return None


def _string(value):
    return value if isinstance(value, str) else ""


def _object(value):
    return value if isinstance(value, dict) else {}


def _strings(value):
    return [item for item in value if isinstance(item, str) and item] if isinstance(value, list) else []


def parse_alerts(payload, now):
    if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict):
        raise ValueError("invalid alert response")
    metadata = payload["metadata"]
    alerts = payload.get("alerts", [] if metadata.get("zeroResult") is True else None)
    if not isinstance(alerts, list) or any(
        not isinstance(item, dict) or not _string(item.get("id"))
        or _object(item.get("messageType")).get("code") not in ("alert", "update", "cancel")
        for item in alerts
    ) or (metadata.get("zeroResult") is True and alerts):
        raise ValueError("invalid alert list")
    superseded = set()
    for item in alerts:
        action = _object(item.get("messageType"))
        if action.get("code") in ("update", "cancel"):
            superseded.update(_strings(action.get("supersedes")))
    current = {}
    for item in alerts:
        alert_id = item["id"]
        action = _object(item.get("messageType")).get("code")
        expires = _parse_time(item.get("expireTime"))
        if action == "cancel" or alert_id in superseded or (expires is not None and expires <= now):
            continue
        event = _string(_object(item.get("eventType")).get("name"))
        current.setdefault(alert_id, dict(
            id=alert_id, headline=_string(item.get("headline")) or event or "天气预警",
            event=event, sender=_string(item.get("senderName")), severity=_string(item.get("severity")),
            color=_string(_object(item.get("color")).get("code")), message_type=action,
            issued_at=_string(item.get("issuedTime")), effective_at=_string(item.get("effectiveTime")),
            expires_at=_string(item.get("expireTime")) if expires is not None else "",
            description=_string(item.get("description")), instruction=_string(item.get("instruction")),
        ))
    return list(current.values()), _strings(metadata.get("attributions"))


def current_alerts(city):
    host, key = QWEATHER_API_HOST.strip(), QWEATHER_API_KEY.strip()
    result = dict(status="unconfigured", checked_at=None, alerts=[], attributions=[])
    if not host and not key:
        return result
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    if not host or not key or not HOST.fullmatch(host):
        return {**result, "status": "configuration_error"}
    try:
        lat, lon = city["latitude"], city["longitude"]
        if not all(type(n) in (int, float) and math.isfinite(n) and abs(n) <= limit
                   for n, limit in ((lat, 90), (lon, 180))):
            raise ValueError("invalid location")
        url = f"https://{host}/weatheralert/v1/current/{lat:.2f}/{lon:.2f}?localTime=true&lang=zh"
        request = Request(url, headers={"X-QW-Api-Key": key, "Accept": "application/json", "Accept-Encoding": "gzip"})
        with build_opener(NoRedirect()).open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("alert response too large")
        if body.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                body = compressed.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("decompressed alert response too large")
        now = datetime.now(timezone.utc)
        alerts, attributions = parse_alerts(json.loads(body), now)
        return dict(status="active" if alerts else "empty", checked_at=now.isoformat(),
                    alerts=alerts, attributions=attributions)
    except (HTTPException, OSError, ValueError, TypeError, KeyError, EOFError, zlib.error):
        # Failure is not evidence that there is no alert. Do not surface credentials/provider errors.
        return {**result, "status": "unavailable"}
