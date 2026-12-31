import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import metadata_engine as meta

class Response:
    def __init__(self, code, data=None, headers=None):
        self.status_code=code;self._data=data or {};self.headers=headers or {}
    def json(self):return self._data

class TvIdentityTests(unittest.TestCase):
    def test_main_series_beats_spinoff_even_if_season_year_matches(self):
        main={"id":1,"name":"Kingdom of Fire","original_name":"Kingdom of Fire","first_air_date":"2022-08-01"}
        spinoff={"id":2,"name":"Kingdom of Fire: The Making Of","original_name":"Kingdom of Fire: The Making Of","first_air_date":"2024-01-01"}
        podcast={"id":3,"name":"Official Podcast: Kingdom of Fire","original_name":"Official Podcast: Kingdom of Fire","first_air_date":"2024-01-01"}
        def get(url,params=None,**kwargs):
            if url.endswith("/search/tv"):
                return Response(200,{"results":[spinoff,podcast,main]})
            if url.endswith("/tv/1"):
                return Response(200,{**main,"credits":{"cast":[],"crew":[]},"genres":[],"overview":""})
            return Response(404)
        with patch.object(meta.HTTP_SESSION,"get",side_effect=get) as fetch:
            result=meta._fetch_tmdb_metadata("Kingdom of Fire","key",year=2024,prefer_tv=True)
        self.assertEqual(result["tmdb_id"],1)
        for call in fetch.call_args_list:
            if call.args[0].endswith("/search/tv"):self.assertNotIn("first_air_date_year",call.kwargs["params"])

    def test_related_show_alone_does_not_match_original(self):
        spinoff={"id":2,"name":"Kingdom of Fire: The Making Of","original_name":"Kingdom of Fire: The Making Of","first_air_date":"2024-01-01"}
        with patch.object(meta.HTTP_SESSION,"get",return_value=Response(200,{"results":[spinoff]})):
            self.assertIsNone(meta._fetch_tmdb_metadata("Kingdom of Fire","key",year=2024,prefer_tv=True))

class ProviderRateLimitTests(unittest.TestCase):
    def setUp(self):
        meta._tpdb_rate_gate.reset()
    def tearDown(self):
        meta._tpdb_rate_gate.reset()
    def test_429_opens_shared_cooldown_and_prevents_repeated_requests(self):
        diagnostics=[]
        with patch.object(meta.HTTP_SESSION,"get",return_value=Response(429,headers={"Retry-After":"30"})) as get,patch.object(meta,"_fetch_tpdb_graphql_metadata",return_value=None):
            self.assertIsNone(meta._fetch_tpdb_metadata("Example scene","key",diagnostics=diagnostics))
            self.assertIsNone(meta._fetch_tpdb_jav_metadata("ABP-123","key",diagnostics=diagnostics))
        self.assertEqual(get.call_count,1)
        self.assertTrue(any(d.get("status")=="rate_limited" for d in diagnostics))
    def test_concurrent_workers_share_one_rate_limit_gate(self):
        def lookup(_):
            return meta._fetch_tpdb_metadata("Example scene","key",diagnostics=[])
        with patch.object(meta.HTTP_SESSION,"get",return_value=Response(429,headers={"Retry-After":"30"})) as get,patch.object(meta,"_fetch_tpdb_graphql_metadata",return_value=None):
            with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lookup,range(8)))
        self.assertEqual(get.call_count,1)

    def test_real_mixed_responses_produce_unavailable(self):
        item={"unique_key":"x","file_name":"Pure Taboo sample scene.mp4","content_category":"english_adult"}
        with patch.object(meta.HTTP_SESSION,"get",side_effect=[Response(200,{"data":[]}),Response(429,headers={"Retry-After":"30"})]) as get, patch.object(meta,"_fetch_tpdb_graphql_metadata",return_value=None), patch.object(meta,"download_poster_image_result",return_value={"poster_status":"missing","local_poster_path":None}):
            result=meta.enrich_media_item(item,{"tpdb_api_key":"key"})
        self.assertEqual(result["_lookup"]["status"],"provider_unavailable")
        self.assertEqual(get.call_count,2)

    def test_jav_fallback_reports_rate_limit_as_unavailable(self):
        def limited(code,key,item=None,diagnostics=None):
            diagnostics.append({"provider":"theporndb_jav","status":"rate_limited","http_status":429})
            return None
        with patch.object(meta.HTTP_SESSION,"get",return_value=Response(404)),patch.object(meta,"_fetch_tpdb_jav_metadata",side_effect=limited):
            result=meta._fetch_jav_metadata("ABP-123","key",diagnostics=[])
        self.assertEqual(result["_lookup"]["status"],"provider_unavailable")

    def test_mixed_no_results_and_rate_limit_is_not_not_found(self):
        diags=[{"provider":"theporndb","status":"no_results"},{"provider":"theporndb","status":"rate_limited","http_status":429}]
        def fake(*args,**kwargs): kwargs["diagnostics"].extend(diags);return None
        item={"unique_key":"x","file_name":"Pure Taboo sample scene.mp4","content_category":"english_adult"}
        with patch.object(meta,"_fetch_tpdb_metadata",side_effect=fake),patch.object(meta,"download_poster_image_result",return_value={"poster_status":"missing","local_poster_path":None}):
            result=meta.enrich_media_item(item,{"tpdb_api_key":"key"})
        self.assertEqual(result["_lookup"]["status"],"provider_unavailable")

if __name__=="__main__":unittest.main()
