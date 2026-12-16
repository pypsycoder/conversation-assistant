"""One direct read-only GigaChat access check with bounded, non-secret diagnostics."""
import argparse
import re
import ssl
import time
from pathlib import Path
from backend.gigachat import GigaChatClient, SafeAPIError, AUTH_URL
from backend.nightly_research import save

ERROR_TYPES = {"SafeAPIError", "TimeoutError", "SSLError", "SSLCertVerificationError",
               "ValueError", "OSError", "URLError", "HTTPError"}
KNOWN_MODELS = {"GigaChat-3-Ultra", "GigaChat-3-Pro", "GigaChat-3-Lightning",
                "GigaChat-2", "GigaChat-2-Max", "GigaChat-2-Pro"}

def safe_failure(error, stage):
    """Never return exception text, response bodies, headers, URLs or credentials."""
    kind = type(error).__name__
    result = dict(stage=stage if stage in {"configuration", "oauth", "models", "other"} else "other",
                  error_type=kind if kind in ERROR_TYPES else "Exception",
                  category="request_error", http_status=None)
    if isinstance(error, TimeoutError):
        result["category"] = "timeout"
    elif isinstance(error, ssl.SSLError):
        result["category"] = "tls"
    elif isinstance(error, SafeAPIError):
        # Only extract the numeric prefix of messages produced by the existing client.
        # All arbitrary remainder (including any provider body) is discarded.
        message = str(error)
        http = re.match(r"^(?:OAuth|GigaChat) HTTP ([1-5][0-9]{2})(?:;|:)", message)
        if http:
            result.update(category="http", http_status=int(http[1]))
        elif message.startswith("GigaChat connection failed:"):
            result["category"] = "connection"
        elif message.startswith("Unexpected HTTP redirect;"):
            result["category"] = "redirect"
        elif message in {"Configured GigaChat model is not listed by API", "No supported chat model listed by API"}:
            result["category"] = "model_catalog"
        elif message == "OAuth response has no access token":
            result["category"] = "oauth_response"
    elif isinstance(error, ValueError) and stage == "configuration":
        result["category"] = "configuration"
    return result

class DiagnosticGigaChatClient(GigaChatClient):
    """Instrument request entry stages, preserving the innermost failure, no retries."""
    def __init__(self, *args, **kwargs):
        self.failure = None
        super().__init__(*args, **kwargs)

    def _request(self, url, payload=None, oauth=False):
        stage = "oauth" if oauth else "models" if url == self.base_url + "/models" else "other"
        try:
            return super()._request(url, payload=payload, oauth=oauth)
        except Exception as error:
            if self.failure is None:
                self.failure = safe_failure(error, stage)
            raise

def probe(max_seconds, expected_model="GigaChat-3-Ultra", api_proxy=None, api_interface_index=None, api_source_address=None):
    # The existing client allows up to 120s for OAuth and 120s for /models.
    # Never start this pair if that bound does not fit the remaining cycle.
    if max_seconds < 245:
        raise ValueError("Insufficient remaining time for bounded access check")
    began = time.monotonic()
    client = None
    stage = "configuration"
    result = dict(ok=False, direct=True, tls_verification=True, generation_calls=0,
                  max_seconds=max_seconds, retry_count=0,
                  api_transport="bound_interface" if api_interface_index is not None else "loopback_proxy" if api_proxy else "direct", oauth_direct=True)
    try:
        transport=({"api_interface_index":api_interface_index,"api_source_address":api_source_address} if api_interface_index is not None else {"api_proxy":api_proxy} if api_proxy else {})
        client = DiagnosticGigaChatClient(use_system_proxy=False, **transport)
        stage = "models"
        info = client.models()
        selected = info["selected_model"]
        if selected != expected_model:
            result.update(stage="models", error_type=None, category="model_selection_changed",
                          http_status=None, selected_model=selected if selected in KNOWN_MODELS else "unrecognized")
        else:
            result.update(ok=True, stage="models", selected_model=expected_model,
                          category=None, error_type=None, http_status=None)
    except Exception as error:
        result.update(client.failure if client is not None and client.failure else safe_failure(error, stage))
    result["seconds"] = time.monotonic() - began
    return result

def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--max-seconds", type=int, required=True)
    p.add_argument("--api-proxy", help="Existing loopback HTTP proxy for API only; OAuth stays direct")
    p.add_argument("--api-interface-index",type=int)
    p.add_argument("--api-source-address")
    args = p.parse_args()
    if args.output.exists():
        raise FileExistsError("Output must be new")
    result = probe(args.max_seconds, api_proxy=args.api_proxy, api_interface_index=args.api_interface_index, api_source_address=args.api_source_address)
    save(args.output, result)
    print(result)
    return 0 if result["ok"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
