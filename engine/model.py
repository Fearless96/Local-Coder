"""Runs a modelling script, saves a print-ready STL and reports what a maker needs to know."""
import traceback

import numpy as np
import shapes
from scipy.spatial import ConvexHull, QhullError
from stl import write_stl

PLA = 1.24                                    # grams per cubic centimetre


def balance(tris, centre):
    """How far it can tip before falling over, in degrees. Negative: it falls by itself."""
    low = tris[..., 2].min()
    feet = tris.reshape(-1, 3)
    feet = feet[feet[:, 2] < low + 0.05][:, :2]
    try:
        eq = ConvexHull(feet).equations
    except (QhullError, ValueError):
        return -1                             # stands on a point or an edge
    margin = -(eq[:, :2] @ centre[:2] + eq[:, 2]).max()
    return float(np.degrees(np.arctan2(margin, max(centre[2] - low, 1e-6))))


def report(tris):
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    vol = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
    volume, normal = vol.sum(), np.cross(b - a, c - a)
    centre = ((a + b + c) / 4 * vol[:, None]).sum(0) / volume
    area = np.linalg.norm(normal, axis=1) / 2
    low, high = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
    down = (normal[:, 2] < -0.708 * 2 * area) & (tris[..., 2].min(1) > low[2] + 0.05)
    tip = balance(tris, centre)
    size = high - low
    full = volume / max(np.prod(size), 1e-9)
    out = [f"Size: {size[0]:.1f} x {size[1]:.1f} x {size[2]:.1f} mm.",
           f"Solid volume: {volume / 1000:.1f} cm3, {volume / 1000 * PLA:.0f} g if printed solid in PLA."]
    out.append(f"It fills {full:.0%} of its outer box." + (" It is a SOLID BLOCK: nothing is hollow or "
               "cut out. If it should hold something or have holes, subtract an inner shape." if full > .98 else ""))
    out.append(f"Stands by itself; it can lean {tip:.0f} degrees before it falls." if tip > 0.5 else
               "Does NOT stand by itself in this position: its centre of mass is not above its base.")
    share = area[down].sum() / area.sum()
    out.append(f"{share:.0%} of the surface hangs over steeply and needs print supports."
               if share > 0.01 else "Prints without supports.")
    if max(size[:2]) > 220 or size[2] > 250:
        out.append("Too big for a common 220 x 220 x 250 mm printer; scale it down or split it.")
    return out


def run(req, project):
    space = {k: getattr(shapes, k) for k in dir(shapes) if not k.startswith("_")}
    try:
        exec(compile(req["code"], "model script", "exec"), space)
    except Exception:
        lines = traceback.format_exc().splitlines()
        raise SystemExit("The modelling script failed:\n" + "\n".join(lines[-6:]))
    solid = space.get("result")
    if isinstance(solid, (list, tuple)):
        solid = shapes.union(list(solid))
    if not isinstance(solid, shapes.Manifold):
        raise SystemExit("The script must put the finished shape in a variable called result.")
    if solid.is_empty() or solid.volume() < 1e-6:
        raise SystemExit("The shape is empty. Check the sizes, and what is cut from what.")
    mesh = solid.to_mesh()
    tris = np.asarray(mesh.vert_properties)[:, :3][np.asarray(mesh.tri_verts)].astype(float)
    folder = project / "models"
    folder.mkdir(exist_ok=True)
    write_stl(folder / f"{req['name']}.stl", tris)
    (folder / f"{req['name']}.py").write_text(req["code"], "utf-8")
    print(f"Saved models/{req['name']}.stl ({len(tris)} triangles, watertight). "
          f"The script is next to it, for later changes.")
    print("Measured on the finished model:\n" + "\n".join(report(tris)))
    # Sealed hollows are separate surfaces too, so count only real bodies.
    parts = sum(p.volume() > 0 for p in solid.decompose())
    if parts > 1:
        print(f"Note: it is {parts} loose parts that don't touch. Correct only if intended.")
