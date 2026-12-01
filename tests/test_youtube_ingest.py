"""Fork: youtube-ingest files one checked ingest transaction per video (no network)."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "youtube-ingest.py"
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("youtube_ingest", SCRIPT)
yi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(yi)
from claude_obsidian import conventions as cv  # noqa: E402

DASH = "\u2014"
CONVENTIONS = {
    "schema": cv.CONVENTIONS_SCHEMA,
    "log": {"style": "dated-bullets"},
    "frontmatter": {"values": {"status": ["developing", "evergreen"]}, "list_properties": ["tags"]},
    "text": {"forbidden_characters": [DASH, "\u2013"]},
    "catalogs": {"folder_index": "_index.md"},
}
SUMMARY = f"## TL;DR\nA drill test {DASH} two drills compared.\n\n## Key Points\n- 1,450 rpm\n\n## Table\nN/A\n\n## Remarks\nN/A"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.vault = Path(self.temporary.name) / "vault"
        for folder in ("wiki/sources", ".obsidian", ".raw", ".vault-meta"):
            (self.vault / folder).mkdir(parents=True)
        (self.vault / "wiki/log.md").write_text("# Wiki Log\n\n## 2026-10-23\n\n- **save** | Older\n", encoding="utf-8")
        (self.vault / "wiki/sources/_index.md").write_text("# Sources\n\n## Tools\n\n- [[Other]]\n", encoding="utf-8")
        (self.vault / cv.CONVENTIONS_PATH).write_text(json.dumps(CONVENTIONS), encoding="utf-8")
        self.conventions = yi.load_conventions(self.vault)

    def bundle(self, **overrides):
        values = dict(vid="zlv4TAi9Ob4", title=f"Can Makita beat DeWalt? {DASH} test", author="Kaleb Ross",
                      lang="en", transcript="raw words", name="Makita vs DeWalt Drill Test (Kaleb Ross)",
                      summary=SUMMARY, summarized_by=yi.HAIKU, today="2026-10-24",
                      conventions=self.conventions, existing=None)
        values.update(overrides)
        return yi.build_bundle(self.vault, **values)


class PureTests(unittest.TestCase):
    def test_ids_names_and_replies(self):
        for url in ("https://www.youtube.com/watch?v=zlv4TAi9Ob4&t=3", "https://youtu.be/zlv4TAi9Ob4",
                    "https://www.youtube.com/shorts/zlv4TAi9Ob4", "zlv4TAi9Ob4"):
            self.assertEqual("zlv4TAi9Ob4", yi.extract_id(url))
        with self.assertRaises(ValueError):
            yi.extract_id("https://example.com/x")
        self.assertEqual("A - B C (x)", yi.safe_name(f"A {DASH} B: C? (x)"))
        self.assertEqual("Note", yi.safe_name("Note.md"))
        name, summary = yi.parse_reply("FILENAME: \"Drill Test (Kaleb Ross)\"\n\n" + SUMMARY, "Kaleb Ross")
        self.assertEqual("Drill Test (Kaleb Ross)", name)
        self.assertTrue(summary.startswith("## TL;DR"))
        with self.assertRaises(ValueError):
            yi.parse_reply(SUMMARY, "x")
        with self.assertRaises(ValueError):
            yi.parse_reply("FILENAME: x\n\n## TL;DR\nonly", "x")

    def test_catalog_lines_go_under_uncatalogued(self):
        text = yi.add_to_catalog("# S\n\n## Tools\n\n- [[A]]\n", "B")
        self.assertTrue(text.endswith("## Uncatalogued\n\nPages filed before catalogs were checked. "
                                      "Move each one under its topic heading.\n\n- [[B]]\n"))
        again = yi.add_to_catalog(text, "C")
        self.assertTrue(again.endswith("- [[B]]\n- [[C]]\n"))
        self.assertEqual(again, yi.add_to_catalog(again, "C"))

    def test_haiku_needs_egress_consent(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--vault", str(ROOT), "zlv4TAi9Ob4"],
                                capture_output=True, text=True)
        self.assertEqual(2, result.returncode)


class BundleTests(Fixture):
    def test_one_checked_transaction_files_everything(self):
        bundle, note_path = self.bundle()
        result = yi.apply(self.vault, bundle)
        self.assertEqual("wiki/sources/Makita vs DeWalt Drill Test (Kaleb Ross).md", note_path)
        self.assertIn(note_path, result["changed_paths"])
        note = (self.vault / note_path).read_text(encoding="utf-8")
        self.assertIn("A drill test - two drills compared.", note)
        self.assertIn("enrichment: pending", note)
        self.assertRegex(note, r"(?m)^address: c-\d{6}$")
        raw = self.vault / ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross).md"
        self.assertIn("youtube_id: zlv4TAi9Ob4", raw.read_text(encoding="utf-8"))
        catalog = (self.vault / "wiki/sources/_index.md").read_text(encoding="utf-8")
        self.assertIn("## Uncatalogued", catalog)
        self.assertIn("- [[Makita vs DeWalt Drill Test (Kaleb Ross)]]", catalog)
        log = (self.vault / "wiki/log.md").read_text(encoding="utf-8")
        self.assertIn("## 2026-10-24\n\n- **youtube** | Can Makita beat DeWalt? - test\n", log)
        manifest = json.loads((self.vault / ".raw/.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual("pending", manifest["sources"][".raw/youtube/" + raw.name]["enrichment"])
        self.assertEqual(note_path, yi.already_filed(self.vault, "zlv4TAi9Ob4"))

    def test_a_name_owned_by_another_video_is_never_overwritten(self):
        taken = self.vault / "wiki/sources/Makita vs DeWalt Drill Test (Kaleb Ross).md"
        taken.write_text("---\nyoutube_id: OTHERVIDEO1\n---\n", encoding="utf-8")
        _, note_path = self.bundle()
        self.assertEqual("wiki/sources/Makita vs DeWalt Drill Test (Kaleb Ross) (zlv4TAi9Ob4).md", note_path)

    def test_force_refreshes_the_same_note_and_keeps_the_transcript(self):
        yi.apply(self.vault, self.bundle()[0])
        existing = yi.already_filed(self.vault, "zlv4TAi9Ob4")
        bundle, note_path = self.bundle(name="A Different Name", summary=SUMMARY.replace("1,450", "1,500"),
                                        existing=existing)
        self.assertEqual(existing, note_path)
        self.assertEqual([], bundle["address_requests"])
        self.assertNotIn(".raw/youtube/A Different Name.md", [w["path"] for w in bundle["writes"]])
        address = next(line for line in (self.vault / note_path).read_text(encoding="utf-8").splitlines()
                       if line.startswith("address:"))
        yi.apply(self.vault, bundle)
        refreshed = (self.vault / note_path).read_text(encoding="utf-8")
        self.assertIn("1,500 rpm", refreshed)
        self.assertIn(address, refreshed.splitlines())

    def test_force_with_a_new_track_adds_a_language_suffixed_capture(self):
        yi.apply(self.vault, self.bundle(lang="ar", transcript="dubbed words")[0])
        existing = yi.already_filed(self.vault, "zlv4TAi9Ob4")
        bundle, note_path = self.bundle(existing=existing)
        written = [w["path"] for w in bundle["writes"]]
        suffixed = ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross) (en).md"
        self.assertIn(suffixed, written)
        self.assertNotIn(".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross).md", written)
        yi.apply(self.vault, bundle)
        note = (self.vault / note_path).read_text(encoding="utf-8")
        self.assertIn(f'transcript: "{suffixed}"', note)
        self.assertIn("language: en", note)
        # A second refresh with the same transcript reuses the suffixed capture.
        again, _ = self.bundle(existing=existing, summary=SUMMARY.replace("1,450", "1,600"))
        self.assertNotIn(suffixed, [w["path"] for w in again["writes"]])


class TrackTests(unittest.TestCase):
    def test_auto_dubbed_tracks_lose_to_the_original(self):
        class Track:
            def __init__(self, code, variant):
                self.language_code, self.is_generated = code, True
                self._url = f"https://www.youtube.com/api/timedtext?kind=asr&lang={code}&variant={variant}"

            def fetch(self):
                return [type("S", (), {"text": self.language_code})()]

        tracks = [Track("ar", "timing-optimized"), Track("bn", "timing-optimized"), Track("en", "gemini")]

        class Api:
            def list(self, vid):
                return tracks

        module = type(sys)("youtube_transcript_api")
        module.YouTubeTranscriptApi = Api
        sys.modules["youtube_transcript_api"] = module
        self.addCleanup(sys.modules.pop, "youtube_transcript_api")
        self.assertEqual(("en", "en"), yi.fetch_transcript("zlv4TAi9Ob4"))


DESCRIPTION_TEXT = (
    f"Modern Web Guidance {DASH} a free plugin. #webdev [[not a link]]\n"
    "```js\nconst x = 1;\n```\n\n"
    "\U0001F517 Relevant Links\n"
    "Modern Web Guidance: https://developer.chrome.com/docs/modern-web-guidance\n"
    "GitHub:\nhttps://github.com/GoogleChrome/modern-web-guidance-src\n"
    f"Docs {DASH} https://www.youtube.com/redirect?event=video_description&q=https%3A%2F%2Fexample.com%2Fdocs%3Fa%3D1&v=x\n"
    "Repeat: https://github.com/GoogleChrome/modern-web-guidance-src."
)


def description(text=DESCRIPTION_TEXT, chapters=((0, "Intro"), (31, "What [it] is #1"))):
    return {"text": yi.unwrap_redirects(text), "chapters": list(chapters)}


class DescriptionTests(unittest.TestCase):
    def test_redirects_unwrap_and_nothing_else_changes(self):
        text = yi.unwrap_redirects(DESCRIPTION_TEXT)
        self.assertIn(f"Docs {DASH} https://example.com/docs?a=1\n", text)
        self.assertNotIn("youtube.com/redirect", text)
        self.assertEqual(DESCRIPTION_TEXT.split("Docs")[0], text.split("Docs")[0])

    def test_links_keep_their_label_line(self):
        links = yi.description_links(yi.unwrap_redirects(DESCRIPTION_TEXT))
        self.assertEqual([
            ("Modern Web Guidance", "https://developer.chrome.com/docs/modern-web-guidance"),
            ("GitHub", "https://github.com/GoogleChrome/modern-web-guidance-src"),
            ("Docs", "https://example.com/docs?a=1"),
        ], links)
        self.assertEqual("https://a.example/x_(y)", yi.description_links("see https://a.example/x_(y).")[0][1])

    def test_a_link_inside_a_paragraph_gets_its_own_sentence(self):
        para = ("This long opening sentence talks about the video and goes on for quite a while, well past the "
                "label limit. Go to https://example.com/x for a deal on things. Another sentence follows here.")
        self.assertEqual([("Go to for a deal on things.", "https://example.com/x")], yi.description_links(para))
        long_line = "word " * 40 + "https://example.com/y"
        label = yi.description_links(long_line)[0][0]
        self.assertTrue(label.endswith("...") and len(label) <= yi.LABEL_MAX + 3)

    def test_raw_body_reads_old_and_new_captures(self):
        header = "---\nsource: youtube\n---\n\n"
        self.assertEqual("old words", yi.raw_body(header + "old words\n"))
        new = header + yi.raw_description(description()) + yi.TRANSCRIPT_HEADING + "\nnew words\n"
        self.assertEqual("new words", yi.raw_body(new))
        tricky = description(text="## Transcript\nfake")
        self.assertEqual("real", yi.raw_body(header + yi.raw_description(tricky) + "## Transcript\n\nreal\n"))
        self.assertEqual("bare", yi.raw_body(header + "## Transcript\n\nbare\n"))

    def test_fetch_uses_metadata_only_and_failures_are_soft(self):
        calls = {}

        class YoutubeDL:
            def __init__(self, options):
                calls["options"] = options

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download, process):
                calls.update(url=url, download=download, process=process)
                return {"description": DESCRIPTION_TEXT.replace("\n", "\r\n"),
                        "chapters": [{"start_time": 0.0, "title": "Intro "}, {"title": "broken"}]}

        module = type(sys)("yt_dlp")
        module.YoutubeDL = YoutubeDL
        sys.modules["yt_dlp"] = module
        self.addCleanup(sys.modules.pop, "yt_dlp")
        fetched = yi.fetch_description("uzf5HXtZUEc")
        self.assertEqual((False, False), (calls["download"], calls["process"]))
        self.assertTrue(calls["options"]["skip_download"])
        self.assertEqual(yi.unwrap_redirects(DESCRIPTION_TEXT), fetched["text"])
        self.assertEqual([(0, "Intro")], fetched["chapters"])

        def boom(self, url, download, process):
            raise RuntimeError("ERROR: [youtube] x: Video unavailable\nmore")
        YoutubeDL.extract_info = boom
        self.assertEqual({"error": "RuntimeError: [youtube] x: Video unavailable"}, yi.try_fetch_description("x"))


class DescriptionBundleTests(Fixture):
    def test_new_ingest_files_the_description_verbatim(self):
        bundle, note_path = self.bundle(description=description())
        result = yi.apply(self.vault, bundle)
        self.assertIn(note_path, result["changed_paths"])
        note = (self.vault / note_path).read_text(encoding="utf-8")
        frontmatter = note.split("\n---\n", 1)[0]
        self.assertTrue(frontmatter.endswith(
            '\ndescription_links:\n'
            '  - "Modern Web Guidance: https://developer.chrome.com/docs/modern-web-guidance"\n'
            '  - "GitHub: https://github.com/GoogleChrome/modern-web-guidance-src"\n'
            f'  - "Docs: https://example.com/docs?a=1"'))
        text = yi.unwrap_redirects(DESCRIPTION_TEXT)
        self.assertIn(f"## Video description\n\n````text\n{text}\n````\n", note)
        self.assertIn("- [0:31](https://www.youtube.com/watch?v=zlv4TAi9Ob4&t=31s) What \\[it\\] is \\#1\n", note)
        self.assertIn("A drill test - two drills compared.", note)
        raw = (self.vault / ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross).md").read_text(encoding="utf-8")
        self.assertIn(f"## Description\n\n{text}\n\n## Chapters\n\n- 0:00 Intro\n", raw)
        self.assertTrue(raw.endswith("## Transcript\n\nraw words\n"))
        self.assertEqual(note_path, yi.already_filed(self.vault, "zlv4TAi9Ob4"))
        self.assertFalse(yi.needs_description(note))
        # A refresh with the same transcript keeps the capture: no suffixed copy, no sidecar.
        again, _ = self.bundle(description=description(), existing=note_path)
        self.assertEqual([note_path, "wiki/log.md"], [w["path"] for w in again["writes"]])

    def test_process_files_a_new_video_with_its_description(self):
        class YoutubeDL:
            def __init__(self, options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download, process):
                return {"description": DESCRIPTION_TEXT, "chapters": [{"start_time": 0, "title": "Intro"}]}

        module = type(sys)("yt_dlp")
        module.YoutubeDL = YoutubeDL
        sys.modules["yt_dlp"] = module
        self.addCleanup(sys.modules.pop, "yt_dlp")
        prompts = []

        def summarize(transcript, title, author, lang, attempts=2):
            prompts.append((transcript, title, author, lang))
            return "Makita vs DeWalt Drill Test (Kaleb Ross)", SUMMARY

        for name, value in (("fetch_meta", lambda vid: ("Title", "Kaleb Ross")),
                            ("fetch_transcript", lambda vid, lang=None: ("raw words", "en")),
                            ("summarize_haiku", summarize)):
            original = getattr(yi, name)
            setattr(yi, name, value)
            self.addCleanup(setattr, yi, name, original)
        args = type("Args", (), {"force": False, "lang": None, "ollama_model": None, "dry_run": False})()
        with contextlib.redirect_stdout(io.StringIO()):
            yi.process(self.vault, "https://youtu.be/zlv4TAi9Ob4", args, self.conventions)
        self.assertEqual([("raw words", "Title", "Kaleb Ross", "en")], prompts)
        note = (self.vault / "wiki/sources/Makita vs DeWalt Drill Test (Kaleb Ross).md").read_text(encoding="utf-8")
        self.assertIn('  - "Docs: https://example.com/docs?a=1"', note)
        self.assertIn("## Video description\n\n````text\n", note)
        raw = (self.vault / ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross).md").read_text(encoding="utf-8")
        self.assertIn("## Description\n\n", raw)
        self.assertTrue(raw.endswith("## Transcript\n\nraw words\n"))

    def test_failed_description_is_noted_and_the_ingest_goes_on(self):
        bundle, note_path = self.bundle(description={"error": "DownloadError: blocked"})
        yi.apply(self.vault, bundle)
        note = (self.vault / note_path).read_text(encoding="utf-8")
        self.assertIn("## Video description\n\ndescription: unavailable (DownloadError: blocked)\n", note)
        self.assertNotIn("description_links", note)
        self.assertTrue(yi.needs_description(note))

    def test_force_over_an_old_capture_adds_a_description_capture(self):
        yi.apply(self.vault, self.bundle()[0])
        existing = yi.already_filed(self.vault, "zlv4TAi9Ob4")
        bundle, _ = self.bundle(description=description(), existing=existing)
        sidecar = ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross) (description).md"
        self.assertIn(sidecar, [w["path"] for w in bundle["writes"]])
        self.assertIn(sidecar, bundle["source_manifest_updates"])
        yi.apply(self.vault, bundle)
        note = (self.vault / existing).read_text(encoding="utf-8")
        self.assertIn(f'description_capture: "{sidecar}"', note)

    def test_backfill_adds_only_the_description(self):
        yi.apply(self.vault, self.bundle()[0])
        note_path = yi.already_filed(self.vault, "zlv4TAi9Ob4")
        path = self.vault / note_path
        enriched = path.read_text(encoding="utf-8").replace("enrichment: pending", "enrichment: done") + "\n## Related\n\n- [[Other]]\n"
        path.write_text(enriched, encoding="utf-8")
        self.assertTrue(yi.needs_description(enriched))
        bundle, done = yi.build_refresh_bundle(self.vault, [(note_path, "zlv4TAi9Ob4", description())],
                                               today="2026-12-01", conventions=self.conventions)
        self.assertEqual([note_path], done)
        result = yi.apply(self.vault, bundle)
        sidecar = ".raw/youtube/Makita vs DeWalt Drill Test (Kaleb Ross) (description).md"
        self.assertIn(sidecar, result["changed_paths"])
        note = path.read_text(encoding="utf-8")
        old_lines = [line for line in enriched.split("\n") if not line.startswith("updated:")]
        self.assertEqual(old_lines, [line for line in note.split("\n") if line in old_lines][:len(old_lines)])
        self.assertIn("updated: 2026-12-01", note)
        self.assertTrue(note.endswith("- [0:31](https://www.youtube.com/watch?v=zlv4TAi9Ob4&t=31s) What \\[it\\] is \\#1\n"))
        self.assertIn("\n- **youtube** | Video descriptions added to 1 notes\n", (self.vault / "wiki/log.md").read_text(encoding="utf-8"))
        self.assertFalse(yi.needs_description(note))
        # A rerun rewrites the section in place and reuses the capture.
        again = yi.add_description(note, vid="zlv4TAi9Ob4", description=description(), conventions=self.conventions,
                                   today="2026-12-01", capture_path=sidecar)
        self.assertEqual(note, again)
        moved = note + "\n## Later\n\nkept\n"
        replaced = yi.add_description(moved, vid="zlv4TAi9Ob4", description=description(chapters=()),
                                      conventions=self.conventions, today="2026-12-01", capture_path=sidecar)
        self.assertTrue(replaced.endswith("````\n\n## Later\n\nkept\n"))
        self.assertNotIn("### Chapters", replaced)
        self.assertEqual(1, replaced.count("description_links:"))

    def test_backfill_keeps_a_windows_note_crlf(self):
        yi.apply(self.vault, self.bundle()[0])
        note_path = yi.already_filed(self.vault, "zlv4TAi9Ob4")
        path = self.vault / note_path
        crlf = path.read_text(encoding="utf-8").replace("\n", "\r\n")
        path.write_bytes(crlf.encode("utf-8"))
        self.assertTrue(yi.needs_description(crlf))
        bundle, done = yi.build_refresh_bundle(self.vault, [(note_path, "zlv4TAi9Ob4", description())],
                                               today="2026-12-01", conventions=self.conventions)
        self.assertEqual([note_path], done)
        yi.apply(self.vault, bundle)
        note = path.read_bytes().decode("utf-8")
        self.assertEqual(note.count("\n"), note.count("\r\n"))
        self.assertIn("\r\n## Video description\r\n", note)
        self.assertFalse(yi.needs_description(note))
        # A stray LF line (the core's address line) keeps its LF; every other old line its CRLF.
        mixed = crlf.replace("type: source\r\n", "type: source\n", 1)
        out = yi.add_description(mixed, vid="zlv4TAi9Ob4", description=description(),
                                 conventions=self.conventions, today="2026-12-01")
        self.assertIn("\ntype: source\n", out)
        self.assertEqual(out.count("\n") - 1, out.count("\r\n"))
        self.assertTrue(out.endswith("\\#1\r\n"))
        with self.assertRaises(ValueError):
            yi.add_description(crlf + "bare\rcr", vid="zlv4TAi9Ob4", description=description(),
                               conventions=self.conventions, today="2026-12-01")

if __name__ == "__main__":
    unittest.main()
