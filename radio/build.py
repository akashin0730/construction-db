"""台本（radio/scripts/日付.json）から、声・字幕・キャラクターつきの動画を作る。

声は VOICEVOX エンジン（http://127.0.0.1:50021）。読みは readings.json と台本の {字|かな}。
使い方: python radio/build.py radio/scripts/2026-12-23.json [--segment robot] [--readings]
出力: radio/out/日付/video.mp4, chapters.txt（概要欄用）, readings.txt（読みの点検用）
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import io
import json
import math
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import urllib.request
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
API = "http://127.0.0.1:50021"
SR, FPS, W, H = 48000, 24, 1920, 1080
# 声: 玄野武宏・春日部つむぎ（どちらもクレジット表記で商用可）
VOICE = {"beaver": {"id": 11, "speed": 1.12, "credit": "VOICEVOX:玄野武宏"}, "tsubame": {"id": 8, "speed": 1.12, "credit": "VOICEVOX:春日部つむぎ"}}
POS = {"beaver": (1530, 412), "tsubame": (-10, 412)}
SUB_Y = 874
MOUTH = {"a": 2, "o": 1, "e": 1, "i": 1, "u": 1}


def api(path: str, params: dict, body: dict | None = None) -> bytes:
    req = urllib.request.Request(f"{API}{path}?{urllib.parse.urlencode(params)}", data=json.dumps(body).encode() if body is not None else b"",
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=120).read()


def split(text: str) -> list[str]:
    """字幕1枚ぶん（文ごと）に分ける"""
    return [s.strip() for s in re.findall(r".+?(?:[。！？]+|$)", text) if s.strip()]


def shown(t: str) -> str:
    return re.sub(r"\{(.+?)\|.+?\}", r"\1", t)


def spoken(t: str, words: dict) -> str:
    t = re.sub(r"\{.+?\|(.+?)\}", r"\1", t)
    for k in sorted(words, key=len, reverse=True):
        t = t.replace(k, words[k])
    return re.sub(r"[「」]", "", re.sub(r"(\d),(\d)", r"\1\2", t))


def register(names: dict) -> None:
    """会社名などの読みをエンジンの辞書に入れる（もう入っていれば何もしない）"""
    have = {w["surface"] for w in json.loads(urllib.request.urlopen(f"{API}/user_dict").read()).values()}
    for surface, (kana, accent) in names.items():
        if unicodedata.normalize("NFKC", surface) not in {unicodedata.normalize("NFKC", h) for h in have}:
            api("/user_dict_word", {"surface": surface, "pronunciation": kana, "accent_type": accent, "word_type": "PROPER_NOUN", "priority": 9})


@functools.cache
def say(who: str, text: str) -> tuple[np.ndarray, list, str]:
    """音声、口の動き [(開始秒, 形)]、エンジンが読んだかな"""
    v = VOICE[who]
    q = json.loads(api("/audio_query", {"text": text, "speaker": v["id"]}))
    q.update(speedScale=v["speed"], outputSamplingRate=SR, outputStereo=False, prePhonemeLength=0.06, postPhonemeLength=0.1, intonationScale=1.15)
    with wave.open(io.BytesIO(api("/synthesis", {"speaker": v["id"]}, q))) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    t, mouth = 0.06 / v["speed"], [(0.0, 0)]
    for ph in q["accent_phrases"]:
        for m in ph["moras"] + ([ph["pause_mora"]] if ph.get("pause_mora") else []):
            t += (m.get("consonant_length") or 0) / v["speed"]
            mouth.append((t, MOUTH.get(m["vowel"], 0)))
            t += m["vowel_length"] / v["speed"]
    mouth.append((t, 0))
    return a, mouth, q["kana"]


def tone(freqs, dur, decay, amp):
    t = np.arange(int(dur * SR)) / SR
    y = sum(np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t) for f in freqs)
    return (amp * y * np.exp(-t / decay) * np.minimum(1, t / 0.01)).astype(np.float32)


def add(buf, at, y):
    i = int(at * SR)
    n = min(len(y), len(buf) - i)
    if n > 0:
        buf[i:i + n] += y[:n]


def music(total: float, starts: list[float]) -> np.ndarray:
    """場内放送のチャイムと、うすい伴奏（どちらもここで合成しているので権利の心配がない）"""
    buf = np.zeros(int(total * SR) + SR, np.float32)
    for i, f in enumerate((523.3, 659.3, 784.0, 1046.5)):
        add(buf, 0.15 + i * 0.36, tone([f], 1.8, 0.55, 0.16))
    for s in starts[1:]:
        for i, f in enumerate((784.0, 1046.5)):
            add(buf, s + 0.1 + i * 0.16, tone([f], 1.0, 0.3, 0.09))
    chords = [(174.6, 220.0, 261.6, 329.6), (164.8, 196.0, 246.9, 293.7), (146.8, 174.6, 220.0, 261.6), (130.8, 196.0, 233.1, 329.6)]
    t, i = 2.0, 0
    while t < total - 2:
        c = chords[i % 4]
        for k, f in enumerate((c[0], c[2], c[1], c[3], c[2], c[1])):
            add(buf, t + k * 0.42, tone([f], 1.6, 0.6, 0.014))
        t, i = t + 2.52, i + 1
    return buf


def frames(job) -> str:
    """1項目ぶんの映像を作る（項目ごとに並列）"""
    out, k, n0, n1, spans, subs = job
    load = lambda n: Image.open(out / n)
    bases = {s: np.asarray(load(f"base_{k}_{s}.png").convert("RGB")) for s in {x[2] for x in spans}}
    sub_rgba = {i: np.asarray(load(f"sub_{i}.png")).astype(np.uint16) for i in {x[3] for x in spans if x[3] is not None}}
    sp = {(w, m, b): np.asarray(load(f"sp_{w}_{m}_{b}.png")).astype(np.uint16) for w in POS for m in (0, 1, 2) for b in (0, 1)}

    def paste(dst, src, x, y):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + src.shape[1], W), min(y + src.shape[0], SUB_Y if src.shape[0] != 206 else H)
        s = src[y0 - y:y1 - y, x0 - x:x1 - x]
        d = dst[y0:y1, x0:x1]
        al = s[..., 3:]
        d[:] = ((s[..., :3] * al + d * (255 - al)) // 255).astype(np.uint8)

    dst = out / f"seg_{k}.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-tune", "animation", "-pix_fmt", "yuv420p", "-threads", "2", str(dst)], stdin=subprocess.PIPE)
    j, cached, key = 0, None, None
    for n in range(n0, n1):
        t = n / FPS
        while j + 1 < len(spans) and t >= spans[j + 1][0]:
            j += 1
        st, en, step, si, who, mouth = spans[j]
        since = t - st
        prev = spans[j - 1][2] if j else step
        if (step, si) != key:
            cached = bases[step].copy()
            if si is not None:
                paste(cached, sub_rgba[si], 0, SUB_Y)
            key = (step, si)
        f = cached.copy()
        if prev != step and since < 0.3:  # 黒板に書き足すときのなじませ
            a = int(since / 0.3 * 256)
            reg = np.s_[110:800, 360:1560]
            f[reg] = ((bases[step][reg].astype(np.uint16) * a + bases[prev][reg].astype(np.uint16) * (256 - a)) >> 8).astype(np.uint8)
        for w, (x, y) in POS.items():
            talk = t < en and who in (w, "both")
            m = 0
            if talk:
                for a, s in mouth:
                    if a <= since:
                        m = s
                    else:
                        break
            ph = 0 if w == "beaver" else 1.7
            dy = -abs(math.sin(since * 5.2)) * 11 if talk else math.sin(t * 1.6 + ph) * 3
            blink = int((t + ph) % 3.7 < 0.13)
            paste(f, sp[w, m, blink], x, int(y + dy))
        ff.stdin.write(f.tobytes())
    ff.stdin.close()
    if ff.wait():
        raise RuntimeError(f"ffmpeg が失敗: 項目 {k}")
    return str(dst)


ICONS = {"robot", "chat", "globe", "building", "tank"}


def check(p: dict, name: str) -> list[str]:
    """台本の形の点検。だめなところを日本語で返す"""
    bad = []
    if p.get("date") != name:
        bad.append(f"date がファイル名と違う: {p.get('date')}")
    if not 10 <= len(p.get("video_title", "")) <= 90:
        bad.append("video_title は10〜90字")
    kinds = [g["card"]["type"] for g in p["segments"]]
    if kinds[:1] != ["opening"] or kinds[-1:] != ["closing"] or "number" not in kinds or kinds.count("board") < 3:
        bad.append(f"構成は opening・board 3つ以上・number・closing: {kinds}")
    total = 0
    for g in p["segments"]:
        c, w = g["card"], g["id"]
        if c["type"] in ("board", "number"):
            if not g.get("sources") or not g.get("links") or not all(u.startswith("http") for u in g["links"]):
                bad.append(f"{w}: sources と links（URL）が要る")
            if len("／".join(g.get("sources", []))) > 60:
                bad.append(f"{w}: sources が長くて1行に収まらない")
        if c["type"] == "board":
            if len(c["rows"]) != 4 or c.get("icon") not in ICONS or len(c["kenmei"]) > 22:
                bad.append(f"{w}: 黒板は4行・icon は {sorted(ICONS)}・kenmei は22字まで")
            bad += [f"{w}: 黒板の行が長い: {v}" for k, v in c["rows"] if len(v) > 26 or len(k) > 4]
        if c["type"] == "opening" and not 3 <= len(c["topics"]) <= 5:
            bad.append("opening の topics は3〜5個")
        if c["type"] == "number" and not (isinstance(c.get("dots", 0), int) and 0 <= c.get("dots", 0) <= 36):
            bad.append("number の dots は36まで（多いときは0）")
        for line in g["lines"]:
            if line[0] not in ("beaver", "tsubame", "both"):
                bad.append(f"{w}: 話し手が不明 {line[0]}")
            for s in split(shown(line[1])):
                total += len(s)
                if len(s) > 60:
                    bad.append(f"{w}: 1文が長い（{len(s)}字）: {s}")
    if not 1600 <= total <= 3400:
        bad.append(f"せりふが合計{total}字（1,900〜2,800字が目安）")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("script", type=Path)
    ap.add_argument("--segment", help="この項目だけ作る")
    ap.add_argument("--readings", action="store_true", help="読みの点検だけ（動画は作らない）")
    ap.add_argument("--check", action="store_true", help="台本の形の点検だけ（VOICEVOX は要らない）")
    a = ap.parse_args()
    p = json.loads(a.script.read_text())
    bad = check(p, a.script.stem)
    if bad:
        sys.exit("台本を直してください\n- " + "\n- ".join(bad))
    if a.check:
        print("台本の形はOK")
        return
    if a.segment:
        p["segments"] = [s for s in p["segments"] if s["id"] == a.segment]
    dic = json.loads((HERE / "readings.json").read_text())
    words = dic["words"]
    register(dic["names"])
    d = dt.date.fromisoformat(p["date"])
    p["date_label"] = f"{d.month}月{d.day}日（{'月火水木金土日'[d.weekday()]}）"
    out = HERE / "out" / p["date"]
    out.mkdir(parents=True, exist_ok=True)

    # 1) 声
    t, voice, segs, subs, bases, reads, starts = 1.9, [], [], [], set(), [], []
    for k, g in enumerate(p["segments"]):
        s0, spans, step = (0.0 if k == 0 else t), [], 0
        starts.append(s0)
        spans.append((s0, s0, 0, None, None, []))
        bases.add((k, 0))
        t += 0.0 if k == 0 else 0.9
        for line in g["lines"]:
            who, text = line[0], line[1]
            step = line[2] if len(line) > 2 else step
            bases.add((k, step))
            for s in split(text):
                parts = [say(w, spoken(s, words)) for w in (("beaver", "tsubame") if who == "both" else (who,))]
                n = max(len(x[0]) for x in parts)
                y = sum(np.pad(x[0], (0, n - len(x[0]))) for x in parts) * (0.75 if len(parts) > 1 else 1)
                reads.append(f"{shown(s)}\n    {parts[0][2]}")
                subs.append([who, shown(s)])
                spans.append((t, t + n / SR, step, len(subs) - 1, who, parts[0][1]))
                voice.append((t, y))
                t += n / SR + 0.12
            t += 0.16
        t += 0.5 if k < len(p["segments"]) - 1 else 2.0
        segs.append((s0, t, spans))
    (out / "readings.txt").write_text("\n".join(reads))
    print(f"長さ {int(t // 60)}分{int(t % 60)}秒・字幕 {len(subs)}枚")
    if a.readings:
        return
    buf = music(t, starts)
    for at, y in voice:
        add(buf, at, y * 0.9)
    buf = buf[:int(t * SR)]
    with wave.open(str(out / "audio.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((np.clip(buf, -1, 1) * 32767).astype(np.int16).tobytes())

    # 2) 絵
    (out / "plan.json").write_text(json.dumps({**p, "bases": sorted(bases), "subs": subs}, ensure_ascii=False))
    subprocess.run(["node", str(HERE / "shoot.cjs"), str(out)], check=True)

    # 3) 映像と音を合わせる
    cut = [round(s[0] * FPS) for s in segs] + [round(t * FPS)]
    with ProcessPoolExecutor(4) as ex:
        parts = list(ex.map(frames, [(out, k, cut[k], cut[k + 1], s[2], subs) for k, s in enumerate(segs)]))
    (out / "list.txt").write_text("".join(f"file '{x}'\n" for x in parts))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(out / "list.txt"), "-i", str(out / "audio.wav"),
                    "-c:v", "copy", "-af", "loudnorm=I=-15:TP=-1.5:LRA=9", "-ar", "48000", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out / "video.mp4")], check=True)
    chap = "\n".join(f"{int(s // 60)}:{int(s % 60):02d} {g['nav']}" for s, g in zip(starts, p["segments"]))
    src = "\n".join(f"■{g['nav']} {'／'.join(g['sources'])}\n" + "\n".join(g.get("links", [])) for g in p["segments"] if g.get("sources"))
    (out / "description.txt").write_text(f"{p['video_title']}\n\n{chap}\n\n出典\n{src}\n\n声 {' / '.join(v['credit'] for v in VOICE.values())}\nこの番組は公開情報をもとにAIが台本を作り、合成音声でお届けしています。\n")
    print(out / "video.mp4")


if __name__ == "__main__":
    main()
