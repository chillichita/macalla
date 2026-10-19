#!/usr/bin/env python3
"""
Macalla probe — step 1.0.
Runs full pipeline on each URL in a file, prints results.
No DB, no API, no bot.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path




def load_dotenv(path: Path = Path(".env")) -> None:
    """Set VARS from .env into os.environ if not already set. ~6 lines, no dep."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip())


def load_links(path: str) -> list[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]


def resolve_url(url: str) -> str:
    """Follow redirect so vm.tiktok.com → full URL (normalisation)."""
    import urllib.request
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=15)
        return resp.url or url
    except Exception:
        return url


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def download_video(url: str, out: Path, timeout: int = 60) -> bool:
    """yt-dlp → out.mp4. Returns True on success, False = fallback needed."""
    try:
        subprocess.run(
            ["yt-dlp", "-f", "best[ext=mp4]", "-o", str(out),
             "--no-playlist", "--max-filesize", "500M",
             url],
            capture_output=True, timeout=timeout, check=True)
        return out.stat().st_size > 0
    except Exception:
        return False


def download_video_playwright(url: str, out: Path, timeout: int = 90) -> bool:
    """Playwright fallback. Tries several strategies to grab video from page."""
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/150.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 720})
            page = context.new_page()

            try:
                page.goto(url, timeout=timeout * 1000, wait_until="domcontentloaded")
            except Exception:
                browser.close()
                return False

            # wait for video element to populate
            try:
                page.wait_for_selector("video[src], video[data-src]", timeout=10_000)
            except Exception:
                pass
            time.sleep(1)

            video_url = None

            # Strategy 1: <video src="...">
            for el in page.query_selector_all("video"):
                for attr in ("src", "data-src", "data-url", "data-video-url"):
                    val = el.get_attribute(attr)
                    if val and val.startswith("http"):
                        video_url = val
                        break
                if video_url:
                    break

            # Strategy 2: JSON data in scripts with video_url
            if not video_url:
                import re as _re
                for script in page.query_selector_all("script"):
                    text = script.inner_text()
                    for m in _re.finditer(r'("video_url"\s*:\s*")(https?[^"]+)', text):
                        video_url = m.group(2)
                        break
                    for m in _re.finditer(r'("playAddr"\s*:\s*")(https?[^"]+)', text):
                        video_url = m.group(2)
                        break
                    for m in _re.finditer(r'("url"\s*:\s*")(https?[^"]+video[^"]+)', text):
                        video_url = m.group(2)
                        break
                    if video_url:
                        break

            # Strategy 3: any mp4/m3u8 URL in the whole page
            if not video_url:
                html = page.content()
                for m in _re.finditer(r'(https?[^"\'\\\s<>]+\.(mp4|m3u8)[^"\'\\\s<>]*)',
                                     html):
                    video_url = m.group(1)
                    break

            # Strategy 4: try page.evaluate to extract from TikTok data
            if not video_url:
                try:
                    data = page.evaluate("""() => {
                        const el = document.querySelector('video');
                        if (el && el.src) return el.src;
                        const els = document.querySelectorAll('[data-video-url]');
                        if (els.length) return els[0].getAttribute('data-video-url');
                        return null;
                    }""")
                    if data:
                        video_url = data
                except Exception:
                    pass

            if not video_url:
                browser.close()
                return False

            # download from found URL
            import urllib.request as _ur
            try:
                ua = page.evaluate("() => navigator.userAgent")
                req = _ur.Request(video_url, headers={"User-Agent": ua})
                with _ur.urlopen(req, timeout=timeout) as src, open(out, "wb") as dst:
                    while chunk := src.read(8 * 1024 * 1024):
                        dst.write(chunk)
                browser.close()
                return out.stat().st_size > 0
            except Exception:
                browser.close()
                return False
    except Exception:
        return False


def extract_audio(video_path: Path, audio_path: Path, timeout: int = 120) -> bool:
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(video_path),
             "-vn", "-acodec", "libmp3lame", "-ar", "16000", "-ac", "1",
             str(audio_path)],
            capture_output=True, timeout=timeout, check=True)
        return audio_path.stat().st_size > 0
    except Exception:
        return False


def transcribe(audio_path: Path, model_size: str = "base") -> dict | None:
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments, info = model.transcribe(str(audio_path), language="ru",
                                          beam_size=3)
        text = " ".join(seg.text.strip() for seg in segments)
        return {
            "transcript": text,
            "language": info.language,
            "duration": info.duration,
        }
    except Exception as e:
        return {"error": str(e)}


def summarize(text: str, metadata: dict) -> dict:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return {"skipped": "ANTHROPIC_API_KEY not set"}
    from anthropic import Anthropic
    client = Anthropic(api_key=api_key)
    meta_str = json.dumps(metadata, ensure_ascii=False)
    prompt = (f"Вот транскрипт видео и его метаданные.\n\n"
              f"Метаданные: {meta_str}\n\n"
              f"Транскрипт:\n{text}\n\n"
              f"Сделай:\n"
              f"1. Краткое резюме (2-3 предложения) на русском.\n"
              f"2. 3-5 тегов (ключевых слов) на русском, через запятую.\n"
              f"Если транскрипт пустой — напиши об этом и сделай резюме из метаданных.\n\n"
              f"Ответь строго в формате JSON:\n"
              f'{{"summary": "...", "tags": ["тег1", "тег2", "тег3"]}}')
    try:
        resp = client.messages.create(
            model="claude-haiku-5-5",
            max_tokens=500,
            messages=[{"role": "user", "content": prompt}],
        )
        text_resp = ""
        for block in resp.content:
            if hasattr(block, "text"):
                text_resp = block.text
                break
        # extract JSON from response (Claude may wrap in ```json)
        text_resp = text_resp.strip()
        if text_resp.startswith("```"):
            text_resp = text_resp.split("\n", 1)[1]
            text_resp = text_resp.rsplit("```", 1)[0]
        result = json.loads(text_resp.strip())
        return result
    except Exception as e:
        return {"error": str(e)}


def process_one(url: str, model_size: str, temp_dir: Path, has_key: bool) -> dict:
    result = {"url": url, "status": "pending", "steps": {}}

    # 1. Normalise
    t0 = time.time()
    resolved = resolve_url(url)
    result["resolved_url"] = resolved
    uh = url_hash(resolved)
    result["url_hash"] = uh
    result["steps"]["normalise"] = {"ok": True, "sec": round(time.time() - t0, 2)}

    # 2. Download
    t0 = time.time()
    video_path = temp_dir / f"{uh}.mp4"
    ok = download_video(resolved, video_path)
    method = "yt-dlp"
    if not ok:
        ok = download_video_playwright(resolved, video_path)
        method = "playwright"
    if not ok:
        result["status"] = "error"
        result["error"] = "download failed (yt-dlp + playwright)"
        result["steps"]["download"] = {"ok": False, "method": method,
                                       "sec": round(time.time() - t0, 2)}
        return result
    video_size = video_path.stat().st_size
    result["steps"]["download"] = {"ok": True, "method": method,
                                   "size_mb": round(video_size / 1e6, 1),
                                   "sec": round(time.time() - t0, 2)}

    # 3. Audio
    t0 = time.time()
    audio_path = temp_dir / f"{uh}.mp3"
    ok = extract_audio(video_path, audio_path)
    result["steps"]["audio"] = {"ok": ok, "sec": round(time.time() - t0, 2)}
    if not ok:
        result["status"] = "error"
        result["error"] = "audio extraction failed"
        return result

    # 4. Transcribe
    t0 = time.time()
    transcript = transcribe(audio_path, model_size)
    result["steps"]["transcribe"] = {"ok": "error" not in transcript,
                                     "sec": round(time.time() - t0, 2)}
    if "error" in transcript:
        result["status"] = "error"
        result["error"] = transcript["error"]
        return result
    result["transcript"] = transcript["transcript"]
    result["language"] = transcript["language"]
    result["duration_sec"] = round(transcript["duration"], 1)

    # 5. Summarize (only with API key)
    if has_key:
        t0 = time.time()
        meta = {"duration": result.get("duration_sec")}
        summary = summarize(result.get("transcript", ""), meta)
        result["steps"]["summarize"] = {"ok": "error" not in summary and "skipped" not in summary,
                                        "sec": round(time.time() - t0, 2)}
        if "skipped" in summary:
            result["steps"]["summarize"]["skipped"] = True
        elif "error" in summary:
            result["steps"]["summarize"]["error"] = summary["error"]
        else:
            result["summary"] = summary.get("summary", "")
            result["tags"] = summary.get("tags", [])

    result["status"] = "done"
    return result


def main():
    parser = argparse.ArgumentParser(description="Macalla probe")
    parser.add_argument("links_file", help="Path to file with one URL per line")
    parser.add_argument("--model", default="base",
                        choices=["tiny", "base", "small", "medium"],
                        help="Whisper model size (default: base)")
    parser.add_argument("--json-out", type=Path, default=None,
                        help="Save full results as JSON file")
    args = parser.parse_args()

    links = load_links(args.links_file)
    if not links:
        print("No links found.")
        sys.exit(1)

    load_dotenv()
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    print(f"Loaded {len(links)} links. Whisper: {args.model}. "
          f"Claude: {'✓' if has_key else '✗ (skipped — ключ не задан)'}")
    if args.json_out:
        print(f"Results → {args.json_out}")
    print("=" * 70)

    results = []
    total_time = 0.0
    with tempfile.TemporaryDirectory(prefix="macalla_probe_") as tmpdir:
        tmp = Path(tmpdir)
        for i, url in enumerate(links, 1):
            print(f"\n--- [{i}/{len(links)}] {url[:90]}")
            sys.stdout.flush()
            t0 = time.time()
            r = process_one(url, args.model, tmp, has_key)
            elapsed = time.time() - t0
            total_time += elapsed
            r["total_sec"] = round(elapsed, 2)
            results.append(r)

            if r["status"] == "done":
                print(f"  ✓ {r.get('duration_sec', '?')}s, "
                      f"lang={r.get('language', '?')}")
                if r.get("tags"):
                    print(f"  Теги: {', '.join(r['tags'][:5])}")
                if r.get("summary"):
                    print(f"  Резюме: {r['summary'][:120]}...")
                transcript = r.get("transcript", "")
                if transcript:
                    print(f"  Транскрипт: {transcript[:80]}...")
                else:
                    print(f"  (транскрипт пустой — нет речи)")
            else:
                print(f"  ✗ {r.get('error', '?')}")
            print(f"  Steps: {r['steps']} | Total: {r['total_sec']}s")

            # gentle pause between downloads
            if i < len(links):
                pause = 3 + (i % 3) * 2  # 3-9s
                print(f"  Pause {pause}s...")
                time.sleep(pause)

    # Save JSON
    if args.json_out:
        args.json_out.write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    # Summary
    print("\n" + "=" * 70)
    done = [r for r in results if r["status"] == "done"]
    failed = [r for r in results if r["status"] != "done"]
    print(f"\nDone: {len(done)}/{len(results)}  |  Errors: {len(failed)}")
    if done:
        avg_t = sum(r["total_sec"] for r in done) / len(done)
        total_dur = sum(r.get("duration_sec", 0) for r in done)
        print(f"Avg time per video: {avg_t:.0f}s  |  Total audio: {total_dur:.0f}s")
    if failed:
        print("\nErrors:")
        for r in failed:
            print(f"  ✗ {r['url'][:80]} → {r.get('error', '?')}")


if __name__ == "__main__":
    main()