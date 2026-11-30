#!/usr/bin/env python3
from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENSITIVE_NAME = re.compile(r"(?:secret|token|password|passwd|api[_-]?key|private[_-]?key)", re.I)
SENSITIVE_PATHS = [
    re.compile(r"(^|/)\.env$", re.I),
    re.compile(r"(^|/)local_secrets\.json$", re.I),
    re.compile(r"(^|/)(?:credentials|service[-_]?account).*\.json$", re.I),
    re.compile(r"(^|/)id_(?:rsa|dsa|ecdsa|ed25519)(?:\.|$)", re.I),
    re.compile(r"\.(?:pem|p12|pfx|key)$", re.I),
]
HIGH_CONFIDENCE = [
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
]
PLACEHOLDERS = ("example", "placeholder", "changeme", "replace_me", "dummy", "test_secret", "your_")


def git_files() -> list[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def is_placeholder(value: str) -> bool:
    low = value.lower()
    return (
        any(word in low for word in PLACEHOLDERS)
        or value.startswith("${")
        or value.startswith("<")
        or value.startswith("http://")
        or value.startswith("https://")
    )


def local_fingerprints() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    env = ROOT / ".env"
    if env.is_file():
        for raw in env.read_text(errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            if SENSITIVE_NAME.search(key) and len(value) >= 20 and len(set(value)) >= 16:
                out.append((key.strip(), value))
    secrets = ROOT / "configs" / "local_secrets.json"
    if secrets.is_file():
        try:
            data = json.loads(secrets.read_text())
        except Exception:
            data = {}
        if isinstance(data, dict):
            for key, value in data.items():
                key = str(key)
                if isinstance(value, str) and len(value) >= 20 and len(set(value)) >= 16 and (
                    SENSITIVE_NAME.search(key) or key.upper().endswith("_ID")
                ):
                    out.append((key, value))
    return out


def target_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        names: list[str] = []
        for item in node.elts:
            names.extend(target_names(item))
        return names
    return []


def python_hardcoded_secrets(text: str) -> list[int]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                names = [n for t in targets for n in target_names(t)]
                if any(SENSITIVE_NAME.search(n) for n in names) and len(value.value) >= 20 and not is_placeholder(value.value):
                    lines.add(node.lineno)
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and SENSITIVE_NAME.search(key.value):
                    if isinstance(value, ast.Constant) and isinstance(value.value, str) and len(value.value) >= 20 and not is_placeholder(value.value):
                        lines.add(getattr(value, "lineno", node.lineno))
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg and SENSITIVE_NAME.search(kw.arg) and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    if len(kw.value.value) >= 20 and not is_placeholder(kw.value.value):
                        lines.add(getattr(kw.value, "lineno", node.lineno))
            name = ""
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            if name in {"get", "getenv"} and len(node.args) >= 2:
                key, default = node.args[0], node.args[1]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and SENSITIVE_NAME.search(key.value):
                    if isinstance(default, ast.Constant) and isinstance(default.value, str) and len(default.value) >= 20 and not is_placeholder(default.value):
                        lines.add(getattr(default, "lineno", node.lineno))
    return sorted(lines)


def main() -> int:
    files = git_files()
    fingerprints = local_fingerprints()
    findings: set[str] = set()
    for rel in files:
        if any(pattern.search(rel) for pattern in SENSITIVE_PATHS):
            findings.add(f"sensitive_path: {rel}")
        path = ROOT / rel
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            text = path.read_text(errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        for name, pattern in HIGH_CONFIDENCE:
            if pattern.search(text):
                findings.add(f"{name}: {rel}")
        if path.suffix.lower() == ".py" and not rel.startswith(("tests/", "test/", "examples/")):
            for line in python_hardcoded_secrets(text):
                findings.add(f"hardcoded_sensitive_assignment: {rel}:{line}")
        for key, value in fingerprints:
            if value and value in text:
                findings.add(f"local_secret_fingerprint[{key}]: {rel}")
    if findings:
        print("Secret scan FAILED. Secret values are suppressed.")
        for finding in sorted(findings):
            print(f"- {finding}")
        return 1
    print(f"Secret scan passed: {len(files)} tracked files checked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
