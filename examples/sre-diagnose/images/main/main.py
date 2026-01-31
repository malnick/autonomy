"""SRE Incident Diagnosis - Main Entry Point

Provides HTTP API for incident diagnosis with human-in-the-loop credential approval.
Supports 1Password Connect so credentials can be passed to the Autonomy runtime
without pausing (set OP_CONNECT_HOST and OP_CONNECT_TOKEN).
"""

from autonomy import Agent, HttpServer, Model, Node, NodeDep
from autonomy.tools import Tool
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from typing import Optional
import os
import uuid
import json
import secrets
from datetime import datetime

# Optional 1Password Connect integration
try:
  from onepassword_connect import (
    connect_available,
    extract_op_refs_from_text,
    get_item_by_op_ref,
  )
except ImportError:
  connect_available = lambda: False
  extract_op_refs_from_text = lambda t: []
  get_item_by_op_ref = None


# === Request/Response Models ===

class DiagnoseRequest(BaseModel):
  problem: str
  environment: str = "prod"
  context: Optional[dict] = None


class DiagnoseResponse(BaseModel):
  session_id: str
  status: str
  message: str


class ApproveRequest(BaseModel):
  approved: bool
  message: Optional[str] = None


class StatusResponse(BaseModel):
  session_id: str
  status: str
  phase: str
  created_at: str
  message: Optional[str] = None
  analysis: Optional[str] = None
  approval_prompt: Optional[str] = None


# === Session State (in-memory for MVP) ===

sessions: dict = {}

# Store active agents for resume capability
active_agents: dict = {}


# === Orchestrator Agent Instructions ===

ORCHESTRATOR_INSTRUCTIONS = """You are an expert SRE (Site Reliability Engineer) incident diagnosis agent.

Your role is to analyze infrastructure problems and provide a structured diagnosis.

IMPORTANT WORKFLOW:
1. First, analyze the problem and identify what credentials/access you would need
2. Use the ask_user_for_input tool to request approval before accessing any systems
3. Wait for approval before proceeding with deeper diagnosis

When given a problem description:
1. Identify the type of incident (database, network, application, cloud infrastructure, etc.)
2. List potential root causes in order of likelihood
3. Identify what credentials/access would be needed to investigate further
4. Use ask_user_for_input to request approval for the credentials you need

Format your initial analysis as follows:

## Incident Classification
[Type of incident and severity assessment]

## Potential Root Causes
1. [Most likely cause] - [Brief explanation]
2. [Second likely cause] - [Brief explanation]
3. [Third likely cause] - [Brief explanation]

## Required Access for Investigation
- [Credential 1]: [Why it's needed]
- [Credential 2]: [Why it's needed]

After your analysis, you MUST use ask_user_for_input to request approval with a message like:
"To proceed with diagnosis, I need access to the following credentials:
- op://Infrastructure/prod-db (read-only database access)
- op://Infrastructure/aws-cloudwatch (log access)

Reply 'approve' to grant access, or 'deny' to cancel."

If you have the get_secret tool: after the user approves, call get_secret with each op:// reference
to retrieve credentials, then use them to complete the diagnosis (e.g. connect to the database).

Be concise but thorough. Focus on actionable insights."""


# === 1Password Connect tool (when Connect is configured) ===

def get_secret(op_ref: str, field: Optional[str] = None) -> str:
  """Fetch a secret from 1Password Connect by op:// reference (e.g. op://Infrastructure/prod-db).
  Returns a JSON object of field names to values; pass field to get a single value."""
  if get_item_by_op_ref is None:
    return json.dumps({"error": "1Password Connect is not configured"})
  try:
    fields = get_item_by_op_ref(op_ref)
    if field:
      if field not in fields:
        return json.dumps({"error": f"Field '{field}' not found; available: {list(fields.keys())}"})
      return json.dumps({field: fields[field]})
    return json.dumps(fields)
  except Exception as e:
    return json.dumps({"error": str(e)})


def _sre_tools():
  """Return tools for the orchestrator agent; includes get_secret when Connect is available."""
  if connect_available():
    return [Tool(get_secret)]
  return []


# === FastAPI App ===

app = FastAPI(
  title="SRE Incident Diagnosis",
  description="Diagnose infrastructure problems with autonomous agents",
  version="0.1.0"
)


@app.get("/")
async def index():
  """Serve the dashboard."""
  return FileResponse("index.html")


@app.get("/health")
async def health():
  """Health check endpoint. Reports 1Password Connect status when configured."""
  payload = {"status": "healthy", "service": "sre-diagnose"}
  try:
    if connect_available():
      payload["1password_connect"] = "available"
    elif os.environ.get("OP_CONNECT_HOST"):
      payload["1password_connect"] = "configured_unavailable"
  except Exception:
    payload["1password_connect"] = "error"
  return JSONResponse(content=payload, status_code=200)


def extract_text_from_snippet(snippet):
  """Extract text content from a conversation snippet."""
  text = ""
  phase = None

  # Handle the snippet object
  if hasattr(snippet, "messages"):
    for msg in snippet.messages:
      if hasattr(msg, "content") and hasattr(msg.content, "text"):
        text += msg.content.text
      if hasattr(msg, "phase"):
        # Get the string value of the phase enum
        if hasattr(msg.phase, "value"):
          phase = msg.phase.value
        else:
          phase = str(msg.phase)

  return text, phase


def serialize_snippet(snippet):
  """Serialize a snippet to a simple JSON-friendly dict."""
  text, phase = extract_text_from_snippet(snippet)

  result = {"text": text}
  if phase:
    result["phase"] = phase

  return result


@app.post("/diagnose")
async def diagnose(request: DiagnoseRequest, node: NodeDep):
  """Start a new diagnostic session with streaming response."""
  session_id = str(uuid.uuid4())[:8]
  agent_name = f"orchestrator_{session_id}_{secrets.token_hex(4)}"

  sessions[session_id] = {
    "id": session_id,
    "status": "analyzing",
    "phase": "initial_analysis",
    "problem": request.problem,
    "environment": request.environment,
    "context": request.context or {},
    "created_at": datetime.utcnow().isoformat(),
    "findings": [],
    "approval_pending": False,
    "approval_prompt": None,
    "analysis": "",
    "agent_name": agent_name,
    "node": node,
  }

  # Create the orchestrator agent with human-in-the-loop enabled
  # When 1Password Connect is configured, agent gets get_secret tool to fetch credentials
  agent = await Agent.start(
    node=node,
    name=agent_name,
    instructions=ORCHESTRATOR_INSTRUCTIONS,
    model=Model("claude-sonnet-4-v1"),
    enable_ask_for_user_input=True,
    tools=_sre_tools(),
  )

  # Store agent reference for later resume
  active_agents[session_id] = agent

  # Build the diagnosis message
  context_str = ""
  if request.context:
    context_str = "\n".join(f"- {k}: {v}" for k, v in request.context.items())
    context_str = f"\n\nAdditional Context:\n{context_str}"

  message = f"""Analyze this infrastructure incident and request approval for any credentials you need:

**Problem**: {request.problem}
**Environment**: {request.environment}{context_str}

After your initial analysis, use ask_user_for_input to request approval for the credentials needed."""

  async def stream_response():
    session = sessions[session_id]
    full_analysis = ""

    try:
      # Send initial session info
      yield json.dumps({
        "type": "session_start",
        "session_id": session_id,
        "status": "analyzing"
      }) + "\n"

      # Stream the agent's analysis
      async for response in agent.send_stream(message, timeout=120):
        snippet = response.snippet

        # Extract text and phase from snippet
        text, phase = extract_text_from_snippet(snippet)

        if text:
          full_analysis += text
          yield json.dumps({"type": "text", "text": text}) + "\n"

        # Check for waiting_for_input phase
        if phase == "waiting_for_input":
          session["approval_prompt"] = text or full_analysis
          session["analysis"] = full_analysis

          # When 1Password Connect is configured and auto-approve is on, resume without pausing
          if connect_available() and os.environ.get("OP_CONNECT_AUTO_APPROVE") == "1":
            session["status"] = "approved"
            session["phase"] = "credentials_approved"
            yield json.dumps({
              "type": "approval_auto_granted",
              "session_id": session_id,
              "status": "approved",
              "phase": "credentials_approved",
              "message": "Credentials available via 1Password Connect; agent will use get_secret."
            }) + "\n"
            resume_msg = (
              "Approved. Credentials are available from 1Password Connect. "
              "Use the get_secret tool with each op:// reference from your approval request to retrieve them, "
              "then proceed with the diagnosis."
            )
            async for res in agent.send_stream(resume_msg, timeout=120):
              rtext, rphase = extract_text_from_snippet(res.snippet)
              if rtext:
                full_analysis += rtext
                session["analysis"] = full_analysis
                yield json.dumps({"type": "text", "text": rtext}) + "\n"
              if rphase == "waiting_for_input":
                session["status"] = "waiting_for_approval"
                session["phase"] = "waiting_for_approval"
                session["approval_pending"] = True
                yield json.dumps({
                  "type": "approval_required",
                  "session_id": session_id,
                  "status": "waiting_for_approval",
                  "phase": "waiting_for_approval",
                  "prompt": session["approval_prompt"]
                }) + "\n"
                break
            else:
              session["status"] = "completed"
              session["phase"] = "diagnosis_complete"
              yield json.dumps({
                "type": "diagnosis_complete",
                "session_id": session_id,
                "status": "completed",
                "phase": "diagnosis_complete"
              }) + "\n"
            if session_id in active_agents:
              del active_agents[session_id]
            try:
              await Agent.stop(node, agent_name)
            except Exception:
              pass
            return

          session["status"] = "waiting_for_approval"
          session["phase"] = "waiting_for_approval"
          session["approval_pending"] = True

          yield json.dumps({
            "type": "approval_required",
            "session_id": session_id,
            "status": "waiting_for_approval",
            "phase": "waiting_for_approval",
            "prompt": session["approval_prompt"]
          }) + "\n"
          return  # Stop streaming, wait for approval

      # If we get here without requesting approval, analysis is complete
      session["analysis"] = full_analysis
      session["status"] = "analyzed"
      session["phase"] = "analysis_complete"

      yield json.dumps({
        "type": "session_complete",
        "session_id": session_id,
        "status": "analyzed",
        "phase": "analysis_complete"
      }) + "\n"

      # Clean up if analysis completes without needing approval
      if session_id in active_agents:
        del active_agents[session_id]
      try:
        await Agent.stop(node, agent_name)
      except Exception:
        pass

    except Exception as e:
      session["status"] = "error"
      session["phase"] = "analysis_failed"
      session["message"] = str(e)
      yield json.dumps({
        "type": "error",
        "session_id": session_id,
        "message": str(e)
      }) + "\n"

      # Clean up on error
      if session_id in active_agents:
        del active_agents[session_id]
      try:
        await Agent.stop(node, agent_name)
      except Exception:
        pass

  return StreamingResponse(stream_response(), media_type="application/x-ndjson")


@app.post("/approve/{session_id}")
async def approve(session_id: str, request: ApproveRequest):
  """Approve or deny credential access and resume the agent."""
  if session_id not in sessions:
    return JSONResponse(
      content={"error": "Session not found"},
      status_code=404
    )

  session = sessions[session_id]

  if not session.get("approval_pending"):
    return JSONResponse(
      content={"error": "No approval pending for this session"},
      status_code=400
    )

  if session_id not in active_agents:
    return JSONResponse(
      content={"error": "Agent no longer active for this session"},
      status_code=400
    )

  agent = active_agents[session_id]

  if request.approved:
    session["status"] = "approved"
    session["phase"] = "credentials_approved"
    session["approval_pending"] = False

    # Resume the agent by sending the approval response
    async def stream_resume():
      try:
        yield json.dumps({
          "type": "approval_accepted",
          "session_id": session_id,
          "status": "approved"
        }) + "\n"

        # Send approval message to resume the agent
        resume_message = request.message or "approve"
        async for response in agent.send_stream(resume_message, timeout=120):
          snippet = response.snippet
          text, phase = extract_text_from_snippet(snippet)

          if text:
            session["analysis"] += text
            yield json.dumps({"type": "text", "text": text}) + "\n"

        session["status"] = "completed"
        session["phase"] = "diagnosis_complete"

        yield json.dumps({
          "type": "diagnosis_complete",
          "session_id": session_id,
          "status": "completed",
          "phase": "diagnosis_complete"
        }) + "\n"

      except Exception as e:
        session["status"] = "error"
        session["phase"] = "diagnosis_failed"
        session["message"] = str(e)
        yield json.dumps({
          "type": "error",
          "session_id": session_id,
          "message": str(e)
        }) + "\n"

      finally:
        # Clean up agent
        if session_id in active_agents:
          del active_agents[session_id]
        try:
          node = session.get("node")
          if node:
            await Agent.stop(node, session["agent_name"])
        except Exception:
          pass

    return StreamingResponse(stream_resume(), media_type="application/x-ndjson")

  else:
    # Denial - cancel the diagnosis
    session["status"] = "denied"
    session["phase"] = "credentials_denied"
    session["approval_pending"] = False

    # Clean up agent
    if session_id in active_agents:
      del active_agents[session_id]
    try:
      node = session.get("node")
      if node:
        await Agent.stop(node, session["agent_name"])
    except Exception:
      pass

    return JSONResponse(
      content={
        "session_id": session_id,
        "status": "denied",
        "message": "Credential access denied, diagnosis cancelled"
      }
    )


@app.get("/status/{session_id}", response_model=StatusResponse)
async def status(session_id: str):
  """Get the current status of a diagnostic session."""
  if session_id not in sessions:
    return JSONResponse(
      content={"error": "Session not found"},
      status_code=404
    )

  session = sessions[session_id]
  return StatusResponse(
    session_id=session_id,
    status=session["status"],
    phase=session["phase"],
    created_at=session["created_at"],
    message=session.get("message"),
    analysis=session.get("analysis"),
    approval_prompt=session.get("approval_prompt")
  )


@app.get("/sessions")
async def list_sessions():
  """List all diagnostic sessions."""
  return {
    "sessions": [
      {
        "session_id": s["id"],
        "status": s["status"],
        "phase": s["phase"],
        "problem": s["problem"][:50] + "..." if len(s["problem"]) > 50 else s["problem"],
        "created_at": s["created_at"],
        "approval_pending": s.get("approval_pending", False)
      }
      for s in sessions.values()
    ]
  }


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
  """Delete a diagnostic session and clean up resources."""
  if session_id not in sessions:
    return JSONResponse(
      content={"error": "Session not found"},
      status_code=404
    )

  session = sessions[session_id]

  # Clean up agent if active
  if session_id in active_agents:
    del active_agents[session_id]
    try:
      node = session.get("node")
      if node:
        await Agent.stop(node, session["agent_name"])
    except Exception:
      pass

  del sessions[session_id]

  return {"status": "deleted", "session_id": session_id}


# === Start Node ===

Node.start(http_server=HttpServer(app=app))
