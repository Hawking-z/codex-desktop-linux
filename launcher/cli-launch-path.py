#!/usr/bin/env python3
"""Resolve a Codex CLI path to a canonical executable without running it."""

from __future__ import annotations

import os
from pathlib import Path
import hashlib
import json
import platform
import shutil
import stat
import sys
import tempfile


class LaunchPathError(RuntimeError):
    pass


def _require_private_directory(path: Path) -> None:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise LaunchPathError(f"Failed to inspect private CLI directory {path}: {error}") from error
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid():
        raise LaunchPathError(f"Private CLI path {path} is not an owned directory")
    if metadata.st_mode & 0o022:
        raise LaunchPathError(f"Private CLI directory {path} is writable by another user")


def _ensure_private_directory(path: Path) -> None:
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        _require_private_directory(path)
    except OSError as error:
        raise LaunchPathError(f"Failed to create private CLI directory {path}: {error}") from error
    try:
        path.chmod(0o700)
    except OSError as error:
        raise LaunchPathError(f"Failed to secure private CLI directory {path}: {error}") from error
    _require_private_directory(path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as error:
        raise LaunchPathError(f"Failed to hash Codex CLI payload {path}: {error}") from error
    return digest.hexdigest()


def _npm_native_cli(canonical_cli: Path) -> Path | None:
    if canonical_cli.name != "codex.js" or canonical_cli.parent.name != "bin":
        return None

    package_dir = canonical_cli.parent.parent
    package_json = package_dir / "package.json"
    try:
        package_metadata = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if package_metadata.get("name") != "@openai/codex":
        return None

    machine = platform.machine().lower()
    if machine == "x86_64":
        package_name = "codex-linux-x64"
        target_triple = "x86_64-unknown-linux-musl"
    elif machine in {"aarch64", "arm64"}:
        package_name = "codex-linux-arm64"
        target_triple = "aarch64-unknown-linux-musl"
    else:
        raise LaunchPathError(f"Unsupported Linux architecture for npm Codex CLI: {machine}")

    candidate = (
        package_dir
        / "node_modules"
        / "@openai"
        / package_name
        / "vendor"
        / target_triple
        / "bin"
        / "codex"
    )
    try:
        native_cli = candidate.resolve(strict=True)
        metadata = native_cli.stat()
    except OSError as error:
        raise LaunchPathError(f"Failed to resolve npm Codex native payload {candidate}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode) or not os.access(native_cli, os.X_OK):
        raise LaunchPathError(f"npm Codex native payload {native_cli} is not executable")
    return native_cli


def _private_native_cli(native_cli: Path) -> Path:
    raw_codex_home = os.environ.get("CODEX_HOME")
    codex_home = Path(raw_codex_home) if raw_codex_home else Path.home() / ".codex"
    try:
        codex_home = codex_home.resolve(strict=True)
    except OSError as error:
        raise LaunchPathError(f"Failed to resolve CODEX_HOME {codex_home}: {error}") from error
    _require_private_directory(codex_home)

    cache_root = codex_home / ".chrome-native-host"
    cache_cli_root = cache_root / "cli"
    _ensure_private_directory(cache_root)
    _ensure_private_directory(cache_cli_root)

    source_sha256 = _sha256(native_cli)
    version_dir = cache_cli_root / source_sha256
    _ensure_private_directory(version_dir)
    cached_cli = version_dir / "codex"
    try:
        cached_metadata = cached_cli.lstat()
    except FileNotFoundError:
        cached_metadata = None
    except OSError as error:
        raise LaunchPathError(f"Failed to inspect private Codex CLI {cached_cli}: {error}") from error
    if cached_metadata is not None:
        try:
            metadata = cached_cli.stat()
        except OSError as error:
            raise LaunchPathError(f"Failed to inspect private Codex CLI {cached_cli}: {error}") from error
        if (
            stat.S_ISREG(cached_metadata.st_mode)
            and stat.S_ISREG(metadata.st_mode)
            and metadata.st_uid == os.geteuid()
            and metadata.st_mode & 0o077 == 0
            and _sha256(cached_cli) == source_sha256
        ):
            return cached_cli
        raise LaunchPathError(f"Private Codex CLI cache entry is invalid: {cached_cli}")

    temporary_path: Path | None = None
    try:
        descriptor, raw_temporary_path = tempfile.mkstemp(prefix=".codex.tmp.", dir=version_dir)
        temporary_path = Path(raw_temporary_path)
        with os.fdopen(descriptor, "wb") as target, native_cli.open("rb") as source:
            shutil.copyfileobj(source, target, length=1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
        temporary_path.chmod(0o700)
        if _sha256(temporary_path) != source_sha256:
            raise LaunchPathError("npm Codex native payload changed while it was being isolated")
        temporary_path.replace(cached_cli)
        temporary_path = None
    except (OSError, LaunchPathError) as error:
        if isinstance(error, LaunchPathError):
            raise
        raise LaunchPathError(f"Failed to create private Codex CLI copy: {error}") from error
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass

    return cached_cli


def resolve_cli_launch_path(raw_path: str) -> Path:
    if os.sep not in raw_path:
        discovered = shutil.which(raw_path)
        if discovered is None:
            raise LaunchPathError(f"Codex CLI command {raw_path!r} was not found in PATH")
        selected_path = Path(discovered)
    else:
        selected_path = Path(raw_path)

    try:
        canonical_cli = selected_path.resolve(strict=True)
        metadata = canonical_cli.stat()
    except OSError as error:
        raise LaunchPathError(f"Failed to resolve Codex CLI path {selected_path}: {error}") from error

    if not stat.S_ISREG(metadata.st_mode) or not os.access(canonical_cli, os.X_OK):
        raise LaunchPathError(f"Selected Codex CLI target {canonical_cli} is not an executable file")
    native_cli = _npm_native_cli(canonical_cli)
    if native_cli is not None:
        return _private_native_cli(native_cli)
    return canonical_cli


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1]:
        print(f"usage: {Path(sys.argv[0]).name} CLI_PATH", file=sys.stderr)
        return 64
    try:
        print(resolve_cli_launch_path(sys.argv[1]))
    except (OSError, LaunchPathError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
