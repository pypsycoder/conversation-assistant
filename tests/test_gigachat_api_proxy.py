import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from backend.gigachat import GigaChatClient,AUTH_URL
class APIProxyTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.env=Path(self.tmp.name)/".env";self.env.write_text("GIGACHAT_KEY=fake-key",encoding="utf-8")
 def test_only_credential_free_loopback_and_direct_oauth(self):
  for url in ["http://example.com:8080","https://127.0.0.1:8080","http://u:p@127.0.0.1:8080","http://127.0.0.1:8080/path"]:
   with self.subTest(url=url),self.assertRaises(ValueError):GigaChatClient(self.env,use_system_proxy=False,api_proxy=url)
  with self.assertRaises(ValueError):GigaChatClient(self.env,api_proxy="http://127.0.0.1:10809")
 def test_oauth_is_direct_and_api_uses_explicit_opener(self):
  client=GigaChatClient(self.env,use_system_proxy=False,api_proxy="http://127.0.0.1:10809")
  direct=MagicMock();api=MagicMock()
  direct.open.return_value.__enter__.return_value.read.return_value=b'{"access_token":"fake-token","expires_at":9999999999999}'
  api.open.return_value.__enter__.return_value.read.return_value=b'{"data":[]}'
  client._opener=direct;client._api_opener=api
  client._request(AUTH_URL,oauth=True)
  self.assertEqual(direct.open.call_count,1);self.assertEqual(api.open.call_count,0)
  client._token="fake-token";client._expires_at=time.time()+1000
  client._request(client.base_url+"/models")
  self.assertEqual(direct.open.call_count,1);self.assertEqual(api.open.call_count,1)
 def test_wrong_catalog_model_stops_before_any_generation(self):
  from types import SimpleNamespace
  from backend.nightly_research import run
  output=Path(self.tmp.name)/"wrong-model"
  client=MagicMock();client.models.return_value={"selected_model":"GigaChat-2-Max"}
  args=SimpleNamespace(iterations=1,corpus=Path("examples/ultra-live-v1"),split="validation",prompt=None,
   source_first=False,expected_model_revision=None,expected_model="GigaChat-3-Ultra",output=output,
   max_calls=1,max_tokens=10000,max_seconds=30,live=True,direct=True,api_proxy="http://127.0.0.1:10809")
  with patch("backend.gigachat.GigaChatClient",return_value=client):
   self.assertEqual(run(args),1)
  summary=json.loads((output/"summary.json").read_text(encoding="utf-8"))
  self.assertEqual(summary["calls"],0);client.generate_structured.assert_not_called()
  self.assertFalse(any(output.rglob("attempt.json")))
if __name__=="__main__":unittest.main()
