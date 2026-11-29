"""The optional Docker route: the image gets `.env.example` and never a real `.env`, the build
context leaves out secrets and private files, and compose reads the key only at run time."""

import re

from support.workspace import REPO

DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = (REPO / ".dockerignore").read_text(encoding="utf-8")
COMPOSE = (REPO / "docker-compose.yml").read_text(encoding="utf-8")


def ignore_patterns() -> set[str]:
    lines = (line.strip() for line in DOCKERIGNORE.splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def test_the_dockerfile_pins_python_312_and_an_exact_uv():
    assert re.search(r"^FROM python:3\.12[.-]", DOCKERFILE, re.M)
    assert re.search(r"ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+ ", DOCKERFILE)
    assert "uv sync --frozen" in DOCKERFILE


def test_the_dockerfile_copies_only_the_env_example():
    for line in DOCKERFILE.splitlines():
        if re.match(r"\s*(COPY|ADD|RUN)\b", line) and ".env" in line:
            assert re.search(r"\.env\.example\b", line), line
            assert not re.search(r"(COPY|ADD)\s+\.env\s", line), line
    assert "cp .env.example .env" in DOCKERFILE


def test_the_dockerignore_leaves_out_secrets_and_private_files():
    patterns = ignore_patterns()
    assert patterns & {".env", "**/.env"}
    assert "**/.*" in patterns
    assert "!.env.example" in patterns
    for name in (".git", "archive", "traces/*", "!traces/examples"):
        assert name in patterns, name


def test_compose_reads_the_key_only_from_the_local_env_file_and_defaults_to_the_stub():
    assert re.search(r"env_file:\s*\n\s*- path: \.env\n\s*required: false", COMPOSE)
    assert "MODEL_API_KEY=" not in COMPOSE
    assert "${HANDOVER_MODEL:-stub}" in COMPOSE
    assert '"127.0.0.1:8730:8730"' in COMPOSE
    assert "/app/.env" not in COMPOSE
