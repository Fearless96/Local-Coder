"""The 3D studio: models for printing (STL), physics simulations, landscapes and realistic pictures.

It needs a few large packages, so those live in their own folder and only load while working.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import usage
from common import HERE, HOME, Tool, ToolError, run_process, spec

PACK = Path(os.environ.get("LOCAL_CODER_PACK") or HOME / "studio")
CORE = ["numpy>=2,<3", "scipy>=1.13,<2", "trimesh>=4,<6", "manifold3d>=3,<5", "mujoco>=3,<5"]
BLENDER = ["bpy>=5,<6"]
VIEWABLE = {".stl": "model/stl", ".json": "application/json", ".bin": "application/octet-stream",
            ".png": "image/png", ".glb": "model/gltf-binary"}


def python():
    return PACK / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def installed():
    return python().is_file() and (PACK / "ready").is_file()


def blender():
    """How to run the renderer: the package if we have it, else an installed Blender."""
    if (PACK / "bpy").is_file():
        return [str(python()), str(HERE / "engine" / "run.py"), "render"]
    found = [shutil.which("blender")]
    if os.name == "nt":
        root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        found += sorted(map(str, root.glob("Blender */blender.exe")), reverse=True)
    found.append("/Applications/Blender.app/Contents/MacOS/Blender")
    exe = next((f for f in found if f and os.path.exists(f)), None)
    return [exe, "-b", "--python-exit-code", "1", "--python",
            str(HERE / "engine" / "render.py"), "--"] if exe else None


def install(say=print, cancel=None):
    """Download and set up the packages, about 1.5 GB in all with Blender."""
    def step(text, command, timeout=3600):
        say(text)
        out = run_process(command, cancel, timeout)
        if not out.startswith("exit code 0"):
            raise ToolError(f"{text} failed.\n{out[-1500:]}")
    step("Preparing the 3D studio", [sys.executable, "-m", "venv", str(PACK)])
    pip = [str(python()), "-m", "pip", "install", "--disable-pip-version-check", "-q",
           "--only-binary", ":all:", "--upgrade"]
    step("Downloading modelling and physics", pip + CORE)
    step("Checking them", [str(python()), "-c", "import numpy, scipy, trimesh, manifold3d, mujoco"])
    (PACK / "ready").touch()
    note = ""
    if not blender():
        try:
            step("Downloading Blender for realistic pictures", pip + BLENDER)
            step("Checking Blender", [str(python()), "-c", "import bpy"])
            (PACK / "bpy").touch()
        except ToolError:
            note = (" Realistic pictures need one more step: install Blender from "
                    "https://www.blender.org/download/ (its package needs another Python version "
                    "than yours). Everything else works.")
    return "The 3D studio is ready." + note


def slug(name):
    name = re.sub(r"[^\w-]+", "-", str(name).strip().lower()).strip("-")[:50]
    if not name:
        raise ToolError("Give it a short name.")
    return name


def run(job, request, folder, cancel, config, timeout):
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    threads = usage.threads(config)
    if threads:
        env.update({k: str(threads) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS")})
    command = blender() if job == "render" else [str(python()), str(HERE / "engine" / "run.py"), job]
    if not command:
        raise ToolError("Realistic pictures need Blender. Ask the user to install it from "
                        "https://www.blender.org/download/.")
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "request.json"
        file.write_text(json.dumps(request), "utf-8")
        out = run_process([*command, str(file), str(folder)], cancel, timeout, env=env,
                          low=usage.gentle(config))
    code, _, text = out.partition("\n")
    # Blender is chatty; keep what we printed ourselves.
    if job == "render":
        lines = [x for x in text.splitlines() if x.startswith("Saved ") and " x " in x]
        text = "\n".join(lines) or text[-1500:]
    if code != "exit code 0":
        raise ToolError(text.strip()[-2500:] or code)
    return text.strip()


def tools(agent):
    if not installed():
        return []
    config, ws = agent.config, agent.ws

    def tool(sp, job, title, view, timeout, always=False, before=None):
        def go(args, cancel):
            args["name"] = slug(args["name"])
            if before:
                before(args)
            return run(job, args, ws.root, cancel, config, timeout)
        return Tool(sp, go, lambda a: title.format(**a) if not config["auto_run"] and (
            always or not config["auto_edit"]) else None,
                    view=lambda a: view.format(slug(a["name"])))

    def make_room(args):
        """Rendering and the AI model both want the graphics card, so take turns."""
        args["device"] = "cpu" if usage.gpu_share(config) == 0 else "gpu"
        args["threads"] = usage.threads(config)
        try:
            agent.ollama.unload(agent.model)
        except Exception:
            pass                             # it will just be slower

    out = [
        tool(spec("make_3d_model", "Create a solid 3D model and save it as models/NAME.stl for 3D "
                  "printing or CAD. Write a Python script that puts the shape in a variable called "
                  "result. Millimetres, z is up. Ready to use, no imports: box(x,y,z) cylinder(h,r,r_top) "
                  "tube(h,r_outer,r_inner) rounded_box(x,y,z,r) all stand on z=0 centred in x and y; "
                  "sphere(r) torus(r_ring,r_tube) centred; extrude([[x,y],..],h,twist,top_scale) "
                  "revolve([[radius,z],..]) pipe([[x,y,z],..],r) gear(teeth,module,thickness,bore) "
                  "thread(diameter,pitch,length,inside) organic(f,size) hull(a,b) ring(shape,count,radius) "
                  "union(a,b); move(s,x,y,z) rotate(s,x,y,z in degrees) s.scale([x,y,z]) s.mirror([1,0,0]). "
                  "a+b joins, a-b cuts, a^b overlaps. A shape is solid until you cut it. Open container with "
                  "3 mm walls: result = box(80,80,100) - move(box(74,74,100), z=3). Let joined parts overlap a little, and let cuts "
                  "stick out past the surface. The answer reports size, weight, balance and printability: "
                  "check it and correct the model. Keep the script short: no comments, no print. To change a model, read models/NAME.py first.",
                  ["name", "code"], name=("string", "Short file name"), code=("string", "The script")),
             "model", "Build models/{name}.stl with this script", "models/{}.stl", 300, always=True),
        tool(spec("simulate_physics", "Simulate real rigid-body physics: falling, collisions, bouncing, "
                  "friction, rolling, toppling. Use it to answer what will happen, instead of guessing. "
                  "SI units: write 5 cm as 0.05. z is up, the floor is at z=0. "
                  "Position is the middle of an object, so a "
                  "0.2 m box on the floor has z=0.1. The answer repeats the sizes: check them against the question.", ["name", "gravity", "objects"],
                  name=("string", "Short file name"),
                  objects=("array", "Objects like {\"name\":\"ball\", \"shape\":\"sphere|box|cylinder|mesh\", "
                           "\"size\":[radius] or [x,y,z] or [radius,height], \"file\":\"models/x.stl for mesh\", "
                           "\"position\":[x,y,z], \"rotation\":[degrees], \"velocity\":[m/s], \"spin\":[degrees/s], "
                           "\"material\":\"steel|iron|aluminium|copper|lead|gold|stone|concrete|glass|wood|plastic|rubber|ice|cork\" "
                           "or \"mass\":kg of the whole object, \"friction\":0-1, \"bounce\":0-1, \"fixed\":true}"),
                  seconds=("number", "How long, default 5"), gravity=("number", "Earth 9.81, Moon 1.62, Mars 3.71, space 0"),
                  air=("boolean", "Include air resistance")),
             "physics", "Simulate {name}", "simulations/{}.sim.json", 600),
        tool(spec("make_world", "Create a realistic landscape that the user can walk through: eroded "
                  "terrain, water, trees, rocks, sky and weather.", ["name", "landscape"],
                  name=("string", "Short name"),
                  landscape=("string", "mountains, snow, hills, forest, coast, island, desert or canyon"),
                  seed=("integer", "Another number gives another land"),
                  hour=("number", "Time of day, 0-24. 7 or 17.5 gives warm low light"),
                  weather=("string", "clear, hazy, cloudy or foggy"), trees=("number", "0 to 1"),
                  water=("string", "none, low, normal or high"), size_km=("number", "0.3 to 10, default 2")),
             "world", "Create the world {name}", "worlds/{}/world.json", 600)]
    if blender():
        out.append(tool(spec(
            "render_image", "Make a realistic picture of a world or an STL model, with real light "
            "simulation. Takes from under a minute to many minutes.", ["name", "source"],
            name=("string", "Short name of the picture"),
            source=("string", "worlds/NAME or models/NAME.stl"),
            quality=("string", "draft, good (default) or best (4K, slow)"),
            turn=("number", "World: turn the camera, degrees to the left"),
            height=("number", "World: camera height in metres, default 2.2; 60 or more looks from the air"),
            colour=("string", "Model: colour such as #c04020")),
            "render", "Render {source} to renders/{name}.png", "renders/{}.png", 7200, before=make_room))
    return out


HINT = """
You can also make 3D models, physics simulations and landscapes, but the 3D studio for that is \
not installed yet. If the user wants one, tell them to press "Install the 3D studio" in Settings."""


class Installer:
    """Installs in the background, so the page stays usable."""

    def __init__(self, changed, job=None):
        self.job = job or install                # job(say, cancel) returns what to tell the user
        self.changed, self.text, self.running = changed, "", False
        self.cancel = threading.Event()

    def start(self):
        if self.running:
            raise ToolError("Already installing.")
        self.running = True
        self.cancel.clear()
        threading.Thread(target=self.work, daemon=True).start()

    def say(self, text):
        self.text = text + " …"
        self.changed()

    def work(self):
        try:
            self.text = self.job(self.say, self.cancel)
        except Exception as e:
            self.text = str(e) or "Cancelled."
        self.running = False
        self.changed()
