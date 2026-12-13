"""anime レイヤーの検証: 切り抜き・デフォルメ・動き・吹き出し・動くスライド・実レンダー重畳。"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image, ImageChops

from rich_shorts import anime


def _sprite(tmp_path, name="chara.png"):
    p = tmp_path / name
    im = Image.new("RGB", (200, 200), (250, 250, 250))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse((70, 60, 130, 140), fill=(200, 60, 60))
    d.ellipse((88, 84, 98, 96), fill=(0, 0, 0))
    d.ellipse((102, 84, 112, 96), fill=(0, 0, 0))
    im.save(p)
    return str(p)


def test_whitekey_cutout_transparent_corners():
    im = Image.new("RGB", (60, 60), (252, 252, 252))
    from PIL import ImageDraw
    ImageDraw.Draw(im).ellipse((20, 20, 40, 40), fill=(220, 40, 40))
    out = anime.cutout(im)
    assert out.getpixel((2, 2))[3] == 0
    assert out.getpixel((30, 30))[3] == 255


def test_circle_cutout():
    im = Image.new("RGB", (100, 100), (240, 240, 200))
    out = anime.cutout(im, "circle")
    assert out.size[0] <= 92
    assert out.getpixel((2, 2))[3] == 0


def test_keep_main_components_removes_island():
    im = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse((40, 30, 80, 90), fill=(220, 40, 40, 255))      # 主体
    d.ellipse((100, 104, 106, 110), fill=(200, 200, 200, 255))  # 影などの孤立小片
    out = anime.keep_main_components(im)
    assert out.getpixel((out.size[0] // 2, out.size[1] // 2))[3] == 255
    assert out.size[0] <= 60  # 孤立小片が消えて主体だけにトリムされる


def test_trim_floor_removes_light_bottom_band():
    im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse((35, 10, 65, 60), fill=(220, 40, 40, 255))       # 体 (赤)
    d.rectangle((0, 85, 99, 99), fill=(245, 245, 245, 255))     # 床の白帯
    d.rectangle((40, 75, 60, 99), fill=(30, 30, 30, 255))       # 黒い脚
    out = anime.trim_floor(im)
    assert out.getpixel((10, 92))[3] == 0    # 床は透明
    assert out.getpixel((50, 85))[3] == 255  # 黒い脚は保持
    assert out.getpixel((50, 30))[3] == 255  # 体は保持


def test_deform_squash_wider_than_tall_ratio():
    im = Image.new("RGBA", (100, 100), (255, 0, 0, 255))
    sq = anime.deform(im, "squash")
    st = anime.deform(im, "stretch")
    assert sq.size[0] / sq.size[1] > im.size[0] / im.size[1]
    assert st.size[0] / st.size[1] < im.size[0] / im.size[1]
    assert anime.deform(im, "flip").size == im.size


def test_motion_pop_overshoot_and_shake():
    _, _, s_pop, _ = anime.motion_offset("pop_in", 0.2, 3.0)
    assert s_pop > 1.0  # overshoot
    assert anime.motion_offset("pop_in", 1.0, 3.0)[2] == 1.0
    dx1 = anime.motion_offset("shake", 0.05, 3.0)[0]
    dx2 = anime.motion_offset("shake", 0.12, 3.0)[0]
    assert dx1 != dx2
    assert anime.motion_offset("slide_in", 0.0, 3.0)[0] > 300
    assert anime.motion_offset("jump", 0.45, 3.0)[1] < -50


def test_render_frames_bubble_and_slide(tmp_path):
    spec = {
        "duration": 1.0, "fps": 12,
        "tracks": [{
            "image": _sprite(tmp_path), "x": 300, "y": 700, "size": 300,
            "motion": "talk", "start": 0, "end": 1.0,
            "bubble": {"text": "こんにちは、今日は検証します！", "speaker": "ぽトル", "typewriter_seconds": 0.5},
            "effect": "question",
        }],
        "slides": [{"start": 0, "end": 1.0, "title": "テスト見出し",
                    "points": ["一つ目の要点", "二つ目の要点"], "highlight": 1}],
    }
    res = anime.render_frames(spec, tmp_path / "frames", 540, 960, 12)
    assert res["frames"] == 12
    f0 = Image.open(tmp_path / "frames" / "f00000.png").convert("RGBA")
    f11 = Image.open(tmp_path / "frames" / "f00011.png").convert("RGBA")
    # 開始直後は吹き出し未表示、終端は文字+スライドで画素が増えている
    def nontrans(im):
        a = im.getchannel("A")
        return sum(a.histogram()[1:])
    assert nontrans(f11) > nontrans(f0)
    assert ImageChops.difference(f0, f11).getbbox() is not None


def test_fill_enclosed_holes():
    im = Image.new("RGBA", (100, 100), (255, 255, 255, 0))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse((20, 20, 80, 80), fill=(240, 240, 240, 255))   # 体 (白)
    d.ellipse((42, 42, 58, 58), fill=(240, 240, 240, 0))     # 内部の透明穴
    out = anime._fill_enclosed_holes(im)
    assert out.getpixel((50, 50))[3] == 255  # 穴は塞がれる
    assert out.getpixel((5, 5))[3] == 0      # 外側の背景は透明のまま


def test_slide_layout_custom_position(tmp_path):
    spec = {
        "duration": 0.5, "fps": 12,
        "tracks": [],
        "slides": [{"start": 0, "end": 0.5, "title": "横型レイアウト",
                    "points": ["左上に配置"], "highlight": 0}],
        "slide_layout": {"x": 0.02, "y": 0.05, "w": 0.55, "h": 0.4},
    }
    res = anime.render_frames(spec, tmp_path / "frames2", 960, 540, 12)
    assert res["frames"] == 6
    f = Image.open(tmp_path / "frames2" / "f00005.png").convert("RGBA")
    a = f.getchannel("A")
    w, h = f.size
    # 左上領域にパネルが入っている (旧既定の中央配置では左上は透明)
    tl = a.crop((0, 0, w // 3, h // 3))
    assert sum(tl.histogram()[1:]) > 5000


def test_apply_anime_real_render(tmp_path):
    base = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x203040:s=360x640:d=1",
                    "-f", "lavfi", "-i", "sine=frequency=880:d=1", "-shortest",
                    "-c:v", "libx264", "-c:a", "aac", str(base)], check=True, capture_output=True)
    spec = {"duration": 1.0, "fps": 12, "tracks": [{
        "image": _sprite(tmp_path, "c2.png"), "x": 180, "y": 380, "size": 260,
        "motion": "pop_in_idle", "start": 0, "end": 1.0,
        "bubble": {"text": "テストです", "speaker": "A"},
    }], "slides": []}
    out = tmp_path / "out.mp4"
    res = anime.apply_anime(str(base), spec, str(out))
    assert out.exists() and out.stat().st_size > 10000
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                            "-of", "json", str(out)], capture_output=True, text=True)
    import json
    streams = json.loads(probe.stdout)["streams"]
    assert any(s["codec_type"] == "video" and s["width"] == 360 for s in streams)
    assert any(s["codec_type"] == "audio" for s in streams)
    # 重畳後のフレームにキャラ色 (赤) が乗っている
    fr = tmp_path / "f.jpg"
    subprocess.run(["ffmpeg", "-y", "-ss", "0.7", "-i", str(out), "-frames:v", "1", str(fr)],
                   check=True, capture_output=True)
    im = Image.open(fr).convert("RGB")
    reds = sum(1 for px in im.getdata() if px[0] > 150 and px[1] < 110 and px[2] < 110)
    assert reds > 200
