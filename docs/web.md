# 웹 시제품 (FastAPI)

[← README로 돌아가기](../README.md)

| 모드 | 사진 | 처리 | 보여 주는 것 |
|---|---|---|---|
| ① 데이터셋 (실험 재현) | Gehler 568장 중 고르기 | 평가와 **완전히 같은** 계산 (600 / 600 일치 자기 점검) | 다섯 방법 비교 · 추정 조명 색온도 · 보정 전/후 그림 |
| ② 내 사진 (체험) | JPG/PNG 올리기 (저장 안 함) | sRGB 되돌리기 → Shades of Gray → sRGB 행렬 | 보정 전 vs 보정 후 이름 · 남은 색 기운 |
| ③ 실시간 카메라 (체험) | 폰 IP Webcam (같은 와이파이, 초당 약 7~10장) | ②와 같음 + 조명 추정을 장마다 부드럽게 | ②와 같음 + **흰 종이 기준**(선택) |

- **틀릴 수 있을 때는 말한다**: 포화 · 너무 어두움 → "판단하기 어려워요", 이름 경계 근처 → "○○에 가까움", 아주 어두운 색 → "검정일 수도 있어요"
- **흰 종이 기준** (③, 평가하지 않은 선택 기능): A4 종이로 조명 색과 밝기를 직접 맞춘다.
  측정을 믿을 수 없으면 거절(포화 · 어두움 · 고르지 않음), 흰색이 아닐 수 있으면 확인(흰색 아님 · 회색 물체 · 화면 대부분이 한 색), 맞춘 뒤 조명이 바뀌면 경고
- **수식어**: 큰 이름에 "진한 · 연한 · 어두운 · 밝은"을 한 단어만 붙인다 (기본 이름은 평가와 같은 11색 그대로)
- **"85.1%"는 ① 데이터셋 모드의 숫자다.** ② · ③은 폰이 밝기를 정하고 사진을 가공하므로 체험용이고, 정답률을 따로 재지 않았다

## 실행

```bash
pip install -r requirements.txt          # fastapi · uvicorn · python-multipart 포함
python app/engine.py                     # 자기 점검 ①: 웹 계산이 평가 계산과 같은지 (✅ 600 / 600, data/ 필요)
python app/check_web.py                  # 자기 점검 ② · ③: 가짜 카메라로 보정 · 흰 종이 기준 · 안전장치 (✅ 49개, data/ 없이)
uvicorn app.main:app --port 8000         # 레포 폴더에서 → 브라우저로 http://localhost:8000 (WSL이면 Windows 브라우저)
python app/fake_ipwebcam.py              # (폰 없이 ③ 시험) 가짜 IP Webcam → ③에 주소 127.0.0.1:8080. --light warm 으로 조명 고정
```

## 자세히

- 포화되거나 너무 어두운 곳은 "판단하기 어려워요", 이름 경계 근처는 "○○에 가까움"을 함께 보여 준다 (D13, 기준은 22).
  큰 이름에는 밝기 · 채도로 수식어를 붙인다 (예: "진한 빨강" · "연한 주황" — 기본 이름은 평가와 같고 앞에 한 단어만, D13 11/2 보완 15)
- **"정답률 85.1%"는 ① 데이터셋 모드의 숫자다** — 가공 전 원본 사진에서, 컬러체커 회색 칸으로 밝기를 맞춘 조건. 이름 규칙 · 카메라 행렬 · p · 기준선 조명은 ② · ③도 똑같이 쓰지만, ② · ③은 폰이 밝기를 정하고 사진을 가공하므로 **체험용**이고 정답률을 따로 재지 않았다
- ③에서 보정 효과를 보려면 IP Webcam의 화이트 밸런스를 자동이 아닌 값(예: 전구색)으로 **고정**한다 — 자동이면 폰이 조명 색을 먼저 빼서 보정 전 · 후가 거의 같다.
  흰 종이 기준을 쓸 때는 **노출도 고정**한다 (PC 브라우저로 폰 주소 → 수동 센서 제어 → 센서 제어를 수동으로 → ISO · 노출) — 자동이면 종이를 볼 때와 물건을 볼 때 밝기가 달라져 검정 · 회색이 틀어진다.
  아주 어두운 색(밝기는 검정 범위인데 색이 조금 남음)은 "검정일 수도 있어요"를 함께 보여 준다
- **흰 종이 기준** (③, 평가하지 않은 기능): 화면 가운데 네모에 A4 복사 용지처럼 새하얀 종이를 비추고 누르면 그 종이로 조명 색과 밝기를 맞춘다.
  측정을 믿을 수 없으면 거절하고(포화 · 어두움 · 고르지 않음), 흰색이 아닐 수 있으면 확인을 받는다(흰색 아님 · 회색 물체 · 화면 대부분이 한 색). 크림 · 베이지 종이는 막지 못해 "두 방법이 다르게 봐요"로만 알린다 (D13 11/2 보완)
- ①은 `data/`와 `outputs/gehler_index.csv`(02)가 있어야 한다. 없으면 ② · ③만 쓸 수 있다

## API (`app/main.py`)

인증 없음 · 데이터베이스 없음. 올린 사진은 서버 메모리에만 최근 20장 보관하고 디스크에 저장하지 않는다 (서버를 끄면 사라짐).

| 주소 | 보내는 것 | 돌려주는 것 |
|---|---|---|
| `GET /` | — | 화면 (`app/static/index.html`) |
| `GET /api/samples` | — | ① 사진 목록 `available` · `samples`(`name` · `camera` · `split`). `data/` · `outputs/gehler_index.csv`가 없으면 `available: false` |
| `GET /api/sample/{name}/image` | `view` = baseline · corrected | ① 화면용 PNG (보정 전 = 고정 보정 · 보정 후 = Shades of Gray) |
| `POST /api/upload` | 사진 파일 (JPG · PNG, 25MB 이하) | `upload_id` · `width` · `height` |
| `GET /api/upload/{id}/image` | `view` = before · after | ② 화면용 JPEG (긴 변 1,600 이하로 줄인 것) |
| `POST /api/analyze` | `sample` 또는 `upload_id`, `x`, `y`, `normalized`(true면 0~1 비율) | `status`(ok · uncertain) · `reason` · `message` · `color_name` · `display_name`(수식어 붙인 이름) · `near_name` · `brownish` · `baseline_name` · `estimated_illuminant` · `explain` · `lab` · `swatch` · `methods` (②는 `mono_warning` · `white_disagree` · `dark_warning`도) |
| `POST /api/live` | `camera`(폰 주소, 사설 IP만), `x`, `y`, `white`?, `view` = before · after | `/api/analyze` ②와 같은 결과 + `white_warning` · `frame`(그 장의 JPEG) · `timing_ms` |
| `POST /api/live/white` | `camera`, `x`, `y` | 흰 종이 기준(`ok` · `ref` · `sog`) 또는 거절 · 확인 이유(`reason` · `message` · `confirm`) |

오류는 `{"detail": 이유}`로 돌려준다 — 400 잘못된 값 · 404 없는 사진 · 413 너무 큰 사진 · 502 폰 연결 실패
