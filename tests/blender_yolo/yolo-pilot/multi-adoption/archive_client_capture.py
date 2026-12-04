"""Archive the actual localhost and Android emulator UI captures as immutable gallery inputs."""
from pathlib import Path
import hashlib
import json
import shutil

here = Path(__file__).resolve().parent
local = here.parents[2]
out = here / 'product-clients'
out.mkdir(exist_ok=True)
camera = 'Blender 장면을 가상 카메라로 전송한 화면입니다.'
cases = [
    ('Android 방장 · 초기 화면','host',camera, [
        ('device-lab-check/android-host-candidates.png','화면에서 검출된 물체 후보를 표시했습니다.'),
        ('device-lab-check/android-host-selected.png','선택한 후보의 촬영 영역을 엣지가 확인했습니다.')]),
    ('Android 팀원 · 초기 화면','user',camera, [
        ('device-lab-check/android-member-candidates.png','등록된 미션에 들어가 후보를 찾았습니다.'),
        ('device-lab-check/android-member-selected.png','엣지가 팀원이 선택한 영역을 확인했습니다.'),
        ('device-lab-check/android-member-result.png','정지 입력에서 서로 다른 시점이 부족해 다시 촬영 판정을 받았습니다.')]),
    ('Android 방장','host',camera, [
        ('device-lab-check/android-final-host-candidates.png','후보 목록이 나타나도 영상 표시 크기가 유지됩니다.'),
        ('device-lab-check/android-final-host-selected.png','방장이 지정한 물체의 영역이 고정됐습니다.')]),
    ('Android 팀원','user',camera, [
        ('device-lab-check/android-final-member-candidates.png','검출한 후보와 촬영 영상의 정렬을 확인했습니다.'),
        ('device-lab-check/android-final-member-selected.png','선택한 물체를 새 촬영 영역으로 사용합니다.'),
        ('device-lab-check/android-final-member-result.png','정지 입력의 다시 촬영 판정을 받았습니다. 같은 시도 번호로 웹에서도 결과를 확인했습니다.')]),
    ('PC 웹 방장','host',camera, [
        ('final-web-selection-register.png','방장의 목표 등록 화면에 두 개의 후보가 표시됐습니다.')]),
    ('웹 팀원','user',camera, [
        ('final-web-selection-verify.png','좁은 브라우저 창에서 팀원에게 두 후보를 표시했습니다.'),
        ('final-web-participant-record.png','팀원 요청으로 저장된 다시 촬영 판정의 상세 화면입니다.')]),
    ('웹 미션 위치 확인','user','위치는 브라우저 시험에서 지정한 좌표입니다.', [
        ('final-web-gps.png','허용 반경 50m, 기준점까지 111m, 위치 측정 오차 5m로 표시됐습니다.')])]
registration=[('final-web-registered-record.png','서버가 서로 다른 다섯 시점의 기준 특징과 등록 완료 기록을 저장했습니다.')]
if (local/'final-web-registered-reference.png').is_file():
    registration.append(('final-web-registered-reference.png','같은 방에서 다시 연 미션 카드에 등록한 기준 사진이 표시됐습니다.'))
cases.append(('PC 웹 방장 등록 완료','host','별도 다각도 Blender 영상을 PC 웹 카메라 입력으로 전송했습니다.',registration))
manifest=[]
for name,role,note,inputs in cases:
    row=dict(name=name,role=role,note=note,frames=[])
    for rel,caption in inputs:
        src=local/rel
        sha=hashlib.sha256(src.read_bytes()).hexdigest()
        dest=out/(sha+'.png')
        if not dest.exists():
            shutil.copyfile(src,dest)
        assert hashlib.sha256(dest.read_bytes()).hexdigest()==sha
        row['frames'].append(dict(path=dest.name,sha256=sha,description=caption))
    manifest.append(row)
(out/'manifest.json').write_text(json.dumps(dict(cases=manifest),indent=1,ensure_ascii=False)+'\n')
