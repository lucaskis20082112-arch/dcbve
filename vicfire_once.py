"""One-shot VicEmergency check for GitHub Actions. No extra packages. Unofficial backup only."""
import gzip, json, math, os, re, time, urllib.error, urllib.request
from datetime import datetime
from pathlib import Path

FEED = "https://emergency.vic.gov.au/public/osom-geojson.json"
CENTRE = (-37.73, 143.80)   # lat, lon: between Ballarat and Rokewood
RADIUS_KM = 30
SEEN_FILE = Path(__file__).with_name("seen.json")


def km(lat, lon):
    dy = (lat - CENTRE[0]) * 111.2
    dx = (lon - CENTRE[1]) * 111.2 * math.cos(math.radians(CENTRE[0]))
    return math.hypot(dx, dy)


def rings(g):
    """Yield every list of [lon, lat] points in any GeoJSON geometry."""
    if not g:
        return
    if g["type"] == "GeometryCollection":
        for part in g["geometries"]:
            yield from rings(part)
        return

    def walk(c):
        if not c:
            return
        if isinstance(c[0], (int, float)):
            yield [c]
        elif isinstance(c[0][0], (int, float)):
            yield c
        else:
            for x in c:
                yield from walk(x)
    yield from walk(g["coordinates"])


def inside(ring):
    y, x = CENTRE
    hit = False
    for a, b in zip(ring, ring[1:] + ring[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            hit = not hit
    return hit


def nearby(feature):
    return any(
        any(km(p[1], p[0]) <= RADIUS_KM for p in r) or (len(r) > 2 and inside(r))
        for r in rings(feature.get("geometry"))
    )


def key(p):
    return "|".join(str(p.get(k)) for k in ("feedType", "id", "sourceId", "category1", "status", "location"))


def rank(p):
    order = {"Emergency Warning": 0, "Evacuate Immediately": 0, "Watch and Act": 1, "Advice": 2}
    return order.get(p.get("category1"), 3)


def request(url, body=None, headers=None):
    req = urllib.request.Request(url, data=body, headers={"User-Agent": "DiscordBot (vicfire, 1.0)", **(headers or {})})
    for _ in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if raw[:2] == b"\x1f\x8b":   # gzip
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except urllib.error.HTTPError as ex:
            if ex.code != 429:
                raise
            time.sleep(float(ex.headers.get("Retry-After", 5)))
    raise RuntimeError("Still rate limited")


MAX_AGE_HOURS = 2   # incidents not updated for this long are skipped; warnings always show


def when(p):
    try:
        return datetime.fromisoformat(str(p.get("updated")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def current(p):
    if p.get("feedType") == "warning" or p.get("category2") == "Total Fire Ban" or when(p) is None:
        return True
    return time.time() - when(p) < MAX_AGE_HOURS * 3600


def icon(p):
    text = f"{p.get('category1')} {p.get('category2')}".lower()
    for word, symbol in (("fire", "🔥"), ("flood", "🌊"), ("tree", "🌳"), ("storm", "⛈️"), ("weather", "⛈️"),
                         ("accident", "🚗"), ("rescue", "🚑"), ("medical", "🚑"), ("hazard", "☣️")):
        if word in text:
            return symbol
    return "⚠️"


def message(p):
    kind = p.get("category2") or p.get("category1") or "Incident"
    place = p.get("location") or "unknown location"
    stamp = f"<t:{int(when(p))}:t> (<t:{int(when(p))}:R>)" if when(p) else None   # Discord shows local time
    if kind == "Total Fire Ban":
        return f"🚫 **Total Fire Ban**\n{place}"[:2000]
    warning = p.get("feedType") == "warning"
    title = f"🚨 **{p.get('category1', 'Warning')}: {place}**" if warning else f"{icon(p)} **{place}**"
    detail = " · ".join(str(x) for x in (kind, None if warning else p.get("status"), stamp) if x)
    headline = str(p.get("webHeadline") or (p.get("sourceTitle") if warning else "") or "")[:500]
    if headline == p.get("category1"):
        headline = ""   # already in the title
    return "\n".join(x for x in (title, headline, detail) if x)[:2000]


def main():
    target = os.environ.get("CHANNEL_ID", "").strip()
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    hook = next((v for v in (target, token) if "/api/webhooks/" in v), None)
    headers = {"Content-Type": "application/json"}
    if hook:   # webhook URL: no bot token needed
        url = hook.split("?")[0] + "?wait=true"
    else:
        ids = re.findall(r"\d{17,20}", target)   # last number works for channel links too
        if not ids or not token:
            raise SystemExit("Check the CHANNEL_ID and DISCORD_TOKEN secrets: one is empty or not valid.")
        url = f"https://discord.com/api/v10/channels/{ids[-1]}/messages"
        headers["Authorization"] = f"Bot {token}"
    seen = json.loads(SEEN_FILE.read_text()) if SEEN_FILE.exists() else []
    items = [f["properties"] for f in request(FEED)["features"]
             if f["properties"].get("feedType") != "burn-area" and nearby(f)]
    for p in sorted(filter(current, items), key=lambda p: (-rank(p), when(p) or 0)):
        if key(p) in seen:
            continue
        request(url, json.dumps({"content": message(p), "allowed_mentions": {"parse": []}}).encode(), headers)
        seen.append(key(p))
        SEEN_FILE.write_text(json.dumps(seen[-2000:]))


if __name__ == "__main__":
    main()
