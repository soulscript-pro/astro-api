"""Persona endpoint for a fixed set of supported natal points."""
from datetime import datetime, timedelta, timezone
from itertools import combinations
from math import isfinite
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import swisseph as swe
from flask import Blueprint, jsonify, request

PSYCHE = swe.AST_OFFSET + 16
# Public object number -> (Swiss Ephemeris identifier, chart key, display name).
PERSONA_POINTS = {
    16: (PSYCHE, "Psyche", "Psyché"),
    3: (swe.JUNO, "Juno", "Junon"),
    433: (swe.AST_OFFSET + 433, "Eros", "Éros"),
    408: (swe.AST_OFFSET + 408, "Fama", "Fama"),
    2060: (swe.CHIRON, "Chiron", "Chiron"),
}
ASPECTS = {"conjunction": 0, "sextile": 60, "square": 90, "trine": 120, "opposition": 180}
PROVISIONAL_ORBS = {"conjunction": 6, "sextile": 4, "square": 6, "trine": 6, "opposition": 6}
# Grille SOULSCRIPT_ANALYSE_ENGINE_V2 : orbe propre à chaque point ; un aspect
# accepte la moyenne des orbes de ses deux points. Tout point non listé
# (planètes lentes, Nœuds, Lilith, Vertex, Part de Fortune, Chiron, astéroïdes) : 3°.
POINT_ORBS = {"Sun": 8, "Moon": 8, "Mercury": 6, "Venus": 6, "Mars": 6,
              "Jupiter": 6, "Saturn": 6, "Ascendant": 6, "MC": 6}
DEFAULT_POINT_ORB = 3
SEXTILE_MAX_ORB = 4  # plafond : un sextile reste serré, même avec un luminaire
FLAGS = swe.FLG_SWIEPH | swe.FLG_SPEED
UNIX_JD = 2440587.5
UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class EphemerisError(RuntimeError):
    pass


def checked_swiss_calc(jd, body):
    pos, flags = swe.calc_ut(jd, body, FLAGS)
    if not flags & swe.FLG_SWIEPH:
        raise EphemerisError("Swiss Ephemeris fell back to another calculation")
    return pos, flags


def swiss_position(jd, body):
    return checked_swiss_calc(jd, body)[0]


def solar_crossing_after(birth_jd, target, sun_longitude):
    """First exact crossing strictly after birth; unwrap each short interval."""
    left, start_lon = birth_jd, sun_longitude(birth_jd)
    distance = (target - start_lon) % 360.0
    if distance == 0:
        distance = 360.0
    accumulated = 0.0
    for end_day in range(5, 371, 5):
        right = birth_jd + end_day
        end_lon = sun_longitude(right)
        span = (end_lon - start_lon) % 360.0
        if not 0 < span < 10:
            raise EphemerisError("Unexpected solar motion")
        if accumulated + span >= distance:
            remainder, segment_lon = distance - accumulated, start_lon
            for _ in range(38):
                middle = (left + right) / 2
                if middle == left or middle == right:
                    break
                travelled = (sun_longitude(middle) - segment_lon) % 360.0
                if travelled < remainder:
                    left = middle
                else:
                    right = middle
            # At float resolution, still guarantee strictly after birth.
            return right
        accumulated += span
        left, start_lon = right, end_lon
    raise EphemerisError("No crossing within 370 days")


def read_orbs(data):
    if "orbs" not in data:
        return None, "soulscript_engine_v2"
    orbs = data["orbs"]
    if not isinstance(orbs, dict):
        raise ValueError("orbs must be an object")
    for name, orb in orbs.items():
        if name not in ASPECTS or type(orb) not in (int, float) or not 0 <= orb <= 12:
            raise ValueError("orbs must name major aspects with a value between 0 and 12°")
    return orbs, "custom"


def internal_aspects(chart, orbs):
    points = {**chart["planets"], "Ascendant": chart["ascendant"], "MC": chart["mc"],
              "Vertex": chart["vertex"], "Fortune": chart["fortune"]}
    # Un point en erreur (sans longitude) est écarté au lieu de bloquer le calcul.
    points = {name: p for name, p in points.items()
              if isinstance(p, dict) and type(p.get("longitude")) in (int, float)
              and isfinite(p["longitude"])}
    hits = []
    for (a, pa), (b, pb) in combinations(points.items(), 2):
        # The Ascendant–Fortune separation duplicates the Sun–Moon separation.
        if {a, b} == {"Ascendant", "Fortune"}:
            continue
        separation = abs((pa["longitude"] - pb["longitude"] + 180) % 360 - 180)
        if orbs is None:
            pair_orb = (POINT_ORBS.get(a, DEFAULT_POINT_ORB) + POINT_ORBS.get(b, DEFAULT_POINT_ORB)) / 2
            limits = {aspect: pair_orb for aspect in ASPECTS}
            limits["sextile"] = min(pair_orb, SEXTILE_MAX_ORB)
        else:
            limits = orbs
        for aspect, max_orb in limits.items():
            orb = abs(separation - ASPECTS[aspect])
            if orb <= max_orb:
                hits.append({"points": [a, b], "aspect": aspect, "orb_deg": round(orb, 6)})
    return sorted(hits, key=lambda a: (a["orb_deg"], a["points"], a["aspect"]))


def build_persona_blueprint(ephe_path, chart_at_jd, to_dms, house):
    bp = Blueprint("psyche_persona", __name__)

    @bp.post("/persona")
    def persona():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="A JSON object is required"), 400
        point_id = data.get("point_id", 16)
        if type(point_id) is not int or point_id not in PERSONA_POINTS:
            return jsonify(error="point_id must be one of 16, 3, 433, 408 or 2060",
                           code="unsupported_persona_point"), 400
        body, chart_key, point_name = PERSONA_POINTS[point_id]
        try:
            born = datetime.fromisoformat(data["birth_utc"])
            if born.utcoffset() != timedelta(0) or not 1920 <= born.year <= 2099:
                raise ValueError("birth_utc must be explicit UTC, within 1920–2099")
            lat, lon = data["lat"], data["lon"]
            if any(type(x) not in (int, float) or not isfinite(x) for x in (lat, lon)):
                raise ValueError("Coordinates must be finite numbers")
            if not -90 < lat < 90 or not -180 <= lon <= 180:
                raise ValueError("Coordinates out of range")
            zone_key = data["timezone"]
            if (not isinstance(zone_key, str) or len(zone_key) > 128
                    or not re.fullmatch(r"[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*", zone_key)
                    or any(part in (".", "..") for part in zone_key.split("/"))):
                raise ValueError("timezone must be an IANA time zone name")
            orbs, orb_source = read_orbs(data)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return jsonify(error=f"Invalid Persona input: {exc}"), 400

        try:
            tz = ZoneInfo(zone_key)
        except (ValueError, OSError):
            return jsonify(error="Time zone database unavailable", code="timezone_data_unavailable"), 503
        except ZoneInfoNotFoundError:
            # A sentinel tells an invalid name apart from missing/unreadable server data.
            try:
                ZoneInfo("Europe/Paris")
            except (ZoneInfoNotFoundError, OSError, ValueError):
                return jsonify(error="Time zone database unavailable", code="timezone_data_unavailable"), 503
            return jsonify(error="Unknown IANA time zone", code="unknown_timezone"), 400

        try:
            swe.set_ephe_path(ephe_path)
            birth_jd = UNIX_JD + (born - UNIX_EPOCH).total_seconds() / 86400
            target = swiss_position(birth_jd, body)[0]
            sun_lon = lambda jd: swiss_position(jd, swe.SUN)[0]
            crossing = solar_crossing_after(birth_jd, target, sun_lon)
            chart = chart_at_jd(crossing, lat, lon, calc_position=checked_swiss_calc)
            if any("error" in p for p in (*chart["planets"].values(), chart["vertex"], chart["fortune"])):
                raise EphemerisError("Incomplete Persona chart")
            if body != swe.CHIRON:
                placed = swiss_position(crossing, body)
                _, angles = swe.houses(crossing, lat, lon, b"W")
                chart["planets"][chart_key] = {
                    **to_dms(placed[0]), "house": house(placed[0], angles[0]),
                    "retrograde": placed[3] < 0,
                }
            utc = UNIX_EPOCH + timedelta(days=crossing - UNIX_JD)
            displayed = (utc + timedelta(microseconds=500000)).replace(microsecond=0)
            return jsonify(
                point={"id": point_id, "name": point_name, "natal_longitude_deg": round(target, 10)},
                instant_utc=displayed.isoformat().replace("+00:00", "Z"),
                instant_utc_precise=utc.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                instant_local=displayed.astimezone(tz).isoformat(),
                julian_day_ut=round(crossing, 10), timezone=tz.key, houses="whole_sign",
                conjunction_error_arcsec=round(abs((sun_lon(crossing)-target+180)%360-180)*3600, 6),
                chart=chart, internal_aspects=internal_aspects(chart, orbs),
                orbs_deg=orbs if orbs is not None else {**POINT_ORBS, "default": DEFAULT_POINT_ORB,
                                                         "sextile_max": SEXTILE_MAX_ORB},
                orb_rule="custom_by_aspect" if orbs is not None else "average_of_both_points",
                orb_source=orb_source,
            )
        except (EphemerisError, swe.Error, ValueError):
            return jsonify(error="The Persona cannot be computed reliably with the available data"), 422

    return bp
