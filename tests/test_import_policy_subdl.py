"""SubDL key must reach every subtitle fetch path, including new imports."""

import unittest
from unittest.mock import patch

import import_policy


class ImportPolicySubdlKeyTests(unittest.TestCase):
    def test_process_import_subtitles_forwards_subdl_key(self):
        settings = {
            "torbox_api_key": " tb-key ",
            "opensubtitles_api_key": " os-key ",
            "subdl_api_key": " subdl-secret ",
        }
        with patch.object(import_policy.db, "get_media_subtitles", return_value=[]), \
             patch.object(import_policy.dual_subs, "filter_usable_subtitle_tracks", return_value=[]), \
             patch.object(import_policy.dual_subs, "plan_missing_languages", return_value=["en"]), \
             patch.object(import_policy.dual_subs, "scan_item_subtitles", return_value=[]), \
             patch.object(import_policy.dual_subs, "subtitle_status", return_value="Missing"), \
             patch.object(import_policy.sub_eng, "fetch_subtitle_for_language", return_value=None) as fetch:
            import_policy._process_import_subtitles(
                42,
                {"id": 42},
                settings,
                indonesian_enabled=True,
            )
        fetch.assert_called_once()
        kwargs = fetch.call_args.kwargs
        self.assertEqual(kwargs["subdl_api_key"], "subdl-secret")
        self.assertEqual(kwargs["opensubtitles_api_key"], "os-key")
        self.assertEqual(kwargs["torbox_api_key"], "tb-key")


if __name__ == "__main__":
    unittest.main()
