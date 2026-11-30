"""Bounded DNS/TCP checks of fixed public service hosts, without HTTP or credentials."""
import argparse
import concurrent.futures
import ipaddress
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from backend.nightly_research import save

TARGETS = (
    ("models", "api.giga.chat", 443),
    ("oauth", "ngw.devices.sberbank.ru", 9443),
    ("official_alternative", "gigachat.devices.sberbank.ru", 443),
    ("github_api_control", "api.github.com", 443),
    ("github_git_control", "github.com", 443),
)
RESOLVE_CODE = (
    "import socket,json,sys; "
    "print(json.dumps([(a[0],a[4]) for a in socket.getaddrinfo(sys.argv[1],int(sys.argv[2]),"
    "socket.AF_UNSPEC,socket.SOCK_STREAM)]))"
)

def address_metadata(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 4 and ip in ipaddress.ip_network("198.18.0.0/15"):
        scope = "benchmark_range_possible_tun_dns"
    elif ip.is_global:
        scope = "public"
    elif ip.is_loopback:
        scope = "loopback"
    elif ip.is_link_local:
        scope = "link_local"
    else:
        scope = "non_public"
    return dict(address=address if ip.is_global else None, address_scope=scope)

def inspect_host(target):
    label, host, port = target
    began = time.monotonic()
    out = dict(label=label, host=host, port=port, dns_ok=False, tcp=[], http_sent=False,
               tls_tested=False, credentials_loaded=False)
    try:
        resolved = subprocess.run(
            [sys.executable, "-B", "-c", RESOLVE_CODE, host, str(port)],
            check=True, capture_output=True, text=True, timeout=8,
        )
        addresses = json.loads(resolved.stdout)
    except subprocess.TimeoutExpired:
        out.update(dns_category="timeout", seconds=time.monotonic()-began)
        return out
    except Exception:
        out.update(dns_category="resolution_failed", seconds=time.monotonic()-began)
        return out
    out.update(dns_ok=True, dns_category="resolved")
    selected = {}
    for family, sockaddr in addresses:
        if family in (socket.AF_INET, socket.AF_INET6) and family not in selected:
            selected[family] = sockaddr
    for family, sockaddr in selected.items():
        started = time.monotonic()
        result = dict(family="IPv4" if family == socket.AF_INET else "IPv6",
                      **address_metadata(sockaddr[0]), ok=False)
        try:
            with socket.socket(family, socket.SOCK_STREAM) as stream:
                stream.settimeout(3)
                stream.connect(tuple(sockaddr))
            result.update(ok=True, category="connected")
        except TimeoutError:
            result["category"] = "timeout"
        except OSError as error:
            result["category"] = "socket_error"
            result["os_error_number"] = error.errno
        result["seconds"] = time.monotonic()-started
        out["tcp"].append(result)
    out["seconds"] = time.monotonic()-began
    return out

def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-seconds", type=int, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("Output must be new")
    if args.max_seconds < 30:
        raise ValueError("Insufficient remaining time")
    began = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(inspect_host, TARGETS))
    value = dict(check="fixed-host DNS/TCP only; not HTTPS/API availability",
                 hosts=results, seconds=time.monotonic()-began,
                 max_seconds=args.max_seconds, http_calls=0, generation_calls=0,
                 credentials_loaded=False, private_addresses_published=False,
                 settings_changed=False)
    save(args.output, value)
    print(json.dumps(value, ensure_ascii=False))
if __name__ == "__main__":
    main()
