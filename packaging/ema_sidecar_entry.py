"""PyInstaller giriş noktası: EMA ses motoru yan süreci (ADR 0091)."""

import multiprocessing

from artemis.channels.voice.ema_sidecar import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
