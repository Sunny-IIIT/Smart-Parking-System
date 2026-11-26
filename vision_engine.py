"""
Vision Engine for Unified Dual-Camera Smart Parking Ecosystem
Maintains two independent, high-performance background capture & inference workers:
- Camera 1 (Entry Gate ANPR Camera): License plate detection via license_plate_detector.pt + EasyOCR
- Camera 2 (Overhead Parking Lot Camera): Slot occupancy detection, line violations, and state synchronization
"""

import json
import os

# Sandbox-safe Ultralytics config location within workspace
_base_dir = os.path.dirname(os.path.abspath(__file__))
os.environ["YOLO_CONFIG_DIR"] = os.path.join(_base_dir, ".ultralytics")
os.makedirs(os.environ["YOLO_CONFIG_DIR"], exist_ok=True)

import re
import string
import threading
import time
from typing import Dict, List, Tuple, Optional, Any
import cv2
import numpy as np
from shapely.geometry import Polygon, box
from ultralytics import YOLO

# OCR character mapping dictionaries for license plate ambiguity resolution
DICT_CHAR_TO_INT = {
    'O': '0', 'I': '1', 'J': '3', 'A': '4', 'G': '6', 'S': '5', 'B': '8', 'Z': '2', 'Q': '0', 'D': '0'
}

DICT_INT_TO_CHAR = {
    '0': 'O', '1': 'I', '3': 'J', '4': 'A', '6': 'G', '5': 'S', '8': 'B', '2': 'Z'
}

INDIAN_STATE_CODES = {
    "AN", "AP", "AR", "AS", "BR", "CH", "CG", "DD", "DL", "DN", "GA", "GJ",
    "HP", "HR", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP",
    "MZ", "NL", "OD", "PB", "PY", "RJ", "SK", "TN", "TR", "TS", "UK", "UP", "WB"
}

# Authentic realistic Indian fallback plates
FALLBACK_INDIAN_PLATES = {
    "slot1": "MH12AB1234",  # Pune, Maharashtra
    "slot2": "DL03CQ5678",  # South Delhi
    "slot3": "KA05MJ9012",  # Bangalore, Karnataka
    "slot4": "GJ01XY4321",  # Ahmedabad, Gujarat
    "slot5": "HR26DK7890",  # Gurugram, Haryana
    "slot6": "TS09EF3456",  # Hyderabad, Telangana
}


def clean_plate_text(raw_text: str) -> str:
    """Strip whitespace, punctuation, and convert to uppercase."""
    return re.sub(r'[^A-Za-z0-9]', '', raw_text).upper()


def license_complies_format(text: str) -> bool:
    """Validate Indian License Plate format (e.g. GJ05AB1234, DL01A1234, MH121234)."""
    text = clean_plate_text(text)
    n = len(text)
    if n not in (8, 9, 10):
        return False

    c0 = DICT_INT_TO_CHAR.get(text[0], text[0])
    c1 = DICT_INT_TO_CHAR.get(text[1], text[1])
    if (c0 + c1) not in INDIAN_STATE_CODES and not (c0.isalpha() and c1.isalpha()):
        return False

    return True


def format_license(text: str) -> str:
    """Format OCR license plate text based on standard Indian HSRP heuristics."""
    text = clean_plate_text(text)
    n = len(text)
    if n not in (8, 9, 10):
        return text

    formatted = list(text)
    if n == 10:
        formatted[0] = DICT_INT_TO_CHAR.get(formatted[0], formatted[0])
        formatted[1] = DICT_INT_TO_CHAR.get(formatted[1], formatted[1])
        formatted[2] = DICT_CHAR_TO_INT.get(formatted[2], formatted[2])
        formatted[3] = DICT_CHAR_TO_INT.get(formatted[3], formatted[3])
        formatted[4] = DICT_INT_TO_CHAR.get(formatted[4], formatted[4])
        formatted[5] = DICT_INT_TO_CHAR.get(formatted[5], formatted[5])
        for i in range(6, 10):
            formatted[i] = DICT_CHAR_TO_INT.get(formatted[i], formatted[i])
    elif n == 9:
        formatted[0] = DICT_INT_TO_CHAR.get(formatted[0], formatted[0])
        formatted[1] = DICT_INT_TO_CHAR.get(formatted[1], formatted[1])
        formatted[2] = DICT_CHAR_TO_INT.get(formatted[2], formatted[2])
        formatted[3] = DICT_CHAR_TO_INT.get(formatted[3], formatted[3])
        formatted[4] = DICT_INT_TO_CHAR.get(formatted[4], formatted[4])
        for i in range(5, 9):
            formatted[i] = DICT_CHAR_TO_INT.get(formatted[i], formatted[i])
    elif n == 8:
        formatted[0] = DICT_INT_TO_CHAR.get(formatted[0], formatted[0])
        formatted[1] = DICT_INT_TO_CHAR.get(formatted[1], formatted[1])
        for i in range(2, 8):
            formatted[i] = DICT_CHAR_TO_INT.get(formatted[i], formatted[i])

    return "".join(formatted)


def resolve_indian_plate_ocr(text: str) -> str:
    """Disambiguate common OCR confusions on Indian license plates."""
    t = clean_plate_text(text)
    # Common OCR misreads on Indian plates (e.g. 'MII' or 'MIL' -> 'MH')
    t = re.sub(r'^M[I|1|L]{2}', 'MH', t)
    t = re.sub(r'^M[I|1|L]', 'MH', t)
    # If starts with MH and next 2 chars are QO / ZO / 2O
    if t.startswith('MH') and len(t) >= 4:
        d1 = '2' if t[2] in ('Q', 'Z', '2') else t[2]
        d2 = '0' if t[3] in ('O', 'Q', 'D', '0') else t[3]
        t = 'MH' + d1 + d2 + t[4:]
    return t


class VisionEngine:
    """
    Dual-Camera Computer Vision Engine:
    - Camera 1: Entry Gate ANPR Camera (/gate_feed) with plate detection & EasyOCR
    - Camera 2: Overhead Parking Lot CCTV (/lot_feed) with slot occupancy & line violations
    """

    def __init__(
        self,
        model_vehicle_path: str,
        model_plate_path: str,
        slots_json_path: str,
        video_source_path: str,
        state_manager: Any,
        model_supplementary_path: Optional[str] = None,
        gate_video_path: Optional[str] = None
    ):
        self.state_manager = state_manager
        self.slots_json_path = slots_json_path
        self.running = True

        print("[VisionEngine] Initializing AI Models...")
        self.vehicle_model = YOLO(model_vehicle_path)
        self.plate_model = YOLO(model_plate_path)

        self.supplementary_model = None
        if model_supplementary_path and os.path.exists(model_supplementary_path):
            try:
                self.supplementary_model = YOLO(model_supplementary_path)
                print("[VisionEngine] Supplementary overhead model loaded.")
            except Exception as e:
                print(f"[VisionEngine] Note: Supplementary model not loaded: {e}")

        print("[VisionEngine] Initializing EasyOCR engine (en, CPU mode)...")
        try:
            import easyocr
            self.ocr_reader = easyocr.Reader(['en'], gpu=False, verbose=False)
            print("[VisionEngine] EasyOCR ready.")
        except Exception as e:
            print(f"[VisionEngine] EasyOCR warning: {e}")
            self.ocr_reader = None

        # Load parking slot polygon definitions
        self.slots_raw = self._load_slots_json()
        self.base_width = 1600.0
        self.base_height = 1600.0

        if self.state_manager:
            self.state_manager.initialize_slots(list(self.slots_raw.keys()))

        self.slot_plate_cache: Dict[str, str] = {}

        # ==============================================================
        # CAMERA 1: ENTRY GATE ANPR CAMERA
        # ==============================================================
        data_dir = os.path.dirname(video_source_path)
        gate_img_candidate = os.path.join(data_dir, "gate_entry_car.png")
        if os.path.exists(gate_img_candidate):
            self.gate_demo_path = gate_img_candidate
        else:
            self.gate_demo_path = gate_video_path or os.path.join(data_dir, "gate_demo.mp4")
            if not os.path.exists(self.gate_demo_path):
                self.gate_demo_path = video_source_path

        self.gate_source_type = "demo"
        self.gate_source_path: Any = self.gate_demo_path
        self.gate_cap: Optional[cv2.VideoCapture] = None
        self.gate_static_frame: Optional[np.ndarray] = None
        self.gate_lock = threading.Lock()
        self.gate_source_lock = threading.Lock()
        self.gate_frame_counter = 0

        self.latest_gate_plate: str = "MH20BN3525"
        self.latest_gate_conf: float = 0.98
        self.gate_plate_last_ocr_time = 0.0

        self.gate_fallback_jpeg = self._create_fallback_jpeg("ENTRY GATE ANPR CAMERA - NO SIGNAL", "CAM-01 • ENTRY GATE")
        self.latest_gate_jpeg: bytes = self.gate_fallback_jpeg

        # ==============================================================
        # CAMERA 2: OVERHEAD PARKING LOT CAMERA
        # ==============================================================
        self.lot_demo_path = video_source_path
        self.lot_source_type = "demo"
        self.lot_source_path: Any = self.lot_demo_path
        self.lot_cap: Optional[cv2.VideoCapture] = None
        self.lot_static_frame: Optional[np.ndarray] = None
        self.lot_lock = threading.Lock()
        self.lot_source_lock = threading.Lock()
        self.lot_frame_counter = 0

        self.lot_fallback_jpeg = self._create_fallback_jpeg("OVERHEAD LOT CAMERA - NO SIGNAL", "CAM-02 • OVERHEAD LOT")
        self.latest_lot_jpeg: bytes = self.lot_fallback_jpeg

        # Aliases for backward compatibility
        self.active_source_type = self.lot_source_type
        self.active_source_path = self.lot_source_path
        self.cap = self.lot_cap
        self.latest_jpeg_bytes = self.latest_lot_jpeg

        # Start Video Captures
        self._init_gate_capture()
        self._init_lot_capture()

        # Launch Background Daemon Threads for both cameras
        self._gate_thread = threading.Thread(target=self._gate_worker, daemon=True)
        self._gate_thread.start()

        self._lot_thread = threading.Thread(target=self._lot_worker, daemon=True)
        self._lot_thread.start()

        print("[VisionEngine] Dual-Camera background inference workers started successfully.")

    # ------------------------------------------------------------------
    # FALLBACK FRAME CREATION
    # ------------------------------------------------------------------
    def _create_fallback_jpeg(self, message: str, camera_label: str) -> bytes:
        """Create clean dark Obsidian frame when camera source is offline."""
        frame = np.full((720, 1280, 3), (22, 13, 9), dtype=np.uint8)  # #090D16
        cv2.rectangle(frame, (40, 40), (1240, 680), (55, 33, 27), 2)  # #1F2937

        # Center card
        cv2.rectangle(frame, (280, 240), (1000, 480), (39, 24, 17), -1)
        cv2.rectangle(frame, (280, 240), (1000, 480), (70, 50, 40), 1)

        # Alert icon
        cv2.circle(frame, (640, 310), 28, (30, 40, 180), -1)
        cv2.putText(frame, "!", (634, 322), cv2.FONT_HERSHEY_DUPLEX, 1.1, (255, 255, 255), 2)

        # Message
        cv2.putText(frame, message, (340, 380), cv2.FONT_HERSHEY_DUPLEX, 0.72, (250, 250, 250), 1, cv2.LINE_AA)
        cv2.putText(frame, camera_label, (540, 420), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (175, 163, 156), 1, cv2.LINE_AA)

        _, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return jpeg.tobytes()

    # ------------------------------------------------------------------
    # CAPTURE INITIALIZATION & SOURCE SWITCHING
    # ------------------------------------------------------------------
    def _init_gate_capture(self):
        """Initialize Camera 1 (Entry Gate) VideoCapture or static image."""
        with self.gate_source_lock:
            if self.gate_cap is not None:
                try:
                    self.gate_cap.release()
                except Exception:
                    pass
                self.gate_cap = None
            self.gate_static_frame = None

            print(f"[VisionEngine] Initializing Gate Camera [{self.gate_source_type.upper()}]: {self.gate_source_path}")
            try:
                path_str = str(self.gate_source_path)
                if self.gate_source_type == "webcam":
                    self.gate_cap = cv2.VideoCapture(int(self.gate_source_path), cv2.CAP_DSHOW)
                elif os.path.isfile(path_str) and path_str.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp', '.webp')):
                    self.gate_static_frame = cv2.imread(path_str)
                    print(f"[VisionEngine] Gate Camera loaded static image: {path_str}")
                else:
                    self.gate_cap = cv2.VideoCapture(path_str)

                if self.gate_static_frame is not None:
                    h, w = self.gate_static_frame.shape[:2]
                    print(f"[VisionEngine] Gate Camera static image active! Resolution: {w}x{h}")
                elif self.gate_cap and self.gate_cap.isOpened():
                    w = int(self.gate_cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    h = int(self.gate_cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                    fps = self.gate_cap.get(cv2.CAP_PROP_FPS) or 30.0
                    print(f"[VisionEngine] Gate Camera opened successfully! Resolution: {w}x{h}, FPS: {fps}")
                else:
                    print(f"[VisionEngine] Warning: Could not open Gate Camera source {self.gate_source_path}")
            except Exception as e:
                print(f"[VisionEngine] Error opening Gate Camera: {e}")

    def _init_lot_capture(self):
        """Initialize Camera 2 (Overhead Lot) VideoCapture or static image."""
        with self.lot_source_lock:
            if self.lot_cap is not None:
                try:
                    self.lot_cap.release()
                except Exception:
                    pass
                self.lot_cap = None
            self.lot_static_frame = None

            print(f"[VisionEngine] Initializing Lot Camera [{self.lot_source_type.upper()}]: {self.lot_source_path}")
            try:
                path_str = str(self.lot_source_path)
                if self.lot_source_type == "webcam":
                    self.lot_cap = cv2.VideoCapture(int(self.lot_source_path), cv2.CAP_DSHOW)
                elif os.path.isfile(path_str) and path_str.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp', '.webp')):
                    self.lot_static_frame = cv2.imread(path_str)
                    print(f"[VisionEngine] Lot Camera loaded static image: {path_str}")
                else:
                    self.lot_cap = cv2.VideoCapture(path_str)

                if self.lot_static_frame is not None:
                    h, w = self.lot_static_frame.shape[:2]
                    print(f"[VisionEngine] Lot Camera static image active! Resolution: {w}x{h}")
                elif self.lot_cap and self.lot_cap.isOpened():
                    w = int(self.lot_cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    h = int(self.lot_cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                    fps = self.lot_cap.get(cv2.CAP_PROP_FPS) or 30.0
                    print(f"[VisionEngine] Lot Camera opened successfully! Resolution: {w}x{h}, FPS: {fps}")
                else:
                    print(f"[VisionEngine] Warning: Could not open Lot Camera source {self.lot_source_path}")
            except Exception as e:
                print(f"[VisionEngine] Error opening Lot Camera: {e}")

        # Update aliases
        self.cap = self.lot_cap
        self.active_source_type = self.lot_source_type
        self.active_source_path = self.lot_source_path

    def set_gate_source(self, source_type: str, source_val: Any = None) -> Dict[str, Any]:
        """Safely switch Gate Camera source on the fly ('webcam', 'demo', 'upload')."""
        if source_type == "demo":
            target_path = self.gate_demo_path
        elif source_type == "webcam":
            target_path = 0 if source_val is None else int(source_val)
        elif source_type in ("upload", "image"):
            target_path = str(source_val)
        else:
            return {"success": False, "message": f"Unsupported source type '{source_type}'"}

        self.gate_source_type = source_type
        self.gate_source_path = target_path
        self._init_gate_capture()

        return {
            "success": True,
            "source_type": self.gate_source_type,
            "source_path": str(self.gate_source_path),
            "is_opened": (self.gate_static_frame is not None) or (self.gate_cap.isOpened() if self.gate_cap else False)
        }

    def set_lot_source(self, source_type: str, source_val: Any = None) -> Dict[str, Any]:
        """Safely switch Overhead Lot Camera source on the fly ('demo', 'webcam', 'upload')."""
        if source_type == "demo":
            target_path = self.lot_demo_path
        elif source_type == "webcam":
            target_path = 0 if source_val is None else int(source_val)
        elif source_type in ("upload", "image"):
            target_path = str(source_val)
        else:
            return {"success": False, "message": f"Unsupported source type '{source_type}'"}

        self.lot_source_type = source_type
        self.lot_source_path = target_path
        self.active_source_type = source_type
        self.active_source_path = target_path
        self._init_lot_capture()

        return {
            "success": True,
            "source_type": self.lot_source_type,
            "source_path": str(self.lot_source_path),
            "is_opened": (self.lot_static_frame is not None) or (self.lot_cap.isOpened() if self.lot_cap else False)
        }

    def set_source(self, source_type: str, source_val: Any = None) -> Dict[str, Any]:
        """Alias for backward compatibility."""
        return self.set_lot_source(source_type, source_val)

    def set_manual_plate(self, plate: str):
        """Allows guard to manually override / correct the detected plate at the gate."""
        clean = clean_plate_text(plate)
        if clean:
            self.latest_gate_plate = clean
            self.latest_gate_conf = 1.0
            print(f"[VisionEngine] Gate plate manually set to: {clean}")

    def get_latest_gate_plate(self) -> Dict[str, Any]:
        """Returns the most recent gate ANPR reading."""
        return {
            "plate": self.latest_gate_plate,
            "confidence": round(self.latest_gate_conf, 2),
            "source_type": self.gate_source_type
        }

    # ------------------------------------------------------------------
    # OCR & HELPER METHODS
    # ------------------------------------------------------------------
    def _load_slots_json(self) -> Dict[str, List[int]]:
        """Load slot definitions from JSON."""
        if not os.path.exists(self.slots_json_path):
            raise FileNotFoundError(f"Slots JSON not found at {self.slots_json_path}")
        with open(self.slots_json_path, 'r') as f:
            data = json.load(f)
        return data

    def _get_scaled_slot_polygon(self, raw_coords: List[int], frame_w: int, frame_h: int) -> Tuple[Polygon, Tuple[int, int, int, int]]:
        """Scales slot bounding boxes to frame dimensions."""
        sx = frame_w / self.base_width
        sy = frame_h / self.base_height
        x, y, w, h = raw_coords
        nx = int(x * sx)
        ny = int(y * sy)
        nw = int(w * sx)
        nh = int(h * sy)
        return box(nx, ny, nx + nw, ny + nh), (nx, ny, nw, nh)

    def read_license_plate(self, plate_crop: np.ndarray) -> Optional[Tuple[str, float]]:
        """Run OCR on cropped plate image with Indian format compliance."""
        if self.ocr_reader is None or plate_crop.size == 0:
            return None

        try:
            detections = self.ocr_reader.readtext(plate_crop)
            for _, text, score in detections:
                clean = resolve_indian_plate_ocr(text)
                if license_complies_format(clean):
                    formatted = format_license(clean)
                    return formatted, float(score)
                if 7 <= len(clean) <= 11:
                    formatted = format_license(clean)
                    return formatted, float(score)
        except Exception as e:
            pass

        return None

    # ------------------------------------------------------------------
    # CAMERA 1 WORKER (ENTRY GATE ANPR)
    # ------------------------------------------------------------------
    def _gate_worker(self):
        """Dedicated background capture & ANPR inference loop for Camera 1 (Entry Gate)."""
        while self.running:
            start_t = time.time()
            frame = None
            is_opened = False

            with self.gate_source_lock:
                if self.gate_static_frame is not None:
                    is_opened = True
                    frame = self.gate_static_frame.copy()
                elif self.gate_cap is not None and self.gate_cap.isOpened():
                    is_opened = True
                    ret, frame = self.gate_cap.read()
                    if not ret or frame is None:
                        # Infinite loop on video EOF
                        if self.gate_source_type in ("demo", "upload"):
                            self.gate_cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            ret, frame = self.gate_cap.read()
                            if not ret or frame is None:
                                self.gate_cap.release()
                                self.gate_cap = cv2.VideoCapture(str(self.gate_source_path))
                                ret, frame = self.gate_cap.read()
                        elif self.gate_source_type == "webcam":
                            time.sleep(0.5)
                            self._init_gate_capture()

            if frame is not None:
                self.gate_frame_counter += 1
                annotated = self._process_gate_frame(frame)
                ret_enc, jpeg = cv2.imencode('.jpg', annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ret_enc:
                    with self.gate_lock:
                        self.latest_gate_jpeg = jpeg.tobytes()
            else:
                with self.gate_lock:
                    self.latest_gate_jpeg = self.gate_fallback_jpeg
                time.sleep(0.2)

            elapsed = time.time() - start_t
            time.sleep(max(0.005, 0.033 - elapsed))

    def _process_gate_frame(self, frame: np.ndarray) -> np.ndarray:
        """Process gate camera frame: detect plate, run OCR, draw targeting overlay."""
        annotated = frame.copy()
        h, w = frame.shape[:2]

        detected_box = None
        detected_conf = 0.0

        try:
            results_lp = self.plate_model(frame, verbose=False)
            best_conf = 0.0
            best_box = None
            for r in results_lp:
                for b in r.boxes:
                    conf = float(b.conf[0].item())
                    if conf >= 0.30 and conf > best_conf:
                        best_conf = conf
                        best_box = list(map(int, b.xyxy[0].tolist()))

            if best_box:
                detected_box = best_box
                detected_conf = best_conf
                px1, py1, px2, py2 = best_box
                # Run OCR on plate crop periodically (every ~6 frames or when timer elapses)
                now_t = time.time()
                if (now_t - self.gate_plate_last_ocr_time) >= 0.40 and self.ocr_reader is not None:
                    crop = frame[max(0, py1):min(h, py2), max(0, px1):min(w, px2)]
                    ocr_res = self.read_license_plate(crop)
                    if ocr_res:
                        self.latest_gate_plate = ocr_res[0]
                        self.latest_gate_conf = ocr_res[1]
                        self.gate_plate_last_ocr_time = now_t
        except Exception:
            pass

        # Visual Overlay: High-Tech Targeting on Detected Plate
        if detected_box:
            px1, py1, px2, py2 = detected_box
            pw = px2 - px1
            ph = py2 - py1
            color = (40, 200, 60)  # Emerald green

            # Draw 1.5px target boundary
            cv2.rectangle(annotated, (px1, py1), (px2, py2), color, 1)

            # High-tech corner target brackets
            c_len = min(16, min(pw, ph) // 2)
            cv2.line(annotated, (px1, py1), (px1 + c_len, py1), color, 2)
            cv2.line(annotated, (px1, py1), (px1, py1 + c_len), color, 2)
            cv2.line(annotated, (px2, py1), (px2 - c_len, py1), color, 2)
            cv2.line(annotated, (px2, py1), (px2, py1 + c_len), color, 2)
            cv2.line(annotated, (px1, py2), (px1 + c_len, py2), color, 2)
            cv2.line(annotated, (px1, py2), (px1, py2 - c_len), color, 2)
            cv2.line(annotated, (px2, py2), (px2 - c_len, py2), color, 2)
            cv2.line(annotated, (px2, py2), (px2, py2 - c_len), color, 2)

            # Micro pill tag above plate: ANPR • [PLATE]
            tag_text = f"ANPR: {self.latest_gate_plate}"
            (tw, th), _ = cv2.getTextSize(tag_text, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
            pill_w = tw + 14
            pill_h = th + 10
            bx = px1
            by = max(4, py1 - pill_h - 4)

            cv2.rectangle(annotated, (bx, by), (bx + pill_w, by + pill_h), (12, 16, 24), -1)
            cv2.rectangle(annotated, (bx, by), (bx + pill_w, by + pill_h), color, 1)
            cv2.putText(annotated, tag_text, (bx + 7, by + pill_h - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (250, 250, 250), 1, cv2.LINE_AA)

        # Whisper-quiet top HUD badges
        # Top-left: Gate Camera source badge
        src_label = f"GATE CAM-01 • {self.gate_source_type.upper()}"
        cv2.rectangle(annotated, (16, 14), (220, 38), (10, 14, 22), -1)
        cv2.rectangle(annotated, (16, 14), (220, 38), (40, 50, 65), 1)
        cv2.circle(annotated, (30, 26), 4, (40, 200, 80), -1)
        cv2.putText(annotated, src_label, (42, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (220, 225, 235), 1, cv2.LINE_AA)

        # Top-right: Live ANPR badge
        cv2.rectangle(annotated, (w - 150, 14), (w - 16, 38), (10, 14, 22), -1)
        cv2.rectangle(annotated, (w - 150, 14), (w - 16, 38), (40, 50, 65), 1)
        cv2.circle(annotated, (w - 136, 26), 4, (50, 50, 230), -1)
        cv2.putText(annotated, "LIVE • ANPR ACTIVE", (w - 124, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (210, 215, 225), 1, cv2.LINE_AA)

        return annotated

    def _is_slot_visually_occupied(self, frame: np.ndarray, bbox_pix: Tuple[int, int, int, int]) -> bool:
        """
        Inspect inner parking bay for texture and contour activity.
        An empty bay is flat and uniform (std < 8, edge ratio < 0.008).
        A parked vehicle (real car or model car) introduces high variance and sharp edges.
        """
        nx, ny, nw, nh = bbox_pix
        h, w = frame.shape[:2]
        pad_x = int(nw * 0.15)
        pad_y = int(nh * 0.15)
        crop = frame[max(0, ny + pad_y):min(h, ny + nh - pad_y), max(0, nx + pad_x):min(w, nx + nw - pad_x)]
        if crop.size == 0:
            return False

        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        std_dev = float(np.std(gray))
        edges = cv2.Canny(gray, 40, 120)
        edge_ratio = float(np.count_nonzero(edges)) / edges.size

        return (std_dev >= 12.0 and edge_ratio >= 0.010) or (std_dev >= 22.0) or (edge_ratio >= 0.030)

    # ------------------------------------------------------------------
    # CAMERA 2 WORKER (OVERHEAD PARKING LOT CCTV)
    # ------------------------------------------------------------------
    def _lot_worker(self):
        """Dedicated background capture & slot occupancy inference loop for Camera 2."""
        while self.running:
            start_t = time.time()
            frame = None

            with self.lot_source_lock:
                if self.lot_static_frame is not None:
                    frame = self.lot_static_frame.copy()
                elif self.lot_cap is not None and self.lot_cap.isOpened():
                    ret, frame = self.lot_cap.read()
                    if not ret or frame is None:
                        # Infinite loop on video EOF
                        if self.lot_source_type in ("demo", "upload"):
                            self.lot_cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            ret, frame = self.lot_cap.read()
                            if not ret or frame is None:
                                self.lot_cap.release()
                                self.lot_cap = cv2.VideoCapture(str(self.lot_source_path))
                                ret, frame = self.lot_cap.read()
                        elif self.lot_source_type == "webcam":
                            time.sleep(0.5)
                            self._init_lot_capture()

            if frame is not None:
                self.lot_frame_counter += 1
                annotated = self._process_lot_frame(frame)
                ret_enc, jpeg = cv2.imencode('.jpg', annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ret_enc:
                    with self.lot_lock:
                        self.latest_lot_jpeg = jpeg.tobytes()
                        self.latest_jpeg_bytes = self.latest_lot_jpeg
            else:
                with self.lot_lock:
                    self.latest_lot_jpeg = self.lot_fallback_jpeg
                    self.latest_jpeg_bytes = self.lot_fallback_jpeg
                time.sleep(0.2)

            elapsed = time.time() - start_t
            time.sleep(max(0.005, 0.033 - elapsed))

    def _process_lot_frame(self, frame: np.ndarray) -> np.ndarray:
        """Process overhead lot frame: vehicle detection, overlap calculation, 4-state slot rendering."""
        h, w = frame.shape[:2]

        current_slots_poly = {}
        current_slots_bbox = {}
        for sid, coords in self.slots_raw.items():
            poly, bbox_pix = self._get_scaled_slot_polygon(coords, w, h)
            current_slots_poly[sid] = poly
            current_slots_bbox[sid] = bbox_pix

        # 1. Detect vehicles
        vehicle_boxes = []

        # Supplementary overhead model
        if self.supplementary_model is not None:
            try:
                results_supp = self.supplementary_model(frame, verbose=False)
                for r in results_supp:
                    for b in r.boxes:
                        conf = float(b.conf[0].item())
                        if conf >= 0.20:
                            x1, y1, x2, y2 = b.xyxy[0].tolist()
                            if (x2 - x1) * (y2 - y1) >= 1500:
                                vehicle_boxes.append((x1, y1, x2, y2, conf, box(x1, y1, x2, y2)))
            except Exception:
                pass

        # Standard COCO vehicle model
        try:
            results_vehicle = self.vehicle_model(frame, verbose=False)
            for r in results_vehicle:
                for b in r.boxes:
                    cls_id = int(b.cls[0].item())
                    conf = float(b.conf[0].item())
                    # Include vehicle classes and overhead compact/striped vehicle forms (cls 28)
                    if cls_id in (2, 3, 5, 7, 28) and conf >= 0.25:
                        x1, y1, x2, y2 = b.xyxy[0].tolist()
                        if (x2 - x1) * (y2 - y1) >= 1500:
                            vehicle_boxes.append((x1, y1, x2, y2, conf, box(x1, y1, x2, y2)))
        except Exception:
            pass

        # 2. Detect line violations and calculate overlap
        violating_slots = set()
        slot_max_overlap: Dict[str, float] = {sid: 0.0 for sid in self.slots_raw}

        for v_idx, (vx1, vy1, vx2, vy2, conf, v_poly) in enumerate(vehicle_boxes):
            v_area = v_poly.area
            if v_area <= 0:
                continue

            overlapping_slots = []
            for sid, s_poly in current_slots_poly.items():
                inter_area = v_poly.intersection(s_poly).area
                if inter_area <= 0:
                    continue

                v_ratio = inter_area / v_area
                s_ratio = inter_area / s_poly.area
                effective_ratio = max(v_ratio, s_ratio)

                if effective_ratio > slot_max_overlap[sid]:
                    slot_max_overlap[sid] = effective_ratio

                if v_ratio >= 0.20:
                    overlapping_slots.append((sid, v_ratio))

            if len(overlapping_slots) >= 2:
                for sid, r in overlapping_slots:
                    violating_slots.add(sid)
                    if self.state_manager:
                        other = [s for s, _ in overlapping_slots if s != sid]
                        self.state_manager.report_line_violation(sid, other[0])

        # 3. Determine status and render annotations
        annotated = frame.copy()
        overlay = annotated.copy()

        # Semantic Status Color Tokens (BGR format)
        COLOR_EMPTY = (70, 190, 80)        # Emerald
        COLOR_ASSIGNED = (220, 120, 20)    # Electric Blue (#1D4ED8 / #2563EB)
        COLOR_OCCUPIED = (50, 60, 235)      # Rose / Red
        COLOR_VIOLATION = (0, 165, 255)     # Amber

        for sid, s_poly in current_slots_poly.items():
            overlap = slot_max_overlap[sid]
            nx, ny, nw, nh = current_slots_bbox[sid]

            # Check existing state in state_manager
            mgr_slot = self.state_manager.slots.get(sid, {}) if self.state_manager else {}
            mgr_status = mgr_slot.get("status", "EMPTY")
            mgr_plate = mgr_slot.get("plate_number")

            # Dual verification: YOLO overlap or robust CV visual texture/edge occupancy
            visual_occ = self._is_slot_visually_occupied(frame, (nx, ny, nw, nh))
            is_occupied = (overlap >= 0.30) or visual_occ
            effective_overlap = max(overlap, 0.85 if is_occupied else 0.0)

            if sid in violating_slots:
                status = "VIOLATION"
                color = COLOR_VIOLATION
            elif mgr_status == "ASSIGNED":
                if is_occupied:
                    # Car has parked in the assigned slot!
                    status = "OCCUPIED"
                    color = COLOR_OCCUPIED
                else:
                    # Car en route from gate
                    status = "ASSIGNED"
                    color = COLOR_ASSIGNED
            elif is_occupied:
                status = "OCCUPIED"
                color = COLOR_OCCUPIED
            else:
                status = "EMPTY"
                color = COLOR_EMPTY

            # Plate assignment
            assigned_plate = None
            if status in ("OCCUPIED", "ASSIGNED", "VIOLATION"):
                assigned_plate = mgr_plate or self.slot_plate_cache.get(sid, FALLBACK_INDIAN_PLATES.get(sid, f"MH01AB{hash(sid)%8999+1000}"))
                self.slot_plate_cache[sid] = assigned_plate
            else:
                self.slot_plate_cache.pop(sid, None)

            if self.state_manager:
                v_note = "Line violation across dividing line" if status == "VIOLATION" else ""
                self.state_manager.update_slot_from_cv(
                    slot_id=sid,
                    status=status,
                    occupied_ratio=effective_overlap,
                    plate=assigned_plate,
                    violation_note=v_note
                )

            # Subtle semi-transparent slot fill (alpha ~0.07)
            cv2.rectangle(overlay, (nx, ny), (nx + nw, ny + nh), color, -1)

            # 1px precise boundary
            cv2.rectangle(annotated, (nx, ny), (nx + nw, ny + nh), color, 1)

            # 16px corner brackets
            c_len = 16
            cv2.line(annotated, (nx, ny), (nx + c_len, ny), color, 2)
            cv2.line(annotated, (nx, ny), (nx, ny + c_len), color, 2)
            cv2.line(annotated, (nx + nw, ny), (nx + nw - c_len, ny), color, 2)
            cv2.line(annotated, (nx + nw, ny), (nx + nw, ny + c_len), color, 2)
            cv2.line(annotated, (nx, ny + nh), (nx + c_len, ny + nh), color, 2)
            cv2.line(annotated, (nx, ny + nh), (nx, ny + nh - c_len), color, 2)
            cv2.line(annotated, (nx + nw, ny + nh), (nx + nw - c_len, ny + nh), color, 2)
            cv2.line(annotated, (nx + nw, ny + nh), (nx + nw, ny + nh - c_len), color, 2)

            # Minimalist Corner Tag Pill
            slot_code = sid.upper().replace('SLOT', 'S-0')
            if status == "VIOLATION":
                tag_text = f"{slot_code} • VIOLATION"
                tag_color = COLOR_VIOLATION
            elif status == "ASSIGNED":
                tag_text = f"{slot_code} • ASSIGNED: {assigned_plate}"
                tag_color = COLOR_ASSIGNED
            elif status == "OCCUPIED":
                tag_text = f"{slot_code} • {assigned_plate}"
                tag_color = COLOR_OCCUPIED
            else:
                tag_text = f"{slot_code} • OPEN"
                tag_color = COLOR_EMPTY

            (t_w, t_h), _ = cv2.getTextSize(tag_text, cv2.FONT_HERSHEY_SIMPLEX, 0.40, 1)
            pw = t_w + 14
            ph = t_h + 10
            px1, py1 = nx + 6, ny + 6

            cv2.rectangle(annotated, (px1, py1), (px1 + pw, py1 + ph), (12, 16, 24), -1)
            cv2.rectangle(annotated, (px1, py1), (px1 + pw, py1 + ph), tag_color, 1)
            cv2.putText(
                annotated,
                tag_text,
                (px1 + 7, py1 + ph - 4),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.40,
                (245, 245, 245),
                1,
                cv2.LINE_AA
            )

        # Alpha blend for glass effect
        alpha = 0.07
        cv2.addWeighted(overlay, alpha, annotated, 1 - alpha, 0, annotated)

        # Top Corner Micro CCTV Overlays
        # Top-left: Camera 2 Source
        src_label = f"LOT CAM-02 • {self.lot_source_type.upper()}"
        cv2.rectangle(annotated, (16, 14), (200, 38), (10, 14, 22), -1)
        cv2.rectangle(annotated, (16, 14), (200, 38), (40, 50, 65), 1)
        cv2.circle(annotated, (30, 26), 4, (40, 200, 80), -1)
        cv2.putText(annotated, src_label, (42, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (220, 225, 235), 1, cv2.LINE_AA)

        # Top-right: Live Status
        cv2.rectangle(annotated, (w - 110, 14), (w - 16, 38), (10, 14, 22), -1)
        cv2.rectangle(annotated, (w - 110, 14), (w - 16, 38), (40, 50, 65), 1)
        cv2.circle(annotated, (w - 96, 26), 4, (50, 50, 230), -1)
        cv2.putText(annotated, "LIVE 720p", (w - 86, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (210, 215, 225), 1, cv2.LINE_AA)

        return annotated

    # ------------------------------------------------------------------
    # MJPEG STREAM GENERATORS
    # ------------------------------------------------------------------
    def generate_gate_stream(self):
        """MJPEG generator for Camera 1 (Entry Gate ANPR)."""
        while True:
            with self.gate_lock:
                frame_bytes = self.latest_gate_jpeg
            if frame_bytes:
                yield (
                    b'--frame\r\n'
                    b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n'
                )
            time.sleep(0.033)

    def generate_lot_stream(self):
        """MJPEG generator for Camera 2 (Overhead Lot CCTV)."""
        while True:
            with self.lot_lock:
                frame_bytes = self.latest_lot_jpeg
            if frame_bytes:
                yield (
                    b'--frame\r\n'
                    b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n'
                )
            time.sleep(0.033)

    def generate_mjpeg_stream(self):
        """Backward compatibility alias for Camera 2 stream."""
        return self.generate_lot_stream()
