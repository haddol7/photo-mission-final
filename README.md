# 눈도장

방장이 타겟을 촬영해 등록하면 팀원이 같은 실물을 찾아 카메라로 인증하는 사진 미션 서비스입니다. 웹과 Android 앱에서 같은 방의 미션과 촬영 기록을 확인할 수 있습니다.

[기말 보고서](<FinalTerm 보고서.pptx>) · [서비스 및 소스코드 주소](url.txt)

## 제출물 구성

| 경로 | 내용 |
| --- | --- |
| [Edge_System](Edge_System/) | Python 엣지. WebRTC 영상 수신, YOLOv5 후보 검출, OpenCV 기반 등록 타겟 비교, 판정 결과 전송 |
| [Service_System](Service_System/) | PythonAnywhere용 Django 서비스. 웹 화면, 계정·방·미션 관리, 인증 및 이미지 조회 API |
| [Client_System](Client_System/) | Java 기반 Android 앱. 카메라 촬영, 미션 참여, 이미지 목록 및 상세 조회 |
| [tests](tests/) | 회귀 테스트, 실기기 테스트 케이스, Blender 장면 비교 자료 |
| [tools](tools/) | 모델 준비 도구, 분석 PC와 실기기 테스트 실행기 |

## 자유 기능

- **F1 실물 확인 및 촬영** — 방장은 영상에서 타겟을 선택해 여러 각도로 등록합니다. 팀원이 촬영하면 엣지가 등록 자료와 비교하고, 서비스가 판정과 사진을 저장합니다.
- **F2 소셜·미션** — 초대 코드로 방에 참여합니다. 방장은 인증 일정과 선택적 위치 조건을 설정하고, 참여자는 완료 기록과 방 랭킹을 확인합니다.
- **F3 보물찾기** — 위치를 등록한 타겟으로 방장이 게임을 시작합니다. 팀원은 레이더의 방향 점수와 남은 거리를 보며 이동하고 타겟을 촬영합니다.

## 실행 방법

명령은 저장소 최상위에서 시작합니다. Django와 엣지는 WSL2 Ubuntu에서, Android 빌드는 Windows에서 실행합니다.

**1. Python 환경 및 엣지 모델 준비** (WSL2, Python 3.12 및 uv)

```bash
uv venv --python 3.12 ~/.venvs/final_project
source ~/.venvs/final_project/bin/activate
uv pip install -r Service_System/requirements.txt -r Edge_System/requirements.txt
python tools/setup_foreground_runtime.py
uv pip install kornia==0.8.2
python tools/setup_learned_runtime.py --install
```

**2. Django 서비스 실행** (WSL2)

```bash
source ~/.venvs/final_project/bin/activate
python Service_System/manage.py migrate
python Service_System/manage.py runserver 127.0.0.1:8000
```

**3. 엣지 실행** (별도 WSL2 터미널)

```bash
source ~/.venvs/final_project/bin/activate
python Edge_System/main.py
```

로컬 웹은 [localhost:8000](http://localhost:8000/)에서 엽니다. 타겟 등록과 촬영 인증에는 분석 PC의 엣지가 실행 중이어야 합니다. 휴대폰 브라우저에서 카메라와 위치를 사용하려면 HTTPS와 기기 권한이 필요합니다.

**4. Android 앱 빌드** (Windows, Android SDK 36 및 Android Studio JBR)

```powershell
cd Client_System
.\gradlew.bat :app:assembleStandardDebug
```

앱의 로그인 화면에서 **연결 설정**을 열어 Django 서버 주소를 지정합니다. 위 로컬 서버에 Android 에뮬레이터로 접속할 때는 `http://10.0.2.2:8000`을 사용합니다. 휴대폰 시험에는 [실기기 테스트 관리자](<tools/실기기 테스트 관리자.cmd>) 또는 [아이폰 Wi-Fi 실행기](<tools/아이폰 Wi-Fi 테스트.cmd>)를 사용합니다.

## 환경변수

실행 전에 각 프로세스의 환경에 설정합니다.

| 실행 대상 | 변수 이름 | 용도 |
| --- | --- | --- |
| Django | `DJANGO_SECRET_KEY` | 서비스 서명 키 |
| Django | `MISSION_EDGE_TOKEN` | 엣지 요청 인증 |
| Django 배포 | `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | 서비스 도메인과 신뢰할 HTTPS 출처 |
| Python 엣지 | `EDGE_API_KEY` | 서비스의 `MISSION_EDGE_TOKEN`과 일치하는 인증 키 |
| Python 엣지 | `MISSION_API_URL` | Django API 기본 주소. 경로는 `/api/v1/`로 끝납니다. |

YOLOv5 모델 정보와 라이선스는 [엣지 모델 폴더](Edge_System/models/)에, 분리·특징 매칭 모델의 출처는 [분리 모델 고지](Edge_System/open_source_notice.txt)와 [특징 매칭 모델 고지](Edge_System/learned_open_source_notice.txt)에 있습니다.
