"""Photoreal product render of the Pura Air planter purifier (Blender, Cycles).

    python tools/render/purifier.py OUT_DIR [--samples 256] [--size 1200] [--only light|dark|led]

Writes device_light.png, device_dark.png, device_led.png (white glow of the
status light, tinted by the app) and screen.json (screen corners, 0-1).
Units are metres.
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Vector

W, D, H = 0.300, 0.300, 0.285       # body
SEAM = 0.200                        # height of the light seam
R = random.Random(11)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mat(name, color, rough=.4, metal=0.0, **kw):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    for k, v in kw.items():
        b.inputs[k].default_value = v
    return m


def rounded_box(name, w, d, h, z0, r_side, r_edge, material):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.object
    o.name = name
    o.scale = (w, d, h)
    o.location = (0, 0, z0 + h / 2)
    bpy.ops.object.transform_apply(scale=True)
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(o.data)
    vert = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > h * .5]
    bmesh.ops.bevel(bm, geom=vert, offset=r_side, segments=14, profile=.5, affect="EDGES")
    bm.to_mesh(o.data)
    bm.free()
    b = o.modifiers.new("edge", "BEVEL")
    b.width, b.segments, b.limit_method, b.angle_limit = r_edge, 5, "ANGLE", math.radians(50)
    o.data.materials.append(material)
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(40))
    return o


def body(shell, dark, led, glass):
    low = rounded_box("Body", W, D, SEAM - .0025, .006, .030, .0035, shell)
    up = rounded_box("Planter", W, D, H - SEAM - .0025, SEAM + .0085, .030, .0035, shell)
    # planter opening
    cut = rounded_box("Cut", W - .020, D - .020, .10, H - .035, .022, .001, dark)
    m = up.modifiers.new("open", "BOOLEAN")
    m.object, m.operation = cut, "DIFFERENCE"
    cut.hide_render = True
    soil = rounded_box("Soil", W - .022, D - .022, .012, H - .034, .020, .002, dark)
    # recessed light line between the two parts
    rounded_box("Seam", W - .010, D - .010, .016, SEAM - .003, .026, .001, dark)
    # status light under the base: it washes the floor
    rounded_box("Led", W - .022, D - .022, .0036, .0022, .020, .0006, led)
    # intake grille on the right face (+X)
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=.0037, depth=.02, rotation=(0, math.pi / 2, 0))
    hole = bpy.context.object
    tool = bpy.data.meshes.new("holes")
    holes = bpy.data.objects.new("holes", tool)
    bpy.context.collection.objects.link(holes)
    import bmesh
    bm = bmesh.new()
    for row in range(7):
        for col in range(13):
            y = (col - 6) * .0148
            z = .040 + row * .0148
            me = hole.data.copy()
            me.transform(Matrix.Translation((W / 2, y, z)) @ Euler((0, math.pi / 2, 0)).to_matrix().to_4x4())
            bm.from_mesh(me)
    bm.to_mesh(tool)
    bm.free()
    bpy.data.objects.remove(hole)
    tool.materials.append(dark)
    g = low.modifiers.new("grille", "BOOLEAN")
    g.material_mode = "TRANSFER"
    g.object, g.operation, g.solver = holes, "DIFFERENCE", "EXACT"
    holes.hide_render = True
    rounded_box("Inner", W - .016, D - .016, .16, .02, .02, .001, dark)
    # screen: thin dark glass set into the front face (-Y)
    sw, sh, sx, sz = .098, .070, .078, .064
    for nm, gw, gh, dep, mt, rr in (("Bezel", sw + .006, sh + .006, .004, dark, .008), ("Screen", sw, sh, .0052, glass, .006)):
        bpy.ops.mesh.primitive_cube_add(size=1)
        s = bpy.context.object
        s.name = nm
        s.scale = (gw, dep, gh)
        s.location = (sx, -D / 2, sz)
        bpy.ops.object.transform_apply(scale=True)
        bm = bmesh.new()
        bm.from_mesh(s.data)
        es = [e for e in bm.edges if abs(e.verts[0].co.y - e.verts[1].co.y) > dep * .5]
        bmesh.ops.bevel(bm, geom=es, offset=rr, segments=8, profile=.5, affect="EDGES")
        bm.to_mesh(s.data)
        bm.free()
        s.data.materials.append(mt)
    for x in (-1, 1):
        for y in (-1, 1):
            bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=.016, depth=.008, location=(x * .105, y * .105, .004))
            bpy.context.object.data.materials.append(dark)
    y = -D / 2 - .0027
    return [Vector((sx - sw / 2, y, sz + sh / 2)), Vector((sx + sw / 2, y, sz + sh / 2)),
            Vector((sx + sw / 2, y, sz - sh / 2)), Vector((sx - sw / 2, y, sz - sh / 2))]


def leaf_mesh(materials):
    """Broad oval leaf, cupped along the midrib with a drooping tip."""
    me = bpy.data.meshes.new("leaf")
    nx, ny = 6, 12
    vs, fs = [], []
    for j in range(ny + 1):
        t = j / ny
        half = .46 * math.sin(math.pi * min(1, t ** .78)) ** .72 * (1 - .12 * t) if 0 < t < 1 else .0
        for i in range(nx + 1):
            u = (i / nx - .5) * 2
            x = u * half
            z = .16 * abs(u) ** 1.4 * half * 2 - .20 * t ** 2 + .012 * math.sin(t * 22) * abs(u)
            vs.append((x, t, z))
    for j in range(ny):
        for i in range(nx):
            a = j * (nx + 1) + i
            fs.append((a, a + 1, a + nx + 2, a + nx + 1))
    me.from_pydata(vs, [], fs)
    uv = me.uv_layers.new()
    for p in me.polygons:
        p.use_smooth = True
        for li in p.loop_indices:
            v = me.vertices[me.loops[li].vertex_index].co
            uv.data[li].uv = (v.x + .5, v.y)
    me.validate()
    return me


def leaf_material(name, base, tip):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    n, l = nt.nodes, nt.links
    b = n["Principled BSDF"]
    info = n.new("ShaderNodeObjectInfo")
    ramp = n.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*base, 1)
    ramp.color_ramp.elements[1].color = (*tip, 1)
    l.new(info.outputs["Random"], ramp.inputs["Fac"])
    # paler midrib and side veins
    tc = n.new("ShaderNodeTexCoord")
    sep = n.new("ShaderNodeSeparateXYZ")
    l.new(tc.outputs["UV"], sep.inputs["Vector"])
    sub = n.new("ShaderNodeMath"); sub.operation = "SUBTRACT"; sub.inputs[1].default_value = .5
    l.new(sep.outputs["X"], sub.inputs[0])
    ab = n.new("ShaderNodeMath"); ab.operation = "ABSOLUTE"
    l.new(sub.outputs[0], ab.inputs[0])
    rib = n.new("ShaderNodeMapRange")
    rib.inputs["From Min"].default_value, rib.inputs["From Max"].default_value = 0.0, .035
    rib.inputs["To Min"].default_value, rib.inputs["To Max"].default_value = .55, 0.0
    l.new(ab.outputs[0], rib.inputs["Value"])
    mix = n.new("ShaderNodeMixRGB")
    mix.inputs["Color2"].default_value = (.28, .42, .16, 1)
    l.new(rib.outputs["Result"], mix.inputs["Fac"])
    l.new(ramp.outputs["Color"], mix.inputs["Color1"])
    l.new(mix.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = .36
    b.inputs["Specular IOR Level"].default_value = .42
    # light through the leaf
    tr = n.new("ShaderNodeBsdfTranslucent")
    l.new(mix.outputs["Color"], tr.inputs["Color"])
    ms = n.new("ShaderNodeMixShader")
    ms.inputs["Fac"].default_value = .24
    l.new(b.outputs["BSDF"], ms.inputs[1])
    l.new(tr.outputs["BSDF"], ms.inputs[2])
    l.new(ms.outputs["Shader"], n["Material Output"].inputs["Surface"])
    return m


def plants():
    leaf = leaf_material("Leaf", (.020, .062, .018), (.085, .185, .040))
    stem_m = mat("Stem", (.085, .115, .035), .6)
    me = leaf_mesh(None)
    me.materials.append(leaf)
    col = bpy.context.collection

    def put(p, normal, tip, size):
        n = normal.normalized()
        y = (tip - n * tip.dot(n)).normalized()
        x = y.cross(n)
        M = Matrix((x, y, n)).transposed().to_4x4()
        o = bpy.data.objects.new("leaf", me)
        o.matrix_world = Matrix.Translation(p) @ M @ Matrix.Diagonal((size * R.uniform(.85, 1.1), size, size, 1))
        col.objects.link(o)

    def curve(pts, w):
        c = bpy.data.curves.new("stem", "CURVE")
        c.dimensions, c.bevel_depth = "3D", w
        s = c.splines.new("POLY")
        s.points.add(len(pts) - 1)
        for q, v in zip(s.points, pts):
            q.co = (*v, 1)
        c.materials.append(stem_m)
        col.objects.link(bpy.data.objects.new("stem", c))

    def jit(a):
        return Vector((R.gauss(0, a), R.gauss(0, a), R.gauss(0, a)))

    top = H - .010
    # A mound of arching stems growing from the soil.
    for k in range(230):
        a = R.uniform(0, 2 * math.pi)
        rad = math.sqrt(R.random()) * .118
        p = Vector((math.cos(a) * rad, math.sin(a) * rad, top - .02))
        out = Vector((math.cos(a), math.sin(a), 0))
        lean = .25 + 1.15 * (rad / .118) + R.uniform(-.2, .25)
        d = (Vector((0, 0, 1)) + out * lean + jit(.18)).normalized()
        n_seg = R.randint(5, 9)
        step = R.uniform(.011, .0155) * (1.2 - .35 * rad / .118)
        pts = [p.copy()]
        for i in range(n_seg):
            d = (d + Vector((0, 0, -.10 - .10 * rad / .118)) + jit(.07)).normalized()
            p = p + d * step
            pts.append(p.copy())
            if i < 1:
                continue
            side = d.cross(Vector((0, 0, 1)))
            side = side.normalized() if side.length > 1e-4 else Vector((1, 0, 0))
            for s in (-1, 1):
                if R.random() < .84:
                    tip = (side * s * 1.0 + d * .55 + Vector((0, 0, -.18)) + jit(.22)).normalized()
                    nor = (Vector((0, 0, 1)) + out * .35 + jit(.28)).normalized()
                    put(p + jit(.002), nor, tip, R.uniform(.024, .038))
        put(p, (Vector((0, 0, 1)) + out * .3 + jit(.2)), d + jit(.1), R.uniform(.018, .028))
        curve(pts, .0011)
    # Trailing stems that spill over the rim, on every side.
    for k in range(96):
        side = R.choice("FFFRRRLB")
        u = R.uniform(-.128, .128)
        base = {"F": (Vector((u, -D / 2 + .012, H - .004)), Vector((0, -1, 0))), "R": (Vector((W / 2 - .012, u, H - .004)), Vector((1, 0, 0))),
                "L": (Vector((-W / 2 + .012, u, H - .004)), Vector((-1, 0, 0))), "B": (Vector((u, D / 2 - .012, H - .004)), Vector((0, 1, 0)))}[side]
        p, out = base
        along = out.cross(Vector((0, 0, 1)))
        length = R.choice([.05, .06, .075, .09, .115, .145]) * R.uniform(.8, 1.1)
        d = (out * 1.0 + Vector((0, 0, .42)) + jit(.12)).normalized()
        pts, gone, step, i = [p.copy()], 0.0, .0085, 0
        while gone < length:
            over = (p - base[0]).dot(out)
            d = (d + Vector((0, 0, -.34 if over > .014 else -.14)) + along * R.gauss(0, .10) + jit(.03)).normalized()
            if over > .030:
                d = (d - out * .30).normalized()
            p = p + d * step
            gone += step
            i += 1
            pts.append(p.copy())
            s = 1 if i % 2 else -1
            taper = 1 - .45 * gone / length
            tip = (along * s * .85 + Vector((0, 0, -.65)) + out * .28 + jit(.18)).normalized()
            nor = (out + Vector((0, 0, .55)) + along * s * .25 + jit(.22)).normalized()
            put(p + out * .002, nor, tip, R.uniform(.019, .029) * taper)
            if R.random() < .3:
                put(p + out * .003, (out + jit(.3)), (Vector((0, 0, -1)) + jit(.5)), R.uniform(.015, .022) * taper)
        curve(pts, .0009)


def area(name, loc, target, size, power, color=(1, 1, 1), size_y=None):
    l = bpy.data.lights.new(name, "AREA")
    l.energy, l.color, l.size = power, color, size
    if size_y:
        l.shape, l.size_y = "RECTANGLE", size_y
    o = bpy.data.objects.new(name, l)
    o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(o)
    return o


def world(v):
    w = bpy.data.worlds.new("World")
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (v[0], v[1], v[2], 1)
    bpy.context.scene.world = w


def build(look, samples, size):
    reset()
    sc = bpy.context.scene
    dark_mode = look == "dark"
    shell = mat("Shell", (.58, .59, .60) if not dark_mode else (.30, .31, .32), .34, 0.0, **{"Coat Weight": .18, "Coat Roughness": .22})
    dark = mat("Dark", (.012, .013, .014), .55)
    glass = mat("Glass", (.002, .0025, .003), .16, 0.0, **{"Specular IOR Level": .25})
    led = mat("Led", (.8, .8, .8), .4)
    b = led.node_tree.nodes["Principled BSDF"]
    b.inputs["Emission Color"].default_value = (1, 1, 1, 1)
    b.inputs["Emission Strength"].default_value = 14.0 if look == "led" else 0.0
    corners = body(shell, dark, led, glass)
    plants()

    cam = bpy.data.cameras.new("Cam")
    cam.lens = 85
    co = bpy.data.objects.new("Cam", cam)
    target = Vector((.004, 0, .178))
    co.location = target + Vector((math.sin(math.radians(27)), -math.cos(math.radians(27)), math.tan(math.radians(15)))) * 1.50
    co.rotation_euler = (target - co.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(co)
    sc.camera = co

    bpy.ops.mesh.primitive_plane_add(size=6)
    if look == "led":
        bpy.context.object.data.materials.append(mat("Floor", (.5, .5, .5), .55))
    else:
        bpy.context.object.is_shadow_catcher = True
    if look == "light":
        world((.62, .64, .66))
        area("LGT_Key_Softbox", (-1.1, -1.2, 1.5), (0, 0, .15), 1.1, 34, (1, .985, .965))
        area("LGT_Fill_Right", (1.7, -.9, .7), (0, 0, .15), 1.2, 7, (.94, .97, 1))
        area("LGT_Rim_Back", (.7, 1.3, 1.0), (0, 0, .24), .7, 30, (1, 1, 1))
        area("LGT_Strip_Edge", (-.95, .35, .35), (0, 0, .16), .12, 6, (1, 1, 1), 1.0)
    elif look == "dark":
        world((.030, .033, .037))
        area("LGT_Key_Softbox", (-1.0, -1.15, 1.35), (0, 0, .16), .9, 22, (1, .98, .95))
        area("LGT_Rim_Right", (1.25, .55, .75), (0, 0, .2), .5, 34, (.86, .94, 1))
        area("LGT_Rim_Left", (-1.1, .9, .8), (0, 0, .22), .5, 22, (.9, 1, .97))
        area("LGT_Top", (0, .1, 1.5), (0, 0, .2), .6, 12)
    else:
        world((0, 0, 0))

    sc.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            if any(dv.type == kind for dv in prefs.devices):
                for dv in prefs.devices:
                    dv.use = dv.type == kind
                sc.cycles.device = "GPU"
                break
        except TypeError:
            continue
    print("device", sc.cycles.device, flush=True)
    sc.cycles.samples = samples
    sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 10
    sc.render.film_transparent = True
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast" if look != "led" else "None"
    sc.render.resolution_x, sc.render.resolution_y = size, int(size * 1.02)
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.render.image_settings.color_depth = "8"
    bpy.context.view_layer.update()
    pts = [world_to_camera_view(sc, co, c) for c in corners]
    return [(round(p.x, 5), round(1 - p.y, 5)) for p in pts]


def finish(path, led=False):
    """Fade the floor shadow into nothing before the frame edge."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    if led:
        # brightness becomes alpha, colour becomes white
        g = im.convert("RGB").convert("L")
        out = Image.new("RGBA", im.size, (255, 255, 255, 0))
        out.putalpha(g)
        out.save(path)
        return
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).ellipse((w * .05, h * .02, w * .95, h * .975), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(w * .035))
    keep = Image.new("L", im.size, 0)
    ImageDraw.Draw(keep).rectangle((w * .11, 0, w * .89, h * .87), fill=255)
    keep = keep.filter(ImageFilter.GaussianBlur(w * .012))
    im.putalpha(ImageChops.multiply(im.getchannel("A"), ImageChops.lighter(m, keep) if False else m))
    im.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--samples", type=int, default=256)
    ap.add_argument("--size", type=int, default=1200)
    ap.add_argument("--only")
    a = ap.parse_args(sys.argv[1:])
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for look in ("light", "dark", "led"):
        if a.only and look != a.only:
            continue
        global R
        R = random.Random(11)
        pts = build(look, a.samples, a.size)
        bpy.context.scene.render.filepath = str(out / f"device_{look}.png")
        bpy.ops.render.render(write_still=True)
        finish(out / f"device_{look}.png", look == "led")
        (out / "screen.json").write_text(json.dumps(pts))
        print("done", look, flush=True)


if __name__ == "__main__":
    main()
