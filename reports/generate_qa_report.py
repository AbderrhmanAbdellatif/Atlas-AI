import hashlib
import importlib.metadata
import json
import platform
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / 'reports'
SNAPSHOT = REPORTS / 'submitted'
SHA = 'bce7e5bdb644eaed7423b39d0e6d6dfdc3acad7b'
PY = ROOT / '.venv/Scripts/python.exe'
PREFIX = f'& "{PY.as_posix()}" -m '
COMMANDS = {
    'submitted': PREFIX + 'pytest tests --junitxml=../evidence/submitted-pytest.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/submitted-coverage.json',
    'independent': PREFIX + 'pytest ../qa_tests/test_independent.py -c pyproject.toml --junitxml=../evidence/independent.xml',
}

expected_original = {
    'test_liveness_does_not_require_the_database': 'HTTP 200 وحالة ok وبيئة test دون اعتماد فحص الحياة على قاعدة البيانات.',
    'test_liveness_returns_a_request_id_header': 'إرجاع x-request-id غير فارغ.',
    'test_liveness_echoes_a_supplied_request_id': 'إعادة trace-me كما ورد.',
    'test_readiness_ok_when_database_reachable': 'HTTP 200؛ قاعدة البيانات ok والتكاملات الاختيارية disabled.',
    'test_readiness_degrades_to_503_when_database_is_down': 'HTTP 503 وحالة degraded عند محاكاة تعطل قاعدة البيانات.',
    'test_info_reports_simulation_only_and_redacts_secrets': 'dry_run_only=true وlive_trading_supported=false؛ نجاح تحقق الحجب المحدود في الاختبار الأصلي.',
    'test_unhandled_errors_do_not_leak_internals': 'HTTP 500 برسالة عامة دون نص الاستثناء في جسم الاستجابة.',
    'test_openapi_schema_is_served': 'HTTP 200 ومخطط يتضمن health وreadiness.',
    'test_engine_is_disposed_on_shutdown': 'استدعاء dispose_engine مباشرة يصفّر المحرك؛ لا يثبت وحده إغلاق العملية.',
    'test_defaults_are_safe': 'بيئة development والمحاكاة مفعلة وTelegram وLLM غير مهيأين.',
    'test_log_level_is_normalised_and_validated': 'تطبيع debug ورفض verbose.',
    'test_non_positive_numbers_rejected': 'رفض قيمة الصفر للحقل المحدد.',
    'test_env_vars_are_read_case_insensitively': 'قراءة API_PORT=9123 وENVIRONMENT=production.',
    'test_secrets_never_appear_in_repr_or_safe_dump': 'حجب الأسرار الاصطناعية المباشرة وبيانات المستخدم في DSN.',
    'test_telegram_requires_both_token_and_chat_id': 'عدم اعتبار Telegram مهيأ إلا مع تفعيله ووجود الرمز ومعرف المحادثة.',
    'test_dry_run_only_cannot_be_disabled': 'ValidationError عند تمرير false برمجيًا.',
    'test_redact_url': 'تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.',
    'test_engine_is_lazily_created_and_reused': 'إعادة استخدام المحرك ثم التخلص منه.',
    'test_health_check_reports_ok_for_reachable_database': 'True وNone مع SQLite المتاحة.',
    'test_health_check_reports_error_for_unreachable_database': 'False ورسالة خطأ عند الاتصال بالمنفذ المحلي 1؛ لا يظهر atlas:atlas.',
    'test_system_event_roundtrip': 'حفظ الحدث وقراءة تفاصيله وطوابعه الزمنية.',
    'test_session_scope_rolls_back_on_error': 'رفض NULL الإلزامي والتراجع دون صفوف متبقية.',
    'test_naive_datetimes_are_rejected': 'رفض datetime دون منطقة زمنية.',
    'test_timestamps_come_back_utc_aware': 'تحويل 15:00+03:00 إلى 12:00Z مع حفظ اللحظة نفسها.',
    'test_events_are_json_with_expected_fields': 'حدث structlog صالح بصيغة JSON مع الحقول المطلوبة.',
    'test_sensitive_keys_are_redacted': 'حجب مفاتيح سرية مباشرة في المستوى الأعلى.',
    'test_contextvars_are_included': 'تضمين request_id من السياق.',
    'test_level_filtering_drops_debug_when_level_is_info': 'عدم تسجيل DEBUG عند INFO.',
    'test_exceptions_are_rendered_with_traceback': 'وجود traceback وValueError: boom؛ لا يختبر الحجب.',
    'test_upgrade_head_creates_the_expected_schema': 'إنشاء جدول الأحداث والأعمدة والفهارس عبر Alembic على SQLite.',
    'test_migrations_match_the_models': 'عدم وجود فروق بين المخطط المرحّل والنماذج على SQLite.',
    'test_downgrade_is_reversible': 'إزالة جدول الأحداث عند downgrade إلى base على SQLite.',
}

# Each issue maps to executable, independent reproducers; no product code is changed.
bugs = [
    dict(id='QA-001', severity='High', file='app/config/settings.py', line=117,
         title='تسريب كلمة مرور DSN عبر /info',
         tests=['test_query_password_redacted_from_info'],
         steps=['اضبط DATABASE_URL على postgresql+psycopg://atlas@localhost/atlas?password=QA_FAKE_SECRET.', 'أنشئ التطبيق واطلب GET /info؛ لا يحتاج إثبات التسريب إلى اتصال قاعدة بيانات.'],
         expected='حجب جميع أشكال بيانات الاعتماد من safe_dump وrepr والاستجابة.',
         actual='HTTP 200 يتضمن ?password=QA_FAKE_SECRET؛ الحجب يزيل userinfo فقط.',
         fix='حلّل الرابط ومعاملاته باستخدام محلل مناسب واحجب معاملات الاعتماد؛ أضف حالات query وuserinfo وrepr إلى اختبارات القبول.'),
    dict(id='QA-002', severity='Medium', file='app/database/session.py', line=86,
         title='إرجاع استثناء قاعدة البيانات الخام إلى عميل غير موثّق',
         tests=['test_database_errors_do_not_expose_invalid_dsn'],
         steps=['اضبط DSN اصطناعيًا على postgresql+psycopg://atlas:QA_FAKE_SECRET@localhost:BADPORT/atlas.', 'اطلب GET /health/ready.'],
         expected='HTTP 503 مع وصف عام آمن، دون تفاصيل التهيئة الداخلية.',
         actual="الاستجابة تتضمن ValueError: invalid literal for int() with base 10: 'BADPORT'. لا يدّعي هذا الاختبار تسريب كلمة مرور من هذا الاستثناء تحديدًا.",
         fix='أعد رمز خطأ عامًا من readiness وسجّل تفاصيل منقحة داخليًا؛ راجع أيضًا app/api/routes/health.py:57 وapp/api/app.py:39.'),
    dict(id='QA-003', severity='Medium', file='app/api/routes/health.py', line=87,
         title='مسارات API تتجاهل Settings الممررة إلى مصنع التطبيق',
         tests=['test_factory_settings_used_by_routes'],
         steps=['مرّر Settings(app_name="QA isolated app", environment="test", database_url="sqlite://") إلى create_app.', 'اطلب /info دون ترقيع get_settings.'],
         expected='استخدام إعدادات التطبيق نفسه في المسارات وبدء التشغيل.',
         actual='يسجل بدء التشغيل QA isolated app لكن /info يعيد Atlas AI من الإعدادات العامة.',
         fix='وحّد مصدر الإعدادات عبر request.app.state أو اعتماد واضح، وأزل حاجة الاختبارات إلى monkeypatch وdependency_overrides لإخفاء التباين؛ يشمل السطرين 43 و53.'),
    dict(id='QA-004', severity='High', file='app/observability.py', line=41,
         title='حجب السجلات لا يغطي البيانات المتداخلة أو نصوص الاستثناءات',
         tests=['test_nested_log_secret_redacted', 'test_exception_log_secret_redacted'],
         steps=['سجّل details={"password":"QA_FAKE_SECRET"} عبر get_logger.', 'ارفع RuntimeError("password=QA_FAKE_SECRET") ثم سجله عبر logger.exception.'],
         expected='عدم ظهور السر الاصطناعي في أي مخرج للسجل.',
         actual='السر يظهر في details وفي traceback؛ format_exc_info يعمل بعد معالج الحجب في السطر 88.',
         fix='احجب البنى المتداخلة ونقّح الاستثناءات قبل إخراجها؛ لا تعتمد على أسماء مفاتيح المستوى الأعلى وحدها. اختبر أيضًا logger.exception المستخدم في app/api/app.py:79.'),
    dict(id='QA-005', severity='Medium', file='app/observability.py', line=80,
         title='سجلات stdlib لا تمر بخط JSON الموحد',
         tests=['test_stdlib_logging_is_json_and_redacted'],
         steps=['هيّئ log_format=json مع StringIO.', 'سجّل logging.getLogger("qa.stdlib").warning("plain message").', 'حلّل السطر الناتج باستخدام json.loads.'],
         expected='حدث JSON قابل للتحليل على غرار structlog.',
         actual='الناتج plain message ثم سطر جديد؛ يفشل json.loads بـ JSONDecodeError. هذا الاختبار يثبت خلل التنسيق، ولا يثبت تسريب extra.password الذي أسقطه التنسيق.',
         fix='استخدم formatter يمرر سجلات المكتبة القياسية والخوادم عبر المعالجات والحجب نفسها.'),
    dict(id='QA-006', severity='High', file='app/database/migrations/env.py', line=27,
         title='فشل الترحيلات وتسريب DSN في الخطأ مع كلمات المرور المرمّزة',
         tests=['test_percent_encoded_database_password_migrates_offline'],
         steps=['اضبط DATABASE_URL على postgresql+psycopg://atlas:fake%40password@localhost/atlas.', 'نفّذ Alembic upgrade head في وضع sql=True أو alembic upgrade head --sql.'],
         expected='إنشاء SQL دون محاولة اتصال أو خطأ بسبب ترميز كلمة المرور.',
         actual='ValueError: invalid interpolation syntax ويظهر DSN الاصطناعي كاملًا في الاستثناء قبل الاتصال.',
         fix='تعامل مع interpolation الخاص بـ ConfigParser عند إدخال DSN، دون تغيير ترميز URL، وتجنب كشفه في رسائل الفشل؛ اختبر %40 و%25.'),
    dict(id='QA-007', severity='Low', file='app/config/settings.py', line=78,
         title='قبول منفذ API خارج النطاق',
         tests=['test_api_port_out_of_range_rejected'],
         steps=['أنشئ Settings(_env_file=None, api_port=65536).'],
         expected='ValidationError قبل تشغيل الخادم.',
         actual='يقبل نموذج الإعدادات القيمة؛ التحقق يكتفي بكونها موجبة.',
         fix='اقصر api_port على 1..65535 وأضف اختبارات حدية؛ راجع أيضًا قيود مهلة LLM.'),
    dict(id='QA-008', severity='Medium', file='app/database/models.py', line=49,
         title='عمود شدة الحدث يسمح بقيم خارج EventSeverity',
         tests=['test_audit_severity_rejects_invalid_value'],
         steps=['أنشئ مخطط SQLite مع Base.metadata.create_all في قاعدة مؤقتة.', 'أضف SystemEvent(severity="INVALID", component="qa", event_type="test", message="synthetic") ثم flush.'],
         expected='رفض القيمة خارج info وwarning وerror عند الكتابة.',
         actual='تنجح الكتابة؛ type annotation لا يفرض قيودًا على String(16).',
         fix='عرّف تحققًا صريحًا وقيد CHECK أو Enum مع ترحيل مناسب واختبارات إدخال غير صالح على PostgreSQL. هذا مطلب سلامة بيانات مستنتج من EventSeverity، وليس بند قبول صريحًا في ملف تسليم مفقود.'),
    dict(id='QA-009', severity='Low', file='app/api/app.py', line=79,
         title='استجابات 500 تفقد معرف الطلب',
         tests=['test_error_response_has_request_id'],
         steps=['اجعل check_database_connection المستخدم في مسار readiness يرفع RuntimeError اصطناعيًا.', 'اطلب المسار مع x-request-id: qa-request وبـ raise_server_exceptions=False.'],
         expected='HTTP 500 برسالة عامة وترويسة x-request-id نفسها.',
         actual='الجسم العام صحيح، لكن الترويسة غير موجودة لأن middleware يعيد رفع الاستثناء قبل إضافتها.',
         fix='أضف معرف الطلب أيضًا في معالج الاستثناء النهائي واختبر حالات 200 و503 و500.'),
    dict(id='QA-010', severity='Medium', file='Dockerfile', line=21,
         title='البناء يتجاهل ملف تثبيت إصدارات الاعتماديات',
         tests=['test_docker_uses_lockfile'],
         steps=['اقرأ COPY في Dockerfile والأمر RUN pip install --no-cache-dir .', 'قارن ذلك بوجود requirements.lock.txt ووعد reproducibility في pyproject.toml.'],
         expected='مسار البناء يعتمد الإصدارات المقفلة أو قيودًا مكافئة لها.',
         actual='لا ينسخ Dockerfile ملف lock ولا يستخدمه؛ يحل pip نطاقات pyproject.toml مجددًا. الاختبار ساكن ولا يدّعي تنفيذ Docker.',
         fix='استخدم lock/constraints في البناء والتثبيت المعتمد، وحدد آلية تحديث وفحص الاعتماديات. اختبر صورة نظيفة وقارن الإصدارات الفعلية بالملف.'),
]
bug_by_test = {name: b for b in bugs for name in b['tests']}
positive = {
    'test_environment_cannot_disable_simulation': 'رفض DRY_RUN_ONLY=false من البيئة بـ ValidationError.',
    'test_restart_preserves_committed_events': 'استمرار الحدث بعد dispose_engine وإعادة فتح قاعدة SQLite الملفية.',
    'test_production_docs_disabled': 'GET /docs يعيد 404 في production.',
    'test_no_order_routes': 'مخطط API لا يعرض إلا /health و/health/ready و/info؛ لا توجد مسارات أوامر مالية.',
}
results = []
for suite, xml_name in [('submitted', 'submitted-pytest.xml'), ('independent', 'independent.xml')]:
    for case in ET.parse(REPORTS / 'evidence' / xml_name).iter('testcase'):
        name = case.attrib['name']
        failure = case.find('failure')
        outcome = 'FAIL' if failure is not None else 'PASS'
        bug = bug_by_test.get(name)
        expectation = (bug['expected'] if bug else positive.get(name)) if suite == 'independent' else expected_original[name.split('[')[0]]
        node = (case.attrib['classname'].replace('.', '/') + '.py::' + name) if suite == 'submitted' else '../qa_tests/test_independent.py::' + name
        results.append(dict(name=name, suite=suite, command=COMMANDS[suite], reproduction_command=PREFIX + 'pytest -c pyproject.toml "' + node + '"', cwd=SNAPSHOT.as_posix(), expected=expectation, actual=bug['actual'] if bug else 'اجتاز جميع assertions في هذه الحالة؛ ' + expectation, status=outcome, duration_seconds=float(case.attrib.get('time', 0)), evidence='reports/evidence/' + xml_name, failure_evidence=(failure.attrib.get('message', '') if failure is not None else None), bug_id=bug['id'] if bug else None))

coverage = json.loads((REPORTS / 'evidence/submitted-coverage.json').read_text())['totals']
versions = {name: importlib.metadata.version(name) for name in ['pytest', 'pytest-cov', 'fastapi', 'starlette', 'pydantic', 'pydantic-settings', 'SQLAlchemy', 'alembic', 'psycopg', 'structlog', 'httpx', 'ruff']}
tracked = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', SHA], cwd=ROOT, text=True).splitlines()
manifest = []
for path in tracked:
    original = subprocess.check_output(['git', 'show', f'{SHA}:{path}'], cwd=ROOT)
    local = (SNAPSHOT / path).read_bytes()
    assert original.replace(bytes([13, 10]), bytes([10])) == local.replace(bytes([13, 10]), bytes([10])), f'Snapshot mismatch: {path}'
    manifest.append({'file': path, 'sha256': hashlib.sha256(local).hexdigest()})
(REPORTS / 'evidence/source-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
checks = [
    dict(name='Ruff', command=PREFIX+'ruff check .', status='PASS', expected='لا مخالفات lint في المصدر المقدم.', actual=(REPORTS/'evidence/submitted-ruff.log').read_text().strip(), evidence='reports/evidence/submitted-ruff.log'),
    dict(name='pip check', command=PREFIX+'pip check', status='PASS', expected='اعتماديات البيئة المركبة متوافقة.', actual=(REPORTS/'evidence/pip-check.log').read_text().strip(), evidence='reports/evidence/pip-check.log'),
    dict(name='PostgreSQL / restart / JSONB integration', command=PREFIX+'pytest -m integration --collect-only', status='BLOCKED', expected='اختبارات تكامل قابلة للتشغيل على PostgreSQL 16.', actual='no tests collected (35 deselected)؛ لا psql أو خدمة اختبار موفرة. لم ينفذ اختبار PostgreSQL.', evidence='reports/evidence/integration-collection.log'),
    dict(name='Docker Compose build and run', command='Get-Command docker,psql -ErrorAction SilentlyContinue', status='BLOCKED', expected='وجود أدوات البنية التحتية المطلوبة.', actual='لم يعثر على docker أو psql في PATH؛ لم ينفذ build أو compose up.', evidence='reports/evidence/environment.json'),
    dict(name='QA handoff', command='Get-Content docs/QA_HANDOFF.md', status='BLOCKED', expected='وجود تسليم بمعايير قبول محددة.', actual='الملف غير موجود في الشجرة المقدمة؛ استعيض عنه بـ docs/phase-1.md وdocs/architecture.md وREADME.md.', evidence='reports/evidence/source-manifest.json'),
]
environment = {'platform': platform.platform(), 'python': platform.python_version(), 'packages': versions, 'docker_on_path': False, 'psql_on_path': False, 'dotenv_exists': False, 'telegram_enabled': False, 'telegram_configured': False}
(REPORTS/'evidence/environment.json').write_text(json.dumps(environment, indent=2), encoding='utf-8')
changed = (REPORTS/'evidence/reviewed-changed-files.txt').read_text(encoding='utf-8-sig').strip()
summary = {'status': 'FAIL', 'executed_tests': len(results), 'passed_tests': sum(x['status']=='PASS' for x in results), 'failed_tests': sum(x['status']=='FAIL' for x in results), 'bugs': len(bugs), 'critical_defects': 0, 'tooling_checks_passed': 2, 'blocked_checks': 3}
data = dict(title='Atlas AI — Independent QA Report', language='ar', generated_at=datetime.now(timezone.utc).isoformat(), summary=summary, tested_version={'commit':SHA, 'initial_commit':'85d3fbfe3a1a613bf0479528e310a2fcb6395f2a', 'milestone':'Phase 1 — Foundation', 'qa_branch':'codex/qa-phase1-85d3fbf', 'snapshot':SNAPSHOT.as_posix(), 'source_manifest':'reports/evidence/source-manifest.json', 'source_archive_sha256':hashlib.sha256((REPORTS/'evidence/submitted.zip').read_bytes()).hexdigest(), 'changed_files':changed.splitlines()}, environment=environment, coverage=coverage, tests=results, checks=checks, bugs=bugs, release_gate={'approved':False, 'reason':'فشل حماية الأسرار وتكامل الإعدادات والترحيلات وإعادة إنتاج البناء؛ غياب تحقق PostgreSQL وDocker وتسليم القبول.'}, notification={'channel':'Telegram', 'configured':False, 'sent':False, 'delivery_confirmed':False, 'reason':'التكامل غير مهيأ وغير مفعل ولا يوجد تنفيذ إرسال في المرحلة الأولى.'})
(REPORTS/'QA_REPORT.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

md = ['# Atlas AI — Independent QA Report', '', '## 1. Executive Summary', '', '**Overall status: FAIL**', '',
      'المرحلة الأولى غير معتمدة للإصدار. أُعيد تنفيذ 35 اختبارًا أصليًا بنجاح، وأضيف 15 اختبار قبول مستقلًا: نجح 4 وفشل 11. الإجمالي **50 حالة اختبار فريدة: 39 PASS و11 FAIL**، تمثل **10 عيوب**: 3 High و5 Medium و2 Low؛ لا عيوب Critical مثبتة في النسخة النهائية المختبرة. لا يشمل العدد إعادة التشغيل أو فحوص الأدوات أو الاختبارات المحجوبة.', '',
      'أهم النتائج: كلمة مرور ضمن معاملات DSN تظهر في /info؛ الأسرار المتداخلة ونصوص الاستثناءات تصل إلى السجلات؛ Alembic يفشل عند كلمة مرور URL-encoded ويكشف الرابط في رسالة الخطأ. مرور الاختبارات الأصلية وتغطية الأسطر 92.95% لا يثبت سلامة هذه المسارات.', '',
      'لم أعدّل تنفيذ Claude أو أدمج كودًا. أضفت أدوات QA واختباراتها وتقاريرها فقط. Telegram غير مهيأ؛ **لم يُرسل أي إشعار**.', '',
      '## 2. Tested Version', '', f'- **Git commit SHA:** `{SHA}`.', '- **Development milestone:** Phase 1 — Foundation؛ الإصدار 0.1.0.', f'- **Execution environment:** {platform.platform()}؛ Python {platform.python_version()}؛ البيئة الموجودة `.venv`؛ قواعد SQLite مؤقتة.', '- **QA branch:** `codex/qa-phase1-85d3fbf`؛ لا commit أو merge نفذته المراجعة.', f'- **لقطة التنفيذ الثابتة:** `{SNAPSHOT.as_posix()}`.', '- **الأدلة:** `reports/evidence/submitted.zip` و`reports/evidence/source-manifest.json`؛ تحقق تطابق محتوى كل ملف متتبع في اللقطة مع Git SHA أعلاه بعد تطبيع LF/CRLF؛ يطبق git archive إعداد نهايات الأسطر المحلي.', '',
      'بدأ الفحص عند 85d3fbf. أثناء العمل ظهرت تغييرات خارج المراجعة: 3919c9d حذف scaffold القديم، وbce7e5b تجاهل reports. ثُبتت النسخة الأخيرة في أرشيف وأعيدت الاختبارات عليها؛ النتائج الأولية ليست محسوبة مرة ثانية. كان scaffold القديم يقبل بيانات حساب تداول وتعطيل sandbox؛ بعد حذفه لا أسجل ذلك كعيب مفتوح في النسخة النهائية. لا تمتد الموافقة أو النتائج إلى أي التزام لاحق.', '',
      'ملف `docs/QA_HANDOFF.md` غير موجود. استُخدمت README وdocs/phase-1.md وdocs/architecture.md لتحديد المتطلبات. لا يمكن تأكيد معايير قبول إضافية غير مرفقة. الادعاءات القديمة في وثائق المرحلة ليست أدلة تنفيذ مستقلة.', '',
      'إصدارات الأدوات الفعلية:', '', '```json', json.dumps(versions, indent=2), '```', '',
      'الملفات المتغيرة بين scaffold الأول c3993c2 والنسخة المختبرة (A إضافة، M تعديل، D حذف):', '', '```text', changed, '```', '',
      '## 3. Tests Executed', '',
      f'جميع أوامر Python أدناه تستخدم `{PY.as_posix()}`، ومجلد العمل `{SNAPSHOT.as_posix()}`. استخدمت الاختبارات أسرارًا اصطناعية فقط، ولم تتصل بحساب تداول. التنفيذ الأصلي يجرب منفذ PostgreSQL المحلي 1 كحالة فشل. فحص تسريب /info النهائي يعمل دون بدء اتصال قاعدة بيانات.', '',
      '### 3.1 أوامر المجموعات والنتائج الفعلية', '']
for suite, log, result in [('submitted','submitted-pytest.log','35 passed, 1 warning in 12.52s'), ('independent','independent.log','11 failed, 4 passed, 1 warning in 1.82s')]:
    md += ['```powershell', COMMANDS[suite], '```', '', f'النتيجة: `{result}`. الدليل: `reports/evidence/{log}` وملف JUnit المقابل. المتوقع: نجاح جميع assertions؛ خرج pytest الأصلي 0 والمستقل 1 (موثق أيضًا في independent-exit.txt).', '']
md += ['تحذير واحد من Starlette بشأن إهمال anyio.abc.BlockingPortal؛ ليس فشلًا. تغطية اختبارات المصدر: 343/369 سطرًا = 92.95%، وليست branch coverage. app/main.py لم يُنفذ بهذه المجموعة. فحص integration جمع صفر اختبارات؛ لا نعتبر ذلك نجاح تكامل.', '',
       '### 3.2 سجل كل حالة اختبار', '', 'لكل حالة يوضح السجل أمر إعادة إنتاجها، والنتيجة المتوقعة والفعلية، والحالة ودليلها. أوامر المجموعات المنفذة بالفعل موضحة أعلاه ومكررة في JSON لكل حالة؛ الأوامر الفردية أدناه أوامر إعادة إنتاج مكافئة، وليست ادعاء تشغيل منفصل إضافي.', '']
for i, test in enumerate(results, 1):
    md += [f'**T{i:02d} — `{test["name"]}` — {test["status"]}**', '',
           f'- المجموعة المنفذة: `{test["suite"]}`.', f'- أمر إعادة الإنتاج: `{test["reproduction_command"]}`.',
           f'- المتوقع: {test["expected"]}', f'- الفعلي: {test["actual"]}',
           f'- الدليل: `{test["evidence"]}`، testcase بالاسم أعلاه، المدة {test["duration_seconds"]} ثانية.' + (f'؛ مرتبط بـ {test["bug_id"]}.' if test['bug_id'] else ''), '']
md += ['### 3.3 فحوص الأدوات والتكامل والتسليم', '']
for check in checks:
    md += [f'**{check["name"]} — {check["status"]}**', '', f'- الأمر: `{check["command"]}`.', f'- المتوقع: {check["expected"]}', f'- الفعلي: {check["actual"]}', f'- الدليل: `{check["evidence"]}`.', '']
md += ['## 4. Bugs', '', 'أرقام الأسطر تخص SHA المختبر. جميع إعادة الإنتاج تستخدم بيانات اصطناعية. لإعادة أي حالة، استخدم أمرها الفردي في القسم 3 داخل مجلد اللقطة.', '']
for bug in bugs:
    md += [f'### {bug["id"]} — {bug["title"]}', '', f'- **Severity:** {bug["severity"]}.', f'- **Affected file and line:** `{bug["file"]}:{bug["line"]}`.', '- **Reproduction steps:**', '']
    md += [f'{i}. {step}' for i, step in enumerate(bug['steps'], 1)]
    md += ['', f'- **Expected behavior:** {bug["expected"]}', f'- **Actual behavior:** {bug["actual"]}', f'- **Recommended fix:** {bug["fix"]}', '- **اختبارات الإثبات:** ' + ', '.join('`'+x+'`' for x in bug['tests']) + '.', '']
md += ['## 5. Security Findings', '',
       '- **المحاكاة فقط:** بعد حذف scaffold، لا توجد في شجرة التنفيذ app أو Dockerfile مسارات لوضع أوامر أو سحب أموال، ولا حقول إعداد لمفاتيح منصات تداول. اختبار DRY_RUN_ONLY=false يرفض البدء، وفحص OpenAPI لا يظهر مسارات تداول. جرى فحص المصدر والتبعيات المباشرة؛ لم تُجرّب أي عملية مالية أو مصادقة حقيقية. هذا إثبات لنطاق الكود الحالي وليس عزلًا شبكيًا يقي من تعديل مستقبلي أو إضافة كود خبيث.',
       '- **الأسرار:** QA-001 وQA-004 وQA-006 إخفاقات مثبتة باستخدام قيم مصطنعة؛ QA-002 يكشف تفاصيل داخلية. SecretStr يحمي بعض القيم المباشرة فقط. لا تُرسل السجلات الخام إلى Telegram.',
       '- **سطح الوصول:** Compose يربط المنافذ بـ127.0.0.1 ويستخدم مستخدم atlas غير root. لكن التشغيل المحلي الافتراضي API_HOST=0.0.0.0 في settings.py:42 و.env.example يتيح الاستماع على جميع الواجهات؛ /info بلا مصادقة. أثر الوصول الخارجي يعتمد على الجدار الناري والشبكة ولم يُختبر. يُنصح بجعل التشغيل المحلي loopback افتراضيًا أو فرض حماية وصول.',
       '- **الأخطاء والتهيئة:** ترويسة request-id لا تُتحقق من طولها أو شكلها، و500 يفقدها. الإعدادات لا تتحقق مبكرًا من صيغة DSN ومدى api_port. راجع الحدود قبل نشر الخدمة.',
       '- **الاعتماديات:** pip check يثبت التوافق المثبت فقط؛ لا يمثل مسح CVE أو تحقق سلامة supply chain. ملف lock يثبت أرقام إصدارات دون hashes، والبناء الحالي يتجاهله. لم يُجر مسح ثغرات حديث عبر قاعدة خارجية ولم تثبت خلو الحزم من الثغرات.', '',
       '## 6. Architecture Findings', '',
       '- الفصل بين liveness وreadiness مناسب؛ المعاملات تتراجع عند الخطأ وUTC مطبع، والترحيل قابل للعكس على SQLite وفق التنفيذ الفعلي.',
       '- app.state.settings ومسارات get_settings والمحرك العام ليست مصدر حالة واحدًا؛ ترقيع fixture للمسارات أخفى عيب QA-003. يوصى باختبار مصنع التطبيق دون تجاوز اعتمادات الإعدادات.',
       '- check_database_connection يتحقق من SELECT 1 فقط؛ نجاح readiness لا يثبت تطبيق Alembic أو وجود جدول الأحداث. تشغيل الترحيلات يدوي في README، ويجب توثيق ترتيب النشر ومراقبة توافق المخطط.',
       '- وصف سجل الأحداث بأنه append-only يعتمد على الانضباط البرمجي؛ لا توجد حماية تعديل أو حذف على مستوى قاعدة البيانات. لا يوجد تنفيذ audit writer أو متطلبات صلاحيات منشورة في هذه المرحلة.',
       '- اختبار restart المستقل يثبت استعادة SQLite بعد التخلص من engine وإعادة إنشائه، ولا يثبت crash recovery لعملية أو إعادة تشغيل PostgreSQL. اختبار shutdown الأصلي يستدعي dispose_engine مباشرة؛ ليس اختبار إنهاء خادم كامل.',
       '- لا توجد اختبارات PostgreSQL فعلية رغم توثيق marker integration، ولا CI. وحدات البحث والمحاكاة والتقييم والتقارير حاليًا placeholders؛ لم تُختبر حسابات مالية غير منفذة.', '',
       '## 7. Untested Areas and Limitations', '',
       '- ملف التسليم ومعايير قبوله التفصيلية غائبان؛ المقارنة مبنية على الوثائق المتاحة وعلى خصائص السلامة المعلنة.',
       '- Docker وCompose وPostgreSQL 16 وPython 3.12 غير مختبرة هنا؛ لا JSONB أو timestamptz على الخادم الحقيقي، ولا انقطاع/عودة اتصال pool أو تنافس كتابات أو persistence لحاوية.',
       '- لم يُشغّل خادم uvicorn عبر TCP أو اختبار متصفح؛ API اختُبر بـTestClient. لا اختبارات تحميل أو توقف بالقوة أو فحص تعرّض فعلي من جهاز خارجي.',
       '- Backtesting وحساب الربح والرسوم والانزلاق وlook-ahead bias غير منطبقة على المرحلة الأولى: لا تنفيذ لها. لا يجوز اعتبارها ناجحة.',
       '- LLM وTelegram والجدولة وجلب السوق ومصادقة المنصات غير منفذة في النسخة النهائية؛ لم تُختبر اتصالاتها الخارجية.',
       '- reports/ متجاهل في Git وفق الالتزام الأخير، ويشمل ذلك التقرير والاختبارات المستقلة الموجودة فيه. الملفات محفوظة محليًا على فرع QA، ولم تُرفع أو تُلتزم. يجب حفظها في نظام تسليم الأدلة أو نقل اختبارات QA إلى مسار متتبع عند اعتمادها؛ لا تغيّر هذا التقرير التنفيذ الأصلي.', '',
       '## 8. Release Gate', '',
       '**FAIL — لا أعتمد المرحلة الأولى حاليًا.** تحقق جزء كبير من الأساس على SQLite، لكن متطلبات حجب الأسرار والتسجيل الموحد والإعدادات والترحيلات وقابلية تكرار البناء غير مستوفاة. لا يوجد Critical مثبت في SHA النهائي، ومع ذلك تمنع عيوب High الحالية الموافقة. اكتمال قبول Docker/PostgreSQL BLOCKED حتى توفير بيئة واختبارات، وتبقى مطابقة التسليم التفصيلية محجوبة لغياب QA_HANDOFF.md.', '',
       'شروط إعادة الفحص: معالجة العيوب العالية أولًا، اجتياز اختبارات الانحدار المستقلة، تشغيل PostgreSQL/Docker على إصدار ثابت، وتقديم تسليم يحدد معايير القبول والاستثناءات المقبولة. لا تُعامل عدم توفر البنية التحتية كنجاح.', '',
       '## 9. Required Developer Actions', '',
       '1. أنشئ docs/QA_HANDOFF.md يتضمن commit صريحًا ونطاق المرحلة ومعايير قبول وأوامر تشغيل، وسلّم نسخة ثابتة للمراجعة لتجنب تغييرات متزامنة.',
       '2. أصلح QA-001 وQA-004 وQA-006؛ أثبت حجب query credentials والبنى المتداخلة والاستثناءات، ونجاح Alembic مع %40 و%25 دون كشف الرابط.',
       '3. عالج QA-002 وQA-003 وQA-005: أخطاء readiness آمنة، إعدادات موحدة لكل تطبيق، وخط JSON موحد لمكتبات التسجيل.',
       '4. عالج QA-007 وQA-008 وQA-009: حدود منفذ صحيحة، قيم severity مقيدة مع ترحيل عند الحاجة، ومعرف طلب على استجابات الخطأ.',
       '5. أصلح QA-010 واستخدم lock في صورة بناء نظيفة؛ أضف CI للتثبيت والفحص والاختبارات، ثم وثّق الإصدارات الحقيقية الناتجة.',
       '6. أضف اختبارات PostgreSQL 16 للترحيل upgrade/check/downgrade وJSONB وUTC والتراجع وعودة الاتصال بعد restart. شغّل Docker Compose مع تحقق بقاء البيانات ومنع تعرّض المنافذ خارجيًا.',
       '7. أعد تشغيل 35 اختبارًا أصليًا و15 مستقلًا، وأرفق JUnit والسجلات وإصدارًا جديدًا للمراجعة. حافظ على إزالة scaffold الموثّق ولا تضف مفاتيح تداول أو مسارات أوامر حقيقية.',
       '8. احتفظ بالتقرير وQA_REPORT.json والأدلة رغم تجاهل reports في Git. لا تعتبر تغييرات QA إصلاحًا للكود ولا تدمجها تلقائيًا.', '',
       '**الإشعار:** لا ملف .env ولا Telegram مفعّل أو مهيأ في البيئة المفحوصة؛ app/reporting فارغ وظيفيًا. لم يُرسل إشعار، ولا يوجد ادعاء تسليم. التقرير الكامل محفوظ في reports/QA_REPORT.md والنتائج القابلة للمعالجة في reports/QA_REPORT.json.', '']
(REPORTS/'QA_REPORT.md').write_text('\n'.join(md), encoding='utf-8')
print(json.dumps(summary))
print('Source files verified:', len(manifest))
