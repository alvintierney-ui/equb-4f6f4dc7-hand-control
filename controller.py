"""
Hand-gesture mouse controller - v2, drift-free rewrite.

Why v1 got worse the longer you used it (and how v2 fixes it):
  1. CURSOR DRIFT: v1 moved the cursor by "old position + amplified delta" -
     an integral of every amplified hand motion, so tiny errors accumulated
     forever. v2 maps the hand position straight onto an ABSOLUTE screen
     position (like a touchscreen). The cursor is a pure function of where
     your hand is RIGHT NOW, so it mathematically cannot drift, and screen
     corners are always reachable by construction.
  2. GESTURE FLICKER: v1 decided finger up/down with a raw comparison every
     frame - borderline gestures flickered, causing random clicks/scrolls.
     v2 uses a hysteresis band scaled to hand size + 2-frame debounce.
  3. STUCK STATES: an interrupted drag left the mouse button held; an
     interrupted zoom left Ctrl down. v2 tracks both and force-releases
     them whenever the hand leaves the frame or an error occurs.
"""

import math
import time
import ctypes

import pyautogui

# Kill pyautogui's built-in 100ms pause between calls (biggest lag source)
pyautogui.PAUSE = 0
pyautogui.MINIMUM_DURATION = 0
pyautogui.MINIMUM_SLEEP = 0
# This app IS the mouse driver and screen corners are legitimate targets.
# The real emergency exit is ESC in the camera window.
pyautogui.FAILSAFE = False

# Direct Win32 cursor move - near-zero latency on Windows
try:
    _user32 = ctypes.windll.user32
except AttributeError:
    _user32 = None


class Controller:
    # ---------- cursor mapping ----------
    ACTIVE_MIN = 0.12        # camera-frame margins outside this zone are clamped;
    ACTIVE_MAX = 0.88        # the central band maps to the full screen (~1.6x gain)
    HAND_SMOOTH = 0.55       # 0..1  raw-hand smoothing (lower = smoother)
    CURSOR_APPROACH = 0.45   # 0..1  how fast the cursor chases its target
    DEADBAND_PX = 5          # per-axis: closer than this = cursor holds still

    # ---------- gesture robustness ----------
    HYST_FRACTION = 0.30     # finger hysteresis band, as a fraction of hand size
    GESTURE_FRAMES = 2       # a gesture must hold this many frames before firing
    CLICK_REFRACTORY = 0.30  # min seconds between clicks of the same type
    SCROLL_COOLDOWN = 0.15
    ZOOM_COOLDOWN = 0.25
    ZOOM_WINDOW = 0.05
    HAND_LOST_RELEASE = 0.40  # seconds without a hand before stuck keys/buttons release

    # ---------- state ----------
    hand_Landmarks = None
    dragging = False
    _ctrl_down = False
    _hand_seen_at = None
    _hand_absent_since = None   # when the hand most recently left the frame
    _lost_release_done = True
    _smoothed_hand = None
    _stable_counts = {}
    _click_state = {}
    _last_scroll = 0.0
    _last_zoom = 0.0

    screen_width, screen_height = pyautogui.size()

    # finger states (kept up to date by update_fingers_status)
    little_finger_down = None
    little_finger_up = None
    index_finger_down = None
    index_finger_up = None
    middle_finger_down = None
    middle_finger_up = None
    ring_finger_down = None
    ring_finger_up = None
    Thump_finger_down = None
    Thump_finger_up = None
    all_fingers_down = None
    all_fingers_up = None
    index_finger_within_Thumb_finger = None
    middle_finger_within_Thumb_finger = None
    little_finger_within_Thumb_finger = None
    ring_finger_within_Thumb_finger = None

    # ------------------------------------------------------------------
    # Cursor
    # ------------------------------------------------------------------
    @staticmethod
    def get_position(hand_x, hand_y):
        now = time.time()
        Controller._hand_seen_at = now
        Controller._lost_release_done = False

        # Hand just came back after an absence: snap the smoother to the new
        # position instead of gliding in from the stale ghost position.
        absent = Controller._hand_absent_since
        if absent is not None and now - absent > Controller.HAND_LOST_RELEASE:
            Controller._smoothed_hand = None
            Controller._reset_transient_state()
        Controller._hand_absent_since = None

        # Smooth the raw hand point to remove tremor
        s = Controller._smoothed_hand
        if s is None:
            s = [hand_x, hand_y]
        s[0] += Controller.HAND_SMOOTH * (hand_x - s[0])
        s[1] += Controller.HAND_SMOOTH * (hand_y - s[1])
        Controller._smoothed_hand = s

        # ABSOLUTE mapping: a pure function of the current hand position.
        # Nothing accumulates -> the cursor can never drift away from the hand.
        # Push-to-edge: exponential smoothing converges toward the boundary
        # (0.879999...) without ever reaching it, so hands near the zone edge
        # are PINNED to the boundary. Without this the cursor always stops
        # 2-3px short of the real screen edge, breaking hotspots & the taskbar.
        EDGE_EPS = 0.004   # 0.4% of frame ~= 8px of screen
        hx = s[0]
        if hx >= Controller.ACTIVE_MAX - EDGE_EPS:
            hx = Controller.ACTIVE_MAX
        elif hx <= Controller.ACTIVE_MIN + EDGE_EPS:
            hx = Controller.ACTIVE_MIN
        hy = s[1]
        if hy >= Controller.ACTIVE_MAX - EDGE_EPS:
            hy = Controller.ACTIVE_MAX
        elif hy <= Controller.ACTIVE_MIN + EDGE_EPS:
            hy = Controller.ACTIVE_MIN
        edge_x = hx == Controller.ACTIVE_MIN or hx == Controller.ACTIVE_MAX
        edge_y = hy == Controller.ACTIVE_MIN or hy == Controller.ACTIVE_MAX

        span = Controller.ACTIVE_MAX - Controller.ACTIVE_MIN
        tx = (hx - Controller.ACTIVE_MIN) / span * (Controller.screen_width - 1)
        ty = (hy - Controller.ACTIVE_MIN) / span * (Controller.screen_height - 1)

        # Approach the target smoothly; freeze per-axis inside the deadband
        # (kills hand tremor) - except on edge axes, which snap straight to
        # the edge target (approach + int truncation would stop 2-3px short).
        cx, cy = pyautogui.position()
        dx = tx - cx
        dy = ty - cy
        if abs(dx) < Controller.DEADBAND_PX and not edge_x:
            dx = 0
        if abs(dy) < Controller.DEADBAND_PX and not edge_y:
            dy = 0
        if dx == 0 and dy == 0:
            return cx, cy
        a = Controller.CURSOR_APPROACH
        return (tx if edge_x else cx + dx * a,
                ty if edge_y else cy + dy * a)

    @staticmethod
    def cursor_moving():
        lm = Controller.hand_Landmarks.landmark
        x, y = Controller.get_position(lm[9].x, lm[9].y)
        cursor_freezed = Controller.all_fingers_up and Controller.Thump_finger_down
        if not cursor_freezed:
            if _user32 is not None:
                _user32.SetCursorPos(int(x), int(y))
            else:
                pyautogui.moveTo(x, y, duration=0)

    # ------------------------------------------------------------------
    # Finger states (hysteresis = no flicker)
    # ------------------------------------------------------------------
    @staticmethod
    def _finger_decide(tip_y, base_y, margin, current):
        """Hysteresis decision. Positive diff = tip above base = finger up.
        Inside the margin band the previous state is kept (no flicker)."""
        diff = base_y - tip_y
        if diff > margin:
            return True
        if diff < -margin:
            return False
        return current if current is not None else diff > 0

    @staticmethod
    def update_fingers_status():
        lm = Controller.hand_Landmarks.landmark
        hand_scale = math.hypot(lm[0].x - lm[9].x, lm[0].y - lm[9].y)
        margin = max(0.012, Controller.HYST_FRACTION * hand_scale)

        Controller.index_finger_up = Controller._finger_decide(lm[8].y, lm[5].y, margin, Controller.index_finger_up)
        Controller.middle_finger_up = Controller._finger_decide(lm[12].y, lm[9].y, margin, Controller.middle_finger_up)
        Controller.ring_finger_up = Controller._finger_decide(lm[16].y, lm[13].y, margin, Controller.ring_finger_up)
        Controller.little_finger_up = Controller._finger_decide(lm[20].y, lm[17].y, margin, Controller.little_finger_up)
        Controller.Thump_finger_up = Controller._finger_decide(lm[4].y, lm[13].y, margin, Controller.Thump_finger_up)

        Controller.index_finger_down = not Controller.index_finger_up
        Controller.middle_finger_down = not Controller.middle_finger_up
        Controller.ring_finger_down = not Controller.ring_finger_up
        Controller.little_finger_down = not Controller.little_finger_up
        Controller.Thump_finger_down = not Controller.Thump_finger_up

        Controller.all_fingers_up = (Controller.index_finger_up and Controller.middle_finger_up
                                     and Controller.ring_finger_up and Controller.little_finger_up)
        Controller.all_fingers_down = (Controller.index_finger_down and Controller.middle_finger_down
                                       and Controller.ring_finger_down and Controller.little_finger_down)

        thumb_tip_y, thumb_mcp_y = lm[4].y, lm[2].y
        Controller.index_finger_within_Thumb_finger = thumb_tip_y < lm[8].y < thumb_mcp_y
        Controller.middle_finger_within_Thumb_finger = thumb_tip_y < lm[12].y < thumb_mcp_y
        Controller.ring_finger_within_Thumb_finger = thumb_tip_y < lm[16].y < thumb_mcp_y
        Controller.little_finger_within_Thumb_finger = thumb_tip_y < lm[20].y < thumb_mcp_y

    # ------------------------------------------------------------------
    # Gesture debounce helper
    # ------------------------------------------------------------------
    @staticmethod
    def _stable(name, condition, frames=None):
        """True only once `condition` held for `frames` consecutive frames."""
        frames = Controller.GESTURE_FRAMES if frames is None else frames
        count = Controller._stable_counts.get(name, 0)
        count = count + 1 if condition else 0
        Controller._stable_counts[name] = count
        return count >= frames

    # ------------------------------------------------------------------
    # Gestures
    # ------------------------------------------------------------------
    @staticmethod
    def detect_scrolling():
        now = time.time()
        scroll_up = Controller._stable(
            "scroll_up",
            Controller.little_finger_up and Controller.index_finger_down
            and Controller.middle_finger_down and Controller.ring_finger_down)
        if scroll_up and now - Controller._last_scroll > Controller.SCROLL_COOLDOWN:
            Controller._last_scroll = now
            pyautogui.scroll(120)
            print("Scrolling UP")

        scroll_down = Controller._stable(
            "scroll_down",
            Controller.index_finger_up and Controller.middle_finger_down
            and Controller.ring_finger_down and Controller.little_finger_down)
        if scroll_down and now - Controller._last_scroll > Controller.SCROLL_COOLDOWN:
            Controller._last_scroll = now
            pyautogui.scroll(-120)
            print("Scrolling DOWN")

    @staticmethod
    def detect_zoomming():
        now = time.time()
        two_fingers = (Controller.index_finger_up and Controller.middle_finger_up
                       and Controller.ring_finger_down and Controller.little_finger_down)
        if not Controller._stable("zoom", two_fingers):
            return
        if now - Controller._last_zoom <= Controller.ZOOM_COOLDOWN:
            return
        lm = Controller.hand_Landmarks.landmark
        index_touches_middle = abs(lm[8].x - lm[12].x) <= Controller.ZOOM_WINDOW
        zooming_out = index_touches_middle
        Controller._last_zoom = now
        try:
            pyautogui.keyDown("ctrl")
            Controller._ctrl_down = True
            pyautogui.scroll(-50 if zooming_out else 50)
        finally:
            # Ctrl is ALWAYS released, even if scroll raises mid-gesture
            pyautogui.keyUp("ctrl")
            Controller._ctrl_down = False
        print("Zooming Out" if zooming_out else "Zooming In")

    @staticmethod
    def _fire_click(name, cond):
        """Latch-based click firing: needs the gesture to leave the zone for
        2+ frames to re-arm, plus a refractory period, so flickering can
        never fire repeated clicks."""
        now = time.time()
        st = Controller._click_state.setdefault(name, {"latched": False, "false_frames": 0, "last": 0.0})
        if cond:
            st["false_frames"] = 0
            if not st["latched"] and now - st["last"] >= Controller.CLICK_REFRACTORY:
                st["latched"] = True
                st["last"] = now
                return True
        else:
            st["false_frames"] += 1
            if st["false_frames"] >= 2:
                st["latched"] = False
        return False

    @staticmethod
    def detect_clicking():
        if Controller._fire_click(
                "left",
                Controller.index_finger_within_Thumb_finger
                and Controller.middle_finger_up and Controller.ring_finger_up
                and Controller.little_finger_up
                and not Controller.middle_finger_within_Thumb_finger
                and not Controller.ring_finger_within_Thumb_finger
                and not Controller.little_finger_within_Thumb_finger):
            pyautogui.click()
            print("Left Clicking")

        if Controller._fire_click(
                "right",
                Controller.middle_finger_within_Thumb_finger
                and Controller.index_finger_up and Controller.ring_finger_up
                and Controller.little_finger_up
                and not Controller.index_finger_within_Thumb_finger
                and not Controller.ring_finger_within_Thumb_finger
                and not Controller.little_finger_within_Thumb_finger):
            pyautogui.rightClick()
            print("Right Clicking")

        if Controller._fire_click(
                "double",
                Controller.ring_finger_within_Thumb_finger
                and Controller.index_finger_up and Controller.middle_finger_up
                and Controller.little_finger_up
                and not Controller.index_finger_within_Thumb_finger
                and not Controller.middle_finger_within_Thumb_finger
                and not Controller.little_finger_within_Thumb_finger):
            pyautogui.doubleClick()
            print("Double Clicking")

    @staticmethod
    def detect_dragging():
        press = Controller._stable("drag_press", Controller.all_fingers_down)
        if press and not Controller.dragging:
            pyautogui.mouseDown(button="left")
            Controller.dragging = True
            print("Dragging")
        elif Controller.dragging and not Controller.all_fingers_down:
            pyautogui.mouseUp(button="left")
            Controller.dragging = False
            print("Drag released")

    # ------------------------------------------------------------------
    # Stuck-state cleanup
    # ------------------------------------------------------------------
    @staticmethod
    def hand_lost():
        """Call every frame where no hand was detected. After a short grace
        period, releases anything a disappearing hand left stuck."""
        now = time.time()
        if Controller._hand_absent_since is None:
            Controller._hand_absent_since = now
        if (not Controller._lost_release_done
                and Controller._hand_seen_at is not None
                and now - Controller._hand_seen_at > Controller.HAND_LOST_RELEASE):
            Controller.release_all()

    @staticmethod
    def _reset_transient_state():
        """Clear per-gesture memory that could be stale after the hand was
        away: freeze partial gesture counts and click latches so a returning
        hand can't instantly fire a click/drag from leftover state."""
        Controller._stable_counts.clear()
        for st in Controller._click_state.values():
            st["latched"] = False
            st["false_frames"] = 0

    @staticmethod
    def release_all():
        """Force-release anything an error or a lost hand could leave stuck."""
        if Controller.dragging:
            try:
                pyautogui.mouseUp(button="left")
            except Exception:
                pass
            Controller.dragging = False
            print("Drag released (cleanup)")
        if Controller._ctrl_down:
            try:
                pyautogui.keyUp("ctrl")
            except Exception:
                pass
            Controller._ctrl_down = False
        Controller._lost_release_done = True
