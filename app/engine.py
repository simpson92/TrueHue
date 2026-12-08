# app/engine.py
# 목적: 웹 화면의 계산 부품 — 사진 한 장과 클릭한 점 → 색 이름 (D13)
#   - 평가에 쓴 부품(src/의 common · pipeline · namer · illuminant · scoring · hint)을 그대로 불러 쓴다
#     → 이름 규칙 · 카메라 행렬 · p · 기준선 조명이 평가와 똑같다 ("이 앱의 정답률 = 평가 숫자"의 근거)
#   - ① 데이터셋 모드: Gehler 사진 (평가와 같은 처리, 다섯 방법 비교)
#   - ② 내 사진 모드: 폰 JPG/PNG (sRGB 감마 되돌리기 → Shades of Gray → sRGB 행렬 + D65→D50 순응 → Lab → 이름)
#   - ③ 실시간 카메라 모드: 폰 IP Webcam의 한 장(shot.jpg)을 ②와 똑같이 처리 (프레임마다 조명 다시 추정)
# 직접 실행하면(python app/engine.py) 평가 계산과 같은 이름이 나오는지 스스로 점검한다
import io
import json
import sys
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
import colour
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from common import NEUTRALS, GEHLER_BLACK, GEHLER_SAT_RAW, gehler_camera, load_gehler_index, load_gehler_image  # noqa: E402
from pipeline import XYZ_STD, D50, load_color_matrices  # noqa: E402
from namer import name_color, lab_to_lch, L_BLACK  # noqa: E402
from illuminant import load_methods, sog_many  # noqa: E402
from scoring import illum_xy, cct_duv, GROUPS  # noqa: E402
from hint import near_name  # noqa: E402

PARAMS = json.loads((ROOT / "reports" / "illum_params.json").read_text())
HINT = json.loads((ROOT / "reports" / "web_params.json").read_text())["hint"]
MATRICES = load_color_matrices()
ROI_R = 5                                   # 클릭한 점 둘레 반지름(픽셀) → 11×11 영역의 선형 평균
HALF = 0.5                                  # 영역의 절반 이상이 포화면 "너무 밝음"
DARK_RAW = 20                               # ① 블랙 레벨 뺀 가장 어두운 채널 평균 < 20 → 너무 어두움 (D3과 같은 기준)
JPG_CLIP, JPG_DARK = 250, 15                # ② 8비트 기준: 250 이상 = 포화, 가장 밝은 채널 평균 ≤ 15 = 너무 어두움
DISPLAY_MAX = 1100                          # 화면에 보낼 그림의 긴 변(픽셀)
# 한 가지 색 장면 (점검 C2, 웹 표시용 값 — 가짜 그림으로만 정함, 폰 시험 3으로 다시 볼 것)
#   화면의 MONO_SHARE 이상이 한 색(방향 차이 MONO_TOL° 안)이면, 자동 추정(Shades of Gray)이 그 색을 조명으로 착각해도 알 수 없다
#   가짜 그림: 컬러체커 장면의 흰 칸 57% · A4가 화면 60% 95% · 노란 면 100% 100%. 노란 면이 30~70%만 덮은 장면은 이 값으로 못 가림 (한계)
MONO_TOL = 3.0
MONO_SHARE = 0.9
# 어두운 색 표시 (점검 C3, 웹 표시용 값 — 11/2 폰 시험으로 정함)
#   밝기가 이름 규칙의 검정 범위(L < L_BLACK = 28)인데 채도가 조금 남아(< DARK_C) 유채색 이름이 나오면 "검정일 수도 있어요"
#   실제 폰 검정 키: 노출 고정 "분홍"(밝기 10.9 · 채도 12.2) · 자동 노출 "파랑"(23.7 · 18.5) → 걸림.
#   컬러체커에서 밝기 30 아래 유채색은 보라 10번(채도 29) · 파랑 13번(48~51)뿐이고 맞게 불림 → 안 걸림
DARK_C = 25.0
# 수식어 · 갈색 계열 알림 (2단계 표시 개선, 웹 표시용 — 이름 규칙은 그대로, 앞에 한 단어만 붙임)
#   기준은 컬러체커 표준 색 24개의 밝기 · 채도 빈 곳에 놓음 (영어 이름과 맞는지로 확인: red 60.4 "진한" / moderate red 50.9 없음)
#   유채색: 밝기 < 35 어두운 (blue 28.8 · purple 30.3 | foliage 43.1) · 밝기 > 75 밝은 (yellow 81.7 | yellow green 72.5, 채도 < 30이면 연한)
#           채도 ≥ 56 진한 (red 60.4 · orange 67.5 … | blue 52.3) · 밝기 ≥ 60이고 채도 < 30 연한 (light skin 65.7 · 25.4)
#   회색: 밝기 < 45 어두운 회색 (neutral 3.5 35.7 | neutral 5 50.9) · > 75 밝은 회색 (neutral 8 81.3). 검정 · 흰색 · 갈색은 붙이지 않음
#   갈색 계열: 빨강인데 밝기 < 45 · 채도 < 35 → "갈색 계열일 수 있어요" (red 15번 42.1 · 60.4는 채도로, moderate red 51.1은 밝기로 빠짐)
MOD_DARK, MOD_LIGHT, MOD_VIVID, MOD_PALE_C, MOD_PALE_L = 35.0, 75.0, 56.0, 30.0, 60.0
GRAY_DARK, GRAY_LIGHT = 45.0, 75.0
BROWNISH_L, BROWNISH_C = 45.0, 35.0

# 화면 표시용 변환: XYZ(D50) → sRGB(D65) — Bradford 순응
_SRGB = colour.RGB_COLOURSPACES["sRGB"]
_D65 = _SRGB.whitepoint
_CAT_50_65 = colour.adaptation.matrix_chromatic_adaptation_VonKries(
    colour.xy_to_XYZ(D50), colour.xy_to_XYZ(_D65), transform="Bradford")
# ② 내 사진 모드: sRGB 선형 → XYZ(D65) → XYZ(D50). 이 순응을 빼면 회색이 모두 약간 푸르게 계산된다 (D13)
SRGB_TO_XYZ50 = np.linalg.inv(_CAT_50_65) @ _SRGB.matrix_RGB_to_XYZ


# ── 공통 ──────────────────────────────────────────────────────
def to_lab(xyz):
    return colour.XYZ_to_Lab(np.asarray(xyz, float), D50)


def lab_to_hex(lab):
    """Lab(D50) → 화면용 sRGB 색 견본 (#rrggbb)"""
    xyz = colour.Lab_to_XYZ(lab, D50)
    rgb = _SRGB.matrix_XYZ_to_RGB @ (_CAT_50_65 @ xyz)
    rgb = colour.cctf_encoding(np.clip(rgb, 0, 1), function="sRGB")
    return "#" + "".join(f"{int(round(v * 255)):02x}" for v in rgb)


def gains(illum):
    """조명 색 → 이득 [r/g, 1, b/g] (pipeline.apply_illuminant와 같음)"""
    illum = np.asarray(illum, float)
    return illum / illum[1]


def modifier(name, L, C):
    """기본 이름 + 밝기 · 채도 → 앞에 붙일 수식어 (진한 · 연한 · 어두운 · 밝은) 또는 None — 표시용, 이름은 안 바꿈"""
    if name in ("검정", "흰색", "갈색"):
        return None
    if name == "회색":
        return "어두운" if L < GRAY_DARK else ("밝은" if L > GRAY_LIGHT else None)
    if L < MOD_DARK:
        return "어두운"
    if L > MOD_LIGHT:
        return "연한" if C < MOD_PALE_C else "밝은"
    if C >= MOD_VIVID:
        return "진한"
    if L >= MOD_PALE_L and C < MOD_PALE_C:
        return "연한"
    return None


def describe(lab):
    """Lab → 이름 · 수식어 붙인 이름 · 가까운 이름 · 갈색 계열 여부 · L/C/h. NaN(조명 추정 실패)이면 이름 없음"""
    name = name_color(lab)
    if name is None:                   # NaN을 그대로 보내면 JSON이 못 받음 → 값 없이
        return {"name": None, "full": None, "near": None, "brownish": False, "lab": None, "hex": None}
    L, C, h = lab_to_lch(lab)
    mod = modifier(name, L, C)
    return {"name": name, "full": f"{mod} {name}" if mod else name, "near": near_name(lab, HINT),
            "brownish": bool(name == "빨강" and L < BROWNISH_L and C < BROWNISH_C),   # bool(): numpy 값이면 JSON이 못 받음
            "lab": {"L": round(L, 1), "C": round(C, 1), "h": round(h, 1)}, "hex": lab_to_hex(lab)}


CCT_LABEL = {"warm": "따뜻한 조명", "daylight": "주광", "cool": "푸른 조명"}


def cct_label(cct):
    """색온도 → 화면 글자. 경계는 채점의 조명 그룹(scoring.GROUPS)과 같게 (6500K는 푸른 조명 쪽)"""
    if cct is None or not np.isfinite(cct):
        return "알 수 없음"
    return next((CCT_LABEL[key] for key, _, lo, hi in GROUPS if lo <= cct < hi), "알 수 없음")


def josa_ro(word):
    """이름에 붙일 (으)로: 받침 없음 · ㄹ받침 → 로 (보라로), 그 밖의 받침 → 으로 (주황으로 · 회색으로)"""
    c = ord(word[-1]) - 0xAC00
    if not 0 <= c <= 11171:
        return "(으)로"
    return "로" if c % 28 in (0, 8) else "으로"


def roi_box(x, y, w, h, r=ROI_R):
    x, y = int(round(x)), int(round(y))
    if not (0 <= x < w and 0 <= y < h):
        raise ValueError("클릭한 점이 사진 밖입니다")
    return max(0, x - r), max(0, y - r), min(w, x + r + 1), min(h, y + r + 1)


def to_png(rgb8):
    buf = io.BytesIO()
    Image.fromarray(rgb8).save(buf, format="PNG")
    return buf.getvalue()


def shrink(img, longest=DISPLAY_MAX):
    h, w = img.shape[:2]
    s = min(1.0, longest / max(h, w))
    return img if s == 1.0 else cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)


# ── ① 데이터셋 모드 (Gehler, 평가와 같은 처리) ───────────────────────
@lru_cache(maxsize=1)
def _index():
    d = load_gehler_index(None)
    calib = set((ROOT / "splits" / "gehler_calib.txt").read_text().split())
    return d, {n: i for i, n in enumerate(d["names"])}, calib


def list_samples():
    d, _, calib = _index()
    return [{"name": n, "camera": c, "split": "보정용" if n in calib else "평가용"}
            for n, c in zip(d["names"], d["cams"])]


def exposure_scale(patches):
    """24칸 색 (24, 3) → 노출 배율 (pipeline.normalize_exposure와 같은 식: 회색 칸 G의 최소제곱)

    G 채널은 조명 이득으로 안 바뀌므로 모든 방법에 같은 배율이다 (D6)
    """
    nidx = [k - 1 for k in NEUTRALS]
    g, y = patches[nidx, 1], XYZ_STD[nidx, 1]
    return float(np.nansum(g * y) / np.nansum(g * g))


@lru_cache(maxsize=3)
def _gehler(name):
    """사진 하나를 읽고 조명 다섯 가지를 준비 (같은 사진을 여러 번 클릭할 때 다시 계산하지 않게 기억)"""
    d, pos, _ = _index()
    if name not in pos:
        raise KeyError(f"데이터셋에 없는 사진: {name}")
    k = pos[name]
    cam = gehler_camera(name)
    lin, valid = load_gehler_image(name)                 # 평가와 같은 입구: 포화 · 컬러체커 가림 · 블랙 레벨
    methods = load_methods("gehler")                     # {"gray_world": 1, "white_patch": inf, "shades_of_gray": p}
    est = sog_many(lin, valid, sorted(set(methods.values())))
    p = methods["shades_of_gray"]
    illums = {
        "기준선(고정)": np.array(PARAMS["baseline"][cam]),
        "Gray World": est[1],
        "White Patch": est[np.inf],
        f"Shades of Gray (p={p})": est[p],
        "상한선(정답 조명)": d["illum"][k],
    }
    return {"lin": lin.astype(np.float32), "cam": cam, "scale": exposure_scale(d["patches"][k]),
            "illums": illums, "main": f"Shades of Gray (p={p})", "base": "기준선(고정)", "gt": d["illum"][k]}


def name_camera_rgb(rgb, illum, cam, scale):
    """블랙 레벨 뺀 카메라 RGB (3,) + 조명 → Lab (평가 처리 ①~④: 이득 → 노출 → 행렬 → Lab)"""
    wb = np.asarray(rgb, float) / gains(illum) * scale
    return to_lab(MATRICES[cam] @ wb)


def illum_info(illum, cam):
    if not np.all(np.isfinite(illum)) or np.max(illum) <= 0:    # 추정 실패 (NaN을 그대로 보내면 JSON이 못 받음)
        return {"rgb": None, "cct": None, "label": "조명 추정 불가"}
    cct, _ = cct_duv(illum_xy(np.asarray(illum, float)[None], np.array([cam]), PARAMS["cct"]["how"]))
    c = float(cct[0])
    return {"rgb": [round(float(v), 4) for v in np.asarray(illum) / np.linalg.norm(illum)],
            "cct": int(round(c)) if np.isfinite(c) else None, "label": cct_label(c)}


def analyze_sample(name, x, y, norm=False):
    """norm=True면 x, y는 사진 너비 · 높이에 대한 비율(0~1) — 화면 그림 크기와 상관없이 같은 점"""
    g = _gehler(name)
    lin = g["lin"]
    h, w = lin.shape[:2]
    if norm:
        x, y = x * w, y * h
    x1, y1, x2, y2 = roi_box(x, y, w, h)
    roi = lin[y1:y2, x1:x2].reshape(-1, 3).astype(float)
    black = GEHLER_BLACK[g["cam"]]
    out = {"mode": "dataset", "roi": [x1, y1, x2, y2], "image_size": [w, h],
           "estimated_illuminant": illum_info(g["illums"][g["main"]], g["cam"])}
    if np.mean(np.any(roi + black > GEHLER_SAT_RAW, axis=1)) >= HALF:
        return {**out, "status": "uncertain", "reason": "too_bright", "message": "너무 밝아서(포화) 판단하기 어려워요"}
    mean = roi.mean(axis=0)
    if mean.min() < DARK_RAW:
        return {**out, "status": "uncertain", "reason": "too_dark", "message": "너무 어두워서 판단하기 어려워요"}
    rows = []
    for m, il in g["illums"].items():
        rows.append({"method": m, **describe(name_camera_rgb(mean, il, g["cam"], g["scale"]))})
    main = next(r for r in rows if r["method"] == g["main"])
    base = next(r for r in rows if r["method"] == g["base"])
    if main["name"] is None:
        # 이 사진은 자동 추정에 쓸 픽셀이 없어 조명을 알 수 없음 (평가에서도 틀린 것으로 셈)
        return {**out, "status": "uncertain", "reason": "no_illum", "message": "이 사진은 조명을 추정할 수 없어 판단하기 어려워요"}
    info = out["estimated_illuminant"]
    binfo = illum_info(g["illums"][g["base"]], g["cam"])        # 고정 보정이 가정하는 조명 (카메라별 보정용 평균)
    explain = None
    if base["name"] != main["name"] and info["cct"] and binfo["cct"]:
        # 기준선이 틀리는 이유 = 이 사진의 조명이 고정 보정이 가정한 조명과 달라서 → 어느 쪽으로 다른지 말해 준다
        side = "따뜻한" if info["cct"] < binfo["cct"] else "푸른"
        explain = (f"이 사진의 조명(약 {info['cct']:,}K)이 고정 보정이 가정한 조명(약 {binfo['cct']:,}K)보다 {side} 쪽이라, "
                   f"보정 전에는 '{base['name']}'{josa_ro(base['name'])} 보였어요")
    return {**out, "status": "ok", "reason": None, "color_name": main["name"], "near_name": main["near"],
            "display_name": main["full"], "brownish": main["brownish"],
            "baseline_name": base["name"], "baseline_illuminant": binfo, "explain": explain,
            "lab": main["lab"], "swatch": main["hex"], "methods": rows}


@lru_cache(maxsize=24)
def sample_image(name, view):
    """화면용 그림 (PNG). view = baseline(보정 전 = 고정 보정) · corrected(Shades of Gray로 보정)"""
    g = _gehler(name)
    il = g["illums"][g["base"] if view == "baseline" else g["main"]]
    img = shrink(g["lin"])
    wb = img.reshape(-1, 3).astype(float) / gains(il) * g["scale"]
    xyz = wb @ MATRICES[g["cam"]].T
    rgb = xyz @ (_SRGB.matrix_XYZ_to_RGB @ _CAT_50_65).T
    rgb = colour.cctf_encoding(np.clip(rgb, 0, 1), function="sRGB")
    return to_png((rgb.reshape(img.shape) * 255 + 0.5).astype(np.uint8))


# ── ② 내 사진 모드 (폰 JPG/PNG, 체험용) ────────────────────────────
def load_upload(data):
    """업로드 바이트 → 8비트 sRGB 배열 (세로 사진 회전 반영 · 긴 변 1,600 이하로 줄임)"""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    im.thumbnail((1600, 1600))
    return np.asarray(im, dtype=np.uint8).copy()


def upload_illum(srgb8):
    """사진 전체에서 Shades of Gray로 남은 색 기운 추정 (포화 픽셀은 뺌)"""
    lin = colour.cctf_decoding(srgb8.astype(float) / 255, function="sRGB")
    valid = ~np.any(srgb8 >= JPG_CLIP, axis=2)
    p = load_methods("gehler")["shades_of_gray"]
    return sog_many(lin, valid, [p])[p]


def correct_image(srgb8, illum, white=None):
    """사진 전체를 보정한 화면용 그림 (8비트 sRGB) — ② · ③의 '보정 후' 보기

    색 이름 계산과 같은 식: 선형으로 바꿔 조명 이득으로 나눔 (Shades of Gray: G는 그대로 / 흰 종이: 종이가 Y = WHITE_Y가 되게).
    화면 표시용이라 sRGB 그대로 둔다 (이름 계산의 D65 → D50 순응은 Lab으로 갈 때만 필요)
    """
    lin = colour.cctf_decoding(srgb8.astype(np.float32) / 255, function="sRGB")
    if white is not None:
        lin = lin / np.asarray(white["ref"], np.float32) * WHITE_Y
    elif illum is not None and np.all(np.isfinite(illum)) and np.max(illum) > 0:
        lin = lin / gains(illum).astype(np.float32)
    else:
        return srgb8                                   # 조명을 모르면 그대로
    out = colour.cctf_encoding(np.clip(lin, 0, 1), function="sRGB")
    return (out * 255 + 0.5).astype(np.uint8)


def same_color_share(srgb8, ref):
    """화면에서 ref(선형 RGB)와 색 방향이 MONO_TOL° 안인 픽셀의 비율 (포화 · 아주 어두운 픽셀은 빼고 셈, 밝기는 무시)

    비율만 알면 되므로 긴 변 약 160픽셀이 되게 건너뛰며 센다 (실시간 한 장에 약 47ms → 수 ms)
    """
    step = max(1, round(max(srgb8.shape[:2]) / 160))
    srgb8 = srgb8[::step, ::step]
    lin = colour.cctf_decoding(srgb8.astype(np.float32) / 255, function="sRGB")
    valid = ~np.any(srgb8 >= JPG_CLIP, axis=2) & (lin.max(axis=2) > 0.02)
    px = lin[valid]
    if len(px) == 0:
        return 1.0
    ref = np.asarray(ref, np.float32)
    cos = px @ ref / (np.linalg.norm(px, axis=1) * np.linalg.norm(ref) + 1e-12)
    return float(np.mean(cos > np.cos(np.radians(MONO_TOL))))


def cast_info(illum):
    """② 남은 색 기운 → 글자 (폰이 이미 화이트밸런스를 했으므로 K로 말하지 않음, D13)"""
    e = np.asarray(illum, float)
    ang = float(np.degrees(np.arccos(np.clip(e.sum() / (np.linalg.norm(e) * np.sqrt(3)), -1, 1))))
    if ang < 2:
        label = "거의 없음"
    else:
        label = "따뜻한 쪽(노랑 · 주황)" if e[0] > e[2] else "푸른 쪽"
    return {"rgb": [round(float(v), 4) for v in e / np.linalg.norm(e)], "cct": None, "label": f"남은 색 기운: {label}",
            "angle": round(ang, 1)}


def analyze_upload(srgb8, illum, x, y, norm=False, white=None):
    """white = 흰 종이 기준 {"ref": 종이의 선형 RGB} (③ 실시간에서 맞췄을 때) → 큰 이름을 흰 종이 기준으로"""
    h, w = srgb8.shape[:2]
    if norm:
        x, y = x * w, y * h
    x1, y1, x2, y2 = roi_box(x, y, w, h)
    roi8 = srgb8[y1:y2, x1:x2].reshape(-1, 3)
    if illum is None or not np.all(np.isfinite(illum)) or np.max(illum) <= 0:
        # 사진 전체가 새까맣거나 전부 포화 → 조명을 추정할 수 없음 (NaN을 그대로 보내면 서버가 답을 못 만듦)
        return {"mode": "upload", "roi": [x1, y1, x2, y2], "image_size": [w, h], "status": "uncertain", "reason": "no_illum",
                "message": "화면 전체가 너무 어둡거나 밝아서 판단하기 어려워요",
                "estimated_illuminant": {"rgb": None, "cct": None, "label": "조명 추정 불가", "angle": None}}
    out = {"mode": "upload", "roi": [x1, y1, x2, y2], "image_size": [w, h], "estimated_illuminant": cast_info(illum)}
    if np.mean(np.any(roi8 >= JPG_CLIP, axis=1)) >= HALF:
        return {**out, "status": "uncertain", "reason": "too_bright", "message": "너무 밝아서(하얗게 날아가서) 판단하기 어려워요"}
    if roi8.astype(float).mean(axis=0).max() <= JPG_DARK:
        return {**out, "status": "uncertain", "reason": "too_dark", "message": "너무 어두워서 판단하기 어려워요"}
    lin = colour.cctf_decoding(roi8.astype(float) / 255, function="sRGB").mean(axis=0)   # 선형으로 바꾼 뒤 평균
    before = describe(to_lab(SRGB_TO_XYZ50 @ lin))                                       # 보정 전 = 사진 그대로
    after = describe(to_lab(SRGB_TO_XYZ50 @ (lin / gains(illum))))                       # Shades of Gray로 보정
    methods = [{"method": "보정 전(사진 그대로)", **before}, {"method": "Shades of Gray로 보정", **after, "main": white is None}]
    main = after
    if white is not None:
        # 흰 종이 기준: 종이 색 = 조명 색, 종이 밝기 = 컬러체커 흰색(19번)과 같은 Y로 → 색과 밝기를 함께 맞춤
        main = describe(to_lab(SRGB_TO_XYZ50 @ (lin / np.asarray(white["ref"], float) * WHITE_Y)))
        methods.append({"method": "흰 종이 기준으로 보정", **main, "main": True})
    explain = None
    if before["name"] != main["name"]:
        explain = f"사진에 남은 색 기운 때문에 보정 전에는 '{before['name']}'{josa_ro(before['name'])} 보였어요"
    mono_warning = white_disagree = None
    if white is None:
        # C2: 누른 곳의 색이 화면 대부분을 채우면, 자동 추정이 그 색을 조명으로 보고 지웠을 수 있다
        share = same_color_share(srgb8, lin)
        if share >= MONO_SHARE:
            mono_warning = (f"화면의 {share:.0%}가 누른 곳과 같은 색이에요 — 한 가지 색이 화면을 채우면 자동 보정이 "
                            f"그 색을 조명으로 착각할 수 있어요. 다른 물건이 함께 보이게 조금 떨어져서 보세요")
    elif main["name"] != after["name"]:
        # C1: 흰 종이 기준과 자동 보정의 답이 다르면 알림 (크림 · 베이지 종이를 흰색으로 맞추면 여러 색에서 이렇게 됨)
        white_disagree = (f"흰 종이 기준과 자동 보정이 다르게 봐요 (자동 보정은 '{after['name']}') — "
                          f"맞춘 종이가 크림 · 베이지처럼 흰색이 아니면 흰 종이 기준이 틀렸을 수 있어요")
    dark_warning = None
    if main["lab"]["L"] < L_BLACK and main["lab"]["C"] < DARK_C and main["name"] != "검정":
        # C3: 밝기는 검정 범위인데 색이 조금 남아 유채색 이름이 나옴 — 어두운 곳은 폰의 밝기 곡선 · 반사광 때문에 색이 잘 틀어진다
        dark_warning = (f"아주 어두운 색이라 이름이 틀릴 수 있어요 — 검정일 수도 있어요 "
                        f"(어두운 곳은 폰 사진에서 색이 잘 틀어져요)")
    return {**out, "status": "ok", "reason": None, "color_name": main["name"], "near_name": main["near"],
            "display_name": main["full"], "brownish": main["brownish"],
            "baseline_name": before["name"], "explain": explain, "lab": main["lab"], "swatch": main["hex"],
            "white_used": white is not None, "mono_warning": mono_warning, "white_disagree": white_disagree,
            "dark_warning": dark_warning, "methods": methods}


# ── ③ 실시간 카메라 모드 (IP Webcam, 체험용) ─────────────────────────
#   폰의 IP Webcam이 주는 한 장(shot.jpg)을 ② 내 사진 모드와 똑같이 처리한다 (계산 부품을 새로 만들지 않음)
LIVE_MAX = 640                              # 실시간은 빠르게: 긴 변 640으로 줄여서 조명 추정 · 화면 표시
# 흰 종이 기준 (웹 표시용 값 — 평가 숫자와 무관, 써 보고 바꿀 수 있음)
LIVE_ALPHA = 0.3                            # 조명 추정을 장마다 30%씩만 새 값으로 (나머지는 이전 값) → 깜빡임 줄임
LIVE_RESET = 10.0                           # 새 추정이 10° 넘게 다르면 섞지 않고 바로 바꿈
WHITE_R = 20                                # 종이를 재는 영역: 41×41 픽셀 (640 프레임 기준)
WHITE_Y = 0.90                              # 종이 밝기를 컬러체커 흰색(19번, Y ≈ 0.90)과 같다고 봄
WHITE_CLIP_FRAC = 0.02                      # ① 영역의 2% 이상이 포화면 거절
WHITE_MIN = 0.10                            # ② 가장 밝은 채널 선형 평균 < 0.10 (8비트 약 89)이면 거절
WHITE_CV = 0.15                             # ③ 밝기 변동 15% 넘으면 거절
WHITE_ANGLE = 10.0                          # ④ 자동 추정과 10° 넘게 다르면 확인 필요 (Gehler 평가용 SoG 오차 중앙값 2.4°)
WHITE_REL = 0.5                             # ⑤ 장면의 밝은 곳(상위 2%)의 절반보다 어두우면 회색 물체일 수 있어 확인 필요
WHITE_DRIFT = 8.0                           # ⑥ 맞춘 뒤 자동 추정이 8° 넘게 변하면 다시 맞추라고 알림


def load_frame(data):
    """JPEG 바이트 → 8비트 sRGB 배열 (긴 변 LIVE_MAX 이하)"""
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((LIVE_MAX, LIVE_MAX))
    return np.asarray(im, dtype=np.uint8).copy()


def to_jpeg(rgb8, quality=80):
    buf = io.BytesIO()
    Image.fromarray(rgb8).save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def angle_deg(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(np.degrees(np.arccos(np.clip(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)), -1, 1))))


def smooth_illum(prev, new, alpha=LIVE_ALPHA, reset=LIVE_RESET):
    """이전 프레임까지의 조명(방향)과 새 추정을 섞는다 → 장마다 흔들리는 것을 줄임

    새 추정이 reset° 넘게 다르면(장면 · 조명이 바뀜) 섞지 않고 새 값으로 바로 바꾼다 (늦게 따라가지 않게)
    """
    new = np.asarray(new, float)
    if not np.all(np.isfinite(new)) or new.max() <= 0:
        return prev                                   # 이번 장은 추정 불가(새까맣거나 전부 포화) → 이전 값 유지 (없으면 None)
    new = new / np.linalg.norm(new)
    if prev is None:
        return new
    prev = np.asarray(prev, float)
    if angle_deg(prev, new) > reset:
        return new
    mix = (1 - alpha) * prev + alpha * new
    return mix / np.linalg.norm(mix)


def analyze_live(srgb8, x, y, white=None, illum=None):
    """프레임 한 장 + 비율 좌표(0~1) → ② 와 같은 결과 (mode만 live). 조명은 프레임마다 새로 추정

    white = {"ref": 종이 선형 RGB, "sog": 맞출 때의 자동 추정} → 흰 종이 기준으로 이름. 자동 추정이 맞출 때와
    WHITE_DRIFT° 넘게 달라지면 "조명이나 장면이 바뀐 것 같다"고 알린다 (안전장치 ⑥)
    """
    if illum is None:
        illum = upload_illum(srgb8)
    res = analyze_upload(srgb8, illum, x, y, norm=True, white=white)
    res = {**res, "mode": "live", "white_warning": None}
    if white is not None and res["status"] == "ok":
        drift = angle_deg(illum, white["sog"])
        if drift > WHITE_DRIFT:
            res["white_warning"] = f"흰 종이를 맞춘 뒤 조명이나 장면이 바뀐 것 같아요 (자동 추정이 {drift:.0f}° 달라짐) — 다시 맞추면 더 정확해요"
            res["explain"] = None          # 기준이 낡았을 수 있으니 "보정 전에는 ~로 보였어요" 설명은 빼고 경고만
    return res


def measure_white(srgb8, x, y):
    """③ 흰 종이로 맞추기: 비율 좌표(0~1) 둘레 넓은 영역 → 종이 색(선형 RGB) 또는 거절 이유 (안전장치 ①~③ 거절 · ④⑤ 확인 필요)

    ① 포화: 영역의 WHITE_CLIP_FRAC 이상이 250 이상 → 색 비율이 잘려 틀어짐
    ② 어두움: 가장 밝은 채널 선형 평균 < WHITE_MIN → 잡음이 커서 조명 색을 믿기 어려움
    ③ 고르지 않음: 밝기 변동(표준편차 / 평균) > WHITE_CV → 글씨 · 경계 · 그림자가 섞임
    ①~③은 측정 자체를 믿을 수 없어 거절. ④ · ⑤는 "확인 필요"(confirm) — 기준 후보를 함께 돌려주고, 사용자가 '그래도 쓰기'로 고를 수 있다
    (자동 추정이 틀린 장면 = 흰 종이 기준이 가장 필요한 장면이라 막지 않음, 10/30 의논)
    ④ 흰색 아닐 수 있음: 종이 색과 장면 자동 추정(Shades of Gray) 방향이 WHITE_ANGLE° 넘게 다름 → 크림색 · 베이지 · 색 있는 물체일 가능성
    ⑤ 회색 물체일 수 있음: 장면의 밝은 곳(포화 뺀 밝기 상위 2%)의 WHITE_REL 배보다 어두움 → 밝기 기준이 틀어짐
    한 가지 색 (C2, ④보다 먼저): 화면의 MONO_SHARE 이상이 종이와 같은 색 → 자동 추정도 종이에 끌려가 ④로 확인할 수 없음 → 확인 필요
    """
    h, w = srgb8.shape[:2]
    x1, y1, x2, y2 = roi_box(x * w, y * h, w, h, r=WHITE_R)
    roi8 = srgb8[y1:y2, x1:x2].reshape(-1, 3)
    out = {"roi": [x1, y1, x2, y2], "image_size": [w, h]}
    clip = float(np.mean(np.any(roi8 >= JPG_CLIP, axis=1)))
    if clip >= WHITE_CLIP_FRAC:
        return {**out, "ok": False, "reason": "too_bright",
                "message": f"종이가 너무 밝아 하얗게 날아갔어요 (영역의 {clip:.0%}) — 조명을 등지거나 폰을 조금 멀리 해 주세요"}
    lin = colour.cctf_decoding(roi8.astype(float) / 255, function="sRGB")
    ref = lin.mean(axis=0)
    if ref.max() < WHITE_MIN:
        return {**out, "ok": False, "reason": "too_dark", "message": "종이가 너무 어두워요 — 더 밝은 곳에서 맞춰 주세요"}
    lum = lin @ np.array([0.2126, 0.7152, 0.0722])
    cv = float(lum.std() / lum.mean())
    if cv > WHITE_CV:
        return {**out, "ok": False, "reason": "not_uniform",
                "message": f"네모 안이 고르지 않아요 (글씨 · 경계 · 그림자, 변동 {cv:.0%}) — 흰 부분만 네모에 꽉 차게 비춰 주세요"}
    sog = upload_illum(srgb8)
    ang = angle_deg(ref, sog)
    cand = {"ref": [float(v) for v in ref], "sog": [float(v) for v in sog]}
    share = same_color_share(srgb8, ref)
    if share >= MONO_SHARE:
        # C2: 화면 대부분이 종이와 같은 색이면 자동 추정도 종이에 끌려가 ④가 의미 없다 (노란 면 자체로 맞춰도 0°로 통과하던 문제)
        return {**out, **cand, "ok": False, "confirm": True, "reason": "one_color",
                "message": f"화면의 {share:.0%}가 종이와 같은 색이라 흰색인지 확인할 수 없어요 — 다른 물건이 함께 보이게 조금 떨어져서 "
                           f"맞춰 주세요. 흰 종이가 맞으면 '그래도 쓰기'를 누르세요"}
    if ang > WHITE_ANGLE:
        return {**out, **cand, "ok": False, "confirm": True, "reason": "not_white",
                "message": f"흰색이 아닐 수도 있어요 (자동 추정과 {ang:.0f}° 다름). 크림색 · 베이지는 기준으로 쓰면 색이 틀어져요 — "
                           f"흰 종이가 맞으면 '그래도 쓰기'를 누르세요 (한 가지 색이 화면을 채우면 자동 추정이 틀려서 이렇게 보일 수 있어요)"}
    full = colour.cctf_decoding(srgb8.astype(float) / 255, function="sRGB")
    keep = ~np.any(srgb8 >= JPG_CLIP, axis=2)
    bright = float(np.percentile(full[keep] @ np.array([0.2126, 0.7152, 0.0722]), 98)) if keep.any() else lum.mean()
    if lum.mean() < WHITE_REL * bright:
        return {**out, **cand, "ok": False, "confirm": True, "reason": "not_white_gray",
                "message": f"장면의 밝은 곳보다 많이 어두워요 ({lum.mean() / bright:.0%}) — 회색 물체면 밝기가 틀어져요. "
                           f"흰 종이가 맞으면 '그래도 쓰기'를 누르세요"}
    return {**out, **cand, "ok": True, "confirm": False, "reason": None,
            "checks": {"clip": round(clip, 3), "cv": round(cv, 3), "angle": round(ang, 1)},
            "message": "흰 종이 기준으로 맞췄어요"}


# ── 직접 실행하면: 평가 계산과 같은지 점검 ──────────────────────────
if __name__ == "__main__":
    from pipeline import patches_to_lab, name_patches, normalize_exposure, apply_illuminant
    d, _, _ = _index()
    calib = (ROOT / "splits" / "gehler_calib.txt").read_text().split()[:5]
    n_same = n_all = 0
    for name in calib:
        g = _gehler(name)
        k = list(d["names"]).index(name)
        P = d["patches"][k]
        # 노출 배율이 pipeline과 같은지
        il = g["illums"][g["main"]]
        ref = normalize_exposure(apply_illuminant(P[None], il[None]))[0]
        mine = P / gains(il) * g["scale"]
        assert np.allclose(np.nan_to_num(ref), np.nan_to_num(mine)), "노출 배율이 평가와 다름"
        # 다섯 방법 모두 24칸 이름이 평가 계산(patches_to_lab → name_patches)과 같은지
        for m, il in g["illums"].items():
            want = name_patches(patches_to_lab(P[None], il[None], np.array([g["cam"]]), MATRICES))[0]
            for j in range(24):
                if np.isnan(P[j]).any():
                    continue
                got = describe(name_camera_rgb(P[j], il, g["cam"], g["scale"]))["name"]
                n_all += 1
                n_same += got == want[j]
    print(f"보정용 {len(calib)}장 × 다섯 방법 × 24칸: 평가 계산과 같은 이름 {n_same} / {n_all}")
    assert n_same == n_all
    # ② sRGB 회색은 D65 → D50 순응 뒤 채도 0이어야 함
    gray = describe(to_lab(SRGB_TO_XYZ50 @ np.array([0.2, 0.2, 0.2])))
    print(f"sRGB 회색 (0.2, 0.2, 0.2) → {gray['name']}, 채도 {gray['lab']['C']}")
    assert gray["lab"]["C"] < 0.5 and gray["name"] == "회색"
    print("조사:", ", ".join(f"{w}{josa_ro(w)}" for w in ["주황", "보라", "회색", "파랑", "노랑"]))
    assert [josa_ro(w) for w in ["주황", "보라", "회색"]] == ["으로", "로", "으로"]
    print("✅ engine.py 점검 통과 — 웹 계산이 평가 계산과 같음")