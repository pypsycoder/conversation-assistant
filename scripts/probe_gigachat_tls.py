"""Fixed-host verified TLS/SNI probes without HTTP, .env or credentials."""
import argparse
import concurrent.futures
import json
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from backend.nightly_research import save,digest
from scripts.probe_gigachat_transport import TARGETS,RESOLVE_CODE,address_metadata

ROOT=Path(__file__).resolve().parents[1]
PUBLIC_CA=ROOT/"data/benchmarks/config/russian_trusted_root_ca.pem"
SSL_REASONS={"CERTIFICATE_VERIFY_FAILED","UNEXPECTED_EOF_WHILE_READING",
             "SSLV3_ALERT_HANDSHAKE_FAILURE","TLSV1_ALERT_INTERNAL_ERROR",
             "WRONG_VERSION_NUMBER","TLSV1_UNRECOGNIZED_NAME","HANDSHAKE_FAILURE"}

def inspect_tls(target,context):
    label,host,port=target
    began=time.monotonic()
    out=dict(label=label,host=host,port=port,dns_ok=False,attempts=[],
             http_sent=False,credentials_loaded=False)
    try:
        r=subprocess.run([sys.executable,"-B","-c",RESOLVE_CODE,host,str(port)],
                         check=True,capture_output=True,text=True,timeout=8)
        addresses=json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        out.update(dns_category="timeout",seconds=time.monotonic()-began);return out
    except Exception:
        out.update(dns_category="resolution_failed",seconds=time.monotonic()-began);return out
    out.update(dns_ok=True,dns_category="resolved")
    selected={}
    for family,sockaddr in addresses:
        if family in (socket.AF_INET,socket.AF_INET6) and family not in selected:
            selected[family]=sockaddr
    for family,sockaddr in selected.items():
        started=time.monotonic();stage="tcp"
        item=dict(family="IPv4" if family==socket.AF_INET else "IPv6",
                  **address_metadata(sockaddr[0]),ok=False,verify_code=None)
        try:
            with socket.socket(family,socket.SOCK_STREAM) as raw:
                raw.settimeout(3);raw.connect(tuple(sockaddr));stage="tls"
                with context.wrap_socket(raw,server_hostname=host,do_handshake_on_connect=False) as secured:
                    secured.settimeout(6);secured.do_handshake()
                    item.update(ok=True,category="verified",tls_version=secured.version())
        except ssl.SSLCertVerificationError as error:
            item.update(category="certificate_validation",verify_code=error.verify_code)
        except ssl.SSLError as error:
            reason=getattr(error,"reason",None)
            item.update(category="tls_error",ssl_reason=reason if reason in SSL_REASONS else "unclassified")
        except TimeoutError:
            item["category"]="timeout"
        except OSError as error:
            item.update(category="socket_error",os_error_number=error.errno)
        item.update(stage=stage,seconds=time.monotonic()-started)
        out["attempts"].append(item)
    out["seconds"]=time.monotonic()-began
    return out

def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--max-seconds",type=int,required=True)
    args=parser.parse_args()
    if args.output.exists():raise FileExistsError("Output must be new")
    if args.max_seconds<40:raise ValueError("Insufficient remaining time")
    began=time.monotonic();context=ssl.create_default_context()
    if PUBLIC_CA.exists():context.load_verify_locations(cafile=str(PUBLIC_CA))
    assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results=list(pool.map(lambda target:inspect_tls(target,context),TARGETS))
    value=dict(check="fixed-host verified TLS with SNI; no HTTP or authorization",
               hosts=results,seconds=time.monotonic()-began,max_seconds=args.max_seconds,
               public_project_ca_loaded=PUBLIC_CA.exists(),
               public_ca_sha256=digest(PUBLIC_CA) if PUBLIC_CA.exists() else None,
               environment_ca_override_read=False,hostname_check=True,certificate_required=True,
               http_calls=0,generation_calls=0,credentials_loaded=False,
               private_addresses_published=False,settings_changed=False)
    save(args.output,value);print(json.dumps(value,ensure_ascii=False))
if __name__=="__main__":main()
