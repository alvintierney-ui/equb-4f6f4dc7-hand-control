"""
Camera worker thread.

Reads frames on a background thread as fast as the camera delivers them and
always exposes only the NEWEST frame. Without this, the main loop consumes a
queued buffer of old frames whenever processing dips below camera FPS (laptop
thermals, USB hiccups) - the app starts snappy and gets laggier the longer it
runs. With it, lag cannot build up by construction.
"""

import threading
import time

import cv2


class CameraWorker:
    def __init__(self, cam_index=0):
        self._cap = cv2.VideoCapture(cam_index)
        if not self._cap.isOpened():
            raise RuntimeError("Could not open camera")
        self._lock = threading.Lock()
        self._frame = None
        self._frame_time = 0.0
        self._running = True
        self._err = None
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while self._running:
            ok, frame = self._cap.read()
            if not ok:
                self._err = "camera read failed"
                continue
            with self._lock:
                self._frame = frame
                self._frame_time = time.time()

    def read(self, max_age=0.25):
        """Return (ok, frame) with ok=False when there is nothing fresh."""
        with self._lock:
            if (self._frame is None
                    or self._err
                    or time.time() - self._frame_time > max_age):
                return False, None
            return True, self._frame

    def release(self):
        self._running = False
        self._thread.join(timeout=1.0)
        self._cap.release()
