import hashlib
import importlib.metadata
import json
import platform
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
SNAP=ROOT/'reports/phase2_snapshot'
SHA='179476fb7bff99bd964dba917aa90118281f3b06'
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
manifest=[]
for name in git('ls-tree','-r','--name-only',SHA).decode().splitlines():
    target=SNAP/name
    if target.is_file():
        raw=target.read_bytes()
        assert raw.replace(b'\r\n',b'\n')==git('show',SHA+':'+name).replace(b'\r\n',b'\n'),name
        manifest.append({'path':name,'sha256':hashlib.sha256(raw).hexdigest(),'git_match_normalized_line_endings':True})
(OUT/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
preserved=[]
for target in OUT.glob('test_*.py'):
    previous=ROOT/'reports/evidence/round7_independent'/target.name
    if previous.exists():
        assert target.read_bytes()==previous.read_bytes(),target.name
        preserved.append({'path':target.name,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'byte_identical':True})
(OUT/'preserved-tests.json').write_text(json.dumps(preserved,indent=2))
cases=[];groups=[]
for name in ['project','independent','live-http','postgres-executed','network','phase2-review']:
    group=[]
    for case in ET.parse(OUT/(name+'.xml')).getroot().iter('testcase'):
        failure=case.find('failure')
        state='FAIL' if failure is not None or case.find('error') is not None else 'NOT_APPLICABLE' if case.find('skipped') is not None else 'PASS'
        group.append({'suite':name,'name':case.get('name'),'status':state,'failure':failure.get('message') if failure is not None else None,'mandatory':not case.get('name','').startswith('test_weekly_alignment_uses_utc_for_offset_aware_input')})
    cases.extend(group)
    groups.append({'name':name,'passed':sum(c['status']=='PASS' for c in group),'failed':sum(c['status']=='FAIL' for c in group),'not_applicable':sum(c['status']=='NOT_APPLICABLE' for c in group),'exit_code':int((OUT/(name+'.exit')).read_text(encoding='utf-8-sig').strip())})
counts={s:sum(c['status']==s for c in cases) for s in ['PASS','FAIL','NOT_APPLICABLE']}
assert counts=={'PASS':584,'FAIL':21,'NOT_APPLICABLE':3},counts
environment={'platform':platform.platform(),'python':platform.python_version(),'packages':{n:importlib.metadata.version(n) for n in ['SQLAlchemy','psycopg','ccxt','pytest','ruff','pip','structlog']}}
(OUT/'environment.json').write_text(json.dumps(environment,indent=2))
docker=json.loads((OUT/'docker-acceptance.json').read_text())
pg=json.loads((OUT/'postgres-disposable.json').read_text())
assert pg['server_stopped'] and not (Path(pg['directory'])/'data/postmaster.pid').exists()
assert docker['checks'][0]['exit_code']==1
result={'commit':SHA,'baseline':'29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492','decision':'FAIL','executed_pytest_cases':605,'counts':counts,'mandatory_pytest_failures':20,'nonblocking_utc_edge_failure':1,'docker_build':'FAIL','docker_compose_gate':'BLOCKED_BY_BUILD_FAILURE','blocked_acceptance_gates':1,'postgres_project_tests':'34 PASS','public_network_tests':'7 PASS','groups':groups,'cases':cases,'environment':environment,'docker_evidence':docker,'decimal_probe':json.loads((OUT/'decimal-values.json').read_text()),'findings':[
    {'id':'P2-01','severity':'High','file':'app/collectors/repository.py','line':77,'title':'PostgreSQL rowcount=-1 corrupts counts and aborts collection commit'},
    {'id':'P2-02','severity':'High','file':'requirements.lock.txt','line':58,'title':'Unconditional winloop pin breaks Linux Docker build'},
    {'id':'P2-03','severity':'High','file':'app/collectors/ohlcv.py','line':223,'title':'Short page silently truncates available requested history'},
    {'id':'P2-04','severity':'High','file':'app/collectors/ohlcv.py','line':220,'title':'Deduplication and sorting erase source-quality defects before validation'},
    {'id':'P2-05','severity':'Medium','file':'app/collectors/service.py','line':167,'title':'Warning-only runs incorrectly reported succeeded'},
    {'id':'P2-06','severity':'High','file':'app/collectors/service.py','line':123,'title':'Malformed external row escapes and leaves attempt unfinished'},
    {'id':'P2-07','severity':'Medium','file':'app/database/base.py','line':101,'title':'Out-of-domain precision and NaN accepted inconsistently'},
    {'id':'P2-08','severity':'High','file':'app/collectors/repository.py','line':173,'title':'Market upsert races under overlapping collections'},
    {'id':'P2-09','severity':'Medium','file':'app/collectors/exchange.py','line':102,'title':'Raw client exposes order-placement methods contrary to wrapper contract'},
    {'id':'OBS-01','severity':'Low','mandatory':False,'file':'app/collectors/timeframes.py','line':91,'title':'Weekly alignment differs for offset-aware equivalent instants'}]}
(ROOT/'reports/QA_REPORT_PHASE2.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
report='''# Atlas AI — Phase 2 Independent QA Report

## 1. القرار التنفيذي

**Overall: FAIL — المرحلة الثانية غير مقبولة، ولا أوصي بالانتقال إلى Phase 3 قبل المعالجة وإعادة الاختبار.**

نجحت اختبارات المشروع الأصلية والطلب العام إلى المنصة واختبارات أمن Phase 1. لكن التحقق المستقل كشف عيوبًا في المسار الكامل لا تغطيها هذه النتائج: عدّ صفوف PostgreSQL يرجع قيمة سالبة ويُفشل حفظ محاولة الجمع، معلومات جودة المصدر تُمحى قبل التحقق، الصفحة القصيرة قد تقطع التاريخ المتاح بصمت، وعمليات metadata ليست ذرية. كما أن الصورة التي كانت تبنى في Phase 1 لم تعد تبنى بسبب اعتماد winloop غير المقيد بمنصة.

**605 حالات pytest منفذة: 584 PASS و21 FAIL.** توجد 3 حالات SQLite غير منطبقة لاختبارات التزامن التي نُفذت فعلًا على PostgreSQL؛ ليست BLOCKED. واحدة من الحالات الفاشلة حافة زمنية غير حاجبة خارج مسار UTC المعتاد، موضحة منفصلة أدناه؛ 20 إخفاقًا تتصل بمتطلبات المراجعة. الحالات الفاشلة لا تمثل 21 عيبًا مستقلًا؛ تتكرر آثار السبب الواحد عبر المحركين والمسارات.

فحص Docker build الإضافي **FAIL**، وبوابة Compose المتفرعة منه **BLOCKED**، وتشمل startup/container health/migrations/restart. لم أصنف عدم تنفيذها PASS، ولم أصنف فشل البناء عطل شبكة خارجية. فحص المنصة العامة **7 PASS** على اتصال هذه الجولة، مستقل عن صحة التنفيذ.

## 2. النسخة والنطاق والأدلة

- **SHA المختبر:** `179476fb7bff99bd964dba917aa90118281f3b06`.
- **الفرع:** `fix/phase1-qa-remediation`.
- **خط الأساس المقبول مستقلًا:** `29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492`. الالتزام الوسيط `31f36b9` يحمل أدلة ووثائق، وليس تغيير تطبيق Phase 1.
- قُرئت `docs/phase-2.md` و`docs/QA_HANDOFF.md`، وراجعت collector وvalidation وrepository/service وExactDecimal والإعدادات وترحيل `446507b390b4`.
- المصدر منفذ من لقطة `git archive` في `reports/phase2_snapshot`، لا من checkout قابل للتغير أثناء العمل. تحقق تطابق ملفاتها مع Git بعد تطبيع LF/CRLF في `source-manifest.json`.
- جميع الأدلة الجديدة تحت `reports/evidence/phase2_independent/`؛ النتائج الآلية `reports/QA_REPORT_PHASE2.json`. مجلد أدلة Claude الأصلي بقي دون تعديل.
- اختبارات Phase 1 المستقلة السابقة مطابقة بايتًا حسب `preserved-tests.json`. لا تعديل لتنفيذ Claude أو اختباراته، ولا push أو commit أو merge.
- البيئة: Windows/Python 3.11.9، SQLAlchemy 2.0.54، psycopg 3.3.6، CCXT 4.5.81، PostgreSQL 16.10. إصدارات الأدوات في `environment.json`.

## 3. الاختبارات الفعلية

| المجموعة | منفذ | PASS | FAIL | غير منطبق | exit | الدليل |
|---|---:|---:|---:|---:|---:|---|
| المشروع الافتراضي، Phase 1 + Phase 2 | 443 | 443 | 0 | 0 | 0 | project.log/xml |
| اختبارات Phase 1 المستقلة السبعة | 74 | 74 | 0 | 0 | 0 | independent.log/xml |
| HTTP/TCP السابقة | 5 | 5 | 0 | 0 | 0 | live-http.log/xml |
| PostgreSQL الأصلية، مع opt-in restart | 34 | 34 | 0 | 0 | 0 | postgres-executed.log/xml |
| المنصة العامة، اختيارية ومنفصلة | 7 | 7 | 0 | 0 | 0 | network.log/xml |
| الاختبارات المستقلة الجديدة | 42 | 21 | 21 | 3 | 1 | phase2-review.log/xml |
| **الإجمالي** | **605** | **584** | **21** | **3** | — | — |

الحالات المحددة 608 = 605 منفذة + 3 بدائل SQLite غير منطبقة للتزامن. الـ41 المستبعدة بالـmarkers في الأمر الافتراضي نُفذت لاحقًا: 34 integration و7 network؛ لا تُعد محجوبة أو تُحتسب مرتين. تغطية المشروع 1365/1495، نحو 91.30%، ولا تُستعمل دليلًا على خلو المسار الكامل من العيوب.

الأوامر التالية نُفذت من `C:/Users/ABDULRAHMAN/AiBot/reports/phase2_snapshot` باستخدام `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe` بدل `python`:

```powershell
python -m pytest --junitxml=../evidence/phase2_independent/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase2_independent/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/phase2_independent/test_release_edges.py ../evidence/phase2_independent/test_additional_edges.py ../evidence/phase2_independent/test_security_review.py ../evidence/phase2_independent/test_logging_contract.py ../evidence/phase2_independent/test_binary_boundaries.py ../evidence/phase2_independent/test_exception_contract.py -c pyproject.toml --junitxml=../evidence/phase2_independent/independent.xml
python -m pytest ../evidence/phase2_independent/test_live_http.py -c pyproject.toml --junitxml=../evidence/phase2_independent/live-http.xml
python -m ruff check .
python -m pip check
$env:ATLAS_ALLOW_NETWORK_TESTS='1'
python -m pytest -m network -rs --junitxml=../evidence/phase2_independent/network.xml
```

داخل بيئة PostgreSQL المؤقتة فقط، ضُبط DATABASE_URL وATLAS_TEST_DATABASE_URL وATLAS_PG_STATE وATLAS_PG_ALLOW_RESTART لعمليات الاختبار الفرعية:

```powershell
python -m pytest -m integration -rs --junitxml=../evidence/phase2_independent/postgres-executed.xml
python -m pytest ../evidence/phase2_independent/test_phase2_review.py -c pyproject.toml --junitxml=../evidence/phase2_independent/phase2-review.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

المتوقع أن تُحفظ البيانات الصحيحة بدقة، وتُرفض أو تُسجل العيوب، وتطابق العدادات نتيجة DB، وتنجح الأوامر. النتائج الفعلية في الجدول وملفات `.exit`. Ruff أعاد `All checks passed!` وpip check أعاد `No broken requirements found.`، كلاهما exit 0. هذان فحصان إضافيان لا يدخلان عدد pytest ولا يثبتان توافق lock مع Linux.

من جذر المستودع شُغلت أدوات QA: `run_disposable_postgres.py` و`run_docker_acceptance.py` تحت مجلد الأدلة. الحجج الدقيقة والنتائج في `postgres-disposable.json` و`first_attempt/postgres-disposable.json` و`docker-acceptance.json`. لإعادة عيب منفرد، استخدم اسم الاختبار أدناه مع `-k` ضمن أمر الحزمة المستقلة، على قاعدة QA فقط.

**شفافية أداة الاختبار:** في المحاولة الأولى كان tuple المتوقع في اختبار عدّ التخزين المستقل ينقص عنصر عدد الصفوف الفعلي؛ صُحح بإضافة القيمة المتوقعة 1، دون إسقاط أي تحقق. كذلك شغّلت الأداة أولًا create_all قبل migration على قاعدة QA فنتج DuplicateTable؛ صُحح ترتيب تهيئة الأداة وأعيد الاختبار على قاعدة جديدة. حُفظت الأدلة والنسخة الأولى في `first_attempt/`، ولم يُنسب هذان الخطآن إلى التطبيق. الأعداد أعلاه للنتائج النهائية الفريدة فقط؛ اختبارات Claude وPhase 1 لم تُعدّل.

## 4. الوظائف التي تم التحقق منها

- استرجاع بيانات عامة وmetadata من Binance دون مفاتيح، وضبط rate limiter وverbose=False؛ الحالات السبع الحية ناجحة، ولا ترتبط بها الحزمة الافتراضية.
- اختبارات حتمية لـRequestTimeout وRateLimitExceeded أثبتت إعادة المحاولة بمهلتي 0.1 ثم 0.2 ثانية دون شبكة؛ اختبارات المشروع تغطي رفض إعادة محاولة ExchangeError وإعداد timeout.
- الترقيم عند صفحات كاملة يحافظ على أحدث شمعة مغلقة، يستبعد الشمعة الجارية، ويتقدم بـlast_timestamp+1؛ الاختبار المستقل ناجح. العيب المتبقي خاص بالصفحة القصيرة قبل نهاية التاريخ، وليس إعادة ادعاء العيب القديم الذي عولج.
- قواعد OHLC والحجم السالب والتواريخ غير المحاذية والـstale والشموع الجارية موجودة وتنجح دوالها واختباراتها؛ العيوب المهمة تقع في وصول البيانات إليها أو تصنيف ناتجها وتسجيله.
- الدقة داخل المجال المدعوم، ترتيب القيم والمقارنة وsum لعشر قيم 0.1 ناجحة على المحركين. لا أستنتج صحة PostgreSQL من SQLite.
- القيود الفريدة تمنع صفوف OHLCV مكررة حتى مع الإدراج المتزامن؛ العيب في عدّ النتائج وفي metadata، لا في إنشاء نسختين من نفس OHLCV داخل الجدول.

## 5. العيوب القابلة لإعادة الإنتاج

### P2-01 — High: عدّ PostgreSQL السالب يُفشل جمع السلسلة

- **الموقع:** `app/collectors/repository.py:77`؛ يصل الأثر إلى `collect_series` وCollectionRun.
- **التكرار:** `test_repeated_storage_counts_match_actual_rows[postgres]`، ثم `test_repeated_collection_reports_database_outcomes[postgres]`؛ أدخل شمعة ثم أعد إدراجها، وقارن StoreResult بصفوف الجدول.
- **المتوقع:** stored=1 ثم 0، duplicates=0 ثم 1، وجدول يحوي صفًا واحدًا؛ إتمام محاولة الجمع وحفظها.
- **الفعلي:** `(-1, 2, -1, 2, 1)` للعدادات والصفوف الفعلية. مع psycopg/SQLAlchemy المختبرين، rowcount غير المتاح قيمته -1 وليس عدد الإدراجات. `candles_stored=-1` يفشل قيد `ck_collection_runs_stored_not_negative` عند commit. فشل المسار الكامل حتى عندما كانت الشموع نفسها صحيحة.
- **التزامن:** جدول OHLCV انتهى بصفين صحيحين، لكن مجموع stored من العمليتين كان -2. لذلك نجاح unique constraint لا يثبت صحة التقرير.
- **التصحيح:** استخدم نتيجة موثوقة كـRETURNING وعدّ الصفوف المعادة، أو آلية موثقة ومختبرة للمحرك؛ لا تحول -1 إلى صفر تخمينيًا. أضف اختبار خدمة كاملًا على PostgreSQL، لا اختبارات storage التي لا تفحص StoreResult فقط.

### P2-02 — High: Docker لا يبني بسبب lock غير ملائم لـLinux

- **الموقع:** `requirements.lock.txt:58` و`Dockerfile:28`.
- **التكرار:** من اللقطة، `docker build --progress=plain -t atlas-qa-p2-e022c5a9:179476f .`، باستخدام المسار الكامل لـdocker عند غيابه عن PATH.
- **المتوقع:** بناء صورة python:3.12-slim من lock.
- **الفعلي:** pip يحاول بناء `winloop==0.6.3` داخل Linux؛ `configure: error: no acceptable C compiler found in $PATH` ثم `Failed building wheel for winloop`؛ exit 1. تنزيل الحزم نجح، فلا يُصنف هذا حجب شبكة.
- **التصحيح:** أنشئ lock متوافقًا مع منصات التشغيل مع markers مناسبة للتبعيات الخاصة بالمنصة، ثم أعد البناء وpip check والمقارنة مع lock. لا يُعالج بإخفاء الفشل أو اعتماد صورة Phase 1 القديمة.

### P2-03 — High: الصفحة القصيرة تقطع تاريخًا متاحًا دون إشارة

- **الموقع:** `app/collectors/ohlcv.py:223`.
- **التكرار:** `test_short_page_does_not_silently_truncate_requested_history`؛ limit=3، صفحة أولى فيها 00:00 و01:00، تليها صفحة متاحة فيها 02:00، وnow=03:30 UTC.
- **المتوقع:** جلب 02:00، أحدث شمعة مغلقة، أو الإبلاغ صراحة عن عدم اكتمال التاريخ المطلوب.
- **الفعلي:** يتوقف بعد صفين لأن len(page)<limit؛ لا يطلب الصفحة الثانية، وtruncated يبقى False.
- **العلاقة بالعقد:** الاختبار يحاكي مزودًا يحد حجم الصفحة أو يعيد دفعة قصيرة؛ لا يفترض وجوب اختلاق شمعة غائبة، بل توجد استجابة تالية حتمية تحملها. قصر الصفحة وحده ليس برهانًا على بلوغ cutoff.
- **التصحيح:** تابع حتى cutoff أو رد فارغ/عدم تقدم، مع حدود الطلبات الحالية؛ أو طبّق عقد نهاية موثق لكل مزود وعلّم التاريخ غير المكتمل بوضوح.

### P2-04 — High: معلومات التكرار والترتيب تضيع قبل validation

- **الموقع:** `app/collectors/ohlcv.py:220` و`:252`.
- **التكرار:** `test_conflicting_source_duplicates_are_recorded_not_overwritten[sqlite]` يرسل شمعتين للوقت نفسه بسعري 10 و11؛ `test_source_order_warning_is_persisted[sqlite]` يرسل ترتيب 01:00،00:00،02:00.
- **المتوقع:** تسجيل DUPLICATE_CANDLE المتعارض ورفض الاختيار الاعتباطي، وتسجيل OUT_OF_ORDER قبل ترتيب البيانات؛ لا إخفاء عيب المصدر.
- **الفعلي:** dict يستبدل التكرار بالأخير ثم ترتب القائمة قبل validation؛ نتيجة المثال المتعارض SUCCEEDED، stored=3، issues={}، ولا تحذير ترتيب في المثال الآخر.
- **التصحيح:** افحص الصفوف الأصلية أو احمل قضاياها عبر FetchResult قبل dedup/sort، ثم خزّن وسجل حسب قرار validation. إخفاقات PostgreSQL المناظرة في هذه الجولة تتأثر أيضًا بـP2-01، ولا تُعد دليلًا منفصلًا على إصلاح أو فشل هذه النقطة هناك.

### P2-05 — Medium: سلسلة بها فجوة تسجل نجاحًا نظيفًا

- **الموقع:** `app/collectors/service.py:167`.
- **التكرار:** `test_gap_warning_marks_run_partial[sqlite]`؛ شمعتا 00:00 و02:00 مع cutoff=02:00.
- **المتوقع:** PARTIAL وفق نص العقد أن أي WARNING أو REJECTED يجعل التشغيل غير نظيف.
- **الفعلي:** تُسجل MISSING_INTERVAL فعلًا، ولا تُختلق شمعة، لكن outcome وrun كلاهما SUCCEEDED؛ الشرط يفحص REJECTED/freshness/truncated ويهمل warnings الأخرى.
- **التصحيح:** احسب الحالة من جميع issues ذات الصلة وفق السياسة المعلنة، مع إبقاء الفجوة غير مملوءة.

### P2-06 — High: الصف الخارجي غير المقروء يتجاوز سجل الجودة والفشل

- **الموقع:** `app/collectors/ohlcv.py:215` و`app/collectors/service.py:123`.
- **التكرار:** الحالات الأربع `test_malformed_external_rows_do_not_escape_and_leave_run_unfinished`؛ timestamp=None أو سعر `bad` ضمن صفحة فيها أيضًا صف سليم.
- **المتوقع:** رفض الصف وتسجيله أو إنهاء المحاولة FAILED برمز آمن، مع عدم إسقاط بقية المرور بلا توثيق.
- **الفعلي:** ValueError من Candle.from_ccxt يخرج من collect_series؛ المعالج يلتقط OhlcvFetchError/ExchangeNotUsableError فقط، فلا يصل إلى finish_run أو record_issues. لا أدعي أن الصف غير المكتمل صار durable؛ عند rollback يختفي سجل المحاولة أيضًا.
- **التصحيح:** اجعل parsing جزءًا من حدود التحقق الموثقة، وأنهِ كل attempt على مسار خطأ معروف، مع عزل فشل سلسلة عن collect_all وحماية رسائل الخطأ من البيانات الخام.

### P2-07 — Medium: قبول قيم خارج الدقة المعلنة يختلف بين المحركين

- **الموقع:** `app/database/base.py:101`–`:119`.
- **التكرار:** حالات `test_invalid_or_out_of_domain_decimals_are_rejected` و`probe_decimal.py`؛ أدخل Decimal ذي 19 منزلة كسرية أو NaN في ExactDecimal على المحركين.
- **المتوقع:** رفض القيم غير المنتهية/خارج المجال NUMERIC(38,18) بصورة متسقة، وفق طلب التحقق؛ لا تقريب صامت مختلف دون سياسة معلنة.
- **الفعلي:** `1.0000000000000000005` يصبح `1.000000000000000000` على SQLite و`1.000000000000000001` على PostgreSQL؛ كلاهما مقبول. NaN يرفض على SQLite ويُخزن NaN على PostgreSQL. الأدلة العددية الفعلية في `decimal-values.json`.
- **التصحيح:** تحقق finite والمدى والـscale في حد Python المشترك قبل اختيار dialect، وعرّف صراحة سياسة الرفض أو التقريب. لا تُقدَّم هذه النتيجة على أنها فساد داخل المجال الصحيح؛ حدوده الصحيحة نجحت.

### P2-08 — High: upsert السوق ليس ذريًا تحت الجمع المتزامن

- **الموقع:** `app/collectors/repository.py:173`.
- **التكرار:** `test_concurrent_market_upsert_is_atomic[postgres]`؛ عمليتا Session متزامنتان تقرآن غياب السوق نفسه قبل أن تنشئاه، مع Barrier بعد SELECT لتحقيق السباق حتميًا.
- **المتوقع:** تنتهي العمليتان مع سوق واحد دون تعطيل الجمع المتداخل.
- **الفعلي:** إحداهما ترمي UniqueViolation على `exchange_symbol`. هذا اختبار metadata معزول عن خلل عدّ OHLCV؛ اختبار collect_series المتزامن الكامل يفشل أيضًا، لكن أثر P2-01 يحجب تحديد أول سبب فيه.
- **التصحيح:** upsert ذري بـON CONFLICT أو إعادة محاولة محكومة مع savepoint، مع اختبار concurrent collection للسوق الجديد وللسوق الموجود.

### P2-09 — Medium: سطح PublicExchange لا يمنع الوصول لطرق الأوامر كما يوثق

- **الموقع:** `app/collectors/exchange.py:102`.
- **التكرار:** `test_public_wrapper_does_not_expose_order_placement`؛ أنشئ wrapper دون مفاتيح ثم افحص `callable(exchange.client.create_order)` دون استدعائه.
- **المتوقع:** سطح market-data فقط كما يزعم العقد، ودون وظيفة إرسال أوامر مكشوفة.
- **الفعلي:** client يعيد كائن CCXT الكامل وcreate_order callable. لم يُستدع أمر، ولم يُمرر اعتماد حساب أو تُنفذ معاملة مالية؛ هذا إخفاق في حدود الواجهة المعلنة، وليس إثبات تداول فعلي أو تسرب حساب.
- **التصحيح:** مرر استرجاع OHLCV عبر طريقة عامة محدودة في wrapper بدل تصدير العميل الكامل، واضبط العقد واختباره ليتطابقا مع حدود الحماية الفعلية.

## 6. الدقة العددية وقاعدة البيانات

**PASS داخل المجال المدعوم:** 0، أصغر خطوة `0.000000000000000001`، 0.1، وأعلى قيمة `99999999999999999999.999999999999999999` عادت كما هي من SQLite وPostgreSQL. ترتيب القيم 0/0.1/2/10/الحد الأعلى ومقارنة `> Decimal('2')` صحيحان على المحركين؛ جمع عشر قيم 0.1 في Decimal يساوي 1.0 بالضبط. تجاوز الجزء الصحيح إلى 21 رقمًا وInfinity رُفضا. الاختلافات في P2-07 تخص مدخلات غير صالحة/خارج scale فقط.

**PostgreSQL الأصلي: 34 PASS**، بما فيه مخطط Phase 2 وNUMERIC وJSONB والتواريخ والقيود والتكرار والمراجع وrollback وpool recovery. شغلت restart الاختياري لـPhase 1 على قاعدة QA. نُفذت upgrade/check/downgrade/upgrade بنجاح على قاعدة مؤقتة أخرى و`No new upgrade operations detected.`. اختبارات استمرار شموع Phase 2 بعد commit وإغلاق المحرك نجحت؛ تحقق إعادة تشغيل الخادم الإضافي استخدم SystemEvent، ولا أقدمه كاختبار إعادة تشغيل مستقل لكل جدول جديد.

الاختبارات المستقلة تظهر الحد الذي لا تثبته الحزمة الأصلية: وجود الصف الصحيح بعد store لا يعني أن StoreResult صحيح، ونجاح migrations لا يعني نجاح معاملة collect_series كاملة. لا صفوف OHLCV مكررة في اختبار التزامن، لكن العدادات سالبة، وmetadata قد تتسابق.

جميع الاختبارات المدمرة استهدفت مجلدات TEMP جديدة تبدأ `atlas-phase2-qa-` ودور `qa_phase2` وقاعدة `atlas_phase2_test` على منافذ loopback خاصة؛ لم أستخدم قاعدة المستخدم أو script cluster القائم. أُوقفت خوادم QA بعد الانتهاء وحُذفت ملفات كلمة المرور المؤقتة؛ بقيت الأدلة. التفاصيل والمسارات في JSON الخاصة بالتشغيل.

## 7. Docker والطلبات الخارجية

| الفحص | الحالة |
|---|---|
| توفر Docker وإرسال build فعلي | منفذ، لا حجب بيئة |
| Image build / dependency installation | **FAIL**؛ P2-02، docker-build.log، exit 1 |
| Compose startup | **BLOCKED بسبب فشل البناء**، لم يُنفذ |
| صحة الحاويات ومهاجراتها وإعادة تشغيلها واستمرارها | **BLOCKED ضمن بوابة Compose**، لم تُستخدم صورة قديمة بديلة |
| PostgreSQL 16 المحلي المعزول | **PASS للاختبارات الأصلية والمهاجرات**؛ عيوب service/rowcount موضحة منفصلة |
| Public Binance smoke | **7 PASS**؛ metadata وOHLCV لآخر 48 ساعة/6 ساعات وrate limiter وعدم وجود مفاتيح |

الطلب الحي قراءة عامة محدودة عبر الاختبارات الاختيارية الموجودة، لا اتصال حساب تداول ولا أوامر مالية. نجاح المنصة في هذه اللحظة ليس ضمان توافر دائمًا، ولا يبرئ عيوب البيانات الحتمية المكتشفة. لم تعتمد الحزمة الافتراضية على الشبكة.

## 8. أمن المرحلة الأولى والمحاكاة

ملفات app/api وobservability وredaction لم تتغير عن خط الأساس المقبول، كما يثبت `phase1-security-diff.txt` الفارغ. اختبارات repr/safe_dump/info وIPv6 DSN وstructured/stdlib logging وbytes وexception suppression كلها نجحت ضمن الـ74، وHTTP/TCP بقي ناجحًا. لم يُثبت تسرب اعتماد اصطناعي في هذه الانحدارات.

إعدادات exchange لا تحتوي API key/secret/passphrase، والعميل الذي أنشأه التطبيق بلا اعتمادات، verbose=False وenableRateLimit=True. فحص المصدر واختبارات الطلب الحي لم ينفذا وظيفة خاصة بحساب أو أمر مالي. `/info` وفرض dry_run_only بقيا ناجحين. لكن الادعاء الأقوى بأن wrapper لا يتيح الوصول لطريقة أوامر غير صحيح بسبب P2-09؛ لا ينبغي وصف الفصل بأنه مفروض بنيويًا حتى إغلاق ذلك المسار.

## 9. ملاحظة زمنية غير حاجبة وحدود النطاق

**OBS-01 / Low، ليست سبب رفض مستقلًا:** `test_weekly_alignment_uses_utc_for_offset_aware_input` فشل لأن `is_aligned` و`floor_to_timeframe` عند `1w` يستخدمان weekday/hour المحليين دون التحويل إلى UTC (`timeframes.py:91,106`). اللحظة Monday 00:00Z نفسها بصيغة 03:00+03:00 لا تُعامل كحد أسبوعي مطابق. المسار المعتاد يحول timestamps القادمة من CCXT إلى UTC قبل هذه الدوال، والوثائق تفترض UTC؛ لذلك أُبقيت الحالة كتحسين لحافة API ولم أحول دعم timezone إضافي إلى شرط إصدار جديد. يمكن تطبيع المدخل أو رفض غير UTC صراحة.

لا تُعد الميزات المؤجلة عيوبًا: scheduler في Phase 6، HTTP market-data endpoint غير مسلّم، calendar timeframes مرفوضة عمدًا، إعادة طلب الفجوات ليست مطلوبة الآن، وعدد صفحات التاريخ محدود بالإعدادات. لم أطلب اختلاق بيانات لسد فجوة أو تصحيح شمعة مشكوك فيها. CI خارج تنفيذ هذه الجولة ولم أغير إعداداته أو أدفع الفرع. فشل Docker يمنع إثبات سلوك التطبيق الجديد داخل الصورة؛ اختبارات Windows لا تعوض ذلك.

## 10. قرار القبول والإجراءات المطلوبة

**FAIL** بسبب عيوب إلزامية قابلة لإعادة الإنتاج، وليس بسبب تعذر منصة خارجية أو ميزة مؤجلة. أولوية Claude Code:

1. أصلح P2-01 أولًا وأثبت اكتمال collect_series على PostgreSQL مع نتائج إدراج/تكرار صحيحة؛ أعد بعدها الحالات التي حجبها الفشل نفسه.
2. أصلح lock لـLinux وأعد بوابة Docker كاملة؛ pip check على Windows وحده لا يكفي.
3. أصلح نهاية pagination وإبقاء معلومات التكرار والترتيب ثم حالة PARTIAL؛ أعد الاختبارات الحتمية دون تخفيف توقعاتها.
4. عالج parsing/invalid data مع سجل محاولة مكتمل وآمن، ووحّد سياسة ExactDecimal للقيم غير المقبولة.
5. اجعل metadata upsert ذريًا، وضيّق سطح PublicExchange إلى القراءة العامة فعلًا.
6. أعد الحزمة الأصلية واختبارات QA السابقة والجديدة، مع قاعدة PostgreSQL مؤقتة ودليل البناء والتشغيل. لا تدمج المرحلة الثانية قبل جولة تحقق مستقلة جديدة.

التقرير والأدلة محفوظة؛ لم تُجر إصلاحات على تنفيذ Claude.
'''
(ROOT/'reports/QA_REPORT_PHASE2.md').write_text(report,encoding='utf-8')
print(json.dumps({'counts':counts,'executed':605,'decision':'FAIL','source_files_verified':len(manifest),'previous_qa_files_unchanged':len(preserved)}))
