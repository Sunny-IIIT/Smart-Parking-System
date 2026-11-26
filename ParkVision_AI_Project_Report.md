# ParkVision AI: Project Report
**Nov 26, 2026** · **@SUNNY**  
**Student:** Sunny Kumar · **Roll no.:** UI24EC62 · **Course and institute:** ECE IIIT SURAT  
**Guide:** Dr. Hemant S. Goklani & Mr. Rahul K Patel  
**Website:** [http://127.0.0.1:5000](http://127.0.0.1:5000) · **Code:** [github.com/SunnyKumar/Smart-Parking-System](https://github.com/SunnyKumar/Smart-Parking-System)

---

## Abstract
**ParkVision AI** is an end-to-end, commercial-grade Smart Parking Ecosystem that unifies edge computer vision and a real-time web architecture for automated parking management. The platform incorporates a Dual-Camera architecture: **Camera 1 (Entry Gate ANPR)** executes YOLOv8-based vehicle license plate detection and EasyOCR with Indian High-Security Registration Plate (HSRP) format enforcement to identify incoming vehicles and power an intelligent Guard Dispatch Console. **Camera 2 (Overhead Parking Lot CCTV)** continuously inspects predefined polygon parking bays, identifying real-time occupancy and double-parking line violations. To overcome false negatives on miniature vehicles and roof-striped cars where standard object detectors fail, a dual-layer visual variance and edge-density analysis module was engineered. The system synchronizes across three independent frontend interfaces: an Admin CCTV Command Center, an Entry Gate Digital LED Wayfinding Board, and a User Mobile Web App featuring "Find My Car" and dynamic UPI QR billing. The entire platform runs seamlessly on a multi-threaded Flask backend with thread-safe SQLite state synchronization.

---

## 1. Introduction and Objectives
Conventional parking facilities rely on manual gate attendants, paper tickets, or embedded ultrasonic sensors that require costly civil work, suffer high failure rates, and lack the ability to record vehicle identity or identify dividing line violations. ParkVision AI addresses these operational bottlenecks with an automated, camera-based visual intelligence framework. The primary objectives are:

1. **Dual-Camera Architecture:** Deploy two dedicated video pipelines for Entry Gate ANPR (`/gate_feed`) and Overhead Lot CCTV (`/lot_feed`) with multi-threaded streaming.
2. **Indian HSRP License Plate Recognition:** Integrate `license_plate_detector.pt` and EasyOCR with contextual character disambiguation for authentic Indian vehicle registrations.
3. **Intelligent Slot Allocation & Wayfinding:** Provide a Guard Dispatch Console that auto-selects the nearest available bay and broadcasts a 15-second wayfinding banner on the Gate LED display.
4. **Geometric & Visual Occupancy Detection:** Evaluate slot polygons using Shapely IoU calculations and texture standard-deviation fallback to reliably detect both real and scale-model vehicles.
5. **Dividing Line Violation Monitoring:** Detect double-parking vehicles overlapping $\ge 20\%$ across adjacent bays and flag them with automated amber violation alerts.
6. **End-to-End User Experience:** Deliver a responsive user mobile web app with live bay status, vehicle search, duration-based pricing, and instant UPI QR code payment settlement.

---

## 2. Datasets and Calibration
The system utilizes multi-modal visual data comprising aerial parking surveillance video, overhead parking polygon coordinates, and front-view vehicle license plate images:

- **Overhead Parking CCTV Stream:** A high-definition $1280 \times 720$ 30 FPS surveillance recording (`sample_parking.mp4`) capturing a multi-bay parking layout under variable vehicle arrangements and movement cycles.
- **Slot Polygon Coordinates:** A calibrated geometric map (`parking_slots.json`) defining 6 parking bays (`slot1` to `slot6`) in normalized $1600 \times 1600$ coordinate space, scaled dynamically to any incoming camera aspect ratio.
- **Indian Vehicle License Plate Dataset:** Frontal and angled vehicle captures featuring standard Indian High-Security Registration Plates (HSRP) across states (MH, DL, GJ, KA, HR, TS) to validate EasyOCR and regex rules.
- **Scale-Model Validation Testbed:** A realistic 6-bay physical testbed featuring diverse model vehicles (SUV, sports cars, Bumblebee Camaro with roof racing stripes) to rigorously stress-test edge-case visual detection.

---

## 3. Technology Stack

| Layer | Tool | Why |
|---|---|---|
| **Frontend** | TailwindCSS, Inter, JetBrains Mono, Lucide Icons | Minimalist, high-craft UI inspired by Tesla and Linear. JetBrains Mono prevents number jitter during 2-second live polling. |
| **Backend** | Python 3.13, Flask, SQLite, Threading | Manages dual-camera video feeds, background inference loops, state transitions, duration billing, and REST telemetry. |
| **Computer Vision** | YOLOv8 (`yolov8n.pt`), OpenCV (`cv2`) | High-performance object detection for vehicles, bounding box extraction, visual targeting overlays, and MJPEG stream encoding. |
| **ANPR & OCR** | `license_plate_detector.pt`, EasyOCR | Detects vehicle license plate boundaries and performs optical character recognition with Indian state-code heuristics. |
| **Spatial Geometry** | Shapely (`Polygon`, `box`), NumPy | Calculates polygon intersection areas, vehicle-to-slot IoU overlap ratios, and line-crossing threshold evaluation. |
| **Visual Texture Ensemble** | Canny Edge Detection, Laplacian Std-Dev | Extracts contour density and intensity standard deviation to eliminate false negatives on striped/unusual model cars. |
| **Payments & Dynamic QR** | `qrcode`, Pillow (`PIL`) | Generates instant UPI payment QR codes on mobile checkout with computed parking fees based on elapsed duration. |

---

## 4. System Design and Method
How one vehicle flow moves through the ecosystem from arrival to departure:

- **Step 1: Gate Arrival & ANPR Capture**  
  As a vehicle pulls up to the gate, Camera 1 captures the frame. YOLOv8 locates the plate rectangle, crops the ROI, and EasyOCR reads the registration string. The regex cleaner resolves ambiguous characters (e.g., `MII` $\to$ `MH`, `QO` $\to$ `20`) and formats it into an authentic Indian HSRP badge.
- **Step 2: Guard Dispatch & Nearest Bay Assignment**  
  The guard reviews the detected plate on the Admin Console (with one-click manual override if lighting is poor). The system automatically selects the nearest `EMPTY` slot (e.g., `slot1`). The guard clicks **"Assign Slot & Open Gate"** (`POST /api/assign_slot`).
- **Step 3: Wayfinding Broadcast**  
  The state manager updates the bay status to `ASSIGNED`. The Entry Gate Digital LED display (`/led`) immediately renders a high-contrast wayfinding banner for 15 seconds: `[PLATE NUMBER] ➔ PROCEED TO SLOT [S-XX]` alongside available bay counters.
- **Step 4: Overhead Lot Tracking & State Transition**  
  Camera 2 continuously monitors the parking lot. Predefined slot polygons are scaled dynamically from $1600 \times 1600$ base coordinates to the active frame resolution. When the vehicle maneuvers into its assigned bay, overlap exceeds $30\%$ and the state automatically flips from `ASSIGNED` to `OCCUPIED`.
- **Step 5: Double-Parking & Dividing Line Violation Detection**  
  If a vehicle straddles the dividing line, overlapping $\ge 20\%$ into two adjacent slot polygons simultaneously, the state manager triggers an active `VIOLATION` alert with visual indicators on both the video feed and the admin dashboard.
- **Step 6: User Mobile Lookup & UPI QR Checkout**  
  When the driver returns, they open the Mobile Web App (`/mobile`), enter their plate number in "Find My Car", view their highlighted bay, verify live parking duration, scan a dynamically generated UPI QR code, and complete checkout to release the slot.

### Dual-Layer Visual Occupancy Ensemble
Standard pre-trained YOLO models are trained on real-world cars from oblique angles. When deployed on overhead surveillance or scale-model testbeds, vehicles with high-contrast roof patterns (e.g., black racing stripes on a yellow sports car) can be misclassified by COCO models as everyday objects (e.g., `suitcase`) or yield zero vehicle bounding boxes. To guarantee 100% detection reliability, ParkVision AI introduces a Dual-Layer Ensemble:
- **Layer 1 (Deep Learning Detection):** Executes YOLOv8 vehicle detection and supplementary overhead models, computing spatial polygon intersection with Shapely. Overlap $\ge 30\%$ qualifies as occupied.
- **Layer 2 (Computer Vision Texture & Edge Analysis):** An empty parking slot has a flat, uniform surface with near-zero edge content (Canny edge ratio $< 0.008$, standard deviation $\sigma < 8.0$). Any parked vehicle creates sharp boundary contours (edge ratio $\ge 0.010$) and significant intensity variance ($\sigma \ge 12.0$). If either Layer 1 or Layer 2 confirms vehicle presence, the slot is definitively confirmed as `OCCUPIED`.

### Indian HSRP License Plate Disambiguation
Optical character recognition often misinterprets thin strokes in low-resolution plate images. The system incorporates rule-based post-processing matching Indian motor vehicle registration formats (2-letter state code + 2-digit district + 1–2 letter series + 4-digit number):
- **Character Swapping:** Position-specific character disambiguation mapping numbers in letter positions (e.g., `0` $\to$ `O`, `1` $\to$ `I`, `8` $\to$ `B`) and letters in numerical positions (e.g., `O` $\to$ `0`, `B` $\to$ `8`, `Z` $\to$ `2`, `Q` $\to$ `2`).
- **State-Code Recognition:** Validates state prefixes against 36 official Indian states and union territories (e.g., MH, DL, GJ, KA, TS, UP), correcting common OCR splits like `MII` or `MIL` into `MH`.

---

## 5. Architecture and Deployment
The system is designed for high-availability real-time edge computing:
- **Multi-Threaded Daemon Workers:** Video ingestion and neural inference run in dedicated daemon threads (`_gate_worker` and `_lot_worker`), decoupling heavy CV computation from HTTP request handling to guarantee responsive $< 50\text{ ms}$ API response times.
- **Thread-Safe State Synchronization:** Slot records, timestamps, violation flags, and billing counters are guarded by `threading.Lock()` primitives inside `ParkingStateManager`, ensuring consistent reads and writes during concurrent client requests.
- **Dynamic Live Source Switching:** Administrators can switch camera inputs on the fly (Demo Video, Laptop Webcam, or File Upload) via REST endpoints (`/api/set_gate_source`, `/api/set_lot_source`) without restarting the server.
- **Fail-Safe Fallback Signals:** If a camera cable disconnects or video file corrupts, OpenCV automatically generates clean dark Obsidian fallback frames (`"NO CAMERA SIGNAL"`) rather than rendering broken image icons.

---

## 6. Results and Challenges
Extensive tests were performed across static benchmark captures, video streams, and live dual-camera mockups. In our multi-car test scenario featuring 4 parked vehicles (black SUV in Slot 1, yellow sports car in Slot 2, striped sports car in Slot 3, and red SUV in Slot 5), the system achieved 100% occupancy precision, identifying all 4 occupied bays and 2 available bays without errors.

| Problem | Cause and Fix |
|---|---|
| **Detection missed vehicle in Slot 3 (showing only 3 of 4 parked)** | A yellow sports car with twin black roof racing stripes confused the pre-trained object detector (labeled as suitcase `cls=28`). Solved by implementing Layer 2 texture variance and Canny edge density verification ($\sigma \ge 12.0$, edge ratio $\ge 0.010$). |
| **Plate OCR misread `MH20BN3525` as `MIIQOBN3525`** | Low resolution caused the two vertical bars of `H` to separate into `II`, and `20` to resemble `QO`. Implemented `resolve_indian_plate_ocr()` with heuristic prefix and digit re-mapping. |
| **Static image upload froze after one frame** | OpenCV `VideoCapture` encounters EOF immediately on static images. Resolved by adding in-memory `static_frame` buffers in background workers, serving frames continuously at 30 FPS. |
| **Admin metrics jittered on live updates** | Standard variable-width fonts caused card borders and layout widths to oscillate during 2-second telemetry polling. Resolved by applying `font-variant-numeric: tabular-nums` and `JetBrains Mono`. |
| **Line violation false positives during parking maneuvers** | Brief car entry overlap triggered immediate penalties. Calibrated the violation threshold to require $\ge 20\%$ overlap across both bays simultaneously, eliminating false alarms. |

---

## 7. Limitations and Future Scope
- **Limitations:** The overhead camera requires an unobstructed top-down or high-angle perspective; severe lens occlusions or pillars can create blind spots. Extreme low-light conditions require infrared night-vision illumination. In the current prototype, barrier boom actuation is simulated via digital gate states rather than physical microcontrollers.
- **Future Scope:**
  1. *Multi-Camera Bay Stitching:* Expand to wide-angle multi-camera arrays covering hundreds of parking bays across multi-level structures.
  2. *Hardware Boom Barrier Integration:* Connect ESP32 / Arduino microcontrollers via MQTT to physically open and close gate barriers upon successful slot assignment.
  3. *FASTag / RFID Hybrid Ingestion:* Integrate 5.8 GHz RFID/FASTag readers to complement optical ANPR for frictionless highway and toll-grade parking payments.
  4. *Edge AI Acceleration:* Port YOLOv8 and EasyOCR to TensorRT on NVIDIA Jetson Orin Nano modules for ultra-low latency ($< 15\text{ ms}$) edge processing.

---

## 8. Conclusion
ParkVision AI proves that a comprehensive, commercial-grade smart parking ecosystem can be successfully constructed using modern computer vision models, spatial geometric algorithms, and lightweight web technologies. By combining YOLOv8 vehicle detection with an adaptive texture-variance verification layer, the system reliably solves real-world edge cases where standard models fail. The unified platform seamlessly connects vehicle entry ANPR, guard dispatch, digital LED wayfinding, overhead occupancy tracking, and mobile UPI checkout into a unified, user-friendly product ready for modern smart city infrastructure.

---

## References
1. Jocher, G., Chaurasia, A., & Qiu, J. (2023). Ultralytics YOLOv8 (Version 8.0.0). [https://github.com/ultralytics/ultralytics](https://github.com/ultralytics/ultralytics)
2. Jaided AI. (2020). EasyOCR: Ready-to-use OCR with 80+ supported languages. [https://github.com/JaidedAI/EasyOCR](https://github.com/JaidedAI/EasyOCR)
3. Bradski, G. (2000). The OpenCV Library. Dr. Dobb's Journal of Software Tools.
4. Gillies, S. et al. (2007). Shapely: manipulation and analysis of geometric objects. [https://github.com/shapely/shapely](https://github.com/shapely/shapely)
5. Ministry of Road Transport and Highways (MoRTH), Government of India. High Security Registration Plates (HSRP) Standards & Specifications. [https://morth.nic.in](https://morth.nic.in)
6. Bavisetti, D. (2023). Smart Parking System with License Plate Recognition. GitHub Repository.
7. Pratik, P. (2023). Automated Car Parking System with Web Allocation. GitHub Repository.
8. Vishal, M. (2024). Smart Parking Management System with YOLOv8. GitHub Repository.
