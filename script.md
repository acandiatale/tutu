# 회사 PC 확인용 명령

`git pull` 뒤, uvicorn을 실행하는 폴더에서 아래 명령을 붙여 넣는다.
명령은 실행 폴더를 읽기만 하고 아무것도 바꾸지 않는다. 가장 최근 실행을 스스로 찾는다.
확인할 것이 생길 때마다 이 파일 아래에 단계를 추가한다.

## 1. WAR를 어디에 쓰는지, 원래 산출물 목록이 어느 모듈로 잡았는지

```powershell
python scripts\diag.py 1
```

사진에 담을 곳:

- `[1.2]`의 `APP/WEB` 줄
- `[1.3]` 전체
- `[1.4]` 전체
- `[1.5]` 전체
- `[1.1]`의 `artifacts`, `notes`, `asis_jdk_failed` 줄과 `entries by module` 아래 줄

## 옵션

다른 실행을 볼 때는 실행 폴더 이름의 일부를 붙인다.

```powershell
python scripts\diag.py 1 -r <실행 폴더 이름의 일부>
```

줄이 잘려서 안 보이면 폭을 늘린다.

```powershell
python scripts\diag.py 1 -w 250
```
