"""Render the bot's artwork into assets/ with Blender.

Only needed to change the artwork; the bot itself just uses the images.

    pip install bpy pillow numpy scipy
    LETTER_FONT=Chango-Regular.ttf python art/render.py   # everything
    python art/render.py board avatar                     # only these

The look is a quilting bee. Cloth is a height map: each layer (a patch, a wing, a stripe) is a shape
with a printed fabric, puffed up away from its edges and puckered along them, then sewn down with
stitches that are real geometry. Letters are cut from felt. LETTER_FONT is their font: Chango, from
Google Fonts.
"""
import math
import os
import string
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import interpolate_bezier
from PIL import Image, ImageDraw
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT = os.getenv("LETTER_FONT", "Chango-Regular.ttf")
SAMPLES = int(os.getenv("SAMPLES", "64"))

# board.py places the letters and patches by these numbers
BOARD_SIZE, BOARD_SCALE = (1000, 750), 122  # pixels, and pixels per unit; a patch's side is one unit
LETTER_PIXELS = 220
PATCH_SCALE, PATCH_PIXELS = 100, 216
MARGIN = 0.1  # cloth that hangs over the picture's edge

TOMATO, NAVY, JADE, CREAM, YELLOW = "D63A2B", "1D2951", "8FC4A8", "FFF6E3", "F6BE2C"
SKY, PINK, GRASS, WHITE = "3C78C8", "EE8FA0", "2F8A4C", "FFFFFF"


def rgb(color):
    return np.array([int(color[i:i + 2], 16) / 255 for i in (0, 2, 4)])


# ---------------------------------------------------------------- printed fabrics

def solid(color):
    return lambda x, y: np.broadcast_to(rgb(color), (*x.shape, 3)).copy()


def ink(base, color, amount):
    return base + (rgb(color) - base) * np.clip(amount, 0, 1)[..., None]


def lattice(x, y, size):
    """Position inside each cell of a half-drop repeat, and a number for the cell."""
    row = np.floor(y / size)
    x = x + (row % 2) * size / 2
    column = np.floor(x / size)
    return x - (column + 0.5) * size, y - (row + 0.5) * size, (column * 3 + row * 5) % 7


def edge(distance, soft=0.008):
    return np.clip(0.5 - distance / soft, 0, 1)


def dots(ground, color, size=0.2, radius=0.042):
    def paint(x, y):
        u, v, _ = lattice(x, y, size)
        return ink(solid(ground)(x, y), color, edge(np.hypot(u, v) - radius))
    return paint


def flowers(ground, petals, middle, size=0.3, radius=0.075):
    def paint(x, y):
        u, v, cell = lattice(x, y, size)
        r, angle = np.hypot(u, v), np.arctan2(v, u) + cell
        cloth = ink(solid(ground)(x, y), petals, edge(r - radius * (0.72 + 0.28 * np.cos(5 * angle))))
        return ink(cloth, middle, edge(r - radius * 0.32))
    return paint


def stars(ground, color, size=0.27, radius=0.075):
    def paint(x, y):
        u, v, cell = lattice(x, y, size)
        angle = np.arctan2(v, u) + cell * 0.7
        return ink(solid(ground)(x, y), color, edge(np.hypot(u, v) - radius * (0.62 + 0.38 * np.cos(5 * angle)) ** 1.2))
    return paint


def sprigs(ground, color, size=0.3):
    def paint(x, y):
        u, v, cell = lattice(x, y, size)
        a = cell * 0.9
        u, v = u * np.cos(a) - v * np.sin(a), u * np.sin(a) + v * np.cos(a)
        stem = np.maximum(np.abs(u) - 0.008, np.abs(v) - 0.075)
        leaves = np.minimum(np.hypot((np.abs(u) - 0.035) / 1.7, v - 0.03), np.hypot((np.abs(u) - 0.035) / 1.7, v + 0.03)) - 0.018
        return ink(solid(ground)(x, y), color, edge(np.minimum(stem, leaves)))
    return paint


def gingham(ground, color, size=0.13):
    def paint(x, y):
        across, down = (edge(np.abs((t / size) % 2 - 1) - 0.5, 0.1) for t in (x, y))
        return ink(solid(ground)(x, y), color, (across + down) / 2)
    return paint


def stripes(ground, color, size=0.14, width=0.45):
    return lambda x, y: ink(solid(ground)(x, y), color, edge(np.abs((x / size) % 1 - 0.5) - width / 2, 0.08))


def plaid(ground, color, light):
    def paint(x, y):
        cloth = gingham(ground, color, 0.22)(x, y)
        for t in (x, y):
            cloth = ink(cloth, light, 0.8 * edge(np.abs((t / 0.44) % 1 - 0.5) - 0.03, 0.03))
        return cloth
    return paint


# ---------------------------------------------------------------- cloth

def hexagon(x=0, y=0, radius=1.0):
    return [(x + radius * math.cos(math.radians(a)), y + radius * math.sin(math.radians(a))) for a in range(0, 360, 60)]


def oval(x, y, width, height, turn=0, pinch=0.0, count=120):
    """An ellipse, turned by degrees. Pinch narrows its lower end into a teardrop."""
    points, turn = [], math.radians(turn)
    for i in range(count):
        a = 2 * math.pi * i / count
        v = math.sin(a) * height
        u = math.cos(a) * width * (1 + pinch * math.sin(a))
        points.append((x + u * math.cos(turn) - v * math.sin(turn), y + u * math.sin(turn) + v * math.cos(turn)))
    return points


def resample(points, step, closed):
    points = np.array(points + points[:1] if closed else points, float)
    lengths = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
    at = np.linspace(0, lengths[-1], max(2, round(lengths[-1] / step) + 1))
    return np.stack([np.interp(at, lengths, points[:, i]) for i in (0, 1)], 1)


def inset(points, distance):
    """Move a closed convex-ish outline inwards."""
    middle = np.mean(points, 0)
    points = resample(points, 0.02, True)[:-1]
    ahead = np.roll(points, -2, 0) - np.roll(points, 2, 0)
    normal = np.stack([-ahead[:, 1], ahead[:, 0]], 1) / np.hypot(*ahead.T)[:, None]
    if np.sum(normal * (middle - points)) < 0:
        normal = -normal
    return [tuple(p) for p in points + normal * distance]


class Cloth:
    """A height map with a print on it, width by height units around the origin."""

    def __init__(self, width, height, detail=200):
        self.width, self.height, self.detail = width, height, detail
        self.columns, self.rows = round(width * detail), round(height * detail)
        self.x, self.y = np.meshgrid((np.arange(self.columns) + 0.5) / detail - width / 2,
                                     height / 2 - (np.arange(self.rows) + 0.5) / detail)
        self.z = np.zeros_like(self.x)
        self.color = np.ones((*self.x.shape, 3))
        self.covered = np.zeros(self.x.shape, bool)
        self.threads = []
        self.random = np.random.default_rng(7)

    def noise(self, size):
        field = gaussian_filter(self.random.standard_normal(self.x.shape), size * self.detail, mode="wrap")
        return field / field.std()

    def mask(self, outline):
        big = Image.new("L", (self.columns * 2, self.rows * 2))
        ImageDraw.Draw(big).polygon([((x + self.width / 2) * self.detail * 2, (self.height / 2 - y) * self.detail * 2)
                                     for x, y in outline], fill=255)
        return np.asarray(big.resize((self.columns, self.rows), Image.BOX), float) / 255

    def ground(self, fabric, spacing=0.75, thread=CREAM):
        """Cover everything with cloth, quilted in diamonds unless spacing is None."""
        for sign in (1, -1) if spacing else ():
            t = (self.x + sign * self.y) / math.sqrt(2)
            far = np.abs((t / spacing) % 1 - 0.5) * -spacing + spacing / 2
            self.z += 0.035 * (1 - np.exp(-far / 0.09))
            reach = self.width + self.height
            for i in range(-math.ceil(reach / spacing), math.ceil(reach / spacing)):
                c = i * spacing * math.sqrt(2)
                self.stitch([(-reach, (c + reach) * sign), (reach, (c - reach) * sign)], thread, length=0.075, gap=0.06, thick=0.008)
        self.z += 0.006 * self.noise(0.05)
        self.color = fabric(self.x, self.y)
        self.covered[:] = True

    def patch(self, outline, fabric, lift=0.05, puff=0.1, soft=0.16, pucker=0.012, turn=0, shift=(0, 0), only=None):
        """Lay a shape of fabric on the cloth, padded in the middle. only keeps it within another shape."""
        mask = self.mask(outline)
        if only is not None:
            mask = mask * self.mask(only)
        inside = distance_transform_edt(mask > 0.5) / self.detail
        base = gaussian_filter(self.z, 0.12 * self.detail)
        folds = self.noise(0.022) * np.exp(-inside / 0.13) * np.clip(inside / 0.03, 0, 1)
        z = base + lift + puff * (1 - np.exp(-inside / soft)) + pucker * folds + 0.004 * self.noise(0.06)
        self.z = self.z * (1 - mask) + z * mask
        a = math.radians(turn)
        u, v = self.x * math.cos(a) + self.y * math.sin(a), -self.x * math.sin(a) + self.y * math.cos(a)
        self.color += (fabric(u + shift[0], v + shift[1]) - self.color) * mask[..., None]
        self.covered |= mask > 0.5
        self.threads = [thread for thread in self.threads if not self.hides(mask, (thread[0] + thread[1]) / 2)]

    def hides(self, mask, point):
        column, row = round((point[0] + self.width / 2) * self.detail), round((self.height / 2 - point[1]) * self.detail)
        return 0 <= row < self.rows and 0 <= column < self.columns and mask[row, column] > 0.5

    def stitch(self, path, color, closed=False, length=0.085, gap=0.06, thick=0.012):
        """Running stitches along a path."""
        points = resample(path, 0.01, closed)
        step, on = round((length + gap) * 100), round(length * 100)
        for i in range(0, len(points) - on, step):
            self.threads.append((points[i], points[i + on], thick, color))

    def whip(self, outline, color, step=0.1, length=0.075, thick=0.01):
        """Short stitches over a shape's edge."""
        outer, inner = resample(outline, step, True)[:-1], np.array(inset(outline, length))
        for point in outer:
            near = inner[np.argmin(np.hypot(*(inner - point).T))]
            self.threads.append((point - (near - point) * 0.15, near, thick, color))

    def level(self, points):
        x, y = np.asarray(points).T
        at = [(self.height / 2 - y) * self.detail - 0.5, (x + self.width / 2) * self.detail - 0.5]
        return map_coordinates(self.z, at, order=1, mode="nearest")

    def build(self):
        """Turn the height map and the threads into Blender objects."""
        verts = np.stack([self.x, self.y, self.z], -1).reshape(-1, 3)
        index = np.arange(self.rows * self.columns).reshape(self.rows, self.columns)
        keep = self.covered[:-1, :-1] & self.covered[1:, 1:] & self.covered[:-1, 1:] & self.covered[1:, :-1]
        quads = np.stack([index[1:, :-1], index[1:, 1:], index[:-1, 1:], index[:-1, :-1]], -1)[keep]
        uv = np.stack([self.x / self.width + 0.5, self.y / self.height + 0.5], -1).reshape(-1, 2)
        obj = mesh_object("Cloth", verts, quads, cloth_material(self.color))
        layer = obj.data.uv_layers.new(name="UV")
        layer.data.foreach_set("uv", uv[quads.ravel()].ravel().astype(np.float32))
        build_threads([(a, b, self.level(a + (b - a) * STEPS), thick, color) for a, b, thick, color in self.threads
                       if abs(a[0]) < self.width / 2 and abs(a[1]) < self.height / 2])


def mesh_object(name, verts, faces, mat):
    mesh = bpy.data.meshes.new(name)
    faces, sides = np.asarray(faces, np.int32), np.shape(faces)[1]
    mesh.vertices.add(len(verts))
    mesh.vertices.foreach_set("co", np.asarray(verts, np.float32).ravel())
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.ravel())
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set("loop_start", np.arange(0, faces.size, sides, dtype=np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    mesh.update(calc_edges=True)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


STEPS = np.linspace(0, 1, 10)[:, None]


def build_threads(threads):
    """Each stitch lies on the cloth and dives into it at both ends. levels are the heights under it."""
    rings, sides = len(STEPS), 8
    by_color = {}
    for a, b, levels, thick, color in threads:
        along = np.array([*(b - a), 0]) / np.hypot(*(b - a))
        side, up = np.array([-along[1], along[0], 0]), np.array([0, 0, 1])
        ends = np.sin(math.pi * STEPS)[:, 0]
        # Pulled tight: straight over dips, but never under a bump
        height = np.maximum(levels, np.linspace(levels[0], levels[-1], rings)) + thick * (1.6 * np.minimum(ends * 1.8, 1) - 0.9)
        middle = np.column_stack([a + (b - a) * STEPS, height])
        width = thick * (0.7 + 0.3 * np.minimum(ends * 2.5, 1))
        angle = np.linspace(0, 2 * math.pi, sides, endpoint=False)
        circle = np.cos(angle)[:, None] * side + np.sin(angle)[:, None] * up
        verts, faces = by_color.setdefault(color, ([], []))
        first = len(verts) * rings * sides
        verts.append((middle[:, None] + circle[None] * width[:, None, None]).reshape(-1, 3))
        for r in range(rings - 1):
            for s in range(sides):
                n = (s + 1) % sides
                faces.append([first + r * sides + s, first + r * sides + n, first + (r + 1) * sides + n, first + (r + 1) * sides + s])
    for color, (verts, faces) in by_color.items():
        mesh_object("Thread", np.concatenate(verts), faces, material(color, 0.7))


# ---------------------------------------------------------------- scene

def linear(color):
    return [((c + 0.055) / 1.055) ** 2.4 for c in rgb(color)]


def material(color, roughness=0.8, metallic=0.0, fuzz=0.0):
    mat = bpy.data.materials.new(color)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*linear(color), 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    if fuzz:
        shader.inputs["Sheen Weight"].default_value = 0.25
        bump(mat, "ShaderNodeTexNoise", fuzz, Scale=38, Detail=8, Roughness=0.8)
    return mat


def bump(mat, kind, strength, **settings):
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    coords, texture, node = nodes.new("ShaderNodeTexCoord"), nodes.new(kind), nodes.new("ShaderNodeBump")
    for name, value in settings.items():
        texture.inputs[name].default_value = value
    node.inputs["Strength"].default_value, node.inputs["Distance"].default_value = strength, 0.02
    links.new(coords.outputs["Object"], texture.inputs["Vector"])
    links.new(texture.outputs[0], node.inputs["Height"])
    links.new(node.outputs[0], nodes["Principled BSDF"].inputs["Normal"])


def cloth_material(color):
    mat = material(WHITE, 0.9, fuzz=0.22)
    # The weave: threads a little lighter and darker, over and under
    rows, columns = color.shape[:2]
    weave = 1 + 0.035 * np.sin(np.arange(columns) * 2.1)[None] * np.sin(np.arange(rows) * 2.1)[:, None]
    pixels = np.ones((rows, columns, 4), np.float32)
    pixels[..., :3] = np.clip(color * weave[..., None], 0, 1)
    image = bpy.data.images.new("Print", columns, rows)
    image.pixels.foreach_set(pixels[::-1].ravel())
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    mat.node_tree.links.new(node.outputs["Color"], mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    return mat


def new_scene(width, height, scale, transparent=False):
    """Look straight down on the table. scale is in pixels per unit."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples, scene.cycles.use_denoising = SAMPLES, True
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.film_transparent = transparent
    scene.view_settings.view_transform = "Standard"
    scene.world = bpy.data.worlds.new("World")
    scene.world.use_nodes = True
    sky = scene.world.node_tree.nodes["Background"].inputs
    sky[0].default_value, sky[1].default_value = (0.86, 0.93, 1, 1), 0.42
    bpy.ops.object.light_add(type="SUN")
    light = bpy.context.object
    light.data.energy, light.data.angle, light.data.color = 2.9, 0.12, (1, 0.95, 0.86)
    light.rotation_euler = Vector((0.75, -0.75, -1)).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.object.camera_add(location=(0, 0, 10))
    bpy.context.object.data.type = "ORTHO"
    bpy.context.object.data.ortho_scale = max(width, height) / scale
    scene.camera = bpy.context.object


def shadow_catcher():
    bpy.ops.mesh.primitive_plane_add(size=20)
    bpy.context.object.is_shadow_catcher = True


def save(name):
    path = ASSETS / name
    with tempfile.TemporaryDirectory() as folder:
        bpy.context.scene.render.filepath = f"{folder}/render.png"
        bpy.ops.render.render(write_still=True)
        image = Image.open(f"{folder}/render.png")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".jpg":
            image.convert("RGB").save(path, quality=90, optimize=True)
        else:
            image.save(path, optimize=True)
    print("saved", path)


# ---------------------------------------------------------------- things on the table

def shape(kind, mat, location, rotation=(0, 0, 0), bevel=0.0, **size):
    getattr(bpy.ops.mesh, f"primitive_{kind}_add")(location=location, rotation=rotation, **size)
    obj = bpy.context.object
    obj.data.materials.append(mat)
    if bevel:
        modifier = obj.modifiers.new("Bevel", "BEVEL")
        modifier.width, modifier.segments = bevel, 4
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(50))
    return obj


def cord(points, radius, mat):
    curve = bpy.data.curves.new("Cord", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution, curve.use_fill_caps = "3D", radius, 4, True
    spline = curve.splines.new("NURBS")
    spline.points.add(len(points) - 1)
    for point, position in zip(spline.points, points):
        point.co = (*position, 1)
    spline.use_endpoint_u, spline.order_u, spline.resolution_u = True, 4, 16
    curve.materials.append(mat)
    bpy.context.collection.objects.link(bpy.data.objects.new("Cord", curve))


def spool(x, y, turn, color):
    a, z = math.radians(turn), 0.5
    along = Vector((math.cos(a), math.sin(a), 0))
    lying = (0, math.pi / 2, a)
    wood, thread = material("C98F55", 0.55), material(color, 0.65)
    for side in (-1, 1):
        shape("cylinder", wood, Vector((x, y, z)) + along * 0.5 * side, lying, 0.03, radius=0.36, depth=0.13, vertices=64)
    shape("cylinder", thread, (x, y, z), lying, radius=0.25, depth=0.9, vertices=48)
    for i in range(21):
        shape("torus", thread, Vector((x, y, z)) + along * (i - 10) * 0.041, lying, major_radius=0.265, minor_radius=0.024,
              major_segments=48, minor_segments=8)


def button(x, y, size, color):
    mat = material(color, 0.3)
    disc = shape("cylinder", mat, (x, y, 0.13), bevel=0.02, radius=size, depth=0.07, vertices=64)
    for i in range(4):
        a = math.radians(45 + 90 * i)
        hole = shape("cylinder", mat, (x + math.cos(a) * size * 0.3, y + math.sin(a) * size * 0.3, 0.13), radius=size * 0.12, depth=1)
        cut = disc.modifiers.new("Hole", "BOOLEAN")
        cut.object, cut.operation = hole, "DIFFERENCE"
        hole.hide_render = True
    shape("torus", mat, (x, y, 0.165), major_radius=size * 0.86, minor_radius=size * 0.1, major_segments=64)


def pin(x, y, turn, color):
    a = math.radians(turn)
    steel = material("D5DAE0", 0.25, 1.0)
    cord([(x, y, 0.2), (x + math.cos(a) * 0.5, y + math.sin(a) * 0.5, 0.17), (x + math.cos(a), y + math.sin(a), 0.1)], 0.016, steel)
    shape("uv_sphere", material(color, 0.15), (x, y, 0.2), radius=0.085, segments=32, ring_count=16)


# ---------------------------------------------------------------- pictures

PETALS = [flowers(CREAM, SKY, YELLOW, 0.34, 0.06), dots(CREAM, PINK, 0.22, 0.03), sprigs(CREAM, "6FB585", 0.32),
          stars(CREAM, "F0B64A", 0.32, 0.06), flowers(CREAM, PINK, TOMATO, 0.34, 0.06), dots(CREAM, "7FA9DE", 0.22, 0.03)]

# In the order of FABRICS in board.py: each matches the emoji beside its player's name
FABRICS = {
    "red": dots(TOMATO, WHITE, 0.26, 0.05),
    "blue": flowers("2F6FD0", WHITE, YELLOW, 0.36, 0.1),
    "yellow": gingham("FFE48A", "F2A900", 0.15),
    "green": sprigs("2E9A4B", "E9FFD8", 0.32),
    "purple": stripes("8A4FC0", "E9D5FA", 0.2, 0.3),
    "orange": flowers("F0801F", "FFF1D8", "B53A12", 0.36, 0.1),
    "brown": plaid("A8683A", "6B3A1C", "F3DDBC"),
    "black": stars("23232B", "FFFFFF", 0.32, 0.085),
    "white": sprigs("FBFAF6", "8E97A8", 0.32),
}


def flower_centers():
    """The center patch, then the outer ones clockwise from the top."""
    side = math.sqrt(3)
    return [(0.0, 0.0)] + [(side * math.cos(math.radians(a)), side * math.sin(math.radians(a))) for a in (90, 30, -30, -90, -150, 150)]


def render_board():
    width, height = (pixels / BOARD_SCALE for pixels in BOARD_SIZE)
    new_scene(*BOARD_SIZE, BOARD_SCALE)
    cloth = Cloth(width + MARGIN, height + MARGIN)
    cloth.ground(solid(JADE))
    for i, (x, y) in enumerate(flower_centers()):
        fabric = PETALS[i - 1] if i else dots(TOMATO, "E25446", 0.18, 0.03)
        cloth.patch(hexagon(x, y), fabric, puff=0.13, turn=17 * i)
        cloth.stitch(inset(hexagon(x, y), 0.1), NAVY if i else CREAM, closed=True)
    cloth.build()
    spool(-3.3, 2.0, 62, TOMATO)
    cord([(-3.2, 1.6, 0.3), (-3.65, 0.9, 0.06), (-2.9, 0.3, 0.06), (-3.6, -0.5, 0.06), (-3.1, -1.3, 0.06), (-3.55, -1.75, 0.1)],
         0.014, material(TOMATO, 0.7))
    cord([(-3.62, -1.6, 0.1), (-3.3, -2.1, 0.12), (-2.98, -2.6, 0.08)], 0.026, material("D5DAE0", 0.25, 1.0))
    button(3.35, -2.25, 0.36, YELLOW)
    button(2.75, -2.65, 0.22, NAVY)
    button(3.6, -1.5, 0.2, CREAM)
    pin(3.5, 2.4, -128, TOMATO)
    pin(3.1, 2.55, -118, YELLOW)
    save("board.jpg")


def letter(text_body, color, thread, size=1.5, x=0.0, y=0.0, base=0.0):
    """A felt letter, whip-stitched on."""
    bpy.ops.object.text_add()
    text = bpy.context.object
    text.data.body, text.data.font, text.data.size = text_body, bpy.data.fonts.load(FONT), size
    text.data.align_x = "CENTER"
    bpy.context.view_layer.update()
    corners = [Vector(c) for c in text.bound_box]
    middle = sum(corners, Vector()) / 8
    text.location = (x - middle.x, y - middle.y, base + 0.03)
    text.data.extrude, text.data.bevel_depth, text.data.bevel_resolution = 0.03, 0.014, 3
    text.data.materials.append(material(color, 0.95, fuzz=0.5))
    copy = text.copy()
    copy.data = text.data.copy()
    bpy.context.collection.objects.link(copy)
    bpy.ops.object.select_all(action="DESELECT")
    copy.select_set(True)
    bpy.context.view_layer.objects.active = copy
    bpy.ops.object.convert(target="CURVE")
    stitches, top = [], base + 0.076
    for spline in bpy.context.object.data.splines:
        points = []
        knots = list(spline.bezier_points)
        for a, b in zip(knots, knots[1:] + knots[:1]):
            points += [(p.x + text.location.x, p.y + text.location.y) for p in
                       interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, 12)[:-1]]
        outline = resample(points, 0.02, True)[:-1]
        ahead = np.roll(outline, -2, 0) - np.roll(outline, 2, 0)
        # Fonts wind outlines and holes opposite ways, so the letter is always on the same side
        normal = np.stack([ahead[:, 1], -ahead[:, 0]], 1) / np.maximum(np.hypot(*ahead.T), 1e-6)[:, None]
        for i in range(0, len(outline) - 2, 6):
            stitches.append((outline[i] - normal[i] * 0.015, outline[i] + normal[i] * 0.06, np.full(len(STEPS), top), 0.009, thread))
    bpy.data.objects.remove(bpy.context.object)
    build_threads(stitches)


def render_letters():
    for folder, color, thread in (("petal", NAVY, "8FA6E0"), ("center", CREAM, "E8A79B")):
        for character in os.getenv("LETTERS", string.ascii_uppercase):
            new_scene(LETTER_PIXELS, LETTER_PIXELS, BOARD_SCALE, transparent=True)
            shadow_catcher()
            letter(character, color, thread)
            save(f"letters/{folder}/{character}.png")


def render_patches():
    """The patches of the quilt that a game sews together, two cuts of each fabric."""
    for name, fabric in FABRICS.items():
        for cut in (0, 1):
            new_scene(PATCH_PIXELS, PATCH_PIXELS, PATCH_SCALE, transparent=True)
            cloth = Cloth(2.16, 2.16)
            cloth.random = np.random.default_rng(cut)
            cloth.patch(hexagon(), fabric, lift=0, puff=0.2, pucker=0.022, turn=cut * 60, shift=(cut * 0.13, cut * 0.07))
            cloth.stitch(inset(hexagon(), 0.12), NAVY if name in ("white", "yellow") else CREAM, closed=True, length=0.1, gap=0.075, thick=0.018)
            cloth.build()
            save(f"patches/{name}{cut}.png")


def render_cloth():
    new_scene(1000, 625, 100)
    cloth = Cloth(10 + MARGIN, 6.25 + MARGIN)
    cloth.ground(solid(JADE), 0.6, "79B395")  # Faint, so that the chalk marks show
    cloth.build()
    save("cloth.jpg")


def turned(points, x, y, scale, turn):
    a = math.radians(turn)
    return [(x + scale * (u * math.cos(a) - v * math.sin(a)), y + scale * (u * math.sin(a) + v * math.cos(a))) for u, v in points]


def bee(cloth, x, y, scale, turn=0, crown=False, bold=1.0):
    """A bee seen from above, flying up the page before it is turned, cut from felt and scraps."""
    def at(points):
        return turned(points, x, y, scale, turn)
    k = scale * bold
    for side in (-1, 1):
        for wing, fabric in ((oval(side * 0.62, -0.12, 0.27, 0.5, side * -118, 0.25), gingham(WHITE, "A9C8F0", 0.1 * scale)),
                             (oval(side * 0.78, 0.38, 0.36, 0.72, side * -72, 0.3), dots(WHITE, "8DB4EA", 0.2 * scale, 0.04 * scale))):
            cloth.patch(at(wing), fabric, lift=0.05 * scale, puff=0.09 * scale, soft=0.12 * scale)
            cloth.whip(at(wing), NAVY, 0.12 * k, 0.07 * k, 0.012 * k)
    body = oval(0, -0.38, 0.5, 0.88, 0, 0.18)
    cloth.patch(at(body), solid(YELLOW), lift=0.09 * scale, puff=0.2 * scale, soft=0.2 * scale)
    for low, high in ((-0.02, 0.2), (-0.5, -0.26), (-0.98, -0.74)):
        band = [(-1, low), (0, low - 0.09), (1, low), (1, high), (0, high - 0.09), (-1, high)]
        cloth.patch(at(band), solid(NAVY), lift=0.03 * scale, puff=0.03 * scale, soft=0.05 * scale, only=at(body))
    cloth.whip(at(body), CREAM, 0.13 * k, 0.07 * k, 0.012 * k)
    for side in (-1, 1):
        feeler = [(side * (0.1 + 0.3 * t ** 1.6), 0.78 + 0.5 * t - 0.12 * t ** 3) for t in np.linspace(0, 1, 20)]
        cloth.stitch(at(feeler), NAVY, length=0.11 * scale, gap=0.02 * scale, thick=0.03 * scale)
        cloth.patch(at(oval(side * 0.42, 1.17, 0.095, 0.095)), solid(YELLOW), lift=0.04 * scale, puff=0.06 * scale, soft=0.05 * scale)
    head = oval(0, 0.6, 0.37, 0.32)
    cloth.patch(at(head), solid(NAVY), lift=0.07 * scale, puff=0.14 * scale, soft=0.14 * scale)
    for side in (-1, 1):
        cloth.patch(at(oval(side * 0.17, 0.68, 0.085, 0.1)), solid(WHITE), lift=0.02, puff=0.03 * scale, soft=0.04 * scale)
        cloth.patch(at(oval(side * 0.155, 0.71, 0.042, 0.05)), solid(NAVY), lift=0.01, puff=0.01, soft=0.03)
    if crown:
        points = [(-0.36, 0.86), (-0.46, 1.36), (-0.2, 1.12), (0, 1.5), (0.2, 1.12), (0.46, 1.36), (0.36, 0.86)]
        cloth.patch(at(points), solid(YELLOW), lift=0.1 * scale, puff=0.06 * scale, soft=0.06 * scale)
        cloth.whip(at(points), TOMATO, 0.12 * k, 0.06 * k, 0.012 * k)
        for u, v in ((-0.46, 1.38), (0, 1.52), (0.46, 1.38)):
            cloth.patch(at(oval(u, v, 0.08, 0.08)), solid(SKY), lift=0.05 * scale, puff=0.05 * scale, soft=0.05 * scale)


def loop_trail(cloth, points, scale=1.0):
    """The path a bee flew, in thick running stitches through some points."""
    t = np.linspace(0, 1, 400)
    n = len(points) - 1
    path = [sum(math.comb(n, i) * u ** i * (1 - u) ** (n - i) * np.array(p) for i, p in enumerate(points)) for u in t]
    cloth.stitch([tuple(p) for p in path], CREAM, length=0.2 * scale, gap=0.13 * scale, thick=0.032 * scale)


def render_avatar():
    new_scene(1024, 1024, 256)
    cloth = Cloth(4 + MARGIN, 4 + MARGIN, 256)
    cloth.ground(dots(TOMATO, "DE4A3B", 0.36, 0.06), None)
    loop_trail(cloth, [(1.35, -1.2), (0.3, -2.1), (-1.5, -1.75), (-0.5, -0.95)])
    bee(cloth, 0.05, 0.15, 1.05, -32, bold=1.25)
    cloth.build()
    save("avatar.png")


def render_bee():
    """Sewn on the patches of pangrams."""
    new_scene(160, 160, 60, transparent=True)
    shadow_catcher()
    cloth = Cloth(160 / 60, 160 / 60)
    bee(cloth, -0.08, -0.03, 0.8, -32, bold=1.6)
    cloth.build()
    save("bee.png")


def render_queen_bee():
    scale = 125
    new_scene(1000, 560, scale)
    cloth = Cloth(8 + MARGIN, 4.48 + MARGIN)
    cloth.ground(solid(NAVY), 0.8)
    fabrics = list(FABRICS.values())
    side = math.sqrt(3) * 0.62
    ring = [(side * math.cos(math.radians(a)), side * math.sin(math.radians(a))) for a in range(30, 390, 60)]
    for flower, fx in enumerate((-3.05, 3.05)):
        for i, (x, y) in enumerate([(0, 0), *ring]):
            outline = hexagon(fx + x, y, 0.62)
            cloth.patch(outline, solid(YELLOW) if i == 0 else fabrics[(i + flower * 2 - 1) % 6], puff=0.09, turn=20 * i)
            cloth.stitch(inset(outline, 0.08), CREAM, closed=True, length=0.07, gap=0.05, thick=0.01)
    outline = hexagon(0, 0, 2.05)
    cloth.patch(outline, dots(TOMATO, "E25446", 0.22, 0.035), puff=0.16)
    cloth.stitch(inset(outline, 0.13), CREAM, closed=True, length=0.12, gap=0.08, thick=0.018)
    bee(cloth, 0, -0.12, 1.12, 0, crown=True)
    cloth.build()
    save("queen_bee.jpg")


def render_ribbon():
    """A county fair rosette for the leaderboard."""
    new_scene(400, 400, 100, transparent=True)
    shadow_catcher()
    cloth = Cloth(4, 4)
    for turn, fabric in ((16, solid(SKY)), (-16, stripes(SKY, CREAM, 0.42, 0.35))):
        tail = turned([(-0.36, 0), (-0.42, -2.0), (0, -1.72), (0.42, -2.0), (0.36, 0)], 0, 0.1, 1, turn)
        cloth.patch(tail, fabric, puff=0.04, turn=turn)
    x, y = cloth.x, cloth.y - 0.45
    r, angle = np.hypot(x, y), np.arctan2(y, x)
    for radius, pleats, color, shade in ((1.4, 26, SKY, "2A5CA3"), (1.02, 22, CREAM, "E4D5B8")):
        rim = [(radius * (1 + 0.025 * math.cos(pleats * a)) * math.cos(a), 0.45 + radius * (1 + 0.025 * math.cos(pleats * a)) * math.sin(a))
               for a in np.linspace(0, 2 * math.pi, 720, endpoint=False)]
        cloth.patch(rim, solid(color), lift=0.08, puff=0.03)
        folds = cloth.mask(rim) * np.clip((r - 0.4) / 0.5, 0, 1) * np.cos(pleats * angle + 0.6 * np.sin(angle * 3))
        cloth.z += 0.05 * folds
        cloth.color = ink(cloth.color, shade, 0.5 * np.clip(-folds, 0, 1))
    middle = oval(0, 0.45, 0.68, 0.68)
    cloth.patch(middle, solid(TOMATO), lift=0.1, puff=0.1)
    cloth.stitch(inset(middle, 0.08), CREAM, closed=True, thick=0.016)
    bee(cloth, -0.02, 0.44, 0.43, -32, bold=1.4)
    cloth.build()
    save("ribbon.png")


RENDERERS = {"board": render_board, "letters": render_letters, "patches": render_patches, "cloth": render_cloth,
             "avatar": render_avatar, "bee": render_bee, "queen_bee": render_queen_bee, "ribbon": render_ribbon}

if __name__ == "__main__":
    for name in sys.argv[1:] or RENDERERS:
        RENDERERS[name]()
