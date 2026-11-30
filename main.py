"""GhostTrace entry point."""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import sys
from logging.handlers import RotatingFileHandler

from config.settings import SettingsStore, app_home


def configure_logging(verbose: bool) -> None:
    """Log to a small rotating file. Captured text is never written to logs."""
    folder = app_home() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            folder / "ghosttrace.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    ]
    if sys.stderr is not None:  # absent in a windowed executable
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    for noisy in ("PIL", "RapidOCR", "sentence_transformers", "urllib3", "filelock",
                  "faiss", "httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GhostTrace – private screen memory")
    parser.add_argument("--minimized", action="store_true", help="start in the system tray")
    parser.add_argument("--verbose", action="store_true", help="write debug logs")
    parser.add_argument(
        "--download-model", action="store_true", help="download the embedding model and exit"
    )
    args = parser.parse_args(argv)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    if sys.stderr is None:  # windowed executable: progress bars have nowhere to go
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    configure_logging(args.verbose)
    log = logging.getLogger("ghosttrace")

    if args.download_model:
        from core.embeddings import download_model

        print(f"Embedding model installed in {download_model()}")
        return 0

    # Torch must be imported before Qt on Windows to avoid DLL load conflicts.
    import torch  # noqa: F401

    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox

    from core.embeddings import SentenceEmbedder, download_model
    from services.application import Application
    from ui.controller import Controller, Signals
    from ui.main_window import MainWindow
    from ui.styles import apply_theme
    from ui.system_tray import app_icon

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("GhostTrace")
    qt.setStyle("Fusion")
    qt.setQuitOnLastWindowClosed(False)

    # Two instances writing to the same index would corrupt it.
    lock = QLockFile(str(app_home() / "ghosttrace.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(
            None, "GhostTrace", "GhostTrace is already running. Check the system tray."
        )
        return 0

    settings = SettingsStore()
    apply_theme(qt, settings.current.theme)
    qt.setWindowIcon(app_icon())
    signals = Signals()
    embedder = SentenceEmbedder()
    try:
        application = Application(
            settings,
            embedder=embedder,
            on_status=signals.status.emit,
            on_error=signals.error.emit,
        )
    except Exception as error:
        log.exception("GhostTrace could not start")
        QMessageBox.critical(
            None,
            "GhostTrace could not start",
            f"{error}\n\nSee the log in {app_home() / 'logs'}.",
        )
        return 1

    controller = Controller(signals, application)
    window = MainWindow(controller)
    window.quit_requested.connect(qt.quit)
    qt.aboutToQuit.connect(controller.shutdown)
    # Windows sign-out or shutdown must not be blocked by close-to-tray.
    qt.commitDataRequest.connect(lambda _: window.quit())

    application.launch()
    if args.minimized and window.tray.available():
        window.show_status(controller.status)
    else:
        window.show()
    if application.startup_warning:
        QMessageBox.warning(window, "GhostTrace", application.startup_warning)
    if not embedder.available():
        answer = QMessageBox.question(
            window,
            "Set up semantic search",
            "Search by meaning needs a local language model (all-MiniLM-L6-v2, about 90 MB). "
            "It is downloaded once from huggingface.co; none of your data is sent. Without "
            "it, only keyword search works.\n\nDownload it now?",
        )
        if answer == QMessageBox.StandardButton.Yes:
            window.statusBar().showMessage("Downloading the search model…")
            controller.run(
                download_model,
                lambda _: window.statusBar().showMessage("Semantic search is ready.", 10_000),
                lambda message: QMessageBox.warning(
                    window, "Download failed", f"The model could not be downloaded: {message}"
                ),
            )
    return qt.exec()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
