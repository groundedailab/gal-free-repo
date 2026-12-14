# Reels agent

My AI agent watches the viral reels so I don't have to. For each link it:

1. **Downloads** the audio and stats with [yt-dlp](https://github.com/yt-dlp/yt-dlp) (views, likes, length).
2. **Transcribes** on your own PC with [faster-whisper](https://github.com/SYSTRAN/faster-whisper): free, offline, Hindi + English.
3. **Reports** the hooks, format and content patterns that are working, plus 5 original ideas for your channel.

Step 3 uses Claude if you set `ANTHROPIC_API_KEY`. No key? It writes `prompt.md`; paste it into any free chatbot.

## Run it

```
pip install -r requirements.txt      # also install ffmpeg
python reels_agent.py links.txt      # one link per line, see links.example.txt
```

Output in `report/`: `videos.json` (stats + transcripts), `prompt.md`, and `report.md` (with a key).
Bigger Whisper models are more accurate but slower: `--model medium`.

## Rules

- Learn from what works; **never copy** someone's reel.
- Only public videos. Respect each platform's terms; this is for personal research.
