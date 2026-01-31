# SRE Incident Diagnosis

An Autonomy app that enables developers to diagnose infrastructure problems directly from Cursor IDE using autonomous diagnostic agents with secure credential retrieval via human-in-the-loop approval or **1Password Connect**.

## Overview

This app demonstrates:

- **Orchestrator Agent**: Analyzes incident descriptions and coordinates diagnosis
- **Human-in-the-Loop Approval**: Requests permission before accessing credentials (default)
- **1Password Connect** (optional): Pass credentials to the Autonomy runtime so the agent can fetch them via `op://` references without pausing
- **Secure Credential Flow**: Credentials never enter the LLM conversation until retrieved via the `get_secret` tool when Connect is configured
- **Cursor Hooks Integration**: Deep integration with Cursor IDE for seamless diagnosis
- **Real-time Streaming**: Live updates as diagnosis progresses

## Quick Start

### 1. Deploy the Zone

```bash
cd autonomy/examples/sre-diagnose
autonomy zone deploy
```

The app will be available at:
- **Dashboard**: https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer
- **API**: https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/health

### 2. Use from Cursor IDE

Copy the `.cursor` folder to your project or home directory:

```bash
# Project-level (for a specific project)
cp -r .cursor /path/to/your/project/

# Or user-level (global, for all projects)
cp -r .cursor ~/.cursor
```

Restart Cursor to load the hooks.

### 3. (Optional) Configure 1Password Connect

To pass credentials to the Autonomy runtime so the demo does not pause for manual approval:

1. Set up [1Password Connect Server](https://developer.1password.com/docs/connect/get-started/) and a Secrets Automation workflow.
2. Copy `secrets.example.yaml` to `secrets.yaml` and set:
   - `OP_CONNECT_HOST`: Your Connect server URL (e.g. `https://connect.example.com`)
   - `OP_CONNECT_TOKEN`: Your Connect API token
3. In `autonomy.yaml`, uncomment the `env` block under the main container and reference `secrets.OP_CONNECT_HOST` and `secrets.OP_CONNECT_TOKEN`.
4. Optionally set `OP_CONNECT_AUTO_APPROVE: "1"` so the agent auto-resumes when it requests credentials (no approval step).

When Connect is configured, the orchestrator agent receives a `get_secret(op_ref, field)` tool. After approval (or auto-approve), the agent can call `get_secret("op://Infrastructure/prod-db")` to retrieve credentials and continue the diagnosis. The `/health` endpoint reports `1password_connect: available` when Connect is reachable.

### 4. Trigger Diagnosis

In Cursor, you can now ask the agent to diagnose infrastructure issues:

```
"Can you diagnose why our database connections are failing in production?"
```

The Cursor hook will intercept the diagnosis request and guide the agent to use the SRE Diagnose API.

## Cursor Hooks Integration

This app includes Cursor hooks that provide deep integration with the diagnosis workflow.

### Hook Configuration

The `.cursor/hooks.json` file defines three hooks:

| Hook | Purpose |
|------|---------|
| `sessionStart` | Sets up SRE Diagnose environment variables and context |
| `beforeShellExecution` | Intercepts `sre-diagnose` commands and routes to the API |
| `stop` | Logs session activity for auditing |

### Available Commands

Once hooks are installed, you can use these commands in Cursor:

```bash
# Diagnose an infrastructure issue
sre-diagnose "Database connection failures in production"

# Alternative command
diagnose-infra "High latency on API gateway"
```

The hook will intercept these commands and guide the agent to use the SRE Diagnose API.

### Environment Variables

The `sessionStart` hook sets these environment variables:

| Variable | Description |
|----------|-------------|
| `SRE_DIAGNOSE_URL` | URL of the SRE Diagnose API |
| `SRE_SESSION_ID` | Cursor conversation ID for correlation |

You can override `SRE_DIAGNOSE_URL` in your environment to point to a different instance.

**1Password Connect** (when configured in the zone):

| Variable | Description |
|----------|-------------|
| `OP_CONNECT_HOST` | 1Password Connect server URL |
| `OP_CONNECT_TOKEN` | Connect API token from Secrets Automation |
| `OP_CONNECT_AUTO_APPROVE` | Set to `"1"` to auto-resume when credentials are requested (no approval UI) |

### Audit Logs

Session activity is logged to `/tmp/sre-diagnose/`:

- `sessions.log` - Session start events
- `commands.log` - Intercepted commands
- `audit.log` - All hook events

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         CURSOR IDE                              │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │  Cursor Hooks (.cursor/hooks.json)                        │  │
│  │  • sessionStart: Set up SRE context                       │  │
│  │  • beforeShellExecution: Intercept diagnose commands      │  │
│  │  • stop: Audit logging                                    │  │
│  └─────────────────────────┬─────────────────────────────────┘  │
│                            │                                    │
│  Developer: "Diagnose database connection failures"             │
└────────────────────────────┬────────────────────────────────────┘
                             │ POST /diagnose
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                     AUTONOMY ZONE                               │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    MAIN POD                               │  │
│  │  ┌─────────────┐    ┌──────────────┐                      │  │
│  │  │  FastAPI    │───▶│ Orchestrator │                      │  │
│  │  │  Server     │    │    Agent     │                      │  │
│  │  │             │    │              │                      │  │
│  │  │  /diagnose  │    │ ask_user_for │                      │  │
│  │  │  /approve   │◀───│ _input       │                      │  │
│  │  │  /status    │    │              │                      │  │
│  │  └─────────────┘    └──────────────┘                      │  │
│  └───────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

## API Reference

### POST /diagnose

Start a new diagnostic session with streaming response.

**Request:**
```json
{
  "problem": "Database connection failures in production",
  "environment": "prod",
  "context": {
    "service": "api-gateway",
    "region": "us-west-2"
  }
}
```

**Streaming Response (NDJSON):**
```json
{"type": "session_start", "session_id": "abc123", "status": "analyzing"}
{"type": "text", "text": "## Incident Classification\n..."}
{"type": "approval_required", "session_id": "abc123", "status": "waiting_for_approval"}
```

### POST /approve/{session_id}

Approve or deny credential access request.

**Request:**
```json
{
  "approved": true,
  "message": "Approved for read-only database access"
}
```

**Streaming Response (if approved):**
```json
{"type": "approval_accepted", "session_id": "abc123", "status": "approved"}
{"type": "text", "text": "Proceeding with diagnosis..."}
{"type": "diagnosis_complete", "session_id": "abc123", "status": "completed"}
```

### GET /status/{session_id}

Get the current status of a diagnostic session.

**Response:**
```json
{
  "session_id": "abc123",
  "status": "waiting_for_approval",
  "phase": "waiting_for_approval",
  "created_at": "2024-01-15T10:30:00Z",
  "analysis": "## Incident Classification\n...",
  "approval_prompt": "To proceed with diagnosis, I need access to..."
}
```

### GET /sessions

List all diagnostic sessions.

### DELETE /sessions/{session_id}

Delete a session and clean up resources.

### GET /health

Health check endpoint.

## Workflow

1. **User describes problem** in Cursor or via API
2. **Orchestrator Agent analyzes** the incident and identifies:
   - Type of incident (database, network, cloud, etc.)
   - Potential root causes
   - Required credentials for investigation (as `op://` references)
3. **Agent requests approval** using `ask_user_for_input` (or, when 1Password Connect is configured and `OP_CONNECT_AUTO_APPROVE=1`, the flow auto-resumes)
4. **User approves/denies** via API or dashboard (or skip when Connect auto-approves)
5. **If approved**, agent proceeds: when Connect is configured it calls `get_secret(op_ref)` to retrieve credentials, then continues diagnosis
6. **Results returned** to the user

## Testing

```bash
# Health check
curl https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/health

# Start diagnosis (with streaming)
curl -X POST https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/diagnose \
  -H "Content-Type: application/json" \
  -d '{"problem": "Database connection timeout", "environment": "prod"}'

# Check status
curl https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/status/{session_id}

# Approve credential access
curl -X POST https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/approve/{session_id} \
  -H "Content-Type: application/json" \
  -d '{"approved": true}'
```

## Project Structure

```
sre-diagnose/
├── autonomy.yaml              # Zone configuration
├── secrets.example.yaml       # Example for OP_CONNECT_* (optional)
├── README.md                  # This file
├── .cursor/
│   ├── hooks.json             # Cursor hooks configuration
│   └── hooks/
│       ├── session-init.sh    # Session initialization hook
│       ├── sre-diagnose.sh    # Diagnose command interceptor
│       └── audit.sh           # Audit logging hook
└── images/
    └── main/
        ├── Dockerfile         # Container image
        ├── main.py            # FastAPI server + agents
        ├── onepassword_connect.py  # 1Password Connect client (op:// resolution)
        ├── requirements.txt   # Python deps (requests for Connect)
        └── index.html         # Status dashboard
```

## Troubleshooting

### Docker build fails: "content digest not found" / DOCKER_BUILDKIT=0

The autonomy CLI runs `docker build` with `DOCKER_BUILDKIT=0` (legacy builder), which can fail with `failed to export image: NotFound: content digest sha256:... not found` when building for `--platform linux/amd64`.

**Workaround – force BuildKit via a wrapper (from the `sre-diagnose` directory):**

```bash
chmod +x docker-buildkit-wrapper.sh
ln -sf docker-buildkit-wrapper.sh docker
PATH="$(pwd):$PATH" autonomy zone deploy
```

This makes the CLI invoke a wrapper that sets `DOCKER_BUILDKIT=1` before calling the real `docker`, so the build uses BuildKit and the digest error goes away.

**Long-term:** Ask Autonomy to enable BuildKit for zone deploy (e.g. support@autonomy.computer), or if you build the autonomy CLI from source, change the code that runs `docker build` to stop setting `DOCKER_BUILDKIT=0`.

### Hooks not working

1. Ensure hooks are in the correct location:
   - Project: `<project>/.cursor/hooks.json`
   - User: `~/.cursor/hooks.json`

2. Check scripts are executable:
   ```bash
   chmod +x .cursor/hooks/*.sh
   ```

3. Restart Cursor to reload hooks

4. Check the Hooks output channel in Cursor (View → Output → Hooks)

### API not responding

1. Check zone status:
   ```bash
   autonomy zone status
   ```

2. Check health endpoint:
   ```bash
   curl https://a9eb812238f753132652ae09963a05e9-srediag.cluster.autonomy.computer/health
   ```

3. Redeploy if needed:
   ```bash
   autonomy zone deploy
   ```

## References

- [Autonomy Documentation](https://autonomy.computer/docs)
- [Cursor Hooks Documentation](https://cursor.com/docs/agent/hooks.md)
- [Architecture Document](../../.scratch/sre-incident-diagnosis/ARCHITECTURE.md)
- [Implementation Plan](../../.scratch/sre-incident-diagnosis/IMPLEMENTATION_PLAN.md)