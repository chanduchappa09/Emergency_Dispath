let map, mapLayer, urgencyChart, currentPlan = [], micInterval = null;

// 1. Initialize Leaflet Map + Live User GPS Location
function initMap() {
    map = L.map("crisisMap").setView([17.735, 83.315], 12);

    L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}", {
        maxZoom: 19,
        attribution: "Tiles © Esri"
    }).addTo(map);

    mapLayer = L.layerGroup().addTo(map);
    setTimeout(() => map.invalidateSize(), 300);

    if (navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(
            pos => {
                const { latitude, longitude } = pos.coords;
                const userIcon = L.divIcon({
                    className: "amb-map-icon",
                    html: `<div style="font-size: 24px; line-height: 1; filter: drop-shadow(0 0 6px #38BDF8);">🧍</div>`,
                    iconSize: [24, 24],
                    iconAnchor: [12, 12]
                });
                L.marker([latitude, longitude], { icon: userIcon })
                    .bindPopup("📍 <b>Your Live Location</b>")
                    .addTo(map);
                map.setView([latitude, longitude], 13);
            },
            () => console.log("GPS permission denied; staying on Vizag.")
        );
    }
}

// 2. Toast Notification Helper
function showToast(msg) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    setTimeout(() => t.classList.add("hidden"), 4000);
}

// 3. Fetch live state from Flask & re-render everything
async function refreshState() {
    const params = new URLSearchParams({
        w_sev: document.getElementById("w_sev").value,
        w_cas: document.getElementById("w_cas").value,
        w_haz: document.getElementById("w_haz").value,
        w_wait: document.getElementById("w_wait").value,
        congestion: document.getElementById("congestion").value,
        is_rain: document.getElementById("is_rain").checked ? 1 : 0,
    });
    const res = await fetch(`/api/state?${params}`);
    const data = await res.json();
    currentPlan = data.plan;

    document.getElementById("kpi_mae").textContent = `±${data.kpis.mae} mins`;
    document.getElementById("kpi_eta").textContent = `${data.kpis.crit_eta} m`;
    document.getElementById("kpi_eta_base").textContent = `Baseline: ${data.kpis.base_eta} m`;
    document.getElementById("kpi_cov").textContent = `${data.kpis.covered} / ${data.kpis.needed}`;
    document.getElementById("kpi_cov_base").textContent = `Baseline: ${data.kpis.base_covered}`;
    document.getElementById("kpi_viol_base").textContent = `Baseline: ${data.kpis.base_violations} violations`;

    document.getElementById("standby_banner").classList.toggle("hidden", data.incidents.length > 0);

    const fs = document.getElementById("fleet_select");
    const prevSel = fs.value;
    fs.innerHTML = data.ambulances
        .map(a => `<option value="${a.ambulance_id}">${a.ambulance_id} (${a.tier} - ${a.status})</option>`)
        .join("");
    if (prevSel) fs.value = prevSel;

    renderMap(data.incidents, data.ambulances, data.hospitals);
    renderChart(data.incidents);
    renderPlan(data.plan);
    renderReports(data.reports);
    renderFleetHospitals(data.ambulances, data.hospitals);
}

function renderMap(incidents, ambulances, hospitals) {
    mapLayer.clearLayers();
    hospitals.forEach(h => {
        const hospIcon = L.divIcon({
            className: "amb-map-icon",
            html: `<div style="font-size: 20px; line-height: 1; filter: drop-shadow(0 0 6px #38BDF8);">🏥</div>`,
            iconSize: [22, 22], iconAnchor: [11, 11]
        });
        L.marker([h.lat, h.lon], { icon: hospIcon })
            .bindPopup(`🏥 <b>${h.name}</b><br>Beds: ${h.available_beds}`).addTo(mapLayer);
    });
    ambulances.forEach(a => {
        const isAvail = a.status === "AVAILABLE";
        const ambIcon = L.divIcon({
            className: "amb-map-icon",
            html: `<div style="font-size: 22px; line-height: 1; filter: ${isAvail ? "drop-shadow(0 0 6px #10B981)" : "grayscale(100%) opacity(0.5)"};">🚑</div>`,
            iconSize: [24, 24], iconAnchor: [12, 12]
        });
        L.marker([a.lat, a.lon], { icon: ambIcon })
            .bindPopup(`🚑 <b>${a.ambulance_id}</b> [${a.tier}]<br>Cap: ${a.capacity} | ${a.status}`).addTo(mapLayer);
    });
    incidents.forEach(i => {
        L.circleMarker([i.lat, i.lon], { radius: 10, color: "#E11D48", fillColor: "#E11D48", fillOpacity: 0.75 })
            .bindPopup(`🚨 <b>${i.incident_id}</b>: ${i.incident_type}<br>${i.location} | Urgency: ${i.urgency}/10`).addTo(mapLayer);
    });
}

function renderChart(incidents) {
    const ctx = document.getElementById("urgencyChart");
    if (urgencyChart) urgencyChart.destroy();
    urgencyChart = new Chart(ctx, {
        type: "bar",
        data: {
            labels: incidents.map(i => `${i.incident_id} (${i.location})`),
            datasets: [{ label: "Urgency (0–10)", data: incidents.map(i => i.urgency), backgroundColor: "#E11D48", borderRadius: 6 }]
        },
        options: {
            scales: { y: { min: 0, max: 10, ticks: { color: "#94A3B8" } }, x: { ticks: { color: "#CBD5E1" } } },
            plugins: { legend: { display: false } }
        }
    });
}

function renderPlan(plan) {
    const tbody = document.querySelector("#planTable tbody");
    tbody.innerHTML = plan.length ? plan.map(r => `
        <tr>
            <td><b>${r.incident_id}</b></td><td>${r.incident_type}</td><td>${r.location}</td><td><b>${r.urgency}</b></td>
            <td>${r.needed}</td><td>${r.covered}</td><td>${r.unserved}</td><td><b>${r.units}</b></td><td>${r.eta_mins}</td>
            <td><span class="badge b-${r.change_status}">${r.change_status}</span></td><td>${r.domino_alert}</td>
        </tr>`).join("") : `<tr><td colspan="11" class="muted-text">No active incidents yet.</td></tr>`;

    const exp = document.getElementById("explainList");
    exp.innerHTML = plan.length ? plan.map(r => `
        <div class="hitl-row">
            <details style="flex: 1; margin-bottom: 0;">
                <summary>🚨 ${r.incident_id} — ${r.incident_type} at ${r.location} (Urgency ${r.urgency}/10) | Suggested: ${r.units}</summary>
                ${r.assigned_details.map(a => `<div class="exp-item">✅ <b>${a.unit}:</b> ${a.detail}</div>`).join("")}
                ${r.rejected_details.map(x => `<div class="exp-item">❌ <b>${x.unit}:</b> ${x.reason}</div>`).join("")}
            </details>
            <div class="hitl-actions">
                ${r.is_accepted
                    ? `<span class="badge b-AVAILABLE">✅ Accepted</span>`
                    : `<button class="btn btn-success" onclick="acceptIncident('${r.incident_id}')">✅ Accept</button>`}
                <button class="btn btn-secondary" onclick="skipIncident('${r.incident_id}')">⏭️ Skip ${r.incident_id}</button>
            </div>
        </div>`).join("") : `<p class="muted-text">No active allocations yet.</p>`;
}

function renderReports(reports) {
    const tbody = document.querySelector("#reportsTable tbody");
    tbody.innerHTML = reports.length ? reports.map(r => `
        <tr>
            <td><b>${r.report_id}</b></td><td>${r.timestamp}</td><td>${r.caller_phone || "Anonymous"}</td><td>${r.location}</td><td>${r.incident_type}</td>
            <td>${r.casualties}</td><td>${r.description}</td>
            <td><span class="badge b-${r.ai_status}">${r.ai_status}</span></td><td>${r.ai_reason}</td>
        </tr>`).join("") : `<tr><td colspan="9" class="muted-text">No 108 calls logged yet.</td></tr>`;

    // Populate "Review Flagged Call" dropdown with AUTO-REJECTED calls
    const flagged = reports.filter(r => r.ai_status === "AUTO-REJECTED");
    const sel = document.getElementById("flagged_select");
    sel.innerHTML = flagged.length
        ? flagged.map(r => `<option value="${r.report_id}">${r.report_id} — ${r.incident_type} at ${r.location} (${r.casualties} casualties)</option>`).join("")
        : `<option value="">No flagged calls awaiting review</option>`;
}

function renderFleetHospitals(ambs, hosps) {
    document.querySelector("#ambTable tbody").innerHTML = ambs.map(a => `
        <tr><td><b>${a.ambulance_id}</b></td><td>${a.base_location}</td><td>${a.tier}</td><td>${a.capacity}</td>
        <td><span class="badge b-${a.status}">${a.status}</span></td><td>${a.is_pinned ? "🔒 Yes" : "No"}</td></tr>`).join("");
    document.querySelector("#hospTable tbody").innerHTML = hosps.map(h => `
        <tr><td><b>${h.hospital_id}</b></td><td>${h.name}</td><td>${h.location}</td><td>${h.available_beds}</td><td>${h.trauma_capable ? "✅ Yes" : "No"}</td></tr>`).join("");
}

window.acceptIncident = async function (incId) {
    const row = currentPlan.find(r => r.incident_id === incId);
    if (!row) return;
    const res = await postJSON("/api/approve_incident", { row });
    showToast(res.message);
    refreshState();
};

window.skipIncident = async function (incId) {
    const res = await postJSON("/api/skip_incident", { incident_id: incId });
    showToast(res.message);
    refreshState();
};

// 4. Event Listeners
document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn, .tab-panel").forEach(el => el.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(btn.dataset.tab).classList.add("active");
        if (btn.dataset.tab === "tab-control") setTimeout(() => map.invalidateSize(), 150);
    });
});

[["w_sev", "val_sev"], ["w_cas", "val_cas"], ["w_haz", "val_haz"], ["w_wait", "val_wait"], ["congestion", "val_cong"]].forEach(([id, vid]) => {
    document.getElementById(id).addEventListener("input", e => {
        document.getElementById(vid).textContent = id === "congestion" ? e.target.value : Number(e.target.value).toFixed(2);
        refreshState();
    });
});
document.getElementById("is_rain").addEventListener("change", refreshState);

async function postJSON(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return r.json();
}

document.getElementById("btn_submit_call").addEventListener("click", async () => {
    const txt = document.getElementById("call_text").value.trim();
    const phone = document.getElementById("caller_phone").value.trim();
    if (!txt) return showToast("Please speak or type a call description first!");
    const res = await postJSON("/api/call", { call_text: txt, caller_phone: phone });
    document.getElementById("call_text").value = "";
    document.getElementById("caller_phone").value = "";
    showToast(res.message);
    refreshState();
});

document.getElementById("btn_override").addEventListener("click", async () => {
    const rid = document.getElementById("flagged_select").value;
    if (!rid) return showToast("No flagged call selected.");
    const res = await postJSON("/api/override_call", { report_id: rid, action: "override" });
    showToast(res.message);
    refreshState();
});

document.getElementById("btn_discard").addEventListener("click", async () => {
    const rid = document.getElementById("flagged_select").value;
    if (!rid) return showToast("No flagged call selected.");
    const res = await postJSON("/api/override_call", { report_id: rid, action: "discard" });
    showToast(res.message);
    refreshState();
});

document.getElementById("btn_offline").addEventListener("click", async () => {
    const aid = document.getElementById("fleet_select").value;
    await postJSON("/api/fleet", { ambulance_id: aid, action: "offline" });
    showToast(`${aid} marked OFFLINE — plan recalculated!`);
    refreshState();
});

document.getElementById("btn_pin").addEventListener("click", async () => {
    const aid = document.getElementById("fleet_select").value;
    await postJSON("/api/fleet", { ambulance_id: aid, action: "pin" });
    showToast(`${aid} pinned/locked!`);
    refreshState();
});

document.getElementById("btn_tick").addEventListener("click", async () => {
    const res = await postJSON("/api/tick", {});
    showToast(res.message);
    refreshState();
});

document.getElementById("btn_approve").addEventListener("click", async () => {
    const res = await postJSON("/api/approve", { plan: currentPlan });
    showToast(res.message);
    refreshState();
});

document.getElementById("btn_reset").addEventListener("click", async () => {
    const res = await postJSON("/api/reset", {});
    showToast(res.message);
    refreshState();
});

// Voice Dictation with Live 00:00 Timer
document.getElementById("btn_mic").addEventListener("click", () => {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) return showToast("Voice dictation requires Chrome or Edge.");
    const rec = new SpeechRec();
    rec.lang = "en-IN";
    let secs = 0;
    document.getElementById("mic_status").textContent = "🔴 Listening... speak now!";
    clearInterval(micInterval);
    micInterval = setInterval(() => {
        secs++;
        document.getElementById("mic_timer").textContent = `00:${String(secs).padStart(2, "0")}`;
    }, 1000);
    rec.onresult = e => {
        document.getElementById("call_text").value = e.results[0][0].transcript;
        document.getElementById("mic_status").textContent = "✅ Transcribed!";
        clearInterval(micInterval);
    };
    rec.onerror = rec.onend = () => {
        clearInterval(micInterval);
        if (document.getElementById("mic_status").textContent.includes("Listening")) {
            document.getElementById("mic_status").textContent = "Tap to speak emergency...";
        }
    };
    rec.start();
});

initMap();
refreshState();