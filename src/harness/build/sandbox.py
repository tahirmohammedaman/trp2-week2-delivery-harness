"""Podman sandboxes. The builder's test runs see ONLY the product repo; the gate container sees
the product repo (read-only) and the checks. Neither has network access."""

from __future__ import annotations

import asyncio
import os
import shlex
from pathlib import Path

from ..config import settings

IMAGE = os.environ.get("HARNESS_SANDBOX_IMAGE", "docker.io/library/python:3.12-slim")


def _podman() -> list[str]:
    if Path("/run/.toolboxenv").exists():  # inside a toolbox: podman lives on the host
        return ["flatpak-spawn", "--host", "podman"]
    return ["podman"]


async def run_container(mounts: list[tuple[Path, str, str]], cmd: list[str], *, timeout_s: float = 180,
                        evidence: Path | None = None, workdir: str = "/work") -> tuple[int, str, str]:
    """mounts: (host_path, container_path, mode 'ro'|'rw'). Returns (exit code, output, command line)."""
    args = _podman() + ["run", "--rm", "--network=none", "--pids-limit=256", "--memory=1g",
                        "-e", "PYTHONDONTWRITEBYTECODE=1", "-w", workdir]
    for host, cont, mode in mounts:
        args += ["-v", f"{host}:{cont}:{mode},z"]
    args += [IMAGE] + cmd
    line = " ".join(shlex.quote(a) for a in args)
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        with evidence.open("a") as f:
            f.write(line + "\n")
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "timeout", line
    return proc.returncode or 0, out.decode(errors="replace")[-20000:], line
