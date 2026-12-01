"""Exports a mesh object from a .blend to an ExportMesh file (.npz) for the core.
    blender -b <file.blend> --python scripts/blender_export.py -- <object name> <out.npz>
Bone names come from the armature the object is parented to (in the order stored at import)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import bpy
from aacm.blender.exporter import export_object

name, out = sys.argv[sys.argv.index("--") + 1:][:2]
obj = bpy.data.objects[name]
arm = obj.parent if obj.parent and obj.parent.type == "ARMATURE" else None
if arm is None:
    sys.exit(f"{name} is not parented to an armature")
bones = sorted(arm.data.bones, key=lambda b: b.get("aacm_index", 1 << 30))
mesh, report = export_object(obj, [b.name for b in bones])
mesh.save(out)
print("AACM_EXPORT " + json.dumps(report))
