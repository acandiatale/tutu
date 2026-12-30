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

2번은 sbmig를 불러오므로 가상환경이 켜진 창에서 실행한다. VS Code 터미널처럼 프롬프트에 파이썬 버전이 보이는 창이다.
가상환경이 없는 창에서는 `No module named 'yaml'`이 나온다.

## 3. 원래 프로젝트를 빌드한 세 번의 순서

`<실행 폴더>`를 바꾼다. 빌드마다 어떤 플러그인이 돌았는지, 컴파일을 했는지, WAR와 jar를 어디에 만들었는지 나온다.

```powershell
Select-String -Path out\web\<실행 폴더>\logs\*asis-package* -Pattern " --- .+ @ |Compiling \d|Nothing to compile|COMPILATION|Building (war|jar|ear)|BUILD (SUCCESS|FAILURE)|Copying \d+ file" | ForEach-Object { $_.Filename.Substring(0,3) + ' ' + $_.LineNumber + ' ' + $_.Line.Substring(0,[Math]::Min(170,$_.Line.Length)) }
```

## 4. 빌드마다 컴파일 오류 수와 war 플러그인이 지운 파일 수

`<실행 폴더>`를 바꾼다. 로그 파일마다 한 줄과 그 아래 처음 네 줄이 나온다.

```powershell
Get-ChildItem out\web\<실행 폴더>\logs\*asis-package* | ForEach-Object { $n=$_.Name; $d=(Select-String -Path $_.FullName -Pattern "deleting outdated resource").Count; $e=(Select-String -Path $_.FullName -Pattern "\.java:\[").Count; "$n outdated=$d javaErrors=$e"; Select-String -Path $_.FullName -Pattern "deleting outdated resource|\.java:\[|Failed to execute" | Select-Object -First 4 | ForEach-Object { '   ' + $_.Line.Substring(0,[Math]::Min(200,$_.Line.Length)) } }
```

## 5. 08:57 실행이 어느 코드로 돌았는지

저장소 폴더에서 실행한다. `pull`로 코드가 바뀐 시각이 나온다.

```powershell
git reflog --date=iso -8
```

## 6. Java 21 빌드가 컴파일 뒤에 찍은 줄

`<실행 폴더>`를 바꾼다. 로그 두 개에서 `Compiling` 줄과 그 아래 네 줄이 나온다.

```powershell
Select-String -Path out\web\<실행 폴더>\logs\*asis-package.log -Pattern "Compiling \d" -Context 0,4 | ForEach-Object { $_.Filename.Substring(0,3) + ' ' + $_.Line.Substring(0,[Math]::Min(60,$_.Line.Length)); $_.Context.PostContext | ForEach-Object { '   ' + $_.Substring(0,[Math]::Min(200,$_.Length)) } }
```

## 7. sbmig가 `APP/WEB`의 소스 폴더와 class 폴더를 어디로 읽는지

가상환경이 켜진 창에서 실행한다. `<올린 프로젝트 원본 폴더>`를 바꾼다.

```powershell
python -c "from pathlib import Path; from sbmig.restructure import normalize as nz; r=Path(r'<올린 프로젝트 원본 폴더>'); m='APP/WEB'; s=nz.compiled_source_roots(r,m); print('roots',s); print('outs',nz.output_folders(r,m)); print('filters',nz.compile_filters(r,m)); [print(x,(r/x).is_dir(),sum(1 for _ in (r/x).rglob('*.java')) if (r/x).is_dir() else 0) for x in (s or [])]"
```

## 8. sbmig가 빌드 로그 세 개에서 컴파일 오류를 찾는지

가상환경이 켜진 창에서 실행한다. `<실행 폴더>`를 바꾼다.

```powershell
python -c "import glob; from sbmig.loop.normalize_step import compile_error_in_file as f; [print(p[-34:],f(p,'')) for p in sorted(glob.glob(r'out\web\<실행 폴더>\logs\*asis-package*'))]"
```

## 9. 다시 돌린 실행이 원래 빌드를 어떻게 읽고 파일을 옮겼는지

새로 받은 코드로 같은 프로젝트를 다시 돌린 뒤에 실행한다. `<실행 폴더>`를 새 실행의 폴더로 바꾼다.

```powershell
Select-String -Path out\web\<실행 폴더>\sbmig.log -Pattern "packaging check:|normalize:|SBMIG-RESULT" | ForEach-Object { $_.Line.Substring(0,[Math]::Min(260,$_.Line.Length)) }
```

## 10. jar 파일 정리가 무엇을 지우고 무엇을 남겼는지

지워질 줄 알았던 jar 파일이 결과에 남아 있을 때만 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. 첫 줄은 상태와 이유, 다음은 지운 파일과 버전, 마지막은 남긴 파일 수를 이유 코드별로 보여 준다.

```powershell
python -c "import json,collections as c; d=json.load(open(r'out\web\<실행 폴더>\logs\removed-jars.json',encoding='utf-8')); print(d['state'],'|',d.get('why','')); [print('removed',x['path'][-60:],x.get('file_version'),'->',x.get('version')) for x in d.get('removed',[])]; [print(n,k) for k,n in c.Counter(x['why'] for x in d.get('kept',[])).most_common()]"
```

## 11. 수정 루프가 왜 일찍 끝났는지, 파일을 왜 못 옮겼는지

빌드 오류가 남았는데 수정이 몇 번 만에 끝났을 때만 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. 한 줄에 하나씩, 파일 옮기기의 결과와 이유, 차단한 오류의 이유와 그 라이브러리, 요구한 타입, 시도 횟수를 보여 준다. `layout_normalize_none` 줄은 옮길 파일이 없어 옮기기를 시작하지 않았다는 뜻이다.

```powershell
python -c "import json; [print(e.get('event'),'|',e.get('reason'),'|',e.get('artifact'),'|',e.get('owner_class'),'|',e.get('required_type'),'|',e.get('attempts'),'|',str(e.get('why') or e.get('suggestion') or '')[:200]) for e in (json.loads(l) for l in open(r'out\web\<실행 폴더>\journal.jsonl',encoding='utf-8') if l.strip()) if e.get('event') in ('blocked','only_blocked','layout_normalized','layout_normalize_undone','layout_normalize_refused','layout_normalize_none')]"
```

## 12. javax용 라이브러리의 Jakarta 빌드를 저장소에서 찾았는지, 원래 산출물 목록을 만들었는지

11번에서 `blocked | external_javax_api` 줄이 나왔을 때 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. `library_lookup` 줄은 라이브러리마다 저장소에서 찾은 버전 수, 확인된 Jakarta 빌드, 확인하지 못한 후보, 찾아본 방법을 보여 준다. `packaging_check` 줄은 원래 산출물 목록을 만들었는지와 못 만든 이유를 보여 준다. 이 목록이 없으면 파일 옮기기는 시작하지 않는다.

```powershell
python -c "import json; [print(e.get('event'),'|',e.get('side') or e.get('key'),'|',e.get('state') or e.get('current'),'|',e.get('versions_found'),'|',e.get('jakarta_builds'),'|',e.get('unverified'),'|',str(e.get('why') or e.get('searched') or e.get('error') or '')[:300]) for e in (json.loads(l) for l in open(r'out\web\<실행 폴더>\journal.jsonl',encoding='utf-8') if l.strip()) if e.get('event') in ('library_lookup','packaging_check')]"
```

## 13. javax용 라이브러리의 Jakarta 빌드를 왜 적용하지 못했는지

결과의 `WebXmlRegistrations.java`에 `// MIGRATION-TODO web.xml … no jakarta build … found` 줄이 있거나, 11번에서 `blocked | external_javax_api` 줄이 나왔을 때 실행한다. 명령은 둘이다.

첫 명령은 그 실행이 본 것을 보여 준다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. `library_lookup` 줄은 라이브러리의 좌표, 지금 버전, 저장소에서 찾은 버전 수, Jakarta로 확인된 빌드, 확인하지 못한 후보, 찾아본 방법이다. `library_hints` 줄은 LLM에 알려 준 문장이고 후보마다 확인하지 못한 이유가 괄호 안에 있다. `jakarta_try` 줄은 LLM 없이 버전을 바꿔 보려 한 기록이다.

```powershell
python -c "import json; [print(e.get('event'),'|',e.get('key') or e.get('case'),'|',e.get('current'),'|',e.get('versions_found'),'|',e.get('jakarta_builds'),'|',e.get('unverified'),'|',str(e.get('searched') or e.get('lines') or e.get('notes') or e.get('error') or '')[:1500]) for e in (json.loads(l) for l in open(r'out\web\<실행 폴더>\journal.jsonl',encoding='utf-8') if l.strip()) if e.get('event') in ('library_lookup','library_hints','jakarta_try')]"
```

둘째 명령은 저장소가 지금 무엇을 답하는지 보여 준다. `<groupId>:<artifactId>:<지금 버전>`을 첫 명령의 `library_lookup` 줄에 나온 좌표와 지금 버전으로 바꾼다. 물어본 저장소 주소와 순서, 주소마다 받은 답, 찾은 버전, 후보마다 Jakarta 빌드인지 판정한 근거(버전 표시, pom, jar 검사)를 출력한다. 마지막 줄은 `REPO-PROBE ok`나 `REPO-PROBE none`이다. 가상 환경을 켠 터미널에서 저장소 폴더에 서서 실행한다.

```powershell
python -m sbmig.cli repo-probe <groupId>:<artifactId>:<지금 버전>
```

## 14. web.xml이 등록한 라이브러리 필터, 리스너를 Jakarta 빌드로 바꿨는지, 왜 못 바꿨는지

결과의 `WebXmlRegistrations.java`에서 필터나 리스너가 여전히 주석 처리되어 있거나, 빌드는 통과했는데 결과 애플리케이션이 뜨지 않을 때 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. 아무 줄도 나오지 않으면 그 실행이 이 처리를 시작하지 않은 것이다.

줄마다 이벤트 이름, 라이브러리나 케이스, 내용, 건너뛴 것, 이유 순서로 나온다. `library_mapped`는 등록한 클래스가 어느 라이브러리 것인지 찾은 기록이다. `library_lookup`은 저장소에서 확인한 Jakarta 빌드와 찾아본 검색어다(`search pattern refused with HTTP 400`은 저장소가 그 검색어를 거절했다는 뜻이다). `jakarta_try`는 LLM 없이 바꾼 내용(어느 pom, 어떤 좌표에서 어떤 좌표로)이고, 넷째 칸은 고르지 않은 빌드와 그 이유다. `script_reuse_skipped`는 KB에 저장된 예전 스크립트를 쓰지 않았다는 기록이다. `webxml_javax`는 빌드가 통과한 뒤 등록 클래스를 점검한 결과(셋째 칸이 javax로 판정한 등록)이고, `webxml_javax_build`는 그 뒤에 다시 돌린 빌드의 성공 여부, `webxml_javax_out`은 결과에서 뺀 등록(셋째 칸)과 빼지 못하고 남긴 등록(넷째 칸)이다.

```powershell
python -c "import json; [print(e.get('event'),'|',e.get('key') or e.get('case') or '','|',str(e.get('javax') if e.get('event')=='webxml_javax' else e.get('plan') if e.get('event')=='jakarta_try' else e.get('jakarta_builds') if e.get('event')=='library_lookup' else e.get('out') if e.get('event')=='webxml_javax_out' else e.get('ok') if e.get('event')=='webxml_javax_build' else e.get('owner_class') or e.get('version') or '')[:600],'|',str(e.get('skipped') or e.get('stay') or e.get('stop') or e.get('errors') or e.get('how') or '')[:600],'|',str(e.get('searched') or e.get('notes') or e.get('why') or e.get('log') or '')[:900]) for e in (json.loads(l) for l in open(r'out\web\<실행 폴더>\journal.jsonl',encoding='utf-8') if l.strip()) if e.get('event') in ('webxml_javax','webxml_javax_build','webxml_javax_out','library_mapped','library_lookup','jakarta_try','script_reuse_skipped')]"
```

## 15. XML 빈 설정이 Java로 얼마나 옮겨졌는지, XML에 무엇이 왜 남았는지

결과의 애플리케이션 클래스에 `@ImportResource`가 남아 있을 때 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다. 파일이 없다는 오류가 나오면 그 실행이 이 단계를 하지 않은 것이다.

첫 줄은 단계의 결과, 이유, 개수다. 그다음은 XML 파일마다 한 줄이고 옮겼는지, 파일 전체가 남은 이유, XML의 상태, 파일 이름, 남은 요소를 이유별로 센 값 순서로 나온다. 빈 이름은 나오지 않는다. 이름 없는 요소만 태그가 같이 나온다. `namespace-element`는 `context:`, `tx:`, `aop:` 같은 요소라서 규칙상 남긴 것, `kept-by-run`은 앞 단계가 XML에 두겠다고 안내한 빈, `model-kept`는 모델이 옮기지 않기로 한 빈이다. 파일 이유 `nothing-offered`는 옮길 수 있는 빈이 하나도 없는 파일이다.

```powershell
python -c "import json,collections as c; d=json.load(open(r'out\web\<실행 폴더>\beanjava\record.json',encoding='utf-8')); print(d.get('status'),'|',d.get('reason') or '-','|',d.get('counts')); [print(f.get('state'),'|',f.get('why') or '-','|',f.get('xml_state'),'|',str(f.get('xml')).rsplit('/',1)[-1],'|',dict(c.Counter((b.get('why'),b.get('name') if ':' in str(b.get('name')) else '') for b in f.get('beans_xml') or []))) for f in d.get('files') or []]"
```

## 16. 실행이 「내부 오류로 멈췄습니다」로 끝났을 때 어느 코드에서 멈췄는지

보고서의 「확인해 주세요」에 「내부 오류로 멈췄습니다」가 나올 때 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다.

실행 로그에 남은 마지막 오류 추적에서 끝부분만 나온다. 줄마다 뒤쪽 150자만 보이므로 파일 이름, 줄 번호, 함수 이름이 나온다. 마지막 줄이 오류 문구다. 추적이 없으면 `no traceback`이 나온다.

```powershell
python -c "import pathlib; t=pathlib.Path(r'out\web\<실행 폴더>\sbmig.log').read_text(encoding='utf-8',errors='replace'); i=t.rfind('Traceback (most recent call last)'); L=t[i:].splitlines() if i>=0 else []; k=next((n for n,x in enumerate(L) if n and x[:1] not in (' ','')),len(L)-1); print('\n'.join(x[-150:] for x in L[max(1,k-10):k+1]) or 'no traceback')"
```

## 17. 리라이트(OpenRewrite) 단계가 오래 걸렸을 때 몇 번 돌았고 한 번에 얼마나 걸렸는지

리라이트 단계가 평소보다 오래 걸렸을 때 실행한다. `<실행 폴더>`를 그 실행의 폴더로 바꾼다.

첫 줄은 「still running」 줄의 수다. 실행 중에는 60초마다 한 줄씩 남는다. 그다음은 리라이트 관련 줄이다. `(run)`으로 끝나는 줄이 실행 한 번의 시작이고, `rewrite OK: … (…s)`나 `rewrite FAILED: …` 줄이 그 실행의 결과와 걸린 시간이다. `retrying with`가 있는 줄은 실패해서 다른 방식으로 다시 돌렸다는 뜻이다. 긴 줄은 앞 70자와 뒤 120자만 나온다.

```powershell
python -c "import pathlib; L=[x for x in pathlib.Path(r'out\web\<실행 폴더>\sbmig.log').read_text(encoding='utf-8',errors='replace').splitlines() if 'rewrite' in x]; H=[x for x in L if 'still running' in x]; print(len(H),'still running'); [print(x[11:19], (lambda m: m if len(m)<200 else m[:70]+' ... '+m[-120:])(x.split('] ',1)[-1])) for x in L if x not in H]"
```

## 18. 빌드 파드가 「파드를 띄울 노드가 없습니다 … Insufficient cpu」로 기다릴 때 누가 CPU를 잡고 있는지

화면에 「빌드 파드가 아직 시작되지 못했습니다」와 `Insufficient cpu`가 보일 때 실행한다. 빌드 파드 하나는 CPU 2와 메모리 8Gi를 요청한다. 워커 노드 가운데 하나에, 다른 파드들이 이미 요청한 양을 빼고 CPU 2가 남아 있어야 뜬다. 실제로 쓰는 양이 아니라 요청한 양으로 계산한다. 자리가 나면 파드는 저절로 뜬다.

첫 명령은 `agent` 네임스페이스의 파드와 그 파드가 있는 노드다. `Running`인 빌드 파드 하나가 CPU 2씩 잡고 있다. `Completed`는 잡지 않는다. 둘째 명령은 노드마다 파드에 내줄 수 있는 CPU와 메모리다. 셋째 명령은 지금 돌고 있는 모든 파드와 그 노드, 요청한 CPU다. 다른 네임스페이스를 볼 권한이 없으면 `-A`를 `-n agent`로 바꾼다. 넷째 명령은 노드 하나를 자세히 본다. 출력 끝의 `Allocated resources`에 그 노드에서 이미 요청된 CPU의 합과 비율이 나온다. `<워커 노드 이름>`을 둘째 명령에 나온 워커 노드 이름으로 바꾼다.

```powershell
kubectl -n agent get pods -o wide
kubectl get nodes -o custom-columns="NODE:.metadata.name,CPU:.status.allocatable.cpu,MEM:.status.allocatable.memory"
kubectl get pods -A --field-selector=status.phase=Running -o custom-columns="NS:.metadata.namespace,POD:.metadata.name,NODE:.spec.nodeName,CPU:.spec.containers[*].resources.requests.cpu"
kubectl describe node <워커 노드 이름>
```

## 19. 수정 루프가 넣은 의존성을 저장소가 「없다」고 할 때 그 좌표가 어느 pom에 적혀 있는지

수정 루프의 LLM이 넣은 의존성 때문에 빌드가 `artifact not found`로 실패할 때 실행한다. 「package … does not exist」 오류가 나면 sbmig는 프로젝트의 부모 체인이 버전을 관리하는 아티팩트 가운데, groupId가 그 패키지 이름의 앞부분과 같은 것들의 이름을 LLM에게 알려 준다. LLM은 그 가운데 하나를 버전 없이 넣고, 버전은 그 관리 항목의 값이 된다. 그래서 그 좌표는 어느 pom의 `<dependencyManagement>`에 적혀 있다. 그 pom을 찾는다.

`<아티팩트 이름>`을 찾을 artifactId로 바꾼다. 첫 명령은 Maven 로컬 저장소의 pom 가운데 그 이름이 든 파일의 경로다. 여기 나온 pom이 부모나 BOM으로 물려 들어온 것이다. `sbmig.log`의 mvn 줄에 `-Dmaven.repo.local=`이 있으면 저장소 폴더를 그 값으로 바꾼다. 둘째 명령은 올린 프로젝트의 pom 가운데 그 이름이 든 파일이다. `<프로젝트 폴더>`를 압축을 푼 프로젝트 폴더로 바꾼다. 둘 다 아무것도 나오지 않으면 그 이름은 LLM이 패키지 이름에서 지어낸 것이다.

```powershell
Get-ChildItem -Path "$env:USERPROFILE\.m2\repository" -Recurse -Filter *.pom | Select-String -Pattern "<아티팩트 이름>" -List | ForEach-Object { $_.Path }
Get-ChildItem -Path "<프로젝트 폴더>" -Recurse -Filter pom.xml | Select-String -Pattern "<아티팩트 이름>" -List | ForEach-Object { $_.Path }
```

## 20. 수정 루프가 프레임워크 아티팩트를 어느 groupId로 잡았는지

수정 루프의 LLM 답변에 프레임워크 아티팩트가 공식 groupId가 아닌 groupId로 나올 때 실행한다. `<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다.

첫 명령은 `sbmig.log`에서 세 가지를 보여 준다. sbmig가 읽은 프레임워크 jar(`framework classes:`), LLM이 다른 groupId로 넣은 것을 공식 groupId로 바꾼 기록(`framework artifact … is declared as …`), LLM 없이 pom의 선언을 바꾼 기록(`groupId 바꿈`)이다. 둘째 명령은 LLM에게 보낸 요청에서 sbmig가 알려 준 사실 줄을 앞뒤로 잘라 보여 준다. `holds package` 줄이 하나인지, groupId만 다른 줄이 둘인지 본다. 셋째 명령은 실행 폴더 안의 pom 가운데 그 아티팩트를 적은 곳과 바로 위 두 줄(groupId)을 보여 준다. `<아티팩트 이름>`을 찾을 artifactId로 바꾼다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -Pattern "framework classes:", "framework artifact", "groupId 바꿈" | Select-Object -Last 40 | ForEach-Object { $_.Line }
Get-ChildItem -Path "<실행 폴더>" -Recurse -File | Select-String -Pattern ".{0,90}(holds package|is not published|managed artifacts under).{0,200}" -AllMatches | Select-Object -First 5 | ForEach-Object { $_.Matches | ForEach-Object { $_.Value } }
Get-ChildItem -Path "<실행 폴더>" -Recurse -Filter pom.xml | Select-String -Pattern "<아티팩트 이름>" -Context 2,0 | ForEach-Object { $_.Path; $_.Context.PreContext; $_.Line }
```

## 21. 20번의 둘째 명령은 쓰지 않는다

20번의 둘째 명령은 실행 폴더의 모든 파일(jar, zip, class 파일 포함)을 정규식으로 훑어서 아주 오래 걸린다. 돌리고 있으면 Ctrl+C로 멈춘다. 웹으로 돌린 실행은 LLM에게 보낸 요청 원문을 남기지 않아서(`SBMIG_WORKER_LLM_RECORDS=1`일 때만 남긴다) 찾을 것도 없다. 20번은 첫 명령과 셋째 명령만 쓴다.

## 22. LLM이 프레임워크 아티팩트의 「소유 팀」을 말하며 막힐 때 그 좌표가 어디서 왔는지

LLM 답변이 프레임워크 아티팩트를 공식 groupId가 아닌 groupId로 부르면서 「소유 팀이 jakarta 빌드를 내야 한다」는 식으로 끝날 때 실행한다. sbmig는 오류가 난 줄의 클래스가 어느 jar에 있는지 찾아서 그 좌표를 LLM에게 알려 준다. 그러니 그 좌표의 jar가 빌드의 클래스 경로에 실제로 있다는 뜻이다. 그 jar와 그것을 선언한 pom을 찾는다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로, `<아티팩트 이름>`을 찾을 artifactId로 바꾼다(꺾쇠까지 지운다). 첫 명령은 sbmig가 LLM에게 보낸 사실 줄의 마지막 두 묶음이다. 둘째 명령은 실행 폴더 안의 pom 가운데 그 아티팩트를 적은 곳과 앞뒤 두 줄(groupId, version)이다. 셋째 명령은 Maven 로컬 저장소에 있는 그 아티팩트의 jar 경로 전부다. 공식 groupId가 아닌 폴더에 올린 버전의 jar가 있는지 본다.

```powershell
Select-String -Path "<실행 폴더>\journal.jsonl" -Pattern "library_hints" | Select-Object -Last 2 | ForEach-Object { $_.Line }
Get-ChildItem -Path "<실행 폴더>" -Recurse -Filter pom.xml | Select-String -Pattern "<아티팩트 이름>" -Context 2,2 | ForEach-Object { $_.Path; $_.Context.PreContext; $_.Line; $_.Context.PostContext }
Get-ChildItem -Path "$env:USERPROFILE\.m2\repository" -Recurse -Filter "<아티팩트 이름>-*.jar" | ForEach-Object { $_.FullName }
```

## 23. LLM이 저장소에 없는 프레임워크 아티팩트를 계속 넣을 때 sbmig가 무엇을 알려 줬는지

수정 루프의 LLM이 없는 아티팩트(프레임워크 패키지 이름에서 짐작한 groupId와 artifactId)를 pom에 넣고, 저장소가 없다고 해서 되돌리는 일이 되풀이될 때 실행한다. 그 실행이 어느 방식으로 돌았는지, sbmig가 프레임워크 jar를 읽었는지, LLM에게 어떤 사실을 보냈는지를 본다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 첫 명령은 실행 결과 한 줄이다. 둘째 명령은 프레임워크 프로젝트로 판정했는지와 방식을 적은 기록의 마지막 두 줄이다. 셋째 명령은 프레임워크 jar의 클래스 이름을 읽은 결과다. 한 줄도 나오지 않으면 읽지 않은 것이다. 넷째 명령은 sbmig가 LLM에게 보낸 사실 줄의 마지막 두 묶음이다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "SBMIG-RESULT" | Select-Object -Last 1 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\journal.jsonl" -Pattern "framework_project|framework_check" | Select-Object -Last 2 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "framework classes:" | Select-Object -First 12 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\journal.jsonl" -SimpleMatch -Pattern "library_hints" | Select-Object -Last 2 | ForEach-Object { $_.Line }
```

## 24. Struts 1 흔적만 있다고 하고 실행이 계속됐을 때 어떤 근거를 찾았는지

Struts 1 프로젝트인데 거절하지 않고 「흔적」이라고만 남긴 뒤 빌드 실패로 끝났을 때 실행한다. sbmig가 Struts 1 근거를 어느 계열(코드, 설정 연결, 빌드)에서 몇 개 찾았고 왜 프로젝트가 아니라고 봤는지, 그리고 수정 루프가 무엇을 이유로 막혔는지를 본다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 첫 명령은 Struts 1 판정 줄이다. `Struts 1 traces (` 뒤의 이유 문장과 `evidence:` 뒤의 계열 이름, 맨 끝 괄호의 개수를 본다. 둘째 명령은 수정 루프가 막힌 항목의 사유 줄이다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "Struts 1" | Select-Object -First 3 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "blocked (" | Select-Object -First 6 | ForEach-Object { $_.Line }
```

## 25. 저장소에서 jakarta 빌드를 찾았다고 하고 의존성을 바꾸지 않았을 때 그 이유

보고서의 막힌 항목에 「저장소에서 … 라이브러리의 jakarta 빌드를 찾았습니다」가 있는데 pom의 의존성은 그대로이고 빌드 실패로 끝났을 때 실행한다. sbmig가 그 빌드로 바꾸는 시도를 했는지, 하지 않았다면 어떤 이유를 남겼는지를 본다. 24번은 실행하지 않아도 된다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 첫 명령은 수정 루프가 막힌 항목의 사유 줄이다. 둘째 명령은 sbmig가 LLM 없이 jakarta 빌드로 바꾼 시도다. 한 줄도 나오지 않으면 시도하지 않은 것이다. 셋째 명령은 그 시도의 계획 기록에서 대상 라이브러리, 바꾸려던 내용, 남긴 메모, 고르지 않은 빌드와 이유만 뽑는다. 한 줄도 나오지 않으면 sbmig가 그 오류를 jakarta 빌드로 바꿀 대상으로 보지 않은 것이다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "blocked (" | Select-Object -First 6 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "sbmig jakarta" | Select-Object -First 4 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\journal.jsonl" -SimpleMatch -Pattern "jakarta_try" | Select-Object -First 3 | ForEach-Object { $j = $_.Line | ConvertFrom-Json; "libraries: " + ($j.libraries -join ", "); $j.plan | ForEach-Object { "plan: " + $_.pom + " : " + $_.from + " -> " + $_.to }; $j.notes | ForEach-Object { "note: " + $_ }; $j.skipped | ForEach-Object { "skipped: " + $_.build + " : " + $_.why } }
```

## 26. 지원 버전보다 낮은 프레임워크 프로젝트가 거절되지 않고 진행됐을 때

로그에 프레임워크를 낮은 버전에서 새 버전으로 올린다는 줄이 있는데(예: `1.0 -> 6.0.0`) 실행이 거절되지 않고 진행됐을 때 실행한다. 버전 하한 검사가 돌았는지, 돌았다면 어떤 선언을 보고 무엇이라고 판단했는지를 본다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 첫 명령은 하한 검사의 로그 줄이다. 한 줄도 나오지 않으면 이 실행이 읽은 설정에 `framework.min_supported_version` 값이 없는 것이다(값이 비어 있으면 검사하지 않는다). 그때는 `config\artifacts.yml`의 `framework:` 아래에 `min_supported_version: "4"`처럼 따옴표로 감싸 적는다. `upgrade.min_version`은 올릴 목표 버전의 하한이라 이 검사와 다른 값이다. 둘째 명령은 검사 기록에서 결과(`below` 거절, `ok` 통과, `unknown` 버전을 읽지 못함, `not-found` 볼 선언이 없음)와 판단에 쓴 항목을 보여 준다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "framework floor" | Select-Object -First 4 | ForEach-Object { $_.Line }
Select-String -Path "<실행 폴더>\journal.jsonl" -SimpleMatch -Pattern "framework_floor" | Select-Object -First 2 | ForEach-Object { $j = $_.Line | ConvertFrom-Json; "result: " + $j.result + " | floor: " + $j.floor + " | lowest: " + $j.lowest + " | checked: " + $j.checked; $j.items | ForEach-Object { "item: " + $_.source + " | " + $_.artifact + " | " + $_.version + " | " + $_.where + " | " + $_.why } }
```

## 27. 모듈 밖 폴더를 옮긴 뒤 「옮긴 구조로 원래 산출물을 다시 만들지 못했습니다(빌드가 실패했습니다)」로 멈췄을 때

사유에 「모듈 밖 폴더의 파일로 산출물을 만드는데, 그 파일을 모듈 안으로 옮기지 못해 이관을 진행하지 않았습니다」와 「빌드가 실패했습니다」가 함께 나왔을 때 실행한다. 파일을 옮긴 뒤의 빌드가 어떤 의존성을 찾지 못했는지를 본다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 첫 명령은 옮긴 파일 수와 되돌린 이유다. 둘째 명령은 옮긴 뒤의 빌드가 찾지 못한 jar 줄(앞의 3개)이고, 셋째 명령은 그 줄의 수다. 둘째 명령의 경로가 `DEV\lib` 아래를 가리키면 pom이 `systemPath`로 가리키는 jar를 정규화가 모듈 안으로 옮긴 것이다. 한 줄도 나오지 않으면 다른 원인이다.

```powershell
Select-String -Path "<실행 폴더>\journal.jsonl" -SimpleMatch -Pattern "layout_normalize_" | Select-Object -First 4 | ForEach-Object { $j = $_.Line | ConvertFrom-Json; $j.event + " | module: " + $j.module + " | moved: " + $j.moved + " | copied: " + $j.copied + " | why: " + $j.why }
Select-String -Path "<실행 폴더>\logs\*.log" -SimpleMatch -Pattern "at specified path" | Select-Object -First 3 | ForEach-Object { $_.Filename + " | " + $_.Line }
(Select-String -Path "<실행 폴더>\logs\*.log" -SimpleMatch -Pattern "at specified path").Count
```

## 28. 모듈 밖 폴더를 옮긴 뒤의 빌드가 어느 플러그인에서 왜 멈췄는지

사유에 「옮긴 구조로 원래 산출물을 다시 만들지 못했습니다(빌드가 `…`에서 멈췄습니다)」가 나왔을 때 실행한다. 27번은 실행하지 않아도 된다.

`<실행 폴더>`를 그 실행의 폴더(`out\web\<run id>`)로 바꾼다(꺾쇠까지 지운다). 폴더 정리 단계가 남긴 로그 줄이 순서대로 나온다. `the proof build failed:` 뒤가 Maven이 멈춘 플러그인과 이유다. `<systemPath>` 줄이 있으면 jar 경로는 새 자리로 바뀐 것이다.

```powershell
Select-String -Path "<실행 폴더>\sbmig.log" -SimpleMatch -Pattern "normalize:" | Select-Object -First 12 | ForEach-Object { $_.Line }
```
