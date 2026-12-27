"""Entry point: start the local API server and open the desktop window."""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

from . import __version__
from .config import APP_TITLE, app_data_dir, setup_logging, show_fatal_message
from .server import start_server
from .service import ZhixueService


def _existing_instance_url(lock_file: Path) -> str | None:
    if not lock_file.exists():
        return None
    try:
        info = json.loads(lock_file.read_text(encoding="utf-8"))
        url = str(info.get("url") or "")
        if not url.startswith("http://127.0.0.1:"):
            return None
        with urllib.request.urlopen(url + "api/status", timeout=0.8) as resp:
            if resp.status == 200:
                return url
    except Exception:
        return None
    return None


def _open_window(url: str, log, use_browser: bool = False) -> bool:
    """Open the pywebview window. Returns True if a desktop window was used."""
    if not use_browser:
        try:
            import webview

            webview.create_window(
                APP_TITLE,
                url,
                width=1380,
                height=900,
                min_size=(1040, 700),
                background_color="#f5f7fb",
            )
            webview.start()
            return True
        except Exception as exc:
            log.warning("desktop window unavailable (%s); falling back to the system browser", exc)
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="zhixue-scores", description=f"{APP_TITLE} {__version__}")
    parser.add_argument("--port", type=int, default=0, help="local HTTP port (0 = pick a free port)")
    parser.add_argument("--data-dir", default="", help="override the data directory")
    parser.add_argument("--browser", action="store_true", help="open in the system browser instead of a desktop window")
    parser.add_argument("--serve", action="store_true", help="only run the local server (no window, no browser)")
    parser.add_argument("--version", action="store_true", help="print version and exit")
    args = parser.parse_args(argv)

    if args.version:
        print(f"zhixue-scores {__version__}")
        return 0

    data_dir = Path(args.data_dir).expanduser() if args.data_dir else app_data_dir()
    log = setup_logging(data_dir)
    log.info("starting %s %s (data dir: %s)", APP_TITLE, __version__, data_dir)

    lock_file = data_dir / "instance.json"
    existing = _existing_instance_url(lock_file)
    if existing and not args.serve:
        log.info("existing instance found at %s", existing)
        _open_window(existing, log, use_browser=args.browser)
        return 0

    try:
        service = ZhixueService(data_dir, log)
        server, port = start_server(service, args.port)
        url = f"http://127.0.0.1:{port}/"
        try:
            lock_file.write_text(json.dumps({"url": url, "pid": __import__("os").getpid()}), encoding="utf-8")
        except OSError:
            pass
        log.info("listening on %s", url)
        try:
            if args.serve:
                print(url, flush=True)
                while True:
                    time.sleep(1)
            elif _open_window(url, log, use_browser=args.browser):
                server.shutdown()
            else:
                # Browser fallback keeps the server alive until the process is closed.
                while True:
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                lock_file.unlink(missing_ok=True)
            except OSError:
                pass
        return 0
    except Exception as exc:  # pragma: no cover - startup failure path
        log.error("fatal: %s\n%s", exc, traceback.format_exc())
        show_fatal_message(f"{APP_TITLE}启动失败：{exc}\n\n详细日志：{data_dir / 'app.log'}")
        return 1


if __name__ == "__main__":
    sys.exit(main())