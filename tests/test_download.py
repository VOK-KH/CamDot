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
        self.assertEqual(args[args.index("--output") + 1], OUTPUT_TEMPLATE)
        self.assertEqual(args[args.index("--paths") + 1], "home:out")
        self.assertIn("--continue", args)
        self.assertIn("--no-overwrites", args)
        self.assertEqual(args[args.index("-f") + 1], FORMAT_SELECTOR)

    def test_custom_filename_template_is_used(self):
        args = _yt_dlp_args(
            "https://www.facebook.com/reel/1", "out", 8, "out/.downloaded.txt",
            filename_template="%(id)s.%(ext)s",
        )
        self.assertEqual(args[args.index("--output") + 1], "%(id)s.%(ext)s")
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

    def test_quality_goes_by_the_short_side_so_tall_videos_stay_full_size(self):
        from yt_dlp import YoutubeDL, parse_options

        def chosen(quality, sizes):
            args = _yt_dlp_args(
                "https://www.tiktok.com/@user/video/1", "out", 8, "out/.downloaded.txt",
                video_quality=quality, media_kinds=["video"],
            )
            picks = [args[i + j] for i, item in enumerate(args) if item in ("-f", "-S") for j in (0, 1)]
            options = {**parse_options(picks).ydl_opts, "quiet": True}
            formats = [
                {"format_id": f"{w}x{h}", "url": "http://127.0.0.1/x", "ext": "mp4", "width": w,
                 "height": h, "vcodec": "avc1", "acodec": "mp4a"} for w, h in sizes
            ]
            with YoutubeDL(options) as ydl:
                return ydl.process_ie_result({
                    "id": "1", "title": "x", "extractor": "t", "extractor_key": "T",
                    "webpage_url": "http://127.0.0.1/", "formats": formats}, download=False)["format_id"]

        tall = [(576, 1024), (720, 1280), (1080, 1920), (2160, 3840)]
        self.assertEqual("1080x1920", chosen("1080p", tall))
        self.assertEqual("720x1280", chosen("720p", tall))
        self.assertEqual("2160x3840", chosen("best", tall))
        self.assertEqual("1920x1080", chosen("1080p", [(h, w) for w, h in tall]))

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


class PlatformPages(unittest.TestCase):
    """What the live check of every platform turned up."""

    def _feed(self, url, html, log=None):
        from app.core import web_media
        with patch.object(web_media, "fetch_text", return_value=(html, url)):
            return web_media.extract_web_feed(url, log=log)

    def _media(self, url, html):
        from app.core import web_media
        with patch.object(web_media, "fetch_text", return_value=(html, url)):
            return web_media.extract_web_media(url) or {}

    def _saved(self, url, info, kinds):
        from app.core import web_media
        lines = []
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(web_media, "extract_web_media", return_value=info), \
                    patch.object(web_media, "download_to_file", side_effect=AssertionError("no download")):
                done = web_media.download_with_fallback(
                    url, folder, media_kinds=kinds, log=lines.append)
        return done, " ".join(lines)

    def test_a_long_folder_does_not_cut_the_file_name(self):
        from yt_dlp import YoutubeDL, parse_options
        folder = os.path.abspath(os.path.join("x" * 60, "y" * 60, "z" * 30))
        args = _yt_dlp_args("https://medal.tv/games/a/clips/b", folder, 8, "a.txt")
        picks = [args[args.index(flag) + i] for flag in ("--paths", "--output", "--trim-filenames") for i in (0, 1)]
        with YoutubeDL(parse_options(picks).ydl_opts) as ydl:
            path = ydl.prepare_filename({"id": "b", "ext": "mp4", "title": "My clip", "description": "My clip"})
        self.assertEqual(path, os.path.join(folder, "My clip [b].mp4"))

    def test_listing_keeps_the_pasted_episode_and_only_its_series(self):
        links = "".join(f'<a href="{href}">{label}</a>' for href, label in (
            ("#main-content", "Skip"),
            ("/episodes/episode-2-boss-ABC", "Next Episode ->"),
            ("/episodes/episode-3-boss-ABC", "3"),
            ("/th/episodes/episode-1-boss-ABC", "Thai"),
            ("/episodes/episode-1-other-XYZ", "Other drama"),
        ))
        rows = self._feed("https://www.flextv.cc/episodes/episode-1-boss-ABC",
                          f"<title>Boss</title>{links}")
        self.assertEqual([r["title"] for r in rows], ["Boss E1", "Boss E2", "Boss E3"])
        self.assertTrue(rows[0]["url"].endswith("/episode-1-boss-ABC"))

    def test_netshort_lists_free_episodes_and_reads_the_page_stream(self):
        html = (
            '<title>No Thanks | NetShort</title><a href="/ja/episode/x-9">JA</a>'
            'data=\\"videoEpisodeInfos\\":[{\\"episodeId\\":\\"7\\",\\"episodeNo\\":1,\\"isLock\\":false},'
            '{\\"episodeId\\":\\"8\\",\\"episodeNo\\":2,\\"isLock\\":true}],'
            '\\"playVoucher\\":\\"https://cdn.netshort.com/a?x=1\\u0026y=2\\"'
        )
        url = "https://netshort.com/episode/no-thanks-21"
        log = []
        rows = self._feed(url, html, log=log.append)
        self.assertEqual([(r["title"], r["url"]) for r in rows], [("No Thanks E1", url)])
        self.assertIn("1 locked", log[0])
        self.assertEqual(self._media(url, html)["media"][0], ("video", "https://cdn.netshort.com/a?x=1&y=2"))

    def test_site_sounds_are_not_the_post(self):
        html = (
            '<meta property="og:image" content="https://cdn.x/photo.jpg"/>'
            '"https://static.cdninstagram.com/rsrc.php/yZ/r/beep.mp3"'
        )
        media = self._media("https://www.threads.com/@nasa/post/A1", html)["media"]
        self.assertEqual(media, [("image", "https://cdn.x/photo.jpg")])

    def test_a_song_link_is_one_song(self):
        html = '<a href="/song/12345678-1234-1234-1234-1234567890ab">other</a>'
        self.assertEqual([], self._feed(
            "https://suno.com/song/22345678-1234-1234-1234-1234567890ab", html))

    def test_a_cover_is_not_an_episode(self):
        info = {"id": "e", "title": "Boss", "media": [("image", "https://cdn.x/cover.jpg")]}
        done, log = self._saved("https://www.vigloo.com/en/video/1", info, {"video", "image"})
        self.assertFalse(done)
        self.assertIn("locked", log)

    def test_a_picture_post_is_not_a_saved_video(self):
        info = {"id": "e", "title": "Photo", "media": [("image", "https://cdn.x/a.jpg")]}
        done, log = self._saved("https://www.threads.com/@a/post/1", info, {"video"})
        self.assertFalse(done)
        self.assertIn("only pictures", log)

    def test_photo_post_on_x_never_takes_a_video_from_the_page(self):
        from app.core import download
        lines = []
        payload = json.dumps({"tweet": {"media": {"photos": [{"url": "https://pbs.twimg.com/a.jpg"}]}}})
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(download, "_http_open", return_value=io.BytesIO(payload.encode())), \
                patch.object(download.subprocess, "Popen") as popen, \
                patch.object(download, "download_with_fallback") as fallback:
            popen.return_value.stdout = io.BytesIO(b"")
            popen.return_value.wait.return_value = 1
            code = download._download_one(
                "https://x.com/a/status/12", folder, 1, "", "", lines.append, lambda *_: None,
                None, download._ProcessGroup(), media_kinds={"video"}, channel="c")
        self.assertEqual(code, 1)
        fallback.assert_not_called()
        self.assertIn("only pictures", " ".join(lines))

    def test_preview_picture_is_not_chosen_over_the_video(self):
        from yt_dlp import YoutubeDL, parse_options
        args = _yt_dlp_args("https://weibo.com/1/a", "out", 8, "a.txt", video_quality="360p")
        picks = [args[args.index(flag) + i] for flag in ("-f", "-S") for i in (0, 1)]
        formats = [
            {"format_id": "cover", "url": "http://127.0.0.1/a", "ext": "jpg", "width": 320, "height": 180},
            {"format_id": "video", "url": "http://127.0.0.1/b", "ext": "mp4", "width": 1280, "height": 720,
             "vcodec": "avc1", "acodec": "mp4a"},
        ]
        with YoutubeDL({**parse_options(picks).ydl_opts, "quiet": True}) as ydl:
            info = ydl.process_ie_result({
                "id": "1", "title": "x", "extractor": "t", "extractor_key": "T",
                "webpage_url": "http://127.0.0.1/", "formats": formats}, download=False)
        self.assertEqual(info["format_id"], "video")

    def test_known_size_is_chosen_over_an_original_of_unknown_size(self):
        from yt_dlp import YoutubeDL, parse_options
        args = _yt_dlp_args("https://www.xiaohongshu.com/explore/1", "out", 8, "a.txt", video_quality="360p")
        picks = [args[args.index(flag) + i] for flag in ("-f", "-S") for i in (0, 1)]
        formats = [
            {"format_id": "0", "url": "http://127.0.0.1/a", "ext": "mp4", "width": 720, "height": 1280,
             "vcodec": "h264", "acodec": "aac"},
            {"format_id": "direct", "url": "http://127.0.0.1/b", "ext": "mp4"},
        ]
        with YoutubeDL({**parse_options(picks).ydl_opts, "quiet": True}) as ydl:
            info = ydl.process_ie_result({
                "id": "1", "title": "x", "extractor": "t", "extractor_key": "T",
                "webpage_url": "http://127.0.0.1/", "formats": formats}, download=False)
        self.assertEqual(info["format_id"], "0")

    def test_scrambled_song_is_not_saved_and_its_cover_does_not_count(self):
        from app.core import web_media
        info = {"id": "s", "title": "Mine", "media": [
            ("music", "https://cdn.x/s.m4a"), ("image", "https://cdn.x/s.jpg")]}
        lines = []

        def fetch(media_url, path, *, validate, **_kwargs):
            with open(path, "wb") as handle:
                handle.write(b"\x88\xb9\x07\xd2" * 64)
            if not validate(path):
                raise web_media.MediaError("the file arrived damaged or incomplete")
            return 256

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(web_media, "extract_web_media", return_value=info), \
                patch.object(web_media, "download_to_file", side_effect=fetch):
            done = web_media.download_with_fallback(
                "https://suno.com/song/s", folder, media_kinds={"music", "image"}, log=lines.append)
            self.assertFalse(any(name.endswith(".m4a") for name in os.listdir(folder)))
        self.assertFalse(done)
        self.assertIn("SUNO protects", " ".join(lines))

    def test_song_uses_the_address_on_its_page(self):
        song = "12345678-1234-1234-1234-1234567890ab"
        html = f'<title>Mine</title>"https://cdn.x/sil-100.mp3" "https://d2.cloudfront.net/1/clip/{song}.m4a"'
        media = self._media(f"https://suno.com/song/{song}", html)["media"]
        self.assertEqual(media[0], ("music", f"https://d2.cloudfront.net/1/clip/{song}.m4a"))

    def test_another_site_is_told_only_where_the_visitor_came_from(self):
        from app.core.web_media import _referer_for
        page = "https://melolo.com/dramas/a/ep1"
        self.assertEqual(_referer_for("https://v.melolo.com/x.mp4", page), "https://melolo.com/")
        self.assertEqual(_referer_for("https://melolo.com/x.mp4", page), page)

    def test_links_with_other_letters_fit_in_a_header(self):
        from app.core.web_media import _origin_headers
        value = _origin_headers("https://a.b/", {"Referer": "https://a.b/不/x%20y?q=1&r=2"})["Referer"]
        self.assertEqual(value, "https://a.b/%E4%B8%8D/x%20y?q=1&r=2")

    def test_stream_goes_to_ytdlp_when_ffmpeg_refuses_it(self):
        from app.core import web_media
        tools = []

        def run(cmd, _stop):
            tools.append("yt_dlp" if "yt_dlp" in cmd else "ffmpeg")
            if tools[-1] == "ffmpeg":
                return False
            with open(cmd[cmd.index("--output") + 1], "wb") as handle:
                handle.write(WHOLE_MP4)
            return True

        with tempfile.TemporaryDirectory() as folder:
            dest = os.path.join(folder, "a.mp4.part")
            with patch.object(web_media, "_run_quietly", side_effect=run):
                self.assertTrue(web_media._download_hls_with_ffmpeg("https://a.b/x.m3u8", dest))
            self.assertEqual(os.listdir(folder), ["a.mp4.part"])
        self.assertEqual(tools, ["ffmpeg", "yt_dlp"])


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
