# Blender 사진 미션 후보 검증

`yolo-pilot/paired-score.json`에 촬영 시퀀스별 중앙 조준 및 YOLO 후보 방식의 최종 판정이 있다. `yolo-pilot/replay-*.json`에는 실제 등록 결과와 두 방식의 프레임별 안내가 있다. `preflight-stale-prior/`의 초기 결과는 이전 프레임의 마스크가 사용된 실험이므로 최종 집계에서 제외했다.

## 저장된 결과 재집계

이 저장소에서 Python 3로 아래 명령을 실행한다. 표준 라이브러리와 동봉한 JSON만 사용하며 `paired-score.json`을 다시 쓴다. 이는 기록된 판정을 다시 집계하는 작업이다.

```sh
python3 tests/blender_yolo/yolo-pilot/score.py
python3 tests/blender_yolo/yolo-pilot/localization.py
python3 tests/blender_yolo/yolo-pilot/compare_candidates.py --through improved-v2
python3 tests/blender_yolo/yolo-pilot/compare_candidates.py --through improved-v3
python3 tests/blender_yolo/yolo-pilot/compare_candidates.py --through improved-v4
python3 tests/blender_yolo/yolo-pilot/compare_candidates.py --through improved-v5
```

## 영상 추론을 다시 실행하려면

실제 실험에서는 상위 작업 공간의 `.local/final-3d-audit/` 아래에 이 폴더와 같은 구조를 두었다. 원본 Blender 장면, 렌더된 PNG, 공통평가 02의 YOLOv5 가중치, Edge 인식 모델은 별도 자산이다. 자산 경로를 현재 환경에 맞추고, 각 입력 프레임의 SHA-256을 원래 촬영 목록과 대조해야 한다. `manifest.json`에 증빙별 원본 해시와 보관본 해시가 있다. 입력 목록 11개의 장면 파일 및 텍스처 절대 경로는 `<LOCAL_ASSET>`으로 치환했다. `gallery-http.log`와 `gallery-browser.log`는 로컬 갤러리 검증 로그 원본이다.

1. `clutter/`와 `busy-background/`의 원래 장면을 준비한다. 새 좌우 배치 장면은 Blender에서 `yolo-pilot/render_side.py`로 생성했다. 기존 장면 렌더 유틸리티는 저장소의 `tests/render_outdoor_scene.py`에 있다.
2. YOLOv5가 설치된 별도 WSL 환경에서 `run_boxes.py --out <새 JSON> <입력 목록> ...`로 후보를 얻는다. 투영 경계와 정답 라벨은 사후 채점용이다.
3. 기말 Edge 가상환경에서 `replay.py CokeCan iMacPro barrel`로 등록 자료와 기존 장면 결과를 만든다. `replay_holdout.py`, `replay_side.py`, `extra_hydrant.py`가 진열대, 좌우 배치, 소화전 조건을 각각 처리한다. 실행 시 필요한 후보 파일 이름은 각 스크립트에 고정돼 있다. 마지막에 `score.py`로 합산한다.

`improved-v1`부터 `improved-v5`까지 같은 일곱 입력 목록을 사용했다. v1과 v2를 재생하려면 별도 실험 디렉터리에서 `improved-v1/improved_candidates.py`를 `improved_candidates.py`로 복사한다. `recapture/render_followup.py`와 `recapture/replay_followup.py`도 이때의 소스 해시를 확인한다. v3 이후에는 상위 `improved_candidates.py`를 사용한다. `run_improved.py`의 각 버전 실행 옵션은 차례로 기본 모드, `--deduplicate`, `--appearance`, `--applicable`, `--shared`이다. 실행 시간은 장비 부하에 따라 달라진다.

`recapture/manifest.json`은 첫 촬영에서 실제로 표시된 안내와 가상 카메라의 후속 촬영을 연결한다. `recapture/replay.json`, `replay-appearance.json`, `replay-applicable.json`, `replay-shared.json`에는 v1, v3, v4, v5의 재촬영 결과가 있다. `v2-probe/marked`와 `marked-holdout`은 표식이 있는 별도 물체로 같은 외관 검사 규칙을 평가한 자료다. `replay*.json`의 `trace`는 프레임별 판정, `final_tracks`는 마지막에 남은 후보, `selected_track`은 승인한 후보를 나타낸다.

## 한 화면에 놓인 여러 물체 비교

등록한 물체가 있는 촬영과 복제 캔만 있는 촬영을 포함한 16개 사례의 [비교 결과와 설계 채택 판단](ADOPTION.md).

`yolo-pilot/multi-adoption/PROTOCOL.md`에 사전 판정 기준이 있다. `manifest.json`은 장면별로 보이는 물체와 촬영 조건을 기록한다. `detections.json`에는 YOLOv5가 RGB에서 찾아낸 상자가, `replay.json`에는 같은 영상을 세 가지 방식으로 처리한 결과가 있다. `baseline`은 중앙 인증, `central_guard`는 같은 중앙 인증에 외관 차이 검사를 더한 경우, `yolo`는 YOLO 후보마다 인증과 외관 검사를 수행한 경우다. `masks/`에는 인증기가 본 전경을 원본 좌표와 해상도로 저장했다. 각 마스크 파일 이름은 PNG 바이트의 SHA-256이다.

`python3 tests/blender_yolo/yolo-pilot/multi-adoption/score.py`로 관측 기록과 가시 영역에서 채점 결과를 다시 계산할 수 있다. `replay.json`의 `timing_summary`는 입력별로 분할과 특징점 캐시를 먼저 채운 WSL 재생 시간이다. 카메라를 조작하는 실제 사용자의 소요 시간은 별도 현장 측정이 필요하다.

`first-finish.json`은 완료 안내가 처음 켜진 프레임에서 실제 인증기를 종료한 결과다. `verified-rgb/`에 들어 있는 `*-index.npz`는 Blender에서 보이는 픽셀마다 물체 번호를 기록한 압축 배열이다. OpenCV와 NumPy가 있는 Python에서 `python3 tests/blender_yolo/yolo-pilot/multi-adoption/pixel_audit.py`를 실행하면 이 배열과 전경 PNG를 겹쳐 같은 물체를 승인했는지 다시 채점한다. `masks/`에는 인증기가 본 픽셀, `*-index.npz`에는 채점에 쓰는 정답이 있다. 실행 로그의 개인 로컬 경로를 치환한 경우 `manifest.json`에 원본 및 보관본 해시를 구분해 기록했다.

`yolo-pilot/multi-adoption/search-utility/`에는 안내받은 후보 쪽으로 이동한 촬영과 기존 화면 중앙 쪽으로 이동한 촬영이 짝지어 있다. 이 디렉터리에서 `python3 framing.py`를 실행하면 가시 픽셀을 이용해 실제 표적이 화면 중앙에서 떨어진 거리를 다시 계산한다. `python3 judge_search.py`는 저장된 재생 기록과 픽셀 마스크로 두 촬영의 인증 결과를 대조한다. Blender 원본 장면과 RGB는 로컬 갤러리 작업 공간에 보관했다.
