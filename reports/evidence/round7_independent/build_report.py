import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SNAP = ROOT/'reports/round7_snapshot'
SHA = '29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492'

def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT)

final_head=git('rev-parse','HEAD').decode().strip()
implementation_paths=['app','tests','scripts','docs','.github','Dockerfile','docker-compose.yml','pyproject.toml','requirements.lock.txt']
assert not git('diff','--name-only','--',*implementation_paths)
assert not git('diff','--cached','--name-only','--',*implementation_paths)
manifest=[]
for name in git('ls-tree','-r','--name-only',SHA).decode().splitlines():
    target=SNAP/name
    if target.is_file():
        raw=target.read_bytes()
        assert raw.replace(b'\r\n',b'\n')==git('show',SHA+':'+name).replace(b'\r\n',b'\n'),name
        manifest.append({'path':name,'sha256':hashlib.sha256(raw).hexdigest(),'matches_git_normalized_line_endings':True})
(OUT/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
preserved=[]
for target in sorted(OUT.glob('test_*.py')):
    original=ROOT/'reports/evidence/round6'/target.name
    assert target.read_bytes()==original.read_bytes(),target.name
    preserved.append({'file':target.name,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'byte_identical':True})
(OUT/'preserved-tests.json').write_text(json.dumps(preserved,indent=2))
cases=[]
groups=[]
for name in ['project','independent','live-http','postgres-executed']:
    group=[]
    for case in ET.parse(OUT/(name+'.xml')).getroot().iter('testcase'):
        state='FAIL' if case.find('failure') is not None or case.find('error') is not None else 'BLOCKED' if case.find('skipped') is not None else 'PASS'
        group.append({'suite':name,'name':case.get('name'),'status':state})
    groups.append({'name':name,'exit_code':int((OUT/(name+'.exit')).read_text(encoding='utf-8-sig').strip()),'passed':sum(c['status']=='PASS' for c in group),'failed':sum(c['status']=='FAIL' for c in group),'initial_skipped':sum(c['status']=='BLOCKED' for c in group)})
    cases.extend(c for c in group if not (name=='project' and c['status']=='BLOCKED'))
counts={s:sum(c['status']==s for c in cases) for s in ['PASS','FAIL','BLOCKED']}
assert counts=={'PASS':428,'FAIL':0,'BLOCKED':0},counts
docker=json.loads((OUT/'docker-acceptance.json').read_text())
pg=json.loads((OUT/'postgres-disposable.json').read_text())
ci=json.loads((OUT/'ci-diagnostics.json').read_text())
assert docker['acceptance']=='PASS' and docker['own_stack_removed']
assert all(c['status']=='PASS' for c in docker['checks'])
assert pg['server_stopped'] and all(c['exit_code']==0 for c in pg['commands'])
for name in ['ruff','pip-check','postgres-harness','docker-harness']:
    assert int((OUT/(name+'.exit')).read_text(encoding='utf-8-sig').strip())==0
remote_sha=ci['branch']['data']['commit']['sha']
coverage=json.loads((OUT/'coverage.json').read_text())['totals']
result={'commit':SHA,'previous_commit':'3c2d817de6e637cb510a6c7cefc7296154a60620','release_decision':'PASS','security':'PASS','postgresql':'PASS','docker':'PASS','ci_probe':'BLOCKED_NOT_PUSHED','ci_required_for_this_local_acceptance':False,'pytest_executed':428,'pytest_counts':counts,'initial_postgres_skips_resolved':17,'additional_diagnostic_blocked':1,'groups':groups,'cases':cases,'docker_checks':docker['checks'],'docker_project':docker['project'],'postgres_server_stopped':True,'remote_branch_sha':remote_sha,'ci_old_run':{k:ci['old_run']['data'].get(k) for k in ['id','head_sha','status','conclusion','html_url']},'coverage':coverage}
(ROOT/'reports/QA_REPORT_ROUND7.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
report='''# Atlas AI — Round 7 Independent Release Verification

## 1. القرار التنفيذي

**Final release decision: PASS لمتطلبات Phase 1 المتحققة محليًا.**

أُغلق R6-01 بإعادة الاختبار المستقلة، ونجحت جميع اختبارات الانحدار دون تعديل. نجح PostgreSQL 16 على قاعدة مؤقتة مستقلة، ثم نجحت بوابات Docker وCompose الفعلية، بما فيها المهاجرات والصحة واستمرار البيانات بعد إعادة التشغيل. لا يوجد فشل إلزامي قابل لإعادة الإنتاج في هذه المراجعة.

**428 اختبار pytest منفذًا: 428 PASS، و0 FAIL، و0 BLOCKED نهائيًا.** تخطى التشغيل الأول 17 اختبار PostgreSQL لعدم ضبط URL، ثم نُفذت الحالات الـ17 كلها بنجاح على قاعدة QA؛ لا تُعد مرتين ولا تبقى محجوبة.

**تشخيص GitHub probe: BLOCKED / غير منفذ، وليس PASS.** الالتزام المقدم غير موجود على GitHub وقت الفحص. لم أدفع الكود، امتثالًا للتعليمات. قبول Phase 1 هنا مبني على التحقق المحلي الكامل للأمن وPostgreSQL وDocker؛ لا يمثل ادعاء نجاح CI. طلب هذه الجولة جعل فحص تشغيل probe مشروطًا برفع الفرع، والتقرير السابق أجاز إغلاق بوابات البنية التحتية محليًا أو عبر CI؛ لم أضف شرط إصدار جديدًا يلزم نشر الالتزام رغم منع الدفع دون إذن.

## 2. النسخة والبيئة والاستقلالية

- **SHA المختبر:** `29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492`.
- **الفرع:** `fix/phase1-qa-remediation`؛ Phase 1 — Foundation v0.1.0.
- **السابق:** `3c2d817de6e637cb510a6c7cefc7296154a60620`؛ قُرئ `reports/QA_REPORT_ROUND6.md` وhandoff الجولة السابعة، وفُحصت التغييرات التنفيذية والاختبارات وworkflow الجديد.
- **المضيف:** Windows 10 build 26200، Python 3.11.9، PostgreSQL المحمول 16.10.
- **الحاويات:** Docker Engine/CLI 29.8.0، Compose v5.5.1، صورة التطبيق Python 3.12.14؛ صورة قاعدة Compose `postgres:16-alpine`.
- نُفذت اختبارات المصدر من لقطة `git archive` في `reports/round7_snapshot`. ملفاتها مطابقة للالتزام بعد تطبيع LF/CRLF حسب `source-manifest.json`. أضيف ملف `.env` اصطناعي إلى اللقطة وحدها لتشغيل Compose، وهو مستثنى من سياق Docker بواسطة `.dockerignore`.
- أثناء تجهيز التقرير تغير HEAD خارجيًا إلى `__FINAL_HEAD__`. لم تنشئ QA هذا الالتزام ولم تختبره بوصفه النسخة المسلّمة؛ النتائج تخص SHA المطلوب ولقطته المجمدة فقط. لذلك لا يُنسب أي تغيير خارجي أو commit متزامن إلى هذه المراجعة.
- الاختبارات السابقة المنسوخة إلى مجلد الأدلة مطابقة بايتًا لأصل الجولة السادسة؛ `preserved-tests.json`. لم أضعف أو أحذف أو أتجاوز اختبارًا. لم أضف اختبارات أمنية تخمينية، إذ تغطي الاختبارات الحالية المخاطر المطلوبة.
- لم أعدل التنفيذ أو إعدادات المستودع، ولم أنفذ push أو commit أو merge. لا فروق غير ملتزمة في ملفات التطبيق أو الاختبارات أو الإعدادات. التغييرات الخاصة بهذه المراجعة تقارير وأدلة QA ولقطة التنفيذ فقط؛ بعض الأدلة أُدخلت في الالتزام الخارجي المتزامن، ثم حُدثت نتائج قراءة CI النهائية داخلها.

جميع أسماء الأدلة التالية تحت `reports/evidence/round7_independent/` لتفادي الكتابة فوق أدلة Claude الموجودة في `reports/evidence/round7/`. النتائج الآلية في `reports/QA_REPORT_ROUND7.json`.

## 3. النتائج والأوامر الدقيقة

| المجموعة | PASS | FAIL | BLOCKED النهائي | exit | الدليل |
|---|---:|---:|---:|---:|---|
| مشروع Phase 1، دون حالات PostgreSQL | 332 | 0 | 0 | 0 | project.log/xml |
| جميع اختبارات QA السابقة: 15+7+8+22+12+6+4 | 74 | 0 | 0 | 0 | independent.log/xml |
| HTTP/TCP السابقة | 5 | 0 | 0 | 0 | live-http.log/xml |
| PostgreSQL 16، مع تفعيل اختبار restart | 17 | 0 | 0 | 0 | postgres-executed.log/xml |
| **الإجمالي الآلي الفريد** | **428** | **0** | **0** | — | — |
| فحص تشغيل probe على SHA الجديد | 0 | 0 | 1 تشخيص | — | ci-diagnostics.json |

الحالتان الاستكشافيتان اللتان لم تكونا شرط قبول في الجولة السادسة نجحتا الآن أيضًا دون تعديل، وأُدرجتا في إجمالي التنفيذ. الأعداد محسوبة من XML الفعلية، لا من العدد المعلن في handoff. فحوص Ruff وpip وأوامر Docker والمهاجرات الإضافية لا تدخل عدد pytest.

الأوامر التالية نُفذت من `C:/Users/ABDULRAHMAN/AiBot/reports/round7_snapshot`، باستخدام `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe` بدل `python`:

```powershell
python -m pytest --junitxml=../evidence/round7_independent/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/round7_independent/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/round7_independent/test_release_edges.py ../evidence/round7_independent/test_additional_edges.py ../evidence/round7_independent/test_security_review.py ../evidence/round7_independent/test_logging_contract.py ../evidence/round7_independent/test_binary_boundaries.py ../evidence/round7_independent/test_exception_contract.py -c pyproject.toml --junitxml=../evidence/round7_independent/independent.xml
python -m pytest ../evidence/round7_independent/test_live_http.py -c pyproject.toml --junitxml=../evidence/round7_independent/live-http.xml
python -m ruff check .
python -m pip check
```

الأوامر المنفذة من جذر المستودع:

```powershell
.venv/Scripts/python.exe reports/evidence/round7_independent/run_disposable_postgres.py
.venv/Scripts/python.exe reports/evidence/round7_independent/check_environment_ci.py
.venv/Scripts/python.exe reports/evidence/round7_independent/check_docker.py
.venv/Scripts/python.exe reports/evidence/round7_independent/run_docker_acceptance.py
```

المتوقع نجاح المجموعات وعدم ظهور الاعتمادات الاصطناعية في السجلات، والفعلي مطابق. الأدلة المختصرة:

- `332 passed, 17 skipped` في التشغيل الأول؛ `74 passed` لاختبارات QA؛ `5 passed` لـTCP؛ ثم `17 passed, 332 deselected` على PostgreSQL.
- Ruff: `All checks passed!`؛ pip check: `No broken requirements found.`؛ exit 0 لكليهما.
- التغطية 690/746، نحو 92.49%؛ تحذير Starlette/AnyIO لا يمثل فشلًا ولا استثناء من معيار أمني.
- ملفات `.exit` تسجل رموز الخروج، وملفا `postgres-disposable.json` و`docker-acceptance.json` يحفظان argv الفعلية والمسارات والمنفذ ونتيجة كل خطوة إضافية.

## 4. R6-01 والأمن — PASS

| المطلوب | الدليل والنتيجة |
|---|---|
| حجب bytes كرسالة stdlib | `test_binary_before_message_rendering[stdlib-message]` نجح دون تعديل |
| حجب bytes كوسيط `%s` | `test_binary_before_message_rendering[stdlib-argument]` نجح دون تعديل |
| التنسيق العادي | حالات `%d` و`%.2f` و`%s` والقواميس والنص بلا وسائط نجحت في test_stdlib_record_policy.py |
| بقاء traceback المفيد | حالات structlog وstdlib والاستثناء مع رسالة binary نجحت |
| إخفاء الاستثناء الحساس | الاختبارات السابقة وذات المعالجة لكل سطر نجحت دون ظهور العلامات الاصطناعية |
| بقاء structured fields وrequest IDs | حقول status_code/duration_ms وrequest_id نجحت في اختبارات المشروع؛ الطلبات الحقيقية نجحت ضمن TCP |
| top-level/nested/bound/contextvars bytes | اختبارات الانحدار السابقة جميعها ناجحة |
| RF-01 وRF-02 وAC-01 السابقة | جميع حالات IPv6 وbytes والتسلسل النهائي السابقة نجحت |

**تقييم السبب:** تثبيت `BinaryPolicyFilter` على StreamHandler يجعل `Handler.handle()` ينفذ الفلتر قبل `emit()` و`format()`؛ لذلك تُختزل `LogRecord.msg` و`LogRecord.args` قبل `getMessage()` الذي كشف المحتوى سابقًا. يبقى `enforce_binary_policy` في سلسلة المعالجات لحماية الحقول. لا يُلمس exc_info في الفلتر، وتُحجب أسطر traceback لاحقًا بدل إسقاط الحقل كله. يثبت النجاح على السطر النهائي المطبوع أن الإصلاح لا يقتصر على اختبار دالة مساعدة.

لا أسرار حقيقية استُخدمت في اختبارات التسريب. نتائج عدم الكشف تنطبق على المدخلات والعقد المختبرين؛ لا تدّعي اكتشاف كل سر عشوائي يُرسل عمدًا كنص حر. لا عيب أمني جديد مؤكد ضمن النطاق. رفض تعطيل dry_run_only واستجابة `/info` بالمحاكاة فقط بقيا ناجحين، بما فيهما التنفيذ داخل Docker.

## 5. PostgreSQL والمهاجرات — PASS

أنشأ سكربت QA مجلد بيانات جديدًا تحت TEMP ومنفذ loopback مستقلًا ودور `qa_round7` وقاعدة `atlas_round7_test`. لم يستخدم `scripts/local_postgres.py` أو قاعدة المستخدم الموجودة. فُعّل `ATLAS_PG_ALLOW_RESTART=1` مع ضبط `ATLAS_PG_STATE` إلى مجلد QA نفسه، لذلك يستهدف اختبار إعادة التشغيل هذا الخادم وحده.

نُفذ داخل هذه البيئة:

```powershell
python -m pytest -m integration -rs --junitxml=../evidence/round7_independent/postgres-executed.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

**17/17 PASS، دون skip**؛ جميع أوامر المهاجرات exit 0 و`alembic check` أعاد `No new upgrade operations detected.`

| الخاصية | التحقق |
|---|---|
| اسم قيد CHECK | نجح `test_check_constraint_has_the_conventional_name`؛ الاسم `ck_system_events_severity_allowed_values` دون تكرار prefix |
| تطبيق القيد | الحالات التي تتجاوز ORM وتكتب مباشرة إلى PostgreSQL نجحت في إثبات رفض القيم غير المسموحة |
| JSONB | النوع والاستعلامات واستخراج البيانات مختبرة فعليًا |
| timestamps | timestamptz وUTC ورفض القيم naive ضمن الحالات الناجحة |
| rollback/isolation/pool recovery | جميع الحالات السابقة نجحت على الخادم الحقيقي |
| restart/persistence | الاختبار الاختياري نجح مع JSONB؛ واختبار QA إضافي أعاد تشغيل الخادم بعد commit ثم قرأ السجل بنجاح |

الإصلاح في revision يستخدم الاسم المجرد `severity_allowed_values` في create/drop لتطبيق naming convention مرة واحدة. تحقق downgrade ثم upgrade على قاعدة جديدة ناجح. تحرير revision سابق في مكانه لا يُرحّل تلقائيًا قاعدة قديمة احتفظت بالاسم المكرر؛ نطاق هذه الجولة قواعد مؤقتة فقط، وفق handoff، ولا يُدّعى اختبار ترقية قاعدة إنتاج قديمة.

الأدلة: `pg-version.log` و`postgres-executed.xml` و`pg-upgrade/check/downgrade/upgrade-again.log` و`pg-restart.log` و`pg-persistence-verify.log` و`postgres-server.log`. انتهى السكربت بإيقاف خادم QA (`server_stopped=true`) وحذف ملف كلمة المرور الاصطناعية المؤقت، دون حذف أو تعديل قاعدة مستخدم.

## 6. Docker وCompose — PASS فعلي

لم أعتمد على غياب docker عن PATH: وُجد التنفيذ في `C:/Program Files/Docker/Docker/resources/bin/docker.exe`. كانت المحاولة الأولى للاستعلام معلقة وأُوقفت؛ الفحص اللاحق المحدد بمهلة أكد استجابة Engine 29.8.0. هذه المحاولة الأولية لا تُصنف فشل تطبيق؛ البوابات التالية نُفذت كاملة بعد توفر المحرك.

استخدمت مشروع Compose معزولًا `__PROJECT__`، ومنفذي loopback اختارهما سكربت QA، ووحدات تخزين جديدة تحمل اسم المشروع. لم أستخدم مشروع المستخدم أو ملف `.env` الأصلي. شُغلت خطوات القبول الموجودة في ci.yml مع عزل الاسم والمنافذ فقط؛ Dockerfile وCompose من الالتزام المختبر دون تعديل.

| بوابة | النتيجة والأدلة |
|---|---|
| بناء الصورة | **PASS**، `docker build --progress=plain -t __IMAGE__ .`، exit 0؛ docker-build.log |
| تثبيت التبعيات | **PASS**؛ تثبيت lock وبناء التطبيق في الصورة، ثم pip check ناجح؛ docker-pip-check.log |
| مطابقة lock | **PASS**؛ مقارنة pip freeze بكل pins، صفر اختلاف؛ docker-freeze.log وdocker-acceptance.json |
| مستخدم غير root | **PASS**؛ `whoami` يعيد `atlas` |
| Compose startup | **PASS**؛ `up -d --build --wait --wait-timeout 180`، exit 0؛ compose-up.log |
| صحة الحاويات | **PASS**؛ api وpostgres كلاهما `healthy` في compose-ps.log |
| migrations داخل الحاوية | **PASS**؛ upgrade/check/downgrade/upgrade كلها exit 0 |
| HTTP health/readiness/info | **PASS**؛ طلبات HTTP حقيقية إلى المنفذ المعزول؛ الاستجابات في docker-acceptance.json |
| عدم كشف السر والمحاكاة فقط | **PASS**؛ كلمة مرور الاختبار غير موجودة في logs أو info؛ dry_run_only=true وlive_trading_supported=false |
| restart/persistence | **PASS**؛ إضافة SystemEvent وcommit، ثم `compose restart api postgres` والتحقق من readiness و`persisted: survives` |
| binding محلي | **PASS**؛ منفذ PostgreSQL يبدأ بـ127.0.0.1 |
| التنظيف | **PASS**؛ `down -v --remove-orphans` للمشروع الخاص فقط؛ own_stack_removed=true |

أوامر Compose استُدعيت بالبادئة التالية، وتوجد الحجج الكاملة ورموز خروجها في `docker-acceptance.json`:

```powershell
& 'C:/Program Files/Docker/Docker/resources/bin/docker.exe' compose --project-name __PROJECT__ --file C:/Users/ABDULRAHMAN/AiBot/reports/round7_snapshot/docker-compose.yml <subcommand>
```

حُفظ معرّف الصورة في `docker-image-id.log`، ونسخة Python في `docker-python-version.log`. بقيت صورة QA المحلية والأدلة متاحة؛ أُزيلت حاويات ووحدات تخزين الاختبار. نجاح Docker هنا مستقل عن GitHub Actions وغير مستنتج من وجود workflow.

## 7. GitHub Actions وprobe — لم ينفذا على النسخة الجديدة

فُحص `.github/workflows/probe.yml`: workflow باسم probe، trigger لـmain وfix/** وworkflow_dispatch، job واحد hello على ubuntu-latest وخطوة echo، دون checkout أو خدمات أو actions خارجية. هو اختبار بدء workflow، وليس اختبار قبول التطبيق.

نتائج القراءة الموثقة من GitHub API، دون نشر رمز الوصول أو حفظه:

- قراءة فرع التطوير نجحت HTTP 200، ورأسه البعيد وقت الفحص هو `__REMOTE_SHA__`.
- طلب الالتزام `29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492` أعاد **HTTP 422: No commit found**؛ قائمة runs الخاصة به فارغة. لذلك **لا تشغيل probe مثبت لهذا الالتزام**، ولا يمكن القول إنه يبدأ أو يفشل.
- لم أنفذ push أو dispatch أو تغيير إعدادات. تعليمات المستخدم تمنع الدفع دون إذن صريح، لذا اكتُفي بالقراءة.
- [التشغيل القديم 35492602927](https://github.com/AbderrhmanAbdellatif/Atlas-AI/actions/runs/35492602927) ما زال `completed / startup_failure` على `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4`، مع **صفر jobs وصفر check runs**. ليس تشغيلًا للنسخة الجديدة ولا دليلًا على نجاح CI.
- endpoints الخاصة بـpermissions وworkflows وcheck suite/check runs متاحة HTTP 200؛ enabled=true وallowed_actions=all، وقائمة workflows فارغة. السبب التفصيلي لـstartup_failure غير مقدم في هذه الاستجابات.

**تصحيح توثيقي غير حاجب للإصدار:** عبارة handoff بأن billing مستبعد بسبب enabled/allowed_actions لا تتبع من هذه البيانات؛ مفاتيح تمكين Actions لا تقدم حالة الفوترة. كذلك path=BuildFailed أو غياب الاسم لا يثبت وحده السبب الداخلي. لم أعتمد هذه الاستنتاجات، ولم أختلق سببًا. فحص probe بعد رفعه قد يضيف دليلًا، لكنه لم يحدث بعد.

الأدلة: `ci-diagnostics.json` و`environment-ci.log` وسكربت `check_environment_ci.py`. لا توجد صلاحية قراءة مفقودة مثبتة لهذه endpoints؛ المفقود لتنفيذ probe هو نشر الالتزام، ولتشخيص التشغيل القديم رسالة سبب مفصلة من GitHub.

## 8. المتطلبات المتبقية وقرار القبول

| البند | حالة القبول |
|---|---|
| R6-01 وجميع الانحدارات الأمنية السابقة | **PASS** |
| المشروع وHTTP/TCP وRuff وpip check | **PASS** |
| PostgreSQL 16 والمهاجرات والبيانات والاستمرار | **PASS** |
| Docker build/dependencies/Compose/health/migrations/restart/persistence | **PASS** |
| probe ونجاح CI على SHA الجديد | **BLOCKED / غير منفذ**، متابعة تشخيصية مشروطة برفع الفرع؛ ليست نتيجة نجاح CI |

**لا يبقى معيار قبول محلي إلزامي غير متحقق ضمن نطاق هذه الجولة.** أوصي باعتماد Phase 1 للانتقال إلى Phase 2 استنادًا إلى الأدلة المحلية، مع إبقاء متابعة CI مسجلة ومفتوحة. هذا ليس دمجًا أو إذن نشر، وليس اعتمادًا لسلامة مزود CI.

القيود: حزمة pytest الكاملة نُفذت على Windows/Python 3.11.9؛ تشغيل التطبيق وDocker نُفذ على Linux/Python 3.12.14، وليس تشغيلًا كاملًا لكل اختبارات pytest داخل الصورة. لا CVE scan جديد، ولا ادعاء بتغطية جميع صيغ النصوص الحرة أو ترقية قواعد قديمة مستخدمة؛ تظل قيود lock دون hashes والصور غير المثبتة بالـdigest كما هي، ولم تُحوّل إلى شروط قبول جديدة. لا عيب تنفيذ جديد مؤكد ولا فشل Critical/High مفتوح ضمن الاختبارات المطلوبة.
'''
report=report.replace('__PROJECT__',docker['project']).replace('__IMAGE__',docker['image']).replace('__REMOTE_SHA__',remote_sha).replace('__FINAL_HEAD__',final_head)
(ROOT/'reports/QA_REPORT_ROUND7.md').write_text(report,encoding='utf-8')
print(json.dumps({'release':'PASS','counts':counts,'ci_probe':'BLOCKED_NOT_PUSHED','docker_checks_passed':len(docker['checks']),'source_files':len(manifest),'preserved_test_files':len(preserved),'coverage':coverage['percent_covered']}))
