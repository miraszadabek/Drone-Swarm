# ── SAR Drone Swarm — Configuration ────────────────────────────────────────
# Utility-Based Multi-Agent System
# No API key or LLM required.

# Map
MAP_WIDTH  = 44
MAP_HEIGHT = 33

# Hub — drones return here when battery is critical
HUB_X = MAP_WIDTH  / 2
HUB_Y = MAP_HEIGHT - 2.0

# Battery
BATTERY_DRAIN     = 0.03     # % per tick
CRITICAL_BATTERY  = 20.0     # % — triggers return-to-hub

# Utility decision interval (ticks)
DECISION_INTERVAL = 8

# Victim detection radius (grid units)
VICTIM_RADIUS = 1.8

# Utility weights (adjust to change swarm behaviour)
UTILITY_WEIGHTS = {
    "explore":  10.0,
    "victim":   15.0,
    "overlap":  -8.0,
    "danger":  -20.0,
    "battery":  -5.0,
}

# Drone roles
DRONE_ROLES  = {0:"Scout", 1:"Rescuer", 2:"Relay", 3:"Scout", 4:"Rescuer"}
ROLE_SPEEDS  = {"Scout":0.18, "Rescuer":0.10, "Relay":0.07}
ROLE_COLORS  = {"Scout":"#3ab4ff", "Rescuer":"#ffa030", "Relay":"#80dd50"}

# SQLite log path
import os
DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "database", "mission_logs.db")
