"""Reels agent: watches viral short videos for you and reports the format, content and hook.

Steps for each link:
  1. yt-dlp downloads the video's audio and reads its stats (views, likes, length).
  2. faster-whisper transcribes the audio on your own PC (free, offline; Hindi and English work).
  3. An AI reads all transcripts together and reports which hooks, formats and ideas are working.

Step 3 uses Claude if ANTHROPIC_API_KEY is set. Without a key it writes prompt.md, which you can paste
into any free chatbot (Claude.ai, ChatGPT, Gemini).

Usage:
  pip install -r requirements.txt          (ffmpeg must also be installed)
  python reels_agent.py links.txt          (one YouTube Shorts / Instagram Reel link per line)
  python reels_agent.py links.txt --model small --out report

Use it to learn what works, never to copy someone's reel.
"""
import argparse
import json
import os
import pathlib
import sys

import yt_dlp
from faster_whisper import WhisperModel

PROMPT = """You are a short-video strategist. Below are transcripts and stats of {n} viral short videos.
Study them together and report, in plain language:
1. HOOKS: the first sentence of each video, and which hook patterns repeat (question, shock number, \
"I tried X", myth-bust, etc.).
2. FORMAT: length, pacing, structure (hook > problem > reveal > call to action), talking head vs voice-over.
3. CONTENT: topics and angles that drew the most views, and why they likely worked.
4. 5 IDEAS for my own channel that use these patterns with original content. Do not copy any video.
Base every claim on the transcripts and numbers below; say "not clear from the data" when unsure.

{body}"""


def fetch(url, folder):
    """Download audio only and return the video's stats."""
    opts = {"format": "bestaudio/best", "outtmpl": str(folder / "%(id)s.%(ext)s"), "quiet": True, "noprogress": True,
            "noplaylist": True, "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}]}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return {"id": info.get("id"), "url": url, "title": info.get("title"), "channel": info.get("uploader"),
            "views": info.get("view_count"), "likes": info.get("like_count"),
            "seconds": info.get("duration"), "audio": str(folder / f"{info.get('id')}.mp3")}


def transcribe(model, path):
    segments, info = model.transcribe(path, vad_filter=True)
    return info.language, " ".join(s.text.strip() for s in segments)


def analyse(prompt):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    import anthropic
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(model=os.environ.get("REELS_MODEL", "claude-haiku-5-5"), max_tokens=3000,
                                 messages=[{"role": "user", "content": prompt}])
    return msg.content[0].text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("links", help="text file with one link per line")
    ap.add_argument("--model", default="small", help="whisper size: tiny, base, small, medium, large-v3")
    ap.add_argument("--out", default="report", help="output folder")
    a = ap.parse_args()

    out = pathlib.Path(a.out)
    audio = out / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    links = [l.strip() for l in open(a.links, encoding="utf-8") if l.strip() and not l.startswith("#")]
    whisper = WhisperModel(a.model, device="auto", compute_type="auto")

    rows = []
    for i, url in enumerate(links, 1):
        print(f"[{i}/{len(links)}] {url}")
        try:
            v = fetch(url, audio)
            v["language"], v["transcript"] = transcribe(whisper, v["audio"])
            rows.append(v)
        except Exception as e:  # one broken link should not stop the rest
            print(f"  skipped: {e}", file=sys.stderr)

    (out / "videos.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    rows.sort(key=lambda r: r.get("views") or 0, reverse=True)
    body = "\n\n".join(f"### {r['title']} ({r['channel']})\nviews {r['views']} · likes {r['likes']} · "
                       f"{r['seconds']} s · {r['language']}\n{r['transcript']}" for r in rows)
    prompt = PROMPT.format(n=len(rows), body=body)
    (out / "prompt.md").write_text(prompt, encoding="utf-8")

    report = analyse(prompt)
    if report:
        (out / "report.md").write_text(report, encoding="utf-8")
        print(f"\nDone: {out / 'report.md'}")
    else:
        print(f"\nNo ANTHROPIC_API_KEY set. Paste {out / 'prompt.md'} into any free chatbot for the report.")


if __name__ == "__main__":
    main()
