import time

import cv2
import mediapipe as mp

from camera_worker import CameraWorker
from controller import Controller

# Frames are grabbed on a background thread, so the processing loop always
# gets the NEWEST frame. Lag can no longer build up in a buffer over time.
cam = CameraWorker(0)

mpHands = mp.solutions.hands
hands = mpHands.Hands(
    model_complexity=0,               # lighter model = much faster tracking
    min_detection_confidence=0.7,
    min_tracking_confidence=0.5,
)
mpDraw = mp.solutions.drawing_utils

fps, fps_t0, fps_n = 0.0, time.time(), 0

while True:
    ok, img = cam.read(max_age=0.25)
    if not ok:
        # Nothing fresh from the camera - keep the window responsive anyway
        if cv2.waitKey(5) & 0xff == 27:
            break
        continue

    img = cv2.flip(img, 1)
    imgRGB = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    results = hands.process(imgRGB)

    if results.multi_hand_landmarks:
        Controller.hand_Landmarks = results.multi_hand_landmarks[0]
        mpDraw.draw_landmarks(img, Controller.hand_Landmarks, mpHands.HAND_CONNECTIONS)

        # Never let one bad frame kill the whole app
        try:
            Controller.update_fingers_status()
            Controller.cursor_moving()
            Controller.detect_scrolling()
            Controller.detect_zoomming()
            Controller.detect_clicking()
            Controller.detect_dragging()
        except Exception as e:
            # If a click/drag/zoom got interrupted, release everything so
            # nothing sticks (held button, held Ctrl)
            Controller.release_all()
            print('Recovered from error:', e)
    else:
        Controller.hand_Landmarks = None
        # No hand in frame: after a short grace period release anything the
        # hand left stuck (mid-drag button, Ctrl from zoom)
        Controller.hand_lost()

    # fps counter (updates once per second)
    fps_n += 1
    now = time.time()
    if now - fps_t0 >= 1.0:
        fps = fps_n / (now - fps_t0)
        fps_t0, fps_n = now, 0

    cv2.putText(img, f"{fps:.0f} fps   R: reset   ESC: quit",
                (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    cv2.imshow('Hand Tracker', img)
    key = cv2.waitKey(5) & 0xff
    if key == 27:
        break
    if key in (ord('r'), ord('R')):
        # Manual reset: drop all smoothing + gesture memory
        Controller._smoothed_hand = None
        Controller._reset_transient_state()
        print('Manual reset')

cam.release()
cv2.destroyAllWindows()

# Gestures:
#   move cursor      - open hand, point with index (landmark 9 follows)
#   freeze cursor    - all fingers up + thumb down
#   left click       - index fingertip between thumb tip and thumb base
#   right click      - middle fingertip between thumb tip and thumb base
#   double click     - ring fingertip between thumb tip and thumb base
#   drag             - make a fist (all fingers down) = hold, open = release
#   scroll up        - pinky up, other fingers down
#   scroll down      - index up, other fingers down
#   zoom in/out      - index + middle up, together = out, apart = in
