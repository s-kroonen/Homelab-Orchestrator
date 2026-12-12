# syntax=docker/dockerfile:1.7

# ---------- builder ---------------------------------------------------------
# The base image is pinned to the digest of its multi-arch index (amd64 and arm64), so a rebuild
# never picks up a different image under the same tag; Dependabot proposes the next digest.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Copy metadata + source, install into a private venv.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic

# setuptools ships in the venv; versions before 78.1.1 have CVE-2025-47273 (path traversal).
# pip leaves the venv after the install: nothing runs it at runtime, and its vendored copy of
# setuptools (pip/_vendor/vendor.txt: setuptools 70.3.0) is what the image scan reports.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --upgrade pip "setuptools>=78.1.1" \
 && /opt/venv/bin/pip install . \
 && /opt/venv/bin/python -m pip uninstall -y pip

# ---------- runtime ---------------------------------------------------------
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# Deliberately minimal: no ansible, no openssh-client, no inventory, no keys.
# This container serves a web listener, so anything it can read sits in that
# blast radius. Work needing those credentials runs on the HOST, behind the host
# runner, and the container only gets a socket. See docs/host_runner.md.
# iputils-ping + iproute2: `kind: ping` probes and IP discovery's ARP read
# (`ip neigh`) when their transport is `local`. ICMP needs NET_RAW, which
# Docker grants by default (or ping_group_range) — see docs/service_ips.md.
# `apt-get upgrade` takes the Debian security fixes that are newer than the base image
# (scripts/check image fails on fixed HIGH/CRITICAL findings; docs/security-exceptions.md E-008).
# nosemgrep: opengrep.rules.open.dockerfile.best-practice.avoid-apt-get-upgrade
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends curl ca-certificates iputils-ping iproute2 \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1000 orchestrator \
 && useradd --system --uid 1000 --gid orchestrator --home-dir /app --shell /usr/sbin/nologin orchestrator \
 && mkdir -p /data /etc/orchestrator \
 && chown -R orchestrator:orchestrator /data /etc/orchestrator

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /build/alembic /app/alembic
COPY --from=builder /build/alembic.ini /app/alembic.ini

WORKDIR /app
USER orchestrator

EXPOSE 8080

# `|| exit 1` maps every curl failure to Docker's "unhealthy" code, which needs a shell (E-008).
# nosemgrep: opengrep.rules.open.dockerfile.best-practice.prefer-json-notation
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/healthz || exit 1

# Which commit this image was built from (the System page compares it with the
# newest one on GitHub). Passed by the publish workflow; "" for a local build.
ARG GIT_SHA=""
ENV ORCHESTRATOR_GIT_SHA=${GIT_SHA}

ENTRYPOINT ["orchestrator"]
