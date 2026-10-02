import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SHA = '3c2d817de6e637cb510a6c7cefc7296154a60620'
SNAP = ROOT / 'reports/round6_snapshot'

def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)

assert git('rev-parse', 'HEAD').decode().strip() == SHA
assert not git('diff', '--name-only')
assert not git('diff', '--cached', '--name-only')
manifest = []
for name in git('ls-tree', '-r', '--name-only', SHA).decode().splitlines():
    target = SNAP / name
    if target.is_file():
        raw = target.read_bytes()
        assert raw.replace(b'\r\n', b'\n') == git('show', SHA + ':' + name).replace(b'\r\n', b'\n'), name
        manifest.append({'path': name, 'sha256': hashlib.sha256(raw).hexdigest(), 'matches_git_normalized_line_endings': True})
(OUT/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
preserved = []
for target in sorted(OUT.glob('test_*.py')):
    original = ROOT/'reports/evidence/acceptance'/target.name
    if original.exists():
        assert target.read_bytes() == original.read_bytes(), target.name
        preserved.append({'path': target.name,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'unchanged':True})
(OUT/'preserved-tests.json').write_text(json.dumps(preserved,indent=2))
cases = []
groups = []
for name in ['project','independent','live-http','boundaries','exception-contract','postgres-executed']:
    group = []
    for case in ET.parse(OUT/(name+'.xml')).getroot().iter('testcase'):
        state = 'FAIL' if case.find('failure') is not None or case.find('error') is not None else 'BLOCKED' if case.find('skipped') is not None else 'PASS'
        out_of_contract = name == 'boundaries' and case.get('name','').startswith('test_exception_traceback_remains_useful_and_redacted')
        group.append({'suite':name,'name':case.get('name'),'raw_status':state,'release_applicable':not out_of_contract,'interpretation':'Overstrict exploratory expectation: documented unsafe-text suppression is allowed' if out_of_contract else None})
    groups.append({'suite':name,'exit_code':int((OUT/(name+'.exit')).read_text(encoding='utf-8-sig').strip()),'passed':sum(c['raw_status']=='PASS' for c in group),'failed':sum(c['raw_status']=='FAIL' for c in group),'blocked':sum(c['raw_status']=='BLOCKED' for c in group)})
    cases.extend(c for c in group if not (name == 'project' and c['raw_status'] == 'BLOCKED'))
counts = {s:sum(c['raw_status']==s for c in cases) for s in ['PASS','FAIL','BLOCKED']}
assert counts == {'PASS':400,'FAIL':4,'BLOCKED':0}, counts
ci=json.loads((OUT/'ci-diagnostics.json').read_text())
data={'commit':SHA,'previous_commit':'9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4','overall':'FAIL','raw_executed':404,'raw_counts':counts,'contract_applicable_executed':402,'contract_applicable_passed':400,'contract_applicable_failed':2,'exploratory_expectations_outside_contract':2,'initial_postgres_skips_resolved':15,'docker_gates_blocked':2,'ci_gate_blocked':1,'groups':groups,'cases':cases,'ac01_original_regressions':'PASS','remaining_binary_policy':'FAIL: stdlib message and format arguments rendered before foreign_pre_chain','ci_old_run':{k:ci['old_run']['data'].get(k) for k in ['id','status','conclusion','head_sha','html_url']}}
(ROOT/'reports/QA_REPORT_ROUND6.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
report='''# Atlas AI — Round 6 Independent Acceptance

## 1. القرار التنفيذي

**القرار النهائي: FAIL. لا يُعتمد اكتمال Phase 1 حاليًا.**

أُصلح مسار AC-01 الأصلي: اختبارات `event-binary` و`field-binary` و`stdlib-extra-binary` نجحت دون تعديل، وأزيل `UnicodeDecoder` من السلسلة. لكن ضمان تنفيذ سياسة bytes قبل تحويلها إلى نص لم يكتمل في رسائل Python logging نفسها: `ProcessorFormatter` يستدعي `LogRecord.getMessage()` قبل `foreign_pre_chain`، فتظهر بيانات اعتماد اصطناعية في المخرج النهائي عند تمرير bytes كرسالة أو وسيطة `%s`. هذه حالتا فشل مؤكدتان لعيب واحد **R6-01 / High**.

أُغلق حاجز PostgreSQL: **نجحت الاختبارات الـ15 على PostgreSQL 16.10 مؤقتة مستقلة، ونجحت migrations وإعادة تشغيل الخادم والتحقق من استمرار البيانات**. Docker وCI ما زالا **BLOCKED**. تم التحقق من تشغيل GitHub القديم بوصول موثق؛ ما زال `startup_failure` دون jobs أو check runs أو تفسير تفصيلي في استجابات API. لا يُنسب السبب إلى صلاحيات أو فوترة أو YAML بالتخمين.

## 2. النسخة والاستقلالية

- **SHA المختبر:** `3c2d817de6e637cb510a6c7cefc7296154a60620`.
- **السابق:** `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4`؛ المقارنة مع `reports/QA_REPORT_ACCEPTANCE.md` وhandoff الجولة السادسة.
- **المرحلة:** Phase 1 — Foundation v0.1.0؛ الفرع `fix/phase1-qa-remediation`.
- **البيئة:** Windows 10 build 26200، Python 3.11.9، البيئة الافتراضية الموجودة، دون تثبيت أو ترقية حزم.
- نُفذت الاختبارات على لقطة `git archive` في `reports/round6_snapshot`. طابقت ملفاتها الالتزام بعد تطبيع LF/CRLF، كما يثبت `source-manifest.json`.
- بقيت ملفات التطبيق والاختبارات السابقة دون تعديل؛ `git diff` و`git diff --cached` فارغان. نسخ اختبارات QA السابقة مطابقة بايتًا للأصل بحسب `preserved-tests.json`، واختبار TCP يكتب أدلة الجولة الجديدة فقط. لم يُنفذ merge أو commit أو push في هذه الجولة.
- التغييرات التنفيذية المراجعة: إضافة `normalize_binary`، ووضع `enforce_binary_policy` قبل المعالجات المشتركة، وإزالة UnicodeDecoder، مع الحفاظ على exc_info والمفاتيح الداخلية. أضيفت 14 حالة للمشروع وسكربت تشخيص Actions. التفاصيل في `implementation.diff` و`changed-files.txt`.

جميع الأدلة المذكورة أدناه تحت `reports/evidence/round6/`، والنتائج الآلية محفوظة في `reports/QA_REPORT_ROUND6.json`.

## 3. الأعداد الفعلية والأوامر

| المجموعة | PASS | FAIL الخام | BLOCKED | exit | الدليل |
|---|---:|---:|---:|---:|---|
| المشروع الكامل | 310 | 0 | 15 | 0 | project.log/xml |
| جميع QA السابقة: 15+7+8+22+12 | 64 | 0 | 0 | 0 | independent.log/xml |
| HTTP/TCP السابقة | 5 | 0 | 0 | 0 | live-http.log/xml |
| فحص الحدود المستقل الموجه | 2 | 4 | 0 | 1 | boundaries.log/xml |
| تحقق عقد الاستثناءات بصورة منفصلة | 4 | 0 | 0 | 0 | exception-contract.log/xml |
| PostgreSQL 16.10 المنفذة لاحقًا | 15 | 0 | 0 | 0 | postgres-executed.log/xml |
| **الإجمالي الخام الفريد النهائي** | **400** | **4** | **0** | — | **404 حالات منفذة** |

**تفسير ضروري للفشل الخام:** حالتان من الأربع تكشفان R6-01. الحالتان الأخريان كانتا اختبارين استكشافيين يشترطان بقاء traceback عند احتوائه على نص حساس؛ هذا الشرط أوسع من العقد، الذي يسمح بقمع النص غير الآمن بالكامل. لم أعدّل الاختبارين أو أمسح فشلهما، ولم أعدّهما عيبًا أو شرط قبول. احتُفظ بكامل الأدلة، وأضيف تحقق مستقل يثبت بقاء traceback غير الحساس، وقمع السر في الاستثناء الحساس، ونجحت حالاته الأربع. بذلك تكون النتائج المنطبقة على العقد **402 حالة منفذة: 400 PASS و2 FAIL**، بالإضافة إلى حالتين استكشافيتين غير منطبقتين. الحالات الـ15 المتخطاة في التشغيل الأول نُفذت لاحقًا بنجاح؛ لا تبقى محجوبة ولا تُعد مرتين.

هناك **3 بوابات محجوبة: بوابتان Docker وبوابة CI**. health وrestart داخل الحاويات متضمنان في هذه البوابات ولا يُعدان ناجحين من نتائج الخادم المحلي. فحوص migrations وrestart/persistence المحلية الإضافية أوامر تحقق ناجحة مستقلة لا تدخل عدد pytest.

الأوامر التالية نُفذت من `C:/Users/ABDULRAHMAN/AiBot/reports/round6_snapshot`، باستبدال `python` بالمسار `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`:

```powershell
python -m pytest --junitxml=../evidence/round6/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/round6/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/round6/test_release_edges.py ../evidence/round6/test_additional_edges.py ../evidence/round6/test_security_review.py ../evidence/round6/test_logging_contract.py -c pyproject.toml --junitxml=../evidence/round6/independent.xml
python -m pytest ../evidence/round6/test_binary_boundaries.py -c pyproject.toml --junitxml=../evidence/round6/boundaries.xml
python -m pytest ../evidence/round6/test_live_http.py -c pyproject.toml --junitxml=../evidence/round6/live-http.xml
python -m pytest -m integration -rs --junitxml=../evidence/round6/postgres.xml
python -m ruff check .
python -m pip check
python -m pytest ../evidence/round6/test_exception_contract.py -c pyproject.toml --junitxml=../evidence/round6/exception-contract.xml
```

المتوقع نجاح الحالات وحفظ أسرار الاختبار خارج السجلات النهائية. النتائج الفعلية موثقة في جدول الأعداد، ولكل مجموعة ملف `.exit`:

- المشروع: `310 passed, 15 skipped`؛ التغطية 671/727 سطرًا، نحو 92.30%. تحذير Starlette/AnyIO معروف وليس فشلًا.
- QA السابقة: `64 passed`؛ TCP: `5 passed`؛ فحص الحدود: `4 failed, 2 passed`؛ عقد الاستثناءات: `4 passed`.
- Ruff: `All checks passed!`، exit 0؛ pip check: `No broken requirements found.`، exit 0. لا يدخلان عدد pytest.
- PostgreSQL أولًا: `15 skipped, 310 deselected`، exit 0؛ حُفظت النتيجة الأولية في postgres.log. ثم **`15 passed, 310 deselected`** على القاعدة المؤقتة، exit 0؛ النتيجة النهائية PASS بأدلة postgres-executed.log/xml.

## 4. التحقق من AC-01 والسياسة الأمنية

| المطالبة | نتيجة المراجعة المستقلة |
|---|---|
| إزالة UnicodeDecoder من السلسلة | **PASS** بفحص التغيير واختبارات ترتيب المعالجات |
| حالات AC-01 الثلاث السابقة | **PASS**؛ شُغلت اختبارات الجولة السابقة كاملة دون تعديل |
| bytes أعلى المستوى في structlog وstdlib extra | **PASS** للحالات المختبرة |
| nested bytes وbytearray وmemoryview والأنواع غير المعروفة | **PASS** ضمن الاختبارات السابقة واختبارات المشروع |
| bytes في bind وcontextvars | **PASS** في الاختبارين الموجهين؛ لم تظهر العلامة الاصطناعية |
| منع أي تحويل قبل السياسة في stdlib message/args | **FAIL**؛ R6-01 |
| سلامة الاستثناءات ووظيفة traceback | **PASS** ضمن العقد: traceback غير الحساس محفوظ في القناتين؛ الاستثناء الحساس لا يكشف السر، وقد يُقمع النص بالكامل |
| RF-01 وRF-02 وR-01 السابقة | **PASS** ضمن جميع حالات QA المعاد تنفيذها |

التحسين يعالج السبب الأصلي فعليًا ولا يضيف نمطًا خاصًا بالسر الاصطناعي. غير أن اعتبار `enforce_binary_policy` أول معالج لا يغطي مرحلة إعداد LogRecord السابقة لسلسلة المعالجات. استُخدم المصدر المحلي الفعلي لـstructlog، وحُفظ `ProcessorFormatter.format` في `processor-formatter-source.txt`: يبدأ تحويل الرسالة عند `record.getMessage()` قبل الحلقة التي تستدعي `foreign_pre_chain`.

اختباراتنا تمرر bytes نفسها، لا str فُك عمدًا عند موقع الاستدعاء. لذلك لا يتعلق الفشل بحد اكتشاف الأسرار العشوائية في النص الحر الموثق في handoff؛ التحويل هنا يحدث داخل مسار التسجيل الذي يفترض أن يطبق سياسة binary. جميع القيم اصطناعية، ولم يُثبت تسرب اعتماد فعلي أو مسار تداول حي.

## 5. العيب المتبقي R6-01

- **Severity: High.** اكتمال AC-01 عبر Python logging غير متحقق.
- **الموقع:** `app/observability.py:183`، إعداد `ProcessorFormatter(foreign_pre_chain=...)`؛ السياسة عند `app/observability.py:137` تبدأ بعد تحويل stdlib للرسالة.
- **إعادة الإنتاج:** الاختبار المستقل `test_binary_before_message_rendering` في `test_binary_boundaries.py`؛ الحالتان `stdlib-message` و`stdlib-argument` فشلتا في المجموعة المنفذة. لإعادتهما فقط من مجلد اللقطة:

```powershell
C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe -m pytest ../evidence/round6/test_binary_boundaries.py -c pyproject.toml -k test_binary_before_message_rendering -vv
```

خطوات الاختبار: تهيئة JSON logging إلى StringIO، إنشاء `value = b"QA_ROUND6_SYNTHETIC_CREDENTIAL"` ثم تنفيذ أحد الاستدعاءين:

```python
logging.getLogger("qa.round6").warning(value)
logging.getLogger("qa.round6").warning("payload=%s", value)
```

**المتوقع:** وصف bytes مثل `<bytes len=N>` وعدم ظهور المحتوى في السطر النهائي.

**الفعلي:** يظهر `"event": "b'QA_ROUND6_SYNTHETIC_CREDENTIAL'"` أو `"event": "payload=b'QA_ROUND6_SYNTHETIC_CREDENTIAL'"`. دليل قابل لإعادة الإنتاج في `boundaries.log/xml`، وليس استنتاجًا من مراجعة الكود فقط.

**التوصية للمطور:** طبّق سياسة bytes على msg/args في نقطة تسبق `LogRecord.getMessage()` في مسار stdlib، مع حماية exc_info والحفاظ على الرسائل العادية وتنسيقها، ثم أعد الحالتين وجميع اختبارات الانحدار. لا يكفي تغيير ترتيب foreign_pre_chain وحده. لم أطبق تصحيحًا على التنفيذ.

## 6. PostgreSQL وDocker والمهاجرات

أُجري فحص محلي مستقل بالسكربت:

```powershell
.venv/Scripts/python.exe reports/evidence/round6/check_environment_ci.py
```

الأدلة: `environment.json` و`environment-ci.log` و`environment-ci-retry.log`.

- لا `docker` أو `docker-compose` أو `podman` أو `psql` أو `pg_ctl` على PATH.
- المسار المعتاد لـDocker Desktop غير موجود، ولا مجلد PostgreSQL المعتاد تحت Program Files.
- استعلام خدمات docker/postgres لم يرجع خدمات؛ `wsl --list --quiet` أعاد قائمة فارغة.
- `ATLAS_TEST_DATABASE_URL` لم يكن مضبوطًا في البيئة الأصلية. أثناء المراجعة ظهر تثبيت محمول في `C:/Users/ABDULRAHMAN/pgtools/pgsql` خارج PATH، وملف غير متتبع `scripts/local_postgres.py` أُنشئ خارج عمل QA. لم أعدله أو أشغله، ولم أستخدم قاعدته. أثبت `postgres.exe --version` أن النسخة **16.10**.
- أنشأ سكربت QA `run_disposable_postgres.py` مجلدًا جديدًا تحت TEMP ومنفذ loopback متاحًا، ودورًا `qa_round6` وقاعدة `atlas_round6_test` ومصادقة SCRAM بقيمة اصطناعية. شُغل pytest وAlembic على هذه القاعدة وحدها؛ ثم أُدخل سجل SystemEvent، وأُعيد تشغيل خادم PostgreSQL فعلًا، وتحقق من بقاء السجل. أُوقف الخادم المملوك للاختبار وحُذف ملف كلمة المرور المؤقت؛ بقي مجلد البيانات المؤقت للدليل دون لمس قواعد المستخدم.
- الأمر المنفذ من جذر المستودع: `.venv/Scripts/python.exe reports/evidence/round6/run_disposable_postgres.py`. جميع الأوامر الدقيقة ومساراتها والمنفذ الفعلي وexit codes محفوظة في `postgres-disposable.json`، والسكربت يضبط متغيري DATABASE_URL وATLAS_TEST_DATABASE_URL محليًا لعملياته الفرعية فقط. `server_stopped=true` موثق بعد الانتهاء.

| البند | النتيجة |
|---|---|
| اختبارات PostgreSQL الـ15 | **PASS: 15 passed** على PostgreSQL 16.10 |
| migration upgrade/check/downgrade ثم upgrade مجددًا على PostgreSQL | **PASS**؛ pg-upgrade/check/downgrade/upgrade-again.log، جميع exit codes صفر |
| Docker image build | **BLOCKED**؛ لم يبدأ أمر Docker لغياب runtime |
| Compose startup وcontainer health | **BLOCKED** |
| restart/persistence لخادم PostgreSQL المحلي الحقيقي | **PASS**؛ pg-restart.log وpg-persistence-insert/verify.log |
| restart/persistence داخل الحاويات | **BLOCKED**؛ لا Docker runtime |
| migrations على SQLite مؤقتة | **PASS** ضمن TCP؛ سجلات http-migration-upgrade/check/downgrade محفوظة |
| health/readiness/info عبر TCP وإعادة تشغيل عملية التطبيق | **PASS** ضمن الحالات الخمس؛ tcp-server.log وtcp-server-restarted.log |

استُخدمت SQLite مؤقتة في الاختبارات العامة وPostgreSQL مستقلة في جولة التكامل اللاحقة. نجحت حالات JSONB وtimestamptz وقيود الخادم وrollback وpool recovery والعزل ضمن الاختبارات الـ15. لا تمثل هذه النتائج إثباتًا للبناء أو الشبكة أو التخزين داخل Docker. لم أشغل migrations مدمرة على أي قاعدة مستخدم.

## 7. GitHub Actions — تشخيص موثق

- التشغيل المطلوب: https://github.com/AbderrhmanAbdellatif/Atlas-AI/actions/runs/35492602927
- **head_sha:** `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4`؛ هو التشغيل القديم، وليس دليلًا على تنفيذ اختبارات الالتزام الجديد.
- **الحالة الحالية المؤكدة:** `completed / startup_failure`، **صفر jobs وصفر check runs**.
- استخدمت المصادقة المحلية المصرح بها دون عرض رمزها أو حفظه. نجحت طلبات run/jobs/permissions/workflows/check-suite/check-runs برمز **HTTP 200**. Actions مفعّل و`allowed_actions=all`، وقائمة workflows المعادة فارغة.
- الاستعلام عن runs على SHA الجديد أعاد قائمة فارغة؛ لا يوجد تشغيل مثبت لهذا الالتزام في الاستجابة. لم أرفع الالتزام أو أغير إعدادات المستودع في هذه الجولة.
- حصل خطأ DNS عابر في أول طلب run؛ حُفظ في `ci-first-attempt.json`، ثم نجحت إعادة القراءة. لا علاقة مثبتة بين ذلك وسبب startup_failure في GitHub.
- **المعلومة الناقصة تحديدًا:** رسالة سبب startup_failure التفصيلية من GitHub. الـAPI المسموح به يعيد حالة عامة فقط، ومع عدم وجود check runs لا توجد معرّفات يمكن استخدامها لجلب annotations. لا يوجد دليل على نقص صلاحيات قراءة هذه endpoints؛ طلب token إضافي لن يكون مبررًا بهذه النتائج.
- الأدلة الكاملة في `ci-diagnostics.json`. لا أستنتج سببًا من غياب workflow على main أو من وجود الملف على فرع التطوير؛ لا يُثبت أي منهما سبب فشل push.

ملاحظة تشخيصية منفصلة: `scripts/diagnose_actions.py` يبني مسار `/check-runs/{run_id}/annotations` باستخدام معرف **workflow run** مباشرة. المعرفان ليسا النوع نفسه؛ يلزم اكتشاف check-run IDs من check suite/jobs أولًا. استخدم فحص QA التسلسل الصحيح. هذه ملاحظة على أداة التشخيص، وليست تفسيرًا مثبتًا لتعطل GitHub أو شرط قبول أمني إضافيًا.

## 8. الحدود والتوصية النهائية

- لا تعديل للاختبارات السابقة أو تنفيذ Claude، ولا دمج للفرع. احتُفظ حتى بإخفاقات الاختبارات الاستكشافية غير المنطبقة وبيّن سبب استبعادها من عيوب المنتج.
- لم تُضاف مطالبة بكشف سر غير موسوم يُرسل عمدًا كـstr. ولم تُرفع حدود CVE أو hash pinning أو AST الديناميكي إلى شروط قبول جديدة.
- اختبارات وضع المحاكاة ورفض تعطيل dry_run_only بقيت ناجحة ضمن الحزمة السابقة؛ العمل الحالي لا يضيف تنفيذ أوامر مالية.
- Docker/Linux/Python 3.12 وبيانات الاستمرار داخل الحاويات ما زالت غير متحققة. PostgreSQL 16 المحلي أصبح متحققًا. وجود workflow لا يعوض نتائج التنفيذ.

**التوصية:** عدم اعتماد Phase 1 الآن بسبب R6-01 المؤكد، مع إبقاء Docker وCI محجوبين. المطلوب إصلاح نقطة دخول stdlib msg/args، وإعادة الاختبارات دون إضعافها، ثم إكمال بناء Docker وCompose وcontainer health/restart/persistence أو تشغيل CI ناجح على SHA المصحح. أُنجز تحقق PostgreSQL 16 والمهاجرات والاستمرار المحلي في هذه الجولة. بعد إغلاق العيب الأمني وحده ستبقى النتيجة BLOCKED حتى إتمام بوابات البنية التحتية المتبقية.
'''
(ROOT/'reports/QA_REPORT_ROUND6.md').write_text(report,encoding='utf-8')
print(json.dumps({'raw_counts':counts,'source_files_verified':len(manifest),'preserved_test_files':len(preserved),'report':str(ROOT/'reports/QA_REPORT_ROUND6.md')}))
