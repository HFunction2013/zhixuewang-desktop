"""Paths, logging and small runtime helpers shared by the app."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

APP_NAME = "ZhixueScores"
APP_TITLE = "智学网成绩助手"


def app_data_dir() -> Path:
    override = os.environ.get("ZHIXUE_SCORES_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / "zhixue-scores"
    path.mkdir(parents=True, exist_ok=True)
    return path


def web_dir() -> Path:
    """Directory holding the bundled static UI files."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "zhixue_scores" / "web"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "web"


def setup_logging(data_dir: Path) -> logging.Logger:
    logger = logging.getLogger("zhixue_scores")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    try:
        fh = logging.FileHandler(data_dir / "app.log", encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    if sys.stderr is not None and not getattr(sys, "frozen", False):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def show_fatal_message(text: str) -> None:
    """Best-effort native message box for fatal startup errors (Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, text, APP_TITLE, 0x10)
            return
        except Exception:
            pass
    try:
        print(text, file=sys.stderr)
    except Exception:
        pass