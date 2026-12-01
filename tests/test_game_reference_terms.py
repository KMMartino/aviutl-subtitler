import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from subtitler.game_knowledge import game_profile_context, load_game_profile, update_public_terminology
from subtitler.game_reference_terms import lookup_reference_terms


class GameReferenceTermsTests(unittest.TestCase):
    def test_reads_wiki_labels_and_explicit_readings_and_rejects_wrong_title(self):
        wiki = "https://ja.wikipedia.org/wiki/Example_Game"
        official = "https://example.org/launch"
        mismatch = "https://example.org/sequel"
        with patch("subtitler.game_reference_terms.fetch_page", side_effect=[
            (wiki, "<title>Example Game - Wikipedia</title><h2>登場人物</h2>"
                   "<dt>酒呑童子（しゅてんどうじ） / 温羅（うら）</dt><dt>ひれ姫</dt>"
                   "<h2>出典</h2><dt>別人</dt>"),
            (official, "<title>『Example Game』紹介</title><p>「温羅（うら）」が登場</p>"
                       "<svg><title>Logo</title></svg>"),
            (mismatch, "<title>『Example Game 2』紹介</title><p>「別人（べつじん）」が登場</p>"),
        ]):
            result = lookup_reference_terms("Example Game", [wiki, official, mismatch])
        rows = {e["spelling"]: e["evidence"] for e in result["entries"]}
        self.assertEqual(set(rows), {"酒呑童子", "温羅", "ひれ姫"})
        self.assertEqual({e["source_url"] for e in rows["温羅"]}, {wiki, official})
        self.assertEqual(rows["酒呑童子"][0]["reading"], "しゅてんどうじ")
        self.assertEqual(rows["ひれ姫"][0]["reading"], "")
        self.assertEqual(result["sources"][-1]["status"], "title_mismatch")

    def test_follows_japanese_link_from_matching_english_wiki(self):
        en = "https://en.wikipedia.org/wiki/Example_Game"
        ja = "https://ja.wikipedia.org/wiki/Example_Game"
        with patch("subtitler.game_reference_terms.fetch_page", side_effect=[
            (en, f'<title>Example Game - Wikipedia</title><a hreflang="ja" href="{ja}">日本語</a>'),
            (ja, "<title>別表記 - Wikipedia</title><h2>登場キャラクター</h2><dt>ひれ姫</dt>"),
        ]):
            result = lookup_reference_terms("Example Game")
        self.assertEqual([e["spelling"] for e in result["entries"]], ["ひれ姫"])

    def test_persists_only_new_term_evidence_without_changing_learned_profile(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "editorial-game-knowledge.json"
            original = {"key": "example", "title": "Example", "revision": 7,
                        "knowledge": {"locations": ["forest"]},
                        "reference_context": {"status": "unavailable"}}
            path.write_text(json.dumps({"games": [original]}), encoding="utf-8")
            terminology = {"status": "complete", "entries": [{"spelling": "温羅"}]}
            with patch("subtitler.game_knowledge.lookup_reference_terms", return_value=terminology):
                update_public_terminology(path, "Example")
            profile = load_game_profile(path, "Example")
            self.assertEqual(profile["revision"], 7)
            self.assertEqual(profile["knowledge"]["locations"], ["forest"])
            self.assertEqual(profile["reference_context"]["terminology"], terminology)
            self.assertNotIn("温羅", game_profile_context(profile))
            stored = path.read_bytes()
            with patch("subtitler.game_knowledge.lookup_reference_terms", return_value={"status": "unavailable"}):
                update_public_terminology(path, "Example")
            self.assertEqual(path.read_bytes(), stored)
