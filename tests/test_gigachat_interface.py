import socket
import ssl
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from backend.gigachat import GigaChatClient,AUTH_URL,NoRedirect,SafeAPIError
from backend.gigachat_transport import bound_connection,InterfaceHTTPSHandler
class InterfaceTransportTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.env=Path(self.tmp.name)/".env";self.env.write_text("GIGACHAT_KEY=fake-key",encoding="utf-8")
 def make(self,**kwargs):
  with patch("backend.gigachat_transport.WINDOWS",True):return GigaChatClient(self.env,use_system_proxy=False,api_interface_index=24,api_source_address="192.168.1.17",**kwargs)
 def test_invalid_or_mixed_routes_rejected(self):
  for index,source in [(None,"192.168.1.17"),(0,"192.168.1.17"),(True,"192.168.1.17"),(24,None),(24,"localhost"),(24,"127.0.0.1")]:
   with self.subTest(index=index,source=source),patch("backend.gigachat_transport.WINDOWS",True),self.assertRaises(ValueError):GigaChatClient(self.env,use_system_proxy=False,api_interface_index=index,api_source_address=source)
  with self.assertRaises(ValueError):self.make(api_proxy="http://127.0.0.1:10809")
  with self.assertRaises(ValueError):GigaChatClient(self.env,api_interface_index=24,api_source_address="192.168.1.17")
 def test_only_api_opener_is_bound_and_tls_redirect_guards_preserved(self):
  client=self.make()
  self.assertFalse(any(isinstance(h,InterfaceHTTPSHandler) for h in client._opener.handlers))
  h=next(h for h in client._api_opener.handlers if isinstance(h,InterfaceHTTPSHandler))
  self.assertTrue(h._context.check_hostname);self.assertEqual(h._context.verify_mode,ssl.CERT_REQUIRED)
  self.assertTrue(any(isinstance(h,NoRedirect) for h in client._api_opener.handlers))
 def test_bound_socket_sets_only_its_interface_and_source(self):
  endpoint=(socket.AF_INET,socket.SOCK_STREAM,6,"",("155.212.234.167",443));conn=MagicMock()
  with patch("backend.gigachat_transport.WINDOWS",True),patch("backend.gigachat_transport.socket.getaddrinfo",return_value=[endpoint]),patch("backend.gigachat_transport.socket.socket",return_value=conn):
   result=bound_connection(("api.giga.chat",443),12,None,interface_index=24,local_ipv4="192.168.1.17")
  self.assertIs(result,conn);conn.setsockopt.assert_called_once_with(socket.IPPROTO_IP,31,struct.pack("!I",24));conn.bind.assert_called_once_with(("192.168.1.17",0));conn.connect.assert_called_once_with(endpoint[4])
 def test_connect_failure_closes_socket_without_retry(self):
  endpoint=(socket.AF_INET,socket.SOCK_STREAM,6,"",("155.212.234.167",443));conn=MagicMock();conn.connect.side_effect=TimeoutError()
  with patch("backend.gigachat_transport.WINDOWS",True),patch("backend.gigachat_transport.socket.getaddrinfo",return_value=[endpoint]),patch("backend.gigachat_transport.socket.socket",return_value=conn),self.assertRaises(TimeoutError):bound_connection(("api.giga.chat",443),12,None,interface_index=24,local_ipv4="192.168.1.17")
  conn.close.assert_called_once();self.assertEqual(conn.connect.call_count,1)
 def test_nonpublic_api_destination_never_connected(self):
  endpoint=(socket.AF_INET,socket.SOCK_STREAM,6,"",("192.168.1.2",443))
  with patch("backend.gigachat_transport.WINDOWS",True),patch("backend.gigachat_transport.socket.getaddrinfo",return_value=[endpoint]),patch("backend.gigachat_transport.socket.socket") as sock,self.assertRaises(OSError):bound_connection(("api.giga.chat",443),12,None,interface_index=24,local_ipv4="192.168.1.17")
  sock.assert_not_called()
 def test_oauth_direct_and_url_allowlist_not_bypassed(self):
  client=self.make();direct=MagicMock();api=MagicMock()
  direct.open.return_value.__enter__.return_value.read.return_value=b'{"access_token":"fake-token","expires_at":9999999999999}'
  api.open.return_value.__enter__.return_value.read.return_value=b'{"data":[]}'
  client._opener=direct;client._api_opener=api
  client._request(AUTH_URL,oauth=True);self.assertEqual(direct.open.call_count,1);self.assertEqual(api.open.call_count,0)
  with self.assertRaises(SafeAPIError):client._request("https://example.com/v1/models")
  self.assertEqual(api.open.call_count,0)

 def test_nightly_passes_explicit_interface_and_stops_before_wrong_model_dispatch(self):
  from types import SimpleNamespace
  from backend.nightly_research import run
  client=MagicMock();client.models.return_value={"selected_model":"GigaChat-2-Max"}
  args=SimpleNamespace(iterations=1,corpus=Path("examples/draft-safety-v1"),split="validation",prompt=None,source_first=False,expected_model_revision=None,expected_model="GigaChat-3-Ultra",output=Path(self.tmp.name)/"night",max_calls=1,max_tokens=10000,max_seconds=30,live=True,direct=True,api_proxy=None,api_interface_index=24,api_source_address="192.168.1.17")
  with patch("backend.gigachat.GigaChatClient",return_value=client) as factory:self.assertEqual(run(args),1)
  factory.assert_called_once_with(use_system_proxy=False,api_interface_index=24,api_source_address="192.168.1.17");client.generate_structured.assert_not_called()
