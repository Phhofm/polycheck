"""Checksum-verified installs from GitHub release assets.

The consent class this module serves: a release download is
package-manager-equivalent ONLY when its published checksum verifies.
So the rule is **verified or refused** — if a release publishes a
checksum file, the binary is fetched, hashed, compared, and only then
installed to ``~/.local/bin``; if it does not, the install is refused
with the manual path instead of shipping an unverified binary. That is
the design decision behind removing unverified GitHub-release installs
(can_auto_install docstring, tools.base) — this module is the
checksum-gated way back in.

v1 is Linux-only for the adapters that use it (hadolint, actionlint):
their macOS names differ per release and brew covers macOS; refusals
say so explicitly rather than guessing asset names.
"""
from __future__ import annotations

import hashlib
import io
import platform
import shutil
import tarfile
from pathlib import Path

import requests

_GITHUB_API = "https://api.github.com"
_DEFAULT_TIMEOUT = 120


def _linux_slug() -> tuple[str, str]:
    """(arch-slug, machine) for the running interpreter, Linux-only."""
    machine = platform.machine().lower()
    return machine, machine


def linux_arch_known(arch_map: dict[str, str] | None = None) -> bool:
    """True on Linux when the machine arch is in ``arch_map`` (or the
    default map) — the can_auto_install gate of the release adapters."""
    if platform.system() != "Linux":
        return False
    return platform.machine().lower() in (
        arch_map or {"x86_64": "amd64", "aarch64": "arm64"}
    )


def release_install(
    repo_slug: str,
    asset_template: str,
    checksum_template: str | None,
    binary_name: str,
    arch_map: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Shared adapter install flow for the GitHub-release adapters
    (hadolint, actionlint, gitleaks): the already-installed short-circuit,
    the Linux/known-arch guard with the manual hint, then the verified
    download into ``~/.local/bin``."""
    if shutil.which(binary_name):
        return True, f"{binary_name} is already installed"
    arch = (
        (arch_map or {"x86_64": "amd64", "aarch64": "arm64"}).get(
            platform.machine().lower()
        )
        if platform.system() == "Linux"
        else None
    )
    if arch is None:
        return False, (
            "no verified GitHub-release install for this platform - "
            f"install manually: brew install {binary_name} (macOS) or fetch "
            f"a binary from https://github.com/{repo_slug}/releases"
        )
    return install_github_release(
        repo_slug,
        asset_template,
        checksum_template,
        binary_name,
        Path.home() / ".local" / "bin",
        arch_map=arch_map,
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checksum_matches(checksum_bytes: bytes, asset_name: str, digest: str) -> bool:
    """Parse a `sha256sum`-style file (hex, space(s), filename)."""
    for line in checksum_bytes.decode("utf-8", errors="replace").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip().lstrip("*") == asset_name:
            return parts[0].strip().lower() == digest
    return False


def _extract_binary_from_archive(
    payload: bytes, asset_name: str, binary_name: str,
) -> tuple[bytes, str | None]:
    """Extract binary_name from a tar archive; (b"", message) on
    failure, (payload, None) when the asset is not an archive."""
    if not asset_name.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        return payload, None
    try:
        with tarfile.open(fileobj=io.BytesIO(payload)) as tf:
            member = next(
                (m for m in tf.getmembers() if Path(m.name).name == binary_name),
                None,
            )
            if member is None:
                return b"", (
                    f"{binary_name}: archive '{asset_name}' has no "
                    f"'{binary_name}' entry"
                )
            stream = tf.extractfile(member)
            if stream is None:
                return b"", (
                    f"{binary_name}: archive entry '{binary_name}' is "
                    "not a regular file"
                )
            return stream.read(), None
    except tarfile.TarError as exc:
        return b"", f"{binary_name}: archive extraction failed: {exc}"


def _fetch_checksum_bytes(
    checksum_template: str | None,
    fmt: dict[str, str],
    assets: dict[str, str],
    binary_name: str,
    timeout: int,
) -> tuple[bytes | None, str | None, str | None]:
    """Download the checksum sidecar when the release publishes one;
    (None, None, None) otherwise — the caller refuses unverified
    installs. Returns (bytes, name, error): network failures return
    (None, name, message) to keep the (success, message) contract."""
    if not checksum_template:
        return None, None, None
    checksum_name = checksum_template.format(**fmt)
    checksum_url = assets.get(checksum_name)
    if not checksum_url:
        return None, checksum_name, None
    try:
        resp = requests.get(checksum_url, timeout=timeout)
        resp.raise_for_status()
        return resp.content, checksum_name, None
    except requests.RequestException as exc:
        return None, checksum_name, f"{binary_name}: checksum download failed: {exc}"


def install_github_release(
    owner_repo: str,
    asset_template: str,
    checksum_template: str | None,
    binary_name: str,
    bin_dir: Path,
    timeout: int = _DEFAULT_TIMEOUT,
    arch_map: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Download, checksum-verify, and install one release binary.

    ``asset_template`` / ``checksum_template`` may contain ``{version}``
    (tag without leading ``v``) and ``{arch}`` (amd64/arm64). Returns
    ``(success, message)`` — the message is LLM-readable either way.
    """
    if platform.system() != "Linux":
        machine = platform.machine().lower()
        return False, (
            f"{binary_name}: verified GitHub-release install is Linux-only "
            f"in v1 (this is {platform.system()} {machine}) - install "
            "manually via your package manager (brew/scoop) or the "
            "project's releases page"
        )

    _, machine = _linux_slug()
    # Per-tool arch naming: gitleaks says x64, actionlint says amd64 -
    # callers that need a different mapping pass their own.
    arch = (arch_map or {"x86_64": "amd64", "aarch64": "arm64"}).get(machine, machine)
    downloaded = _download_verified(
        owner_repo, asset_template, checksum_template, binary_name, arch, timeout
    )
    if isinstance(downloaded, str):
        return False, downloaded

    payload, asset_name, checksum_bytes, tag = downloaded
    binary, extract_error = _extract_binary_from_archive(
        payload, asset_name, binary_name
    )
    if extract_error:
        return False, extract_error

    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / binary_name
    target.write_bytes(binary)
    target.chmod(0o755)
    note = "sha256 verified" if checksum_bytes is not None else "unverified"
    return True, f"{binary_name} {tag} installed to {target} ({note})"


def _release_assets(
    owner_repo: str, timeout: int,
) -> tuple[dict, str] | str:
    """(assets-by-name, tag) for the latest release; an error message on
    lookup failure."""
    try:
        release = requests.get(
            f"{_GITHUB_API}/repos/{owner_repo}/releases/latest",
            timeout=timeout,
        )
        release.raise_for_status()
        data = release.json()
    except requests.RequestException as exc:
        return f"release lookup failed: {exc}"
    assets = {
        a["name"]: a["browser_download_url"] for a in data.get("assets", [])
    }
    return assets, str(data.get("tag_name", "")).lstrip("v")


def _download_verified(
    owner_repo: str,
    asset_template: str,
    checksum_template: str | None,
    binary_name: str,
    arch: str,
    timeout: int,
) -> tuple[bytes, str, bytes | None, str] | str:
    """Fetch the release asset and enforce the verified-or-refused rule.
    Returns (payload, asset_name, checksum_bytes, tag) or an error
    message."""
    looked_up = _release_assets(owner_repo, timeout)
    if isinstance(looked_up, str):
        return f"{binary_name}: {looked_up}"
    assets, tag = looked_up

    fmt = {"version": tag, "arch": arch, "os": "linux"}
    asset_name = asset_template.format(**fmt)
    asset_url = assets.get(asset_name)
    if not asset_url:
        return (
            f"{binary_name}: no release asset '{asset_name}' in {tag} "
            f"(available: {', '.join(sorted(assets))[:200]})"
        )

    checksum_bytes, checksum_name, checksum_error = _fetch_checksum_bytes(
        checksum_template, fmt, assets, binary_name, timeout
    )
    if checksum_error:
        return checksum_error

    try:
        asset_resp = requests.get(asset_url, timeout=timeout)
        asset_resp.raise_for_status()
        payload = asset_resp.content
    except requests.RequestException as exc:
        return f"{binary_name}: asset download failed: {exc}"

    verified = _verify_payload(
        payload, checksum_bytes, checksum_name, asset_name, asset_url,
        tag, binary_name,
    )
    if isinstance(verified, str):
        return verified
    return payload, asset_name, checksum_bytes, tag


def _verify_payload(
    payload: bytes,
    checksum_bytes: bytes | None,
    checksum_name: str | None,
    asset_name: str,
    asset_url: str,
    tag: str,
    binary_name: str,
) -> bool | str:
    """True when the payload is verified; an error message when refused."""
    if checksum_bytes is None:
        return (
            f"{binary_name}: {tag} publishes no checksum for '{asset_name}' "
            "- refusing to install an unverified binary; install manually "
            f"from {asset_url}"
        )
    if not _checksum_matches(checksum_bytes, asset_name, _sha256(payload)):
        return (
            f"{binary_name}: SHA-256 mismatch against {checksum_name} - "
            "refusing to install a possibly tampered binary"
        )
    return True
