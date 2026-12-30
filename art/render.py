"""Render the bot's artwork into assets/ with Blender.

Only needed to change the artwork; the bot itself just uses the images.

    pip install bpy pillow
    python art/render.py                # everything
    python art/render.py board avatar   # only these

LETTER_FONT can point to a bold font file for the letters.
"""
import json
import math
import os
import string
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector
from PIL import Image

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT = os.getenv("LETTER_FONT", "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf")

# The board and the letters share this camera, so a letter fits on any tile
TILT = math.radians(18)
BOARD_PIXELS, BOARD_UNITS = 800, 6.3
SPRITE_PIXELS = 240
SPACING = 1.84
TILE_TOP = 0.4

GOLD, CREAM, AMBER = "F7B813", "FFF1D2", "D98A0B"
BROWN, WHITE = "2B1608", "FFFFFF"


def material(name, color, roughness=0.35, metallic=0.0, alpha=1.0, coat=0.0):
    rgb = [((int(color[i:i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (0, 2, 4)]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*rgb, 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Alpha"].default_value = alpha
    shader.inputs["Coat Weight"].default_value = coat
    return mat


def finish(mat, parent=None, smooth=True):
    """Give the object just added its material, shading and parent."""
    obj = bpy.context.object
    obj.data.materials.append(mat)
    if smooth:
        bpy.ops.object.shade_smooth()
    obj.parent = parent
    return obj


def new_scene(width, height, samples, transparent=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.film_transparent = transparent
    scene.view_settings.view_transform = "Standard"
    scene.world = bpy.data.worlds.new("World")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (1, 0.95, 0.88, 1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.55
    return scene


def sun(strength, direction, angle=0.35):
    bpy.ops.object.light_add(type="SUN")
    light = bpy.context.object
    light.data.energy, light.data.angle = strength, angle
    light.rotation_euler = Vector(direction).to_track_quat("-Z", "Y").to_euler()


def camera(position, target, ortho=None, lens=60):
    bpy.ops.object.camera_add(location=position)
    cam = bpy.context.object
    cam.rotation_euler = (Vector(target) - Vector(position)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    if ortho:
        cam.data.type, cam.data.ortho_scale = "ORTHO", ortho
    bpy.context.scene.camera = cam


def board_camera(target, units):
    back = Vector((0, -math.sin(TILT), math.cos(TILT)))
    camera(Vector(target) + back * 12, target, ortho=units)


def save(path, quality=90):
    with tempfile.TemporaryDirectory() as folder:
        bpy.context.scene.render.filepath = f"{folder}/render.png"
        bpy.ops.render.render(write_still=True)
        image = Image.open(f"{folder}/render.png")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".jpg":
            image.convert("RGB").save(path, quality=quality, optimize=True)
        else:
            image.save(path, optimize=True)
    print("saved", path)


def hexagon(x, y, mat, top=TILE_TOP, depth=0.8, radius=1.0, parent=None):
    bpy.ops.mesh.primitive_cylinder_add(vertices=6, radius=radius, depth=depth,
                                        location=(x, y, top - depth / 2), rotation=(0, 0, math.radians(30)))
    obj = finish(mat, parent, smooth=False)
    bevel = obj.modifiers.new("Bevel", "BEVEL")
    bevel.width, bevel.segments = 0.12, 6
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(40))
    return obj


def tile_centers():
    """The center tile, then the outer ones clockwise from the top."""
    return [(0.0, 0.0)] + [
        (SPACING * math.cos(math.radians(a)), SPACING * math.sin(math.radians(a))) for a in (90, 30, -30, -90, -150, 150)
    ]


def render_board():
    new_scene(BOARD_PIXELS, BOARD_PIXELS, 64)
    sun(1.9, (0.5, 0.6, -1))
    bpy.ops.mesh.primitive_plane_add(size=40)
    finish(material("Honey", AMBER, 0.5), smooth=False)
    gold, cream = material("Gold", GOLD, 0.25, coat=0.6), material("Cream", CREAM, 0.35, coat=0.3)
    centers = tile_centers()
    for i, (x, y) in enumerate(centers):
        hexagon(x, y, cream if i else gold)
    board_camera((0, 0, TILE_TOP), BOARD_UNITS)
    save(ASSETS / "board.png")

    scale = BOARD_PIXELS / BOARD_UNITS
    layout = [[round(BOARD_PIXELS / 2 + x * scale), round(BOARD_PIXELS / 2 - y * math.cos(TILT) * scale)] for x, y in centers]
    (ASSETS / "layout.json").write_text(json.dumps(layout) + "\n")


def render_letters():
    for letter in string.ascii_uppercase:
        new_scene(SPRITE_PIXELS, SPRITE_PIXELS, 48, transparent=True)
        sun(1.9, (0.5, 0.6, -1))
        bpy.ops.mesh.primitive_plane_add(size=6)
        bpy.context.object.is_shadow_catcher = True
        bpy.ops.object.text_add()
        text = bpy.context.object
        text.data.body = letter
        text.data.font = bpy.data.fonts.load(FONT)
        text.data.size, text.data.extrude, text.data.bevel_depth, text.data.bevel_resolution = 1.45, 0.07, 0.02, 3
        text.data.materials.append(material("Chocolate", BROWN, 0.45))
        bpy.context.view_layer.update()
        corners = [Vector(c) for c in text.bound_box]
        middle = sum(corners, Vector()) / 8
        text.location = (-middle.x, -middle.y, 0.09)
        board_camera((0, 0, 0), SPRITE_PIXELS * BOARD_UNITS / BOARD_PIXELS)
        save(ASSETS / "letters" / f"{letter}.png")


def ellipsoid(mat, location, scale, parent=None, rotation=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, location=location, rotation=rotation)
    bpy.context.object.scale = scale
    return finish(mat, parent)


def tube(points, radius, mat, parent=None):
    curve = bpy.data.curves.new("Tube", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution, curve.use_fill_caps = "3D", radius, 6, True
    spline = curve.splines.new("NURBS")
    spline.points.add(len(points) - 1)
    for point, position in zip(spline.points, points):
        point.co = (*position, 1)
    spline.use_endpoint_u, spline.order_u = True, 3
    obj = bpy.data.objects.new("Tube", curve)
    bpy.context.collection.objects.link(obj)
    curve.materials.append(mat)
    obj.parent = parent
    return obj


def lathe(profile, mat, parent=None, steps=96):
    """Spin (radius, height) points around the vertical axis."""
    verts, faces = [], []
    for step in range(steps):
        angle = 2 * math.pi * step / steps
        verts += [(r * math.cos(angle), r * math.sin(angle), z) for r, z in profile]
    count = len(profile)
    for step in range(steps):
        for i in range(count - 1):
            a, b = step * count + i, (step + 1) % steps * count + i
            faces.append((a, b, b + 1, a + 1))
    mesh = bpy.data.meshes.new("Lathe")
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new("Lathe", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    finish(mat, parent)
    obj.modifiers.new("Smooth", "SUBSURF").render_levels = 2
    return obj


def bee(location=(0, 0, 0), scale=1.0, crown=False, turn=0):
    """A chubby bee facing -Y."""
    bpy.ops.object.empty_add(location=location, rotation=(0, 0, turn))
    root = bpy.context.object
    root.scale = (scale,) * 3
    yellow, dark = material("Bee", "FFC61A", 0.4, coat=0.3), material("Dark", BROWN, 0.35, coat=0.4)
    white, pink = material("White", WHITE, 0.2), material("Cheek", "FF8F6B", 0.6)
    wing = material("Wing", "E8F6FF", 0.1, alpha=0.6, coat=1.0)

    body = ellipsoid(yellow, (0, 0.75, 0), (0.95, 1.2, 0.92), root)
    # Paint the stripes on by position along the body, which local coordinates run from -1 to 1
    striped = yellow.copy()
    nodes, links = striped.node_tree.nodes, striped.node_tree.links
    coords, split, ramp = (nodes.new(f"ShaderNode{kind}") for kind in ("TexCoord", "SeparateXYZ", "ValToRGB"))
    ramp.color_ramp.interpolation = "CONSTANT"
    base = tuple(nodes["Principled BSDF"].inputs["Base Color"].default_value)
    black = tuple(dark.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value)
    elements = ramp.color_ramp.elements
    elements[0].color, elements[1].position, elements[1].color = base, 0.38, black
    for position, color in ((0.50, base), (0.62, black), (0.74, base), (0.86, black)):
        elements.new(position).color = color
    links.new(coords.outputs["Generated"], split.inputs[0])
    links.new(split.outputs["Y"], ramp.inputs[0])
    links.new(ramp.outputs[0], nodes["Principled BSDF"].inputs["Base Color"])
    body.data.materials[0] = striped

    ellipsoid(yellow, (0, -0.45, 0.22), (0.82, 0.72, 0.76), root)
    for side in (-1, 1):
        ellipsoid(dark, (side * 0.33, -1.06, 0.34), (0.15, 0.1, 0.2), root)
        ellipsoid(white, (side * 0.33 + 0.05, -1.155, 0.42), (0.05, 0.03, 0.06), root)
        ellipsoid(pink, (side * 0.54, -0.93, 0.06), (0.13, 0.07, 0.09), root)
        tube([(side * 0.22, -0.5, 0.9), (side * 0.3, -0.62, 1.3), (side * 0.55, -0.8, 1.45)], 0.04, dark, root)
        ellipsoid(dark, (side * 0.55, -0.8, 1.45), (0.1, 0.1, 0.1), root)
        ellipsoid(wing, (side * 1.0, 0.75, 1.15), (0.85, 0.5, 0.06), root, (0.25, side * -0.6, side * 0.35))
        ellipsoid(wing, (side * 0.85, 1.25, 0.9), (0.6, 0.36, 0.05), root, (0.25, side * -0.4, side * -0.2))
    tube([(-0.17, -1.13, 0.1), (0, -1.2, -0.03), (0.17, -1.13, 0.1)], 0.03, dark, root)
    if crown:
        gold = material("Crown", "FFC93C", 0.15, metallic=1.0)
        red = material("Jewel", "E0264B", 0.1, coat=1.0)
        bpy.ops.object.empty_add(location=(0, -0.42, 0.9), rotation=(0.12, 0, 0))
        top = bpy.context.object
        top.parent = root
        lathe([(0.40, 0), (0.44, 0), (0.44, 0.16), (0.40, 0.16), (0.40, 0)], gold, top)
        for i in range(8):
            angle = 2 * math.pi * i / 8 - math.pi / 2
            x, y = 0.42 * math.cos(angle), 0.42 * math.sin(angle)
            bpy.ops.mesh.primitive_cone_add(vertices=32, radius1=0.15, depth=0.34, location=(x, y, 0.29))
            finish(gold, top)
            ellipsoid(gold, (x * 1.02, y * 1.02, 0.48), (0.055,) * 3, top)
            ellipsoid(red, (x * 1.06, y * 1.06, 0.08), (0.05,) * 3, top)
    return root


def honeycomb_wall(y, columns, rows, center=(0, 0)):
    """Tiles standing behind the subject, some raised."""
    bpy.ops.object.empty_add(location=(center[0], y, center[1]), rotation=(math.radians(90), 0, 0))
    root = bpy.context.object
    bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, -0.3))
    finish(material("Grout", "B86A06", 0.6), root, smooth=False)
    mats = [material("Wall 1", "F2A90F", 0.3, coat=0.5), material("Wall 2", "E3930A", 0.3, coat=0.5),
            material("Wall 3", "FBC93A", 0.3, coat=0.5)]
    for column in range(-columns, columns + 1):
        for row in range(-rows, rows + 1):
            x, height = column * 1.56, (row + 0.5 * (column % 2)) * 1.8
            pick = (column * 7 + row * 5) % 3
            hexagon(x, height, mats[pick], top=0.12 * pick, parent=root)


def three_lights():
    sun(2.4, (0.45, 0.8, -0.8))
    sun(0.7, (-0.8, 0.5, -0.2))


def render_avatar():
    new_scene(1024, 1024, 64)
    three_lights()
    honeycomb_wall(3.2, 4, 3)
    bee((0, 0, -0.3), 1.0, turn=math.radians(42))
    camera((0, -11, 1.6), (0.1, 0, 0.12), lens=88)
    save(ASSETS / "avatar.png")


def render_queen_bee():
    new_scene(1000, 560, 64)
    three_lights()
    honeycomb_wall(3.6, 6, 3)
    bee((0, 0, -0.45), 1.05, crown=True, turn=math.radians(38))
    for i, (x, z, size) in enumerate(((-3.3, 0.9, 0.42), (3.3, 0.7, 0.42), (-2.9, -1.15, 0.36), (3.0, -1.2, 0.36))):
        bee((x, 0.6, z), size, turn=math.radians(45 if x < 0 else -45))
    camera((0, -13, 1.6), (0, 0, 0.1), lens=62)
    save(ASSETS / "queen_bee.jpg")


def render_trophy():
    new_scene(400, 400, 64, transparent=True)
    three_lights()
    gold, dark = material("Trophy", "FFC02E", 0.18, metallic=0.85), material("Base", BROWN, 0.3, coat=0.6)
    lathe([(0, -0.55), (0.18, -0.55), (0.16, -0.2), (0.22, 0.0), (0.62, 0.2), (0.95, 0.65), (1.02, 1.3), (1.08, 1.36),
           (1.02, 1.42), (0.94, 1.36), (0.88, 0.75), (0.5, 0.35), (0, 0.3)], gold)
    lathe([(0, -0.85), (0.62, -0.85), (0.6, -0.7), (0.25, -0.55), (0, -0.55)], gold)
    hexagon(0, 0, dark, top=-0.85, depth=0.5, radius=0.95)
    for side in (-1, 1):
        tube([(side * 0.95, 0, 1.15), (side * 1.55, 0, 1.3), (side * 1.6, 0, 0.6), (side * 0.7, 0, 0.3)], 0.09, gold)
    bee((0, -0.1, 1.72), 0.62, turn=math.radians(38))
    camera((0, -10, 2.0), (0, 0, 0.65), lens=76)
    save(ASSETS / "trophy.png")


RENDERERS = {"board": render_board, "letters": render_letters, "avatar": render_avatar,
             "queen_bee": render_queen_bee, "trophy": render_trophy}

if __name__ == "__main__":
    for name in sys.argv[1:] or RENDERERS:
        RENDERERS[name]()
