#!/usr/bin/env bash
# Wrapper that forces BuildKit when autonomy zone deploy runs "docker build".
# The autonomy CLI sets DOCKER_BUILDKIT=0, which triggers "content digest not found"
# with --platform linux/amd64. This script overrides to DOCKER_BUILDKIT=1.
#
# Usage (from sre-diagnose directory):
#   ln -sf docker-buildkit-wrapper.sh docker
#   PATH="$(pwd):$PATH" autonomy zone deploy
#
# Or in one line:
#   PATH="$(pwd):$PATH" bash -c 'ln -sf docker-buildkit-wrapper.sh docker 2>/dev/null; autonomy zone deploy'
if [[ "$1" == "build" ]]; then
  export DOCKER_BUILDKIT=1
fi
# Resolve real docker from system paths (avoid recursing into this wrapper)
REAL_DOCKER=$(PATH=/usr/local/bin:/usr/bin:/bin command -v docker 2>/dev/null || echo "")
if [[ -z "$REAL_DOCKER" ]]; then
  # Fallback for Docker Desktop on macOS
  REAL_DOCKER=/usr/local/bin/docker
fi
exec "$REAL_DOCKER" "$@"
