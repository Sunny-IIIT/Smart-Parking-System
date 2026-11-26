"""
Unified Smart Parking Ecosystem - Flask Server
Dual-Camera Architecture:
- Camera 1 (/gate_feed): Entry Gate ANPR Camera with Indian License Plate Detection & EasyOCR
- Camera 2 (/lot_feed & /video_feed): Overhead Lot CCTV with Polygon Occupancy & Line Violation Detection
- Guard Console & Slot Allocation (POST /api/assign_slot)
- Synchronization with Gate LED Display (/led_display, /led) & Mobile User App (/mobile_user, /mobile)
"""

import io
import os

# Sandbox-safe Ultralytics config location within workspace
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.environ["YOLO_CONFIG_DIR"] = os.path.join(BASE_DIR, ".ultralytics")
os.makedirs(os.environ["YOLO_CONFIG_DIR"], exist_ok=True)

import threading
import time
from datetime import datetime
from flask import Flask, render_template, jsonify, request, Response, send_file
import qrcode

from state_manager import ParkingStateManager
from vision_engine import VisionEngine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static")
)

# Resolve paths
MODELS_DIR = os.path.join(BASE_DIR, "models")
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

YOLO_VEHICLE_PATH = os.path.join(MODELS_DIR, "yolov8n.pt")
YOLO_PARKING_PATH = os.path.join(MODELS_DIR, "yolov8n_parking.pt")
YOLO_PLATE_PATH = os.path.join(MODELS_DIR, "license_plate_detector.pt")
SLOTS_JSON_PATH = os.path.join(DATA_DIR, "parking_slots.json")
LOT_VIDEO_PATH = os.path.join(DATA_DIR, "sample_parking.mp4")
GATE_IMAGE_PATH = os.path.join(DATA_DIR, "gate_entry_car.png")
GATE_VIDEO_PATH = GATE_IMAGE_PATH if os.path.exists(GATE_IMAGE_PATH) else os.path.join(DATA_DIR, "gate_demo.mp4")

# Initialize State Manager
state_manager = ParkingStateManager()

# Initialize Dual-Camera Vision Engine
vision_engine = VisionEngine(
    model_vehicle_path=YOLO_VEHICLE_PATH,
    model_plate_path=YOLO_PLATE_PATH,
    slots_json_path=SLOTS_JSON_PATH,
    video_source_path=LOT_VIDEO_PATH,
    state_manager=state_manager,
    model_supplementary_path=YOLO_PARKING_PATH if os.path.exists(YOLO_PARKING_PATH) else None,
    gate_video_path=GATE_VIDEO_PATH if os.path.exists(GATE_VIDEO_PATH) else None
)


# ==========================================
# FRONTEND ROUTES
# ==========================================

@app.route("/")
def admin_dashboard():
    """Admin & Guard CCTV Command Center."""
    return render_template("admin.html")


@app.route("/led_display")
@app.route("/led")
def led_display():
    """Entry Gate Digital LED Information Display."""
    return render_template("led_display.html")


@app.route("/mobile_user")
@app.route("/user")
@app.route("/mobile")
def mobile_user():
    """User Mobile Web App (Live Map + Find My Car + UPI QR Pay)."""
    return render_template("mobile_user.html")


# ==========================================
# DUAL-CAMERA VIDEO STREAMING ROUTES
# ==========================================

@app.route("/gate_feed")
def gate_feed():
    """Camera 1: MJPEG Live Entry Gate ANPR Video Stream."""
    return Response(
        vision_engine.generate_gate_stream(),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )


@app.route("/lot_feed")
@app.route("/video_feed")
def lot_feed():
    """Camera 2: MJPEG Live Overhead Lot CCTV Stream."""
    return Response(
        vision_engine.generate_lot_stream(),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )


# ==========================================
# CAMERA SOURCE SWITCHING ENDPOINTS
# ==========================================

@app.route("/api/set_gate_source", methods=["POST"])
def api_set_gate_source():
    """
    Switch Camera 1 (Entry Gate) video source:
    - JSON: {"source_type": "webcam", "device_index": 0} or {"source_type": "demo"}
    - Multipart: 'gate_video_file'
    """
    if "gate_video_file" in request.files:
        f = request.files["gate_video_file"]
        if f and f.filename != "":
            save_path = os.path.join(DATA_DIR, "uploaded_gate.mp4")
            f.save(save_path)
            res = vision_engine.set_gate_source("upload", save_path)
            res["filename"] = f.filename
            return jsonify(res)

    req = request.get_json(silent=True) or {}
    source_type = req.get("source_type", "demo")
    device_idx = req.get("device_index", 0)

    res = vision_engine.set_gate_source(source_type, device_idx)
    return jsonify(res)


@app.route("/api/set_lot_source", methods=["POST"])
@app.route("/api/set_source", methods=["POST"])
def api_set_lot_source():
    """
    Switch Camera 2 (Overhead Lot) video source:
    - JSON: {"source_type": "demo"} or {"source_type": "webcam", "device_index": 0}
    - Multipart: 'video_file'
    """
    if "video_file" in request.files:
        f = request.files["video_file"]
        if f and f.filename != "":
            ext = os.path.splitext(f.filename)[1].lower() or ".mp4"
            save_path = os.path.join(DATA_DIR, f"uploaded_lot{ext}")
            f.save(save_path)
            res = vision_engine.set_lot_source("upload", save_path)
            res["filename"] = f.filename
            return jsonify(res)

    req = request.get_json(silent=True) or {}
    source_type = req.get("source_type", "demo")
    device_idx = req.get("device_index", 0)

    res = vision_engine.set_lot_source(source_type, device_idx)
    return jsonify(res)


@app.route("/api/current_sources", methods=["GET"])
@app.route("/api/current_source", methods=["GET"])
def api_current_sources():
    """Returns active sources and operational status for both cameras."""
    return jsonify({
        "gate_camera": {
            "source_type": vision_engine.gate_source_type,
            "source_path": str(vision_engine.gate_source_path),
            "is_opened": vision_engine.gate_cap.isOpened() if vision_engine.gate_cap else False,
            "latest_plate": vision_engine.latest_gate_plate,
            "confidence": round(vision_engine.latest_gate_conf, 2)
        },
        "lot_camera": {
            "source_type": vision_engine.lot_source_type,
            "source_path": str(vision_engine.lot_source_path),
            "is_opened": vision_engine.lot_cap.isOpened() if vision_engine.lot_cap else False
        }
    })


# ==========================================
# GUARD CONSOLE & SLOT ASSIGNMENT ENDPOINTS
# ==========================================

@app.route("/api/assign_slot", methods=["POST"])
def api_assign_slot():
    """
    Guard Console Action: Assign slot at entry gate and open barrier.
    Payload: {"slot_id": "slot1", "plate_number": "GJ05AB1234"}
    """
    req = request.get_json() or {}
    slot_id = req.get("slot_id")
    plate = req.get("plate_number")

    if not slot_id or not plate:
        return jsonify({"success": False, "message": "Both 'slot_id' and 'plate_number' are required."}), 400

    # Also update vision engine's active plate memory
    vision_engine.set_manual_plate(plate)

    result = state_manager.assign_slot(slot_id, plate)
    return jsonify(result)


@app.route("/api/set_gate_plate", methods=["POST"])
def api_set_gate_plate():
    """Allows guard to manually edit or override OCR-detected plate at gate."""
    req = request.get_json() or {}
    plate = req.get("plate_number", "")
    if not plate:
        return jsonify({"success": False, "message": "plate_number is required"}), 400

    vision_engine.set_manual_plate(plate)
    return jsonify({
        "success": True,
        "plate_number": vision_engine.latest_gate_plate,
        "message": f"Gate ANPR plate set to {vision_engine.latest_gate_plate}"
    })


@app.route("/api/gate_plate", methods=["GET"])
def api_get_gate_plate():
    """Returns the live OCR-detected plate from Camera 1."""
    return jsonify(vision_engine.get_latest_gate_plate())


# ==========================================
# REST API ENDPOINTS
# ==========================================

@app.route("/api/status", methods=["GET"])
def api_status():
    """
    Real-time status snapshot of all slots, summary counters,
    gate ANPR detection, and active 15s wayfinding assignments.
    """
    data = state_manager.get_full_status()
    # Attach live gate camera reading
    data["gate_telemetry"] = vision_engine.get_latest_gate_plate()
    data["gate_source"] = vision_engine.gate_source_type
    data["lot_source"] = vision_engine.lot_source_type
    return jsonify(data)


@app.route("/api/entry", methods=["POST"])
def api_manual_entry():
    """Legacy manual entry endpoint."""
    req = request.get_json() or {}
    plate = req.get("plate_number")
    slot_id = req.get("slot_id")

    if not plate:
        return jsonify({"success": False, "message": "plate_number is required"}), 400

    result = state_manager.manual_car_entry(plate, slot_id)
    return jsonify(result)


@app.route("/api/bill/<slot_id_or_plate>", methods=["GET"])
def api_get_bill(slot_id_or_plate):
    """Fetch pro-rated bill for a given slot or vehicle plate."""
    bill = state_manager.calculate_bill(slot_id_or_plate)
    if not bill:
        return jsonify({"success": False, "message": "Slot is empty or vehicle not found."}), 404
    return jsonify({"success": True, "bill": bill})


@app.route("/api/checkout", methods=["POST"])
@app.route("/api/exit", methods=["POST"])
def api_checkout():
    """
    Complete checkout & payment for a parked car.
    Payload: {"slot_id_or_plate": "slot1", "payment_method": "UPI"}
    """
    req = request.get_json() or {}
    target = req.get("slot_id_or_plate") or req.get("slot_id") or req.get("plate_number")
    method = req.get("payment_method", "UPI")

    if not target:
        return jsonify({"success": False, "message": "slot_id or plate_number required"}), 400

    result = state_manager.process_checkout(target, payment_method=method)
    return jsonify(result)


@app.route("/api/qr/<slot_id_or_plate>", methods=["GET"])
def api_generate_qr(slot_id_or_plate):
    """Dynamic UPI QR Code generation (NPCI standard)."""
    bill = state_manager.calculate_bill(slot_id_or_plate)
    amount = bill["total_fee"] if bill else 20.0
    slot_name = bill["slot_name"] if bill else slot_id_or_plate
    plate = bill["plate_number"] if bill else "PARKING"

    upi_uri = (
        f"upi://pay?pa=smartpark@okaxis"
        f"&pn=SmartParkingEcosystem"
        f"&am={amount:.2f}"
        f"&cu=INR"
        f"&tn=Parking_Fee_{plate}_{slot_name}"
    )

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=7,
        border=3
    )
    qr.add_data(upi_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)

    return send_file(buffer, mimetype="image/png")


@app.route("/api/find_car", methods=["GET"])
def api_find_car():
    """Search parked/assigned car by license plate."""
    query = request.args.get("plate", "")
    if not query:
        return jsonify({"success": False, "message": "Query parameter 'plate' is required"}), 400

    result = state_manager.find_car(query)
    return jsonify(result)


@app.route("/api/reset_slot/<slot_id>", methods=["POST"])
def api_reset_slot(slot_id):
    """Admin action to forcibly clear a slot."""
    res = state_manager.force_reset_slot(slot_id)
    return jsonify(res)


@app.route("/api/simulate_violation", methods=["POST"])
def api_simulate_violation():
    """Line violation simulation toggle on Slot 3 & 4."""
    req = request.get_json() or {}
    action = req.get("action", "trigger")

    if action == "trigger":
        state_manager.report_line_violation("slot3", "slot4", plate="DL01TR9999")
        return jsonify({"success": True, "message": "Line violation simulated across Slot 3 & Slot 4."})
    else:
        state_manager.force_reset_slot("slot3")
        state_manager.force_reset_slot("slot4")
        return jsonify({"success": True, "message": "Violation cleared on Slot 3 & Slot 4."})


if __name__ == "__main__":
    print("[Server] Starting Unified Dual-Camera Smart Parking Ecosystem on http://127.0.0.1:5000 ...")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
