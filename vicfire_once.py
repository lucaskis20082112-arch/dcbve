"""One-shot VicEmergency check for GitHub Actions. No extra packages. Unofficial backup only."""
import gzip, json, math, os, re, time, urllib.error, urllib.request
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


def message(p):
    text = p.get("webHeadline") or p.get("sourceTitle") or p.get("name") or ""
    lines = [f"**{p.get('category1', 'Incident')}: {p.get('location') or 'unknown location'}**", str(text)[:1000]]
    lines += [f"{label}: {p[k]}" for label, k in (("Type", "category2"), ("Status", "status"), ("Updated", "updated")) if p.get(k)]
    lines.append("Source: VicEmergency (unofficial) <https://emergency.vic.gov.au/respond/>")
    return "\n".join(x for x in lines if x)[:2000]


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
    for p in sorted(items, key=rank):
        if key(p) in seen:
            continue
        request(url, json.dumps({"content": message(p), "allowed_mentions": {"parse": []}}).encode(), headers)
        seen.append(key(p))
        SEEN_FILE.write_text(json.dumps(seen[-2000:]))


if __name__ == "__main__":
    main()
