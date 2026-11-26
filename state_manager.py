"""
State Manager for Unified Smart Parking Ecosystem
Thread-safe state management with SQLite persistence and real-time in-memory caching.
Handles slot tracking, duration-based Indian Rupee billing, line violation logging, and transactions.
"""

import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Any


class ParkingStateManager:
    """
    Thread-safe parking ecosystem state manager.
    Maintains synchronized state between Computer Vision inference,
    Flask REST endpoints, and SQLite permanent storage.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.lock = threading.RLock()
        
        # Default DB path in data directory
        if db_path is None:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            data_dir = os.path.join(base_dir, "data")
            os.makedirs(data_dir, exist_ok=True)
            self.db_path = os.path.join(data_dir, "parking_system.db")
        else:
            self.db_path = db_path

        # Pricing config (in INR ₹)
        self.base_rate = 20.0       # Minimum base fee (₹)
        self.hourly_rate = 30.0     # Hourly fee after base (₹)
        # For demonstration purposes: 1 minute can be scaled or billed in real-time seconds
        self.rate_per_minute = 0.50 # ₹0.50 per min (~₹30/hr)

        # In-memory fast cache
        self.slots: Dict[str, Dict[str, Any]] = {}
        self.active_vehicles: Dict[str, Dict[str, Any]] = {}  # plate -> vehicle info
        self.total_revenue_collected = 0.0
        self.last_gate_assignment: Optional[Dict[str, Any]] = None

        # Initialize SQLite database
        self._init_database()
        self._load_cached_state()

    def _get_connection(self) -> sqlite3.Connection:
        """Create a SQLite connection with row factory."""
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_database(self):
        """Create tables if not existing."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS slots (
                    slot_id TEXT PRIMARY KEY,
                    slot_name TEXT,
                    status TEXT,
                    plate_number TEXT,
                    entry_time TEXT,
                    last_updated TEXT,
                    occupied_ratio REAL
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate_number TEXT NOT NULL,
                    slot_id TEXT NOT NULL,
                    entry_time TEXT NOT NULL,
                    exit_time TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    amount REAL NOT NULL,
                    payment_status TEXT NOT NULL,
                    payment_method TEXT NOT NULL,
                    transaction_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS violations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slot_ids TEXT NOT NULL,
                    plate_number TEXT,
                    violation_type TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    resolved INTEGER DEFAULT 0
                )
            """)
            conn.commit()

    def _load_cached_state(self):
        """Load initial state and historical revenue from database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # Calculate total historical revenue
            cursor.execute("SELECT COALESCE(SUM(amount), 0.0) as total FROM transactions WHERE payment_status = 'PAID'")
            row = cursor.fetchone()
            if row:
                self.total_revenue_collected = float(row['total'])

    def initialize_slots(self, slot_keys: List[str]):
        """Initialize slots in cache and DB if not present."""
        with self.lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                for key in sorted(slot_keys):
                    if key not in self.slots:
                        # Check DB
                        cursor.execute("SELECT * FROM slots WHERE slot_id = ?", (key,))
                        row = cursor.fetchone()
                        if row:
                            self.slots[key] = {
                                "slot_id": row["slot_id"],
                                "slot_name": row["slot_name"] or f"Slot {key.replace('slot', '')}",
                                "status": row["status"] or "EMPTY",
                                "plate_number": row["plate_number"],
                                "entry_time": row["entry_time"],
                                "last_updated": row["last_updated"],
                                "occupied_ratio": float(row["occupied_ratio"] or 0.0),
                                "violation_note": ""
                            }
                        else:
                            slot_name = f"Slot {key.replace('slot', '')}"
                            self.slots[key] = {
                                "slot_id": key,
                                "slot_name": slot_name,
                                "status": "EMPTY",
                                "plate_number": None,
                                "entry_time": None,
                                "last_updated": now_str,
                                "occupied_ratio": 0.0,
                                "violation_note": ""
                            }
                            cursor.execute("""
                                INSERT OR REPLACE INTO slots (slot_id, slot_name, status, plate_number, entry_time, last_updated, occupied_ratio)
                                VALUES (?, ?, 'EMPTY', NULL, NULL, ?, 0.0)
                            """, (key, slot_name, now_str))
                conn.commit()

    def update_slot_from_cv(self, slot_id: str, status: str, occupied_ratio: float, plate: Optional[str] = None, violation_note: str = ""):
        """
        Update slot state from Computer Vision inference.
        Handles transition between EMPTY, OCCUPIED, and VIOLATION.
        """
        with self.lock:
            now_dt = datetime.now()
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

            if slot_id not in self.slots:
                slot_name = f"Slot {slot_id.replace('slot', '')}"
                self.slots[slot_id] = {
                    "slot_id": slot_id,
                    "slot_name": slot_name,
                    "status": "EMPTY",
                    "plate_number": None,
                    "entry_time": None,
                    "last_updated": now_str,
                    "occupied_ratio": 0.0,
                    "violation_note": ""
                }

            current_slot = self.slots[slot_id]
            prev_status = current_slot["status"]

            # If slot was ASSIGNED by guard at entrance gate:
            if prev_status == "ASSIGNED":
                if status == "OCCUPIED":
                    # Physical car has arrived and parked in the assigned slot!
                    current_slot["status"] = "OCCUPIED"
                    current_slot["occupied_ratio"] = round(occupied_ratio, 3)
                    current_slot["last_updated"] = now_str
                    if plate:
                        current_slot["plate_number"] = plate
                elif status == "VIOLATION":
                    current_slot["status"] = "VIOLATION"
                    current_slot["violation_note"] = violation_note
                else:
                    # Still physically empty on overhead CV -> keep ASSIGNED! Car is en route from gate.
                    current_slot["occupied_ratio"] = round(occupied_ratio, 3)
                return

            # If transitioning to OCCUPIED or VIOLATION from EMPTY, assign entry_time and plate
            if status in ("OCCUPIED", "VIOLATION") and prev_status == "EMPTY":
                entry_time = now_str
                assigned_plate = plate or current_slot["plate_number"]
            elif status == "EMPTY":
                entry_time = None
                assigned_plate = None
            else:
                entry_time = current_slot["entry_time"] or now_str
                assigned_plate = plate or current_slot["plate_number"]

            current_slot["status"] = status
            current_slot["occupied_ratio"] = round(occupied_ratio, 3)
            current_slot["plate_number"] = assigned_plate
            current_slot["entry_time"] = entry_time
            current_slot["last_updated"] = now_str
            current_slot["violation_note"] = violation_note

            # Update DB periodically or on state change
            if prev_status != status or assigned_plate != current_slot.get("_db_plate"):
                try:
                    with self._get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                            UPDATE slots 
                            SET status = ?, plate_number = ?, entry_time = ?, last_updated = ?, occupied_ratio = ?
                            WHERE slot_id = ?
                        """, (status, assigned_plate, entry_time, now_str, occupied_ratio, slot_id))
                        conn.commit()
                        current_slot["_db_plate"] = assigned_plate
                except Exception as e:
                    print(f"[StateManager] DB update error: {e}")

    def assign_slot(self, slot_id: str, plate_number: str, guard_name: str = "Guard-01") -> Dict[str, Any]:
        """
        Guard console action: Assign an empty parking slot at the entrance gate to an incoming vehicle.
        Transitions slot state to 'ASSIGNED', records entry timestamp and plate,
        and triggers a 15-second wayfinding notification for the Entry Gate LED display.
        """
        with self.lock:
            if slot_id not in self.slots:
                return {"success": False, "message": f"Slot '{slot_id}' not found."}

            clean_plate = plate_number.upper().strip().replace(" ", "")
            if not clean_plate:
                return {"success": False, "message": "Valid plate number is required."}

            now_dt = datetime.now()
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

            current_slot = self.slots[slot_id]
            current_slot["status"] = "ASSIGNED"
            current_slot["plate_number"] = clean_plate
            current_slot["entry_time"] = now_str
            current_slot["occupied_ratio"] = 0.50
            current_slot["violation_note"] = ""
            current_slot["last_updated"] = now_str

            self.last_gate_assignment = {
                "plate": clean_plate,
                "slot_id": slot_id,
                "slot_name": current_slot["slot_name"],
                "assigned_at": time.time(),
                "assigned_at_str": now_str,
                "guard": guard_name
            }

            try:
                with self._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        UPDATE slots 
                        SET status = 'ASSIGNED', plate_number = ?, entry_time = ?, last_updated = ?, occupied_ratio = 0.50
                        WHERE slot_id = ?
                    """, (clean_plate, now_str, now_str, slot_id))
                    conn.commit()
            except Exception as e:
                print(f"[StateManager] assign_slot DB error: {e}")

            return {
                "success": True,
                "slot_id": slot_id,
                "slot_name": current_slot["slot_name"],
                "plate_number": clean_plate,
                "entry_time": now_str,
                "message": f"Slot {current_slot['slot_name']} assigned to {clean_plate}. Gate barrier opening."
            }

    def report_line_violation(self, slot_a: str, slot_b: str, plate: Optional[str] = None):
        """Record line crossing / double parking violation across two slots."""
        with self.lock:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            note = f"Double-parking line violation across {slot_a} & {slot_b}"
            
            if slot_a in self.slots:
                self.slots[slot_a]["status"] = "VIOLATION"
                self.slots[slot_a]["violation_note"] = note
            if slot_b in self.slots:
                self.slots[slot_b]["status"] = "VIOLATION"
                self.slots[slot_b]["violation_note"] = note

            try:
                with self._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO violations (slot_ids, plate_number, violation_type, timestamp, resolved)
                        VALUES (?, ?, 'LINE_VIOLATION_DOUBLE_PARKING', ?, 0)
                    """, (f"{slot_a},{slot_b}", plate, now_str))
                    conn.commit()
            except Exception as e:
                print(f"[StateManager] Violation record error: {e}")

    def allocate_next_available_slot(self) -> Optional[str]:
        """
        Entrance slot allocation logic from Automated-Car-parking-system.
        Returns the first empty slot available for onboarding vehicles.
        """
        with self.lock:
            for slot_id in sorted(self.slots.keys()):
                if self.slots[slot_id]["status"] == "EMPTY":
                    return slot_id
            return None

    def manual_car_entry(self, plate_number: str, slot_id: Optional[str] = None) -> Dict[str, Any]:
        """Simulate or manually register car entry at the gate."""
        with self.lock:
            clean_plate = plate_number.upper().strip().replace(" ", "")
            target_slot = slot_id or self.allocate_next_available_slot()
            if not target_slot:
                return {"success": False, "message": "Parking Lot is Full! No empty slots."}

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.slots[target_slot]["status"] = "OCCUPIED"
            self.slots[target_slot]["plate_number"] = clean_plate
            self.slots[target_slot]["entry_time"] = now_str
            self.slots[target_slot]["occupied_ratio"] = 0.85
            self.slots[target_slot]["violation_note"] = ""

            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE slots 
                    SET status = 'OCCUPIED', plate_number = ?, entry_time = ?, last_updated = ?, occupied_ratio = 0.85
                    WHERE slot_id = ?
                """, (clean_plate, now_str, now_str, target_slot))
                conn.commit()

            return {
                "success": True,
                "slot_id": target_slot,
                "slot_name": self.slots[target_slot]["slot_name"],
                "plate_number": clean_plate,
                "entry_time": now_str,
                "message": f"Vehicle {clean_plate} allocated to {self.slots[target_slot]['slot_name']}."
            }

    def calculate_bill(self, slot_id_or_plate: str) -> Optional[Dict[str, Any]]:
        """
        Calculate duration-based parking charges (in INR ₹).
        Billed based on elapsed time since entry.
        """
        with self.lock:
            slot = None
            # Search by slot_id first
            if slot_id_or_plate in self.slots:
                slot = self.slots[slot_id_or_plate]
            else:
                # Search by plate
                clean_plate = slot_id_or_plate.upper().strip().replace(" ", "")
                for s in self.slots.values():
                    if s.get("plate_number") == clean_plate:
                        slot = s
                        break

            if not slot or not slot.get("entry_time"):
                return None

            try:
                entry_dt = datetime.strptime(slot["entry_time"], "%Y-%m-%d %H:%M:%S")
            except Exception:
                entry_dt = datetime.now()

            now_dt = datetime.now()
            duration_seconds = max(1, int((now_dt - entry_dt).total_seconds()))

            # Duration formatting
            hours, remainder = divmod(duration_seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            duration_formatted = f"{hours:02d}h {minutes:02d}m {seconds:02d}s"

            # Dynamic fee calculation:
            # Base fare ₹20 covers first 15 mins (900 sec). Afterwards ₹30/hour pro-rated or ₹0.50/min.
            # Real-time ticking demonstration rate:
            if duration_seconds <= 900:
                fee = self.base_rate
            else:
                extra_mins = (duration_seconds - 900) / 60.0
                fee = self.base_rate + (extra_mins * self.rate_per_minute)
            fee = round(fee, 2)

            return {
                "slot_id": slot["slot_id"],
                "slot_name": slot["slot_name"],
                "plate_number": slot.get("plate_number") or "UNKNOWN",
                "entry_time": slot["entry_time"],
                "current_time": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "duration_seconds": duration_seconds,
                "duration_formatted": duration_formatted,
                "base_rate": self.base_rate,
                "total_fee": fee,
                "currency": "INR"
            }

    def process_checkout(self, slot_id_or_plate: str, payment_method: str = "UPI") -> Dict[str, Any]:
        """
        Complete payment & checkout flow.
        Saves transaction to SQLite, resets slot to EMPTY, increments revenue.
        """
        with self.lock:
            bill = self.calculate_bill(slot_id_or_plate)
            if not bill:
                return {"success": False, "message": "Vehicle or slot not found or already empty."}

            slot_id = bill["slot_id"]
            plate = bill["plate_number"]
            entry_time = bill["entry_time"]
            exit_time = bill["current_time"]
            amount = bill["total_fee"]
            duration_sec = bill["duration_seconds"]
            txn_id = f"TXN-PARK-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Persist transaction
            try:
                with self._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO transactions (
                            plate_number, slot_id, entry_time, exit_time, duration_seconds,
                            amount, payment_status, payment_method, transaction_id, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'PAID', ?, ?, ?)
                    """, (plate, slot_id, entry_time, exit_time, duration_sec, amount, payment_method, txn_id, now_str))

                    # Reset slot
                    cursor.execute("""
                        UPDATE slots 
                        SET status = 'EMPTY', plate_number = NULL, entry_time = NULL, last_updated = ?, occupied_ratio = 0.0
                        WHERE slot_id = ?
                    """, (now_str, slot_id))
                    conn.commit()

                # Update in-memory
                self.slots[slot_id]["status"] = "EMPTY"
                self.slots[slot_id]["plate_number"] = None
                self.slots[slot_id]["entry_time"] = None
                self.slots[slot_id]["occupied_ratio"] = 0.0
                self.slots[slot_id]["violation_note"] = ""
                self.total_revenue_collected += amount

                return {
                    "success": True,
                    "receipt": {
                        "transaction_id": txn_id,
                        "slot_id": slot_id,
                        "slot_name": bill["slot_name"],
                        "plate_number": plate,
                        "entry_time": entry_time,
                        "exit_time": exit_time,
                        "duration": bill["duration_formatted"],
                        "amount_paid": amount,
                        "payment_status": "PAID",
                        "payment_method": payment_method,
                        "gst_number": "GSTIN07AAACG1234F1Z8",
                        "timestamp": now_str
                    },
                    "message": f"Payment of ₹{amount} for {plate} successful. Slot {slot_id} is now FREE."
                }
            except Exception as e:
                return {"success": False, "message": f"Checkout error: {str(e)}"}

    def force_reset_slot(self, slot_id: str) -> Dict[str, Any]:
        """Admin action: force reset slot to empty."""
        with self.lock:
            if slot_id not in self.slots:
                return {"success": False, "message": "Slot not found"}

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.slots[slot_id]["status"] = "EMPTY"
            self.slots[slot_id]["plate_number"] = None
            self.slots[slot_id]["entry_time"] = None
            self.slots[slot_id]["occupied_ratio"] = 0.0
            self.slots[slot_id]["violation_note"] = ""

            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE slots 
                    SET status = 'EMPTY', plate_number = NULL, entry_time = NULL, last_updated = ?, occupied_ratio = 0.0
                    WHERE slot_id = ?
                """, (now_str, slot_id))
                conn.commit()

            return {"success": True, "message": f"{slot_id} forcibly released."}

    def find_car(self, query: str) -> Dict[str, Any]:
        """Search car by full or partial plate number."""
        with self.lock:
            clean = query.upper().strip().replace(" ", "")
            matches = []
            for slot_id, slot in self.slots.items():
                plate = slot.get("plate_number")
                if plate and clean in plate:
                    bill = self.calculate_bill(slot_id)
                    matches.append({
                        "slot_id": slot_id,
                        "slot_name": slot["slot_name"],
                        "plate_number": plate,
                        "status": slot["status"],
                        "entry_time": slot["entry_time"],
                        "duration": bill["duration_formatted"] if bill else "N/A",
                        "current_fee": bill["total_fee"] if bill else 0.0,
                        "violation": slot.get("violation_note", "")
                    })
            return {"query": query, "found": len(matches) > 0, "results": matches}

    def get_full_status(self) -> Dict[str, Any]:
        """
        Compile full snapshot for GET /api/status.
        Includes live bill calculation for each occupied slot.
        """
        with self.lock:
            slots_list = []
            total_slots = len(self.slots)
            occupied_count = 0
            assigned_count = 0
            empty_count = 0
            violation_count = 0
            active_revenue = 0.0
            violations_list = []

            for slot_id, slot in sorted(self.slots.items()):
                st = slot.get("status", "EMPTY")
                current_fee = 0.0
                duration_str = "--"

                if st in ("OCCUPIED", "ASSIGNED", "VIOLATION"):
                    bill = self.calculate_bill(slot_id)
                    if bill:
                        current_fee = bill["total_fee"]
                        duration_str = bill["duration_formatted"]
                        active_revenue += current_fee

                if st == "OCCUPIED":
                    occupied_count += 1
                elif st == "ASSIGNED":
                    assigned_count += 1
                elif st == "EMPTY":
                    empty_count += 1
                elif st == "VIOLATION":
                    violation_count += 1
                    violations_list.append({
                        "slot_id": slot_id,
                        "plate": slot.get("plate_number") or "UNKNOWN",
                        "note": slot.get("violation_note", "Double-parking / line violation")
                    })

                slots_list.append({
                    "slot_id": slot_id,
                    "slot_name": slot.get("slot_name", slot_id),
                    "status": st,
                    "plate_number": slot.get("plate_number"),
                    "entry_time": slot.get("entry_time"),
                    "duration_formatted": duration_str,
                    "current_fee": current_fee,
                    "occupied_ratio": slot.get("occupied_ratio", 0.0),
                    "violation_note": slot.get("violation_note", "")
                })

            next_rec_slot = self.allocate_next_available_slot()
            next_rec_name = self.slots[next_rec_slot]["slot_name"] if next_rec_slot else "None (Lot Full)"

            # Last gate assignment status for LED / Wayfinding
            last_assign_payload = None
            if self.last_gate_assignment:
                elapsed = time.time() - self.last_gate_assignment["assigned_at"]
                last_assign_payload = {
                    "plate": self.last_gate_assignment["plate"],
                    "slot_id": self.last_gate_assignment["slot_id"],
                    "slot_name": self.last_gate_assignment["slot_name"],
                    "assigned_at": self.last_gate_assignment["assigned_at_str"],
                    "elapsed_seconds": round(elapsed, 1),
                    "seconds_remaining": max(0, int(15.0 - elapsed)),
                    "is_active_banner": (elapsed <= 15.0)
                }

            # Get recent 5 transactions
            recent_txns = []
            try:
                with self._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT transaction_id, plate_number, slot_id, amount, duration_seconds, exit_time
                        FROM transactions ORDER BY id DESC LIMIT 5
                    """)
                    for r in cursor.fetchall():
                        m, s = divmod(r["duration_seconds"], 60)
                        h, m = divmod(m, 60)
                        recent_txns.append({
                            "txn_id": r["transaction_id"],
                            "plate": r["plate_number"],
                            "slot": r["slot_id"],
                            "amount": r["amount"],
                            "duration": f"{h:02d}h {m:02d}m {s:02d}s",
                            "exit_time": r["exit_time"]
                        })
            except Exception as e:
                print(f"[StateManager] Recent txns error: {e}")

            return {
                "summary": {
                    "total_slots": total_slots,
                    "occupied_slots": occupied_count,
                    "assigned_slots": assigned_count,
                    "free_slots": empty_count,
                    "violation_slots": violation_count,
                    "next_recommended_slot": next_rec_name,
                    "next_recommended_slot_id": next_rec_slot,
                    "active_revenue": round(active_revenue, 2),
                    "total_revenue_collected": round(self.total_revenue_collected, 2),
                    "occupancy_percentage": round(((occupied_count + assigned_count) / total_slots * 100), 1) if total_slots > 0 else 0
                },
                "slots": slots_list,
                "violations": violations_list,
                "recent_transactions": recent_txns,
                "last_gate_assignment": last_assign_payload,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
