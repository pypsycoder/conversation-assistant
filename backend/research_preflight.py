"""Shared preflight for synthetic experiments. No credentials or network here."""
import hashlib
import json
import re
from pathlib import Path

from backend.three_sections import validate_link_source
from backend.validation import loads

MODEL = "GigaChat-3-Ultra"
REVISION = MODEL + ":32.9.16.9"


def frozen_json(path, hashes):
    path = Path(path).resolve()
    data = path.read_bytes()
    fingerprint = hashlib.sha256(data).hexdigest()
    if hashes.setdefault(str(path), fingerprint) != fingerprint:
        raise ValueError("Frozen input changed during preflight")
    return loads(data.decode("utf-8-sig"))


def prepare_cases(corpus, split):
    """Bind the actual in-memory dispatch data to the bytes checked before OAuth."""
    hashes = {}
    manifest = frozen_json(corpus / "manifest.json", hashes)
    if manifest.get("synthetic") is not True:
        raise ValueError("Explicitly synthetic corpus required")
    if split not in (None, "diagnostic", "validation"):
        raise ValueError("Unsupported or reserved split")
    selected = []
    names = set()
    for case in manifest["cases"]:
        group = case.get("split", "diagnostic")
        if group not in ("diagnostic", "validation") or split not in (None, group):
            continue
        name = case["id"]
        if (not isinstance(name, str) or not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", name)
                or name.casefold() in names or Path(name).is_reserved()):
            raise ValueError("Unsafe or duplicate case id")
        names.add(name.casefold())
        source = frozen_json(corpus / case["source"], hashes)
        if source.get("synthetic") is not True:
            raise ValueError("Explicitly synthetic source required")
        validate_link_source(source)
        gold = (corpus / case["gold"]).resolve()
        hashes[str(gold)] = hashlib.sha256(gold.read_bytes()).hexdigest()
        selected.append((case, source))
    if not selected:
        raise ValueError("No eligible cases")
    return selected, hashes


def token_reserve(data, prompt, schema):
    # Conservative UTF-8 byte budget, including the schema and message envelope.
    request = dict(model=MODEL, temperature=0.001, max_tokens=3000, stream=False,
                   messages=[dict(role="system", content=prompt),
                             dict(role="user", content=json.dumps(data, ensure_ascii=False))],
                   response_format=dict(type="json_schema", schema=schema, strict=True))
    return len(json.dumps(request, ensure_ascii=False).encode("utf-8")) + request["max_tokens"]


def verified_usage(usage):
    total = usage.get("total_tokens")
    if type(total) is not int or total <= 0:
        raise RuntimeError("Unknown token usage")
    if "prompt_tokens" in usage or "completion_tokens" in usage:
        parts = [usage.get(k) for k in ("prompt_tokens", "completion_tokens")]
        if any(type(n) is not int or n < 0 for n in parts) or sum(parts) != total:
            raise RuntimeError("Inconsistent token usage")
    return total


def reject_pending(directory, corpus, selected, hashes):
    """Check under the project lock. Never resend an unresolved source."""
    selected_hashes = set()
    for case, _ in selected:
        path = (corpus / case["source"]).resolve()
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[str(path)]:
            raise RuntimeError("Source changed during preflight")
        lf = data.replace(b"\r\n", b"\n")
        selected_hashes.update(hashlib.sha256(blob).hexdigest() for blob in (lf, lf.replace(b"\n", b"\r\n"), data))
    for path in directory.rglob("attempt.json"):
        response = path.with_name("response.json")
        if response.is_file() and response.stat().st_size:
            continue
        attempt = loads(path.read_text(encoding="utf-8-sig"))
        if attempt.get("receipt") == "pending" and attempt.get("source_sha256") in selected_hashes:
            raise RuntimeError("Prior attempt has no receipt. Manual reconciliation required")
