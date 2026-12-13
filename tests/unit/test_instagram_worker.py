"""Instagram in the worker: yt-dlp commands, carousels and photo posts, author, duration by ffprobe."""

import subprocess
from pathlib import Path

import pytest

from unit import test_worker_pipeline as base

URL = "https://www.instagram.com/reel/DAbc_12-xY9/"
CAPTION = "Рецепт окрошки #окрошка"
AUDIO = {"vcodec": "none", "acodec": "mp4a.40.5"}
VIDEO = {"acodec": "none", "vcodec": "avc1"}

env = base.env


def single(**over):
    info = {
        "_type": "video", "formats": [AUDIO, VIDEO], "uploader": "Display Name", "channel": "nick",
        "title": "Video by nick", "description": CAPTION, "tags": [],
    }
    info.update(over)
    return info


def playlist(entry_formats, **over):
    info = {
        "_type": "playlist", "title": "Post by nick", "uploader": "Display Name", "channel": "nick",
        "description": CAPTION,
        "entries": [{"title": f"Video {i}", "formats": f} for i, f in enumerate(entry_formats, 1)],
    }
    info.update(over)
    return info


class IgEnv(base.Env):
    """Add the -J info call and ffprobe to the fake subprocess.run."""

    def subprocess_run(self, cmd, *a, **kw):
        argv = [str(c) for c in cmd]
        if "ffprobe" not in argv[0]:
            # The base fake knows the info stage by --dump-json only.
            fake = [*cmd, "--dump-json"] if "-J" in argv else cmd
            try:
                return super().subprocess_run(fake, *a, **kw)
            finally:
                self.calls[-1] = (cmd, kw)
        self.calls.append((cmd, kw))
        if self.probe == "missing":
            raise FileNotFoundError("ffprobe")
        if self.probe == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout") or 1)
        if self.probe == "rc":
            if kw.get("check"):
                raise subprocess.CalledProcessError(1, cmd, output=base.Out(""), stderr=base.Out("bad file"))
            return subprocess.CompletedProcess(cmd, 1, base.Out(""), base.Out("bad file"))
        return subprocess.CompletedProcess(cmd, 0, base.Out(self.probe + "\n"), base.Out(""))

    def run_ig(self, **kw):
        return self.p.run(URL, [], source="instagram", **kw)

    def argvs(self):
        return [[str(a) for a in c] for c, _ in self.calls]

    def downloads(self):
        return [c for c in self.argvs() if "-o" in c and "ffmpeg" not in c[0]]

    def probes(self):
        return [c for c in self.argvs() if "ffprobe" in c[0]]


@pytest.fixture
def ig(env, monkeypatch):
    env.__class__ = IgEnv
    env.info = single()
    env.probe = "42.000000"
    monkeypatch.setattr(subprocess, "run", env.subprocess_run)
    return env


def value_of(argv, flag):
    return argv[argv.index(flag) + 1]


def test_run_instagram_info_command_uses_single_json_without_format_errors(ig):
    ig.run_ig()

    info = ig.argvs()[0]
    assert {"-J", "--ignore-no-formats-error", "--no-download"} <= set(info)
    assert "--dump-json" not in info
    assert info[info.index("--") + 1] == URL


def test_run_instagram_single_video_downloads_best_audio(ig):
    ig.run_ig()

    (cmd,) = ig.downloads()
    assert value_of(cmd, "-f") == "bestaudio/best"
    assert value_of(cmd, "--max-filesize") == "500M"
    assert "--playlist-items" not in cmd
    assert cmd[cmd.index("--") + 1] == URL


def test_run_instagram_single_video_returns_transcript_and_no_title(ig):
    result = ig.run_ig()

    assert result.transcript == "Привет, это тестовая речь"
    assert result.title is None


@pytest.mark.parametrize("formats,item", [
    ([[AUDIO, VIDEO], []], "1"),
    ([[], [], [AUDIO, VIDEO], [AUDIO, VIDEO]], "3"),
], ids=["first", "third"])
def test_run_instagram_carousel_downloads_first_entry_with_formats(ig, formats, item):
    ig.info = playlist(formats)

    ig.run_ig()

    (cmd,) = ig.downloads()
    assert value_of(cmd, "--playlist-items") == item
    assert value_of(cmd, "-f") == "bestaudio/best"


def test_run_instagram_carousel_takes_author_and_caption_from_the_post(ig):
    ig.info = playlist([[], [AUDIO, VIDEO]])

    result = ig.run_ig()

    assert (result.author, result.title) == ("nick", None)
    assert CAPTION in base.user_prompt(ig.llm_calls[0])


@pytest.mark.parametrize("info", [
    playlist([[], [], []]),
    playlist([]),
    single(formats=[]),
], ids=["photo_carousel", "empty_playlist", "single_photo"])
def test_run_instagram_photo_post_raises_photo_unsupported_without_download(ig, info):
    ig.info = info

    with pytest.raises(ig.p.PipelineError) as ei:
        ig.run_ig()

    assert ei.value.code == "photo_unsupported" and not ei.value.transient
    assert ig.downloads() == [] and ig.llm_calls == []
    assert base.leftovers(ig) == []


def test_run_instagram_info_failure_is_transient_download_failed(ig):
    ig.fail["info"] = "rc"

    with pytest.raises(ig.p.PipelineError) as ei:
        ig.run_ig()

    assert ei.value.code == "download_failed" and ei.value.transient


@pytest.mark.parametrize("over,author", [
    ({}, "nick"),
    ({"channel": ""}, "Display Name"),
    ({"channel": None}, "Display Name"),
    ({"channel": None, "uploader": None}, None),
], ids=["channel", "empty_channel", "no_channel", "neither"])
def test_run_instagram_author_is_channel_then_uploader(ig, over, author):
    ig.info = single(**over)

    assert ig.run_ig().author == author


def test_run_instagram_without_duration_probes_the_downloaded_file(ig):
    result = ig.run_ig()

    assert result.duration_sec == 42
    (probe,) = ig.probes()
    assert probe[1:-1] == ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    assert Path(probe[-1]).is_relative_to(ig.base)
    argvs = ig.argvs()
    assert argvs.index(ig.downloads()[0]) < argvs.index(probe)


def test_run_instagram_with_duration_in_info_does_not_probe(ig):
    ig.info = single(duration=20)

    assert ig.run_ig().duration_sec == 20
    assert ig.probes() == []


def test_run_instagram_probed_duration_over_limit_is_too_long(ig):
    ig.probe = "1801.000000"

    with pytest.raises(ig.p.PipelineError) as ei:
        ig.run_ig()

    assert ei.value.code == "too_long"
    assert ig.whisper_calls == [] and ig.llm_calls == []
    assert base.leftovers(ig) == []


def test_run_instagram_probed_duration_exactly_limit_is_allowed(ig):
    ig.probe = "1800.000000"

    assert ig.run_ig().duration_sec == 1800


def test_run_instagram_probed_duration_reaches_the_transcription_limit(ig, monkeypatch):
    seen = []
    real = ig.p.transcribe

    def spy(audio, duration=None, **kw):
        seen.append(duration)
        return real(audio, duration, **kw)

    monkeypatch.setattr(ig.p, "transcribe", spy)

    ig.run_ig()

    assert seen == [42]


@pytest.mark.parametrize("probe", ["rc", "timeout", "missing", "N/A", ""])
def test_run_instagram_ffprobe_failure_leaves_duration_empty(ig, probe):
    ig.probe = probe

    result = ig.run_ig()

    assert result.duration_sec is None
    assert result.transcript
    assert len(ig.probes()) == 1


# TikTok must stay as it was.


def test_run_tiktok_keeps_commands_and_uses_uploader_as_author(ig):
    ig.info = {"title": "Title", "uploader": "alice", "channel": "Alice Display", "duration": 30}

    result = ig.p.run(base.URL, [])

    info = ig.argvs()[0]
    assert {"--dump-json", "--no-download", "--no-playlist"} <= set(info) and "-J" not in info
    (cmd,) = ig.downloads()
    assert value_of(cmd, "-f") == "best[ext=mp4]"
    assert (result.title, result.author, result.duration_sec) == ("Title", "alice", 30)
    assert ig.probes() == []
