"""
Blackboard — shared memory for the SAR drone swarm.
Thread-safe. All drones read/write here to coordinate.
Part of the Blackboard Architecture pattern.
"""
import time
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class DroneStatus:
    drone_id:     int
    x:            float
    y:            float
    battery:      float
    role:         str
    current_task: str
    victims_found:int = 0
    last_update:  float = field(default_factory=time.time)


@dataclass
class Message:
    sender_id:    int
    content:      str
    message_type: str   = "info"   # "info" | "alert"
    timestamp:    float = field(default_factory=time.time)


@dataclass
class SectorZone:
    drone_id:  int
    x_min:     float
    y_min:     float
    x_max:     float
    y_max:     float
    completed: bool = False


class Blackboard:
    def __init__(self, map_width: int, map_height: int):
        self._lock             = threading.Lock()
        self.map_width         = map_width
        self.map_height        = map_height
        self.hub_position: Tuple[float,float] = (map_width/2, map_height-2.0)

        self._drone_statuses:  Dict[int, DroneStatus] = {}
        self._zones:           Dict[int, SectorZone]  = {}
        self._found_victims:   List[dict]  = []
        self._messages:        List[Message] = []
        self._utility_log:     List[dict]  = []   # utility decision log

        self.global_strategy   = "Sector sweep — Utility-Based coordination"
        self._explored_cells:  set = set()
        self._total_decisions: int = 0
        self._start_time:      float = time.time()

    # ── Sectors ────────────────────────────────────────────────────────────

    def assign_zones(self, n_drones: int):
        """Divide map into equal vertical columns, one per drone."""
        col_w = self.map_width / n_drones
        for i in range(n_drones):
            self._zones[i] = SectorZone(
                drone_id=i,
                x_min=i * col_w,     y_min=0,
                x_max=(i+1) * col_w, y_max=self.map_height,
            )

    def get_zone(self, drone_id: int) -> Optional[SectorZone]:
        with self._lock:
            return self._zones.get(drone_id)

    # ── Drone status ───────────────────────────────────────────────────────

    def update_drone(self, drone_id: int, x: float, y: float,
                     battery: float, role: str, task: str, victims_found: int = 0):
        with self._lock:
            self._drone_statuses[drone_id] = DroneStatus(
                drone_id, x, y, battery, role, task, victims_found
            )
            self._explored_cells.add((int(x), int(y)))

    def get_all_drone_statuses(self) -> List[DroneStatus]:
        with self._lock:
            return list(self._drone_statuses.values())

    def get_other_positions(self, my_id: int) -> List[Tuple[float,float]]:
        with self._lock:
            return [(s.x, s.y) for sid, s in self._drone_statuses.items() if sid != my_id]

    # ── Explored cells ─────────────────────────────────────────────────────

    def is_explored(self, x: float, y: float) -> bool:
        with self._lock:
            return (int(x), int(y)) in self._explored_cells

    def coverage_percent(self) -> float:
        with self._lock:
            total = self.map_width * self.map_height
            return min(100.0, len(self._explored_cells) / total * 100)

    def get_explored_cells(self) -> List[Tuple[int, int]]:
        with self._lock:
            return list(self._explored_cells)

    # ── Victims ────────────────────────────────────────────────────────────

    def report_victim(self, victim_dict: dict):
        with self._lock:
            ids = [v["id"] for v in self._found_victims]
            if victim_dict["id"] not in ids:
                self._found_victims.append(victim_dict)

    def get_found_victims(self) -> List[dict]:
        with self._lock:
            return list(self._found_victims)

    # ── Messages ───────────────────────────────────────────────────────────

    def post_message(self, sender_id: int, content: str, message_type: str = "info"):
        with self._lock:
            self._messages.append(Message(sender_id, content, message_type))
            if len(self._messages) > 60:
                self._messages = self._messages[-60:]

    def get_recent_messages(self, n: int = 8) -> List[Message]:
        with self._lock:
            return list(self._messages[-n:])

    # ── Utility decision log ───────────────────────────────────────────────

    def log_utility_decision(self, drone_id: int, reason: str, score: float):
        """Record every utility-based decision for transparency / DB logging."""
        with self._lock:
            self._utility_log.append({
                "drone_id": drone_id,
                "reason":   reason,
                "score":    round(score, 2),
                "ts":       time.time(),
            })
            self._total_decisions += 1
            if len(self._utility_log) > 120:
                self._utility_log = self._utility_log[-120:]

    def get_recent_decisions(self, n: int = 5) -> List[dict]:
        with self._lock:
            return list(self._utility_log[-n:])

    # ── Summary ────────────────────────────────────────────────────────────

    def summary(self) -> dict:
        with self._lock:
            return {
                "found_victims":   len(self._found_victims),
                "coverage_pct":    round(len(self._explored_cells) /
                                         (self.map_width*self.map_height) * 100, 1),
                "total_decisions": self._total_decisions,
                "elapsed_sec":     round(time.time() - self._start_time, 1),
                "active_drones":   len(self._drone_statuses),
            }
