# Hand Control

Controls the mouse pointer with your hand using a webcam. MediaPipe finds the hand landmarks,
OpenCV draws the preview, and PyAutoGUI moves and clicks the pointer.

Based on [Equb/hand-control](https://github.com/Equb/hand-control), with local changes.

## Run it

```
pip install -r requirements.txt
python app.py
```

or double-click `Start Hand Control.bat` on Windows. Press ESC in the camera window to quit.

## Files

| File | Role |
|---|---|
| `app.py` | Entry point: camera loop and window |
| `camera_worker.py` | Grabs frames and runs hand-landmark detection |
| `controller.py` | Turns landmarks into pointer movement and clicks |
| `requirements.txt` | Pinned dependencies (Python 3.12; mediapipe 0.10.21 keeps the `mp.solutions` API) |

## Requirements

- Windows (uses PyAutoGUI's Windows backend)
- A webcam
- Python 3.12
