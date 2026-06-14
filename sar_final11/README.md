# SAR Drone Swarm Simulator
**Venture Project (Track V) — Principles of AI-001**

Multi-Agent Search & Rescue simulation powered by **Utility-Based AI agents**.
No LLM, no API key required — pure mathematical decision-making.

---

## How to Run

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Then open http://localhost:8501, press **▶ Start**.

---

## Architecture — Why No Flickering

Standard Streamlit simulations flicker because `st.rerun()` reloads the
entire page every frame. This project solves it with a split architecture:

```
┌─────────────────────────────────────────────────────┐
│  Python / Streamlit process                          │
│                                                      │
│   SwarmSim (simulation)  ──tick()──►  in-memory     │
│         ▲                             state dict     │
│         │                                │           │
│   Flask /control                   Flask /state      │
│   (start/pause/reset)              (JSON, ~12×/sec)  │
└──────────────────┬──────────────────────┬───────────┘
                   │ HTTP                 │ HTTP
┌──────────────────▼──────────────────────▼───────────┐
│  Browser (components.html iframe)                    │
│                                                      │
│   requestAnimationFrame loop — 60 fps                │
│   Canvas 2D renders drones, trails, victims, hub     │
│   Fetches /state every 80ms (non-blocking)           │
│   Page NEVER reloads — zero flicker                  │
└─────────────────────────────────────────────────────┘
```

**Result:** simulation runs in Python, rendering runs in the browser.
The page is loaded exactly once; only the canvas pixels change.

---

## Utility Function

Each drone evaluates **15 candidate waypoints** every 8 ticks and picks
the one with the highest score:

```
U(candidate) =
  +10 × (1 if cell unexplored)          ← exploration reward
  +15 × victim_proximity_score          ← victim signal
  − 8 × overlap_penalty                 ← avoid clustering
  −20 × danger_zone_penalty             ← avoid hazards
  − 5 × battery_cost                    ← save energy on low bat
```

Reference: Russell & Norvig — *AI: A Modern Approach*, Ch. 2 (Utility-Based Agents).

---

## Hub & Battery Management

- Hub sits at centre-bottom of the map (`MAP_W/2, MAP_H-2`)
- Battery drains **0.03% per tick**
- At **≤ 20% battery** the drone interrupts its task, flies straight to hub
- On arrival battery resets to **100%**, drone resumes sector patrol
- A dashed orange line shows the return path on the canvas

---

## Drone Roles

| Role | Speed | Primary behaviour |
|---|---|---|
| Scout | Fast | Aggressive area exploration |
| Rescuer | Medium | Homes on victim signals |
| Relay | Slow | Fills coverage gaps, coordination |

---

## Project Structure

```
streamlit_app.py      ← main entry point (Streamlit + Flask + Canvas)
agents/
  drone_agent.py      ← UtilityDroneAgent (wall-sliding, hub return)
  blackboard.py       ← shared swarm memory (thread-safe)
config/settings.py    ← all tuneable constants
database/storage.py   ← SQLite logger
environment/map.py    ← grid map, victims, obstacles
requirements.txt
```

---

## Real-World Deployment Notes

To run on physical drones, replace `_move()` with MAVLink / ROS 2 GPS
waypoint commands. Victim detection comes from on-board camera + CV model.
Blackboard syncs over mesh radio (LoRa / XBee). The utility function and
role logic remain identical.
