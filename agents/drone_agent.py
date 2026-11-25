"""
Utility-Based Drone Agent
=========================
Each drone is a rational agent that selects actions by maximising
a weighted utility function — no LLM, no external API required.

  Utility(candidate) =
      w_explore  * exploration_value      # reward unexplored cells
    + w_victim   * victim_proximity       # reward closeness to unrescued victims
    + w_overlap  * overlap_penalty        # penalise clustering with other drones
    + w_danger   * danger_penalty         # penalise danger zones
    + w_battery  * battery_cost           # penalise long trips on low battery

Design reference: Russell & Norvig, "Artificial Intelligence: A Modern Approach",
Chapter 2 — Utility-Based Agents.
"""
import math
import random
import threading
from dataclasses import dataclass
from typing import Optional, Tuple, Dict

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from environment.map import SARMap
from agents.blackboard import Blackboard

# ── Drone roles ────────────────────────────────────────────────────────────
DRONE_ROLES  = {0:"Scout", 1:"Rescuer", 2:"Relay", 3:"Scout", 4:"Rescuer"}
ROLE_COLORS  = {"Scout":(100,200,255), "Rescuer":(255,180,50), "Relay":(180,255,100)}
ROLE_SPEEDS  = {"Scout":0.18, "Rescuer":0.10, "Relay":0.07}

# ── Utility weights ────────────────────────────────────────────────────────
UTILITY_WEIGHTS = {
    "explore":  10.0,   # reward unexplored cells
    "victim":   15.0,   # reward proximity to unrescued victims
    "overlap":  -8.0,   # penalise proximity to other drones
    "danger":  -20.0,   # penalise danger zones
    "battery":  -5.0,   # penalise long trips when battery is low
}

N_CANDIDATES     = 15   # candidate waypoints evaluated per decision
DECISION_INTERVAL = 8   # ticks between utility evaluations
CRITICAL_BATTERY  = 20.0

@dataclass
class DroneState:
    x: float; y: float
    battery: float = 100.0
    victims_found: int = 0
    current_task: str = "initialising"
    target_x: Optional[float] = None
    target_y: Optional[float] = None
    in_danger_zone: bool = False
    returning_home: bool = False


class UtilityDroneAgent:
    """
    Autonomous SAR drone agent.
    Decision-making is purely mathematical — utility function over candidate waypoints.
    No external API calls, no LLM, fully deterministic given a seed.
    """

    def __init__(self, drone_id: int, start_x: float, start_y: float,
                 sar_map: SARMap, blackboard: Blackboard, seed: int = 0):
        self.id     = drone_id
        self.role   = DRONE_ROLES.get(drone_id, "Scout")
        self.color  = ROLE_COLORS[self.role]
        self.speed  = ROLE_SPEEDS[self.role]
        self.state  = DroneState(x=start_x, y=start_y)
        self.map    = sar_map
        self.bb     = blackboard

        self._step_count = 0
        self._rng   = random.Random(drone_id * 137 + seed)
        self._lock  = threading.Lock()
        self._trail: list = []

        # Move toward assigned sector centre at start
        zone = blackboard.get_zone(drone_id)
        if zone:
            cx = (zone.x_min + zone.x_max) / 2
            cy = (zone.y_min + zone.y_max) / 2
            self.state.target_x = cx
            self.state.target_y = cy
            self.state.current_task = f"Moving to sector ({cx:.0f},{cy:.0f})"

    # ── Main tick ──────────────────────────────────────────────────────────

    def step(self):
        with self._lock:
            self._step_count += 1

            # ── Return to hub on critical battery ─────────────────────────
            if self.state.battery <= CRITICAL_BATTERY and not self.state.returning_home:
                self.state.returning_home = True
                hub = self.bb.hub_position if hasattr(self.bb, 'hub_position') else None
                hx = hub[0] if hub else self.map.width / 2
                hy = hub[1] if hub else self.map.height - 2.0
                self.state.target_x, self.state.target_y = hx, hy
                self.state.current_task = f"⚠ Battery {self.state.battery:.0f}% — returning to hub"
                self.bb.post_message(self.id, f"⚠ Critical battery! Returning to base.", "alert")

            # Recharge at hub
            hub_x = self.map.width / 2
            hub_y = self.map.height - 2.0
            dist_hub = math.sqrt((self.state.x - hub_x)**2 + (self.state.y - hub_y)**2)
            if self.state.returning_home and dist_hub < 1.0:
                self.state.battery = 100.0
                self.state.returning_home = False
                self.state.current_task = "🔋 Recharged — resuming patrol"
                self.bb.post_message(self.id, "🔋 Recharged at hub, resuming mission.", "info")
                self._pick_patrol_target()

            # ── Move ──────────────────────────────────────────────────────
            self._move()

            # ── Victim detection ──────────────────────────────────────────
            victim = self.map.check_victim_discovery(self.state.x, self.state.y, self.id, radius=1.8)
            if victim:
                self.state.victims_found += 1
                self.bb.report_victim(victim.to_dict())
                self.bb.post_message(
                    self.id,
                    f"🚨 VICTIM #{victim.id} [{victim.priority.upper()}] at "
                    f"({victim.x:.1f},{victim.y:.1f})",
                    "alert"
                )
                if not self.state.returning_home:
                    self._pick_patrol_target()

            # ── Battery drain ─────────────────────────────────────────────
            self.state.battery = max(0, self.state.battery - 0.03)
            self.state.in_danger_zone = self.map.is_dangerous(self.state.x, self.state.y)

            # ── Blackboard sync ───────────────────────────────────────────
            self.bb.update_drone(
                self.id, self.state.x, self.state.y,
                self.state.battery, self.role,
                self.state.current_task, self.state.victims_found
            )

            # ── Trail ─────────────────────────────────────────────────────
            self._trail.append((self.state.x, self.state.y))
            if len(self._trail) > 40:
                self._trail.pop(0)

            # ── Utility decision every N steps ────────────────────────────
            if self._step_count % DECISION_INTERVAL == 0 and not self.state.returning_home:
                self._utility_decision()

    # ── Movement with wall sliding ─────────────────────────────────────────

    def _move(self):
        if self.state.target_x is None:
            self._pick_patrol_target()
            return

        dx = self.state.target_x - self.state.x
        dy = self.state.target_y - self.state.y
        dist = math.sqrt(dx * dx + dy * dy)

        if dist < 0.3:
            if not self.state.returning_home:
                self._utility_decision()
            return

        step = self.speed
        nx = self.state.x + (dx / dist) * step
        ny = self.state.y + (dy / dist) * step

        if self.map.is_passable(nx, ny):
            # Direct move
            self.state.x = max(0.5, min(self.map.width  - 0.5, nx))
            self.state.y = max(0.5, min(self.map.height - 0.5, ny))
        else:
            # Wall sliding: try moving along each axis independently
            slid = False
            if self.map.is_passable(nx, self.state.y):
                self.state.x = max(0.5, min(self.map.width  - 0.5, nx))
                slid = True
            elif self.map.is_passable(self.state.x, ny):
                self.state.y = max(0.5, min(self.map.height - 0.5, ny))
                slid = True

            if not slid:
                # Last resort: perpendicular escape
                angle = math.atan2(dy, dx) + (math.pi / 2) * self._rng.choice([-1, 1])
                ax = self.state.x + math.cos(angle) * step
                ay = self.state.y + math.sin(angle) * step
                if self.map.is_passable(ax, ay):
                    self.state.x = max(0.5, min(self.map.width  - 0.5, ax))
                    self.state.y = max(0.5, min(self.map.height - 0.5, ay))
                elif not self.state.returning_home:
                    self._pick_patrol_target()

    # ── Utility-Based Decision ─────────────────────────────────────────────

    def _utility_decision(self):
        """
        Evaluate N_CANDIDATES waypoints and move to the one
        with the highest utility score.
        """
        zone = self.bb.get_zone(self.id)
        candidates = []
        for _ in range(N_CANDIDATES):
            if zone:
                cx = self._rng.uniform(zone.x_min + 0.5, zone.x_max - 0.5)
                cy = self._rng.uniform(zone.y_min + 0.5, zone.y_max - 0.5)
            else:
                cx = self._rng.uniform(0.5, self.map.width  - 0.5)
                cy = self._rng.uniform(0.5, self.map.height - 0.5)
            if self.map.is_passable(cx, cy):
                candidates.append((cx, cy))

        if not candidates:
            self._pick_patrol_target()
            return

        best_score, best_pt, best_label = -float("inf"), None, "Patrolling"
        other_positions = [
            (s.x, s.y) for s in self.bb.get_all_drone_statuses() if s.drone_id != self.id
        ]
        unfound = [v for v in (self.map.victims if hasattr(self.map, 'victims') else []) if not v.found]

        for cx, cy in candidates:
            score = 0.0

            # 1. Exploration reward
            explored = self.bb.is_explored(cx, cy) if hasattr(self.bb, 'is_explored') else False
            if not explored:
                score += UTILITY_WEIGHTS["explore"]

            # 2. Victim proximity reward
            if unfound:
                min_vd = min(math.sqrt((cx-v.x)**2+(cy-v.y)**2) for v in unfound)
                if min_vd < 10.0:
                    score += UTILITY_WEIGHTS["victim"] * (10.0 - min_vd) / 10.0

            # 3. Overlap penalty
            if other_positions:
                min_dd = min(math.sqrt((cx-ox)**2+(cy-oy)**2) for ox,oy in other_positions)
                if min_dd < 5.0:
                    score += UTILITY_WEIGHTS["overlap"] * (5.0 - min_dd) / 5.0

            # 4. Danger penalty
            if self.map.is_dangerous(cx, cy):
                score += UTILITY_WEIGHTS["danger"]

            # 5. Battery cost (long trip when low = bad)
            dist_c = math.sqrt((cx - self.state.x)**2 + (cy - self.state.y)**2)
            score += UTILITY_WEIGHTS["battery"] * ((100 - self.state.battery) / 100) * (dist_c / 10.0)

            if score > best_score:
                best_score = score
                best_pt = (cx, cy)
                # Dominant reason for UI readability
                factors = {
                    "Exploring uncovered area":  UTILITY_WEIGHTS["explore"]  if not explored else 0,
                    "Homing on victim signal":   UTILITY_WEIGHTS["victim"]   if unfound and min_vd<10 else 0,
                    "Avoiding drone overlap":    abs(UTILITY_WEIGHTS["overlap"]) if other_positions and min_dd<5 else 0,
                    "Bypassing hazard":          abs(UTILITY_WEIGHTS["danger"]) if self.map.is_dangerous(cx,cy) else 0,
                    "Conserving battery":        abs(UTILITY_WEIGHTS["battery"]) if self.state.battery<40 else 0,
                }
                best_label = f"[Agent U={best_score:.1f}] " + max(factors, key=factors.get)

        if best_pt:
            self.state.target_x, self.state.target_y = best_pt
            self.state.current_task = best_label
            self.bb.log_utility_decision(self.id, best_label, best_score)

    def _pick_patrol_target(self):
        zone = self.bb.get_zone(self.id)
        if zone and not zone.completed:
            x = self._rng.uniform(zone.x_min + 0.5, zone.x_max - 0.5)
            y = self._rng.uniform(zone.y_min + 0.5, zone.y_max - 0.5)
        else:
            x = self._rng.uniform(0.5, self.map.width  - 0.5)
            y = self._rng.uniform(0.5, self.map.height - 0.5)
        self.state.target_x, self.state.target_y = x, y
        self.state.current_task = f"Patrolling → ({x:.1f},{y:.1f})"

    # ── Properties ────────────────────────────────────────────────────────

    @property
    def pos(self) -> Tuple[float, float]:
        return (self.state.x, self.state.y)

    @property
    def battery(self) -> float:
        return self.state.battery

    @property
    def trail(self) -> list:
        return list(self._trail)
