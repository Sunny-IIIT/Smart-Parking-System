# ParkVision AI: Unified Dual-Camera Smart Parking Ecosystem

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![YOLOv8](https://img.shields.io/badge/YOLOv8-Ultralytics-orange.svg)](https://github.com/ultralytics/ultralytics)
[![OpenCV](https://img.shields.io/badge/OpenCV-Computer%20Vision-green.svg)](https://opencv.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

An end-to-end, commercial-grade **Smart Parking Ecosystem** combining edge Computer Vision, multi-threaded video streaming, and responsive web clients for automated facility management.

---

## 👥 Project Information
- **Student:** Sunny Kumar
- **Roll No.:** UI24EC62
- **Course & Institute:** Electronics and Communication Engineering (ECE), IIIT SURAT
- **Faculty Guides:** Dr. Hemant S. Goklani & Mr. Rahul K Patel
- **Project Report:** Included in this repository as [`ParkVision_AI_Project_Report.docx`](./ParkVision_AI_Project_Report.docx) and [`ParkVision_AI_Project_Report.md`](./ParkVision_AI_Project_Report.md)

---

## 🚀 Key Features

### 1. Dual-Camera Computer Vision Architecture
- **Camera 1 (`/gate_feed` - Entry Gate ANPR):** 
  - Real-time vehicle license plate detection (`license_plate_detector.pt`) and EasyOCR.
  - Indian High-Security Registration Plate (HSRP) format enforcement and character disambiguation (e.g. `MII` $\to$ `MH`, `QO` $\to$ `20`).
  - Guard Dispatch Console with automatic empty slot recommendation and single-click barrier actuation.
- **Camera 2 (`/lot_feed` - Overhead Parking Lot CCTV):**
  - High-precision polygon slot occupancy tracking using dynamic coordinate scaling from normalized 1600×1600 base maps.
  - **Dual-Layer Occupancy Ensemble:** Combines YOLOv8 deep learning bounding box overlap ($\ge 30\%$) with an adaptive texture variance & Canny edge-density analyzer ($\sigma \ge 12.0$, edge ratio $\ge 0.010$) to eliminate false negatives on scale-model cars, striped roofs, or low-contrast vehicles.
  - **Dividing Line & Double-Parking Violation Detection:** Flags vehicles straddling adjacent parking bays ($\ge 20\%$ simultaneous overlap) with automated amber violation alerts.

### 2. Multi-Interface Frontend Ecosystem
- **Admin CCTV Command Center (`/`):** Side-by-side live dual-camera streams, live KPI metrics (Capacity, Available, Assigned, Occupied, Violations), live revenue strip, interactive slot registry, and manual slot release controls.
- **Entry Gate Digital LED Wayfinding Board (`/led`):** Ultra-high-contrast digital sign for arriving drivers displaying a 15-second wayfinding banner: `[PLATE NUMBER] ➔ PROCEED TO SLOT [S-XX]` alongside live vacancy counts.
- **Mobile User Web App (`/mobile`):** Responsive mobile interface featuring live visual bay map, "Find My Car" registration search, elapsed duration counter, and dynamic UPI QR code generation for instant checkout.

---

## 🏗️ Architecture & Data Flow

```mermaid
flowchart TD
    subgraph Edge Cameras
        Cam1[Camera 1: Entry Gate ANPR]
        Cam2[Camera 2: Overhead Lot CCTV]
    end

    subgraph Vision Engine
        Cam1 -->|MJPEG Frame| PlateDet[YOLOv8 Plate Detector]
        PlateDet -->|Crop ROI| OCR[EasyOCR + Regex HSRP Formatter]
        OCR -->|Vehicle Plate| Guard[Guard Dispatch Console]

        Cam2 -->|MJPEG Frame| SlotDet[YOLOv8 Vehicle Detection]
        SlotDet -->|Bounding Boxes| PolyIoU[Shapely Polygon IoU Overlap]
        Cam2 -->|Inner Bay Crop| EdgeVar[Laplacian Std-Dev & Canny Edge Filter]
        PolyIoU & EdgeVar -->|Ensemble State| StateMgr[State Manager]
    end

    subgraph Clients
        Guard -->|POST /api/assign_slot| StateMgr
        StateMgr -->|15s Wayfinding Banner| LED[Gate LED Display Board /led]
        StateMgr -->|Live Telemetry| Admin[Admin Dashboard /]
        StateMgr -->|Find My Car & Dynamic Bill| Mobile[Mobile User Web App /mobile]
    end
```

---

## 🛠️ Technology Stack

| Layer | Tools & Libraries | Purpose |
|---|---|---|
| **Backend** | Python 3.10+, Flask, SQLite, Threading | Multi-threaded stream handling, state transitions, duration billing, REST API |
| **Computer Vision** | YOLOv8 (`ultralytics`), OpenCV (`cv2`) | Object detection, visual targeting overlays, frame scaling, MJPEG streaming |
| **ANPR & OCR** | `license_plate_detector.pt`, EasyOCR | Boundary extraction, text recognition, Indian state code heuristics |
| **Spatial Geometry**| Shapely (`Polygon`, `box`), NumPy | Polygon intersection, vehicle-to-slot IoU, line violation detection |
| **Feature Ensemble**| Canny Edge Detection, Laplacian Variance | Failsafe visual occupancy verification for toy/striped vehicles |
| **Frontend UI** | TailwindCSS, Inter, JetBrains Mono, Lucide | Zero-jitter tabular counters, minimalist Tesla/Linear aesthetic |
| **Payments** | `qrcode`, Pillow (`PIL`) | Dynamic UPI payment QR codes generated on mobile checkout |

---

## 📦 Installation & Setup

### 1. Clone the Repository
```bash
git clone https://github.com/Sunny-IIIT/Smart-Parking-System.git
cd Smart-Parking-System
```

### 2. Create Virtual Environment & Install Dependencies
```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux/macOS:
source venv/bin/activate

pip install -r requirements.txt
```

### 3. Run the Application
```bash
python app.py
```
Open your browser and navigate to:
- **Admin CCTV Command Center:** [http://127.0.0.1:5000/](http://127.0.0.1:5000/)
- **Entry Gate Digital LED Display:** [http://127.0.0.1:5000/led](http://127.0.0.1:5000/led)
- **User Mobile Web App:** [http://127.0.0.1:5000/mobile](http://127.0.0.1:5000/mobile)

---

## 📡 REST API Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/gate_feed` | `GET` | MJPEG video stream for Camera 1 (Entry Gate ANPR) |
| `/lot_feed` | `GET` | MJPEG video stream for Camera 2 (Overhead Lot CCTV) |
| `/api/status` | `GET` | Live system status (total, available, assigned, occupied, violations, telemetry) |
| `/api/gate_plate` | `GET` | Most recent OCR plate reading and confidence |
| `/api/assign_slot` | `POST` | Guard action to assign a vehicle plate to an empty slot and open gate |
| `/api/set_gate_source`| `POST` | Switch Gate Camera source (`demo`, `webcam`, or file upload) |
| `/api/set_lot_source` | `POST` | Switch Lot Camera source (`demo`, `webcam`, or file upload) |
| `/api/release_slot` | `POST` | Manually release and reset an occupied/assigned slot |

---

## 📄 License
This project is licensed under the MIT License - see the LICENSE file for details.
