"""SafePulse (PulseShield) UI backend - FastAPI.
Har endpoint UI ki ek screen ko data deta hai. Data abhi memory mein hai;
Firestore sync ke liye neeche save_alert() mein hook diya hua hai."""
import os
import time
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="SafePulse Backend")
app.add_middleware(CORSMiddleware, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])

COUNTDOWN_SECONDS = 15
NEARBY_RADIUS_KM = 5  # is se kareeb rishtedar "nearby" mane jayenge

# Medical aur police ke liye numbers/webhooks (env se). Set na hon to simulate hota hai.
POLICE_PHONE = os.getenv("POLICE_PHONE")
MEDICAL_PHONE = os.getenv("MEDICAL_PHONE")
POLICE_WEBHOOK = os.getenv("POLICE_WEBHOOK_URL")
MEDICAL_WEBHOOK = os.getenv("MEDICAL_WEBHOOK_URL")
# Live tracking link ka base. Doosre log tab dekh sakein jab ye public URL ho (ngrok/deploy).
TRACK_BASE_URL = os.getenv("TRACK_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

# Kis emergency par kaun notify hoga
ROUTING = {
    "accident": ["relatives", "medics", "police"],
    "earthquake": ["relatives", "medics"],
    "sos": ["relatives", "medics", "police"],
    "snatch": ["relatives", "police"],
    "power_off": ["relatives", "police"],
}

# ---------------- In-memory data (UI ke sample data ke mutabiq) ----------------
STATE = {
    "user": {"name": "Ali Khan"},
    "location": {"lat": 33.7215, "lng": 73.0433,
                 "label": "Sector F-7/2, Islamabad", "accuracy_m": 4},
    "battery_pct": 84,
    "offline_sms_ready": True,
    "sensors": {"accident": True, "earthquake": True,
                "voice_shake": True, "anti_snatch": True},
    "medical_id": {"blood_type": "O+", "allergies": "Penicillin",
                   "notes": "Mild asthma; carries rescue inhaler. "
                            "Notify spouse first if unresponsive."},
    "contacts": [
        {"id": 1, "name": "Amina Tariq", "phone": "+923005148290",
         "channel": "SMS + WhatsApp", "priority": 1, "relation": "Spouse", "lat": 33.7230, "lng": 73.0450},
        {"id": 2, "name": "Bilal Ahmed", "phone": "+923218492014",
         "channel": "SMS Fallback", "priority": 2, "relation": "Brother", "lat": 33.6844, "lng": 73.0479},
        {"id": 3, "name": "Dr. Nadia Khan", "phone": "+923339104421",
         "channel": "WhatsApp", "priority": 3, "relation": "Doctor"},
    ],
    "shield": {"snatch_jerk": True, "bluetooth_alert": True,
               "fake_poweroff": True, "last_gasp": True},
    "settings": {"sensitivity": "Balanced", "theme": "System",
                 "quake_radius_km": 150},
    "responders": {
        "police": {"name": "Police Station (15)", "detail": "Kohsar PS",
                   "distance_km": 0.8},
        "ambulance": {"name": "Rescue 1122 Ambulance", "eta_min": 4},
    },
}
ALERTS: dict[str, dict] = {}

EMERGENCY_TITLES = {
    "accident": "Impact Detected - Accident",
    "earthquake": "Earthquake Detected",
    "snatch": "Phone Snatch Detected",
    "sos": "Manual SOS",
    "power_off": "Power-Off Attempt",
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------------- Alert engine ----------------
def save_alert(alert):
    """Yahan Firestore sync laga sakte hain:
    firestore.client().collection('alerts').document(alert['alertId']).set(alert)"""
    ALERTS[alert["alertId"]] = alert


def add_event(alert, text):
    alert["timeline"].append({"time": datetime.now().strftime("%H:%M:%S"),
                              "text": text})


def km(lat1, lng1, lat2, lng2):
    """Do GPS points ke darmiyan doori (haversine)."""
    r = 6371
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def maps_link(alert):
    loc = alert["location"]
    return f"https://maps.google.com/?q={loc['lat']},{loc['lng']}"


def tracking_link(alert):
    return f"{TRACK_BASE_URL}/track/{alert['alertId']}"


def sms(to, body):
    sid, token, frm = (os.getenv("TWILIO_SID"), os.getenv("TWILIO_TOKEN"),
                       os.getenv("TWILIO_FROM"))
    if not (sid and token and frm):
        return "simulated"
    try:
        from twilio.rest import Client
        Client(sid, token).messages.create(to=to, from_=frm, body=body)
        return "sent"
    except Exception as e:
        print("SMS failed:", to, e)
        return "failed"


def post_webhook(url, payload):
    try:
        httpx.post(url, json=payload, timeout=6).raise_for_status()
        return "sent"
    except Exception as e:
        print("Webhook failed:", url, e)
        return "failed"


def notify_relatives(alert):
    """API 1: rishtedaron ko location. Jo kareeb hain unhein pehle aur alag message."""
    loc = alert["location"]
    rows = []
    for c in STATE["contacts"]:
        d = None
        if c.get("lat") is not None and c.get("lng") is not None:
            d = km(loc["lat"], loc["lng"], c["lat"], c["lng"])
        rows.append((c, d))
    rows.sort(key=lambda r: (r[1] is None, r[1] or 0, r[0]["priority"]))
    out = []
    for c, d in rows:
        nearby = d is not None and d <= NEARBY_RADIUS_KM
        body = (f"EMERGENCY: {alert['userName']} needs help "
                f"({alert['emergencyType']}). Battery: {alert['batteryPct']}%. "
                f"Location: {maps_link(alert)} Live: {tracking_link(alert)}")
        if nearby:
            body += f" -- Aap sirf {d:.1f} km door hain, jaldi pohanchein."
        out.append({"name": c["name"], "relation": c.get("relation"),
                    "distance_km": round(d, 1) if d is not None else None,
                    "nearby": nearby, "status": sms(c["phone"], body)})
    return {"count": len(out), "nearby": sum(r["nearby"] for r in out), "contacts": out}


def notify_medics(alert):
    """API 2: medical/ambulance ko location + medical details."""
    m = STATE["medical_id"]
    payload = {"alertId": alert["alertId"], "type": alert["emergencyType"],
               "patient": alert["userName"], "bloodType": m["blood_type"],
               "allergies": m["allergies"], "notes": m["notes"],
               "location": alert["location"], "mapsLink": maps_link(alert),
               "trackLink": tracking_link(alert)}
    body = (f"MEDICAL EMERGENCY: {alert['userName']} ({alert['emergencyType']}). "
            f"Blood: {m['blood_type']}. Allergies: {m['allergies']}. "
            f"Notes: {m['notes']} Location: {maps_link(alert)} Live: {tracking_link(alert)}")
    res = {"sms": sms(MEDICAL_PHONE, body) if MEDICAL_PHONE else "simulated",
           "webhook": post_webhook(MEDICAL_WEBHOOK, payload) if MEDICAL_WEBHOOK else "simulated"}
    return res


def notify_police(alert):
    """API 3: police ko location (medical details nahi)."""
    payload = {"alertId": alert["alertId"], "type": alert["emergencyType"],
               "trigger": alert["triggerSource"], "victim": alert["userName"],
               "location": alert["location"], "mapsLink": maps_link(alert),
               "trackLink": tracking_link(alert), "time": alert["createdAt"]}
    body = (f"POLICE ALERT: {alert['emergencyType']} - {alert['userName']}. "
            f"Location: {maps_link(alert)} Live: {tracking_link(alert)}")
    return {"sms": sms(POLICE_PHONE, body) if POLICE_PHONE else "simulated",
            "webhook": post_webhook(POLICE_WEBHOOK, payload) if POLICE_WEBHOOK else "simulated"}


def dispatch_all(alert):
    routes = ROUTING.get(alert["emergencyType"], ["relatives", "medics", "police"])
    alert["responderType"] = [r for r in ("police", "ambulance")
                              if (r == "police" and "police" in routes)
                              or (r == "ambulance" and "medics" in routes)]
    d = {}
    if "relatives" in routes:
        d["relatives"] = notify_relatives(alert)
        add_event(alert, f"Relatives notified ({d['relatives']['count']}, "
                         f"{d['relatives']['nearby']} nearby)")
    if "medics" in routes:
        d["medics"] = notify_medics(alert)
        add_event(alert, "Medical team alerted with Medical ID")
    if "police" in routes:
        d["police"] = notify_police(alert)
        add_event(alert, "Police alerted with live location")
    alert["dispatch"] = d


def refresh(alert):
    """Countdown khatam hote hi alert dispatch ho jata hai."""
    if alert["status"] == "countdown":
        elapsed = time.time() - alert["_start"]
        if elapsed >= COUNTDOWN_SECONDS:
            alert["status"] = "active"
            add_event(alert, "Alert Sent")
            dispatch_all(alert)
            add_event(alert, f"Responder En Route - ETA "
                             f"{STATE['responders']['ambulance']['eta_min']} min")
    return alert


def public(alert):
    refresh(alert)
    remaining = 0
    if alert["status"] == "countdown":
        remaining = max(0, round(COUNTDOWN_SECONDS - (time.time() - alert["_start"])))
    out = {k: v for k, v in alert.items() if not k.startswith("_")}
    out["remainingSeconds"] = remaining
    out["title"] = EMERGENCY_TITLES.get(alert["emergencyType"], "Emergency")
    out["dispatchPreview"] = {
        "police": {**STATE["responders"]["police"],
                   "status": "Dispatched" if alert["status"] == "active" else "Pending"},
        "ambulance": {**STATE["responders"]["ambulance"],
                      "status": "Sending SMS" if alert["status"] == "active" else "Pending"},
        "contacts": {"names": [c["name"].split()[0] for c in STATE["contacts"]],
                     "count": len(STATE["contacts"]),
                     "status": "Sent" if alert["status"] == "active" else "Pending"},
    }
    return out


def create_alert(emergency_type, trigger_source, immediate=False):
    aid = "alt_" + uuid.uuid4().hex[:6]
    alert = {
        "alertId": aid,
        "userName": STATE["user"]["name"],
        "bloodType": STATE["medical_id"]["blood_type"],
        "emergencyType": emergency_type,
        "triggerSource": trigger_source,
        "status": "countdown",
        "location": {"lat": STATE["location"]["lat"], "lng": STATE["location"]["lng"]},
        "batteryPct": STATE["battery_pct"],
        "contactsNotified": [c["phone"] for c in STATE["contacts"]],
        "responderType": ["police", "ambulance"],
        "createdAt": now_iso(),
        "timeline": [],
        "trail": [{"lat": STATE["location"]["lat"], "lng": STATE["location"]["lng"],
                   "t": now_iso()}],
        "_start": time.time() - (COUNTDOWN_SECONDS if immediate else 0),
    }
    add_event(alert, "Alert triggered")
    save_alert(alert)
    return alert


# ---------------- Schemas ----------------
class TriggerIn(BaseModel):
    emergencyType: str = "sos"
    triggerSource: str = "manual_sos"


class ContactIn(BaseModel):
    name: str
    phone: str
    channel: str = "SMS"
    priority: int = 99
    relation: str = "Family"
    lat: Optional[float] = None
    lng: Optional[float] = None


class MedicalIn(BaseModel):
    blood_type: Optional[str] = None
    allergies: Optional[str] = None
    notes: Optional[str] = None


class LocationIn(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None
    label: Optional[str] = None
    accuracy_m: Optional[int] = None
    battery_pct: Optional[int] = None


# ---------------- 1. Home Protection Dashboard ----------------
@app.get("/api/dashboard")
def dashboard():
    s = STATE["sensors"]
    return {
        "location": STATE["location"],
        "batteryPct": STATE["battery_pct"],
        "offlineSmsReady": STATE["offline_sms_ready"],
        "sensors": s,
        "sensorsArmed": f"{sum(s.values())} / {len(s)} Armed",
    }


@app.put("/api/location")
def update_location(loc: LocationIn):
    """Browser/phone ka live GPS yahan aata hai. Chalte alerts ke trail mein bhi judta hai."""
    STATE["location"].update({k: v for k, v in
                              loc.model_dump(exclude={"battery_pct"}).items()
                              if v is not None})
    STATE["location"]["updatedAt"] = now_iso()
    if loc.battery_pct is not None:
        STATE["battery_pct"] = loc.battery_pct
    if loc.lat is not None and loc.lng is not None:
        for a in ALERTS.values():
            if a["status"] in ("countdown", "active"):
                a["trail"].append({"lat": loc.lat, "lng": loc.lng, "t": now_iso()})
                del a["trail"][:-300]
    return STATE["location"]


@app.put("/api/sensors/{name}")
def toggle_sensor(name: str, enabled: bool):
    if name not in STATE["sensors"]:
        raise HTTPException(404, "Unknown sensor")
    STATE["sensors"][name] = enabled
    return STATE["sensors"]


# ---------------- 2. SOS + 15s countdown ----------------
@app.post("/api/sos/trigger")
def trigger(body: TriggerIn):
    return public(create_alert(body.emergencyType, body.triggerSource))


@app.get("/api/alerts/{alert_id}")
def get_alert(alert_id: str):
    if alert_id not in ALERTS:
        raise HTTPException(404, "Alert not found")
    return public(ALERTS[alert_id])


@app.post("/api/alerts/{alert_id}/cancel")
def cancel(alert_id: str):
    a = ALERTS.get(alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    refresh(a)
    if a["status"] != "countdown":
        raise HTTPException(409, "Countdown khatam ho chuka, alert ja chuka hai")
    a["status"] = "cancelled"
    add_event(a, "Cancelled by user (I am safe)")
    return public(a)


# ---------------- 3. Live Tracking + Responder Map ----------------
@app.get("/api/alerts/{alert_id}/tracking")
def tracking(alert_id: str):
    a = ALERTS.get(alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    p = public(a)
    return {
        "status": p["status"],
        "location": STATE["location"],
        "timeline": p["timeline"],
        "responders": STATE["responders"],
        "bloodType": a["bloodType"],
        "batteryPct": STATE["battery_pct"],
        "accuracy_m": STATE["location"]["accuracy_m"],
    }


@app.post("/api/alerts/{alert_id}/safe")
def mark_safe(alert_id: str):
    a = ALERTS.get(alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    a["status"] = "resolved"
    add_event(a, "User marked safe")
    return public(a)


@app.get("/api/responder/alerts")
def responder_alerts(type: Optional[str] = None):
    """Responder dashboard: ?type=police ya ?type=ambulance se filter."""
    return [public(a) for a in ALERTS.values()
            if refresh(a)["status"] == "active"
            and (type is None or type in a.get("responderType", []))]


# ---------------- 4. Contacts + Medical ID ----------------
@app.get("/api/contacts")
def get_contacts():
    return sorted(STATE["contacts"], key=lambda c: c["priority"])


@app.post("/api/contacts", status_code=201)
def add_contact(c: ContactIn):
    item = {"id": max([x["id"] for x in STATE["contacts"]] + [0]) + 1, **c.model_dump()}
    STATE["contacts"].append(item)
    return item


@app.put("/api/contacts/{cid}/location")
def contact_location(cid: int, loc: LocationIn):
    """Rishtedar ka phone apni location yahan bheje, to 'nearby' ka hisab lagta hai."""
    for c in STATE["contacts"]:
        if c["id"] == cid:
            if loc.lat is None or loc.lng is None:
                raise HTTPException(400, "lat aur lng dono chahiye")
            c["lat"], c["lng"] = loc.lat, loc.lng
            return c
    raise HTTPException(404, "Contact not found")


@app.delete("/api/contacts/{cid}")
def delete_contact(cid: int):
    STATE["contacts"] = [c for c in STATE["contacts"] if c["id"] != cid]
    return {"deleted": cid}


@app.get("/api/medical-id")
def get_medical():
    return STATE["medical_id"]


@app.put("/api/medical-id")
def update_medical(m: MedicalIn):
    STATE["medical_id"].update({k: v for k, v in m.model_dump().items() if v is not None})
    return STATE["medical_id"]


# ---------------- 5. Anti-Snatch Shield ----------------
@app.get("/api/shield")
def get_shield():
    return STATE["shield"]


@app.put("/api/shield/{feature}")
def set_shield(feature: str, enabled: bool):
    if feature not in STATE["shield"]:
        raise HTTPException(404, "Unknown feature")
    STATE["shield"][feature] = enabled
    return STATE["shield"]


@app.post("/api/shield/last-gasp")
def last_gasp():
    """Phone shutdown/3% battery par app ye call karti hai."""
    return public(create_alert("power_off", "last_gasp_ping", immediate=True))


# ---------------- 6. Earthquake Center + Settings ----------------
SAMPLE_QUAKES = [
    {"mag": 4.6, "place": "Hindu Kush Region", "distance": "118 km N",
     "depth_km": 140, "ago": "2h ago"},
    {"mag": 3.4, "place": "Swat Valley, KP", "distance": "94 km NW",
     "depth_km": 32, "ago": "9h ago"},
]


@app.get("/api/earthquakes")
async def earthquakes():
    radius = STATE["settings"]["quake_radius_km"]
    loc = STATE["location"]
    url = ("https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson"
           f"&latitude={loc['lat']}&longitude={loc['lng']}"
           f"&maxradiuskm={radius}&orderby=time&limit=10")
    try:
        async with httpx.AsyncClient(timeout=6) as c:
            feats = (await c.get(url)).json()["features"]
        quakes = []
        for f in feats:
            p, g = f["properties"], f["geometry"]["coordinates"]
            hrs = (time.time() * 1000 - p["time"]) / 3.6e6
            quakes.append({"mag": p["mag"], "place": p["place"],
                           "depth_km": round(g[2]), "ago": f"{hrs:.0f}h ago"})
        return {"source": "USGS live", "radius_km": radius, "quakes": quakes}
    except Exception:
        return {"source": "sample (USGS reachable nahi)", "radius_km": radius,
                "quakes": SAMPLE_QUAKES}


@app.get("/api/settings")
def get_settings():
    return STATE["settings"]


@app.put("/api/settings")
def update_settings(sensitivity: Optional[str] = None, theme: Optional[str] = None):
    if sensitivity:
        if sensitivity not in ("Low", "Balanced", "High"):
            raise HTTPException(400, "sensitivity: Low / Balanced / High")
        STATE["settings"]["sensitivity"] = sensitivity
    if theme:
        if theme not in ("Light", "Dark", "System"):
            raise HTTPException(400, "theme: Light / Dark / System")
        STATE["settings"]["theme"] = theme
    return STATE["settings"]


# ---------------- Hackathon Demo Mode ----------------
@app.post("/api/demo/{kind}")
def demo(kind: str):
    kinds = {"accident": ("accident", "demo_accident_impact"),
             "earthquake": ("earthquake", "demo_quake_m6_2"),
             "snatch": ("snatch", "demo_snatch_jerk")}
    if kind not in kinds:
        raise HTTPException(404, "kind: accident / earthquake / snatch")
    return public(create_alert(*kinds[kind]))


# ---------------- Live location sharing ----------------
@app.get("/api/track/{alert_id}")
def track(alert_id: str):
    """Public live link ke liye: sirf location, battery aur status (medical details nahi)."""
    a = ALERTS.get(alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    refresh(a)
    live = a["status"] in ("countdown", "active")
    last = a["trail"][-1]
    loc = dict(STATE["location"]) if live else {"lat": last["lat"], "lng": last["lng"],
                                                "accuracy_m": STATE["location"].get("accuracy_m")}
    return {"alertId": a["alertId"], "userName": a["userName"],
            "emergencyType": a["emergencyType"], "status": a["status"],
            "batteryPct": STATE["battery_pct"], "location": loc,
            "trail": a["trail"], "mapsLink": maps_link(a)}


@app.get("/track/{alert_id}")
def track_page(alert_id: str):
    """Rishtedar/police ye link kholein to live map dekhein."""
    return FileResponse(Path(__file__).parent / "ui" / "track.html")


# ---------------- UI files serve karna (optional) ----------------
UI_DIR = Path(__file__).parent / "ui"
if UI_DIR.exists():
    app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")
