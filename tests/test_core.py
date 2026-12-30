import io
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from types import SimpleNamespace
from fastapi.testclient import TestClient
from PIL import Image

from metamusic import identify, tags, vault
from metamusic.api import create_app
from metamusic.compare import LocalIndex
from metamusic.catalog import Catalog, Throttle, fingerprint
from metamusic.db import Database
from metamusic.exporter import check_template, relative_path
from metamusic.youtube import cookie_from_text

_png = io.BytesIO()
Image.new("RGB", (8, 8), "#c04020").save(_png, "PNG")
PNG = _png.getvalue()

RECORDING = {
    "id": "11111111-1111-1111-1111-111111111111",
    "title": "Blue Harbour",
    "length": 20000,
    "artist-credit": [{"name": "The Testers", "joinphrase": ""}],
    "isrcs": ["GBAAA0000001"],
    "genres": [{"name": "indie rock", "count": 4}, {"name": "pop", "count": 1}],
    "releases": [
        {"id": "comp", "title": "Now Hits", "status": "Official", "date": "1999",
         "artist-credit": [{"name": "Various Artists"}],
         "release-group": {"id": "g2", "primary-type": "Album", "secondary-types": ["Compilation"]},
         "media": [{"position": 1, "track-count": 40, "tracks": [{"position": 33}]}]},
        {"id": "album", "title": "Tides", "status": "Official", "date": "2001-05-01",
         "artist-credit": [{"name": "The Testers"}],
         "release-group": {"id": "g1", "primary-type": "Album", "secondary-types": []},
         "media": [{"position": 1, "track-count": 10, "tracks": [{"position": 3}]}]},
    ],
}


def make_audio(path: Path, **meta) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    args = [a for k, v in meta.items() for a in ("-metadata", f"{k}={v}")]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "aevalsrc='0.3*sin(2*PI*(220+40*floor(t))*t)':d=20", *args, str(path)], check=True)
    return path


class FakeServices:
    def __init__(self):
        self.score = 0.98
        self.acoustid_error = None
        self.down = False
        self.reject_next = 0
        self.recordings = {RECORDING["id"]: RECORDING}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if self.down:
            return httpx.Response(503)
        if host == "musicbrainz.org" and self.reject_next:
            self.reject_next -= 1
            return httpx.Response(503)
        if host == "api.acoustid.org":
            if self.acoustid_error:
                return httpx.Response(400, json={"status": "error", "error": self.acoustid_error})
            return httpx.Response(200, json={"status": "ok", "results": [{
                "id": "a", "score": self.score, "recordings": [
                    {"id": r["id"], "title": r["title"], "duration": r["length"] / 1000,
                     "sources": 50, "artists": [{"name": r["artist-credit"][0]["name"]}]}
                    for r in self.recordings.values()]}]})
        if host == "coverartarchive.org":
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        if path == "/ws/2/recording":
            return httpx.Response(200, json={"recordings": list(self.recordings.values())})
        found = self.recordings.get(path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=found) if found else httpx.Response(404)


def yt(video_id, title, artist, seconds, **extra):
    return {"videoId": video_id, "title": title, "artists": [{"name": artist, "id": "x"}],
            "album": {"name": "Album", "id": "y"}, "duration_seconds": seconds,
            "thumbnails": [{"url": "https://lh3.example/abc=w60-h60-l90"}], "isAvailable": True, **extra}


class FakeYouTube:
    def __init__(self):
        self.signed_in = True
        self.broken = set()
        self.library = [yt("lib1", "Blue Harbour", "The Testers", 21), yt("lib2", "Not Owned", "Someone", 200)]
        self.liked = [yt("lib1", "Blue Harbour", "The Testers", 21), yt("like1", "Blue Harbour (Live)", "The Testers", 60)]
        self.playlists = {"PL1": ("Road trip", [yt("lib2", "Not Owned", "Someone", 200), {"videoId": None, "title": "Gone"}])}
        self.history = [yt("lib2", "Not Owned", "Someone", 200, played="Today"),
                        yt("lib1", "Blue Harbour", "The Testers", 21, played="This week")]

    def _check(self, name):
        if name in self.broken:
            raise KeyError("changed layout")

    def get_account_info(self):
        if not self.signed_in:
            raise KeyError("accountName")
        return {"accountName": "Tester", "channelHandle": "@tester", "accountPhotoUrl": "https://x"}

    def get_library_songs(self, limit, order):
        self._check("library")
        return self.library

    def get_liked_songs(self, limit):
        self._check("liked")
        return {"tracks": self.liked}

    def get_library_playlists(self, limit):
        return [{"playlistId": "LM", "title": "Liked Music"},
                *({"playlistId": k, "title": v[0]} for k, v in self.playlists.items())]

    def get_playlist(self, playlist_id, limit):
        self._check(playlist_id)
        return {"tracks": self.playlists[playlist_id][1]}

    def get_history(self):
        return self.history


@pytest.fixture
def env(tmp_path):
    services = FakeServices()
    youtube = FakeYouTube()
    catalog = Catalog(transport=httpx.MockTransport(services))
    catalog._musicbrainz = catalog._acoustid = Throttle(0)
    catalog.retry_wait = 0
    db = Database(tmp_path / "test.db")
    inbox, export = tmp_path / "inbox", tmp_path / "export"
    inbox.mkdir()
    app = create_app(db, catalog, run_worker=False, cache=tmp_path / "cache",
                     youtube_client=lambda headers: youtube)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.put("/api/settings", json={
            "inbox": str(inbox), "export": str(export), "acoustid_key": "k"})
        assert response.status_code == 200, response.text
        app.state.worker.settle = 0
        yield type("Env", (), dict(
            services=services, db=db, inbox=inbox, export=export, client=client,
            worker=app.state.worker, library=app.state.library,
            youtube=app.state.youtube, fake_youtube=youtube,
            collection=app.state.collection, checkup=app.state.checkup))
    db.close()


def scan(env):
    env.worker.scan(env.db.settings())
    return env.worker.scan(env.db.settings())


def test_fingerprint_is_real(tmp_path):
    assert fingerprint(make_audio(tmp_path / "a.mp3")).startswith("AQ")


@pytest.mark.parametrize("ext", ["mp3", "flac", "m4a", "ogg", "opus", "wav", "aiff"])
def test_tags_round_trip(tmp_path, ext):
    path = make_audio(tmp_path / f"a.{ext}")
    meta = {**identify.build_metadata(RECORDING, {}), "title": "Tum Hi Ho तुम"}
    fields = ["title", "artist", "album", "albumartist", "date", "track", "disc", "genre",
              "isrc", "musicbrainz"]
    tags.write(path, meta, fields, (PNG, "image/png"))
    got = tags.read(path)
    assert got["has_art"]
    assert got["tags"] == {
        "title": "Tum Hi Ho तुम", "artist": "The Testers", "album": "Tides",
        "albumartist": "The Testers", "date": "2001-05-01", "genre": "Indie Rock",
        "isrc": "GBAAA0000001", "track": 3, "disc": 1}
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:a",
                    "-f", "null", "-"], check=True)


def test_disabled_fields_keep_existing_values(tmp_path):
    path = make_audio(tmp_path / "a.mp3", genre="My Genre", title="Old")
    tags.write(path, {"title": "New", "genre": "Pop"}, ["title"], None)
    got = tags.read(path)["tags"]
    assert (got["title"], got["genre"]) == ("New", "My Genre")


@pytest.mark.parametrize("a,b,same", [
    ("Song (Official Video)", "Song", True),
    ("Song - Remastered 2011", "Song", True),
    ("Song (feat. Someone)", "Song", True),
    ("Beyoncé", "Beyonce", True),
    ("Song (Live)", "Song", False),
    ("Song (Acoustic Remix)", "Song", False),
    ("तुम ही हो", "तेम हे हू", False),
])
def test_title_similarity(a, b, same):
    assert (identify.title_similarity(a, b) > 0.95) is same


@pytest.mark.parametrize("name,title,artist,track", [
    ("01 - The Testers - Blue Harbour", "Blue Harbour", "The Testers", 1),
    ("03. Blue Harbour", "Blue Harbour", None, 3),
    ("99 Problems", "99 Problems", None, None),
    ("Track 01", None, None, None),
])
def test_filename_hints(tmp_path, name, title, artist, track):
    hints = identify.build_hints(tmp_path / f"{name}.mp3", tmp_path, {})
    assert (hints["title"], hints["artist"], hints["track"]) == (title, artist, track)


def test_release_choice():
    assert identify.build_metadata(RECORDING, {})["album"] == "Tides"
    assert identify.build_metadata(RECORDING, {"album": "Now Hits"})["album"] == "Now Hits"


def test_ambiguous_match_is_held_back():
    def cand(id_, title, conf, sources=10):
        return {"meta": {"mb_recording": id_, "title": title, "artist": "A"},
                "confidence": conf, "sources": sources}
    assert identify.rank([cand("1", "One", .95), cand("2", "Other", .94)])[0]["confidence"] == 0.8
    assert identify.rank([cand("1", "One", .95), cand("2", "One", .94)])[0]["confidence"] == 0.95
    assert identify.rank([cand("1", "One", .95, 500), cand("2", "Other", .94, 1)])[0]["confidence"] == 0.95


def test_text_matches_are_ordered_by_length_then_album():
    def recording(id_, seconds, album, kinds=()):
        return {**RECORDING, "id": id_, "length": seconds and seconds * 1000, "releases": [{
            "id": id_, "title": album, "status": "Official",
            "release-group": {"primary-type": "Album", "secondary-types": list(kinds)}}]}

    hints = {"title": "Blue Harbour", "artist": "The Testers", "album": None}
    ranked = identify.rank([identify._candidate(r, hints, 200) for r in (
        recording("short", 90, "Tides"), recording("mix", 200, "Hits", ["Compilation"]),
        recording("unknown", None, "Tides"), recording("right", 200, "Tides"))])
    assert [c["meta"]["mb_recording"] for c in ranked] == ["right", "mix", "unknown", "short"]
    assert all(c["confidence"] <= 0.8 for c in ranked)


def test_paths_are_safe():
    meta = {"title": 'What? / "Now"', "artist": "AC/DC", "albumartist": "AC/DC",
            "album": "..", "track": 1, "disc": 2, "disc_total": 2}
    path = relative_path("{albumartist}/{album}/{track} - {title}", meta, ".MP3")
    assert path.parts == ("AC_DC", "2-01 - What_ _ _Now_.mp3")
    assert relative_path("{track} - {title}", {"title": "CON"}, ".mp3").name == "_CON.mp3"
    with pytest.raises(ValueError):
        check_template("{nope}/{title}")


def test_auto_export_and_undo(env):
    source = make_audio(env.inbox / "rip" / "x.mp3", title="blue harbour", artist="Testers")
    original = source.read_bytes()
    assert scan(env) == 1
    assert env.worker.step()
    job = env.client.get("/api/jobs").json()[0]
    assert job["status"] == "done", job
    exported = env.export / "The Testers" / "Tides" / "03 - Blue Harbour.mp3"
    assert exported.is_file()
    assert source.read_bytes() == original
    assert scan(env) == 0

    entry = env.client.get("/api/history").json()[0]
    assert entry["before"]["title"] == "blue harbour" and entry["after"]["title"] == "Blue Harbour"
    assert env.client.post(f"/api/history/{entry['id']}/undo").status_code == 200
    assert not exported.exists() and env.export.is_dir() and not any(env.export.iterdir())
    assert env.client.get("/api/jobs").json()[0]["status"] == "review"
    assert env.client.post(f"/api/history/{entry['id']}/undo").status_code == 409


def test_undo_refuses_to_delete_only_copy(env):
    source = make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    source.unlink()
    entry = env.client.get("/api/history").json()[0]
    assert env.client.post(f"/api/history/{entry['id']}/undo").status_code == 409
    assert Path(entry["export_path"]).is_file()


def test_conflicting_tags_go_to_review_then_approve(env):
    make_audio(env.inbox / "x.flac", title="Something Else", artist="Nobody")
    scan(env)
    env.worker.step()
    job = env.client.get("/api/jobs?status=review").json()[0]
    assert job["confidence"] < 0.85
    assert env.client.post(f"/api/jobs/{job['id']}/approve", json={"candidate": 9}).status_code == 422
    env.client.post("/api/worker/pause")
    assert env.client.post(f"/api/jobs/{job['id']}/approve", json={"candidate": 0}).status_code == 200
    assert env.worker.step()
    assert env.db.job(job["id"])["status"] == "done"
    assert env.db.query("SELECT * FROM history")[0]["approved_by"] == "you"


def test_text_match_without_key_never_auto_exports(env):
    env.client.put("/api/settings", json={"acoustid_key": ""})
    make_audio(env.inbox / "The Testers - Blue Harbour.mp3")
    scan(env)
    env.worker.step()
    job = env.client.get("/api/jobs").json()[0]
    assert job["status"] == "review" and job["confidence"] == 0.8
    found = env.client.post(f"/api/jobs/{job['id']}/search", json={"title": "Blue Harbour"})
    assert found.status_code == 200 and found.json()["candidates"]


def test_bad_key_pauses_without_losing_the_job(env):
    env.services.acoustid_error = {"code": 4, "message": "invalid API key"}
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    status = env.client.get("/api/status").json()
    assert status["paused"] and "API key" in status["notice"]
    assert status["counts"] == {"waiting": 1}
    assert not env.worker.step()


def test_outage_is_retried_later(env):
    env.services.down = True
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    job = env.client.get("/api/jobs").json()[0]
    assert job["status"] == "waiting" and job["attempts"] == 1
    assert not env.worker.step()
    env.db.update_job(job["id"], next_try=0)
    env.services.down = False
    env.worker.step()
    assert env.db.job(job["id"])["status"] == "done"


def test_random_rejections_do_not_interrupt_a_job(env):
    env.services.reject_next = 5
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    assert env.client.get("/api/jobs").json()[0]["status"] == "done"


def test_long_outage_never_fails_the_file(env):
    env.services.down = True
    make_audio(env.inbox / "x.mp3")
    scan(env)
    for _ in range(12):
        env.db.execute("UPDATE jobs SET next_try = 0")
        env.worker.step()
    assert env.db.counts() == {"waiting": 1}


def test_interrupted_job_is_recovered(env):
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.db.execute("UPDATE jobs SET status = 'identifying'")
    env.db.recover()
    assert env.db.counts() == {"waiting": 1}


def test_broken_file_fails_cleanly(env):
    (env.inbox / "bad.mp3").write_bytes(b"not audio" * 100)
    scan(env)
    env.worker.step()
    job = env.client.get("/api/jobs").json()[0]
    assert job["status"] == "failed" and job["error"]


def test_duplicate_names_do_not_overwrite(env):
    first = make_audio(env.inbox / "a.mp3")
    shutil.copy(first, env.inbox / "b.mp3")
    scan(env)
    env.worker.step()
    env.worker.step()
    names = sorted(p.name for p in env.export.rglob("*.mp3"))
    assert names == ["03 - Blue Harbour (2).mp3", "03 - Blue Harbour.mp3"]


def test_settings_validation_and_origin_guard(env):
    put = lambda **v: env.client.put("/api/settings", json=v).status_code
    assert put(export=str(env.inbox / "out")) == 422
    assert put(inbox="relative") == 422
    assert put(naming="{album}/{track}") == 422
    assert put(fields=["bogus"]) == 422
    assert env.client.post("/api/worker/pause", headers={"Origin": "https://evil.test"}).status_code == 403
    assert env.client.get("/api/status", headers={"Host": "evil.test"}).status_code == 403
    assert json.loads(env.client.get("/api/settings").text)["paused"] is False


@pytest.mark.parametrize("name,args,codec,depth,rate,lossless", [
    ("a.flac", ["-ar", "96000", "-sample_fmt", "s32"], "FLAC", 24, 96000, True),
    ("a.m4a", ["-c:a", "alac", "-ar", "44100", "-sample_fmt", "s16p"], "ALAC", 16, 44100, True),
    ("b.m4a", ["-c:a", "aac", "-ar", "44100"], "AAC", None, 44100, False),
    ("a.aiff", ["-ar", "48000"], "AIFF", 16, 48000, True),
    ("a.mp3", ["-ar", "44100"], "MP3", None, 44100, False),
    ("a.opus", [], "Opus", None, 48000, False),
])
def test_library_reports_quality_and_streams(env, name, args, codec, depth, rate, lossless):
    env.export.mkdir(exist_ok=True)
    path = env.export / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=3", *args,
                    str(path)], check=True)
    tags.write(path, {"title": "T", "artist": "A"}, ["title", "artist"], (PNG, "image/png"))
    env.library.scan()
    track, = env.client.get("/api/library").json()
    assert (track["codec"], track["bit_depth"], track["sample_rate"], track["lossless"]) == (
        codec, depth, rate, lossless)
    assert track["title"] == "T" and "path" not in track
    url = f"/api/library/{track['id']}"
    assert env.client.get(f"{url}/cover?size=96").headers["content-type"] == "image/jpeg"
    part = env.client.get(f"{url}/audio", headers={"Range": "bytes=0-3"})
    assert part.status_code == 206
    if codec in ("ALAC", "AIFF", "FLAC"):
        assert part.content == b"fLaC"


def test_library_follows_the_folder(env):
    source = make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    env.library.scan()
    version = env.library.version
    track, = env.client.get("/api/library").json()
    assert track["title"] == "Blue Harbour" and track["album"] == "Tides"
    env.library.scan()
    assert env.library.version == version
    entry = env.client.get("/api/history").json()[0]
    env.client.post(f"/api/history/{entry['id']}/undo")
    env.library.scan()
    assert env.client.get("/api/library").json() == [] and source.is_file()
    assert env.client.get(f"/api/library/{track['id']}/audio").status_code == 404


def test_equaliser_settings_are_checked(env):
    put = lambda v: env.client.put("/api/settings", json={"equaliser": v}).status_code
    good = {"enabled": True, "preset": "Custom", "gains": [1.5] * 10}
    assert put(good) == 200
    assert env.client.get("/api/settings").json()["equaliser"] == good
    assert put({**good, "gains": [0] * 9}) == 422
    assert put({**good, "gains": [40] * 10}) == 422


COOKIE = "VISITOR=1; __Secure-3PAPISID=abc/def; SID=x%3D"


@pytest.mark.parametrize("text,user", [
    (f"accept: */*\ncookie: {COOKIE}\nx-goog-authuser: 2\n", "2"),
    (f"accept\n*/*\ncookie\n{COOKIE}\nx-goog-authuser\n1\n", "1"),
    (f"curl 'https://music.youtube.com/youtubei/v1/browse' -H 'x-goog-authuser: 0' -b '{COOKIE}' --data-raw '{{}}'", "0"),
    (f'fetch("https://music.youtube.com", {{"headers": {{"x-goog-authuser": "3", "cookie": "{COOKIE}"}}}});', "3"),
    (COOKIE, "0"),
])
def test_sign_in_text_formats(text, user):
    assert cookie_from_text(text) == (COOKIE, user)


def test_sign_in_text_without_session_is_refused(env):
    bad = env.client.post("/api/youtube/paste", json={"text": "cookie: VISITOR=1; nothing=useful"})
    assert bad.status_code == 422 and "sign-in" in bad.json()["detail"]
    env.fake_youtube.signed_in = False
    assert env.client.post("/api/youtube/paste", json={"text": COOKIE}).status_code == 422
    assert env.client.get("/api/youtube").json()["connected"] is False


@pytest.mark.parametrize("title,artists,seconds,expected", [
    ("Blinding Lights", ["The Weeknd"], 201, "offline"),
    ("The Weeknd - Blinding Lights (Official Video)", ["TheWeekndVEVO"], 203, "offline"),
    ("Blinding Lights (Official Video)", ["The Weeknd"], 263, "possible"),
    ("Blinding Lights (Remix)", ["The Weeknd", "ROSALIA"], 201, "possible"),
    ("Blinding Lights", ["Teddy Swims"], 201, "missing"),
    ("Blinding", ["Florence + The Machine"], 280, "missing"),
    ("Blinding Lights", ["The Weeknd"], None, "possible"),
    ("Kesariya (From \"Brahmastra\")", ["Pritam", "Arijit Singh"], 268, "offline"),
    ("Save Your Tears (Remix) (feat. Ariana Grande)", ["The Weeknd"], 191, "offline"),
    ("Save Your Tears", ["The Weeknd"], 215, "possible"),
    ("Save Your Tears ((Remix) Bonus Track)", ["The Weeknd", "Ariana Grande"], 192, "offline"),
    ("Courtesy Call", ["Thousand Foot Krutch"], 237, "possible"),
    ("Courtesy Call (Reignited)", ["Thousand Foot Krutch"], 234, "offline"),
    ("Blinding Lights (Live from Wembley)", ["The Weeknd"], 201, "possible"),
    ("Blinding Lights (2020 Remaster)", ["The Weeknd"], 201, "offline"),
    ("\u0924\u0941\u092e \u0939\u0940 \u0939\u094b", ["Arijit Singh"], 262, "offline"),
])
def test_local_comparison(title, artists, seconds, expected):
    def local(id_, name, artist, duration):
        return {"id": id_, "title": name, "artist": artist, "albumartist": artist, "duration": duration}
    index = LocalIndex([
        local(1, "Blinding Lights", "The Weeknd", 200.1), local(2, "Kesariya", "Pritam, Arijit Singh & Amitabh Bhattacharya", 268.4),
        local(3, "Save Your Tears (remix)", "The Weeknd & Ariana Grande", 191.0),
        local(4, "\u0924\u0941\u092e \u0939\u0940 \u0939\u094b", "Arijit Singh", 262.0),
        local(5, "Courtesy Call (Reignited)", "Thousand Foot Krutch & Ron Wood feat. SVRCINA", 234.0)])
    assert index.find({"title": title, "artists": artists, "duration": seconds})[0] == expected


def connect(env):
    assert env.client.post("/api/youtube/paste", json={"text": COOKIE}).status_code == 200
    env.youtube.sync()
    env.youtube.match()


def test_sync_marks_what_is_owned(env):
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    env.library.scan()
    connect(env)
    status = env.client.get("/api/youtube").json()
    assert status["counts"] == {"offline": 1, "possible": 1, "missing": 1}
    assert status["account"]["name"] == "Tester" and status["error"] is None
    assert status["playlists"] == [{"id": "PL1", "title": "Road trip", "tracks": 1, "offline": 0}]
    view = lambda v: [(t["video_id"], t["status"]) for t in env.client.get(f"/api/youtube/tracks?view={v}").json()]
    assert view("library") == [("lib1", "offline"), ("lib2", "missing")]
    assert view("liked") == [("lib1", "offline"), ("like1", "possible")]
    assert view("PL1") == [("lib2", "missing")]
    assert view("recent") == [("lib2", "missing"), ("lib1", "offline")]
    assert env.client.post("/api/youtube/tracks/like1/mark", json={"mark": "offline"}).status_code == 200
    env.youtube.match()
    assert view("liked")[1] == ("like1", "offline")


def test_plays_are_counted_once_per_day(env):
    connect(env)
    env.youtube.sync(history_only=True)
    plays = lambda: {t["video_id"]: t["plays"] for t in env.client.get("/api/youtube/tracks?view=recent").json()}
    assert plays() == {"lib2": 1, "lib1": 1}
    env.fake_youtube.history[0]["played"] = "Yesterday"
    env.youtube.sync(history_only=True)
    assert plays() == {"lib2": 2, "lib1": 1}


def test_failed_part_keeps_old_data(env):
    connect(env)
    env.fake_youtube.broken = {"library", "PL1"}
    env.youtube.sync()
    status = env.client.get("/api/youtube").json()
    assert status["error"] == "Could not update your library or playlists."
    assert status["sizes"]["library"] == 2 and status["playlists"][0]["tracks"] == 1


def test_expired_session_and_disconnect(env):
    connect(env)
    saved = env.youtube._file.read_bytes()
    assert b"PAPISID" not in saved and vault.load(env.youtube._file)["method"] == "browser"
    env.fake_youtube.signed_in = False
    env.youtube.sync()
    status = env.client.get("/api/youtube").json()
    assert "ended" in status["error"] and status["sizes"]["library"] == 2
    env.client.post("/api/youtube/disconnect")
    status = env.client.get("/api/youtube").json()
    assert not status["connected"] and status["sizes"]["library"] == 0 and not env.youtube._file.exists()


def test_buy_list_ranks_and_merges(env):
    env.fake_youtube.library += [yt("vid", "Someone - Not Owned (Official Video)", "SomeoneVEVO", 205), yt("rare", "Rarely Heard", "Else", 100)]
    connect(env)
    buy = lambda: env.client.get("/api/collection/buy").json()
    items = buy()["items"]
    assert [i["title"] for i in items].count("Not Owned") == 1 and "vid" not in [i["video_id"] for i in items]
    assert items[0]["title"] in ("Not Owned", "Blue Harbour") and items[-1]["title"] in ("Rarely Heard", "Blue Harbour (Live)")
    key = next(i["key"] for i in items if i["title"] == "Not Owned")
    env.client.post("/api/collection/buy/hide", json={"key": key, "hidden": True})
    assert key not in [i["key"] for i in buy()["items"]] and key in [i["key"] for i in buy()["hidden"]]
    env.client.post("/api/youtube/tracks/rare/mark", json={"mark": "offline"})
    assert "Rarely Heard" not in [i["title"] for i in buy()["items"]]


def test_album_completion(env, monkeypatch):
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    env.library.scan()
    (track,) = env.library.tracks()
    assert track["mb_album"]
    listing = {"media": [{"position": 1, "tracks": [
        {"position": 1, "title": track["title"], "length": 21000, "recording": {}},
        {"position": 2, "title": "Second Song", "length": 90000, "recording": {}}]},
        {"position": 2, "format": "DVD-Video", "tracks": [{"position": 1, "title": "Film", "recording": {}}]}]}
    monkeypatch.setattr(env.collection.catalog, "release", lambda id_: listing)
    env.collection.fetch_albums()
    (album,) = env.client.get("/api/collection/albums").json()["albums"]
    assert album["total"] == 2 and [t["title"] for t in album["missing"]] == ["Second Song"]


def test_playlist_files(env):
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    env.library.scan()
    env.fake_youtube.playlists["PL2"] = ("Mine: best?", [yt("lib1", "Blue Harbour", "The Testers", 21)])
    connect(env)
    lists = env.client.get("/api/collection/playlists").json()["playlists"]
    assert [(p["title"], p["total"], len(p["tracks"])) for p in lists] == [("Road trip", 1, 0), ("Mine: best?", 1, 1)]
    folder = Path(env.db.settings()["export"]) / "Playlists"
    folder.mkdir()
    (folder / "Mine_ best_.m3u8").write_text("the user's own")
    env.client.post("/api/collection/playlists/files", json={"enabled": True})
    made = folder / "Mine_ best_ (2).m3u8"
    line = made.read_text(encoding="utf-8").splitlines()[2]
    assert (folder / line).resolve().is_file()
    env.client.post("/api/collection/playlists/files", json={"enabled": False})
    assert not made.exists() and (folder / "Mine_ best_.m3u8").read_text() == "the user's own"


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    from metamusic import db as storage
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(storage.SCHEMA)
    conn.execute("INSERT INTO tracks (path, size, mtime, title, artist, albumartist, duration, codec, has_art, added) "
                 "VALUES ('a', 5, 1, 't', 'a', 'a', 1, 'MP3', 0, 0)")
    conn.commit()
    conn.close()
    upgraded = storage.Database(tmp_path / "old.db")
    assert upgraded.query("SELECT size, mb_album FROM tracks") == [{"size": -1, "mb_album": None}]
    upgraded.close()


@pytest.fixture
def shared(env):
    from metamusic.share import create_share_app
    make_audio(env.inbox / "x.mp3")
    scan(env)
    env.worker.step()
    env.library.scan()
    env.db.save_settings({"share_code": "abcde23456"})
    client = TestClient(create_share_app(env.db, env.library), client=("192.168.1.20", 5000), base_url="http://192.168.1.5:47366")
    return SimpleNamespace(client=client, env=env, id=env.library.tracks()[0]["id"], dav={"auth": ("any", "abcde23456")})


def test_sharing_needs_the_code_and_home_network(shared):
    from metamusic.share import create_share_app
    c = shared.client
    for path in ("/tracks", f"/download/{shared.id}", f"/play/{shared.id}", f"/cover/{shared.id}", f"/zip?ids={shared.id}", "/dav/", "/dav"):
        assert c.get(path).status_code == 401, path
    assert c.put("/upload?name=a.mp3", content=b"x").status_code == 401
    assert c.request("PROPFIND", "/dav/", auth=("any", "wrong")).status_code == 401
    assert 'data-state="wrong"' in c.get("/?code=wrong").text and c.get("/tracks").status_code == 401
    assert 'data-state="in"' in c.get("/?code=ABCDE23456").text and c.get("/tracks").status_code == 200
    shared.env.db.save_settings({"share_code": "zzzzz99999"})
    assert c.get("/tracks").status_code == 401
    outside = TestClient(create_share_app(shared.env.db, shared.env.library), client=("8.8.8.8", 5000))
    assert outside.get("/?code=zzzzz99999").status_code == 403


def test_sharing_downloads_and_uploads(shared):
    import io
    import zipfile
    c = shared.client
    c.get("/?code=abcde23456")
    original = shared.env.library.path(shared.id)
    assert c.get(f"/download/{shared.id}").content == original.read_bytes()
    assert c.get(f"/play/{shared.id}", headers={"Range": "bytes=0-9"}).status_code == 206
    archive = zipfile.ZipFile(io.BytesIO(c.get(f"/zip?ids={shared.id},{shared.id}&name=A/B").content))
    assert archive.testzip() is None and len(archive.namelist()) == 2
    for _ in range(2):
        assert c.put("/upload", params={"name": "../../evil.mp3"}, content=b"music").status_code == 200
    folder = shared.env.inbox / "From phone"
    assert sorted(p.name for p in folder.iterdir()) == ["evil (2).mp3", "evil.mp3"]
    assert c.put("/upload?name=virus.exe", content=b"x").status_code == 415


def test_webdav(shared):
    c, auth = shared.client, shared.dav
    top = c.request("PROPFIND", "/dav/", headers={"Depth": "1"}, **auth)
    assert top.status_code == 207 and "/dav/Library/" in top.text and "/dav/Inbox/" in top.text
    original = shared.env.library.path(shared.id)
    root = Path(shared.env.db.settings()["export"])
    from urllib.parse import quote
    address = "/dav/Library/" + quote(original.relative_to(root).as_posix())
    assert c.get(address, **auth).content == original.read_bytes()
    assert quote(original.name) in c.request("PROPFIND", address.rsplit("/", 1)[0], **auth).text
    for bad in ("/dav/Library/../metamusic.db", "/dav/Library/%2e%2e/%2e%2e/x", "/dav/Library/..%5c..%5cx", "/dav/Library/C:%5cWindows%5cwin.ini", "/dav/Other/x"):
        assert c.get(bad, **auth).status_code in (401, 404), bad
    assert c.put(address, content=b"x", **auth).status_code == 403
    assert c.request("DELETE", address, **auth).status_code == 403 and original.is_file()
    assert c.request("MKCOL", "/dav/Inbox/New", **auth).status_code == 201
    assert c.put("/dav/Inbox/New/100%25%20%231.mp3", content=b"music", **auth).status_code == 201
    assert (shared.env.inbox / "New" / "100% #1.mp3").read_bytes() == b"music"


def test_sharing_switch(env, monkeypatch):
    import httpx
    from metamusic import share
    monkeypatch.setattr(share, "addresses", lambda: ["127.0.0.1"])
    sharing = share.Share(env.db, env.library, port=47399, host="127.0.0.1")
    sharing.set_enabled(True)
    try:
        status = sharing.status()
        assert status["running"] and len(status["code"]) == 10 and status["qr"].startswith("data:image/svg")
        assert httpx.get(f"{status['links'][0]}/tracks").status_code == 401
        blocked = share.Share(env.db, env.library, port=47399, host="127.0.0.1")
        blocked.set_enabled(True)
        assert "47399" in blocked.error
    finally:
        sharing.set_enabled(False)
    assert not sharing.running


def test_lyrics(env):
    import httpx
    from metamusic.lyrics import Lyrics, parse
    assert parse("[00:01.50][00:10.00]Again\n[00:05.00]Once\n[ar:Someone]") == [
        {"time": 1.5, "text": "Again"}, {"time": 5.0, "text": "Once"}, {"time": 10.0, "text": "Again"}]
    env.db.execute("INSERT INTO tracks (path, size, mtime, title, artist, albumartist, duration, codec, has_art, added) "
                   "VALUES ('a', 5, 1, 'Song', 'One featuring Two', 'One', 100, 'MP3', 0, 0)")
    calls = []

    def reply(request):
        calls.append(request.url)
        if request.url.path == "/api/get":
            return httpx.Response(404)
        assert request.url.params["artist_name"] == "One"
        return httpx.Response(200, json=[
            {"trackName": "Song (Live)", "duration": 100, "syncedLyrics": "[00:01.00]Wrong"},
            {"trackName": "Song", "duration": 180, "syncedLyrics": "[00:01.00]Wrong"},
            {"trackName": "Song", "duration": 101, "syncedLyrics": "[00:01.00]Right"}])
    service = Lyrics(env.db, httpx.MockTransport(reply))
    assert service.get(1)["lines"] == [{"time": 1.0, "text": "Right"}]
    service.get(1)
    assert len(calls) == 2 and service.get(99) is None


def test_checkup_and_artwork(env, monkeypatch):
    import io
    from PIL import Image

    def picture(size):
        out = io.BytesIO()
        Image.new("RGB", (size, size), "#884422").save(out, "JPEG")
        return out.getvalue(), "image/jpeg"
    make_audio(env.inbox / "x.mp3")
    make_audio(env.inbox / "y.mp3")
    scan(env)
    while env.worker.step():
        pass
    env.library.scan()
    first, second = (env.library.path(t["id"]) for t in env.library.tracks())
    for path in (first, second):
        tags.write(path, {}, [], picture(300))
    env.library.scan()
    report = env.checkup.report()
    assert len(report["repeats"]) == 1 and len(report["repeats"][0]) == 2 and len(report["small_art"]) == 2
    before = tags.read(first)["tags"]
    monkeypatch.setattr(env.checkup.catalog, "cover", lambda album, group: picture(1200))
    env.checkup._improve(report["small_art"])
    env.library.scan()
    assert env.checkup.report()["small_art"] == [] and env.checkup.result == "Improved 2 of 2."
    assert tags.read(first)["tags"] == before and not list(first.parent.glob(".metamusic-*"))


def _exported(env, *names):
    for name in names:
        make_audio(env.inbox / name)
    scan(env)
    while env.worker.step():
        pass
    env.library.scan()
    return env.library.tracks()


def test_removed_tracks_stay_gone_and_originals_stay(env):
    first, second = _exported(env, "x.mp3", "y.mp3")
    kept, gone = env.library.path(second["id"]), env.library.path(first["id"])
    job = env.db.query("SELECT * FROM jobs WHERE export_path = ?", (str(gone),))[0]
    answer = env.client.post("/api/library/remove", json={"ids": [first["id"]]}).json()
    assert answer == {"removed": 1, "recycled": 0, "failed": []}
    assert not gone.exists() and kept.exists() and Path(job["path"]).is_file()
    scan(env)
    assert not env.worker.step() and [t["id"] for t in env.library.tracks()] == [second["id"]]
    assert job["id"] not in [j["id"] for j in env.client.get("/api/jobs").json()]
    assert [j["id"] for j in env.client.get("/api/jobs?status=removed").json()] == [job["id"]]
    env.client.post(f"/api/jobs/{job['id']}/retry")
    assert env.worker.step()
    env.library.scan()
    assert len(env.library.tracks()) == 2


def test_only_copy_goes_to_the_recycle_bin(env, monkeypatch):
    from metamusic import remove
    (track,) = _exported(env, "x.mp3")
    path, moved = env.library.path(track["id"]), []
    (env.inbox / "x.mp3").unlink()

    def bin_(p):
        moved.append(p)
        p.unlink()
    monkeypatch.setattr(remove, "recycle", bin_)
    assert env.client.post("/api/library/remove", json={"ids": [track["id"]]}).json()["recycled"] == 1
    assert moved == [path] and not path.parent.exists()


def test_remove_from_inbox_list(env):
    (track,) = _exported(env, "x.mp3")
    path = env.library.path(track["id"])
    job = env.client.get("/api/jobs").json()[0]
    assert env.client.post(f"/api/jobs/{job['id']}/remove").status_code == 200
    assert not path.exists() and (env.inbox / "x.mp3").is_file() and env.client.get("/api/jobs").json() == []


def test_large_artwork(env, monkeypatch):
    import io
    from PIL import Image
    (track,) = _exported(env, "x.mp3")
    out = io.BytesIO()
    Image.new("RGB", (3600, 3600), "#336699").save(out, "PNG")
    calls = []
    monkeypatch.setattr(env.collection.catalog, "original_cover", lambda id_: calls.append(id_) or out.getvalue())
    before = env.library.path(track["id"]).read_bytes()
    env.collection.fetch_artwork()
    env.collection.fetch_artwork()
    assert len(calls) == 1 and env.library.path(track["id"]).read_bytes() == before
    assert Image.open(env.library.cover(track["id"], 2400)).size == (2400, 2400)
    assert env.library.tracks()[0]["art_stamp"].endswith("L")


def test_appearance_settings(env):
    assert env.client.put("/api/settings", json={"theme": "blue", "vinyl": "liquid-cover"}).status_code == 200
    saved = env.client.get("/api/settings").json()
    assert (saved["theme"], saved["vinyl"]) == ("blue", "liquid-cover")
    assert env.client.put("/api/settings", json={"theme": "pink"}).status_code == 422


def test_slow_downloads_are_left_to_finish(env):
    make_audio(env.inbox / "x.mp3")
    env.worker.settle = 60
    assert scan(env) == 0 and scan(env) == 0  # unchanged, but only for a moment
    env.worker.settle = 0
    assert env.worker.scan(env.db.settings()) == 1


def test_a_finished_download_replaces_its_early_export(env):
    (track,) = _exported(env, "x.mp3")
    early = env.library.path(track["id"])
    source = env.inbox / "x.mp3"
    source.write_bytes(source.read_bytes() + b"\0" * 64)
    assert scan(env) == 1 and env.worker.step()
    env.library.scan()
    (now,) = env.library.tracks()
    assert env.library.path(now["id"]) == early  # one file, under the plain name
    entries = env.db.query("SELECT export_path, undone FROM history ORDER BY id")
    assert entries[0]["undone"] and not entries[1]["undone"] and entries[1]["export_path"] == str(early)


def test_removing_one_of_two_exports_keeps_the_other(env):
    (track,) = _exported(env, "x.mp3")
    good = env.library.path(track["id"])
    old = good.with_name("old.mp3")
    old.write_bytes(good.read_bytes())
    job = env.db.query("SELECT * FROM jobs")[0]
    env.db.add_history(job_id=job["id"], source=job["path"], export_path=str(old), before={}, after={},
                       confidence=1.0, approved_by="auto")
    env.library.scan()
    id_ = next(t["id"] for t in env.library.tracks() if env.library.path(t["id"]) == old)
    assert env.client.post("/api/library/remove", json={"ids": [id_]}).json()["recycled"] == 0
    assert good.exists() and not old.exists()
    assert env.db.query("SELECT status FROM jobs")[0]["status"] == "done"
