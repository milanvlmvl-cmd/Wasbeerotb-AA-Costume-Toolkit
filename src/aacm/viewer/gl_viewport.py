"""Hardware-accelerated OpenGL 3.3 Core 3D model preview viewport with live texture hot-swapping."""

from __future__ import annotations

import ctypes
import math
from typing import Literal

import numpy as np
from OpenGL import GL
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QMouseEvent, QSurfaceFormat, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from aacm.viewer.model_loader import LoadedModel

ShadingMode = Literal["lit", "diffuse", "normal", "specular"]

_VERT_SHADER = """
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNormal;
layout(location = 2) in vec2 aUV;
layout(location = 3) in vec4 aTangent;

uniform mat4 uMVP;
uniform mat4 uModel;

out vec3 vWorldPos;
out vec3 vNormal;
out vec2 vUV;
out vec3 vTangent;
out float vBitangentSign;

void main() {
    vec4 wp = uModel * vec4(aPos, 1.0);
    vWorldPos = wp.xyz;
    mat3 nmat = mat3(uModel);
    vNormal = normalize(nmat * aNormal);
    vTangent = normalize(nmat * aTangent.xyz);
    vBitangentSign = aTangent.w;
    vUV = aUV;
    gl_Position = uMVP * vec4(aPos, 1.0);
}
"""

_FRAG_SHADER = """
#version 330 core
in vec3 vWorldPos;
in vec3 vNormal;
in vec2 vUV;
in vec3 vTangent;
in float vBitangentSign;

uniform sampler2D uDiffuseMap;
uniform sampler2D uNormalMap;
uniform sampler2D uSpecularMap;

uniform int uHasDiffuse;
uniform int uHasNormal;
uniform int uHasSpecular;
uniform int uSplitSpecular;
uniform int uIsSkin;
uniform int uShadingMode;   // 0=lit, 1=diffuse, 2=normal, 3=specular
uniform int uWireframePass;

uniform float uAlphaTest;
uniform float uShininess;
uniform float uSpecLevel;
uniform vec3 uSpecColor;
uniform vec3 uCameraPos;
uniform vec3 uLightDir;

out vec4 FragColor;

vec3 srgbToLinear(vec3 c) {
    return pow(max(c, vec3(0.0)), vec3(2.2));
}

vec3 linearToSrgb(vec3 c) {
    return pow(max(c, vec3(0.0)), vec3(1.0 / 2.2));
}

void main() {
    if (uWireframePass == 1) {
        FragColor = vec4(0.15, 0.85, 1.0, 0.45);
        return;
    }

    vec4 diffSample = (uHasDiffuse == 1)
        ? texture(uDiffuseMap, vUV)
        : (uIsSkin == 1 ? vec4(0.76, 0.60, 0.50, 1.0) : vec4(0.72, 0.74, 0.78, 1.0));

    if (uAlphaTest > 0.001 && diffSample.a < uAlphaTest) {
        discard;
    }

    vec3 N = normalize(vNormal);
    if (uHasNormal == 1) {
        vec3 T = normalize(vTangent - dot(vTangent, N) * N);
        vec3 B = cross(N, T) * vBitangentSign;
        vec3 mapN = texture(uNormalMap, vUV).xyz * 2.0 - 1.0;
        // ArcheAge _ddn is OpenGL Y+ tangent space
        N = normalize(mat3(T, B, N) * mapN);
    }

    vec3 specSample = (uHasSpecular == 1) ? texture(uSpecularMap, vUV).rgb : vec3(0.08);

    if (uShadingMode == 1) {
        FragColor = vec4(diffSample.rgb, 1.0);
        return;
    }
    if (uShadingMode == 2) {
        FragColor = vec4(N * 0.5 + 0.5, 1.0);
        return;
    }
    if (uShadingMode == 3) {
        FragColor = vec4(specSample, 1.0);
        return;
    }

    vec3 albedo = srgbToLinear(diffSample.rgb);
    vec3 V = normalize(uCameraPos - vWorldPos);
    vec3 L1 = normalize(uLightDir);
    vec3 L2 = normalize(vec3(-uLightDir.x, -uLightDir.y, 0.55));

    float ndl1 = max(dot(N, L1), 0.0);
    float ndl2 = max(dot(N, L2), 0.0);

    // Hemisphere studio ambient
    float hemi = N.z * 0.5 + 0.5;
    vec3 ambient = mix(vec3(0.10, 0.11, 0.14), vec3(0.26, 0.28, 0.32), hemi);

    // Specular response (ArcheAge Split R/G/B vs Colour)
    vec3 specTint;
    float shininess = max(uShininess, 4.0);
    float envStrength = 0.0;
    if (uSplitSpecular == 1 && uHasSpecular == 1) {
        float specInt = specSample.r;
        envStrength = specSample.g * 0.35;
        shininess = mix(8.0, max(uShininess, 96.0), specSample.b);
        specTint = mix(vec3(1.0), albedo, 0.35) * specInt * uSpecColor * clamp(uSpecLevel, 0.2, 3.0);
    } else {
        specTint = srgbToLinear(specSample) * uSpecColor * clamp(uSpecLevel, 0.2, 3.0);
    }

    vec3 H1 = normalize(L1 + V);
    vec3 H2 = normalize(L2 + V);
    float spec1 = pow(max(dot(N, H1), 0.0), shininess) * ndl1;
    float spec2 = pow(max(dot(N, H2), 0.0), shininess) * ndl2 * 0.35;

    // Subtle Fresnel rim for silhouette readability
    float fresnel = pow(1.0 - max(dot(N, V), 0.0), 3.0);
    vec3 envRefl = mix(vec3(0.08, 0.10, 0.14), vec3(0.45, 0.50, 0.60), reflect(-V, N).z * 0.5 + 0.5);

    vec3 color = albedo * (ambient + ndl1 * vec3(1.05, 1.02, 0.98) + ndl2 * vec3(0.32, 0.36, 0.44));
    color += specTint * (spec1 * vec3(1.0, 0.98, 0.95) + spec2 * vec3(0.4, 0.45, 0.55));
    color += envRefl * (envStrength * (0.25 + 0.75 * fresnel));
    color += albedo * fresnel * 0.08;

    // Soft Reinhard tone mapping
    color = color / (color + vec3(1.0));
    FragColor = vec4(linearToSrgb(color), 1.0);
}
"""

_GRID_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aCol;
uniform mat4 uMVP;
out vec3 vCol;
void main() {
    vCol = aCol;
    gl_Position = uMVP * vec4(aPos, 1.0);
}
"""

_GRID_FRAG = """
#version 330 core
in vec3 vCol;
out vec4 FragColor;
void main() {
    FragColor = vec4(vCol, 1.0);
}
"""


def _perspective(fovy_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fovy_deg) * 0.5)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(aspect, 1e-4)
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def _look_at(eye: np.ndarray, target: np.ndarray, up: np.ndarray) -> np.ndarray:
    f = target - eye
    f = f / max(float(np.linalg.norm(f)), 1e-8)
    s = np.cross(f, up)
    s = s / max(float(np.linalg.norm(s)), 1e-8)
    u = np.cross(s, f)
    m = np.eye(4, dtype=np.float32)
    m[0, :3] = s
    m[1, :3] = u
    m[2, :3] = -f
    m[0, 3] = -float(np.dot(s, eye))
    m[1, 3] = -float(np.dot(u, eye))
    m[2, 3] = float(np.dot(f, eye))
    return m


def _compile_program(vert_src: str, frag_src: str) -> int:
    vs = GL.glCreateShader(GL.GL_VERTEX_SHADER)
    GL.glShaderSource(vs, vert_src)
    GL.glCompileShader(vs)
    if not GL.glGetShaderiv(vs, GL.GL_COMPILE_STATUS):
        raise RuntimeError(f"Vertex shader error:\n{GL.glGetShaderInfoLog(vs).decode()}")

    fs = GL.glCreateShader(GL.GL_FRAGMENT_SHADER)
    GL.glShaderSource(fs, frag_src)
    GL.glCompileShader(fs)
    if not GL.glGetShaderiv(fs, GL.GL_COMPILE_STATUS):
        raise RuntimeError(f"Fragment shader error:\n{GL.glGetShaderInfoLog(fs).decode()}")

    prog = GL.glCreateProgram()
    GL.glAttachShader(prog, vs)
    GL.glAttachShader(prog, fs)
    GL.glLinkProgram(prog)
    GL.glDeleteShader(vs)
    GL.glDeleteShader(fs)
    if not GL.glGetProgramiv(prog, GL.GL_LINK_STATUS):
        raise RuntimeError(f"Shader link error:\n{GL.glGetProgramInfoLog(prog).decode()}")
    return int(prog)


class ModelGLViewport(QOpenGLWidget):
    """Interactive 3D OpenGL viewport for previewing ArcheAge models and live-reloading textures."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._model: LoadedModel | None = None
        self._gl_ready = False
        self._program: int = 0
        self._grid_program: int = 0
        self._vao: int = 0
        self._vbo: int = 0
        self._ebo: int = 0
        self._grid_vao: int = 0
        self._grid_vbo: int = 0
        self._grid_count: int = 0
        self._tex_ids: dict[str, int] = {}

        # Camera state (CryEngine is Z-up, character faces -Y)
        self._target = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        self._yaw = math.radians(-90.0)  # looking from -Y toward +Y
        self._pitch = math.radians(8.0)
        self._distance = 2.6
        self._last_pos = QPoint()
        self._drag_mode: str | None = None

        # Render options
        self.shading_mode: ShadingMode = "lit"
        self.wireframe: bool = False
        self.show_grid: bool = True
        self.light_azimuth_deg: float = -45.0
        self._bg_presets = [
            (0.11, 0.12, 0.15),  # Dark studio
            (0.24, 0.25, 0.28),  # Mid grey
            (0.84, 0.86, 0.89),  # Light studio
        ]
        self._bg_index = 0

    # --- Public API --------------------------------------------------------------------------------------

    def set_model(self, model: LoadedModel | None) -> None:
        self._model = model
        if model is not None:
            self.frame_model()
        if self._gl_ready:
            self.makeCurrent()
            self._upload_model()
            self.doneCurrent()
        self.update()

    def frame_model(self) -> None:
        if self._model is None:
            self._target = np.array([0.0, 0.0, 1.0], dtype=np.float32)
            self._distance = 2.6
        else:
            bmin, bmax = self._model.bbox_min, self._model.bbox_max
            self._target = ((bmin + bmax) * 0.5).astype(np.float32)
            extent = float(np.linalg.norm(bmax - bmin))
            self._distance = max(0.5, extent * 1.25)
        self._yaw = math.radians(-90.0)
        self._pitch = math.radians(8.0)
        self.update()

    def set_shading_mode(self, mode: ShadingMode) -> None:
        self.shading_mode = mode
        self.update()

    def set_wireframe(self, enabled: bool) -> None:
        self.wireframe = enabled
        self.update()

    def set_show_grid(self, enabled: bool) -> None:
        self.show_grid = enabled
        self.update()

    def set_light_azimuth(self, degrees: float) -> None:
        self.light_azimuth_deg = float(degrees)
        self.update()

    def cycle_background(self) -> str:
        self._bg_index = (self._bg_index + 1) % len(self._bg_presets)
        self.update()
        return ["Dark", "Grey", "Light"][self._bg_index]

    def update_texture(self, tex_key: str, rgba: np.ndarray) -> None:
        """Hot-swap a single texture on the GPU immediately without reloading the mesh."""
        if not self._gl_ready:
            return
        self.makeCurrent()
        tex_id = self._tex_ids.get(tex_key)
        if tex_id is None:
            tex_id = int(GL.glGenTextures(1))
            self._tex_ids[tex_key] = tex_id
        self._upload_rgba_to_tex(tex_id, rgba)
        self.doneCurrent()
        self.update()

    # --- OpenGL Lifecycle --------------------------------------------------------------------------------

    def initializeGL(self) -> None:
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_MULTISAMPLE)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

        self._program = _compile_program(_VERT_SHADER, _FRAG_SHADER)
        self._grid_program = _compile_program(_GRID_VERT, _GRID_FRAG)
        self._build_grid()
        self._gl_ready = True
        if self._model is not None:
            self._upload_model()

    def resizeGL(self, w: int, h: int) -> None:
        GL.glViewport(0, 0, max(1, w), max(1, h))

    def _build_grid(self) -> None:
        verts: list[float] = []
        size = 3.0
        step = 0.25
        n = int(round(size / step))
        for i in range(-n, n + 1):
            c = i * step
            is_axis = i == 0
            col = (0.35, 0.38, 0.44) if is_axis else (0.20, 0.22, 0.26)
            # X-parallel line
            verts.extend([-size, c, 0.0, *col, size, c, 0.0, *col])
            # Y-parallel line
            verts.extend([c, -size, 0.0, *col, c, size, 0.0, *col])
        data = np.array(verts, dtype=np.float32)
        self._grid_count = len(data) // 6

        self._grid_vao = int(GL.glGenVertexArrays(1))
        self._grid_vbo = int(GL.glGenBuffers(1))
        GL.glBindVertexArray(self._grid_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._grid_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_STATIC_DRAW)
        stride = 6 * 4
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(0))
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 3, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(12))
        GL.glBindVertexArray(0)

    def _clear_model_gpu(self) -> None:
        if self._vao:
            GL.glDeleteVertexArrays(1, [self._vao])
            self._vao = 0
        if self._vbo:
            GL.glDeleteBuffers(1, [self._vbo])
            self._vbo = 0
        if self._ebo:
            GL.glDeleteBuffers(1, [self._ebo])
            self._ebo = 0
        if self._tex_ids:
            GL.glDeleteTextures(list(self._tex_ids.values()))
            self._tex_ids.clear()

    def _upload_rgba_to_tex(self, tex_id: int, rgba: np.ndarray) -> None:
        arr = np.ascontiguousarray(rgba, dtype=np.uint8)
        h, w = arr.shape[:2]
        GL.glBindTexture(GL.GL_TEXTURE_2D, tex_id)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, w, h, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, arr)
        GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

    def _upload_model(self) -> None:
        self._clear_model_gpu()
        m = self._model
        if m is None or len(m.positions) == 0:
            return

        # Interleave: pos(3) + normal(3) + uv(2) + tangent(4) = 12 float32 per vertex
        interleaved = np.concatenate([m.positions, m.normals, m.uvs, m.tangents], axis=1).astype(np.float32)
        interleaved = np.ascontiguousarray(interleaved)
        indices = np.ascontiguousarray(m.indices, dtype=np.uint32)

        self._vao = int(GL.glGenVertexArrays(1))
        self._vbo = int(GL.glGenBuffers(1))
        self._ebo = int(GL.glGenBuffers(1))

        GL.glBindVertexArray(self._vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, interleaved.nbytes, interleaved, GL.GL_STATIC_DRAW)

        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self._ebo)
        GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STATIC_DRAW)

        stride = 12 * 4
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(0))
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 3, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(12))
        GL.glEnableVertexAttribArray(2)
        GL.glVertexAttribPointer(2, 2, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(24))
        GL.glEnableVertexAttribArray(3)
        GL.glVertexAttribPointer(3, 4, GL.GL_FLOAT, GL.GL_FALSE, stride, ctypes.c_void_p(32))
        GL.glBindVertexArray(0)

        for key, asset in m.textures.items():
            if asset.rgba is not None:
                tid = int(GL.glGenTextures(1))
                self._upload_rgba_to_tex(tid, asset.rgba)
                self._tex_ids[key] = tid

    def _camera_eye(self) -> np.ndarray:
        cp = math.cos(self._pitch)
        x = self._target[0] + self._distance * cp * math.cos(self._yaw)
        y = self._target[1] + self._distance * cp * math.sin(self._yaw)
        z = self._target[2] + self._distance * math.sin(self._pitch)
        return np.array([x, y, z], dtype=np.float32)

    def paintGL(self) -> None:
        bg = self._bg_presets[self._bg_index]
        GL.glClearColor(bg[0], bg[1], bg[2], 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)

        aspect = max(1, self.width()) / max(1, self.height())
        eye = self._camera_eye()
        proj = _perspective(40.0, aspect, 0.02, 100.0)
        view = _look_at(eye, self._target, np.array([0.0, 0.0, 1.0], dtype=np.float32))
        model_mat = np.eye(4, dtype=np.float32)
        mvp = proj @ view @ model_mat

        # Draw floor grid
        if self.show_grid and self._grid_vao:
            GL.glUseProgram(self._grid_program)
            GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._grid_program, "uMVP"), 1, GL.GL_TRUE, mvp)
            GL.glBindVertexArray(self._grid_vao)
            GL.glDrawArrays(GL.GL_LINES, 0, self._grid_count)
            GL.glBindVertexArray(0)

        m = self._model
        if m is None or not self._vao:
            return

        GL.glUseProgram(self._program)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._program, "uMVP"), 1, GL.GL_TRUE, mvp)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._program, "uModel"), 1, GL.GL_TRUE, model_mat)
        GL.glUniform3fv(GL.glGetUniformLocation(self._program, "uCameraPos"), 1, eye)

        az = math.radians(self.light_azimuth_deg)
        light_dir = np.array([math.cos(az) * 0.8, math.sin(az) * 0.8, 0.65], dtype=np.float32)
        GL.glUniform3fv(GL.glGetUniformLocation(self._program, "uLightDir"), 1, light_dir)

        mode_idx = {"lit": 0, "diffuse": 1, "normal": 2, "specular": 3}.get(self.shading_mode, 0)
        GL.glUniform1i(GL.glGetUniformLocation(self._program, "uShadingMode"), mode_idx)
        GL.glUniform1i(GL.glGetUniformLocation(self._program, "uDiffuseMap"), 0)
        GL.glUniform1i(GL.glGetUniformLocation(self._program, "uNormalMap"), 1)
        GL.glUniform1i(GL.glGetUniformLocation(self._program, "uSpecularMap"), 2)

        GL.glBindVertexArray(self._vao)
        self._draw_subsets(m, wireframe_pass=False)
        if self.wireframe:
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
            GL.glEnable(GL.GL_POLYGON_OFFSET_LINE)
            GL.glPolygonOffset(-1.0, -1.0)
            self._draw_subsets(m, wireframe_pass=True)
            GL.glDisable(GL.GL_POLYGON_OFFSET_LINE)
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
        GL.glBindVertexArray(0)

    def _draw_subsets(self, m: LoadedModel, wireframe_pass: bool) -> None:
        GL.glUniform1i(GL.glGetUniformLocation(self._program, "uWireframePass"), 1 if wireframe_pass else 0)
        for sub in m.subsets:
            if sub.num_indices <= 0:
                continue
            mat = m.materials[sub.mat_id] if 0 <= sub.mat_id < len(m.materials) else None
            if mat is not None and not mat.visible:
                continue

            if not wireframe_pass and mat is not None:
                diff_tid = self._tex_ids.get(mat.diffuse_key) if mat.diffuse_key else None
                nrm_tid = self._tex_ids.get(mat.normal_key) if mat.normal_key else None
                spec_tid = self._tex_ids.get(mat.specular_key) if mat.specular_key else None

                GL.glActiveTexture(GL.GL_TEXTURE0)
                GL.glBindTexture(GL.GL_TEXTURE_2D, diff_tid or 0)
                GL.glUniform1i(GL.glGetUniformLocation(self._program, "uHasDiffuse"), 1 if diff_tid else 0)

                GL.glActiveTexture(GL.GL_TEXTURE1)
                GL.glBindTexture(GL.GL_TEXTURE_2D, nrm_tid or 0)
                GL.glUniform1i(GL.glGetUniformLocation(self._program, "uHasNormal"), 1 if nrm_tid else 0)

                GL.glActiveTexture(GL.GL_TEXTURE2)
                GL.glBindTexture(GL.GL_TEXTURE_2D, spec_tid or 0)
                GL.glUniform1i(GL.glGetUniformLocation(self._program, "uHasSpecular"), 1 if spec_tid else 0)

                GL.glUniform1i(GL.glGetUniformLocation(self._program, "uSplitSpecular"), 1 if mat.split_specular else 0)
                GL.glUniform1i(GL.glGetUniformLocation(self._program, "uIsSkin"), 1 if mat.is_skin else 0)
                GL.glUniform1f(GL.glGetUniformLocation(self._program, "uAlphaTest"), float(mat.alpha_test))
                GL.glUniform1f(GL.glGetUniformLocation(self._program, "uShininess"), float(mat.shininess))
                GL.glUniform1f(GL.glGetUniformLocation(self._program, "uSpecLevel"), float(mat.specular_level))
                GL.glUniform3f(GL.glGetUniformLocation(self._program, "uSpecColor"), *mat.specular_color)

            offset_bytes = sub.first_index * 4
            GL.glDrawElements(GL.GL_TRIANGLES, sub.num_indices, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset_bytes))

    # --- Mouse & Keyboard Camera Controls ----------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._last_pos = event.position().toPoint()
        btn = event.button()
        mods = event.modifiers()
        if btn == Qt.MouseButton.LeftButton and not (mods & Qt.KeyboardModifier.ShiftModifier):
            self._drag_mode = "orbit"
        elif btn in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton) or (
            btn == Qt.MouseButton.LeftButton and (mods & Qt.KeyboardModifier.ShiftModifier)
        ):
            self._drag_mode = "pan"
        else:
            self._drag_mode = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._drag_mode:
            return
        pos = event.position().toPoint()
        dx = pos.x() - self._last_pos.x()
        dy = pos.y() - self._last_pos.y()
        self._last_pos = pos

        if self._drag_mode == "orbit":
            self._yaw -= dx * 0.008
            self._pitch = max(-1.45, min(1.45, self._pitch + dy * 0.008))
            self.update()
        elif self._drag_mode == "pan":
            scale = self._distance * 0.0016
            # Camera right and up in world space
            right = np.array([-math.sin(self._yaw), math.cos(self._yaw), 0.0], dtype=np.float32)
            up = np.array([0.0, 0.0, 1.0], dtype=np.float32)
            self._target = self._target - right * (dx * scale) + up * (dy * scale)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_mode = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta != 0:
            factor = 0.88 if delta > 0 else 1.13
            self._distance = max(0.25, min(20.0, self._distance * factor))
            self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_R:
            self.frame_model()
        elif event.key() == Qt.Key.Key_W:
            self.wireframe = not self.wireframe
            self.update()
        else:
            super().keyPressEvent(event)
