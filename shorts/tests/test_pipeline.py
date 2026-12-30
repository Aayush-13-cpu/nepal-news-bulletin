import copy
import json

import numpy as np
import pytest
from PIL import Image

from pipeline import media, posts, write
from pipeline.audio import spoken
from pipeline.build import chunks, frame, outline, seen, when
from pipeline.audio import tidy
from pipeline.clips import fetch_media, flat, from_bluesky, from_telegram, from_x
from pipeline.common import locate
from pipeline.media import near
from pipeline.people import fits
from pipeline.scrape import cluster, newest
from pipeline.write import biggest, convert, numbers, problems, settle, toll

SOURCE = "Fire at Havana port. The army of Cuba says 1,750 people fled and three ships burned, Maria Lopez reported."
BEAT = {"text": "Cuba says 1,750 people have fled a fire in the port of Havana after three ships burned there.", "place": "Havana", "zoom": "city", "emphasis": ["fled"], "animation": "fire",
        "animation_word": "fire", "animation_from": "", "number": "1,750", "number_before": "", "number_after": "people fled"}
STORY = {"countries": ["Cuba"], "photos": ["Havana harbor"], "beats": [BEAT, BEAT | {"text": "The army says it is still burning.", "number": "", "animation": "none"}]}


def test_good_story_passes_and_converts():
    assert problems(STORY, SOURCE) == []
    story = convert(STORY, {"title": "Fire", "source": "BBC", "url": "https://x"})
    assert story["countries"] == ["CU"]
    assert story["beats"][0]["stat"]["value"] == 1750


def test_invented_facts_are_found():
    for old, new, words in [("1,750", "1,900", "1900"), ("Cuba says", "Cuba and Rodriguez say", "rodriguez"), ("three", "four", "number 4")]:
        bad = copy.deepcopy(STORY)
        bad["beats"][0]["text"] = BEAT["text"].replace(old, new)
        assert any(words in p for p in problems(bad, SOURCE)), new
    lost = copy.deepcopy(STORY)
    lost["beats"][0]["place"] = "Atlantis"
    assert any("Atlantis" in p for p in problems(lost, SOURCE))


def test_small_slips_are_mended():
    story = copy.deepcopy(STORY)
    story["beats"][0] |= {"place": "Port of Havana", "number_before": "1,750", "number_after": "people fled, and another man died for a"}
    story["beats"][1] |= {"text": "The army says it struck again.", "place": "Atlantis", "number": "0", "animation": "strike", "animation_from": "nowhere"}
    a, b = settle(story)["beats"]
    assert (a["place"], a["number_before"], a["number_after"]) == ("Havana", "", "people fled")
    assert (b["place"], b["number"], b["animation"]) == ("Cuba", "", "explosion")
    assert problems(story, SOURCE) == []


def test_numbers():
    assert numbers("83.7% of 14,000, and two.") == {"83.7", "14000", "2"}


def test_same_event_becomes_one_story():
    def item(t): return {"title": t, "summary": "", "age": 1, "source": t[:3]}
    groups = cluster([item("Cuba port hit by US strike"), item("US strike hits port in Cuba"), item("Serbia elects professor president"), item("Ebola cases rise in Congo")])
    assert sorted(map(len, groups)) == [1, 1, 2]


def test_captions_follow_the_voice():
    words = [{"w": w, "t": i * 0.3, "em": False} for i, w in enumerate("Iran says four oil tankers have hit mines, and more.".split())]
    got = chunks(words, 3.2)
    assert [w["w"] for c in got for w in c["words"]] == "Iran says four oil tankers have hit mines and more".split()
    assert all(len(c["words"]) <= 4 and a["end"] <= b["start"] for a, b in zip(got, got[1:]) for c in (a, b))
    assert when("tankers", words, 9) == 4 * 0.3 and when("zebra", words, 9) == 9


def test_spoken():
    assert spoken("$1.5 billion or 83.7%") == "1.5 billion dollars or 83.7 percent"


TELEGRAM = """<div class="tgme_widget_message js" data-post="gov/1"><div class="tgme_widget_message_text">Fire in Havana</div><video src="https://cdn4.telesco.pe/a.mp4"></video>
<a class="tgme_widget_message_date"><time datetime="2026-12-28T08:00:00+00:00"></time></a></div>
<div class="tgme_widget_message js" data-post="gov/2"><a class="tgme_widget_message_forwarded_from">x</a><a class="tgme_widget_message_date"><time datetime="2026-12-28T08:00:00+00:00"></time></a></div>"""


def test_telegram_posts_without_forwards():
    (post,) = from_telegram(TELEGRAM)
    assert post["url"] == "https://t.me/gov/1" and post["media"] == [{"kind": "video", "url": "https://cdn4.telesco.pe/a.mp4"}]


def test_x_posts_take_the_medium_file_and_skip_reposts():
    def tweet(text): return {"content": {"tweet": {"id_str": "5", "full_text": text, "created_at": "Mon Dec 28 08:00:00 +0000 2026", "user": {"screen_name": "gov"}, "extended_entities": {"media": [
        {"type": "video", "video_info": {"variants": [{"content_type": "video/mp4", "bitrate": b, "url": f"https://video.twimg.com/{b}.mp4"} for b in (256000, 2176000, 10368000)]}}]}}}}
    page = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({"props": {"pageProps": {"timeline": {"entries": [tweet("Fire"), tweet("RT @a: Fire")]}}}}) + "</script>"
    (post,) = from_x(page)
    assert post["media"][0]["url"].endswith("/2176000.mp4")


def test_media_only_from_the_two_networks(tmp_path):
    for url in ("https://169.254.169.254/x", "http://video.twimg.com/x", "https://video.twimg.com.evil.org/x"):
        with pytest.raises(ValueError):
            fetch_media(url, tmp_path / "x")


def test_words_with_one_start_are_spread_and_silence_is_cut():
    voice = np.concatenate([np.zeros(2400), np.full(24000, 0.5), np.zeros(9600)]).astype(np.float32)
    samples, starts = tidy(voice, [0.1, 0.5, 0.5, 0.9])
    assert len(samples) / 24000 == pytest.approx(1.11, abs=0.02)
    assert starts == pytest.approx([0.0, 0.33, 0.53, 0.73], abs=0.02)


def test_bluesky_posts_without_reposts():
    post = {"uri": "at://x/app.bsky.feed.post/1", "author": {"handle": "who.int"}, "indexedAt": "2026-12-28T08:00:00.000Z", "record": {"text": "Ebola"}, "embed": {"playlist": "https://video.bsky.app/a/playlist.m3u8"}}
    (found,) = from_bluesky(json.dumps({"feed": [{"post": post}, {"post": post, "reason": {}}]}))
    assert found["media"] == [{"kind": "video", "url": "https://video.bsky.app/a/playlist.m3u8"}]


def test_photo_is_from_the_right_washington():
    def at(lat, lon): return {"GPSLatitude": {"value": lat}, "GPSLongitude": {"value": lon}}
    dc = locate("Washington", ["US"])
    assert near(at(38.9, -77.0), dc) and near({}, dc) and not near(at(37.1, -113.5), dc)


def meta(lic): return {"LicenseShortName": {"value": lic}, "DateTimeOriginal": {"value": "2013"}, "Artist": {"value": "A"}}

def page(i, name, lic): return {"index": i, "title": f"File:{name}.jpg", "imageinfo": [{"width": 1600, "height": 900, "thumburl": name, "descriptionurl": name, "extmetadata": meta(lic)}]}


def test_busy_photo_search_falls_back_to_the_article(monkeypatch):
    class Busy:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"error": {"code": "too-busy"}}
    monkeypatch.setattr(media, "busy", 5)
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    monkeypatch.setattr(media.http, "get", lambda *a, **k: Busy())
    monkeypatch.setattr(media, "article_pictures", lambda title: [page(0, "Boulevard in Kinshasa", "CC BY 2.0"), page(1, "Kinshasa street", "CC BY-SA 4.0"), page(2, "Kinshasa map view", "CC0")])
    assert [p["image"] for p in media.search("Kinshasa", ("CD",))] == ["Boulevard in Kinshasa"]
    with pytest.raises(media.requests.RequestException):
        media.search("Ebola treatment", ("CD",))


def test_only_two_clips_that_look_right_are_used(monkeypatch):
    def post(i, text): return {"url": str(i), "text": text, "countries": [], "name": "a", "time": "2026-12-28T08:00", "media": [{"kind": "video"}]}
    looked, used = [], {"9"}
    monkeypatch.setattr(write, "looks_right", lambda p, told: looked.append(p["url"]) or (None if p["url"] == "0" else {"title": "Fire in Havana", "best": 1.0}))
    monkeypatch.setattr(write, "ask", lambda *a, **k: {"marks": [2, 1, 2, 2, 2]})
    monkeypatch.setattr(write, "search", lambda queries: [])
    story = {"headline": "Fire in Havana", "strap": "", "search": [], "countries": ["CU"], "beats": [{"text": "A fire burns in Havana port.", "focus": "Havana"}]}
    found = write.pick(story, [post(9, "Havana fire"), *(post(i, "Fire in Havana port") for i in range(5)), post(7, "Snow in Oslo")], used)
    assert [(p["url"], p["title"]) for p in found] == [("2", "Fire in Havana"), ("3", "Fire in Havana")] and looked == ["0", "2", "3"] and used == {"9", "2", "3"}


def test_one_weak_sentence_does_not_lose_the_story(monkeypatch):
    story = {"countries": ["Cuba"], "photos": [], "search": [], "strap": "Fire kills 99 in Havana", "topic": "DISASTER", "beats": [BEAT, BEAT | {"text": "The army says the fire is still burning there.", "number": ""}, BEAT | {"text": "People of Havana have never seen this before.", "number": ""}]}
    monkeypatch.setattr(write, "ask", lambda prompt, *a, **k: {"sentences": [{"supported": i != 2, "problem": "x"} for i in range(4)]} if "Sentences from" in prompt else copy.deepcopy(story))
    done = write.write({"items": [{"source": "BBC", "title": "Fire", "url": "u", "summary": SOURCE + " It is still burning.", "text": ""}]})
    assert len(done["beats"]) == 2 and done["strap"] == ""  # 99 is invented


def test_a_country_is_told_once():
    assert write.told_already("Trump claims Cuban drones", {"CU"}) and not write.told_already("Fire in Oman and Cuba", {"CU"}) and not write.told_already("Trump signs law in US", {"US"})


@pytest.mark.parametrize("iso", ["US", "RU", "CL", "ID", "CU", "BD", "LB", "FR"])
def test_the_whole_country_is_in_the_picture(iso):
    cam = frame([iso])
    points = [seen(cam["lat"], cam["lon"], y, x) for y, x in outline([iso])]
    assert max(abs(x) for x, _ in points) < cam["span"] / 2
    assert max(y for _, y in points) - min(y for _, y in points) < cam["span"] * 0.5  # the free height above the card


def test_far_territories_do_not_move_the_camera():
    assert max(y for y, _ in outline(["US"])) > 70 and min(y for y, _ in outline(["FR"])) > 40


def test_a_portrait_is_never_of_a_namesake():
    office = {"title": "Alexander Stubb", "extract": "Alexander Stubb is the president of Finland."}
    assert fits(office, {"P39": []}, "Alexander Stubb", "Missile over Finland")
    assert not fits(office, {"P39": []}, "Alexander Stubb", "Fire in Cuba") and not fits(office, {}, "Alexander Stubb", "Finland") and not fits(office, {"P39": [], "P570": []}, "Alexander Stubb", "Finland")


def test_captions_do_not_stop_on_a_small_word():
    said = "They struck a site and a naval shipyard in Havana.".split()
    lines = [[w["w"] for w in c["words"]] for c in chunks([{"w": w, "t": i * 0.3} for i, w in enumerate(said)], 3)]
    assert sum(lines, []) == [*said[:-1], "Havana"] and not any(line[-1] in ("a", "and", "in") for line in lines)


def test_the_newest_article_of_each_newsroom_is_read():
    assert [i["age"] for i in newest([{"source": "A", "age": 9}, {"source": "B", "age": 5}, {"source": "A", "age": 1}])] == [1, 5]


def test_no_blast_on_the_map_that_nobody_reported():
    def shown(text):
        return settle({"countries": ["Cuba"], "beats": [BEAT | {"text": text, "animation": "explosion", "animation_from": ""}]})["beats"][0]["animation"]
    assert shown("The UN warns that regional conflict would devastate the coast.") == "none"
    assert shown("The US has struck a shipyard in Havana.") == "explosion"


def test_the_toll_is_the_one_in_the_headline():
    story = {"beats": [{"text": "Gunmen killed at least 18 people in a village."}]}
    assert toll(story, "Gunmen kill at least 21 in Nigeria")
    assert not toll(story, "Gunmen kill 18 in Nigeria")


def test_an_event_in_many_pieces_opens_the_video():
    groups = [{"items": [{"title": x}]} for x in ["Fire in Peru", "Cuba marches", "Trump on Cuba", "Cuba asks the UN", "Flights to Cuba stop"]]
    assert biggest(groups, [0, 3]) == [3]
    assert biggest(groups[:3], [0]) == []


def test_a_plain_logo_card_is_not_footage(tmp_path):
    Image.new("RGB", (972, 544), "green").save(tmp_path / "a.jpg")
    Image.linear_gradient("L").resize((972, 544)).save(tmp_path / "b.jpg")
    assert flat(tmp_path / "a.jpg") and not flat(tmp_path / "b.jpg")


def test_every_day_has_five_to_ten_posts():
    def day(n, stat):
        beat = {"text": "Russia admits 41 mistakes.", "red": ["admits"]} | ({"stat": {"value": 1234.5, "decimals": 1, "prefix": "$", "suffix": " million"}} if stat else {})
        story = {"headline": "Russia : a breach", "strap": "", "source": "BBC", "url": "https://bbc.com/x", "countries": ["FI", "RU"], "beats": [beat]}
        cards = [{"kind": "news", "src": "/work/clips/0_0", "frames": 90, "credit": "@A / X · 28 DEC", "by": "@a on X"}, {"kind": "news", "src": "/work/photos/0_0.jpg", "credit": "FILE 2020 · B", "by": "B, CC BY 4.0"}]
        return posts.posts({"stories": [{"beats": [{"cards": cards}]}] * n}, {"stories": [story] * n})
    assert len(day(4, False)) == 5 and len(day(7, True)) == 10
    cover, first, *_, number = day(4, True)
    assert cover["pictures"] == ["/work/clips/0_0/still.jpg"] * 3 and number["number"] == "$1,234.5 million" and number["src"] == "/work/photos/0_0.jpg"
    assert first["title"] == "Russia: a breach" and [p["name"] for p in first["places"]] == ["Russia", "Finland"]  # the country in the headline comes first
    assert "https://bbc.com/x" in posts.caption(first) and "@a on X" in posts.caption(first) and "#NewsSavy" in posts.caption(first)


def test_no_smiles_over_the_dead(monkeypatch):
    seen = {"filmed": True, "related": True, "lettering": False, "talking": False, "wounded": False, "cheerful": True, "title": "People in Gaza", "best": 3}

    def fake(wanted, folder, n):
        (folder / "0_0").mkdir(parents=True)
        for i in (1, 2, 3):
            Image.new("RGB", (972, 544)).save(folder / "0_0" / f"{i:04d}.jpg")
        return [{"frames": 3}]
    monkeypatch.setattr(write, "clips", fake)
    monkeypatch.setattr(write, "ask", lambda *a, **k: seen)
    assert write.looks_right({"url": "u", "text": "t"}, "41 people were killed") is None
    assert write.looks_right({"url": "u", "text": "t"}, "The bridge is open again") == {"title": "People in Gaza", "best": 1.0}


def test_photos_show_the_building_and_nothing_graphic(monkeypatch):
    class Found:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"query": {"pages": [page(0, "Google TV Remotes at YouTube Headquarters", "CC BY 2.0"), page(1, "Google Headquarters in California United States", "CC BY 2.0"), page(2, "Google Headquarters ambulance", "CC BY 2.0")]}}
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    monkeypatch.setattr(media.http, "get", lambda *a, **k: Found())
    assert [p["image"] for p in media.search("Google headquarters", ("US",))] == ["Google Headquarters in California United States"]
