"""Creates landscapes: raw terrain, shaped by simulated rain and rivers, then covered with plants.

A world is a folder with world.json (settings), height.bin (metres), wet.bin (where water ran)
and plants.bin (x, y, z, scale, turn, kind). The viewer, the renderer and world.glb all use it.
"""
import json
import math

import numpy as np

N = 513
# relief = height as a share of the width; ridge = sharpness; the rest shapes the look.
LANDSCAPES = {
    "mountains": dict(relief=.30, ridge=.9, power=1.5, rain=1.0, sea=.02, trees=.55, snow=.62, ground="grass"),
    "snow": dict(relief=.26, ridge=.8, power=1.4, rain=.8, sea=.02, trees=.35, snow=-1, ground="grass"),
    "hills": dict(relief=.09, ridge=.1, power=1.2, rain=.7, sea=.05, trees=.45, snow=9, ground="grass"),
    "forest": dict(relief=.10, ridge=.3, power=1.1, rain=.9, sea=.06, trees=1.0, snow=9, ground="grass"),
    "coast": dict(relief=.12, ridge=.4, power=1.2, rain=.8, sea=.34, trees=.5, snow=9, ground="grass"),
    "island": dict(relief=.16, ridge=.6, power=1.2, rain=1.0, sea=.22, trees=.7, snow=9, ground="grass"),
    "desert": dict(relief=.07, ridge=.0, power=1.3, rain=.05, sea=-1, trees=.0, snow=9, ground="sand"),
    "canyon": dict(relief=.16, ridge=.2, power=1.0, rain=1.0, sea=.03, trees=.06, snow=9, ground="red"),
}
WEATHER = {"clear": .06, "hazy": .25, "cloudy": .18, "foggy": 1.0}


def noise(rng, n, cells):
    """Smooth gradient noise with about this many cells across, turned so no grid shows."""
    size = 2 * cells + 4
    a, turn = rng.uniform(0, 2 * np.pi, (size, size)), rng.uniform(0, 2 * np.pi)
    gx, gy = np.cos(a), np.sin(a)
    t = np.linspace(-.5, .5, n) * cells
    v, u = np.meshgrid(t, t, indexing="ij")
    x = u * math.cos(turn) - v * math.sin(turn) + size / 2 + rng.uniform()
    y = u * math.sin(turn) + v * math.cos(turn) + size / 2 + rng.uniform()
    i, j = x.astype(int), y.astype(int)
    fx, fy = x - i, y - j
    sx, sy = (f * f * f * (f * (f * 6 - 15) + 10) for f in (fx, fy))
    dot = lambda dy, dx: gx[(j + dy) % size, (i + dx) % size] * (fx - dx) + \
        gy[(j + dy) % size, (i + dx) % size] * (fy - dy)
    top = dot(0, 0) * (1 - sx) + dot(0, 1) * sx
    return (top * (1 - sy) + (dot(1, 0) * (1 - sx) + dot(1, 1) * sx) * sy) * 1.5


def layered(rng, n, cells, octaves, ridge=0.0, gain=.5):
    total, amp, weight = np.zeros((n, n)), 1.0, 1.0
    for o in range(octaves):
        if cells * 2 ** o > n // 2:
            break
        v = noise(rng, n, cells * 2 ** o)
        sharp = (1 - np.abs(v) * 1.6) ** 2 - .55
        total += amp * weight * (v * (1 - ridge) + sharp * ridge)
        weight = np.clip(total + .6, .15, 1) if ridge else 1.0
        amp *= gain
    return total


def sample(field, x, y):
    x, y = np.clip(x, 0, N - 1.001), np.clip(y, 0, N - 1.001)
    i, j = x.astype(int), y.astype(int)
    u, v = x - i, y - j
    return (field[j, i] * (1 - u) + field[j, i + 1] * u) * (1 - v) + \
        (field[j + 1, i] * (1 - u) + field[j + 1, i + 1] * u) * v


def erode(rng, h, drops):
    """Rain: many water drops run downhill at once, taking soil from steep parts and leaving it
    where they slow down. This makes gullies, valleys and fans. h is in grid cells."""
    wet, batch = np.zeros_like(h), 6000
    for _ in range(max(drops // batch, 0)):
        x, y = rng.uniform(1, N - 2, batch), rng.uniform(1, N - 2, batch)
        dx, dy, soil = np.zeros(batch), np.zeros(batch), np.zeros(batch)
        speed, water, alive = np.ones(batch), np.ones(batch), np.ones(batch, bool)
        change = np.zeros_like(h)
        for _ in range(64):
            i, j = x.astype(int), y.astype(int)
            u, v = x - i, y - j
            a, b, c, d = h[j, i], h[j, i + 1], h[j + 1, i], h[j + 1, i + 1]
            gx, gy = (b - a) * (1 - v) + (d - c) * v, (c - a) * (1 - u) + (d - b) * u
            here = (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v
            dx, dy = dx * .08 - gx * .92, dy * .08 - gy * .92
            size = np.hypot(dx, dy) + 1e-9
            dx, dy = dx / size, dy / size
            nx, ny = x + dx, y + dy
            alive &= (nx > 1) & (ny > 1) & (nx < N - 2) & (ny < N - 2) & (size > 1e-7)
            if not alive.any():
                break
            fall = sample(h, nx, ny) - here
            carry = np.maximum(-fall, .01) * speed * water * 5
            drop = np.where(fall > 0, np.minimum(fall, soil), np.where(soil > carry, (soil - carry) * .3, 0))
            take = np.where((fall <= 0) & (soil <= carry), np.minimum((carry - soil) * .25, -fall), 0)
            move = (drop - take) * alive
            soil -= move
            for jj, ii, w in ((j, i, (1 - u) * (1 - v)), (j, i + 1, u * (1 - v)),
                              (j + 1, i, (1 - u) * v), (j + 1, i + 1, u * v)):
                np.add.at(change, (jj, ii), move * w)
            np.add.at(wet, (j, i), alive * water)
            speed = np.sqrt(np.maximum(speed * speed - fall * 4, 0))
            water *= .985
            x, y = np.where(alive, nx, x), np.where(alive, ny, y)
        h += smooth(np.clip(change, -.6, .6), 1) * .9
    return h, smooth(wet, 1)


def smooth(a, times):
    for _ in range(times):
        p = np.pad(a, 1, "edge")
        a = (p[1:-1, 1:-1] * 4 + (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) * 2
             + p[:-2, :-2] + p[:-2, 2:] + p[2:, :-2] + p[2:, 2:]) / 16
    return a


def slump(h, steep, times):
    """Loose rock slides until no slope is steeper than it can hold. Slopes are per cell."""
    for _ in range(times):
        for axis in (0, 1):
            d = np.diff(h, axis=axis)
            m = np.sign(d) * np.maximum(np.abs(d) - steep, 0) * .25
            pad = [(0, 0), (0, 0)]
            pad[axis] = (0, 1)
            up = np.pad(m, pad)
            pad[axis] = (1, 0)
            h = h + up - np.pad(m, pad)
    return h


def terrain(kind, seed, width):
    rng, look = np.random.default_rng(seed), LANDSCAPES[kind]
    t = np.linspace(-1, 1, N)
    x, y = np.meshgrid(t, t)
    if kind == "desert":
        # Dunes: long asymmetric waves, bent and broken up by noise.
        bend = layered(rng, N, 2, 4) * 1.6
        phase = (x * 5.5 + y * 1.5 + bend) % 1
        dune = np.where(phase < .72, (phase / .72) ** 1.4, ((1 - phase) / .28) ** .9)
        h = dune * (.45 + .55 * np.clip(layered(rng, N, 2, 3) + .6, 0, 1)) + layered(rng, N, 2, 3) * .6
    else:
        h = layered(rng, N, 3, 8, look["ridge"])
        h += layered(rng, N, 1, 2) * .5
    h = (h - h.min()) / np.ptp(h)
    if kind == "island":
        shape = 1.15 - np.hypot(x, y) * 1.25 + layered(rng, N, 3, 4) * .35
        h = h * .75 * np.clip(shape * 1.4, 0, 1) + np.clip(shape, -.2, 1) * .35
    elif kind == "coast":
        h = h * .65 + np.clip(y * .5 + layered(rng, N, 2, 4) * .4, -.45, .45)
    elif kind == "canyon":
        river = np.abs(y + layered(rng, N, 2, 4) * .55)
        cut = np.clip((river - .05) * 2.6, 0, 1)
        steps = cut * 5
        cut = (np.floor(steps) + np.clip((steps % 1) * 3.5 - 2.5, 0, 1)) / 5 * .8 + cut * .2
        h = cut * .8 + h * .22
    h = (h - h.min()) / np.ptp(h)
    h = h ** look["power"]
    cells = h * look["relief"] * N                      # same units sideways and up
    wet = np.zeros_like(h)
    if look["rain"]:
        cells, wet = erode(rng, cells, int(230_000 * look["rain"]))
        cells = slump(cells, 1.9 if kind == "canyon" else 1.15, 20)
    else:
        cells = slump(cells, .62, 30)
    if kind == "desert":
        cells = slump(cells, .62, 40)                   # sand can't hold more than about 32 degrees
    cells -= cells.min()
    wet = np.clip(np.log1p(wet) / np.log1p(np.percentile(wet, 99.7) + 1), 0, 1)
    return cells * width / (N - 1), wet


def slopes(h, width):
    gy, gx = np.gradient(h, width / (N - 1))
    return np.hypot(gx, gy)


def plant(rng, h, wet, sea, look, width, amount):
    """Trees and rocks where they would really grow or lie. Kinds: 0 conifer, 1 broadleaf, 2 rock."""
    slope, top, rows = slopes(h, width), h.max(), []
    clumps = layered(rng, N, 6, 4)
    rel = (h - max(sea, 0)) / max(top - max(sea, 0), 1)
    treeline = .45 if look["snow"] < 0 else min(look["snow"] + .02, .95)
    grow = np.clip(1.15 - slope * 1.25, 0, 1) * np.clip(clumps * 2.2 + .15 + amount * .9, 0, 1) * \
        (h > sea + 1.5) * np.clip((treeline - rel) * 8, 0, 1) * np.clip(wet * .6 + .7, 0, 1)
    warm = layered(rng, N, 4, 3)

    def scatter(chance, tries, kind_of, size):
        x, y = rng.uniform(0, N - 1.01, tries), rng.uniform(0, N - 1.01, tries)
        keep = rng.uniform(size=tries) < sample(chance, x, y)
        x, y = x[keep], y[keep]
        n = len(x)
        rows.append(np.c_[(x / (N - 1) - .5) * width, (y / (N - 1) - .5) * width, sample(h, x, y),
                          size(n), rng.uniform(0, 2 * np.pi, n), kind_of(x, y, n)])

    if amount > 0:
        area = (width / 1000) ** 2
        scatter(grow, int(min(26000 * amount * area, 60000)),
                lambda x, y, n: np.where(look["snow"] < 1, 0, sample(warm, x, y) + rng.normal(0, .25, n) > -.05),
                lambda n: np.clip(rng.normal(1, .25, n), .45, 1.8))
    stony = np.clip(slope * .8 - .15, 0, 1) * .6 + .04
    scatter(stony * (h > sea - 1), int(3000 * (.3 if look["ground"] == "sand" else 1)),
            lambda x, y, n: np.full(n, 2), lambda n: np.clip(rng.lognormal(-.4, .7, n), .2, 5))
    return np.concatenate(rows).astype("<f4")


def viewpoint(h, sea, width, hour):
    """A good place to stand: open, fairly flat, above water, something to look at,
    and the sun behind you or to the side, so the scene is not a dark outline."""
    sun = math.radians(180 * (hour - 6) / 12)            # 0 = east (+x), a quarter turn later south (-y)
    sun = (math.cos(sun), -math.sin(sun)) if 0 < sun < math.pi else (0, 0)
    step, best = 24, None
    ground, slope = smooth(h, 6), slopes(smooth(h, 6), width)
    for j in range(48, N - 48, step):
        for i in range(48, N - 48, step):
            if ground[j, i] < sea + 2 or slope[j, i] > .3:
                continue
            for k in range(16):
                a = 2 * math.pi * k / 16
                d = np.arange(8, 260, 6)
                x, y = i + np.cos(a) * d, j + np.sin(a) * d
                inside = (x > 2) & (y > 2) & (x < N - 3) & (y < N - 3)
                if inside.sum() < 22:
                    continue
                line = np.maximum(sample(ground, x[inside], y[inside]), sea) - ground[j, i] - 6
                rise = line / (d[inside] * width / (N - 1))
                near, far = rise[:8].max(), rise[8:].max()
                water = (sample(ground, x[inside], y[inside]) < sea).mean()
                score = min(far, .38) - max(far - .5, 0) - max(near, 0) * 4 - \
                    (math.cos(a) * sun[0] + math.sin(a) * sun[1] > .5) * .3 + min(water, .4) * .7 + \
                    (ground[j, i] - max(sea, 0)) / max(ground.max(), 1) * .15 + inside.sum() * .003
                if best is None or score > best[0]:
                    best = (score, i, j, a)
    _, i, j, a = best or (0, N // 2, N // 2, 0)
    return {"x": (i / (N - 1) - .5) * width, "y": (j / (N - 1) - .5) * width, "direction": a}


def colours(h, wet, slope, sea, look):
    """Simple ground colours, used in the exported file for other programs."""
    ground = {"grass": (.20, .27, .09), "sand": (.72, .52, .30), "red": (.55, .27, .15)}[look["ground"]]
    out = np.empty((*h.shape, 3))
    out[:] = ground
    mix = lambda col, m: out.__setitem__(slice(None), out * (1 - m[..., None]) + np.array(col) * m[..., None])
    if look["ground"] == "grass":
        mix((.33, .30, .26), np.clip((slope - .55) * 4, 0, 1))
        mix((.62, .54, .38), np.clip(1 - (h - sea) / 5, 0, 1) * (sea > 0))
    rel = h / h.max()
    mix((.93, .95, 1), np.clip((rel - look["snow"]) * 8, 0, 1) * np.clip(2.2 - slope * 1.7, 0, 1))
    return np.clip(out, 0, 1)


def run(req, project):
    kind = str(req.get("landscape", "mountains")).lower()
    if kind not in LANDSCAPES:
        raise SystemExit(f"landscape must be one of: {', '.join(LANDSCAPES)}.")
    weather = str(req.get("weather", "clear")).lower()
    if weather not in WEATHER:
        raise SystemExit(f"weather must be one of: {', '.join(WEATHER)}.")
    look, seed = LANDSCAPES[kind], int(req.get("seed", 1)) % 2 ** 32
    width = min(max(float(req.get("size_km", 2)), .3), 10) * 1000
    hour = min(max(float(req.get("hour", 9 if kind != "desert" else 17)), 0), 24)
    trees = min(max(float(req.get("trees", look["trees"])), 0), 1)
    h, wet = terrain(kind, seed, width)
    share = {"none": -1, "low": .5 * max(look["sea"], .06), "normal": look["sea"],
             "high": max(look["sea"] * 1.6, .2)}.get(str(req.get("water", "normal")).lower(), look["sea"])
    # The level that puts about the wanted share of the land under water.
    sea = float(np.quantile(h, min(share * 1.3, .8))) if share > 0 else -1.0
    plants = plant(np.random.default_rng(seed + 1), h, wet, sea, look, width, trees)
    out = project / "worlds" / req["name"]
    out.mkdir(parents=True, exist_ok=True)
    h.astype("<f4").tofile(out / "height.bin")
    (wet * 255).astype("u1").tofile(out / "wet.bin")
    plants.tofile(out / "plants.bin")
    world = {"name": req["name"], "landscape": kind, "ground": look["ground"], "snow": look["snow"],
             "seed": seed, "n": N, "width": width, "top": float(h.max()), "sea": sea, "hour": hour,
             "weather": weather, "haze": WEATHER[weather], "plants": len(plants),
             "view": viewpoint(h, sea, width, hour)}
    (out / "world.json").write_text(json.dumps(world, indent=1), "utf-8")
    export(out / "world.glb", h, colours(h, wet, slopes(h, width), sea, look), sea, width)
    count = [int((plants[:, 5] == k).sum()) for k in range(3)]
    print(f"Saved worlds/{req['name']}/world.json. A {kind} landscape of {width / 1000:g} x {width / 1000:g} km, "
          f"{h.max():.0f} m from lowest to highest point, {100 * (h < sea).mean():.0f}% under water, "
          f"{count[0] + count[1]} trees, {count[2]} rocks, seed {seed}, time {int(hour):02d}:{int(hour % 1 * 60 + .5) % 60:02d}, {weather}.\n"
          "The user can walk through it in the viewer. world.glb holds the terrain for Blender, Unity, "
          "Unreal or Godot. Use render_image for a realistic picture.")


def export(path, h, colour, sea, width):
    import trimesh
    step = 2
    hh, cc = h[::step, ::step], colour[::step, ::step]
    n = hh.shape[0]
    t = np.linspace(-.5, .5, n) * width
    x, y = np.meshgrid(t, t)
    verts = np.c_[x.ravel(), hh.ravel(), -y.ravel()]             # glTF has y up
    a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    faces = np.r_[np.c_[a, a + 1, a + n], np.c_[a + 1, a + n + 1, a + n]]
    rgba = np.c_[(cc.reshape(-1, 3) * 255).astype("u1"), np.full(n * n, 255, "u1")]
    scene = trimesh.Scene(trimesh.Trimesh(verts, faces, vertex_colors=rgba, process=False))
    if sea > 0:
        water = trimesh.creation.box((width, .1, width))
        water.apply_translation((0, sea, 0))
        water.visual.face_colors = (30, 70, 90, 200)
        scene.add_geometry(water)
    scene.export(path)
