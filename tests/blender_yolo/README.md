# Blender 사진 미션 후보 검증

`yolo-pilot/paired-score.json`에 촬영 시퀀스별 중앙 조준 및 YOLO 후보 방식의 최종 판정이 있다. `yolo-pilot/replay-*.json`에는 실제 등록 결과와 두 방식의 프레임별 안내가 있다. `preflight-stale-prior/`의 초기 결과는 이전 프레임의 마스크가 사용된 실험이므로 최종 집계에서 제외했다.

## 저장된 결과 재집계

이 저장소에서 Python 3로 아래 명령을 실행한다. 표준 라이브러리와 동봉한 JSON만 사용하며 `paired-score.json`을 다시 쓴다. 이는 기록된 판정을 다시 집계하는 작업이다.

```sh
python3 tests/blender_yolo/yolo-pilot/score.py
python3 tests/blender_yolo/yolo-pilot/localization.py
```

## 영상 추론을 다시 실행하려면

실제 실험에서는 상위 작업 공간의 `.local/final-3d-audit/` 아래에 이 폴더와 같은 구조를 두었다. 원본 Blender 장면, 렌더된 PNG, 공통평가 02의 YOLOv5 가중치, Edge 인식 모델은 별도 자산이다. 자산 경로를 현재 환경에 맞추고, 각 입력 프레임의 SHA-256을 원래 촬영 목록과 대조해야 한다. `manifest.json`에 증빙별 원본 해시와 보관본 해시가 있다. 입력 목록 11개의 장면 파일 및 텍스처 절대 경로는 `<LOCAL_ASSET>`으로 치환했다. `gallery-http.log`와 `gallery-browser.log`는 로컬 갤러리 검증 로그 원본이다.

1. `clutter/`와 `busy-background/`의 원래 장면을 준비한다. 새 좌우 배치 장면은 Blender에서 `yolo-pilot/render_side.py`로 생성했다. 기존 장면 렌더 유틸리티는 저장소의 `tests/render_outdoor_scene.py`에 있다.
2. YOLOv5가 설치된 별도 WSL 환경에서 `run_boxes.py --out <새 JSON> <입력 목록> ...`로 후보를 얻는다. 투영 경계와 정답 라벨은 사후 채점용이다.
3. 기말 Edge 가상환경에서 `replay.py CokeCan iMacPro barrel`로 등록 자료와 기존 장면 결과를 만든다. `replay_holdout.py`, `replay_side.py`, `extra_hydrant.py`가 진열대, 좌우 배치, 소화전 조건을 각각 처리한다. 실행 시 필요한 후보 파일 이름은 각 스크립트에 고정돼 있다. 마지막에 `score.py`로 합산한다.
