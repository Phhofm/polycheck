"""sonarless — SonarQube analysis via Docker (no server setup required).

Runs a local SonarQube instance in Docker, scans the repo, and queries
the SonarQube API for per-file issues. Covers 30+ languages (bugs,
vulnerabilities, code smells, security hotspots).

Requires Docker to be installed. Skips when Docker is absent, and says
so: the not-applicable row carries the reason (Docker) and the manual
install hint instead of an empty message.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool

# SonarQube severity → polycheck severity
# SonarQube runs analyses asynchronously (Compute Engine) — poll for
# the fresh lastAnalysis instead of checking once.
_CE_POLL_INTERVAL_S = 5.0
_CE_POLL_TIMEOUT_S = 300.0

_SEVERITY_MAP = {
    "BLOCKER": Severity.CRITICAL,
    "CRITICAL": Severity.HIGH,
    "MAJOR": Severity.MEDIUM,
    "MINOR": Severity.LOW,
    "INFO": Severity.INFO,
}

# SonarQube issue type → polycheck category
_TYPE_MAP = {
    "BUG": Category.SECURITY,
    "VULNERABILITY": Category.SECURITY,
    "SECURITY_HOTSPOT": Category.SECURITY,
    "CODE_SMELL": Category.LINT,
}

# SonarQube issue type → human-readable label for the rule field
_TYPE_LABEL = {
    "BUG": "sonar:bug",
    "VULNERABILITY": "sonar:vulnerability",
    "SECURITY_HOTSPOT": "sonar:hotspot",
    "CODE_SMELL": "sonar:smell",
}

SONAR_PORT = 9234
SONAR_USER = "admin"
SONAR_PASS = "Son@rless123"
SONARLESS_INSTALL_URL = "https://raw.githubusercontent.com/gitricko/sonarless/main/install.sh"

_SONAR_PROPERTIES = "sonar-project.properties"



class SonarlessTool(Tool):
    name = "sonarless"
    category = Category.SECURITY
    languages = ["*"]
    universal = True
    installer = "github:gitricko/sonarless"

    @property
    def binary(self) -> str:
        """The sonarless CLI: PATH first, then the installer's
        well-known target ``~/.sonarless/sonarless``.

        The install script does not promise a PATH entry (live test
        2026-11-27: an installed sonarless was reported missing for
        months because only ``shutil.which`` was probed — Docker was
        healthy the whole time, the CLI was simply unreachable by
        name)."""
        on_path = shutil.which(self.name)
        if on_path:
            return on_path
        home_launcher = Path.home() / ".sonarless" / self.name
        if home_launcher.is_file() and os.access(home_launcher, os.X_OK):
            return str(home_launcher)
        return self.name

    def is_installed(self) -> bool:
        """PATH lookup plus the installer's well-known target — the
        base class only probes ``which(self.binary)``, which the global
        ``shutil.which`` makes redundant here."""
        if shutil.which(self.name):
            return True
        home_launcher = Path.home() / ".sonarless" / self.name
        return home_launcher.is_file() and os.access(home_launcher, os.X_OK)

    def is_applicable(self, repo: Path) -> bool:
        # Always applicable — SonarQube covers every language.
        # But skip if Docker is not available.
        if not _docker_available():
            return False
        return True

    def not_applicable_reason(self, repo: Path) -> str | None:
        """Docker-down must not read as 'not relevant': the run table
        renders this verbatim next to the not-applicable status (the
        base default is None → empty message, the silent-skip class the
        0.3.7 lesson built the hook for)."""
        if _docker_available():
            return None
        return (
            "Docker is not running or not installed — the SonarQube deep "
            f"analysis needs it (start Docker; manual install: {self.install_hint()})"
        )

    def install_hint(self) -> str:
        return f"curl -sSL {SONARLESS_INSTALL_URL} | bash"

    def can_auto_install(self) -> bool:
        # Removed on purpose: installing by piping a remote script into
        # bash from inside a tool is a supply-chain risk. The hint stays;
        # the user runs it consciously.
        return False

    def install(self) -> tuple[bool, str]:
        """Decline automatic installation with the manual command."""
        if self.is_installed():
            return True, "sonarless is already installed"
        return False, (
            f"no automatic installer for sonarless (manual install recommended); "
            f"run: {self.install_hint()} — Docker is required afterwards"
        )

    def run(self, repo: Path) -> list[Finding]:
        """Scan and query issues — raising instead of reporting clean.

        Live test #7: sonarless printed "SonarQube scanning failed!"
        and exited 0; live test #9: the analysisDate upload signal
        raced the Compute Engine. Both are handled in the step methods
        below; run() is just the pipeline.
        """
        scan_started = datetime.now(timezone.utc)
        created = self._ensure_scanner_properties(repo)
        hidden = False
        try:
            if created:
                hidden = self._hide_properties_from_git(repo)
            self._run_scanner(repo)
        finally:
            if hidden:
                self._unhide_properties_from_git(repo)
            if created:
                (repo / _SONAR_PROPERTIES).unlink(missing_ok=True)
        self._await_analysis(repo.name, scan_started)
        findings = self._query_issues(repo.name)
        # The server is disposable infrastructure: after the issues are
        # fetched the project is deleted, so the embedded ES never
        # accumulates indexes across scans (the ES failures under
        # repeated big scans, live 2026-12-02). Cleanup failure is
        # non-fatal — the findings are already local.
        try:
            import requests as _requests
            from requests.auth import HTTPBasicAuth

            _requests.delete(
                f"http://localhost:{SONAR_PORT}/api/projects/delete",
                params={"project": repo.name},
                auth=HTTPBasicAuth(SONAR_USER, SONAR_PASS),
                timeout=30,
            ).raise_for_status()
        except _requests.RequestException as exc:
            self._last_warning = (
                f"sonarless: the scan project '{repo.name}' could not be "
                f"cleaned up: {exc}"
            )
        return findings

    def _ensure_scanner_properties(self, repo: Path) -> bool:
        """Write the default sonar-project.properties when the repo has
        none — the Java analyzer aborts on Capacitor's uncompiled .java
        files otherwise (live test #7). True when WE created it, so
        run() removes it afterwards."""
        props_path = repo / _SONAR_PROPERTIES
        if props_path.exists():
            return False
        props_path.write_text(
            "sonar.exclusions="
            "**/node_modules/**,**/dist/**,**/build/**,"
            "**/android/**,**/ios/**\n"
            "sonar.sourceEncoding=UTF-8\n",
            encoding="utf-8",
        )
        return True

    _PROPS_NAME = _SONAR_PROPERTIES

    def _hide_properties_from_git(self, repo: Path) -> bool:
        """Keep OUR properties file out of git for the scan window.

        0.3.41 field finding: the file sits in the repo root for the
        whole scanner run and a `git add -A` on the scanned repo picked
        it up mid-scan. The scanner reads the file from the repo root
        by contract (sonarless fixes SONAR_SCANNER_OPTS itself and
        mounts only the git root, so there is no outside-repo location)
        — the local-only `.git/info/exclude` entry is the one place git
        will not commit, status, or ls-files. True when we appended the
        entry; False without a .git dir or when the entry already
        exists (then nothing of ours is in the file and removal must
        not touch the user's line).
        """
        git_dir = repo / ".git"
        if not git_dir.is_dir():
            return False
        exclude_path = git_dir / "info" / "exclude"
        try:
            lines = (
                exclude_path.read_text(encoding="utf-8").splitlines()
                if exclude_path.exists()
                else []
            )
        except OSError:
            return False
        if self._PROPS_NAME in lines:
            return False
        try:
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            exclude_path.write_text(
                "\n".join([*lines, self._PROPS_NAME]) + "\n",
                encoding="utf-8",
            )
        except OSError:
            return False
        return True

    def _unhide_properties_from_git(self, repo: Path) -> None:
        """Remove exactly the entry _hide_properties_from_git appended."""
        exclude_path = repo / ".git" / "info" / "exclude"
        try:
            lines = exclude_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        kept = [line for line in lines if line != self._PROPS_NAME]
        if kept == lines:
            return
        try:
            exclude_path.write_text(
                ("\n".join(kept) + "\n") if kept else "",
                encoding="utf-8",
            )
        except OSError:
            return

    def _run_scanner(self, repo: Path) -> None:
        """sonarless scan; raises on rc != 0 or the "scanning failed"
        marker (live test #7: the CLI exits 0 on scanner aborts)."""
        try:
            result = subprocess.run(
                [self.binary, "scan"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=600,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            raise RuntimeError(f"sonarless scan failed to run: {exc}") from exc
        combined = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0 or "scanning failed" in combined.lower():
            detail = combined.strip()[:200] or f"exit {result.returncode}"
            raise RuntimeError(f"sonarless scan failed: {detail}")

    def _await_analysis(self, project_name: str, scan_started: datetime) -> None:
        """Poll the Compute Engine task until our scan's analysis is
        SUCCESS. The project's analysisDate is NOT a completion signal —
        it updates at scanner-upload, before CE processing finishes
        (live test #9: analysisDate fresh +2 min, CE SUCCESS 39 s
        later, the issues query in that window returned 0)."""
        deadline = datetime.now(timezone.utc) + timedelta(
            seconds=_CE_POLL_TIMEOUT_S
        )
        task: dict | None = None
        while datetime.now(timezone.utc) < deadline:
            task = self._ce_task(project_name)
            if (
                task is not None
                and self._task_is_ours(task, scan_started)
                and self._task_finished(task, project_name)
            ):
                return
            time.sleep(_CE_POLL_INTERVAL_S)
        state = "no analysis landed" if task is None else (
            f"only a pre-scan task ({task.get('status')}, submitted "
            f"{task.get('submittedAt', '?')})"
        )
        raise RuntimeError(
            "sonarless scan reported success but the SonarQube "
            f"analysis did not complete within {_CE_POLL_TIMEOUT_S}s "
            f"(project '{project_name}': {state}) — inspect the scan "
            "output above the API call"
        )

    @staticmethod
    def _task_is_ours(task: dict, scan_started: datetime) -> bool:
        """The task's submittedAt must be at/after our scan start
        (5 min slack for clock skew). Unparseable timestamps count as
        ours — never silently wait out the deadline on them."""
        submitted = str(task.get("submittedAt", ""))
        try:
            ts = datetime.fromisoformat(submitted.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        return ts >= scan_started - timedelta(minutes=5)

    @staticmethod
    def _task_finished(task: dict, project_name: str) -> bool:
        """True on SUCCESS; raise on FAILED/CANCELED; False while pending."""
        status = task.get("status")
        if status == "SUCCESS":
            return True
        if status in ("FAILED", "CANCELED"):
            detail = str(
                task.get("errorMessage") or task.get("status") or "unknown"
            )
            raise RuntimeError(
                "sonarless: the SonarQube analysis task "
                f"{task.get('status')} for project '{project_name}': {detail}"
            )
        return False

    def _ce_task(self, project_name: str) -> dict | None:
        """The latest Compute Engine REPORT task for the project.

        Field verified against SonarQube Community Build 26.4: the task
        carries status/submittedAt/errorMessage, and SUCCESS means the
        issues are indexed and searchable.
        """
        import requests
        from requests.auth import HTTPBasicAuth

        try:
            resp = requests.get(
                f"http://localhost:{SONAR_PORT}/api/ce/activity",
                params={"component": project_name, "type": "REPORT", "ps": "1"},
                auth=HTTPBasicAuth(SONAR_USER, SONAR_PASS),
                timeout=30,
            )
            resp.raise_for_status()
            tasks = resp.json().get("tasks", [])
            return tasks[0] if tasks else None
        except (requests.RequestException, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"sonarless: could not read the Compute Engine task "
                f"state from the SonarQube API: {exc}"
            ) from exc

    def _query_issues(self, project_name: str) -> list[Finding]:
        """Query the SonarQube REST API for per-file issues."""
        import requests
        from requests.auth import HTTPBasicAuth

        url = f"http://localhost:{SONAR_PORT}/api/issues/search"  # nosemgrep
        findings: list[Finding] = []
        page = 1
        max_pages = 20  # ponytail: 20 x 500 issues; a repo hitting this should tune its SonarQube rules
        total = None
        try:
            while page <= max_pages:
                resp = requests.get(
                    url,
                    params={
                        "componentKeys": project_name,
                        "resolved": "false",
                        "ps": "500",
                        "p": str(page),
                    },
                    auth=HTTPBasicAuth(SONAR_USER, SONAR_PASS),
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()
                issues = data.get("issues", [])
                findings.extend(self._parse_issue(i) for i in issues)
                total = data.get("total", len(findings))
                if not issues or len(findings) >= total:
                    break
                page += 1
        except (requests.RequestException, json.JSONDecodeError) as exc:
            raise RuntimeError(f"sonarless: issues API failed: {exc}") from exc

        return findings

    def _parse_issue(self, issue: dict) -> Finding:
        """Parse a single SonarQube issue into a Finding."""
        severity_str = issue.get("severity", "INFO")
        severity = _SEVERITY_MAP.get(severity_str, Severity.INFO)
        issue_type = issue.get("type", "CODE_SMELL")
        category = _TYPE_MAP.get(issue_type, Category.LINT)

        component = issue.get("component", "")
        file_path = component.split(":", 1)[1] if ":" in component else component

        line = issue.get("line")
        if line is not None:
            try:
                line = int(line)
            except (ValueError, TypeError):
                line = None

        rule_key = issue.get("rule", "")
        type_label = _TYPE_LABEL.get(issue_type, "sonar:issue")
        rule = f"{type_label}:{rule_key}" if rule_key else type_label

        message = issue.get("message", "").strip().split("\n")[0]

        return Finding(
            tool=self.name,
            rule=rule,
            severity=severity,
            category=category,
            message=message,
            file=file_path,
            line=line,
            fixable=False,
            doc_url=f"https://rules.sonarsource.com/{issue_type.lower()}/RSPEC-{rule_key.split(':')[0]}/" if rule_key else None,
            raw=issue,
        )

    def fix_command(self, repo: Path) -> str | None:
        return None  # SonarQube issues require manual fixes


def _docker_available() -> bool:
    """Check if Docker is installed and accessible."""
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=5,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False
