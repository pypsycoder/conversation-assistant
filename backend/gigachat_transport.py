"""Optional Windows per-socket API interface; no global routing or TLS changes."""
import functools
import http.client
import ipaddress
import socket
import struct
import sys
import urllib.request
WINDOWS=sys.platform=="win32"

def validate_interface(index,address):
    if not WINDOWS:raise ValueError("Bound API interface is supported on Windows only")
    if type(index) is not int or index<=0:raise ValueError("Positive API interface index required")
    try:parsed=ipaddress.IPv4Address(address)
    except (ValueError,TypeError):raise ValueError("Literal local IPv4 source address required") from None
    if parsed.is_unspecified or parsed.is_multicast or parsed.is_loopback:raise ValueError("Physical IPv4 source address required")

def bound_connection(address,timeout,source_address,*,interface_index,local_ipv4):
    validate_interface(interface_index,local_ipv4)
    host,port=address
    endpoints=socket.getaddrinfo(host,port,socket.AF_INET,socket.SOCK_STREAM)
    endpoint=next((x for x in endpoints if ipaddress.IPv4Address(x[4][0]).is_global),None)
    if endpoint is None:raise OSError("Official API did not resolve to a public IPv4 address")
    conn=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    try:
        conn.settimeout(timeout)
        # Windows SDK IP_UNICAST_IF=31, DWORD interface index in network order.
        conn.setsockopt(socket.IPPROTO_IP,31,struct.pack("!I",interface_index))
        conn.bind((local_ipv4,0));conn.connect(endpoint[4]);return conn
    except BaseException:
        conn.close();raise

class InterfaceHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self,*args,interface_index,local_ipv4,**kwargs):
        super().__init__(*args,**kwargs)
        self._create_connection=functools.partial(bound_connection,interface_index=interface_index,local_ipv4=local_ipv4)

class InterfaceHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self,*,context,interface_index,local_ipv4):
        validate_interface(interface_index,local_ipv4)
        super().__init__(context=context)
        self._connection=functools.partial(InterfaceHTTPSConnection,interface_index=interface_index,local_ipv4=local_ipv4)
    def https_open(self,request):
        return self.do_open(self._connection,request,context=self._context,check_hostname=self._check_hostname)
