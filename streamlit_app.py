"""
SAR Drone Swarm Simulator
Utility-Based Multi-Agent System — No LLM required

Architecture (no flickering):
  Python (SwarmSim) → Flask /state JSON → Canvas requestAnimationFrame 60fps
"""
import time
import threading
from typing import Optional

import streamlit as st
import streamlit.components.v1 as components
from flask import Flask, jsonify, request
from flask_cors import CORS

from agents.blackboard import Blackboard
from agents.drone_agent import CRITICAL_BATTERY, UTILITY_WEIGHTS, UtilityDroneAgent
from config.settings import HUB_X, HUB_Y, MAP_HEIGHT, MAP_WIDTH, ROLE_COLORS
from database.storage import MissionStorage
from environment.map import SARMap

# ── Page config ─────────────────────────────────────────────────────────────
st.set_page_config(page_title="SAR Drone Swarm", page_icon="🚁",
                   layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Inter:wght@400;500;600&display=swap');
[data-testid="stAppViewContainer"]{background:#07090f;color:#c8d8f0;font-family:'Inter',sans-serif}
[data-testid="stSidebar"]{background:#09111e;border-right:1px solid #152540}
[data-testid="stMetric"]{background:#0d1825;border:1px solid #1a3a60;border-radius:10px;padding:14px 18px!important}
[data-testid="stMetricLabel"]{color:#5a8aaa!important;font-size:10px!important;letter-spacing:.08em;text-transform:uppercase}
[data-testid="stMetricValue"]{color:#e0eeff!important;font-size:22px!important;font-weight:600!important;font-family:'JetBrains Mono',monospace}
h1,h2,h3{color:#4ab4ff!important}
hr{border-color:#152540!important}
.stButton>button{background:#0d1825;border:1px solid #1a3a60;color:#80ccff;border-radius:8px;font-weight:500;transition:all .2s}
.stButton>button:hover{background:#132035;border-color:#4ab4ff}
</style>
""", unsafe_allow_html=True)

# ── Constants imported from backend layers ───────────────────────────────────
MAP_W, MAP_H = MAP_WIDTH, MAP_HEIGHT
WEIGHTS = UTILITY_WEIGHTS
FLASK_PORT = 5123

def _json_ready(value):
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_ready(item) for item in value]
    return value

# ── Simulation ───────────────────────────────────────────────────────────────
class SwarmSim:
    def __init__(self, n_drones:int=4, seed:int=42):
        self.n = n_drones
        self.seed = seed
        self.map = SARMap(width=MAP_W, height=MAP_H, seed=seed)
        self.blackboard = Blackboard(MAP_W, MAP_H)
        self.blackboard.assign_zones(n_drones)
        self.storage = MissionStorage()
        self.step = 0
        self._summary_saved = False
        self._persisted_decisions = 0
        self._persisted_victims = 0
        self._lock=threading.Lock()

        starts = [(1.5 + (MAP_W - 3) * i / max(n_drones - 1, 1), MAP_H - 2.0)
                  for i in range(n_drones)]
        self.drones = []
        for i in range(n_drones):
            sx, sy = starts[i]
            self.drones.append(UtilityDroneAgent(i, sx, sy, self.map, self.blackboard, seed))
        self.blackboard.post_message("CMD", "🚀 Mission started — all drones deploy!", "info")
        self.blackboard.post_message(
            "CMD",
            f"🏠 Hub at ({HUB_X:.0f},{HUB_Y:.0f}) | critical battery: {CRITICAL_BATTERY:.0f}%",
            "info",
        )

    def tick(self):
        with self._lock:
            for drone in self.drones:
                drone.step()
            self.step+=1
            self._persist_new_events()
            if self.complete() and not self._summary_saved:
                summary = self.blackboard.summary()
                self.storage.save_mission_summary(
                    summary["coverage_pct"],
                    summary["found_victims"],
                    summary["total_decisions"],
                    summary["elapsed_sec"],
                )
                self._summary_saved = True

    def _persist_new_events(self):
        # The blackboard keeps only the last 120 decisions, so track new ones
        # by the running total instead of the list length.
        total = self.blackboard.summary()["total_decisions"]
        new_count = min(total - self._persisted_decisions, 120)
        if new_count > 0:
            for decision in self.blackboard.get_recent_decisions(new_count):
                self.storage.save_utility_decision(
                    decision["drone_id"], decision["reason"], decision["score"]
                )
        self._persisted_decisions = total

        victims = self.blackboard.get_found_victims()
        for victim in victims[self._persisted_victims:]:
            self.storage.save_victim_event(
                victim.get("found_by"),
                victim["id"],
                victim["priority"],
                victim["x"],
                victim["y"],
            )
        self._persisted_victims = len(victims)

    def coverage(self): return self.blackboard.coverage_percent()
    def elapsed(self):  return self.blackboard.summary()["elapsed_sec"]
    def complete(self): return self.map.found_victims >= self.map.total_victims

    def get_state(self):
        with self._lock:
            summary = self.blackboard.summary()
            zones = [
                {
                    "xMin": z.x_min,
                    "yMin": z.y_min,
                    "xMax": z.x_max,
                    "yMax": z.y_max,
                }
                for z in (self.blackboard.get_zone(i) for i in range(self.n))
                if z is not None
            ]
            messages = [
                {
                    "from": message.sender_id,
                    "content": message.content,
                    "type": message.message_type,
                    "t": message.timestamp,
                }
                for message in self.blackboard.get_recent_messages(12)
            ]
            return {
                "step":        self.step,
                "coverage":    summary["coverage_pct"],
                "elapsed":     summary["elapsed_sec"],
                "found":       self.map.found_victims,
                "total":       self.map.total_victims,
                "decisions":   summary["total_decisions"],
                "complete":    self.complete(),
                "grid":        self.map.grid.tolist(),
                "explored":    self.blackboard.get_explored_cells(),
                "sectors":     zones,
                "drones": [{
                    "id": drone.id,
                    "x": drone.state.x,
                    "y": drone.state.y,
                    "tx": drone.state.target_x or drone.state.x,
                    "ty": drone.state.target_y or drone.state.y,
                    "battery": round(drone.state.battery, 1),
                    "role": drone.role,
                    "color": ROLE_COLORS[drone.role],
                    "task": drone.state.current_task,
                    "victims_found": drone.state.victims_found,
                    "in_danger": bool(drone.state.in_danger_zone),
                    "returning_home": bool(drone.state.returning_home),
                    "trail": drone.trail[-20:],
                } for drone in self.drones],
                "victims":   [v.to_dict() for v in self.map.victims],
                "messages":  messages,
                "hub":       {"x":HUB_X,"y":HUB_Y},
                "map":       {"w":MAP_W,"h":MAP_H},
            }

# ── Flask API ────────────────────────────────────────────────────────────────
flask_app   = Flask(__name__)
CORS(flask_app)
_sim: Optional[SwarmSim] = None
_running = False
_sim_thread: Optional[threading.Thread] = None

@flask_app.route("/state")
def state():
    if _sim is None:
        return jsonify({"ready":False})
    return jsonify(_json_ready({**_sim.get_state(),"running":_running,"ready":True}))

@flask_app.route("/control", methods=["POST"])
def control():
    global _sim, _running, _sim_thread
    data = request.json or {}
    cmd  = data.get("cmd")
    if cmd=="start":
        n = int(data.get("n_drones",4)); seed=int(data.get("seed",42))
        _sim=SwarmSim(n,seed); _running=True
        def _loop():
            while _running and _sim and not _sim.complete():
                _sim.tick(); time.sleep(0.06)
        _sim_thread=threading.Thread(target=_loop,daemon=True)
        _sim_thread.start()
    elif cmd=="pause": _running=not _running
    elif cmd=="reset":
        _running=False; _sim=None
    return jsonify({"ok":True,"running":_running})

def _start_flask():
    import logging
    log = logging.getLogger("werkzeug"); log.setLevel(logging.ERROR)
    flask_app.run(port=FLASK_PORT, threaded=True, use_reloader=False)

if "flask_started" not in st.session_state:
    t=threading.Thread(target=_start_flask,daemon=True); t.start()
    st.session_state.flask_started=True
    time.sleep(0.4)

# ── Sidebar ──────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## ⚙️ Mission Config")
    n_drones = st.slider("🚁 Drones",2,5,4)
    seed     = st.slider("🗺️ Seed",1,99,42)
    st.markdown("---")
    c1,c2=st.columns(2)
    with c1:
        if st.button("▶ Start",use_container_width=True):
            import requests as req
            req.post(f"http://127.0.0.1:{FLASK_PORT}/control",
                     json={"cmd":"start","n_drones":n_drones,"seed":seed},timeout=2)
    with c2:
        if st.button("⏸ Pause",use_container_width=True):
            import requests as req
            req.post(f"http://127.0.0.1:{FLASK_PORT}/control",json={"cmd":"pause"},timeout=2)
    if st.button("🔄 Reset",use_container_width=True):
        import requests as req
        req.post(f"http://127.0.0.1:{FLASK_PORT}/control",json={"cmd":"reset"},timeout=2)

    st.markdown("---")
    st.markdown("### 🧠 Utility Weights")
    for k,v in WEIGHTS.items():
        col="#3ab4ff" if v>0 else "#ff7070"
        bar=int(abs(v)/20*100)
        st.markdown(f"""<div style="display:flex;align-items:center;gap:8px;font-family:monospace;font-size:11px;margin:3px 0">
        <span style="width:68px;color:#5a8aaa">{k}</span>
        <div style="height:6px;width:{bar}px;background:{col};border-radius:3px"></div>
        <span style="color:#a0c0e0">{v:+.0f}</span></div>""",unsafe_allow_html=True)

    st.markdown("---")
    st.markdown(f"""### 📖 Legend
<div style="font-size:11px;font-family:monospace;line-height:2.1">
<span style="color:#ffd060">◆</span> Victim (missing)<br>
<span style="color:#50ff8c">✚</span> Victim (rescued)<br>
<span style="color:#3ab4ff">●</span> Scout &nbsp;
<span style="color:#ffa030">●</span> Rescuer &nbsp;
<span style="color:#80dd50">●</span> Relay<br>
<span style="color:#30ff80">▭</span> Hub / Base<br>
<span style="color:#ffaa00">---</span> Return-to-hub path<br>
<span style="color:#ff4433">⬡</span> Danger zone
</div>""",unsafe_allow_html=True)

# ── Main: Canvas iframe ──────────────────────────────────────────────────────
st.markdown("# 🚁 SAR Drone Swarm Simulator")
st.markdown("**Utility-Based Multi-Agent System** — Search & Rescue — smooth 60fps canvas rendering")
st.markdown("---")

CANVAS_HTML = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ background:#07090f; color:#c8d8f0; font-family:'JetBrains Mono',monospace;
        display:flex; gap:0; height:100vh; overflow:hidden; }}
#left {{ flex:1; display:flex; flex-direction:column; }}
#canvasWrap {{ flex:1; display:flex; align-items:center; justify-content:center;
               background:#07090f; padding:6px; }}
canvas {{ border-radius:8px; border:1px solid #152540; image-rendering:pixelated; }}
#metrics {{ display:flex; gap:8px; padding:6px 8px; background:#09111e;
            border-bottom:1px solid #152540; flex-wrap:wrap; }}
.metric {{ background:#0d1825; border:1px solid #1a3a60; border-radius:8px;
           padding:6px 12px; min-width:90px; }}
.metric .label {{ font-size:9px; color:#5a8aaa; text-transform:uppercase; letter-spacing:.08em; }}
.metric .value {{ font-size:18px; font-weight:600; color:#e0eeff; }}
#right {{ width:240px; background:#09111e; border-left:1px solid #152540;
          display:flex; flex-direction:column; overflow:hidden; }}
#dronePanel {{ flex:1; overflow-y:auto; padding:8px; }}
.dcard {{ border-radius:8px; padding:8px 10px; margin-bottom:7px;
          font-size:10.5px; line-height:1.7; border:1px solid #1a3a60; }}
#logPanel {{ height:180px; border-top:1px solid #152540; overflow-y:auto;
             padding:8px; font-size:10px; line-height:1.7; }}
.log-alert {{ color:#ff7070; }} .log-info {{ color:#70cc99; }}
#status {{ text-align:center; padding:4px; font-size:10px; color:#3a6a8a;
           background:#07090f; border-top:1px solid #0d1825; }}
</style>
</head>
<body>
<div id="left">
  <div id="metrics">
    <div class="metric"><div class="label">Victims Found</div><div class="value" id="mFound">—</div></div>
    <div class="metric"><div class="label">Coverage</div><div class="value" id="mCov">—</div></div>
    <div class="metric"><div class="label">Elapsed</div><div class="value" id="mTime">—</div></div>
    <div class="metric"><div class="label">AI Decisions</div><div class="value" id="mDec">—</div></div>
    <div class="metric"><div class="label">Step</div><div class="value" id="mStep">—</div></div>
  </div>
  <div id="canvasWrap"><canvas id="c"></canvas></div>
  <div id="status">🟢 Live — 60fps canvas rendering — no page reload</div>
</div>
<div id="right">
  <div style="padding:8px 10px;font-size:11px;font-weight:600;color:#4ab4ff;
              border-bottom:1px solid #152540">🚁 Drone Status</div>
  <div id="dronePanel"></div>
  <div style="padding:6px 10px;font-size:10px;font-weight:600;color:#4ab4ff;
              border-top:1px solid #152540;border-bottom:1px solid #152540">📡 Radio Log</div>
  <div id="logPanel"></div>
</div>

<script>
const PORT = {FLASK_PORT};
const API  = `http://127.0.0.1:${{PORT}}`;
const CELL = 14;
let state  = null;
let exploredSet = new Set();

const canvas = document.getElementById('c');
const ctx    = canvas.getContext('2d');
let W=0, H=0;

function initCanvas(mapW, mapH) {{
  W = mapW * CELL; H = mapH * CELL;
  canvas.width = W; canvas.height = H;
}}

// ── Pre-render static layer (grid) once ──────────────────────────────────
let staticCanvas = null;
function buildStaticLayer(grid) {{
  staticCanvas = document.createElement('canvas');
  staticCanvas.width = W; staticCanvas.height = H;
  const sc = staticCanvas.getContext('2d');
  const rows = grid.length, cols = grid[0].length;
  for (let r=0; r<rows; r++) {{
    for (let c=0; c<cols; c++) {{
      const v = grid[r][c];
      sc.fillStyle = v===1 ? '#1a2535' : v===2 ? '#2a0f06' : '#0a1520';
      sc.fillRect(c*CELL, r*CELL, CELL-0.5, CELL-0.5);
    }}
  }}
  // Danger zone labels
  const dangers = [{{"x":18,"y":18,"w":4,"h":3}},{{"x":6,"y":8,"w":3,"h":3}}];
  sc.fillStyle='#ff6633'; sc.font='bold 9px monospace'; sc.textAlign='center';
  for (const d of dangers) {{
    sc.fillText('⚠ DANGER', (d.x+d.w/2)*CELL, (d.y+d.h/2)*CELL+3);
  }}
  // Sector lines (drawn once)
  sc.strokeStyle='rgba(100,160,255,0.12)'; sc.lineWidth=0.5; sc.setLineDash([3,5]);
  (state?.sectors||[]).forEach(z=>{{
    sc.strokeRect(z.xMin*CELL,z.yMin*CELL,(z.xMax-z.xMin)*CELL,(z.yMax-z.yMin)*CELL);
  }});
  sc.setLineDash([]);
}}

// ── Explored overlay — incremental ───────────────────────────────────────
let exploredCanvas = null;
function ensureExploredCanvas() {{
  if (!exploredCanvas) {{
    exploredCanvas = document.createElement('canvas');
    exploredCanvas.width=W; exploredCanvas.height=H;
  }}
}}
function paintExplored(cells) {{
  ensureExploredCanvas();
  const ec = exploredCanvas.getContext('2d');
  ec.fillStyle='rgba(13,40,70,0.55)';
  for (const [cx,cy] of cells) {{
    const key=`${{cx}},${{cy}}`;
    if (!exploredSet.has(key)) {{
      exploredSet.add(key);
      ec.fillRect(cx*CELL, cy*CELL, CELL-0.5, CELL-0.5);
    }}
  }}
}}

function draw(s) {{
  if (!staticCanvas) buildStaticLayer(s.grid);

  // Paint explored cells (incremental)
  paintExplored(s.explored);

  // Composite: static + explored
  ctx.clearRect(0,0,W,H);
  ctx.drawImage(staticCanvas,0,0);
  if (exploredCanvas) ctx.drawImage(exploredCanvas,0,0);

  // Hub
  const hx=s.hub.x*CELL, hy=s.hub.y*CELL;
  ctx.save();
  ctx.strokeStyle='#30ff80'; ctx.lineWidth=1.5;
  ctx.strokeRect(hx-18,hy-10,36,20);
  ctx.fillStyle='rgba(0,80,30,0.3)'; ctx.fillRect(hx-18,hy-10,36,20);
  ctx.fillStyle='#30ff80'; ctx.font='bold 9px monospace'; ctx.textAlign='center';
  ctx.fillText('🏠 HUB',hx,hy+4);
  ctx.restore();

  // Victims
  for (const v of s.victims) {{
    const vx=v.x*CELL, vy=v.y*CELL;
    if (v.found) {{
      ctx.strokeStyle='#50ff8c'; ctx.lineWidth=2;
      ctx.beginPath(); ctx.moveTo(vx-5,vy); ctx.lineTo(vx+5,vy); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(vx,vy-5); ctx.lineTo(vx,vy+5); ctx.stroke();
      ctx.beginPath(); ctx.arc(vx,vy,5,0,Math.PI*2);
      ctx.strokeStyle='#50ff8c'; ctx.lineWidth=1; ctx.stroke();
    }} else {{
      const sz = v.priority==='high'?7 : v.priority==='medium'?5.5:4.5;
      ctx.fillStyle = v.priority==='high'?'#ff5050': v.priority==='medium'?'#ffd060':'#80c0ff';
      ctx.beginPath();
      ctx.moveTo(vx,vy-sz); ctx.lineTo(vx+sz,vy); ctx.lineTo(vx,vy+sz); ctx.lineTo(vx-sz,vy);
      ctx.closePath(); ctx.fill();
      ctx.strokeStyle='rgba(255,255,255,0.3)'; ctx.lineWidth=0.5; ctx.stroke();
    }}
  }}

  // Drone trails + drones
  for (const d of s.drones) {{
    // Trail
    if (d.trail.length>1) {{
      for (let i=1;i<d.trail.length;i++) {{
        const alpha=i/d.trail.length*0.5;
        ctx.strokeStyle=d.color; ctx.lineWidth=1.2; ctx.globalAlpha=alpha;
        ctx.beginPath();
        ctx.moveTo(d.trail[i-1][0]*CELL,d.trail[i-1][1]*CELL);
        ctx.lineTo(d.trail[i][0]*CELL,d.trail[i][1]*CELL);
        ctx.stroke();
      }}
      ctx.globalAlpha=1;
    }}

    const dx=d.x*CELL, dy=d.y*CELL;

    // Return-to-hub dashed line
    if (d.returning_home) {{
      ctx.save(); ctx.strokeStyle='#ffaa00'; ctx.lineWidth=1;
      ctx.setLineDash([4,5]); ctx.globalAlpha=0.6;
      ctx.beginPath(); ctx.moveTo(dx,dy); ctx.lineTo(hx,hy); ctx.stroke();
      ctx.restore();
    }}

    // Target line
    ctx.save(); ctx.strokeStyle=d.color; ctx.lineWidth=0.7;
    ctx.setLineDash([2,6]); ctx.globalAlpha=0.3;
    ctx.beginPath(); ctx.moveTo(dx,dy); ctx.lineTo(d.tx*CELL,d.ty*CELL); ctx.stroke();
    ctx.restore();

    // Glow
    ctx.save();
    const grad=ctx.createRadialGradient(dx,dy,0,dx,dy,14);
    grad.addColorStop(0,d.color+'55'); grad.addColorStop(1,'transparent');
    ctx.fillStyle=grad; ctx.beginPath(); ctx.arc(dx,dy,14,0,Math.PI*2); ctx.fill();
    ctx.restore();

    // Body
    ctx.beginPath(); ctx.arc(dx,dy,5.5,0,Math.PI*2);
    ctx.fillStyle=d.color; ctx.fill();

    // Danger ring
    if (d.in_danger) {{
      ctx.beginPath(); ctx.arc(dx,dy,9,0,Math.PI*2);
      ctx.strokeStyle='#ff4433'; ctx.lineWidth=1.5; ctx.stroke();
    }}
    // Return ring
    if (d.returning_home) {{
      ctx.save(); ctx.setLineDash([2,3]);
      ctx.beginPath(); ctx.arc(dx,dy,9,0,Math.PI*2);
      ctx.strokeStyle='#ffaa00'; ctx.lineWidth=1.5; ctx.stroke();
      ctx.restore();
    }}

    // Rotors (4 dots)
    for (let a=0;a<4;a++) {{
      const ang=Math.PI/4+a*Math.PI/2;
      ctx.beginPath(); ctx.arc(dx+Math.cos(ang)*6,dy+Math.sin(ang)*6,1.5,0,Math.PI*2);
      ctx.fillStyle='rgba(200,220,255,0.7)'; ctx.fill();
    }}

    // Label
    ctx.fillStyle='#c0d8f0'; ctx.font='bold 8px monospace'; ctx.textAlign='center';
    ctx.fillText(`D${{d.id}}`,dx,dy-13);

    // Battery bar
    const bw=12*d.battery/100;
    ctx.fillStyle='#1a2a40'; ctx.fillRect(dx-6,dy+8,12,3);
    ctx.fillStyle=d.battery>CRITICAL_BAT+5?'#50ff8c':d.battery>10?'#ffaa00':'#ff4444';
    ctx.fillRect(dx-6,dy+8,bw,3);
  }}

  ctx.textAlign='left';
}}

const CRITICAL_BAT = {CRITICAL_BATTERY};

// ── Update HUD panels ─────────────────────────────────────────────────────
function updateHUD(s) {{
  document.getElementById('mFound').textContent=`${{s.found}}/${{s.total}}`;
  document.getElementById('mCov').textContent=`${{s.coverage}}%`;
  document.getElementById('mTime').textContent=`${{s.elapsed}}s`;
  document.getElementById('mDec').textContent=s.decisions;
  document.getElementById('mStep').textContent=s.step;

  // Drone cards
  const dp=document.getElementById('dronePanel');
  const roleColors={{"Scout":"#3ab4ff","Rescuer":"#ffa030","Relay":"#80dd50"}};
  dp.innerHTML=s.drones.map(d=>{{
    const col=roleColors[d.role]||'#aaa';
    const bc=d.battery>CRITICAL_BAT+5?'#50ff8c':d.battery>10?'#ffaa00':'#ff4444';
    const status=d.returning_home?'🔴 RETURNING':d.in_danger?'⚠ DANGER':'✓ OK';
    const task=d.task.length>38?d.task.slice(0,38)+'…':d.task;
    return `<div class="dcard" style="border-left:3px solid ${{col}}">
      <span style="color:${{col}};font-weight:600">Drone-${{d.id}}</span>
      <span style="color:#5a8aaa"> [${{d.role}}]</span> ${{status}}<br>
      <span style="color:#7a9abc">Bat</span> <span style="color:${{bc}}">${{d.battery}}%</span>
      <span style="color:#7a9abc"> ✦</span> ${{d.victims_found}}<br>
      <span style="color:#90aacc;font-size:9.5px">${{task}}</span>
    </div>`;
  }}).join('');

  // Log
  const lp=document.getElementById('logPanel');
  const msgs=[...(s.messages||[])].reverse().slice(0,12);
  lp.innerHTML=msgs.map(m=>{{
    const t=new Date(m.t*1000).toLocaleTimeString();
    const cls=m.type==='alert'?'log-alert':'log-info';
    return `<div class="${{cls}}">[S${{m.from}}] ${{m.content}}</div>`;
  }}).join('');
}}

// ── Main loop ─────────────────────────────────────────────────────────────
let lastFetch=0;
function loop(ts) {{
  requestAnimationFrame(loop);
  if (ts-lastFetch > 80) {{   // fetch state ~12x/sec
    lastFetch=ts;
    fetch(`${{API}}/state`)
      .then(r=>r.json())
      .then(s=>{{
        if (!s.ready) return;
        if (!staticCanvas) {{
          initCanvas(s.map.w, s.map.h);
          exploredSet=new Set();
          exploredCanvas=null;
        }}
        state=s;
        updateHUD(s);
        if (s.complete) {{
          document.getElementById('status').textContent='🎯 MISSION COMPLETE — All victims rescued!';
          document.getElementById('status').style.color='#50ff8c';
        }}
      }}).catch(()=>{{}});
  }}
  if (state) draw(state);
}}
requestAnimationFrame(loop);
</script>
</body>
</html>"""

components.html(CANVAS_HTML, height=720, scrolling=False)
