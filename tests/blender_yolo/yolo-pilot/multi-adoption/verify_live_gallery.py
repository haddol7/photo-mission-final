"""Check the new and earlier case IDs against the gallery served by the local PC."""
import hashlib
import json
from urllib.request import urlopen

base='http://127.0.0.1:8567/'
with urlopen(base+'index-data.json') as response:
    cases=json.load(response)['cases']
assert [c['id'] for c in cases] == list(range(1,len(cases)+1))
groups={g:[c for c in cases if c['group']==g] for g in
        ('제품 후보 추천 · 최초 이식','제품 후보 추천 · 웹 및 앱')}
seen=set()
for group, members in groups.items():
    assert len(members)==16
    for case in members:
        assert case['hostId'] and len(case['frames'])==5
        for frame in case['frames']:
            assert frame['why'] and 'proposals' in frame
            sha=frame['p']
            if sha not in seen:
                with urlopen(base+'original/'+sha+'.png') as r:
                    assert hashlib.sha256(r.read()).hexdigest()==sha
                seen.add(sha)
    print(group,len(members),'cases',members[0]['id'],members[-1]['id'])
print(len(seen),'full-resolution PNGs verified')
ui = [c for c in cases if c['group']=='웹과 앱 실시간 촬영 화면']
if ui:
    captures=sum(len(c['frames']) for c in ui)
    assert len(ui)==8 and captures in (15,16)
    for case in ui:
        for frame in case['frames']:
            sha=frame['p']
            with urlopen(base+'original/'+sha+'.png') as r:
                assert hashlib.sha256(r.read()).hexdigest()==sha and frame['why']
    print('Web and Android UI:',ui[0]['id'],ui[-1]['id'],captures,'original captures')
