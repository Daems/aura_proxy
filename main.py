import os
import random
import uuid
import time
from typing import List, Optional, Dict

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from openai import OpenAI

# ====== OpenAI ======
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# ====== Aura State ======
class AuraState:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.integrity = 100.0
        self.status = "STABLE"
        self.created_at = time.time()
        self.last_request_at = time.time()
        self.request_count = 0
        self.integrity_history: List[float] = [100.0]

    def degrade(self, amount: float):
        self.integrity = max(0.0, self.integrity - amount)
        self.last_request_at = time.time()
        self.request_count += 1
        self.integrity_history.append(self.integrity)
        if len(self.integrity_history) > 30:
            self.integrity_history.pop(0)
        if self.integrity <= 0:
            self.status = "COLLAPSED"

SESSIONS: Dict[str, AuraState] = {}

# ====== Models ======
class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    session_id: str
    model: str = "gpt-4o-mini"
    messages: List[ChatMessage]

class ChatResponse(BaseModel):
    id: str
    content: str
    integrity: float
    status: str

# ====== App ======
app = FastAPI(title="Aura Proxy")

@app.post("/v1/guard/chat", response_model=ChatResponse)
async def guard_chat(req: ChatRequest):
    if req.session_id not in SESSIONS:
        SESSIONS[req.session_id] = AuraState(req.session_id)

    state = SESSIONS[req.session_id]
    if state.status == "COLLAPSED":
        raise HTTPException(403, "Session collapsed")

    stress = random.uniform(1, 4)
    state.degrade(stress)

    result = client.chat.completions.create(
        model=req.model,
        messages=[m.model_dump() for m in req.messages]
    )

    return ChatResponse(
        id=str(uuid.uuid4()),
        content=result.choices[0].message.content,
        integrity=state.integrity,
        status=state.status
    )

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/v1/sessions")
def list_sessions():
    now = time.time()
    return sorted([
        {
            "session_id": s.session_id,
            "integrity": s.integrity,
            "status": s.status,
            "request_count": s.request_count,
            "age_s": int(now - s.created_at),
            "idle_s": int(now - s.last_request_at),
            "integrity_history": s.integrity_history,
        }
        for s in SESSIONS.values()
    ], key=lambda x: x["integrity"])

@app.delete("/v1/sessions/{session_id}", status_code=204)
def delete_session(session_id: str):
    if session_id not in SESSIONS:
        raise HTTPException(404, "Session not found")
    del SESSIONS[session_id]

@app.post("/v1/sessions/{session_id}/reset", status_code=200)
def reset_session(session_id: str):
    if session_id not in SESSIONS:
        raise HTTPException(404, "Session not found")
    SESSIONS[session_id] = AuraState(session_id)
    return {"ok": True}

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse(content=DASHBOARD_HTML)

DASHBOARD_HTML = """<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Puttering Dashboard</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body { font-family: monospace; background: #0f0f1a; color: #ddd; padding: 2rem; }
        h1 { color: #a29bfe; font-size: 1.6rem; margin-bottom: 0.25rem; }
        .subtitle { color: #555; font-size: 0.8rem; margin-bottom: 1.5rem; }
        .summary {
            display: flex; gap: 1.5rem; margin-bottom: 1.5rem;
            flex-wrap: wrap;
        }
        .stat {
            background: #1a1a2e; border: 1px solid #2d2d4e;
            border-radius: 6px; padding: 0.75rem 1.25rem;
            min-width: 120px;
        }
        .stat-label { font-size: 0.7rem; color: #666; text-transform: uppercase; letter-spacing: 1px; }
        .stat-value { font-size: 1.5rem; font-weight: bold; color: #a29bfe; margin-top: 0.1rem; }
        table { border-collapse: collapse; width: 100%; }
        th {
            text-align: left; padding: 0.5rem 0.75rem;
            border-bottom: 2px solid #2d2d4e; color: #666;
            font-size: 0.7rem; text-transform: uppercase; letter-spacing: 1px;
        }
        td { padding: 0.6rem 0.75rem; border-bottom: 1px solid #1a1a2e; vertical-align: middle; }
        tr:hover td { background: #13131f; }
        .bar-wrap { background: #1e1e30; border-radius: 3px; overflow: hidden; width: 150px; height: 14px; display: inline-block; vertical-align: middle; }
        .bar-fill { height: 100%; transition: width 0.4s, background 0.4s; }
        .badge {
            display: inline-block; padding: 2px 8px; border-radius: 3px;
            font-size: 0.75rem; font-weight: bold;
        }
        .badge-stable { background: #1a3a2a; color: #2ecc71; }
        .badge-collapsed { background: #3a1a1a; color: #e74c3c; }
        .sparkline { vertical-align: middle; }
        button {
            background: none; border: 1px solid #333; color: #888;
            padding: 2px 8px; border-radius: 3px; cursor: pointer;
            font-family: monospace; font-size: 0.75rem;
        }
        button:hover { border-color: #a29bfe; color: #a29bfe; }
        button.danger:hover { border-color: #e74c3c; color: #e74c3c; }
        #status { font-size: 0.7rem; color: #444; margin-bottom: 0.5rem; }
        .empty { color: #333; text-align: center; padding: 3rem; font-size: 0.9rem; }
    </style>
</head>
<body>
    <h1>Puttering Dashboard</h1>
    <div class="subtitle">Live session integrity monitor &mdash; polling every 2s</div>

    <div class="summary">
        <div class="stat"><div class="stat-label">Total</div><div class="stat-value" id="s-total">—</div></div>
        <div class="stat"><div class="stat-label">Stable</div><div class="stat-value" id="s-stable" style="color:#2ecc71">—</div></div>
        <div class="stat"><div class="stat-label">Collapsed</div><div class="stat-value" id="s-collapsed" style="color:#e74c3c">—</div></div>
        <div class="stat"><div class="stat-label">Avg Integrity</div><div class="stat-value" id="s-avg">—</div></div>
    </div>

    <div id="status">Connecting...</div>
    <table>
        <thead>
            <tr>
                <th>Session ID</th>
                <th>Trend</th>
                <th>Integrity</th>
                <th>Status</th>
                <th>Requests</th>
                <th>Age</th>
                <th>Idle</th>
                <th>Actions</th>
            </tr>
        </thead>
        <tbody id="tbody"></tbody>
    </table>

<script>
function color(integrity, status) {
    if (status === 'COLLAPSED') return '#e74c3c';
    if (integrity < 25) return '#e74c3c';
    if (integrity < 50) return '#f39c12';
    return '#2ecc71';
}

function sparkline(history, w, h) {
    if (history.length < 2) return `<svg width="${w}" height="${h}"></svg>`;
    const max = 100, min = 0;
    const pts = history.map((v, i) => {
        const x = (i / (history.length - 1)) * w;
        const y = h - ((v - min) / (max - min)) * h;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    const lastColor = color(history[history.length - 1], history[history.length - 1] <= 0 ? 'COLLAPSED' : 'STABLE');
    return `<svg width="${w}" height="${h}" class="sparkline">
        <polyline points="${pts}" fill="none" stroke="${lastColor}" stroke-width="1.5" opacity="0.8"/>
    </svg>`;
}

function fmtTime(s) {
    if (s < 60) return s + 's';
    if (s < 3600) return Math.floor(s/60) + 'm ' + (s%60) + 's';
    return Math.floor(s/3600) + 'h ' + Math.floor((s%3600)/60) + 'm';
}

async function doAction(method, url) {
    await fetch(url, { method });
    refresh();
}

async function refresh() {
    let sessions;
    try {
        const r = await fetch('/v1/sessions');
        sessions = await r.json();
    } catch(e) {
        document.getElementById('status').textContent = 'Error fetching data';
        return;
    }

    const now = Date.now();
    document.getElementById('status').textContent = 'Last updated: ' + new Date().toLocaleTimeString();
    document.getElementById('s-total').textContent = sessions.length;
    document.getElementById('s-stable').textContent = sessions.filter(s => s.status === 'STABLE').length;
    document.getElementById('s-collapsed').textContent = sessions.filter(s => s.status === 'COLLAPSED').length;
    const avg = sessions.length ? (sessions.reduce((a,s) => a + s.integrity, 0) / sessions.length) : 0;
    document.getElementById('s-avg').textContent = sessions.length ? avg.toFixed(1) + '%' : '—';

    const tbody = document.getElementById('tbody');
    if (!sessions.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="empty">No active sessions yet.</td></tr>';
        return;
    }

    tbody.innerHTML = sessions.map(s => {
        const c = color(s.integrity, s.status);
        const badge = s.status === 'COLLAPSED'
            ? '<span class="badge badge-collapsed">COLLAPSED</span>'
            : '<span class="badge badge-stable">STABLE</span>';
        const resetBtn = `<button onclick="doAction('POST','/v1/sessions/${s.session_id}/reset')">reset</button>`;
        const delBtn = `<button class="danger" onclick="doAction('DELETE','/v1/sessions/${s.session_id}')">del</button>`;
        return `<tr>
            <td style="font-size:0.8rem;color:#888;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${s.session_id}">${s.session_id}</td>
            <td>${sparkline(s.integrity_history, 80, 24)}</td>
            <td>
                <div class="bar-wrap">
                    <div class="bar-fill" style="width:${s.integrity}%;background:${c}"></div>
                </div>
                <span style="margin-left:6px;color:${c};font-size:0.85rem">${s.integrity.toFixed(1)}</span>
            </td>
            <td>${badge}</td>
            <td style="color:#666;font-size:0.85rem">${s.request_count}</td>
            <td style="color:#555;font-size:0.8rem">${fmtTime(s.age_s)}</td>
            <td style="color:#555;font-size:0.8rem">${fmtTime(s.idle_s)}</td>
            <td style="white-space:nowrap">${resetBtn} ${delBtn}</td>
        </tr>`;
    }).join('');
}

refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>"""
