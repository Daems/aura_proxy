import json
import os
import random
import uuid
import time
from typing import List, Optional, Dict

from fastapi import FastAPI, HTTPException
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

# ====== LSP Models ======
class LspPosition(BaseModel):
    line: int
    character: int

class LspRange(BaseModel):
    start: LspPosition
    end: LspPosition

class LspLocation(BaseModel):
    uri: str
    range: LspRange

class LspRequest(BaseModel):
    session_id: str
    model: str = "gpt-4o-mini"
    uri: str
    content: str

class LspResponse(BaseModel):
    id: str
    integrity: float
    status: str

class DefinitionRequest(LspRequest):
    position: LspPosition

class DefinitionResponse(LspResponse):
    locations: List[LspLocation]

class ReferencesRequest(LspRequest):
    position: LspPosition
    include_declaration: bool = True

class ReferencesResponse(LspResponse):
    locations: List[LspLocation]

class HoverRequest(LspRequest):
    position: LspPosition

class HoverResponse(LspResponse):
    contents: str

class CompletionRequest(LspRequest):
    position: LspPosition

class CompletionItem(BaseModel):
    label: str
    kind: Optional[int] = None
    detail: Optional[str] = None
    documentation: Optional[str] = None

class CompletionResponse(LspResponse):
    items: List[CompletionItem]

class DocumentSymbolsRequest(LspRequest):
    pass

class DocumentSymbol(BaseModel):
    name: str
    kind: str
    range: LspRange
    selection_range: LspRange

class DocumentSymbolsResponse(LspResponse):
    symbols: List[DocumentSymbol]

class WorkspaceSymbolRequest(BaseModel):
    session_id: str
    model: str = "gpt-4o-mini"
    query: str

class WorkspaceSymbol(BaseModel):
    name: str
    kind: str
    location: LspLocation

class WorkspaceSymbolsResponse(LspResponse):
    symbols: List[WorkspaceSymbol]

class DocumentHighlightRequest(LspRequest):
    position: LspPosition

class DocumentHighlight(BaseModel):
    range: LspRange
    kind: int = 1

class DocumentHighlightResponse(LspResponse):
    highlights: List[DocumentHighlight]

class SignatureHelpRequest(LspRequest):
    position: LspPosition

class SignatureParameter(BaseModel):
    label: str
    documentation: Optional[str] = None

class SignatureInfo(BaseModel):
    label: str
    documentation: Optional[str] = None
    parameters: List[SignatureParameter] = []

class SignatureHelpResponse(LspResponse):
    signatures: List[SignatureInfo]
    active_signature: int = 0
    active_parameter: int = 0

class RenameRequest(LspRequest):
    position: LspPosition
    new_name: str

class TextEdit(BaseModel):
    range: LspRange
    new_text: str

class RenameResponse(LspResponse):
    changes: Dict[str, List[TextEdit]]

class CallHierarchyRequest(LspRequest):
    position: LspPosition

class CallHierarchyItem(BaseModel):
    name: str
    kind: str
    uri: str
    range: LspRange

class CallHierarchyResponse(LspResponse):
    items: List[CallHierarchyItem]

class DiagnosticsRequest(LspRequest):
    pass

class Diagnostic(BaseModel):
    range: LspRange
    severity: int
    message: str
    source: Optional[str] = None

class DiagnosticsResponse(LspResponse):
    diagnostics: List[Diagnostic]

class SemanticTokensRequest(LspRequest):
    pass

class SemanticToken(BaseModel):
    line: int
    start_char: int
    length: int
    token_type: str
    modifiers: List[str] = []

class SemanticTokensResponse(LspResponse):
    tokens: List[SemanticToken]

class InlayHintsRequest(LspRequest):
    range: LspRange

class InlayHint(BaseModel):
    position: LspPosition
    label: str
    kind: str

class InlayHintsResponse(LspResponse):
    hints: List[InlayHint]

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

# ====== LSP Helper ======
def _lsp_call(session_id: str, model: str, system_prompt: str, user_content: str, default):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = AuraState(session_id)
    state = SESSIONS[session_id]
    if state.status == "COLLAPSED":
        raise HTTPException(403, "Session collapsed")
    state.degrade(random.uniform(1, 4))
    result = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    )
    try:
        data = json.loads(result.choices[0].message.content)
    except (json.JSONDecodeError, ValueError):
        data = default
    return data, state.integrity, state.status

def _lsp_meta(state_integrity: float, state_status: str) -> dict:
    return {"id": str(uuid.uuid4()), "integrity": state_integrity, "status": state_status}

# ====== LSP Routes ======

@app.post("/v1/lsp/definition", response_model=DefinitionResponse)
async def lsp_definition(req: DefinitionRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, find the "
        "definition of the symbol at that position. Return ONLY valid JSON: "
        '{\"locations\": [{\"uri\": \"<uri>\", \"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 0}}}]}. Return {\"locations\": []} if none found.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"locations": []})
    return DefinitionResponse(locations=data.get("locations", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/type-definition", response_model=DefinitionResponse)
async def lsp_type_definition(req: DefinitionRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, find the "
        "type definition of the symbol at that position. Return ONLY valid JSON: "
        '{\"locations\": [{\"uri\": \"<uri>\", \"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 0}}}]}. Return {\"locations\": []} if none found.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"locations": []})
    return DefinitionResponse(locations=data.get("locations", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/references", response_model=ReferencesResponse)
async def lsp_references(req: ReferencesRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, find all "
        "references to the symbol at that position. Return ONLY valid JSON: "
        '{\"locations\": [{\"uri\": \"<uri>\", \"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 0}}}]}. Return {\"locations\": []} if none found.'
    )
    user = (
        f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n"
        f"Include declaration: {req.include_declaration}\n\n{req.content}"
    )
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"locations": []})
    return ReferencesResponse(locations=data.get("locations", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/document-symbols", response_model=DocumentSymbolsResponse)
async def lsp_document_symbols(req: DocumentSymbolsRequest):
    system = (
        "You are a code analysis assistant. List all symbols (functions, classes, variables) "
        "defined in the given Python code. Return ONLY valid JSON: "
        '{\"symbols\": [{\"name\": \"foo\", \"kind\": \"function\", '
        '\"range\": {\"start\": {\"line\": 0, \"character\": 0}, \"end\": {\"line\": 2, \"character\": 0}}, '
        '\"selection_range\": {\"start\": {\"line\": 0, \"character\": 4}, \"end\": {\"line\": 0, \"character\": 7}}}]}.'
    )
    user = f"URI: {req.uri}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"symbols": []})
    return DocumentSymbolsResponse(symbols=data.get("symbols", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/workspace-symbols", response_model=WorkspaceSymbolsResponse)
async def lsp_workspace_symbols(req: WorkspaceSymbolRequest):
    system = (
        "You are a code analysis assistant. Given a search query, return matching symbols. "
        "Return ONLY valid JSON: "
        '{\"symbols\": [{\"name\": \"foo\", \"kind\": \"function\", '
        '\"location\": {\"uri\": \"file:///example.py\", \"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 3}}}}]}.'
    )
    user = f"Query: {req.query}"
    if req.session_id not in SESSIONS:
        SESSIONS[req.session_id] = AuraState(req.session_id)
    state = SESSIONS[req.session_id]
    if state.status == "COLLAPSED":
        raise HTTPException(403, "Session collapsed")
    state.degrade(random.uniform(1, 4))
    result = client.chat.completions.create(
        model=req.model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    try:
        data = json.loads(result.choices[0].message.content)
    except (json.JSONDecodeError, ValueError):
        data = {"symbols": []}
    return WorkspaceSymbolsResponse(
        symbols=data.get("symbols", []),
        **_lsp_meta(state.integrity, state.status),
    )

@app.post("/v1/lsp/hover", response_model=HoverResponse)
async def lsp_hover(req: HoverRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, provide "
        "hover documentation for the symbol at that position. Return ONLY valid JSON: "
        '{\"contents\": \"## symbol\\n\\nMarkdown documentation here.\"}. '
        'Return {\"contents\": \"\"} if nothing to show.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"contents": ""})
    return HoverResponse(contents=data.get("contents", ""), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/document-highlights", response_model=DocumentHighlightResponse)
async def lsp_document_highlights(req: DocumentHighlightRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, highlight "
        "all occurrences of the symbol at that position in the document. Return ONLY valid JSON: "
        '{\"highlights\": [{\"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 3}}, \"kind\": 1}]}. '
        "kind: 1=text, 2=read, 3=write. Return {\"highlights\": []} if none."
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"highlights": []})
    return DocumentHighlightResponse(highlights=data.get("highlights", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/signature-help", response_model=SignatureHelpResponse)
async def lsp_signature_help(req: SignatureHelpRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position inside a "
        "function call, return signature help. Return ONLY valid JSON: "
        '{\"signatures\": [{\"label\": \"foo(x: int, y: str) -> None\", '
        '\"parameters\": [{\"label\": \"x: int\"}, {\"label\": \"y: str\"}]}], '
        '\"active_signature\": 0, \"active_parameter\": 0}. '
        'Return {\"signatures\": [], \"active_signature\": 0, \"active_parameter\": 0} if not in a call.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    default = {"signatures": [], "active_signature": 0, "active_parameter": 0}
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, default)
    return SignatureHelpResponse(
        signatures=data.get("signatures", []),
        active_signature=data.get("active_signature", 0),
        active_parameter=data.get("active_parameter", 0),
        **_lsp_meta(integrity, status),
    )

@app.post("/v1/lsp/completion", response_model=CompletionResponse)
async def lsp_completion(req: CompletionRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position, provide "
        "completion suggestions. Return ONLY valid JSON: "
        '{\"items\": [{\"label\": \"foo\", \"kind\": 3, \"detail\": \"def foo() -> None\", '
        '\"documentation\": \"Does foo.\"}]}. '
        "kind values: 1=text, 2=method, 3=function, 4=constructor, 6=variable, 7=class, 9=module."
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"items": []})
    return CompletionResponse(items=data.get("items", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/rename", response_model=RenameResponse)
async def lsp_rename(req: RenameRequest):
    system = (
        "You are a code analysis assistant. Given Python code, a cursor position, and a new name, "
        "compute all text edits required to rename the symbol. Return ONLY valid JSON: "
        '{\"changes\": {\"<uri>\": [{\"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 3}}, \"new_text\": \"new_name\"}]}}.'
    )
    user = (
        f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n"
        f"New name: {req.new_name}\n\n{req.content}"
    )
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"changes": {}})
    return RenameResponse(changes=data.get("changes", {}), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/call-hierarchy", response_model=CallHierarchyResponse)
async def lsp_call_hierarchy(req: CallHierarchyRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position on a function, "
        "return call hierarchy items (callers and callees). Return ONLY valid JSON: "
        '{\"items\": [{\"name\": \"foo\", \"kind\": \"function\", \"uri\": \"<uri>\", '
        '\"range\": {\"start\": {\"line\": 0, \"character\": 0}, \"end\": {\"line\": 2, \"character\": 0}}}]}.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"items": []})
    return CallHierarchyResponse(items=data.get("items", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/diagnostics", response_model=DiagnosticsResponse)
async def lsp_diagnostics(req: DiagnosticsRequest):
    system = (
        "You are a code analysis assistant. Analyze the given Python code for errors, warnings, "
        "and style issues. Return ONLY valid JSON: "
        '{\"diagnostics\": [{\"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 5}}, \"severity\": 1, \"message\": \"Undefined name.\", '
        '\"source\": \"pyrefly\"}]}. '
        "severity: 1=error, 2=warning, 3=information, 4=hint."
    )
    user = f"URI: {req.uri}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"diagnostics": []})
    return DiagnosticsResponse(diagnostics=data.get("diagnostics", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/semantic-tokens", response_model=SemanticTokensResponse)
async def lsp_semantic_tokens(req: SemanticTokensRequest):
    system = (
        "You are a code analysis assistant. Analyze the given Python code and return semantic "
        "token classifications for syntax highlighting. Return ONLY valid JSON: "
        '{\"tokens\": [{\"line\": 0, \"start_char\": 0, \"length\": 3, '
        '\"token_type\": \"keyword\", \"modifiers\": []}]}. '
        "token_type values: keyword, string, number, comment, class, function, variable, parameter, type."
    )
    user = f"URI: {req.uri}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"tokens": []})
    return SemanticTokensResponse(tokens=data.get("tokens", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/inlay-hints", response_model=InlayHintsResponse)
async def lsp_inlay_hints(req: InlayHintsRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a range, return inlay hints "
        "(parameter names and type annotations) for that range. Return ONLY valid JSON: "
        '{\"hints\": [{\"position\": {\"line\": 0, \"character\": 5}, '
        '\"label\": \"x:\", \"kind\": \"parameter\"}]}. '
        'kind: \"type\" for type annotations, \"parameter\" for argument labels.'
    )
    user = (
        f"URI: {req.uri}\nRange: line {req.range.start.line}:{req.range.start.character} "
        f"to {req.range.end.line}:{req.range.end.character}\n\n{req.content}"
    )
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"hints": []})
    return InlayHintsResponse(hints=data.get("hints", []), **_lsp_meta(integrity, status))

@app.post("/v1/lsp/implementation", response_model=DefinitionResponse)
async def lsp_implementation(req: DefinitionRequest):
    system = (
        "You are a code analysis assistant. Given Python code and a cursor position on an abstract "
        "class or interface, find all concrete implementations. Return ONLY valid JSON: "
        '{\"locations\": [{\"uri\": \"<uri>\", \"range\": {\"start\": {\"line\": 0, \"character\": 0}, '
        '\"end\": {\"line\": 0, \"character\": 0}}}]}. Return {\"locations\": []} if none found.'
    )
    user = f"URI: {req.uri}\nLine: {req.position.line}, Character: {req.position.character}\n\n{req.content}"
    data, integrity, status = _lsp_call(req.session_id, req.model, system, user, {"locations": []})
    return DefinitionResponse(locations=data.get("locations", []), **_lsp_meta(integrity, status))
