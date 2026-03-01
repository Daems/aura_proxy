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

    def degrade(self, amount: float):
        self.integrity = max(0.0, self.integrity - amount)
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
    return [
        {"session_id": s.session_id, "integrity": s.integrity, "status": s.status}
        for s in SESSIONS.values()
    ]

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    rows = ""
    for s in SESSIONS.values():
        bar_color = "#e74c3c" if s.status == "COLLAPSED" else ("#f39c12" if s.integrity < 40 else "#2ecc71")
        rows += f"""
        <tr>
            <td>{s.session_id}</td>
            <td>
                <div style="background:#333;border-radius:4px;overflow:hidden;width:200px;display:inline-block;">
                    <div style="width:{s.integrity}%;background:{bar_color};height:18px;transition:width 0.3s;"></div>
                </div>
                {s.integrity:.1f}
            </td>
            <td style="color:{bar_color};font-weight:bold;">{s.status}</td>
        </tr>"""

    if not rows:
        rows = '<tr><td colspan="3" style="text-align:center;color:#888;">No active sessions yet.</td></tr>'

    html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta http-equiv="refresh" content="5">
    <title>Puttering Dashboard</title>
    <style>
        body {{ font-family: monospace; background: #1a1a2e; color: #eee; padding: 2rem; }}
        h1 {{ color: #a29bfe; }}
        table {{ border-collapse: collapse; width: 100%; margin-top: 1rem; }}
        th {{ text-align: left; padding: 0.5rem 1rem; border-bottom: 1px solid #444; color: #a29bfe; }}
        td {{ padding: 0.5rem 1rem; border-bottom: 1px solid #2d2d2d; }}
        .summary {{ margin-bottom: 1rem; color: #aaa; }}
    </style>
</head>
<body>
    <h1>Puttering Dashboard</h1>
    <div class="summary">
        Total sessions: {len(SESSIONS)} &nbsp;|&nbsp;
        Collapsed: {sum(1 for s in SESSIONS.values() if s.status == "COLLAPSED")} &nbsp;|&nbsp;
        Stable: {sum(1 for s in SESSIONS.values() if s.status == "STABLE")}
        &nbsp;&nbsp;<span style="font-size:0.8em;color:#666;">(auto-refreshes every 5s)</span>
    </div>
    <table>
        <thead><tr><th>Session ID</th><th>Integrity</th><th>Status</th></tr></thead>
        <tbody>{rows}</tbody>
    </table>
</body>
</html>"""
    return html
