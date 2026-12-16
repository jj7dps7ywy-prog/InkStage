# Agent 编写极简 Blender 构图白模脚本标准模板

当场景需要精确的室内透视、多人对峙站位、连续多状态同机位切换，或严格保证底部 25% 对话框不遮挡关键锚点时，Agent 可编写一个一次性 Python 脚本通过 `blender --background --factory-startup --python make_blocking.py` 生成项目的 `blender/<scene>.blend`，再交由 `inkstage asset render-ref` 出底图。

## 编写原则

1. **只搭体块与光影方向，不做繁琐高模雕刻**：使用带轻微倒角（Bevel）的几何体（立方体代表墙体/桌台/门框，圆柱或胶囊体代表人物站位与朝向），灰阶漫反射材质拉开前中后景明暗层次即可。
2. **命名清晰的多相机**：每个构图视角建一个独立命名相机（如 `Cam_Wide`、`Cam_OverShoulder`、`Cam_CloseUp`），这样多张 BG 与 CG 可以复用同一个 `.blend` 空间！
3. **不调用 `sys.exit(0)`**：脚本末尾调用 `bpy.ops.wm.save_as_mainfile(...)` 后自然结束，避免 Windows 后台 OpenGL 线程退出锁。

## 极简脚手架示例

```python
from pathlib import Path
import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 8
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080

def add_box(name, loc, dim, gray=0.45):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.object
    obj.name, obj.dimensions = name, dim
    bpy.ops.object.transform_apply(scale=True)
    mat = bpy.data.materials.new(f"{name}_mat")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (gray, gray, gray, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.8
    obj.data.materials.append(mat)
    return obj

def add_cam(name, loc, look_at, lens=35.0):
    bpy.ops.object.camera_add(location=loc)
    cam = bpy.context.object
    cam.name = name
    cam.data.lens = lens
    cam.rotation_euler = (Vector(look_at) - cam.location).to_track_quat("-Z", "Y").to_euler()
    return cam

add_box("Floor", (0, 0, -0.05), (8, 6, 0.1), 0.30)
add_box("Desk", (0, 0.6, 0.38), (1.8, 0.8, 0.76), 0.48)
add_box("Character_A_Proxy", (0.5, 1.1, 0.85), (0.45, 0.32, 1.70), 0.75)

scene.camera = add_cam("Cam_Wide", (-1.8, -3.2, 1.55), (0.2, 0.8, 0.95), lens=32.0)
add_cam("Cam_Close", (-0.4, -1.2, 1.42), (0.45, 1.05, 1.25), lens=55.0)

bpy.ops.object.light_add(type="AREA", location=(-2.2, -1.0, 2.8))
key_light = bpy.context.object
key_light.data.energy, key_light.data.size = 450, 2.4

out = Path("blender/room_blocking.blend").resolve()
out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out))
```
