"""Rigid-body physics with MuJoCo: things fall, collide, bounce, slide, roll and topple.

Units are SI: metres, kilograms, seconds. Every object keeps its real mass and inertia.
"""
import json
import math
from xml.sax.saxutils import quoteattr

import mujoco
import numpy as np
from stl import read_stl

STEP = 0.0005


def vec(v, n, default):
    out = [float(x) for x in (v if isinstance(v, (list, tuple)) else default if v is None else [v] * n)]
    if len(out) != n or not all(map(math.isfinite, out)):
        raise SystemExit(f"Expected {n} numbers, got {v}.")
    return out


def nums(v):
    return '"' + " ".join(f"{x:.9g}" for x in v) + '"'


def contact(bounce):
    """Turn a bounce factor (0 to 1: speed after / speed before) into spring and damper settings."""
    e = min(max(float(bounce), 0.01), 0.98)
    z = -math.log(e) / math.hypot(math.pi, math.log(e))
    return f'solref="{1 / (900 * z):.6g} {z:.6g}" solimp="0.99 0.99 0.001"'


def build(objects, gravity, air, project):
    assets, bodies, shown = [], [], []
    for i, o in enumerate(objects):
        kind, size = o.get("shape", "box"), o.get("size")
        look = {"name": str(o.get("name") or f"{kind} {i + 1}"), "shape": kind, "color": o.get("color")}
        if kind == "sphere":
            look["size"] = vec(size, 1, [0.1])[:1]
            geom = f'type="sphere" size={nums(look["size"])}'
        elif kind == "cylinder":
            look["size"] = vec(size, 2, [0.1, 0.2])
            geom = f'type="cylinder" size={nums([look["size"][0], look["size"][1] / 2])}'
        elif kind == "box":
            look["size"] = vec(size, 3, [0.2, 0.2, 0.2])
            geom = f'type="box" size={nums([s / 2 for s in look["size"]])}'
        elif kind == "mesh":
            path = (project / str(o.get("file", ""))).resolve()
            if project not in path.parents or not path.is_file():
                raise SystemExit(f"No such STL file in the project: {o.get('file')}")
            pts = read_stl(path).reshape(-1, 3) / 1000             # STL is in mm
            mid = (pts.min(0) + pts.max(0)) / 2
            pts, faces = np.unique(np.round(pts - mid, 7), axis=0, return_inverse=True)
            assets.append(f'<mesh name="m{i}" vertex={nums(pts.ravel())} face="'
                          f'{" ".join(map(str, faces.ravel()))}" inertia="exact"/>')
            geom = f'type="mesh" mesh="m{i}"'
            look.update(file=str(o["file"]), middle=(mid * 1000).tolist(),
                        size=(pts.max(0) - pts.min(0)).tolist())
        else:
            raise SystemExit(f"Unknown shape {kind}: use box, sphere, cylinder or mesh.")
        if min(look["size"]) <= 0:
            raise SystemExit(f"{look['name']} has a size of zero or less.")
        weight = f'mass="{float(o["mass"]):.9g}"' if o.get("mass") else \
            f'density="{float(o.get("density") or density(o)):.9g}"'
        fr = float(o.get("friction", 0.5))
        extra = f'{contact(o["bounce"])} priority="1"' if o.get("bounce") is not None else contact(0.1)
        look["fixed"] = o.get("fixed") is True
        # Euler angles in degrees, turned about the fixed x, then y, then z axis.
        q = np.array([1.0, 0, 0, 0])
        for axis, deg in enumerate(vec(o.get("rotation"), 3, [0, 0, 0])):
            turn, new = np.zeros(4), np.zeros(4)
            mujoco.mju_axisAngle2Quat(turn, np.eye(3)[axis], math.radians(deg))
            mujoco.mju_mulQuat(new, turn, q)
            q = new
        bodies.append(f'<body name={quoteattr(f"b{i}")} pos={nums(vec(o.get("position"), 3, [0, 0, 1]))} '
                      f'quat={nums(q)}>{"" if look["fixed"] else "<freejoint/>"}'
                      f'<geom {geom} {weight} friction="{fr:.6g} 0.002 0.0001" {extra}/></body>')
        shown.append(look)
    xml = f'''<mujoco><option timestep="{STEP}" gravity="0 0 {-gravity:.9g}" integrator="Euler"
      cone="elliptic" impratio="10" density="{1.2 if air else 0}" viscosity="{1.8e-5 if air else 0}"/>
      <asset>{"".join(assets)}</asset><worldbody>
      <geom name="floor" type="plane" size="50 50 0.1" friction="0.5 0.002 0.0001" {contact(0.1)}/>
      {"".join(bodies)}</worldbody></mujoco>'''
    return mujoco.MjModel.from_xml_string(xml), shown


MATERIALS = {"steel": 7850, "iron": 7870, "aluminium": 2700, "aluminum": 2700, "copper": 8960, "lead": 11340,
             "gold": 19300, "stone": 2600, "concrete": 2400, "glass": 2500, "wood": 600, "plastic": 1200,
             "rubber": 1100, "ice": 917, "cork": 200}


def density(o):
    name = str(o.get("material") or "").strip().lower()
    if name and name not in MATERIALS:
        raise SystemExit(f"Unknown material {name}. Use one of {', '.join(MATERIALS)}, or give density in kg/m3.")
    return MATERIALS.get(name, 1000)


def describe(look):
    """The size in words, so that a mix-up of cm and m gets noticed."""
    s = [f"{v:.3g}" for v in look["size"]]
    return {"sphere": f"ball with radius {s[0]} m",
            "cylinder": f"cylinder with radius {s[0]} m and height {s[-1]} m"}.get(look["shape"], " x ".join(s) + " m")


def volume(look):
    s = look["size"]
    return {"sphere": 4 / 3 * np.pi * s[0] ** 3, "cylinder": np.pi * s[0] ** 2 * s[-1]}.get(look["shape"], np.prod(s))


def run(req, project):
    objects = req["objects"]
    if isinstance(objects, str):
        objects = json.loads(objects)
    if not isinstance(objects, list) or not objects or not all(isinstance(o, dict) for o in objects):
        raise SystemExit("objects must be a list with at least one object.")
    if len(objects) > 200:
        raise SystemExit("At most 200 objects.")
    gravity, seconds = float(req.get("gravity", 9.81)), min(max(float(req.get("seconds", 5)), 0.1), 60)
    m, shown = build(objects, gravity, req.get("air") is True, project)
    d = mujoco.MjData(m)
    n = len(objects)
    adr = [m.jnt_dofadr[m.body_jntadr[i + 1]] if m.body_jntnum[i + 1] else -1 for i in range(n)]
    for i, o in enumerate(objects):
        if adr[i] >= 0:
            d.qvel[adr[i]:adr[i] + 3] = vec(o.get("velocity"), 3, [0, 0, 0])
            mujoco.mj_forward(m, d)
            spin = np.radians(vec(o.get("spin"), 3, [0, 0, 0]))
            d.qvel[adr[i] + 3:adr[i] + 6] = d.xmat[i + 1].reshape(3, 3).T @ spin
    mujoco.mj_forward(m, d)
    start, up0 = d.xpos[1:].copy(), d.xmat[1:].reshape(-1, 3, 3).copy()
    hit, top, fastest = [None] * n, start[:, 2].copy(), np.zeros(n)
    moving, frames, every = np.zeros(n), [], max(round(1 / 30 / STEP), 1)
    for k in range(int(seconds / STEP) + 1):
        if k % every == 0:
            frames.append([[round(float(x), 5) for x in (*d.xpos[i + 1], *d.xquat[i + 1])] for i in range(n)])
        before = d.qvel.copy()
        mujoco.mj_step(m, d)
        if not np.isfinite(d.qpos).all() or d.warning[mujoco.mjtWarning.mjWARN_BADQACC].number:
            raise SystemExit("The simulation became unstable. Check for overlapping objects or extreme values.")
        for c in range(d.ncon):
            for g in (d.contact.geom1[c], d.contact.geom2[c]):
                i = m.geom_bodyid[g] - 1
                if i >= 0 and hit[i] is None and adr[i] >= 0:
                    hit[i] = (d.time, float(np.linalg.norm(before[adr[i]:adr[i] + 3])))
        for i in range(n):
            if adr[i] >= 0:
                v = float(np.linalg.norm(d.qvel[adr[i]:adr[i] + 3]))
                fastest[i], top[i] = max(fastest[i], v), max(top[i], d.xpos[i + 1][2])
                if v > 0.01 or np.linalg.norm(d.qvel[adr[i] + 3:adr[i] + 6]) > 0.05:
                    moving[i] = d.time
    folder = project / "simulations"
    folder.mkdir(exist_ok=True)
    (folder / f"{req['name']}.sim.json").write_text(json.dumps(
        {"fps": 1 / (every * STEP), "gravity": gravity, "objects": shown, "frames": frames}), "utf-8")
    print(f"Saved simulations/{req['name']}.sim.json. Simulated {seconds:g} s, gravity {gravity:g} m/s2, "
          f"{'with' if req.get('air') is True else 'without'} air resistance. Positions are of the middle.")
    fmt = lambda p: "(" + ", ".join(f"{x + 0:.3f}" for x in np.round(p, 3)) + ")"
    for i, look in enumerate(shown):
        if look["fixed"]:
            print(f"- {look['name']}: fixed.")
            continue
        now = d.xmat[i + 1].reshape(3, 3)
        tilt = math.degrees(math.acos(max(min(float(up0[i][:, 2] @ now[:, 2]), 1), -1)))
        mass, about = m.body_mass[i + 1], describe(look)
        line = f"- {look['name']} ({about}, {mass:.3g} kg): {fmt(start[i])} to {fmt(d.xpos[i + 1])} m"
        line += f", highest {top[i]:.3f} m, top speed {fastest[i]:.2f} m/s"
        if hit[i]:
            line += f", first contact at {hit[i][0]:.3f} s at {hit[i][1]:.2f} m/s"
        line += ", still moving at the end" if moving[i] > seconds - 0.05 else f", at rest from {moving[i]:.2f} s"
        if look["shape"] != "sphere":
            line += f", ended {tilt:.0f} degrees from its starting position{' (fell over)' if tilt > 45 else ''}"
        print(line + ".")
        if look["shape"] != "mesh" and not 5 < mass / volume(look) < 23000:
            print(f"  WARNING: that is {mass / volume(look):.3g} kg/m3, which no solid material has. "
                  "Check the size (metres, not cm) and the mass, and run it again.")
    if any(l["shape"] == "mesh" for l in shown):
        print("Note: STL shapes collide by their outer hull, so hollows such as a cup's inside count as filled.")
