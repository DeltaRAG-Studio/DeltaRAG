#!/usr/bin/env python3
"""Capture 2x Retina (2400x3600) PNG screenshots of deltarag-poster.html."""

import argparse
import base64
import shutil
import tempfile
import time
from pathlib import Path

from render_video import SimpleCDPClient, find_free_port, launch_chrome


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=["zh", "en", "both"], default="both")
    parser.add_argument("--scale", type=int, default=2)
    args = parser.parse_args()

    promo_dir = Path(__file__).resolve().parent
    html_path = promo_dir / "deltarag-poster.html"
    langs = ["zh", "en"] if args.lang == "both" else [args.lang]

    port = find_free_port()
    tmp_dir = tempfile.mkdtemp(prefix="deltarag_poster_")
    chrome_proc = None
    cdp = None
    try:
        chrome_proc, ws_url = launch_chrome(port, tmp_dir)
        cdp = SimpleCDPClient(ws_url)
        cdp.call("Page.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": 1200,
            "height": 1800,
            "deviceScaleFactor": args.scale,
            "mobile": False,
        })

        for lg in langs:
            url = f"file://{html_path}?lang={lg}"
            cdp.call("Page.navigate", {"url": url})
            time.sleep(0.9)
            shot = cdp.call("Page.captureScreenshot", {
                "format": "png",
                "fromSurface": True,
                "clip": {"x": 0, "y": 0, "width": 1200, "height": 1800, "scale": 1},
            })
            out_png = promo_dir / f"deltarag-poster-{lg}.png"
            out_png.write_bytes(base64.b64decode(shot["data"]))
            print(f"[poster] Saved {out_png} ({out_png.stat().st_size / 1024:.0f} KB)")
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
