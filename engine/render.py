"""Realistic pictures with Blender's Cycles, which follows real light paths.

Runs with the bpy package, or inside an installed Blender: blender -b --python render.py -- ...
"""
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    sys.exit("Blender is missing from the 3D studio.")

QUALITY = {"draft": (960, 540, 24), "good": (1920, 1080, 128), "best": (3840, 2160, 384)}


def setup(quality, device, threads):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    r, c = scene.render, None
    r.engine = "CYCLES"
    c = scene.cycles
    r.resolution_x, r.resolution_y, c.samples = QUALITY[quality]
    r.resolution_percentage = 100
    c.use_adaptive_sampling, c.adaptive_threshold = True, .02 if quality != "draft" else .05
    c.use_denoising, c.max_bounces, c.transparent_max_bounces = True, 6, 16
    c.caustics_reflective = c.caustics_refractive = False
    c.sample_clamp_indirect = 4
    scene.view_settings.view_transform = "AgX"
    for look in ("AgX - Medium High Contrast", "Medium High Contrast"):
        try:
            scene.view_settings.look = look
            break
        except TypeError:
            continue
    if threads:
        r.threads_mode, r.threads = "FIXED", threads
    used = "processor"
    if device != "cpu":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
            try:
                prefs.compute_device_type = kind
                prefs.refresh_devices()
            except (TypeError, AttributeError):
                continue
            cards = [d for d in prefs.devices if d.type == kind]
            if cards:
                for d in prefs.devices:
                    d.use = d.type == kind
                c.device, used = "GPU", f"{cards[0].name} ({kind})"
                break
    return scene, used


class Nodes:
    """Small helper to wire up materials."""

    def __init__(self, tree):
        self.tree = tree

    def add(self, kind, _out=0, **values):
        n = self.tree.nodes.new("ShaderNode" + kind)
        for k, v in values.items():
            k = k.replace("_", " ")
            if hasattr(n, k.replace(" ", "_")) and k not in n.inputs:
                setattr(n, k.replace(" ", "_"), v)
            else:
                self.put(n.inputs[k], v)
        return n

    def put(self, socket, v):
        if hasattr(v, "bl_idname") and hasattr(v, "outputs"):
            v = v.outputs[0]
        if hasattr(v, "is_output"):
            self.tree.links.new(v, socket)
        elif hasattr(v, "__len__") and len(v) == 3 and socket.type == "RGBA":
            socket.default_value = (*v, 1)
        else:
            socket.default_value = v

    def math(self, op, a, b=0.0, c=None, clamp=False):
        n = self.tree.nodes.new("ShaderNodeMath")
        n.operation, n.use_clamp = op, clamp
        for s, v in zip(n.inputs, (a, b) if c is None else (a, b, c)):
            self.put(s, v)
        return n

    def ramp(self, v, low, high):
        """0 below low, 1 above high, straight in between."""
        return self.math("MULTIPLY", self.math("SUBTRACT", v, low), 1 / (high - low), clamp=True)

    def mix(self, m, a, b):
        n = self.tree.nodes.new("ShaderNodeMix")
        n.data_type = "RGBA"
        self.put(n.inputs[0], m)
        self.put(n.inputs[6], a)
        self.put(n.inputs[7], b)
        return n.outputs[2]

    def noise(self, where, scale, detail=6, rough=.6):
        return self.add("TexNoise", Vector=where, Scale=scale, Detail=detail, Roughness=rough).outputs[0]


def material(name):
    m = bpy.data.materials.new(name)
    if not m.node_tree:
        m.use_nodes = True
    m.node_tree.nodes.clear()
    return m, Nodes(m.node_tree)


def finish(n, shader, haze=None):
    """Connect the output. Far things fade into the colour of the air, as in reality."""
    out = n.add("OutputMaterial")
    if haze:
        dist = n.add("CameraData").outputs["View Distance"]
        amount = n.math("SUBTRACT", 1, n.math("EXPONENT", n.math("MULTIPLY", dist, -haze["thick"])))
        amount = n.math("MULTIPLY", amount, n.add("LightPath").outputs["Is Camera Ray"])
        air = n.add("Emission", Color=haze["colour"], Strength=haze["strength"])
        both = n.tree.nodes.new("ShaderNodeMixShader")
        n.put(both.inputs[0], amount)
        n.put(both.inputs[1], shader)
        n.put(both.inputs[2], air)
        shader = both
    n.put(out.inputs["Surface"], shader)


def mesh(name, verts, faces, mat=None, smooth=True):
    me = bpy.data.meshes.new(name)
    verts, faces = np.asarray(verts, "f4"), np.asarray(faces, "i4")
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    k = faces.shape[1]
    me.loops.add(faces.size)
    me.loops.foreach_set("vertex_index", faces.ravel())
    me.polygons.add(len(faces))
    me.polygons.foreach_set("loop_start", np.arange(len(faces)) * k)
    me.polygons.foreach_set("use_smooth", np.full(len(faces), smooth))
    me.update(calc_edges=True)
    me.validate()
    if mat:
        me.materials.append(mat)
    return me


def place(me, hidden=False, where=(0, 0, 0)):
    o = bpy.data.objects.new(me.name, me)
    o.location = where
    bpy.context.scene.collection.objects.link(o)
    o.hide_render = hidden
    return o


def sky(scene, elevation, turn, cloud, dust):
    w = bpy.data.worlds.new("Sky")
    scene.world = w
    if not w.node_tree:
        w.use_nodes = True
    w.node_tree.nodes.clear()
    n = Nodes(w.node_tree)
    t = n.add("TexSky")
    for kind in ("MULTIPLE_SCATTERING", "NISHITA"):
        try:
            t.sky_type = kind
            break
        except TypeError:
            continue
    t.sun_elevation, t.sun_rotation = math.radians(max(elevation, 1)), turn
    t.sun_intensity, t.sun_size = .35 if cloud < .5 else .06, math.radians(.7)
    for k in ("aerosol_density", "dust_density"):
        if hasattr(t, k):
            setattr(t, k, dust)
    colour = t.outputs[0]
    if cloud:
        d = n.tree.nodes.new("ShaderNodeSeparateXYZ")
        n.put(d.inputs[0], n.add("TexCoord").outputs["Generated"])
        up = n.math("MAXIMUM", d.outputs[2], .03)
        flat = n.tree.nodes.new("ShaderNodeCombineXYZ")
        for i in range(2):                       # clouds on a flat layer, so they shrink to the horizon
            n.put(flat.inputs[i], n.math("DIVIDE", d.outputs[i], n.math("ADD", up, .12)))
        shape = n.noise(flat, 1.1, 10, .58)
        cover = n.ramp(shape, .62 - cloud * .22, .80 - cloud * .2)
        cover = n.math("MULTIPLY", cover, n.ramp(d.outputs[2], .0, .12))
        light = n.mix(n.ramp(shape, .5, .85), (6.5, 6.4, 6.3), (2.6, 2.8, 3.2))
        dim = max(min(elevation / 25, 1), .08)
        shade = n.add("VectorMath", operation="SCALE")
        n.put(shade.inputs[0], light)
        n.put(shade.inputs["Scale"], dim * 1.2)
        colour = n.mix(cover, colour, shade.outputs[0])
    bg = n.add("Background", Color=colour, Strength=.11)
    out = n.add("OutputWorld")
    n.put(out.inputs["Surface"], bg)


def ground_material(w, haze):
    m, n = material("Ground")
    geo = n.add("NewGeometry")
    pos, nrm = geo.outputs["Position"], n.tree.nodes.new("ShaderNodeSeparateXYZ")
    n.put(nrm.inputs[0], geo.outputs["Normal"])
    high = n.tree.nodes.new("ShaderNodeSeparateXYZ")
    n.put(high.inputs[0], pos)
    z, up = high.outputs[2], nrm.outputs[2]
    big, mid, fine = n.noise(pos, .012), n.noise(pos, .15, 8), n.noise(pos, 2.2, 8, .7)
    grain = n.noise(pos, 14, 5, .7)
    # Rock with layers, tilted a little.
    # Uneven layers: noise that is stretched sideways, bent by larger noise.
    bent = n.tree.nodes.new("ShaderNodeCombineXYZ")
    n.put(bent.inputs[0], n.math("MULTIPLY", high.outputs[0], .012))
    n.put(bent.inputs[1], n.math("MULTIPLY", high.outputs[1], .012))
    n.put(bent.inputs[2], n.math("ADD", n.math("MULTIPLY", z, .16 if w["ground"] == "red" else .07),
                                 n.math("ADD", n.math("MULTIPLY", big, 5), n.math("MULTIPLY", mid, .5))))
    layer = n.math("ADD", n.math("MULTIPLY", n.noise(bent, 1, 5, .65), .6), n.math("MULTIPLY", mid, .4))
    if w["ground"] == "red":
        rock = n.mix(n.ramp(layer, .38, .62), (.42, .15, .06), (.62, .33, .17))
        rock = n.mix(n.math("MULTIPLY", fine, .5), rock, (.25, .10, .05))
        soil = n.mix(n.ramp(mid, .35, .65), (.50, .24, .11), (.60, .36, .20))
        soil = n.mix(n.ramp(fine, .55, .7), soil, (.20, .20, .08))
    elif w["ground"] == "sand":
        rock = n.mix(n.ramp(layer, .38, .62), (.36, .24, .14), (.50, .36, .22))
        soil = n.mix(n.ramp(big, .35, .65), (.60, .38, .18), (.70, .48, .26))
    else:
        rock = n.mix(n.ramp(layer, .36, .64), (.085, .080, .072), (.235, .215, .185))
        rock = n.mix(n.ramp(fine, .45, .75), rock, (.07, .068, .06))
        soil = n.mix(n.ramp(mid, .35, .65), (.055, .085, .018), (.12, .135, .035))
        soil = n.mix(n.ramp(big, .45, .62), soil, (.17, .15, .055))
        soil = n.mix(n.math("MULTIPLY", n.ramp(fine, .5, .72), .6), soil, (.10, .075, .04))
    edge = n.math("ADD", up, n.math("MULTIPLY", n.math("SUBTRACT", mid, .5), .35))
    steep = {"sand": (.45, .6), "red": (.80, .92)}.get(w["ground"], (.70, .82))
    colour = n.mix(n.ramp(edge, *steep), rock, soil)
    rough = .95
    if w["sea"] > 0 and w["ground"] == "grass":
        shore = n.math("ADD", z, n.math("MULTIPLY", mid, 3))
        colour = n.mix(n.ramp(shore, w["sea"] + 5, w["sea"] + 3), colour, (.42, .35, .23))
        colour = n.mix(n.ramp(z, w["sea"] + .9, w["sea"] + .1), colour, (.14, .115, .075))
    if w["snow"] < 1:
        line = n.math("ADD", z, n.math("MULTIPLY", n.math("SUBTRACT", mid, .5), w["top"] * .12))
        base = w["snow"] * w["top"]
        snow = n.math("MULTIPLY", n.ramp(line, base, base + w["top"] * .07) if w["snow"] > 0 else 1.0,
                      n.ramp(edge, .60, .74))
        colour = n.mix(snow, colour, (.80, .84, .90))
    if w["ground"] == "sand":
        tilt = n.add("TexWave", Vector=pos, Scale=1.3, Distortion=7, Detail=3).outputs[1]
        bump = n.math("ADD", n.math("MULTIPLY", tilt, .05), n.math("MULTIPLY", grain, .02))
    else:
        bump = n.math("ADD", n.math("MULTIPLY", mid, .9),
                      n.math("ADD", n.math("MULTIPLY", fine, .28), n.math("MULTIPLY", grain, .04)))
    relief = n.add("Bump", Strength=1.0 if w["ground"] != "sand" else .6, Distance=1.0, Height=bump)
    finish(n, n.add("BsdfPrincipled", Base_Color=colour, Roughness=rough, Normal=relief), haze)
    return m


def leaf_material(name, a, b, haze, snow=False):
    m, n = material(name)
    rnd = n.add("ObjectInfo").outputs["Random"]
    geo = n.add("NewGeometry")
    colour = n.mix(rnd, a, b)
    colour = n.mix(n.math("MULTIPLY", geo.outputs["Random Per Island"], .5), colour, tuple(x * .45 for x in a))
    if snow:
        nrm = n.tree.nodes.new("ShaderNodeSeparateXYZ")
        n.put(nrm.inputs[0], geo.outputs["Normal"])
        flat = n.math("ABSOLUTE", nrm.outputs[2])
        colour = n.mix(n.math("MULTIPLY", n.ramp(flat, .45, .8), .8), colour, (.8, .84, .9))
    s = n.add("BsdfPrincipled", Base_Color=colour, Roughness=.6)
    through = n.add("BsdfTranslucent", Color=colour)
    both = n.tree.nodes.new("ShaderNodeMixShader")
    n.put(both.inputs[0], .3)
    n.put(both.inputs[1], s)
    n.put(both.inputs[2], through)
    finish(n, both, haze)
    return m


def plain(name, colour, haze, rough=.9, bump=.05, scale=6):
    m, n = material(name)
    pos = n.add("TexCoord").outputs["Object"]
    v = n.noise(pos, scale, 8, .65)
    shade = n.mix(n.ramp(v, .35, .7), tuple(c * .5 for c in colour), colour)
    b = n.add("Bump", Strength=.8, Distance=bump, Height=v)
    finish(n, n.add("BsdfPrincipled", Base_Color=shade, Roughness=rough, Normal=b), haze)
    return m


def cone(h, r, sides=7, r_top=.02):
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    v = np.r_[np.c_[np.cos(a) * r, np.sin(a) * r, np.zeros(sides) - .5],
              np.c_[np.cos(a) * r_top, np.sin(a) * r_top, np.full(sides, h)]]
    i = np.arange(sides)
    j = (i + 1) % sides
    return v, np.c_[i, j, j + sides, i + sides]


def blades(rng, base, direction, length, width, up):
    """Flat leaf shapes: diamonds from base along a direction."""
    d = direction / np.linalg.norm(direction, axis=1, keepdims=True)
    side = np.cross(d, up)
    side /= np.linalg.norm(side, axis=1, keepdims=True) + 1e-9
    length, width = np.asarray(length)[:, None], np.asarray(width)[:, None]
    mid = base + d * length * .45
    v = np.stack([base, mid + side * width, base + d * length, mid - side * width], 1).reshape(-1, 3)
    return v, np.arange(len(v)).reshape(-1, 4)


def conifer(rng, height=11.0):
    bases, dirs, lens = [], [], []
    for z in np.arange(1.0, height - .15, .24):
        t = (z - 1.2) / (height - 1.2)
        reach = (1 - t) * height * .24 * rng.uniform(.8, 1.12) + .12
        for a in rng.uniform(0, 2 * np.pi) + np.arange(11) * 2 * np.pi / 11 + rng.normal(0, .2, 11):
            out = np.array([math.cos(a), math.sin(a), -.32 + .5 * t])
            L = reach * rng.uniform(.75, 1.1)
            k = max(int(L / .13), 2)
            along = np.linspace(.12, 1, k)[:, None] * L
            droop = -.05 * along ** 2
            p = np.array([0, 0, z]) + out * along + np.c_[np.zeros((k, 2)), droop]
            for s in (-1, 1):
                q = np.array([-math.sin(a), math.cos(a), 0]) * s
                bases.append(p)
                dirs.append(out * .75 + q * .8 + rng.normal(0, .12, (k, 3)))
                lens.append(np.full(k, .10 + .18 * (1 - t)) + (L - along[:, 0]) * .34)
            bases.append(p[-1:])
            dirs.append(out[None])
            lens.append(np.array([.12 + .2 * (1 - t)]))
    b, d, l = np.concatenate(bases), np.concatenate(dirs), np.concatenate(lens)
    return blades(rng, b, d, l, l * .20 + .03, np.array([0, 0, 1.0])), cone(height, height * .018)


def broadleaf(rng, height=9.0):
    parts, leaves = [cone(height * .62, height * .028, 8, height * .012)], []
    for i in range(11):
        a, t = i * 2.4 + rng.uniform(0, .5), rng.uniform(0, 1)
        r = height * .30 * math.sin(math.pi * (.22 + .68 * t)) * rng.uniform(.8, 1.1)
        c = np.array([math.cos(a) * r, math.sin(a) * r, height * (.42 + .46 * t)])
        n, size = 1000, height * rng.uniform(.13, .18)
        v = rng.normal(size=(n, 3))
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        p = c + v * size * (rng.uniform(.35, 1, (n, 1)) ** .5) * np.array([1.15, 1.15, .8])
        leaves.append((p, v + rng.normal(0, .8, (n, 3))))
    p, d = np.concatenate([x[0] for x in leaves]), np.concatenate([x[1] for x in leaves])
    n = len(p)
    return blades(rng, p, d, rng.uniform(.15, .27, n), rng.uniform(.05, .085, n),
                  rng.normal(size=(n, 3))), parts[0]


def grass(rng, r=.55, count=170, tall=.34):
    a, d = rng.uniform(0, 2 * np.pi, count), r * np.sqrt(rng.uniform(0, 1, count))
    base = np.c_[np.cos(a) * d, np.sin(a) * d, np.full(count, -.05)]
    lean = np.c_[rng.normal(0, .32, (count, 2)), np.ones(count)]
    L = rng.uniform(.35, 1, count) * tall
    return blades(rng, base, lean, L, np.full(count, .006) + L * .008, rng.normal(size=(count, 3)))


def rock(rng):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=1)
    o = bpy.context.object
    v = np.empty(len(o.data.vertices) * 3, "f4")
    o.data.vertices.foreach_get("co", v)
    v = v.reshape(-1, 3)
    for _ in range(14):                          # chop off flat faces, as frost does
        n = rng.normal(size=3)
        n /= np.linalg.norm(n)
        over = np.maximum(v @ n - rng.uniform(.55, .85), 0)
        v -= over[:, None] * n
    v = v * np.array([1, rng.uniform(.65, 1), rng.uniform(.5, .8)])
    f = np.array([p.vertices[:] for p in o.data.polygons])
    bpy.data.objects.remove(o)
    return v, f


def spread(name, sources, where):
    """Put copies of the sources at (x, y, z, scale, turn). Copies share memory, so 60,000 is fine."""
    if not len(where):
        return
    # One triangle per copy; Blender puts a source on each face, sized by the face.
    s, a = where[:, 3], where[:, 4]
    ang = np.array([0, 2 * np.pi / 3, 4 * np.pi / 3])
    # Blender sizes a copy by the square root of its face's area.
    R = s * math.sqrt(4 / (3 * math.sqrt(3)))
    px = where[:, 0:1] + np.cos(a[:, None] + ang) * R[:, None]
    py = where[:, 1:2] + np.sin(a[:, None] + ang) * R[:, None]
    v = np.stack([px, py, np.repeat(where[:, 2:3], 3, 1)], 2).reshape(-1, 3)
    pick = np.arange(len(where)) % len(sources)
    for i, src in enumerate(sources):
        mine = np.repeat(pick == i, 3)
        if not mine.any():
            continue
        host = place(mesh(f"{name} {i}", v[mine], np.arange(mine.sum()).reshape(-1, 3), smooth=False))
        host.instance_type, host.use_instance_faces_scale = "FACES", True
        host.show_instancer_for_render = False
        for o in src:
            c = place(o)
            c.parent = host


def look_at(scene, pos, target, lens):
    from mathutils import Vector
    cam = bpy.data.cameras.new("Camera")
    cam.lens, cam.clip_end = lens, 60000
    o = bpy.data.objects.new("Camera", cam)
    o.location = pos
    o.rotation_euler = (Vector(target) - Vector(pos)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(o)
    scene.camera = o
    return o


def world_scene(scene, folder, view, detail):
    w = json.loads((folder / "world.json").read_text("utf-8"))
    n, width = w["n"], w["width"]
    h = np.fromfile(folder / "height.bin", "<f4").reshape(n, n)
    plants = np.fromfile(folder / "plants.bin", "<f4").reshape(-1, 6).astype(float)
    rng, cell = np.random.default_rng(w["seed"] + 5), width / (n - 1)

    def height(x, y):
        i, j = np.clip((x / width + .5) * (n - 1), 0, n - 1.001), np.clip((y / width + .5) * (n - 1), 0, n - 1.001)
        a, b = i.astype(int), j.astype(int)
        u, v = i - a, j - b
        return (h[b, a] * (1 - u) + h[b, a + 1] * u) * (1 - v) + (h[b + 1, a] * (1 - u) + h[b + 1, a + 1] * u) * v

    # Sun: rises in the east (+x), highest in the south (-y) at noon.
    day = (w["hour"] - 6) / 12
    elevation = 58 * math.sin(math.pi * day)
    azimuth = math.radians(90 - 180 * day)                    # from south towards east
    sun_dir = (math.sin(azimuth), -math.cos(azimuth))
    cloud = {"cloudy": 1.0, "foggy": .9, "hazy": .35, "clear": .22}[w["weather"]]
    sky(scene, elevation, math.atan2(sun_dir[0], sun_dir[1]), cloud, 1 + w["haze"] * 4)
    dusk = min(max(1 - elevation / 18, 0), 1)
    air = np.array([.50, .62, .80]) * (1 - dusk) + np.array([.85, .58, .42]) * dusk
    if w["weather"] == "foggy":
        air = np.full(3, .68)
    light = min(max(elevation / 25, .06), 1) * (.75 if cloud < .5 else .5)
    haze = {"thick": .00014 + .0065 * w["haze"] ** 2.2, "colour": tuple(air), "strength": light}
    scene.view_settings.exposure = .35 + min(max((14 - elevation) * .07, 0), 2)

    # Ground: the whole land, and a finer patch with more shape near the camera.
    ground = ground_material(w, haze)
    v = w["view"]
    x, y, a = v["x"], v["y"], v["direction"] + math.radians(view.get("turn", 0))
    t = np.linspace(-width / 2, width / 2, n)
    X, Y = np.meshgrid(t, t)
    q = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    quads = np.c_[q, q + 1, q + n + 1, q + n]
    fine, m = 120.0, 600
    middle = ((X[:-1, :-1] + cell / 2 - x), (Y[:-1, :-1] + cell / 2 - y))
    inner = np.floor(fine / cell - 1) * cell
    outside = (np.maximum(abs(middle[0]), abs(middle[1])) > inner).ravel()
    place(mesh("Land", np.c_[X.ravel(), Y.ravel(), h.ravel()], quads[outside], ground))
    s = np.linspace(-fine, fine, m)
    PX, PY = np.meshgrid(x + s, y + s)
    inside = (abs(PX) < width / 2) & (abs(PY) < width / 2)
    out = np.maximum(abs(PX - x), abs(PY - y))
    fade = np.clip((inner - cell - out) / 25, 0, 1)
    under = .01 + .3 * np.clip((out - inner - cell / 2) / 3, 0, 1)     # dive only once below the coarse land
    from world import layered
    rough = layered(rng, m, 12, 6) * (.05 if w["ground"] == "sand" else .22)
    PZ = height(PX, PY) + rough * fade - under * (fade == 0)
    q = (np.arange(m - 1)[:, None] * m + np.arange(m - 1)).ravel()
    pq = np.c_[q, q + 1, q + m + 1, q + m]
    place(mesh("Near land", np.c_[PX.ravel(), PY.ravel(), PZ.ravel()], pq[inside.ravel()[pq].all(1)], ground))

    if w["sea"] > 0:
        mat, k = material("Water")
        pos = k.add("NewGeometry").outputs["Position"]
        waves = k.math("ADD", k.math("MULTIPLY", k.noise(pos, .35, 4), .5), k.math("MULTIPLY", k.noise(pos, 2.0, 4), .10))
        b = k.add("Bump", Strength=.35, Distance=.5, Height=waves)
        finish(k, k.add("BsdfPrincipled", Base_Color=(.012, .045, .055), Roughness=.04, IOR=1.33, Normal=b), haze)
        far = width * (12 if w["landscape"] in ("coast", "island") else .5)
        place(mesh("Water", [[-far, -far, 0], [far, -far, 0], [far, far, 0], [-far, far, 0]], [[0, 1, 2, 3]], mat),
              where=(0, 0, w["sea"]))

    snow = w["snow"] < 0
    bark = plain("Bark", (.10, .07, .045), haze, bump=.03, scale=9)
    needles = leaf_material("Needles", (.022, .050, .016), (.045, .080, .022), haze, snow)
    leaves = leaf_material("Leaves", (.060, .115, .020), (.125, .155, .030), haze, snow)
    stone = plain("Stone", {"red": (.45, .2, .1), "sand": (.45, .32, .2)}.get(w["ground"], (.24, .23, .21)), haze)
    trees = [[], []]
    for i in range(4 if detail else 3):
        for kind, make in enumerate((conifer, broadleaf)):
            leaf, trunk = make(rng)
            trees[kind].append([mesh("Leaves", *leaf, (needles, leaves)[kind], smooth=False), mesh("Trunk", *trunk, bark)])
    ahead = (plants[:, 0] - x) * math.cos(a) + (plants[:, 1] - y) * math.sin(a)
    near = np.hypot(plants[:, 0] - x, plants[:, 1] - y)
    # Skip what is behind the camera, or so close that it would block the view.
    plants = plants[((ahead > -30) & (near > np.where(plants[:, 5] == 2, 7, 13))) | (near < 0)]
    for kind in (0, 1):
        spread(("Conifer", "Broadleaf")[kind], trees[kind], plants[plants[:, 5] == kind][:, :5])
    rocks = [[mesh("Rock", *rock(rng), stone, smooth=False)] for _ in range(4)]
    k = 160
    d, b = 3 + 70 * rng.uniform(0, 1, k) ** 1.5, a + rng.uniform(-.7, .7, k)
    px, py = x + np.cos(b) * d, y + np.sin(b) * d
    near_rocks = np.c_[px, py, height(px, py) - .05, np.clip(rng.lognormal(-1.9, .7, k), .05, .5), rng.uniform(0, 6.28, k)]
    all_rocks = np.r_[plants[plants[:, 5] == 2][:, :5], near_rocks[near_rocks[:, 2] > w["sea"]]]
    spread("Rock", rocks, all_rocks)
    if w["ground"] == "grass" and not snow:
        blade = leaf_material("Grass", (.075, .125, .022), (.16, .175, .045), haze)
        tufts = [[mesh("Grass", *grass(rng), blade, smooth=False)] for _ in range(5)]
        k = 60000 if detail else 26000
        d, b = 1.0 + 95 * rng.uniform(0, 1, k) ** 1.7, a + rng.uniform(-.75, .75, k)
        px, py = x + np.cos(b) * d, y + np.sin(b) * d
        e = 1.0
        steep = np.hypot(height(px + e, py) - height(px - e, py), height(px, py + e) - height(px, py - e)) / (2 * e)
        pz = height(px, py)
        ok = (steep < .75) & (pz > w["sea"] + 2.2) & (pz < (w["snow"] - .03) * w["top"] if w["snow"] < 1 else True)
        ok &= (abs(px) < width / 2) & (abs(py) < width / 2)
        spread("Grass", tufts, np.c_[px, py, pz, rng.uniform(.6, 1.5, k), rng.uniform(0, 6.28, k)][ok])
    eye = float(max(height(np.array([x]), np.array([y]))[0], w["sea"])) + view.get("height", 2.2)
    far = 100
    # Aim at the skyline, so land and sky share the picture.
    dist = np.linspace(60, width * .7, 60)
    gx, gy = x + np.cos(a) * dist, y + np.sin(a) * dist
    ok = (abs(gx) < width / 2) & (abs(gy) < width / 2)
    rise = float(np.max((height(gx[ok], gy[ok]) - eye) / dist[ok])) if ok.any() else 0
    pitch = min(max(rise * .45, -.12), .22) - (.12 if view.get("height", 0) > 20 else 0)
    look_at(scene, (x, y, eye), (x + math.cos(a) * far, y + math.sin(a) * far, eye + pitch * far), view.get("lens", 24))


def product_scene(scene, path, colour):
    """A model on a light table, as in a photo studio."""
    from stl import read_stl
    tris = read_stl(path)
    pts, faces = np.unique(np.round(tris.reshape(-1, 3), 5), axis=0, return_inverse=True)
    low, high = pts.min(0), pts.max(0)
    size = float(np.linalg.norm(high - low))
    pts = (pts - [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]]) / size
    mat, n = material("Model")
    finish(n, n.add("BsdfPrincipled", Base_Color=colour, Roughness=.38))
    me = mesh("Model", pts, faces.reshape(-1, 3), mat)
    me.set_sharp_from_angle(angle=math.radians(35))
    place(me)
    t = np.linspace(0, np.pi / 2, 24)
    curve = np.r_[[[-6, 0]], [[1.5, 0]], np.c_[1.5 + np.sin(t) * 1.5, 1.5 - np.cos(t) * 1.5], [[3, 6]]]
    verts = np.concatenate([np.c_[np.full(len(curve), s), curve[:, 0], curve[:, 1]] for s in (-9, 9)])
    k = np.arange(len(curve) - 1)
    back, n = material("Backdrop")
    finish(n, n.add("BsdfPrincipled", Base_Color=(.72, .73, .74), Roughness=.8))
    place(mesh("Backdrop", verts, np.c_[k, k + len(curve), k + len(curve) + 1, k + 1], back))
    from mathutils import Vector
    mid = Vector((0, 0, float((high[2] - low[2]) / size / 2)))
    for where, power, wide in (((-1.6, -1.4, 1.9), 60, 1.4), ((2.0, -1.0, 1.1), 18, 1.6), ((.4, 1.3, 2.2), 32, 1.0)):
        lamp = bpy.data.lights.new("Lamp", "AREA")
        lamp.energy, lamp.size = power, wide
        o = bpy.data.objects.new("Lamp", lamp)
        o.location = where
        o.rotation_euler = (mid - Vector(where)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(o)
    w = bpy.data.worlds.new("Room")
    scene.world = w
    if not w.node_tree:
        w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (.5, .52, .55, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = .35
    look_at(scene, (.95, -1.75, .95), mid, 46)


def run(req, project):
    source = (project / req["source"]).resolve()
    if project not in source.parents or not source.exists():
        raise SystemExit(f"Not found in the project: {req['source']}. Give a model such as models/cup.stl, "
                         "or a world such as worlds/valley.")
    quality = str(req.get("quality", "good")).lower()
    if quality not in QUALITY:
        raise SystemExit("quality must be draft, good or best.")
    began = time.time()
    scene, used = setup(quality, req.get("device", "gpu"), int(req.get("threads", 0)))
    if source.suffix.lower() == ".stl":
        c = str(req.get("colour") or "2f6fa8").lstrip("#")
        try:
            rgb = tuple((int(c[i:i + 2], 16) / 255) ** 2.2 for i in (0, 2, 4))
        except ValueError:
            raise SystemExit("colour must look like #2f6fa8.")
        product_scene(scene, source, rgb)
    else:
        folder = source if source.is_dir() else source.parent
        if not (folder / "world.json").is_file():
            raise SystemExit(f"{req['source']} is not a world made with make_world.")
        world_scene(scene, folder, {"turn": float(req.get("turn", 0)),
                                    "height": min(max(float(req.get("height", 2.2)), .5), 1500)}, quality != "draft")
    out = project / "renders" / f"{req['name']}.png"
    out.parent.mkdir(exist_ok=True)
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(out)
    bpy.ops.render.render(write_still=True)
    x, y, _ = QUALITY[quality]
    print(f"\nSaved renders/{req['name']}.png, {x} x {y}, in {time.time() - began:.0f} s on the {used}.")


if __name__ == "__main__" and "--" in sys.argv:       # inside an installed Blender
    sys.path.insert(0, str(Path(__file__).parent))
    request, folder = sys.argv[sys.argv.index("--") + 1:][:2]
    run(json.loads(Path(request).read_text("utf-8")), Path(folder).resolve())
