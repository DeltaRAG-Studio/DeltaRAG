#!/usr/bin/env python3
"""
DeltaRAG Promo Film Deterministic Renderer (Zero External Python Deps)
- Uses pure Python stdlib CDP WebSocket client + local Google Chrome headless
- Synthesizes matching 120 BPM 48kHz stereo electronic keynote soundtrack
- Pipes 1920x1080 frames straight to ffmpeg -> H.264 High Profile MP4
"""

import argparse
import base64
import hashlib
import json
import math
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

CHROME_PATH = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FFMPEG_PATH = "/opt/homebrew/bin/ffmpeg"
WIDTH = 1920
HEIGHT = 1080
BPM = 108.0
BEAT = 60.0 / BPM         # 0.5556s
BAR = BEAT * 4.0          # 2.2222s
DURATION = 34.0


# ================= MINIMAL STDLIB RFC-6455 WEBSOCKET CLIENT =================
class SimpleCDPClient:
    def __init__(self, ws_url: str):
        assert ws_url.startswith("ws://")
        rest = ws_url[5:]
        host_port, path = rest.split("/", 1)
        path = "/" + path
        host, port = host_port.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=60)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed")
            buf += chunk
        header, self._leftover = buf.split(b"\r\n\r\n", 1)
        if b"101 " not in header.split(b"\r\n")[0]:
            raise RuntimeError(f"WebSocket handshake failed: {header!r}")
        self._msg_id = 0

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        if self._leftover:
            take = min(n, len(self._leftover))
            out.extend(self._leftover[:take])
            self._leftover = self._leftover[take:]
        while len(out) < n:
            chunk = self.sock.recv(min(65536, n - len(out)))
            if not chunk:
                raise RuntimeError("WebSocket EOF")
            out.extend(chunk)
        return bytes(out)

    def _send_text(self, text: str):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> str:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise RuntimeError("WebSocket closed by server")
            if opcode == 0x9:  # ping -> pong
                continue
            if opcode in (0x1, 0x0):
                return data.decode("utf-8")

    def call(self, method: str, params=None):
        self._msg_id += 1
        req_id = self._msg_id
        msg = {"id": req_id, "method": method}
        if params:
            msg["params"] = params
        self._send_text(json.dumps(msg))
        while True:
            raw = self._recv_frame()
            obj = json.loads(raw)
            if obj.get("id") == req_id:
                if "error" in obj:
                    raise RuntimeError(f"CDP error in {method}: {obj['error']}")
                return obj.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# ================= WARM STUDIO RHODES & MINIMAL LO-FI SOUNDTRACK (108 BPM) =================
def synthesize_soundtrack(wav_path: Path, duration: float = DURATION, sr: int = 48000):
    print(f"[audio] Synthesizing {duration:.1f}s 108 BPM warm Rhodes + studio reverb soundtrack...")
    total_samples = int(round(duration * sr))
    left = [0.0] * total_samples
    right = [0.0] * total_samples
    rng = random.Random(20261206)
    inv_sr = 1.0 / sr

    def add_rhodes_note(start_s: float, freq: float, dur_s: float, amp: float, pan: float = 0.5):
        i0 = max(0, int(start_s * sr))
        i1 = min(total_samples, int((start_s + dur_s) * sr))
        if i1 <= i0:
            return
        w = 2.0 * math.pi * freq
        # Subtle vintage stereo tremolo (Fender Rhodes signature warmth)
        trem_w = 2.0 * math.pi * 3.6
        g_l = math.cos(pan * math.pi * 0.5)
        g_r = math.sin(pan * math.pi * 0.5)
        for i in range(i0, i1):
            lt = (i - i0) * inv_sr
            # Soft hammer attack + warm natural piano decay
            atk = min(1.0, lt / 0.018)
            body_env = atk * math.exp(-lt * (1.25 / max(0.5, dur_s * 0.6)))
            tine_env = atk * math.exp(-lt * 11.5)
            # Release tail
            rem = (i1 - i) * inv_sr
            rel = min(1.0, rem / 0.12)
            # Warm Rhodes timbre: pure sine fundamental + gentle 2nd harmonic + brief soft bell tine (3rd)
            sig = (
                math.sin(w * lt) * 0.78
                + math.sin(2.0 * w * lt) * 0.14 * math.exp(-lt * 3.5)
                + math.sin(3.0 * w * lt) * 0.08 * tine_env
            ) * body_env * rel * amp
            trem = 0.90 + 0.10 * math.sin(trem_w * (start_s + lt))
            left[i] += sig * g_l * (1.0 + 0.08 * math.sin(trem_w * (start_s + lt)))
            right[i] += sig * g_r * trem

    # 1. Lush, unhurried Rhodes Electric Piano chord progression (Fmaj9 -> Em7 -> Dm11 -> Cmaj9)
    # Humanized upward chord roll (16ms stagger per note)
    progression = [
        [174.61, 220.00, 261.63, 329.63, 392.00],  # Fmaj9
        [164.81, 196.00, 246.94, 293.66, 392.00],  # Em7
        [146.83, 220.00, 261.63, 329.63, 349.23],  # Dm11
        [130.81, 196.00, 246.94, 293.66, 329.63],  # Cmaj9
    ]
    # Sparse, tasteful warm Rhodes top-note motif (only 2-3 calm notes per bar)
    motifs = [
        [(0.0, 523.25), (1.5, 659.25), (3.0, 587.33)],
        [(0.0, 493.88), (2.0, 587.33), (3.5, 523.25)],
        [(0.0, 440.00), (1.5, 523.25), (3.0, 493.88)],
        [(0.0, 392.00), (2.0, 523.25)],
    ]

    num_bars = int(duration / BAR) + 1
    for bar in range(num_bars):
        bar_t = bar * BAR
        if bar_t >= duration - 1.2:
            break
        is_finale = (bar_t >= 29.8)
        chord = progression[3] if is_finale else progression[bar % 4]
        dur = (duration - bar_t - 0.1) if is_finale else (BAR * 1.08)
        vol = 0.115 if is_finale else 0.105

        for idx, freq in enumerate(chord):
            pan = 0.28 + 0.44 * (idx / max(1, len(chord) - 1))
            add_rhodes_note(bar_t + idx * 0.018, freq, dur, vol, pan)

        # Warm deep sine sub-bass root note
        root_f = chord[0] * 0.5
        i0 = int(bar_t * sr)
        i1 = min(total_samples, int((bar_t + dur) * sr))
        w_sub = 2.0 * math.pi * root_f
        for i in range(i0, i1):
            lt = (i - i0) * inv_sr
            env = min(1.0, lt / 0.06) * math.exp(-lt * 0.55) * min(1.0, (i1 - i) * inv_sr / 0.18)
            s = math.sin(w_sub * lt) * env * 0.16
            left[i] += s
            right[i] += s

        # Calm sparse top motif during Screen Studio product shots (Bars 2..12)
        if 2 <= bar <= 12:
            for beat_off, mf in motifs[bar % 4]:
                nt = bar_t + beat_off * BEAT
                if nt < 29.5:
                    add_rhodes_note(nt, mf, 1.35, 0.068, 0.62 if (bar % 2 == 0) else 0.38)

    # 2. Gentle, understated minimalist pulse during product walkthrough (3.8s .. 29.8s)
    total_beats = int(duration / BEAT)
    for b in range(total_beats):
        t0 = b * BEAT
        if not (3.8 <= t0 < 29.8):
            continue
        in_bar = b % 4

        # Soft, pillowy warm kick on beats 1 and 3 (and gentle ghost kick on 3.5 every other bar)
        if in_bar in (0, 2):
            i0 = int(t0 * sr)
            k_len = int(0.18 * sr)
            phase = 0.0
            for k in range(min(k_len, total_samples - i0)):
                lt = k * inv_sr
                freq = 42.0 + 68.0 * math.exp(-lt * 34.0)
                phase += 2.0 * math.pi * freq * inv_sr
                s = math.sin(phase) * math.exp(-lt * 19.0) * 0.22
                left[i0 + k] += s
                right[i0 + k] += s

        # Delicate warm finger-snap / brushed rim on beats 2 & 4
        if in_bar in (1, 3):
            i0 = int(t0 * sr)
            r_len = int(0.065 * sr)
            lp_prev = 0.0
            for k in range(min(r_len, total_samples - i0)):
                lt = k * inv_sr
                # Smooth warm woody click + soft brush noise (low-passed so never harsh!)
                raw = (rng.random() * 2.0 - 1.0) * math.exp(-lt * 62.0) * 0.065
                lp_prev = lp_prev * 0.72 + raw * 0.28
                wood = math.sin(2.0 * math.pi * 620.0 * lt) * math.exp(-lt * 95.0) * 0.045
                left[i0 + k] += (lp_prev + wood) * 0.92
                right[i0 + k] += (lp_prev + wood) * 1.08

        # Whisper-quiet offbeat shaker pulse
        sh_t = t0 + BEAT * 0.5
        if sh_t < 29.6:
            i0 = int(sh_t * sr)
            s_len = int(0.032 * sr)
            lp_prev = 0.0
            for k in range(min(s_len, total_samples - i0)):
                lt = k * inv_sr
                raw = (rng.random() * 2.0 - 1.0) * math.exp(-lt * 95.0) * 0.035
                lp_prev = lp_prev * 0.65 + raw * 0.35
                left[i0 + k] += lp_prev * 1.05
                right[i0 + k] += lp_prev * 0.95

    # 3. Crisp, authentic macOS UI Click Foley right when cursor clicks "Treemap" at 18.45s
    click_i0 = int(18.45 * sr)
    click_len = int(0.022 * sr)
    for k in range(min(click_len, total_samples - click_i0)):
        lt = k * inv_sr
        f = 1280.0 * math.exp(-lt * 110.0) + 320.0
        s = math.sin(2.0 * math.pi * f * lt) * math.exp(-lt * 185.0) * 0.24
        left[click_i0 + k] += s * 0.85
        right[click_i0 + k] += s * 1.15

    # 4. Warm Studio Stereo Reverb (damped multi-tap early reflections + lush tail)
    taps = [
        (int(0.037 * sr), 0.19, 0.08),
        (int(0.063 * sr), 0.07, 0.17),
        (int(0.097 * sr), 0.13, 0.06),
        (int(0.143 * sr), 0.05, 0.12),
        (int(0.211 * sr), 0.09, 0.04),
        (int(0.289 * sr), 0.04, 0.08),
    ]
    out_l = left[:]
    out_r = right[:]
    for delay, gl, gr in taps:
        lp_l = 0.0
        lp_r = 0.0
        for i in range(delay, total_samples):
            # Warm low-pass damping inside reverb so it sounds velvety, never metallic
            lp_l = lp_l * 0.68 + left[i - delay] * 0.32
            lp_r = lp_r * 0.68 + right[i - delay] * 0.32
            out_l[i] += lp_l * gl + lp_r * gr * 0.5
            out_r[i] += lp_r * gl + lp_l * gr * 0.5

    # Gentle master warm soft-clip + smooth fade-in (0.4s) & fade-out (1.4s)
    fade_in = int(0.4 * sr)
    fade_out_start = int((duration - 1.4) * sr)
    pcm = bytearray(total_samples * 4)
    for i in range(total_samples):
        g = 1.0
        if i < fade_in:
            g = i / max(1, fade_in)
        elif i >= fade_out_start:
            g = max(0.0, 1.0 - (i - fade_out_start) / max(1, total_samples - fade_out_start))
        lv = math.tanh(out_l[i] * 1.25) * g
        rv = math.tanh(out_r[i] * 1.25) * g
        struct.pack_into("<hh", pcm, i * 4, int(lv * 31500), int(rv * 31500))

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    print(f"[audio] Wrote {wav_path} ({wav_path.stat().st_size / 1024:.0f} KB)")


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch_chrome(port: int, user_data_dir: str):
    cmd = [
        CHROME_PATH,
        "--headless=new",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        f"--window-size={WIDTH},{HEIGHT}",
        "--force-device-scale-factor=1",
        "--hide-scrollbars",
        "--disable-gpu-sandbox",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--autoplay-policy=no-user-gesture-required",
        "about:blank",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws_url = None
    for _ in range(80):
        time.sleep(0.15)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and "webSocketDebuggerUrl" in t:
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            if ws_url:
                break
        except Exception:
            pass
    if not ws_url:
        proc.terminate()
        raise RuntimeError("Could not connect to headless Chrome CDP")
    return proc, ws_url


def main():
    parser = argparse.ArgumentParser(description="Render DeltaRAG promo film to MP4 or keyframe PNGs")
    parser.add_argument("--lang", choices=["zh", "en"], default="zh")
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--keyframes", action="store_true", help="Export 10 keyframe PNGs for visual QA")
    parser.add_argument("--out", type=str, default=None)
    args = parser.parse_args()

    promo_dir = Path(__file__).resolve().parent
    html_path = promo_dir / "deltarag-promo.html"
    if not html_path.exists():
        raise FileNotFoundError(html_path)

    port = find_free_port()
    tmp_dir = tempfile.mkdtemp(prefix="deltarag_chrome_")
    chrome_proc = None
    cdp = None

    try:
        print(f"[chrome] Launching headless Chrome on CDP port {port}...")
        chrome_proc, ws_url = launch_chrome(port, tmp_dir)
        cdp = SimpleCDPClient(ws_url)
        cdp.call("Page.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": WIDTH,
            "height": HEIGHT,
            "deviceScaleFactor": 1,
            "mobile": False,
        })

        url = f"file://{html_path}?lang={args.lang}&capture=1"
        print(f"[chrome] Loading {url}")
        cdp.call("Page.navigate", {"url": url})
        time.sleep(1.0)

        # Wait until __RENDER_FRAME is ready
        for _ in range(40):
            res = cdp.call("Runtime.evaluate", {"expression": "typeof window.__RENDER_FRAME === 'function'", "returnByValue": True})
            if res.get("result", {}).get("value") is True:
                break
            time.sleep(0.1)

        if args.keyframes:
            kf_dir = Path(args.out) if args.out else (promo_dir / f"keyframes_{args.lang}")
            kf_dir.mkdir(parents=True, exist_ok=True)
            stamps = [2.4, 5.0, 7.6, 11.4, 14.1, 18.45, 20.5, 24.4, 28.6, 32.2]
            for idx, ts in enumerate(stamps, 1):
                cdp.call("Runtime.evaluate", {"expression": f"window.__RENDER_FRAME({ts:.4f})"})
                shot = cdp.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
                out_png = kf_dir / f"kf_{idx:02d}_{ts:05.2f}s.png"
                out_png.write_bytes(base64.b64decode(shot["data"]))
                print(f"[keyframe] Saved {out_png.name}")
            return

        # Full MP4 render
        out_mp4 = Path(args.out) if args.out else (promo_dir / f"deltarag-promo-{args.lang}.mp4")
        wav_path = Path(tmp_dir) / f"soundtrack_{args.lang}.wav"
        synthesize_soundtrack(wav_path, duration=DURATION)

        total_frames = int(round(DURATION * args.fps))
        ffmpeg_cmd = [
            FFMPEG_PATH,
            "-y",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-framerate", str(args.fps),
            "-i", "-",
            "-i", str(wav_path),
            "-c:v", "libx264",
            "-profile:v", "high",
            "-level:v", "4.2",
            "-pix_fmt", "yuv420p",
            "-crf", "16",
            "-preset", "medium",
            "-c:a", "aac",
            "-b:a", "256k",
            "-ar", "48000",
            "-movflags", "+faststart",
            "-shortest",
            str(out_mp4),
        ]
        print(f"[render] Rendering {total_frames} frames ({WIDTH}x{HEIGHT} @ {args.fps}fps) -> {out_mp4}")
        ff_proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        t_start = time.time()
        for f in range(total_frames):
            sec = f / args.fps
            cdp.call("Runtime.evaluate", {"expression": f"window.__RENDER_FRAME({sec:.5f})"})
            shot = cdp.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
            ff_proc.stdin.write(base64.b64decode(shot["data"]))
            if (f + 1) % 120 == 0 or f == total_frames - 1:
                elapsed = time.time() - t_start
                fps_actual = (f + 1) / max(0.01, elapsed)
                eta = (total_frames - f - 1) / max(0.01, fps_actual)
                print(f"[render] {f+1:4d}/{total_frames} ({(f+1)/total_frames*100:5.1f}%) | {fps_actual:4.1f} f/s | ETA {eta:4.0f}s", flush=True)

        ff_proc.stdin.close()
        stderr_out = ff_proc.stderr.read().decode("utf-8", errors="replace")
        ret = ff_proc.wait()
        if ret != 0:
            raise RuntimeError(f"ffmpeg failed ({ret}):\n{stderr_out[-1200:]}")
        size_mb = out_mp4.stat().st_size / (1024 * 1024)
        print(f"[done] Exported {out_mp4} ({size_mb:.2f} MB) in {time.time() - t_start:.1f}s")
    finally:
        if cdp:
            cdp.close()
        if chrome_proc:
            chrome_proc.terminate()
            try:
                chrome_proc.wait(timeout=5)
            except Exception:
                chrome_proc.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
