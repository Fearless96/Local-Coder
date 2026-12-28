"""Building blocks for 3D models. Sizes in millimetres, z is up.

Every shape is solid and stays printable: a + b joins, a - b cuts, a ^ b keeps the overlap.
Shapes stand on z=0, centred in x and y. Only sphere, torus and organic are centred in z too.
"""
import math

import numpy as np
from manifold3d import CrossSection, Manifold

N = 96                                        # smoothness of round shapes


def box(x, y, z):
    return Manifold.cube([x, y, z], True).translate([0, 0, z / 2])


def cylinder(h, r, r_top=None):
    return Manifold.cylinder(h, r, r if r_top is None else r_top, N)


def tube(h, r_outer, r_inner):
    return cylinder(h, r_outer) - cylinder(h + 2, r_inner).translate([0, 0, -1])


def sphere(r):
    return Manifold.sphere(r, N)


def torus(r_ring, r_tube):
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    return revolve(np.c_[r_ring + r_tube * np.cos(t), r_tube * np.sin(t)])


def _section(points):
    if isinstance(points, CrossSection):
        return points
    pts = np.asarray(points, float)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
        raise ValueError("Give at least 3 [x, y] points.")
    x, y = pts.T                              # either direction of drawing is fine
    if (x * np.roll(y, -1) - np.roll(x, -1) * y).sum() < 0:
        pts = pts[::-1]
    return CrossSection([pts])


def extrude(points, h, twist=0, top_scale=1):
    """Raise a flat outline [[x, y], ...]. twist in degrees over the whole height."""
    steps = max(int(abs(twist) / 4), 0)
    return Manifold.extrude(_section(points), h, steps, twist, [top_scale, top_scale])


def revolve(points, angle=360):
    """Turn an outline [[radius, z], ...] around the z axis, for vases, bowls and knobs."""
    return Manifold.revolve(_section(points), N, angle)


def rounded_box(x, y, z, r=2):
    r = min(r, x / 2.01, y / 2.01)
    flat = CrossSection.square([x - 2 * r, y - 2 * r], True).offset(r)
    return Manifold.extrude(flat, z)


def hull(*shapes):
    """The tightest skin around shapes. Good for smooth, blended bodies."""
    return Manifold.batch_hull(list(shapes))


def union(*shapes):
    out = Manifold()
    for s in shapes[0] if len(shapes) == 1 and isinstance(shapes[0], (list, tuple)) else shapes:
        out += s
    return out


def move(s, x=0, y=0, z=0):
    return s.translate([x, y, z])


def rotate(s, x=0, y=0, z=0):
    return s.rotate([x, y, z])


def ring(s, count, radius=0):
    """Repeat a shape around the z axis."""
    return union([s.translate([radius, 0, 0]).rotate([0, 0, 360 * i / count]) for i in range(count)])


def pipe(path, r):
    """A round bar along [[x, y, z], ...]. Good for handles and wires."""
    balls = [Manifold.sphere(r, 32).translate(list(map(float, p))) for p in path]
    return union([hull(a, b) for a, b in zip(balls, balls[1:])])


def gear(teeth, module, thickness, bore=0, pressure=20, clearance=0.1):
    """Spur gear with real involute teeth. Two gears with the same module fit together at a
    distance of module * (teeth1 + teeth2) / 2."""
    rp, a = module * teeth / 2, math.radians(pressure)
    rb, ro, rr = rp * math.cos(a), rp + module, max(rp - 1.25 * module, module * 0.5)
    inv = lambda r: math.tan(math.acos(min(rb / r, 1))) - math.acos(min(rb / r, 1))
    half = math.pi / (2 * teeth) + inv(rp) - clearance / (2 * rp)
    flank = []
    for r in np.linspace(max(rb, rr), ro, 12):
        w = max(half - inv(r), 0.002)
        flank.append((r, w))
    side = [(rr, flank[0][1])] * (rr < rb) + flank
    pts = []
    for i in range(teeth):
        c = 2 * math.pi * i / teeth
        for r, w in side:
            pts.append((r * math.cos(c - w), r * math.sin(c - w)))
        for r, w in reversed(side):
            pts.append((r * math.cos(c + w), r * math.sin(c + w)))
    g = Manifold.extrude(CrossSection([np.array(pts)]), thickness)
    return g - cylinder(thickness + 2, bore / 2).translate([0, 0, -1]) if bore else g


def thread(diameter, pitch, length, inside=False, clearance=0.2):
    """A screw thread (rod). For a nut or cap, subtract thread(..., inside=True)."""
    grow = clearance if inside else 0
    r, depth, n, per = diameter / 2 + grow, 0.61 * pitch, 72, 24
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    # One turn as an off-centre outline, twisted upwards.
    phase = (a / (2 * np.pi) + 0.5) % 1
    prof = r - depth * np.clip(np.abs(2 * phase - 1) * 1.25 - 0.125, 0, 1)
    turns = length / pitch
    flat = CrossSection([np.c_[prof * np.cos(a), prof * np.sin(a)]])
    return Manifold.extrude(flat, length, max(int(turns * per), 1), 360 * turns)


def organic(f, size, detail=1.5):
    """Free-form shape: f(x, y, z) > 0 is inside. size = [x, y, z] around the origin."""
    b = [s / 2 for s in size]
    return Manifold.level_set(f, [-b[0], -b[1], -b[2], *b], detail)
