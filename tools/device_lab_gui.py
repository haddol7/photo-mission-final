"""Windows control panel for the photo mission's local USB device lab."""
import os
import queue
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / 'Client_System'
WSL_ROOT = '/mnt/' + ROOT.drive[0].lower() + ROOT.as_posix()[2:]
WSL = ['wsl.exe', '-d', 'Ubuntu', '--cd', WSL_ROOT, '--exec']
CONTROL = WSL + ['sh', '-c', 'exec "$HOME/.venvs/final_project/bin/python" tools/device_lab_wsl.py "$@"', 'lab']
API_URL = 'http://127.0.0.1:8183'
SCOPES = {'전체':'all','Django 서버':'service','영상 릴레이':'relay','인식 엣지':'edge'}
FLAVORS = {'방장':'host','팀원':'member'}
LOCAL = Path(os.environ['LOCALAPPDATA'])
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def first_path(paths, relative):
    for root in paths:
        if root and (Path(root)/relative).is_file():
            return Path(root)
    raise RuntimeError(f'{relative} 파일을 찾을 수 없습니다. Android Studio와 SDK 경로를 확인하세요.')


def sdk():
    return first_path([os.getenv('ANDROID_HOME'),os.getenv('ANDROID_SDK_ROOT'),
                       LOCAL/'Programs/Android/Sdk',LOCAL/'Android/Sdk'],'platform-tools/adb.exe')


def apk(flavor):
    return ANDROID/f'app/build/outputs/apk/{flavor}/debug/app-{flavor}-debug.apk'


def command(args, *, cwd=ROOT, env=None, data=None, timeout=120, private=False):
    result=subprocess.run(list(map(str,args)),cwd=cwd,env=env,input=data,timeout=timeout,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=NO_WINDOW)
    out=result.stdout.decode('utf-8','replace').strip()
    err=result.stderr.decode('utf-8','replace').strip()
    if result.returncode:
        raise RuntimeError('기기 연결 설정을 쓸 수 없습니다.' if private else (err or out or f'종료 코드 {result.returncode}')[-3500:])
    return out if private else '\n'.join(filter(None,[out,err]))


def adb(*args,**kwargs):
    return command([sdk()/'platform-tools/adb.exe',*args],**kwargs)


def devices():
    records={}
    for line in adb('devices','-l').splitlines():
        parts=line.split()
        if len(parts)<2 or parts[1] not in ('device','offline','unauthorized','recovery','sideload'):continue
        if parts[0].startswith('emulator-'):continue
        model=next((p[6:] for p in parts[2:] if p.startswith('model:')),'Android')
        records[parts[0]]=(parts[1],model)
    return records


def build(flavors):
    java=first_path([LOCAL/'Programs/Android/android-studio/jbr',os.getenv('JAVA_HOME'),
                     Path(os.environ['ProgramFiles'])/'Android/Android Studio/jbr'],'bin/java.exe')
    home=sdk()
    env=dict(os.environ,JAVA_HOME=str(java),ANDROID_HOME=str(home),ANDROID_SDK_ROOT=str(home))
    tasks=[':app:assemble'+f.title()+'Debug' for f in flavors]
    output=command(['cmd.exe','/d','/c','gradlew.bat',*tasks,'--offline','--console=plain',
                    '--max-workers=2'],cwd=ANDROID,env=env,timeout=600)
    if any(not apk(f).is_file() for f in flavors):raise RuntimeError('생성된 APK가 없습니다.')
    return '\n'.join(line for line in output.splitlines() if 'BUILD SUCCESSFUL' in line)


def connect_phone(serial):
    if devices().get(serial, ('',))[0] != 'device':
        raise RuntimeError('휴대폰 USB 디버깅을 허용하고 기기를 새로 고치세요.')
    existing={p[-2]:p[-1] for line in adb('-s',serial,'reverse','--list').splitlines()
              if len(p:=line.split())>=2}
    for number in (8183,3479):
        port=f'tcp:{number}'
        if existing.get(port)==port:continue
        if port in existing:raise RuntimeError(f'{port}가 다른 역방향 연결에 사용 중입니다.')
        adb('-s',serial,'reverse','--no-rebind',port,port)


def prepare_app(serial,flavor,install):
    package='com.haddol7.mission.'+flavor
    if install:
        result=adb('-s',serial,'install','-r',apk(flavor),timeout=180)
        if 'Success' not in result:raise RuntimeError(result)
    if not adb('-s',serial,'shell','pm','path',package).startswith('package:'):
        raise RuntimeError('해당 앱을 먼저 업데이트하세요.')
    key=command([*CONTROL,'profile'],private=True)
    if not re.fullmatch('[A-Za-z0-9_-]{40,64}',key):raise RuntimeError('USB 영상 설정을 확인하세요.')
    adb('-s',serial,'shell','run-as',package,'mkdir','-p','no_backup')
    adb('-s',serial,'shell','-T','run-as',package,'tee','no_backup/usb-relay',
        data=(key+'\n').encode(),private=True)
    output=adb('-s',serial,'shell','am','start','-W','-n',package+'/com.haddol7.mission.MainActivity')
    if 'Error' in output or 'Status: ok' not in output:raise RuntimeError(output)


def network_check():
    with urlopen(API_URL+'/accounts/login/',timeout=4) as res:
        if res.status!=200:raise RuntimeError(f'Django HTTP {res.status}')
    # Binding response verifies a TURN/STUN service, not merely a listening socket.
    cookie=b'\x21\x12\xa4\x42'; txn=secrets.token_bytes(12)
    with socket.create_connection(('127.0.0.1',3479),timeout=4) as sock:
        sock.sendall(struct.pack('!HH',1,0)+cookie+txn)
        header=sock.makefile('rb').read(20)
        if len(header)!=20 or header[:2]!=b'\x01\x01' or header[4:]!=cookie+txn:
            raise RuntimeError('영상 릴레이 응답을 확인할 수 없습니다.')
    return 'Windows에서 Django HTTP 200 및 영상 릴레이 응답 확인'


class Manager:
    def __init__(self,root):
        self.root=root; self.events=queue.Queue(); self.busy=False; self.pin=None
        self.buttons=[];self.serials=[]
        root.title('사진 미션 테스트 관리자');root.geometry('810x635');root.minsize(700,570)
        style=ttk.Style(root);style.theme_use('clam')
        style.configure('.',font=('맑은 고딕',10),background='#f4f6f7',foreground='#213141')
        style.configure('TButton',padding=(12,7))
        style.configure('Accent.TButton',background='#176355',foreground='white')
        style.map('Accent.TButton',background=[('active','#124f45'),('disabled','#849e98')])
        style.configure('TNotebook.Tab',padding=(20,9))
        outer=ttk.Frame(root,padding=16);outer.pack(fill='both',expand=True)
        ttk.Label(outer,text='사진 미션 테스트 관리자',font=('맑은 고딕',18,'bold')).pack(anchor='w',pady=(0,9))
        self.tabs=ttk.Notebook(outer);self.tabs.pack(fill='x')
        pc=ttk.Frame(self.tabs,padding=14);mobile=ttk.Frame(self.tabs,padding=14)
        self.tabs.add(pc,text='PC 서버와 엣지');self.tabs.add(mobile,text='Android 앱')
        self.status=tk.StringVar(value='서비스 상태 확인 중')
        ttk.Label(pc,textvariable=self.status,font=('맑은 고딕',11,'bold')).pack(anchor='w',pady=(0,10))
        self.role=self.choice(pc,'관리 대상',list(SCOPES))
        row=self.row(pc)
        for caption,action in [('시작','start'),('업데이트 후 재시작','restart'),('중지','stop'),('상태 확인','status')]:
            self.button(row,caption,lambda a=action:self.pc(a),accent=action=='start')
        row=self.row(pc)
        self.button(row,'연결 검사',self.check)
        self.button(row,'실행 로그',lambda:self.pc('logs'))
        self.button(row,'웹 열기',lambda:webbrowser.open(API_URL))
        self.button(row,'아이폰 Wi-Fi',lambda:os.startfile(ROOT/'tools'/'아이폰 Wi-Fi 테스트.cmd'))
        self.hint(pc,'Django와 엣지 코드를 바꾼 뒤 해당 항목을 선택해 재시작하세요.')
        device_row=self.row(mobile)
        ttk.Label(device_row,text='연결 기기').pack(side='left',padx=(0,10))
        self.device=ttk.Combobox(device_row,state='readonly',width=35);self.device.pack(side='left')
        self.button(device_row,'기기 새로 고침',self.refresh_devices)
        self.flavor=self.choice(mobile,'앱 선택',list(FLAVORS))
        row=self.row(mobile)
        self.button(row,'빌드만',lambda:self.mobile('build'))
        self.button(row,'빌드 · 업데이트 · 실행',lambda:self.mobile('update'),accent=True)
        self.button(row,'설치된 앱 실행',lambda:self.mobile('launch'))
        self.hint(mobile,'USB 디버깅을 허용한 폰을 선택하세요. 업데이트 시 각 앱의 계정과 데이터를 유지합니다.')
        self.hint(mobile,'USB 서버 주소  '+API_URL+'   |   처음 실행할 때 방장과 팀원은 각각 다른 계정으로 가입하세요.')
        self.message=tk.StringVar(value='')
        ttk.Label(outer,textvariable=self.message).pack(anchor='w',pady=(14,6))
        logbox=ttk.Frame(outer);logbox.pack(fill='both',expand=True)
        self.output=tk.Text(logbox,background='#17242d',foreground='#e5f3ef',font=('맑은 고딕',10),
                            wrap='word',padx=10,pady=7,state='disabled',height=7)
        scrollbar=ttk.Scrollbar(logbox,command=self.output.yview);self.output.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right',fill='y');self.output.pack(fill='both',expand=True)
        root.protocol('WM_DELETE_WINDOW',self.close);root.after(100,self.pump)
        root.after(150,lambda:self.pc('start' if '--start' in sys.argv else 'status'))

    def row(self,parent):
        r=ttk.Frame(parent);r.pack(fill='x',pady=4);return r

    def hint(self,parent,text):
        ttk.Label(parent,text=text,wraplength=680,foreground='#465d68').pack(anchor='w',pady=(5,0))

    def button(self,row,text,fn,accent=False):
        b=ttk.Button(row,text=text,command=fn,style='Accent.TButton' if accent else 'TButton')
        b.pack(side='left',padx=(0,6));self.buttons.append(b)

    def choice(self,parent,title,values):
        r=self.row(parent);ttk.Label(r,text=title).pack(side='left',padx=(0,10))
        var=tk.StringVar(value=values[0]);ttk.Combobox(r,textvariable=var,values=values,state='readonly',width=16).pack(side='left')
        return var

    def log(self,message):
        self.output.configure(state='normal')
        self.output.insert('end',datetime.now().strftime('%H:%M:%S')+'  '+message+'\n')
        if int(self.output.index('end-1c').split('.')[0])>500:self.output.delete('1.0','100.0')
        self.output.see('end');self.output.configure(state='disabled')

    def task(self,label,fn):
        if self.busy:return
        self.busy=True;self.message.set(label+' 중…')
        for b in self.buttons:b.state(['disabled'])
        def work():
            try:fn(); self.events.put(('done',label+' 완료'))
            except Exception as exc:self.events.put(('done','실패  '+str(exc)))
        threading.Thread(target=work,daemon=True).start()

    def pump(self):
        while not self.events.empty():
            kind,value=self.events.get()
            if kind=='status':self.status.set(value)
            elif kind=='devices':
                self.serials=list(value)
                items=[f'{model}   {serial}   ({status})' for serial,(status,model) in value.items()]
                self.device.configure(values=items)
                if len(items)==1:self.device.current(0)
                else:self.device.set('')
                self.log('\n'.join(items) or '연결된 실기기가 없습니다. 폰에서 USB 디버깅을 허용한 뒤 다시 확인하세요.')
            elif kind=='done':
                self.busy=False;self.message.set(value.split('\n')[0][:100]);self.log(value)
                for b in self.buttons:b.state(['!disabled'])
            else:self.log(value)
        self.root.after(100,self.pump)

    def hold_wsl(self):
        if self.pin is None or self.pin.poll() is not None:
            self.pin=subprocess.Popen(WSL+['cat'],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL,creationflags=NO_WINDOW)

    def pc(self,action):
        role=SCOPES[self.role.get()]
        def work():
            self.hold_wsl()
            try:
                result=command(CONTROL+[action,role],timeout=150)
            finally:
                status=command(CONTROL+['status'])
                for a,b in [('service=','서버 '),('edge=','엣지 '),('relay=','릴레이 '),
                            ('inactive','중지'),('active','실행 중')]:status=status.replace(a,b)
                self.events.put(('status',status))
            if action!='status':self.events.put(('log',result))
        self.task({'status':'서비스 상태 확인','logs':'로그 조회','start':'시작','stop':'중지','restart':'재시작'}[action],work)

    def check(self):
        def work():
            self.events.put(('log',network_check()))
            self.events.put(('log',command(CONTROL+['probe'],timeout=25)))
        self.task('PC 연결 검사',work)

    def refresh_devices(self):
        self.task('USB 기기 확인',lambda:self.events.put(('devices',devices())))

    def mobile(self,action):
        flavor=FLAVORS[self.flavor.get()]
        index=self.device.current()
        if action!='build' and index<0:
            self.log('기기 새로 고침 후 테스트할 폰을 선택하세요.');return
        serial=self.serials[index] if index>=0 else None
        def work():
            if action!='build':
                network_check();connect_phone(serial)
            if action!='launch':
                self.events.put(('log',build([flavor])+'\n'+str(apk(flavor))))
            if action!='build':prepare_app(serial,flavor,action=='update')
        self.task(self.flavor.get()+' 앱 '+{'launch':'실행','build':'빌드','update':'업데이트'}[action],work)

    def close(self):
        if self.busy:self.message.set('진행 중인 작업이 끝나면 닫을 수 있습니다.');return
        if self.pin and self.pin.stdin:self.pin.stdin.close()
        self.root.destroy()


if __name__=='__main__':
    window=tk.Tk()
    Manager(window)
    window.mainloop()
