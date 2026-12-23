import math, re, sqlite3
from datetime import datetime
import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request
from scipy.optimize import linprog
from sklearn.ensemble import IsolationForest, RandomForestRegressor
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import mean_absolute_error
from sklearn.metrics.pairwise import cosine_similarity

app = Flask(__name__)
DB, PREV_PLAN = "emergency_dispatch.db", {}

LOCS = {
    "mvp": ("MVP Colony", 17.7413, 83.3340), "maddilapalem": ("Maddilapalem", 17.7346, 83.3210),
    "dwaraka": ("Dwaraka Nagar", 17.7282, 83.3068), "gajuwaka": ("Gajuwaka", 17.6905, 83.2165),
    "nad": ("NAD Junction", 17.7447, 83.2319), "rushikonda": ("Rushikonda", 17.7825, 83.3851),
    "jagadamba": ("Jagadamba", 17.7126, 83.3015), "madhurawada": ("Madhurawada", 17.8240, 83.3472),
    "nh-16": ("Maddilapalem (NH-16)", 17.7355, 83.3225), "beach": ("RK Beach", 17.7143, 83.3236),
}

def get_conn():
    return sqlite3.connect(DB, check_same_thread=False)

def load_df(tbl):
    with get_conn() as c:
        return pd.read_sql_query(f"SELECT * FROM {tbl}", c)

def init_db(reset=False):
    with get_conn() as c:
        if reset:
            for t in ("incidents", "ambulances", "reports", "hospitals", "history"):
                c.execute(f"DROP TABLE IF EXISTS {t}")
        c.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (incident_id TEXT PRIMARY KEY, location TEXT, lat REAL, lon REAL, incident_type TEXT, severity INT, casualties INT, assigned_casualties INT, hazard_level INT, wait_mins INT, required_tier TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS ambulances (ambulance_id TEXT PRIMARY KEY, base_location TEXT, lat REAL, lon REAL, tier TEXT, capacity INT, status TEXT, is_pinned INT, assigned_incident TEXT);
            CREATE TABLE IF NOT EXISTS reports (report_id TEXT PRIMARY KEY, timestamp TEXT, caller_phone TEXT, location TEXT, lat REAL, lon REAL, incident_type TEXT, description TEXT, casualties INT, verification_status TEXT);
            CREATE TABLE IF NOT EXISTS hospitals (hospital_id TEXT PRIMARY KEY, name TEXT, location TEXT, lat REAL, lon REAL, available_beds INT, trauma_capable INT);
            CREATE TABLE IF NOT EXISTS history (trip_id INTEGER PRIMARY KEY AUTOINCREMENT, distance_km REAL, hour_of_day INT, zone_congestion INT, is_raining INT, actual_eta_mins REAL);
        """)
        if not c.execute("SELECT COUNT(*) FROM ambulances").fetchone()[0]:
            c.executemany("INSERT INTO ambulances VALUES (?,?,?,?,?,?,?,?,?)", [
                ("AMB-101","MVP Colony",17.7413,83.3340,"ALS",2,"AVAILABLE",0,""), ("AMB-102","Maddilapalem",17.7346,83.3210,"ALS",3,"AVAILABLE",0,""),
                ("AMB-103","Dwaraka Nagar",17.7282,83.3068,"BLS",2,"AVAILABLE",0,""), ("AMB-104","Gajuwaka",17.6905,83.2165,"ALS",2,"AVAILABLE",0,""),
                ("AMB-105","NAD Junction",17.7447,83.2319,"BLS",4,"AVAILABLE",0,""), ("AMB-106","Rushikonda",17.7825,83.3851,"ALS",2,"AVAILABLE",0,""),
                ("AMB-107","Jagadamba",17.7126,83.3015,"BLS",2,"AVAILABLE",0,""), ("AMB-108","Madhurawada",17.8240,83.3472,"ALS",3,"AVAILABLE",0,""),
            ])
        if not c.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0]:
            c.executemany("INSERT INTO hospitals VALUES (?,?,?,?,?,?,?)", [
                ("HOSP-01","KGH Visakhapatnam","Maharanipeta",17.7072,83.3054,18,1), ("HOSP-02","Apollo Health City","Arilova",17.7634,83.3256,12,1),
                ("HOSP-03","CARE Hospitals","Ram Nagar",17.7215,83.3112,9,1), ("HOSP-04","SevenHills Hospital","Rockdale",17.7178,83.3168,14,1),
                ("HOSP-05","Gajuwaka Area Hospital","Gajuwaka",17.6889,83.2120,7,0),
            ])
        if not c.execute("SELECT COUNT(*) FROM history").fetchone()[0]:
            rng = np.random.default_rng(42)
            d, h, cg, rn = rng.uniform(1, 18, 200), rng.integers(0, 24, 200), rng.integers(1, 6, 200), rng.choice([0, 1], 200, p=[0.75, 0.25])
            rush = np.where(((h >= 8) & (h <= 11)) | ((h >= 17) & (h <= 20)), 3.0, 0.0)
            eta = np.maximum(2.0, np.round(d * (1.2 + 0.35 * cg) + 3.5 * rn + rush + rng.normal(0, 1.2, 200), 1))
            c.executemany("INSERT INTO history (distance_km,hour_of_day,zone_congestion,is_raining,actual_eta_mins) VALUES (?,?,?,?,?)",
                          zip(np.round(d, 2), h.tolist(), cg.tolist(), rn.tolist(), eta.tolist()))

def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin(math.radians(lat2 - lat1) / 2)**2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2)**2
    return round(12742.0 * math.asin(math.sqrt(a)), 2)

init_db()
_h = load_df("history")
ETA_MODEL = RandomForestRegressor(n_estimators=50, random_state=42).fit(_h[["distance_km", "hour_of_day", "zone_congestion", "is_raining"]], _h["actual_eta_mins"])
ETA_MAE = round(float(mean_absolute_error(_h["actual_eta_mins"], ETA_MODEL.predict(_h[["distance_km", "hour_of_day", "zone_congestion", "is_raining"]]))), 2)

def extract_entities(text):
    low = text.lower()
    loc, lat, lon = next((v for k, v in LOCS.items() if k in low), ("Maddilapalem", 17.7346, 83.3210))
    if any(w in low for w in ("heart", "cardiac", "chest", "stroke", "unconscious")): etype, tier, sev = "Cardiac Arrest", "ALS", 10
    elif any(w in low for w in ("fire", "burn", "smoke", "blast")): etype, tier, sev = "Fire Emergency", "ALS", 9
    elif any(w in low for w in ("crash", "accident", "pileup", "collision", "bus")): etype, tier, sev = "Road Accident", "ALS", 8
    else: etype, tier, sev = "Medical Emergency", "BLS", 6
    nums = re.findall(r"\b(\d+)\b", low)
    return loc, lat, lon, etype, max(1, min(int(nums[0]), 99)) if nums else 1, tier, sev

def solve_and_benchmark(inc_df, amb_df, weights, cong, rain):
    if inc_df.empty:
        return inc_df, [], {"avg_crit_eta": 0.0, "covered": 0, "violations": 0}
    w = np.array(weights, dtype=float); w /= max(w.sum(), 1e-6)
    df = inc_df[inc_df["status"] != "SKIPPED"].copy()
    if df.empty:
        return df, [], {"avg_crit_eta": 0.0, "covered": 0, "violations": 0}

    raw = w[0]*np.minimum(df.severity, 10) + w[1]*np.minimum(df.casualties*1.5, 10) + w[2]*np.minimum(df.hazard_level, 10) + w[3]*np.minimum(df.wait_mins/3.0, 10)
    df["urgency"] = np.round(np.minimum(np.where(df.severity >= 8, np.maximum(raw, 8.2), raw), 10.0), 2)
    df = df.sort_values("urgency", ascending=False).reset_index(drop=True)

    ni, na, hr = len(df), len(amb_df), datetime.now().hour
    dists = [haversine(i.lat, i.lon, a.lat, a.lon) for i in df.itertuples() for a in amb_df.itertuples()]
    X_batch = pd.DataFrame({"distance_km": dists, "hour_of_day": hr, "zone_congestion": cong, "is_raining": rain})
    eta_mat = np.maximum(1.0, np.round(ETA_MODEL.predict(X_batch), 1)).reshape(ni, na)

    elig, rej = np.ones((ni, na), dtype=bool), [[""] * na for _ in range(ni)]
    for i, inc in enumerate(df.itertuples()):
        for j, amb in enumerate(amb_df.itertuples()):
            if amb.status != "AVAILABLE": elig[i, j], rej[i][j] = False, f"Status is {amb.status}."
            elif int(amb.is_pinned) == 1 and amb.assigned_incident not in ("", inc.incident_id): elig[i, j], rej[i][j] = False, "Pinned/locked by dispatcher."
            elif inc.required_tier == "ALS" and amb.tier != "ALS": elig[i, j], rej[i][j] = False, "BLS unit cannot serve ALS incident."

    nx, nv = ni * na, ni * na + ni
    c = np.full(nv, 100.0)
    for i in range(ni):
        u = max(float(df.at[i, "urgency"]), 0.5)
        for j in range(na):
            c[i*na + j] = (eta_mat[i, j] / u) if elig[i, j] else 1e6

    A_eq, b_eq = np.zeros((ni, nv)), np.maximum(0, df["casualties"] - df["assigned_casualties"]).to_numpy(float)
    for i in range(ni):
        A_eq[i, i*na:(i+1)*na] = 1.0; A_eq[i, nx + i] = 1.0
    A_ub, b_ub = np.zeros((na, nv)), np.where(amb_df["status"] == "AVAILABLE", amb_df["capacity"], 0.0).astype(float)
    for j in range(na):
        A_ub[j, j:nx:na] = 1.0
    bounds = [((0, None) if elig[i, j] else (0, 0)) for i in range(ni) for j in range(na)] + [(0, None)] * ni

    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    sol = res.x if res.success else np.zeros(nv)

    plan = []
    for i, inc in enumerate(df.itertuples()):
        need = int(b_eq[i])
        if need == 0:
            plan.append({
                "incident_id": inc.incident_id, "incident_type": inc.incident_type, "location": inc.location,
                "urgency": float(inc.urgency), "needed": 0, "covered": 0, "unserved": 0,
                "units": "✅ RESCUED (0 left)", "eta_mins": 0.0, "change_status": "RESCUED",
                "domino_alert": "All casualties rescued.", "is_accepted": True,
                "assigned_details": [{"unit": "COMPLETED", "detail": "All casualties safely rescued & cleared."}],
                "rejected_details": [],
            })
            continue

        cov, units, ad, rd, etas = 0, [], [], [], []
        for j, amb in enumerate(amb_df.itertuples()):
            v = int(round(sol[i*na + j]))
            if v > 0:
                cov += v; units.append(f"{amb.ambulance_id} ({v})"); etas.append(eta_mat[i, j])
                ad.append({"unit": amb.ambulance_id, "detail": f"Picked {amb.ambulance_id} ({amb.tier}, cap {amb.capacity}) for {v} patient(s) — ML ETA {eta_mat[i,j]}m."})
            else:
                rd.append({"unit": amb.ambulance_id, "reason": rej[i][j] or f"Higher ETA ({eta_mat[i,j]}m) or needed elsewhere."})
        uns, u_str, avg_e = max(0, need - cov), (", ".join(units) or "NONE"), (round(float(np.mean(etas)), 1) if etas else 0.0)
        if uns > 0: cst, alrt = "UNSERVED", f"🚨 {uns} unserved — fleet stretched!"
        elif inc.incident_id not in PREV_PLAN: cst, alrt = "NEW", "Awaiting manual acceptance."
        elif PREV_PLAN[inc.incident_id]["units"] == u_str:
            rem = round(float(PREV_PLAN[inc.incident_id].get("remaining_eta", avg_e)), 1)
            avg_e = rem
            cst = "UNCHANGED"
            alrt = f"🚑 En route — {rem}m remaining." if rem < PREV_PLAN[inc.incident_id]["eta_mins"] else f"Accepted & locked (ETA {rem}m)."
        elif avg_e > PREV_PLAN[inc.incident_id]["eta_mins"]: cst, alrt = "DEGRADED", f"⚠️ Domino shift: {PREV_PLAN[inc.incident_id]['units']} -> {u_str} (+{round(avg_e-PREV_PLAN[inc.incident_id]['eta_mins'],1)}m)."
        else: cst, alrt = "REASSIGNED", f"🔄 Re-optimized: {PREV_PLAN[inc.incident_id]['units']} -> {u_str}."

        is_accepted = (inc.incident_id in PREV_PLAN and cst == "UNCHANGED")
        plan.append({
            "incident_id": inc.incident_id, "incident_type": inc.incident_type, "location": inc.location,
            "urgency": float(inc.urgency), "needed": need, "covered": cov, "unserved": uns,
            "units": u_str, "eta_mins": avg_e, "change_status": cst, "domino_alert": alrt,
            "is_accepted": is_accepted, "assigned_details": ad, "rejected_details": rd[:4],
        })

    used, b_etas, b_cov, b_viol = set(), [], 0, 0
    for i in range(ni - 1, -1, -1):
        inc, need = df.iloc[i], int(b_eq[i])
        if need == 0: continue
        avail = [j for j in range(na) if j not in used and amb_df.at[j, "status"] == "AVAILABLE"]
        if avail:
            bj = min(avail, key=lambda j: eta_mat[i, j])
            used.add(bj); amb = amb_df.iloc[bj]; b_cov += min(need, int(amb.capacity))
            if inc.urgency >= 8.0: b_etas.append(eta_mat[i, bj])
            b_viol += int(inc.required_tier == "ALS" and amb.tier != "ALS") + int(need > int(amb.capacity))
    return df, plan, {"avg_crit_eta": round(float(np.mean(b_etas)), 1) if b_etas else 0.0, "covered": int(b_cov), "violations": b_viol}

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/state")
def api_state():
    g = request.args.get
    w = (float(g("w_sev", 0.40)), float(g("w_cas", 0.25)), float(g("w_haz", 0.20)), float(g("w_wait", 0.15)))
    inc, amb, rep, hosp = load_df("incidents"), load_df("ambulances"), load_df("reports"), load_df("hospitals")
    ranked, plan, base = solve_and_benchmark(inc, amb, w, int(g("congestion", 3)), int(g("is_rain", 0)))
    c_etas = [r["eta_mins"] for r in plan if r["urgency"] >= 8.0 and r["eta_mins"] > 0]
    return jsonify({
        "kpis": {"mae": ETA_MAE, "crit_eta": round(float(np.mean(c_etas)), 1) if c_etas else 0.0, "base_eta": base["avg_crit_eta"],
                 "covered": sum(r["covered"] for r in plan), "needed": sum(r["needed"] for r in plan), "base_covered": base["covered"], "base_violations": base["violations"]},
        "incidents": ranked.to_dict("records"), "ambulances": amb.to_dict("records"), "hospitals": hosp.to_dict("records"),
        "reports": [
            {
                **r,
                "ai_status": r["verification_status"].split("|")[0],
                "ai_reason": r["verification_status"].split("|")[1] if "|" in r["verification_status"] else "Processed",
            }
            for r in rep.to_dict("records")
        ],
        "plan": plan,
    })

@app.route("/api/call", methods=["POST"])
def api_call():
    txt = (request.json or {}).get("call_text", "").strip()
    phone = (request.json or {}).get("caller_phone", "").strip() or "Anonymous"
    if not txt:
        return jsonify({"error": "Call description cannot be empty."}), 400

    loc, lat, lon, etype, cas, tier, sev = extract_entities(txt)
    rid = f"REP-{datetime.now().strftime('%H%M%S')}"
    ts = datetime.now().strftime("%H:%M")

    inc_df, rep_df = load_df("incidents"), load_df("reports")
    ai_status, ai_reason = "AUTO-ACCEPTED", "Verified by AI; sent to Control Room."

    if not inc_df.empty:
        active_inc = inc_df[inc_df["status"] != "SKIPPED"]
        if not active_inc.empty:
            inc_txt = (active_inc["incident_type"] + " at " + active_inc["location"]).tolist()
            tf = TfidfVectorizer(stop_words="english").fit_transform([f"{etype} {loc} {txt}"] + inc_txt)
            sims = cosine_similarity(tf[0:1], tf[1:]).flatten()
            bi = int(np.argmax(sims))
            cand = active_inc.iloc[bi]
            dist = haversine(lat, lon, cand["lat"], cand["lon"])
            if sims[bi] >= 0.35 or dist <= 1.0:
                ai_status = "AUTO-REJECTED"
                ai_reason = f"Duplicate ({sims[bi]:.2f} similarity, {dist} km from {cand['incident_id']})."

    if ai_status == "AUTO-ACCEPTED":
        if cas > 25:
            ai_status, ai_reason = "AUTO-REJECTED", "Suspicious extreme casualty count (>25)."
        elif len(rep_df) >= 3:
            iso_X = [[int(r.casualties), len(str(r.description).split()), haversine(r.lat, r.lon, 17.7231, 83.3012)] for r in rep_df.itertuples()]
            iso_X.append([cas, len(txt.split()), haversine(lat, lon, 17.7231, 83.3012)])
            if IsolationForest(contamination=0.15, random_state=42).fit_predict(iso_X)[-1] == -1:
                ai_status, ai_reason = "AUTO-REJECTED", "Flagged as anomalous outlier by Isolation Forest."

    with get_conn() as c:
        c.execute(
            "INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?)",
            (rid, ts, phone, loc, lat, lon, etype, txt, cas, f"{ai_status}|{ai_reason}"),
        )
        if ai_status == "AUTO-ACCEPTED":
            cnt = c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
            c.execute(
                "INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"INC-{cnt+1:02d}", loc, lat, lon, etype, sev, cas, 0, 6, 2, tier, "ACTIVE"),
            )

    if ai_status == "AUTO-ACCEPTED":
        return jsonify({"message": f"✅ AI Accepted {rid}: {etype} at {loc} ({cas} casualties) -> Ready for manual dispatch!"})
    return jsonify({"message": f"🚫 AI Flagged {rid}: {ai_reason} (Held in Tab 3 for Human Review)"})

@app.route("/api/override_call", methods=["POST"])
def api_override_call():
    d = request.json or {}
    rid, action = d.get("report_id"), d.get("action")
    if not rid:
        return jsonify({"error": "No report selected."}), 400
    with get_conn() as c:
        row = c.execute("SELECT * FROM reports WHERE report_id=?", (rid,)).fetchone()
        if not row:
            return jsonify({"error": "Report not found."}), 404
        if action == "override":
            loc, lat, lon, etype, txt, cas = row[3], row[4], row[5], row[6], row[7], min(int(row[8]), 10)
            _, _, _, _, _, tier, sev = extract_entities(txt)
            cnt = c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
            inc_id = f"INC-{cnt+1:02d}"
            c.execute("UPDATE reports SET verification_status=? WHERE report_id=?", ("HUMAN-OVERRIDDEN|Manually approved by dispatcher.", rid))
            c.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (inc_id, loc, lat, lon, etype, sev, cas, 0, 6, 2, tier, "ACTIVE"))
            return jsonify({"message": f"✅ Human Override: {rid} promoted to {inc_id} in Control Room!"})
        else:
            c.execute("DELETE FROM reports WHERE report_id=?", (rid,))
            return jsonify({"message": f"🚫 Fake call {rid} discarded permanently."})

@app.route("/api/fleet", methods=["POST"])
def api_fleet():
    d = request.json or {}
    sql = "UPDATE ambulances SET status='OFFLINE' WHERE ambulance_id=?" if d.get("action") == "offline" else "UPDATE ambulances SET is_pinned=1 WHERE ambulance_id=?"
    with get_conn() as c: c.execute(sql, (d.get("ambulance_id"),))
    return jsonify({"status": "ok"})

@app.route("/api/tick", methods=["POST"])
def api_tick():
    rescued, en_route = 0, 0
    with get_conn() as c:
        c.execute("UPDATE incidents SET wait_mins = wait_mins + 5 WHERE status='ACTIVE' AND assigned_casualties < casualties")
        for inc_id, info in list(PREV_PLAN.items()):
            rem = max(0.0, round(float(info.get("remaining_eta", info.get("eta_mins", 0.0))) - 5.0, 1))
            info["remaining_eta"] = rem
            if rem <= 0.0:
                c.execute("UPDATE incidents SET assigned_casualties = casualties WHERE incident_id=?", (inc_id,))
                rescued += 1
            else:
                en_route += 1
    return jsonify({"message": f"⏩ +5 mins simulated: {rescued} rescued, {en_route} en route (ETA -5m)!"})

@app.route("/api/skip_incident", methods=["POST"])
def api_skip_incident():
    inc_id = (request.json or {}).get("incident_id")
    with get_conn() as c:
        c.execute("UPDATE incidents SET status='SKIPPED' WHERE incident_id=?", (inc_id,))
    PREV_PLAN.pop(inc_id, None)
    return jsonify({"message": f"⏭️ Skipped {inc_id} — removed from active dispatch."})

@app.route("/api/approve_incident", methods=["POST"])
def api_approve_incident():
    row = (request.json or {}).get("row")
    if not row or "incident_id" not in row:
        return jsonify({"error": "Invalid incident data."}), 400
    row["remaining_eta"] = float(row.get("eta_mins", 0.0))
    PREV_PLAN[row["incident_id"]] = row
    return jsonify({"message": f"✅ {row['incident_id']} ({row['location']}) accepted & locked!"})

@app.route("/api/approve", methods=["POST"])
def api_approve():
    for r in (request.json or {}).get("plan", []):
        r["remaining_eta"] = float(r.get("eta_mins", 0.0))
        PREV_PLAN[r["incident_id"]] = r
    return jsonify({"message": "✅ All incidents accepted & locked!"})

@app.route("/api/reset", methods=["POST"])
def api_reset():
    global PREV_PLAN
    init_db(reset=True); PREV_PLAN = {}
    return jsonify({"message": "All demo data reset cleanly."})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)