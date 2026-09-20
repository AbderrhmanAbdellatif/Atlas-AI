import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SHA = '9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4'
PREVIOUS = '485ff259f0ebff3485a6fea45e55cd16b8b667d8'
SNAPSHOT = ROOT / 'reports/acceptance_snapshot'

def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)

assert git('rev-parse', 'HEAD').decode().strip() == SHA
assert not git('diff', '--name-only')
assert not git('diff', '--cached', '--name-only')
manifest = []
for path in git('ls-tree', '-r', '--name-only', SHA).decode().splitlines():
    target = SNAPSHOT / path
    if target.is_file():
        original = git('show', SHA + ':' + path)
        actual = target.read_bytes()
        assert actual.replace(b'\r\n', b'\n') == original.replace(b'\r\n', b'\n'), path
        manifest.append({'path': path, 'sha256': hashlib.sha256(actual).hexdigest(), 'git_match_after_line_ending_normalization': True})
(OUT / 'source-manifest.json').write_text(json.dumps(manifest, indent=2))
preserved = []
for name in ['test_release_edges.py', 'test_additional_edges.py', 'test_security_review.py', 'test_live_http.py']:
    old = ROOT / 'reports/evidence/release_final' / name
    copy = OUT / name
    assert old.read_bytes() == copy.read_bytes(), name
    preserved.append({'file': name, 'sha256': hashlib.sha256(copy.read_bytes()).hexdigest(), 'byte_identical': True})
(OUT / 'preserved-test-hashes.json').write_text(json.dumps(preserved, indent=2))

cases = []
groups = []
for name in ['project', 'independent', 'live-http', 'contract']:
    group = []
    for case in ET.parse(OUT / (name + '.xml')).getroot().iter('testcase'):
        status = 'FAIL' if case.find('failure') is not None or case.find('error') is not None else 'BLOCKED' if case.find('skipped') is not None else 'PASS'
        item = {'suite': name, 'name': case.attrib['name'], 'classname': case.get('classname'), 'status': status}
        group.append(item)
    cases.extend(group)
    groups.append({'name': name, 'passed': sum(c['status'] == 'PASS' for c in group), 'failed': sum(c['status'] == 'FAIL' for c in group), 'blocked': sum(c['status'] == 'BLOCKED' for c in group), 'exit_code': int((OUT / (name + '.exit')).read_text(encoding='utf-8-sig').strip())})
counts = {s: sum(c['status'] == s for c in cases) for s in ['PASS', 'FAIL', 'BLOCKED']}
assert counts == {'PASS': 362, 'FAIL': 3, 'BLOCKED': 15}, counts
coverage = json.loads((OUT / 'coverage.json').read_text())['totals']
result = {'commit': SHA, 'previous_commit': PREVIOUS, 'overall': 'FAIL', 'executed': 365, 'counts': counts, 'additional_docker_gates_blocked': 2,
          'RF-01': 'PASS', 'RF-02_original_nested_bytes': 'PASS', 'new_findings': [{'id': 'AC-01', 'severity': 'High', 'status': 'FAIL', 'file': 'app/observability.py', 'line': 111, 'description': 'UnicodeDecoder exposes top-level bytes before opaque binary normalization; three final-output regressions fail.'}],
          'groups': groups, 'cases': cases, 'coverage': coverage, 'ci': json.loads((OUT / 'ci-status.json').read_text()),
          'tool_checks': {name: int((OUT / (name + '.exit')).read_text(encoding='utf-8-sig').strip()) for name in ['ruff', 'pip-check', 'docker-pip-command', 'postgres-local']}}
(ROOT / 'reports/QA_REPORT_ACCEPTANCE.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')

report = '''# Atlas AI — Independent Security & Infrastructure Acceptance

## 1. القرار التنفيذي

**Overall: FAIL — لا يمكن اعتماد Phase 1 رسميًا أو إعلان جاهزيتها للانتقال إلى Phase 2.**

أعيد تنفيذ جميع اختبارات QA السابقة دون تغيير: أُصلحت الحالات الخمس التي فشلت سابقًا في RF-01 وRF-02. لكن الاختبارات المستقلة الإضافية أثبتت أن محتوى bytes في المستوى الأعلى يصل إلى السجل النهائي عبر ثلاث قنوات. هذا يخالف الوعد الصريح في `docs/QA_HANDOFF.md` §3.2 بأن bytes لا تُفك إلى نص ولا يُسجل محتواها؛ ليس اشتراطًا جديدًا لكشف كلمات سر عشوائية في نص حر.

**365 حالة آلية منفذة: 362 PASS و3 FAIL. هناك 15 حالة PostgreSQL محجوبة، وبوابتان محجوبتان لـDocker؛ المجموع المحجوب 17 عند إدراج البوابات.** الحالات الثلاث تمثل عيبًا واحدًا High (AC-01). لم يُثبت عيب Critical أو تسرب بيانات اعتماد حقيقية. استُخدمت بيانات اصطناعية فقط.

## 2. النسخة والبيئة وحفظ الأدلة

- **Git SHA:** `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4`.
- **المقارنة:** `485ff259f0ebff3485a6fea45e55cd16b8b667d8` وتقرير `reports/QA_REPORT_RELEASE_FINAL.md`.
- **المرحلة:** Phase 1 — Foundation v0.1.0؛ الفرع `fix/phase1-qa-remediation`.
- **البيئة:** Windows 10 build 26200، Python 3.11.9، pytest 8.4.2، Ruff 0.16.8، pip 26.2.1؛ تفاصيل الحزم في `environment.json`.
- اختُبر مصدر مجمد بواسطة `git archive` في `reports/acceptance_snapshot`، وتأكد تطابق الملفات مع Git بعد تطبيع LF/CRLF في `source-manifest.json`. لم تُثبت حزم أو تُعدّل ملفات التطبيق أو الاختبارات الأصلية.
- التغييرات المعمارية الأساسية: `app/redaction.py` و`app/observability.py` و`app/errors.py`؛ إضافة `tests/unit/test_serialization_safety.py` وتحديث handoff. القائمة الكاملة، بما فيها الأدلة السابقة، محفوظة في `changed-files.txt` و`implementation.diff`.
- الاختبارات المنسوخة مطابقة بايتًا للأصل؛ `preserved-test-hashes.json` يوثق ذلك. نُسخ اختبار TCP ليكتب أدلة جديدة دون الكتابة فوق السجلات القديمة. الاختبارات الإضافية معزولة في مجلد QA وليست تعديلًا للتنفيذ.
- بقي `git diff` و`git diff --cached` فارغين، ولم ينفذ commit أو merge. لبدء CI رُفع الالتزام الموجود نفسه إلى فرع التطوير الموجود، دون force push: `git push origin 9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4:refs/heads/fix/phase1-qa-remediation`؛ نجح الرفع من `e87d760` إلى `9e3165d`.

كل أسماء ملفات الأدلة أدناه تقع تحت `reports/evidence/acceptance/` ما لم يذكر غير ذلك. المصدر المؤرشف محفوظ في `source.zip` والنتائج القابلة للمعالجة آليًا في `reports/QA_REPORT_ACCEPTANCE.json`.

## 3. الاختبارات والنتائج الفعلية

| المجموعة | منفذ | PASS | FAIL | BLOCKED | exit code | الدليل |
|---|---:|---:|---:|---:|---:|---|
| جميع اختبارات المشروع | 296 | 296 | 0 | 15 | 0 | project.log / project.xml |
| QA السابقة: 15 + 7 + 8 + 22 | 52 | 52 | 0 | 0 | 0 | independent.log / independent.xml |
| HTTP/TCP عبر عملية uvicorn حقيقية | 5 | 5 | 0 | 0 | 0 | live-http.log / live-http.xml |
| عقد التسجيل المستقل الإضافي | 12 | 9 | 3 | 0 | 1 | contract.log / contract.xml |
| **الحالات الآلية الفريدة** | **365** | **362** | **3** | **15** | — | — |
| Docker build / Compose startup | 0 | 0 | 0 | 2 | غير متاح | docker-availability.json |

إجمالي الحالات الآلية المحددة 380 = 365 منفذة + 15 محجوبة. تشغيل PostgreSQL المنفصل تخطى الحالات الـ15 نفسها، فلا تُعد مرتين. Ruff وpip والفحوص الثابتة ليست حالات pytest ولا تدخل الأعداد أعلاه. خروج pytest الخاص بـPostgreSQL برمز 0 مع `15 skipped` **ليس PASS**.

الأوامر التالية نُفذت من `C:/Users/ABDULRAHMAN/AiBot/reports/acceptance_snapshot` باستخدام `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe` بدل `python`:

```powershell
python -m pytest --junitxml=../evidence/acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/acceptance/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/acceptance/test_release_edges.py ../evidence/acceptance/test_additional_edges.py ../evidence/acceptance/test_security_review.py -c pyproject.toml --junitxml=../evidence/acceptance/independent.xml
python -m pytest ../evidence/acceptance/test_live_http.py -c pyproject.toml --junitxml=../evidence/acceptance/live-http.xml
python -m pytest ../evidence/acceptance/test_logging_contract.py -c pyproject.toml --junitxml=../evidence/acceptance/contract.xml
python -m pytest -m integration -rs --junitxml=../evidence/acceptance/postgres-local.xml
python -m ruff check .
python -m pip check
python -m pip install --no-cache-dir -r requirements.lock.txt --dry-run --no-index
```

المتوقع لكل مجموعة تنفيذ الحالات دون فشل؛ والمتوقع لفحص PostgreSQL تنفيذها ضد قاعدة مؤقتة بدل تخطيها. الأدلة الفعلية:

- المشروع: `296 passed, 15 skipped, 1 warning`؛ تغطية 651/706 سطرًا، نحو 92.21%. تحذير Starlette/AnyIO متعلق بواجهة deprecated ولا يمثل فشلًا.
- QA السابقة: `52 passed`؛ HTTP/TCP: `5 passed`؛ الحواف الجديدة: `3 failed, 9 passed`.
- Ruff: `All checks passed!`، exit 0؛ pip check: `No broken requirements found.`، exit 0.
- أمر pip الخاص بتثبيت Dockerfile في وضع dry-run: exit 0، محفوظ في `docker-pip-command.log`. هذا يثبت قبول الوسائط في البيئة المثبتة، ولا يثبت نجاح بناء صورة نظيفة.
- مقارنة الحزم المثبتة مع lock: صفر اختلاف؛ `lock-installed-comparison.json`. لا يعادل ذلك تحقق تنزيل نظيف أو سلامة سلسلة التوريد.
- PostgreSQL: `15 skipped, 296 deselected` بسبب غياب `ATLAS_TEST_DATABASE_URL`؛ الأدلة `postgres-local.log/xml`.
- سجلات أوامر Alembic التي يستدعيها اختبار TCP: `http-migration-upgrade.log` و`http-migration-check.log` و`http-migration-downgrade.log`. التشغيل على SQLite مؤقتة فقط. اختبارات المشروع وTCP أثبتت health وreadiness و/info وإعادة تشغيل العملية ورفض تعطيل وضع المحاكاة؛ السجلات `tcp-server.log` و`tcp-server-restarted.log` و`dry-run-only-startup.log`.

## 4. RF-01 وRF-02 ومراجعة المعمارية

| البند | النتيجة والأدلة |
|---|---|
| RF-01: IPv6 في DSN مضمن | **PASS**؛ الحالات الأربع الأصلية عبر event وfield وstdlib وexception نجحت داخل independent.xml. يدعم محلل المضيف الآن IPv6 المحاط بالأقواس، ويستخدم الكاشف `_SUSPECT_AUTHORITY` بناءً منفصلًا عن regex الاستبدال. اختبارات المشروع تتحقق من استقلال الكاشف. |
| RF-02: bytes متداخلة أثناء JSON rendering | **PASS للحالة الأصلية**؛ `test_nested_serialized_bytes_are_safe_after_json_rendering` نجح دون تعديل، وكذلك اختبارات التداخل والأنواع المختلطة. لا يعني ذلك اكتمال سياسة bytes بجميع المستويات؛ AC-01 أدناه. |
| R-01/F-02 السابقة | الحالات الست السابقة للـrepr وJSON escaped وDSN في logs/exceptions نجحت ضمن مجموعة QA الأصلية. |
| Structured / Python dict repr / JSON-escaped / Bearer / exceptions | المخرجات النهائية للحالات السابقة نجحت، لا الاكتفاء باختبار دالة الحجب وحدها. |
| أنواع غير مدعومة | كائن يحتوي repr الخاص به على DSN، وآخر يرمي عند استدعاء repr: نجحت القنوات الثلاث لكل منهما؛ تُصدر أوصاف الأنواع دون استدعاء repr الخطر. |
| nested fields | نجحت القنوات الثلاث للحقل المختلط المحتوي على bytearray وmemoryview وكائن غير معروف، مع بقاء السياق غير الحساس. |
| مصدر أخطاء DB | اختبار استثناء يرفض استدعاء `__str__` نجح؛ تُستخدم رموز ثابتة بدل قراءة رسالة driver. |

فصل `to_safe_json_value` وتطبيع الأنواع قبل renderer مع fallback وصفي يعالج السبب الذي سمح لـrepr بإضافة نص بعد الحجب. قائمة `SAFE_DIAGNOSTIC_FIELDS` واختبارات AST تحسن ضبط مصادر التشخيص. لكن `UnicodeDecoder` ما زال يعمل **قبل** هذا التطبيع؛ لذلك يصل bytes في المستوى الأعلى إلى مرحلة الحجب وقد صار str بالفعل. هذه فجوة في ترتيب المعالجات، رغم سلامة حالة bytes المتداخلة المحددة.

التقييم يحترم حدود §3.4: لم أعتبر عدم اكتشاف سر عشوائي قُدم عمدًا كـstr عيبًا جديدًا. النتيجة هنا خاصة بمدخل bytes الذي تعهد §3.2 بإخفائه دون فك محتواه. لم أثبت أن مسارات التطبيق الحالية تسجل كلمة سر حقيقية بهذه الصورة؛ التعرض مثبت في واجهة التسجيل المشتركة وبقيم اصطناعية، وهو إخفاق في ضمانها الموثق.

## 5. العيب الجديد AC-01

- **Severity: High.** الملف `app/observability.py:111`، ضمن `shared_processors`؛ المرجع التعاقدي `docs/QA_HANDOFF.md:79`.
- **الوصف:** `UnicodeDecoder()` يفك bytes الموجودة مباشرة في event dictionary قبل أن تختزلها سياسة الأنواع إلى `<bytes len=N>`، فتُطبع بيانات الاعتماد الاصطناعية في السجل النهائي.
- **إعادة الإنتاج:** من مجلد اللقطة، نفذ الأمر التالي دون تغيير أي اختبار:

```powershell
C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe -m pytest ../evidence/acceptance/test_logging_contract.py -c pyproject.toml -k binary -vv
```

هذا أمر إعادة إنتاج مستخرج من المجموعة المنفذة كاملة أعلاه؛ نتيجة الحالات المعنية في `contract.xml`:

```text
FAIL test_supported_serialization_contract[event-binary]
FAIL test_supported_serialization_contract[field-binary]
FAIL test_supported_serialization_contract[stdlib-extra-binary]
```

الاختبار يضبط JSON logging على StringIO، ثم يمرر `b"QA_ACCEPTANCE_FAKE_CREDENTIAL"` كرسالة structlog أو حقل details أو `logging.warning(..., extra={"details": value})`، ويتحقق من السطر النهائي وعدم وجود العلامة الاصطناعية.

- **المتوقع:** وصف bytes دون محتواها، JSON صالح، وعدم ظهور العلامة في أي قناة.
- **الفعلي:** ظهر مثلًا `"details": "QA_ACCEPTANCE_FAKE_CREDENTIAL"` في stdlib النهائي؛ وتكرر التعرض في قناتي structlog. المخرج الكامل والتتبع في `contract.log`.
- **التصحيح المقترح للمطور:** اجعل سياسة اختزال bytes تسبق أي فك تلقائي لمحتواها، وراجع ترتيب المعالجات المشتركة في structlog وstdlib. حافظ على اختبارات RF السابقة وأضف الحالات الثلاث إلى الحزمة الدائمة. لا يُعالج الأمر بإضافة نمط خاص بالعلامة الاصطناعية أو بإضعاف تأكيدات الاختبار.

## 6. GitHub Actions وDocker وPostgreSQL

فُحص `.github/workflows/ci.yml`؛ يتضمن PostgreSQL 16 على خدمة مؤقتة، migration upgrade/check/downgrade، بناء الصورة وفحص تبعياتها، Compose وhealth/readiness وإعادة تشغيل وحفظ بيانات، ثم teardown. الملف لم يتغير بين الالتزامين. لم أستخدم قاعدة إنتاج أو أنفذ اختبارات مدمرة على قاعدة موجودة.

وُجد وصول Git موثق إلى المستودع، واستُخدم لرفع SHA المقدم نفسه وتشغيل حدث push. بيانات المصادقة بقيت في الذاكرة ولم تُدرج في الأدلة.

- **Run URL:** https://github.com/AbderrhmanAbdellatif/Atlas-AI/actions/runs/35492602927
- **head_sha:** `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4`، مطابق تمامًا للنسخة المحلية المختبرة.
- **النتيجة الفعلية:** `status=completed`, `conclusion=startup_failure`؛ **صفر jobs، صفر check runs، صفر artifacts**.
- GitHub Actions مفعّل حسب API، لكن الاستجابات لم تقدم رسالة تفسر سبب startup_failure. حدث تعذر DNS مؤقت أثناء طلب التشخيص ثم نجح الطلب اللاحق؛ ليس دليلًا على سبب فشل تشغيل GitHub نفسه. لم أنسب الفشل إلى YAML أو صلاحيات أو فوترة دون دليل.
- الأدلة: `ci-status.json` و`ci-run-35492602927.json` و`ci-jobs-35492602927.json` و`ci-artifacts-35492602927.json` و`ci-startup-diagnostics.json`، مع سكربتات probe/status/diagnostics القابلة لإعادة الاستخدام.

| تحقق البنية التحتية | الحالة |
|---|---|
| PostgreSQL 16 واختبارات التكامل الـ15 | **BLOCKED**؛ غير مهيأ محليًا ولم تبدأ jobs في CI |
| migrations على PostgreSQL | **BLOCKED**؛ migrations المحلية على SQLite لا تعوضها |
| Docker image build | **BLOCKED**؛ docker غير موجود على PATH ولا CI job منفذة |
| Compose startup وcontainer health | **BLOCKED** للأسباب نفسها |
| restart/persistence داخل الحاويات | **BLOCKED**؛ نجاح إعادة تشغيل العملية المحلية لا يثبت بقاء بيانات PostgreSQL بعد إعادة تشغيل الحاويات |

أوامر Docker المطلوبة حاول فحص التوفر تنفيذها: `docker compose build` و`docker compose up -d`، وانتهت بـFileNotFoundError قبل بدء عملية؛ لا يوجد exit code لعملية Docker لم تنشأ. لا تُعد وجود workflow أو نتيجة startup_failure إثباتًا لنجاح أو فشل التطبيق داخل الحاويات.

## 7. المحاكاة والمخاطر والحدود

- اختبارات فرض `dry_run_only` ورفض إعداد live وتحقق /info نجحت. فحص المصدر والتبعيات لم يجد مسار إرسال أوامر مالية حقيقية أو موصلًا لحساب تداول موثق؛ نتائج البحث في `simulation-scan.log`. لا ادعاء بإجراء تداول فعلي للتحقق.
- F-01 (عدم كشف DSN عبر info/repr/safe_dump) وF-03 (استقلال محرك كل تطبيق) ضمن QA السابقة نجحا. وسيطات pip صالحة في الفحص المحلي؛ بناء Docker نفسه محجوب.
- القيود الموثقة مثل heuristic free-text، وعدم تثبيت صور Docker بالـdigest أو lock بالـhash، وغياب فحص CVE، وكون فحص AST لا يغطي الإنشاء الديناميكي، تبقى مخاطر منفصلة وليست متطلبات قبول جديدة أُضيفت هنا.
- Python 3.12/Linux، JSONB وtimestamptz وقيود PostgreSQL واستعادة pool وtransaction isolation، وقابلية بناء صورة جديدة واستمرار بيانات الحاويات غير متحققة. لا يُستنتج نجاحها من SQLite أو عدد اختبارات الوحدة.
- Telegram غير مفعّل وغير مهيأ حسب الإعدادات؛ حُفظ التقرير محليًا **ولم يُرسل إشعار**.

## 8. قرار القبول وإجراءات المطور

**Phase 1 غير مقبولة رسميًا حاليًا.** السبب القابل لإعادة الإنتاج هو AC-01 المخالف لسياسة bytes المعلنة، لذا القرار FAIL رغم نجاح RF-01 وحالة RF-02 الأصلية. توجد أيضًا بوابات بنية تحتية واجبة لم تُتحقق. إذا أصلح AC-01 وبقيت هذه البوابات غير منفذة فسيصبح القرار BLOCKED، وليس PASS.

المطلوب من Claude Code:

1. إصلاح ترتيب معالجات bytes، وتشغيل الحالات الثلاث الفاشلة ثم جميع اختبارات QA السابقة دون تعديل تأكيداتها.
2. معالجة سبب GitHub startup_failure اعتمادًا على رسالة GitHub التفصيلية عند توفرها، دون اعتبار غياب jobs نجاحًا؛ حفظ تشغيل جديد على SHA المصحح.
3. إكمال PostgreSQL 16 وmigrations وDocker build/Compose/health/restart/persistence على قواعد وخدمات مؤقتة، وإرفاق نتائج التنفيذ الفعلية والأدلة.

توقفت المراجعة عند تسليم النتائج؛ لم أصلح تنفيذ Claude أو أدمج الفرع.
'''
(ROOT / 'reports/QA_REPORT_ACCEPTANCE.md').write_text(report, encoding='utf-8')
print(json.dumps({'counts': counts, 'source_files_verified': len(manifest), 'coverage': coverage['percent_covered'], 'report': str(ROOT / 'reports/QA_REPORT_ACCEPTANCE.md')}))
