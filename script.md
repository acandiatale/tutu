# 회사 PC 확인용 명령

`git pull` 뒤, uvicorn을 실행하는 폴더에서 아래 명령을 순서대로 붙여 넣는다.
명령은 파일을 읽기만 하고 아무것도 바꾸지 않는다.
확인할 것이 생길 때마다 이 파일 아래에 번호를 이어서 추가한다.

## 1. 원래 산출물 목록이 파일을 어느 모듈로 잡았는지

`<실행 폴더>`를 `out\web` 아래의 실행 폴더 이름으로 바꾼다.

```powershell
python -c "import json,collections as c; d=json.load(open(r'out\web\<실행 폴더>\logs\asis-artifacts.json',encoding='utf-8')); e=d.pop('entries'); [d.pop(k,None) for k in ('third_party','java_sources')]; print(json.dumps(d,ensure_ascii=False,indent=1)); [print(n,k) for k,n in c.Counter((x.get('module'),x.get('artifact'),x.get('kind')) for x in e).most_common()]"
```

## 2. pom이 WAR를 어디에 쓴다고 읽히는지

`<올린 프로젝트 원본 폴더>`를 `APP`, `DEV`가 바로 아래에 있는 폴더 경로로 바꾼다.

```powershell
python -c "from sbmig.analyze.packaged import module_infos as f; [print(m.dir,'|',m.packaging,'|',m.final_name,'|',m.declared) for m in f(r'<올린 프로젝트 원본 폴더>',['APP/pom.xml','APP/WEB/pom.xml','APP/EAR/pom.xml'])]"
```
