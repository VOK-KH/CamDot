"""Tests for the download helpers (no network, no yt-dlp process)."""
import json
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from app.core.download import (
    browser_cookie_hint,
    tiktok_missing_file_hint,
    ALL_MEDIA_KINDS,
    FORMAT_SELECTOR,
    DEFAULT_FILENAME_PRESET,
    FILENAME_PRESETS,
    OUTPUT_TEMPLATE,
    filename_preset_for_template,
    filename_template_for_preset,
    PINTEREST_FORMAT_SELECTOR,
    TWITTER_EXTRACTOR_ARGS,
    TWITTER_FORMAT_SELECTOR,
    _pinterest_media_fallback,
    _twitter_media_fallback,
    _yt_dlp_args,
    download_urls,
    organize_media_into_kinds,
    parse_info_line,
    parse_progress_line,
    pinterest_pin_id,
    post_label,
    read_urls,
    relocate_artifacts,
    relocate_sidecars,
    resolve_filename_template,
    resolve_item_dir,
    reel_id,
    episode_leaf_name,
    _expand_bilibili_season_downloads,
    group_series_entries,
    is_series_package,
    series_folder_for_items,
    source_folder_name,
    twitter_status_id,
)


# Smallest file the downloader accepts as a complete MP4: ftyp + moov.
WHOLE_MP4 = b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00\x00\x00\x00\x08moov"


class ReadUrls(unittest.TestCase):
    def test_reads_rows_in_order_without_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "channel.csv")
            with open(path, "w", newline="") as f:
                f.write("https://www.facebook.com/reel/111\n")
                f.write("https://www.facebook.com/reel/222\n")
                f.write("https://www.facebook.com/reel/111\n")
                f.write("\n")
            self.assertEqual(
                read_urls(path),
                [
                    "https://www.facebook.com/reel/111",
                    "https://www.facebook.com/reel/222",
                ],
            )


class ReelId(unittest.TestCase):
    def test_last_path_segment_is_used(self):
        self.assertEqual(reel_id("https://www.facebook.com/reel/123456/"), "123456")

    def test_youtube_watch_id_comes_from_query(self):
        self.assertEqual(reel_id("https://www.youtube.com/watch?v=dQw4w9wgGcQ"), "dQw4w9wgGcQ")

    def test_douyin_modal_id_is_used(self):
        self.assertEqual(
            reel_id("https://www.douyin.com/jingxuan?modal_id=7683008214744581018"),
            "7683008214744581018",
        )


class ParseProgressLine(unittest.TestCase):
    def test_plain_output_is_not_progress(self):
        self.assertIsNone(parse_progress_line("[download] Destination: output/a.mp4"))

    def test_percent_is_computed_from_bytes(self):
        event = parse_progress_line("@@P|512000|1024000|250000|4")
        self.assertEqual(event["status"], "downloading")
        self.assertAlmostEqual(event["percent"], 50.0)
        self.assertEqual(event["speed"], 250000)
        self.assertEqual(event["eta"], 4)

    def test_unknown_total_leaves_percent_empty(self):
        event = parse_progress_line("@@P|512000|NA|NA|NA")
        self.assertIsNone(event["percent"])
        self.assertIsNone(event["speed"])


class PostLabel(unittest.TestCase):
    def test_caption_wins_over_title(self):
        self.assertEqual(
            post_label("Name on Reels", "Hello from the post\nline two", "9"),
            "Hello from the post line two",
        )

    def test_empty_caption_uses_title(self):
        self.assertEqual(post_label("Sunset reel", "", "9"), "Sunset reel")

    def test_falls_back_to_id(self):
        self.assertEqual(post_label("", "NA", "123"), "123")


class ParseInfoLine(unittest.TestCase):
    def test_json_payload_is_flattened(self):
        line = '@@I{"id": "1", "title": "Name on Reels", "description": "Hi\\nthere", "uploader": "Ada", "duration": 12.5}'
        event = parse_info_line(line)
        self.assertEqual(event["title"], "Name on Reels")
        self.assertEqual(event["description"], "Hi there")
        self.assertEqual(event["uploader"], "Ada")
        self.assertEqual(event["duration"], 12.5)

    def test_extractor_fields_are_kept(self):
        event = parse_info_line(
            '@@I{"id": "1", "extractor_key": "Youtube", "webpage_url_domain": "youtube.com"}'
        )
        self.assertEqual(event["extractor_key"], "Youtube")
        self.assertEqual(event["platform"], "youtube")

    def test_bilibili_extractor_maps_to_platform(self):
        event = parse_info_line(
            '@@I{"id": "4794551511289856", "extractor_key": "BiliIntl", '
            '"webpage_url_domain": "bilibili.tv"}'
        )
        self.assertEqual(event["platform"], "bilibili")

    def test_douyin_extractor_maps_to_platform(self):
        event = parse_info_line(
            '@@I{"id": "7683008214744581018", "extractor_key": "Douyin", '
            '"webpage_url_domain": "douyin.com"}'
        )
        self.assertEqual(event["platform"], "douyin")

    def test_plain_output_is_ignored(self):
        self.assertIsNone(parse_info_line("[download] Destination: a.mp4"))


class YtDlpArgs(unittest.TestCase):
    def setUp(self):
        self._cookies = patch(
            "app.core.download.readable_browser_cookie_spec",
            side_effect=lambda spec, **_kwargs: spec,
        )
        self._cookies.start()
        self.addCleanup(self._cookies.stop)

    def test_files_are_named_from_caption_then_id(self):
        args = _yt_dlp_args("https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt")
        self.assertIn(os.path.join("out", OUTPUT_TEMPLATE), args)
        self.assertIn("--continue", args)
        self.assertIn("--no-overwrites", args)
        self.assertEqual(args[args.index("-f") + 1], FORMAT_SELECTOR)

    def test_custom_filename_template_is_used(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            filename_template="%(id)s.%(ext)s",
        )
        self.assertIn(os.path.join("out", "%(id)s.%(ext)s"), args)
        self.assertEqual(resolve_filename_template(""), OUTPUT_TEMPLATE)
        self.assertEqual(resolve_filename_template("  "), OUTPUT_TEMPLATE)

    def test_filename_presets_default_is_caption(self):
        self.assertEqual(DEFAULT_FILENAME_PRESET, "caption")
        self.assertEqual(OUTPUT_TEMPLATE, FILENAME_PRESETS[1][2])
        self.assertEqual(
            filename_preset_for_template(OUTPUT_TEMPLATE),
            "caption",
        )
        self.assertEqual(
            filename_template_for_preset("id"),
            "%(id)s.%(ext)s",
        )
        self.assertEqual(filename_preset_for_template("%(uploader)s.%(ext)s"), "custom")

    def test_cookies_from_browser_are_passed(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            cookies_browser="chrome:Default",
        )
        self.assertIn("--cookies-from-browser", args)
        self.assertIn("chrome:Default", args)

    def test_douyin_impersonates_chrome(self):
        args = _yt_dlp_args(
            "https://www.douyin.com/video/7683008214744581018",
            "out", 8, "out/.downloaded.txt",
        )
        self.assertIn("--impersonate", args)
        self.assertIn("chrome", args)

    def test_tiktok_dateafter_is_passed(self):
        args = _yt_dlp_args(
            "https://www.tiktok.com/@user/video/1",
            "out", 8, "out/.downloaded.txt",
            dateafter="20240101",
        )
        self.assertIn("--dateafter", args)
        self.assertIn("20240101", args)

    def test_limit_rate_is_passed_when_set(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            limit_rate="50K",
        )
        self.assertIn("--limit-rate", args)
        self.assertEqual(args[args.index("--limit-rate") + 1], "50K")

    def test_limit_rate_is_omitted_when_empty(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            limit_rate="",
        )
        self.assertNotIn("--limit-rate", args)
        self.assertNotIn("--limit-rate", _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
        ))

    def test_twitter_uses_syndication_and_fallback_format(self):
        args = _yt_dlp_args(
            "https://x.com/name/status/2085223295776100697",
            "out", 8, "out/.downloaded.txt",
        )
        self.assertEqual(args[args.index("-f") + 1], TWITTER_FORMAT_SELECTOR)
        self.assertIn("--extractor-args", args)
        self.assertEqual(args[args.index("--extractor-args") + 1], TWITTER_EXTRACTOR_ARGS)
        self.assertTrue(TWITTER_FORMAT_SELECTOR.startswith(FORMAT_SELECTOR))

    def test_pinterest_uses_image_capable_format(self):
        args = _yt_dlp_args(
            "https://www.pinterest.com/pin/123/",
            "out", 8, "out/.downloaded.txt",
        )
        self.assertEqual(args[args.index("-f") + 1], PINTEREST_FORMAT_SELECTOR)
        self.assertEqual(PINTEREST_FORMAT_SELECTOR, TWITTER_FORMAT_SELECTOR)

    def test_bilibili_keeps_merged_format(self):
        args = _yt_dlp_args(
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "out", 8, "out/.downloaded.txt",
        )
        self.assertEqual(args[args.index("-f") + 1], FORMAT_SELECTOR)
        self.assertNotIn("--extractor-args", args)

    def test_douyin_auto_cookies_from_browser_chrome(self):
        args = _yt_dlp_args(
            "https://www.douyin.com/video/7681950375104610226",
            "out", 8, "out/.downloaded.txt",
        )
        self.assertIn("--cookies-from-browser", args)
        self.assertEqual(args[args.index("--cookies-from-browser") + 1], "chrome")
        self.assertIn("--impersonate", args)

    def test_douyin_skips_auto_chrome_when_cookies_file_set(self):
        args = _yt_dlp_args(
            "https://www.douyin.com/video/7681950375104610226",
            "out", 8, "out/.downloaded.txt",
            cookies_file="extra-cookies.txt",
        )
        self.assertNotIn("--cookies-from-browser", args)
        self.assertIn("--cookies", args)
        self.assertIn("--impersonate", args)


class TwitterFallback(unittest.TestCase):
    def test_status_id_from_photo_url(self):
        self.assertEqual(
            twitter_status_id("https://x.com/name/status/2085223295776100697/photo/1"),
            "2085223295776100697",
        )

    def test_fallback_writes_jpg_from_mocked_json(self):
        tweet_id = "2085223295776100697"
        photo_url = "https://pbs.twimg.com/media/example.jpg"
        payload = json.dumps({
            "tweet": {"media": {"photos": [{"url": photo_url, "type": "photo"}]}},
        }).encode()
        jpeg = b"\xff\xd8\xff\xe0fakejpeg"

        class FakeResp:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=20):
            url = request.full_url if hasattr(request, "full_url") else request
            if "fxtwitter.com" in url:
                return FakeResp(payload)
            if url == photo_url:
                return FakeResp(jpeg)
            raise AssertionError(f"unexpected url {url}")

        with tempfile.TemporaryDirectory() as folder:
            with patch("app.core.download.urllib.request.urlopen", side_effect=fake_urlopen):
                ok = _twitter_media_fallback(
                    f"https://x.com/name/status/{tweet_id}",
                    folder,
                    archive_path=os.path.join(folder, ".downloaded.txt"),
                )
            self.assertTrue(ok)
            dest = os.path.join(folder, f"{tweet_id}.jpg")
            self.assertTrue(os.path.isfile(dest))
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), jpeg)


class PinterestFallback(unittest.TestCase):
    def test_pin_id_from_slug_url(self):
        self.assertEqual(
            pinterest_pin_id("https://www.pinterest.com/pin/cool-pin--123456789/"),
            "123456789",
        )

    def test_fallback_writes_jpg_from_mocked_pin_json(self):
        pin_id = "664281013778109217"
        image_url = "https://i.pinimg.com/originals/aa/bb/cc/example.jpg"
        payload = json.dumps({
            "resource_response": {
                "data": {
                    "id": pin_id,
                    "images": {"orig": {"url": image_url, "width": 800, "height": 600}},
                },
            },
        }).encode()
        jpeg = b"\xff\xd8\xff\xe0fakejpeg"

        class FakeResp:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=20):
            url = request.full_url if hasattr(request, "full_url") else request
            if "PinResource/get/" in url:
                handler = request.headers.get("X-pinterest-pws-handler") or request.get_header(
                    "X-Pinterest-PWS-Handler"
                )
                self.assertTrue(handler)
                return FakeResp(payload)
            if url == image_url:
                return FakeResp(jpeg)
            raise AssertionError(f"unexpected url {url}")

        with tempfile.TemporaryDirectory() as folder:
            with patch("app.core.download.urllib.request.urlopen", side_effect=fake_urlopen):
                ok = _pinterest_media_fallback(
                    f"https://www.pinterest.com/pin/{pin_id}/",
                    folder,
                    archive_path=os.path.join(folder, ".downloaded.txt"),
                )
            self.assertTrue(ok)
            dest = os.path.join(folder, f"{pin_id}.jpg")
            self.assertTrue(os.path.isfile(dest))
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), jpeg)


class SourceFolderName(unittest.TestCase):
    def test_caption_wins_over_title(self):
        self.assertEqual(
            source_folder_name("Page title", "Hello from the post", "9"),
            "Hello from the post",
        )

    def test_title_used_when_caption_missing(self):
        self.assertEqual(source_folder_name("Sunset reel", "", "9"), "Sunset reel")

    def test_illegal_windows_chars_are_stripped(self):
        self.assertEqual(
            source_folder_name("", r'a\b/c:d*e?f"g<h>i|j', "1"),
            "a b c d e f g h i j",
        )

    def test_empty_falls_back_to_hex_and_rid(self):
        name = source_folder_name("", "NA", "abc123")
        self.assertRegex(name, r"^[0-9a-f]{8}-abc123$")

    def test_placeholder_title_uses_hex_not_default_folder(self):
        name = source_folder_name("default", "", "abc123")
        self.assertRegex(name, r"^[0-9a-f]{8}-abc123$")

    def test_empty_without_rid_is_hex_only(self):
        name = source_folder_name("", "", "")
        self.assertRegex(name, r"^[0-9a-f]{8}$")


class SeriesFolderForItems(unittest.TestCase):
    def test_shared_episode_titles_use_movie_name(self):
        self.assertEqual(
            series_folder_for_items([
                {"title": "Tales of Herding Gods E1", "uploader": "Bstation"},
                {"title": "Tales of Herding Gods E2", "uploader": "Bstation"},
            ]),
            "Tales of Herding Gods",
        )

    def test_single_episode_title_still_nests_under_movie(self):
        self.assertEqual(
            series_folder_for_items([
                {"title": "Tales of Herding Gods E1", "uploader": "Bstation"},
            ]),
            "Tales of Herding Gods",
        )

    def test_bilibili_play_episodes_fall_back_to_uploader(self):
        self.assertEqual(
            series_folder_for_items([
                {
                    "title": "E1",
                    "uploader": "Tales of Herding Gods",
                    "url": "https://www.bilibili.tv/en/play/2117053/13436346",
                },
                {
                    "title": "E2",
                    "uploader": "Tales of Herding Gods",
                    "url": "https://www.bilibili.tv/en/play/2117053/13436492",
                },
            ]),
            "Tales of Herding Gods",
        )

    def test_bilibili_season_page_uses_title_as_movie_folder(self):
        self.assertEqual(
            series_folder_for_items([{
                "title": "Tales of Herding Gods",
                "url": "https://www.bilibili.tv/en/play/2117053",
            }]),
            "Tales of Herding Gods",
        )

    def test_unrelated_posts_do_not_get_a_series_folder(self):
        self.assertEqual(
            series_folder_for_items([
                {"title": "Sunset", "uploader": "Ada"},
                {"title": "Ocean", "uploader": "Ada"},
            ]),
            "",
        )

    def test_episode_leaf_prefers_ep_label(self):
        self.assertEqual(
            episode_leaf_name(
                "Tales of Herding Gods E1",
                "",
                "13436346",
                series="Tales of Herding Gods",
            ),
            "E1",
        )

    def test_expand_season_download_builds_movie_folders(self):
        entries = [
            {
                "url": "https://www.bilibili.tv/en/play/2117053/1",
                "id": "1",
                "title": "Tales of Herding Gods E1",
                "uploader": "Tales of Herding Gods",
            },
            {
                "url": "https://www.bilibili.tv/en/play/2117053/2",
                "id": "2",
                "title": "Tales of Herding Gods E2",
                "uploader": "Tales of Herding Gods",
            },
        ]
        with patch(
            "app.core.collect.list_bilibili_season_entries",
            return_value=entries,
        ):
            urls, folders = _expand_bilibili_season_downloads(
                ["https://www.bilibili.tv/en/play/2117053"],
                {},
                log=lambda *_: None,
            )
        self.assertEqual(
            urls,
            [
                "https://www.bilibili.tv/en/play/2117053/1",
                "https://www.bilibili.tv/en/play/2117053/2",
            ],
        )
        self.assertEqual(folders[urls[0]], "Tales of Herding Gods")
        self.assertEqual(folders[urls[1]], "Tales of Herding Gods")

    def test_group_series_entries_adds_movie_package(self):
        grouped = group_series_entries([
            {
                "url": "https://www.bilibili.tv/en/play/2129061/13765998",
                "id": "13765998",
                "title": "Back as Immortal Lord E1",
                "uploader": "Back as Immortal Lord",
            },
            {
                "url": "https://www.bilibili.tv/en/play/2129061/13766000",
                "id": "13766000",
                "title": "Back as Immortal Lord E2",
                "uploader": "Back as Immortal Lord",
            },
        ])
        self.assertTrue(is_series_package(grouped[0]))
        self.assertEqual(grouped[0]["title"], "Back as Immortal Lord")
        self.assertEqual(grouped[0]["url"], "https://www.bilibili.tv/en/play/2129061")
        self.assertEqual(len(grouped), 3)
        self.assertEqual(grouped[1]["series"], "Back as Immortal Lord")
        self.assertEqual(
            episode_leaf_name(
                grouped[1]["title"], "", grouped[1]["id"], series=grouped[1]["series"],
            ),
            "E1",
        )


class MediaKindArgs(unittest.TestCase):
    def test_all_kinds_extract_keep_and_thumbnail(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            media_kinds=ALL_MEDIA_KINDS,
        )
        self.assertIn("--extract-audio", args)
        self.assertIn("--keep-video", args)
        self.assertEqual(args[args.index("--audio-format") + 1], "m4a")
        self.assertIn("--write-thumbnail", args)
        self.assertEqual(args[args.index("--convert-thumbnails") + 1], "jpg")
        self.assertIn("--write-description", args)
        self.assertIn("--write-info-json", args)
        self.assertNotIn("--skip-download", args)

    def test_music_without_video_omits_keep_video(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            media_kinds={"music"},
        )
        self.assertIn("--extract-audio", args)
        self.assertNotIn("--keep-video", args)
        self.assertNotIn("--write-thumbnail", args)

    def test_video_only_omits_audio_and_thumb(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            media_kinds={"video"},
        )
        self.assertNotIn("--extract-audio", args)
        self.assertNotIn("--keep-video", args)
        self.assertNotIn("--write-thumbnail", args)
        self.assertIn("--no-write-thumbnail", args)
        self.assertIn("--no-write-info-json", args)
        self.assertIn("--no-write-description", args)
        self.assertNotIn("--skip-download", args)

    def test_image_only_skips_media_download(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            media_kinds={"image"},
        )
        self.assertIn("--write-thumbnail", args)
        self.assertIn("--skip-download", args)
        self.assertNotIn("--extract-audio", args)


class OrganizeMedia(unittest.TestCase):
    def test_moves_finished_files_out_of_kind_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = {
                "video/clip.mp4": b"x",
                "audio/song.m4a": b"x",
                "image/cover.jpg": b"x",
                "clip.mp4.part": b"x",
            }
            for rel, data in layout.items():
                path = os.path.join(folder, rel)
                os.makedirs(os.path.dirname(path) or folder, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
            organize_media_into_kinds(folder, {"video", "music", "image"})
            self.assertTrue(os.path.isfile(os.path.join(folder, "clip.mp4")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "song.m4a")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "cover.jpg")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "clip.mp4.part")))
            self.assertFalse(os.path.isdir(os.path.join(folder, "video")))
            self.assertFalse(os.path.isdir(os.path.join(folder, "audio")))
            self.assertFalse(os.path.isdir(os.path.join(folder, "image")))

    def test_moves_finished_files_into_views_kind_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            video_dir = os.path.join(folder, "Videos")
            music_dir = os.path.join(folder, "Music")
            image_dir = os.path.join(folder, "Pictures")
            docs_dir = os.path.join(folder, "Docs")
            layout = {
                "clip.mp4": b"x",
                "song.m4a": b"x",
                "cover.jpg": b"x",
                "clip.description": b"x",
            }
            for name, data in layout.items():
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
            organize_media_into_kinds(
                folder,
                {"video", "music", "image", "document"},
                {
                    "video": video_dir,
                    "music": music_dir,
                    "image": image_dir,
                    "document": docs_dir,
                },
            )
            self.assertTrue(os.path.isfile(os.path.join(video_dir, "clip.mp4")))
            self.assertTrue(os.path.isfile(os.path.join(music_dir, "song.m4a")))
            self.assertTrue(os.path.isfile(os.path.join(image_dir, "cover.jpg")))
            self.assertTrue(os.path.isfile(os.path.join(docs_dir, "clip.description")))


class RelocateSidecars(unittest.TestCase):
    def test_video_only_keeps_mp4_and_moves_sidecars(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as state:
            layout = {
                "clip [abc].mp4": b"v",
                "clip [abc].info.json": b"{}",
                "clip [abc].description": b"text",
                "clip [abc].jpg": b"x",
                "clip [abc].m4a": b"x",
            }
            for name, data in layout.items():
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
            with patch("app.core.runtime.state_dir", return_value=state):
                relocate_sidecars(folder, {"video"}, "jireel", "abc")
            self.assertTrue(os.path.isfile(os.path.join(folder, "clip [abc].mp4")))
            self.assertFalse(os.path.isfile(os.path.join(folder, "clip [abc].info.json")))
            artifact_root = os.path.join(state, "channels", "jireel", "artifacts", "abc")
            self.assertTrue(os.path.isdir(artifact_root))
            names = set(os.listdir(artifact_root))
            self.assertIn("clip [abc].info.json", names)
            self.assertIn("clip [abc].description", names)
            self.assertIn("clip [abc].jpg", names)
            self.assertIn("clip [abc].m4a", names)


class RelocateArtifacts(unittest.TestCase):
    def test_row_gets_its_own_file_from_a_shared_series_folder(self):
        from app.core.download import _report_saved_file

        events = []
        files = [os.path.join("demo", name) for name in ("Demo E1 [11].mp4", "Demo E2 [22].mp4")]
        report = lambda _url, event: events.append(event)
        _report_saved_file("https://example.com/video/22", files, report)
        _report_saved_file("https://example.com/video/33", files, report)  # Not among them.
        _report_saved_file("https://example.com/video/33", files[:1], report)  # Only candidate.
        self.assertEqual(events, [{"filepath": files[1]}, {"filepath": files[0]}])

    def test_finds_media_in_kind_subfolders(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = {
                "video/clip.mp4": b"x",
                "audio/song.m4a": b"x",
                "image/cover.jpg": b"x",
                "clip.mp4.part": b"x",
                "meta.ytdl": b"x",
            }
            for rel, data in layout.items():
                path = os.path.join(folder, rel)
                os.makedirs(os.path.dirname(path) or folder, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
            found = relocate_artifacts(folder, {"video", "music", "image"})
            names = {os.path.basename(path) for path in found}
            self.assertEqual(names, {"clip.mp4", "song.m4a", "cover.jpg"})
            self.assertTrue(os.path.isfile(os.path.join(folder, "video", "clip.mp4")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "audio", "song.m4a")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "image", "cover.jpg")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "clip.mp4.part")))


class DownloadKwargs(unittest.TestCase):
    def test_download_urls_forwards_kinds_and_source_folder(self):
        captured = {}

        def fake_one(*args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return 0

        url = "https://www.facebook.com/reel/99"
        with tempfile.TemporaryDirectory() as downloads, tempfile.TemporaryDirectory() as state:
            with patch("app.core.runtime.state_dir", return_value=state):
                with patch("app.core.download._download_one", side_effect=fake_one):
                    failures = download_urls(
                        "jireel", [url], output_root=downloads, log=lambda *_: None,
                        media_kinds={"image"},
                        source_folders={url: "My Caption"},
                    )
        self.assertEqual(failures, 0)
        self.assertEqual(captured["args"][-4], frozenset({"image"}))
        self.assertEqual(captured["args"][-3], "My Caption")
        self.assertIsNone(captured["args"][-2])
        self.assertEqual(captured["args"][-1], "jireel")


    def test_download_urls_skips_source_folder_when_grouping_disabled(self):
        captured = {}

        def fake_one(*args, **kwargs):
            captured["source_folder"] = args[-3]
            return 0

        url = "https://www.facebook.com/reel/99"
        with tempfile.TemporaryDirectory() as downloads, tempfile.TemporaryDirectory() as state:
            with patch("app.core.runtime.state_dir", return_value=state):
                with patch("app.core.download._download_one", side_effect=fake_one):
                    failures = download_urls(
                        "jireel",
                        [url],
                        output_root=downloads,
                        log=lambda *_: None,
                        group_by_source=False,
                    )
        self.assertEqual(failures, 0)
        self.assertEqual(captured["source_folder"], "")


class ItemDir(unittest.TestCase):
    def test_resolve_item_dir_keeps_an_absolute_save_folder(self):
        self.assertEqual(resolve_item_dir(r"C:\out\chan", ""), r"C:\out\chan")
        self.assertEqual(
            resolve_item_dir(r"C:\out\chan", r"D:\pins"),
            r"D:\pins",
        )
        self.assertEqual(
            resolve_item_dir(r"C:\out\chan", "caption"),
            os.path.join(r"C:\out\chan", "caption"),
        )


class DownloadLayout(unittest.TestCase):
    def test_empty_download_keeps_media_dir_under_output_root(self):
        with tempfile.TemporaryDirectory() as downloads, tempfile.TemporaryDirectory() as state:
            with patch("app.core.runtime.state_dir", return_value=state):
                failures = download_urls(
                    "jireel", [], output_root=downloads, log=lambda *_: None,
                )
            self.assertEqual(failures, 0)
            self.assertTrue(os.path.isdir(os.path.join(downloads, "jireel")))
            self.assertFalse(os.path.isfile(os.path.join(downloads, "jireel", ".downloaded.txt")))
            self.assertTrue(os.path.isdir(os.path.join(state, "channels", "jireel")))
            self.assertFalse(os.path.isfile(os.path.join(downloads, "jireel.csv")))


class InstagramCaptionFilename(unittest.TestCase):
    def test_caption_is_the_file_stem(self):
        from app.core.web_media import caption_file_stem

        self.assertEqual(
            caption_file_stem("ចំណង់ចំណូលចិត្តរបស់ខ្ញុំ", "De3YO83RM7p"),
            "ចំណង់ចំណូលចិត្តរបស់ខ្ញុំ [De3YO83RM7p]",
        )
        self.assertEqual(caption_file_stem("De3YO83RM7p", "De3YO83RM7p"), "De3YO83RM7p")

    def test_fallback_saves_instagram_with_the_caption(self):
        from app.core.web_media import download_with_fallback

        info = {
            "id": "De3YO83RM7p",
            "title": "Good morning",
            "description": "Good morning",
            "media": [("video", "https://cdn.example/reel.mp4")],
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch("app.core.web_media.extract_web_media", return_value=info):
                with patch(
                    "app.core.web_media.urllib.request.urlopen",
                    side_effect=lambda *_a, **_k: io.BytesIO(WHOLE_MP4),
                ):
                    ok = download_with_fallback(
                        "https://www.instagram.com/reel/De3YO83RM7p/",
                        folder,
                        item_id="De3YO83RM7p",
                        media_kinds={"video"},
                    )
            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(os.path.join(folder, "Good morning [De3YO83RM7p].mp4")))


class WebMediaFallbackDownload(unittest.TestCase):
    def test_drama_and_suno_fallback_downloads_when_ytdlp_unavailable(self):
        from app.core.web_media import download_with_fallback

        video_bytes = WHOLE_MP4
        audio_bytes = b"ID3fakeaudiomp3"
        html_page = (
            '<html><head>'
            '<meta property="og:title" content="Boss Episode 1" />'
            '<meta property="og:video" content="https://cdn.dramaboxdb.com/stream/ep1.mp4" />'
            '</head><body></body></html>'
        ).encode()

        class FakeResp:
            def __init__(self, data, url=""):
                self._data = data
                self._url = url

            def geturl(self):
                return self._url

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=20):
            url = request.full_url if hasattr(request, "full_url") else request
            if "dramaboxdb.com/episode/1" in url:
                return FakeResp(html_page, url)
            if url == "https://cdn.dramaboxdb.com/stream/ep1.mp4":
                return FakeResp(video_bytes, url)
            if "suno.com/song/" in url:
                return FakeResp(
                    b'<html><head><meta property="og:title" content="Neon Dreams"/></head></html>',
                    url,
                )
            if "cdn1.suno.ai/" in url and url.endswith(".mp3"):
                return FakeResp(audio_bytes, url)
            raise AssertionError(f"unexpected url {url}")

        with tempfile.TemporaryDirectory() as folder:
            with patch("app.core.web_media.urllib.request.urlopen", side_effect=fake_urlopen):
                ok_drama = download_with_fallback(
                    "https://www.dramaboxdb.com/episode/1",
                    folder,
                    item_id="ep1",
                    media_kinds={"video"},
                )
                ok_suno = download_with_fallback(
                    "https://suno.com/song/12345678-1234-1234-1234-1234567890ab",
                    folder,
                    item_id="suno1",
                    media_kinds={"music"},
                )
            self.assertTrue(ok_drama)
            self.assertTrue(ok_suno)
            self.assertTrue(os.path.isfile(os.path.join(folder, "ep1.mp4")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "suno1.mp3")))

    def test_every_social_and_drama_platform_pipeline(self):
        """Test URL detect, normalize, classify, collect, and fallback download for each platform."""
        from app.core.platforms import active_platforms
        from app.core.urls import (
            classify_source,
            detect_platform,
            extract_supported_urls,
            is_supported_source,
            normalize_source_url,
        )
        from app.core.web_media import download_with_fallback, extract_web_media

        platform_sample_urls = {
            # Social Network Sites
            "facebook": "https://www.facebook.com/reel/1001",
            "instagram": "https://www.instagram.com/reel/AbCdEf123/",
            "pinterest": "https://www.pinterest.com/pin/123456789/",
            "youtube": "https://www.youtube.com/watch?v=dQw4w9wgGcQ",
            "tiktok": "https://www.tiktok.com/@demo/video/7000000000000000001",
            "douyin": "https://www.douyin.com/video/7683008214744581018",
            "kwai": "https://www.kwai.com/@creator/video/50001",
            "snackvideo": "https://www.snackvideo.com/@creator/video/60001",
            "kuaishou": "https://www.kuaishou.com/short-video/3xabc123",
            "xiaohongshu": "https://www.xiaohongshu.com/explore/66aabbcc000000001",
            "medaltv": "https://medal.tv/games/valorant/clips/iAbCdEf",
            "threads": "https://www.threads.com/@user/post/C9xyz123",
            "suno": "https://suno.com/song/12345678-1234-1234-1234-1234567890ab",
            "twitter": "https://x.com/demo/status/1800000000000000001",
            "reddit": "https://www.reddit.com/r/videos/comments/abc123/demo_clip/",
            "dailymotion": "https://www.dailymotion.com/video/x8abcde",
            "bilibili": "https://www.bilibili.tv/en/play/2117053/13436346",
            "snapchat": "https://www.snapchat.com/spotlight/W7_EDlXWTBiXAEEniNoMPwAAY",
            "weibo": "https://weibo.com/tv/show/1034:4900000000000001",
            "twitch": "https://www.twitch.tv/videos/2100000001",
            "scraped": "https://cdn.example-stream.org/media/direct_video.mp4",
            # Movie & Drama Sites
            "dramabox": "https://www.dramaboxdb.com/episode/ep-1",
            "netshort": "https://www.netshort.com/episode/ep-1",
            "flickreels": "https://www.flickreels.net/episode/ep-1",
            "stardusttv": "https://www.stardusttv.net/episode/ep-1",
            "starshort": "https://www.starshort.tv/episode/ep-1",
            "goodshort": "https://www.goodshort.com/episode/ep-1",
            "dramawave": "https://www.mydramawave.com/episode/ep-1",
            "freereels": "https://www.free-reels.com/episode/ep-1",
            "reelshort": "https://www.reelshort.com/episodes/ep-1",
            "hongguo": "https://www.hongguoduanju.com/episode/ep-1",
            "idrama": "https://www.idrama.video/episode/ep-1",
            "bilitv": "https://www.bilitv.com/en/play/2117053/13436346",
            "wetv": "https://wetv.vip/en/play/abc123/ep1",
            "iqiyi": "https://www.iq.com/play/abc123",
            "dramabite": "https://www.dramabite.media/episode/ep-1",
            "vigloo": "https://www.vigloo.com/episode/ep-1",
            "kisskh": "https://kisskh.org/Drama/Demo/Episode-1?id=1&ep=1",
            "flextv": "https://www.flextv.cc/episode/ep-1",
            "melolo": "https://melolo.org/episode/ep-1",
            "kolabkhmer": "https://www.kolabkhmer.com/episode/ep-1",
        }

        catalog_ids = [entry["id"] for entry in active_platforms()]
        self.assertEqual(set(platform_sample_urls), set(catalog_ids))

        fake_mp4 = WHOLE_MP4
        fake_mp3 = b"ID3fakemp3audio"

        class FakeResp:
            def __init__(self, data, url=""):
                self._data = data
                self._url = url

            def geturl(self):
                return self._url

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=20):
            req_url = request.full_url if hasattr(request, "full_url") else request
            if req_url.endswith(".mp4"):
                return FakeResp(fake_mp4, req_url)
            if req_url.endswith(".mp3"):
                return FakeResp(fake_mp3, req_url)
            page = (
                "<html><head>"
                '<meta property="og:title" content="Sample Title" />'
                '<meta property="og:video" content="https://cdn.test.local/media/stream.mp4" />'
                "</head><body></body></html>"
            ).encode()
            return FakeResp(page, req_url)

        with tempfile.TemporaryDirectory() as folder:
            with patch("app.core.web_media.urllib.request.urlopen", side_effect=fake_urlopen):
                for platform_id, url in platform_sample_urls.items():
                    with self.subTest(platform=platform_id, url=url):
                        self.assertEqual(detect_platform(url), platform_id)
                        self.assertTrue(is_supported_source(url))
                        normalized = normalize_source_url(url)
                        self.assertTrue(normalized.startswith("https://"))
                        self.assertEqual(extract_supported_urls(f"check {url} now"), [normalized])
                        self.assertEqual(classify_source(normalized), "single")
                        info = extract_web_media(normalized)
                        self.assertIsNotNone(info)
                        self.assertTrue(info["media"])
                        ok = download_with_fallback(
                            normalized,
                            folder,
                            item_id=f"item_{platform_id}",
                            media_kinds={"video", "music"},
                        )
                        self.assertTrue(ok)
                        ext = ".mp3" if platform_id == "suno" else ".mp4"
                        saved = [
                            name for name in os.listdir(folder)
                            if name.endswith(ext) and (
                                name.startswith(f"item_{platform_id}")
                                or f"[item_{platform_id}]" in name
                            )
                        ]
                        self.assertTrue(saved, platform_id)


class TikTokMissingFileHint(unittest.TestCase):
    def test_logged_out_short_drama_asks_for_cookies(self):
        line = "ERROR: [TikTok] 7694487175114624274: No video formats found!"
        hint = tiktok_missing_file_hint(line)
        self.assertIn("Settings → Cookies", hint)
        self.assertIn("Chrome", hint)

    def test_configured_cookies_point_at_the_login(self):
        line = "ERROR: [TikTok] 1: No video formats found!"
        hint = tiktok_missing_file_hint(line, cookies_browser="chrome")
        self.assertIn("Settings → Cookies", hint)
        self.assertNotIn("close Chrome", hint)

    def test_other_errors_stay_quiet(self):
        self.assertEqual(tiktok_missing_file_hint("ERROR: Unsupported URL"), "")


class BrowserCookieHint(unittest.TestCase):
    def test_dpapi_failure_asks_for_a_cookie_paste(self):
        hint = browser_cookie_hint(
            "ERROR: Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"
        )
        self.assertIn("Cookie / cURL", hint)
        self.assertIn("Firefox", hint)

    def test_missing_firefox_profile_says_to_install_it(self):
        hint = browser_cookie_hint(
            "ERROR: could not find firefox cookies database in 'C:\\Users\\Lufy\\AppData\\Roaming\\Mozilla\\Firefox\\Profiles'"
        )
        self.assertIn("Firefox is not installed", hint)


if __name__ == "__main__":
    unittest.main()
