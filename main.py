import os
import random
import uuid
import time
from typing import List, Optional, Dict, cast

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam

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
        messages=cast(list[ChatCompletionMessageParam], [m.model_dump() for m in req.messages])
    )

    return ChatResponse(
        id=str(uuid.uuid4()),
        content=result.choices[0].message.content or "",
        integrity=state.integrity,
        status=state.status
    )

@app.get("/health")
def health():
    return {"ok": True}
