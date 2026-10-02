# Atlas AI — Independent QA Report

## 1. Executive Summary

**Overall status: FAIL**

المرحلة الأولى غير معتمدة للإصدار. أُعيد تنفيذ 35 اختبارًا أصليًا بنجاح، وأضيف 15 اختبار قبول مستقلًا: نجح 4 وفشل 11. الإجمالي **50 حالة اختبار فريدة: 39 PASS و11 FAIL**، تمثل **10 عيوب**: 3 High و5 Medium و2 Low؛ لا عيوب Critical مثبتة في النسخة النهائية المختبرة. لا يشمل العدد إعادة التشغيل أو فحوص الأدوات أو الاختبارات المحجوبة.

أهم النتائج: كلمة مرور ضمن معاملات DSN تظهر في /info؛ الأسرار المتداخلة ونصوص الاستثناءات تصل إلى السجلات؛ Alembic يفشل عند كلمة مرور URL-encoded ويكشف الرابط في رسالة الخطأ. مرور الاختبارات الأصلية وتغطية الأسطر 92.95% لا يثبت سلامة هذه المسارات.

لم أعدّل تنفيذ Claude أو أدمج كودًا. أضفت أدوات QA واختباراتها وتقاريرها فقط. Telegram غير مهيأ؛ **لم يُرسل أي إشعار**.

## 2. Tested Version

- **Git commit SHA:** `bce7e5bdb644eaed7423b39d0e6d6dfdc3acad7b`.
- **Development milestone:** Phase 1 — Foundation؛ الإصدار 0.1.0.
- **Execution environment:** Windows-10-10.0.26200-SP0؛ Python 3.11.9؛ البيئة الموجودة `.venv`؛ قواعد SQLite مؤقتة.
- **QA branch:** `codex/qa-phase1-85d3fbf`؛ لا commit أو merge نفذته المراجعة.
- **لقطة التنفيذ الثابتة:** `C:/Users/ABDULRAHMAN/AiBot/reports/submitted`.
- **الأدلة:** `reports/evidence/submitted.zip` و`reports/evidence/source-manifest.json`؛ تحقق تطابق محتوى كل ملف متتبع في اللقطة مع Git SHA أعلاه بعد تطبيع LF/CRLF؛ يطبق git archive إعداد نهايات الأسطر المحلي.

بدأ الفحص عند 85d3fbf. أثناء العمل ظهرت تغييرات خارج المراجعة: 3919c9d حذف scaffold القديم، وbce7e5b تجاهل reports. ثُبتت النسخة الأخيرة في أرشيف وأعيدت الاختبارات عليها؛ النتائج الأولية ليست محسوبة مرة ثانية. كان scaffold القديم يقبل بيانات حساب تداول وتعطيل sandbox؛ بعد حذفه لا أسجل ذلك كعيب مفتوح في النسخة النهائية. لا تمتد الموافقة أو النتائج إلى أي التزام لاحق.

ملف `docs/QA_HANDOFF.md` غير موجود. استُخدمت README وdocs/phase-1.md وdocs/architecture.md لتحديد المتطلبات. لا يمكن تأكيد معايير قبول إضافية غير مرفقة. الادعاءات القديمة في وثائق المرحلة ليست أدلة تنفيذ مستقلة.

إصدارات الأدوات الفعلية:

```json
{
  "pytest": "8.4.2",
  "pytest-cov": "7.1.0",
  "fastapi": "0.115.14",
  "starlette": "0.46.2",
  "pydantic": "2.13.5",
  "pydantic-settings": "2.15.0",
  "SQLAlchemy": "2.0.54",
  "alembic": "1.20.0",
  "psycopg": "3.3.6",
  "structlog": "25.5.0",
  "httpx": "0.28.1",
  "ruff": "0.16.8"
}
```

الملفات المتغيرة بين scaffold الأول c3993c2 والنسخة المختبرة (A إضافة، M تعديل، D حذف):

```text
A	.dockerignore
M	.env.example
M	.gitignore
A	Dockerfile
A	README.md
D	aibot/exchange.py
D	aibot/market_data.py
A	alembic.ini
A	app/__init__.py
R100	aibot/__init__.py	app/api/__init__.py
A	app/api/app.py
A	app/api/routes/__init__.py
A	app/api/routes/health.py
A	app/browser/__init__.py
A	app/collectors/__init__.py
A	app/config/__init__.py
A	app/config/settings.py
A	app/database/__init__.py
A	app/database/base.py
A	app/database/migrations/README
A	app/database/migrations/env.py
A	app/database/migrations/script.py.mako
A	app/database/migrations/versions/1087bf9d32ee_phase1_system_events_audit_table.py
A	app/database/models.py
A	app/database/session.py
A	app/evaluation/__init__.py
A	app/main.py
A	app/observability.py
A	app/reporting/__init__.py
A	app/research/__init__.py
A	app/scheduler/__init__.py
A	app/strategies/__init__.py
A	docker-compose.yml
A	docs/architecture.md
A	docs/phase-1.md
D	main.py
A	pyproject.toml
A	requirements.lock.txt
D	requirements.txt
A	scripts/dev.sh
A	tests/__init__.py
A	tests/conftest.py
A	tests/integration/__init__.py
A	tests/unit/__init__.py
A	tests/unit/test_api_health.py
A	tests/unit/test_config.py
A	tests/unit/test_database.py
A	tests/unit/test_logging.py
A	tests/unit/test_migrations.py
```

## 3. Tests Executed

جميع أوامر Python أدناه تستخدم `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`، ومجلد العمل `C:/Users/ABDULRAHMAN/AiBot/reports/submitted`. استخدمت الاختبارات أسرارًا اصطناعية فقط، ولم تتصل بحساب تداول. التنفيذ الأصلي يجرب منفذ PostgreSQL المحلي 1 كحالة فشل. فحص تسريب /info النهائي يعمل دون بدء اتصال قاعدة بيانات.

### 3.1 أوامر المجموعات والنتائج الفعلية

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest tests --junitxml=../evidence/submitted-pytest.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/submitted-coverage.json
```

النتيجة: `35 passed, 1 warning in 12.52s`. الدليل: `reports/evidence/submitted-pytest.log` وملف JUnit المقابل. المتوقع: نجاح جميع assertions؛ خرج pytest الأصلي 0 والمستقل 1 (موثق أيضًا في independent-exit.txt).

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest ../qa_tests/test_independent.py -c pyproject.toml --junitxml=../evidence/independent.xml
```

النتيجة: `11 failed, 4 passed, 1 warning in 1.82s`. الدليل: `reports/evidence/independent.log` وملف JUnit المقابل. المتوقع: نجاح جميع assertions؛ خرج pytest الأصلي 0 والمستقل 1 (موثق أيضًا في independent-exit.txt).

تحذير واحد من Starlette بشأن إهمال anyio.abc.BlockingPortal؛ ليس فشلًا. تغطية اختبارات المصدر: 343/369 سطرًا = 92.95%، وليست branch coverage. app/main.py لم يُنفذ بهذه المجموعة. فحص integration جمع صفر اختبارات؛ لا نعتبر ذلك نجاح تكامل.

### 3.2 سجل كل حالة اختبار

لكل حالة يوضح السجل أمر إعادة إنتاجها، والنتيجة المتوقعة والفعلية، والحالة ودليلها. أوامر المجموعات المنفذة بالفعل موضحة أعلاه ومكررة في JSON لكل حالة؛ الأوامر الفردية أدناه أوامر إعادة إنتاج مكافئة، وليست ادعاء تشغيل منفصل إضافي.

**T01 — `test_liveness_does_not_require_the_database` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_liveness_does_not_require_the_database"`.
- المتوقع: HTTP 200 وحالة ok وبيئة test دون اعتماد فحص الحياة على قاعدة البيانات.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ HTTP 200 وحالة ok وبيئة test دون اعتماد فحص الحياة على قاعدة البيانات.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.129 ثانية.

**T02 — `test_liveness_returns_a_request_id_header` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_liveness_returns_a_request_id_header"`.
- المتوقع: إرجاع x-request-id غير فارغ.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ إرجاع x-request-id غير فارغ.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.058 ثانية.

**T03 — `test_liveness_echoes_a_supplied_request_id` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_liveness_echoes_a_supplied_request_id"`.
- المتوقع: إعادة trace-me كما ورد.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ إعادة trace-me كما ورد.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.057 ثانية.

**T04 — `test_readiness_ok_when_database_reachable` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_readiness_ok_when_database_reachable"`.
- المتوقع: HTTP 200؛ قاعدة البيانات ok والتكاملات الاختيارية disabled.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ HTTP 200؛ قاعدة البيانات ok والتكاملات الاختيارية disabled.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.063 ثانية.

**T05 — `test_readiness_degrades_to_503_when_database_is_down` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_readiness_degrades_to_503_when_database_is_down"`.
- المتوقع: HTTP 503 وحالة degraded عند محاكاة تعطل قاعدة البيانات.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ HTTP 503 وحالة degraded عند محاكاة تعطل قاعدة البيانات.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.066 ثانية.

**T06 — `test_info_reports_simulation_only_and_redacts_secrets` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_info_reports_simulation_only_and_redacts_secrets"`.
- المتوقع: dry_run_only=true وlive_trading_supported=false؛ نجاح تحقق الحجب المحدود في الاختبار الأصلي.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ dry_run_only=true وlive_trading_supported=false؛ نجاح تحقق الحجب المحدود في الاختبار الأصلي.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.068 ثانية.

**T07 — `test_unhandled_errors_do_not_leak_internals` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_unhandled_errors_do_not_leak_internals"`.
- المتوقع: HTTP 500 برسالة عامة دون نص الاستثناء في جسم الاستجابة.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ HTTP 500 برسالة عامة دون نص الاستثناء في جسم الاستجابة.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.078 ثانية.

**T08 — `test_openapi_schema_is_served` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_openapi_schema_is_served"`.
- المتوقع: HTTP 200 ومخطط يتضمن health وreadiness.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ HTTP 200 ومخطط يتضمن health وreadiness.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.09 ثانية.

**T09 — `test_engine_is_disposed_on_shutdown` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_api_health.py::test_engine_is_disposed_on_shutdown"`.
- المتوقع: استدعاء dispose_engine مباشرة يصفّر المحرك؛ لا يثبت وحده إغلاق العملية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ استدعاء dispose_engine مباشرة يصفّر المحرك؛ لا يثبت وحده إغلاق العملية.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.061 ثانية.

**T10 — `test_defaults_are_safe` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_defaults_are_safe"`.
- المتوقع: بيئة development والمحاكاة مفعلة وTelegram وLLM غير مهيأين.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ بيئة development والمحاكاة مفعلة وTelegram وLLM غير مهيأين.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.009 ثانية.

**T11 — `test_log_level_is_normalised_and_validated` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_log_level_is_normalised_and_validated"`.
- المتوقع: تطبيع debug ورفض verbose.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تطبيع debug ورفض verbose.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.013 ثانية.

**T12 — `test_non_positive_numbers_rejected[api_port]` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_non_positive_numbers_rejected[api_port]"`.
- المتوقع: رفض قيمة الصفر للحقل المحدد.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ رفض قيمة الصفر للحقل المحدد.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.005 ثانية.

**T13 — `test_non_positive_numbers_rejected[database_pool_size]` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_non_positive_numbers_rejected[database_pool_size]"`.
- المتوقع: رفض قيمة الصفر للحقل المحدد.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ رفض قيمة الصفر للحقل المحدد.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.004 ثانية.

**T14 — `test_env_vars_are_read_case_insensitively` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_env_vars_are_read_case_insensitively"`.
- المتوقع: قراءة API_PORT=9123 وENVIRONMENT=production.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ قراءة API_PORT=9123 وENVIRONMENT=production.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.004 ثانية.

**T15 — `test_secrets_never_appear_in_repr_or_safe_dump` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_secrets_never_appear_in_repr_or_safe_dump"`.
- المتوقع: حجب الأسرار الاصطناعية المباشرة وبيانات المستخدم في DSN.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ حجب الأسرار الاصطناعية المباشرة وبيانات المستخدم في DSN.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.005 ثانية.

**T16 — `test_telegram_requires_both_token_and_chat_id` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_telegram_requires_both_token_and_chat_id"`.
- المتوقع: عدم اعتبار Telegram مهيأ إلا مع تفعيله ووجود الرمز ومعرف المحادثة.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ عدم اعتبار Telegram مهيأ إلا مع تفعيله ووجود الرمز ومعرف المحادثة.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.011 ثانية.

**T17 — `test_dry_run_only_cannot_be_disabled` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_dry_run_only_cannot_be_disabled"`.
- المتوقع: ValidationError عند تمرير false برمجيًا.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ ValidationError عند تمرير false برمجيًا.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.004 ثانية.

**T18 — `test_redact_url[postgresql+psycopg://u:p@host:5432/db-postgresql+psycopg://***:***@host:5432/db]` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_redact_url[postgresql+psycopg://u:p@host:5432/db-postgresql+psycopg://***:***@host:5432/db]"`.
- المتوقع: تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.001 ثانية.

**T19 — `test_redact_url[sqlite+pysqlite:///./local.sqlite3-sqlite+pysqlite:///./local.sqlite3]` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_redact_url[sqlite+pysqlite:///./local.sqlite3-sqlite+pysqlite:///./local.sqlite3]"`.
- المتوقع: تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.001 ثانية.

**T20 — `test_redact_url[not-a-url-not-a-url]` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_config.py::test_redact_url[not-a-url-not-a-url]"`.
- المتوقع: تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تطابق حجب userinfo أو إبقاء الرابط غير المحتوي عليه كما تحدد حالة الاختبار؛ لا يشمل query password.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.001 ثانية.

**T21 — `test_engine_is_lazily_created_and_reused` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_engine_is_lazily_created_and_reused"`.
- المتوقع: إعادة استخدام المحرك ثم التخلص منه.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ إعادة استخدام المحرك ثم التخلص منه.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.013 ثانية.

**T22 — `test_health_check_reports_ok_for_reachable_database` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_health_check_reports_ok_for_reachable_database"`.
- المتوقع: True وNone مع SQLite المتاحة.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ True وNone مع SQLite المتاحة.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.012 ثانية.

**T23 — `test_health_check_reports_error_for_unreachable_database` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_health_check_reports_error_for_unreachable_database"`.
- المتوقع: False ورسالة خطأ عند الاتصال بالمنفذ المحلي 1؛ لا يظهر atlas:atlas.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ False ورسالة خطأ عند الاتصال بالمنفذ المحلي 1؛ لا يظهر atlas:atlas.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 10.251 ثانية.

**T24 — `test_system_event_roundtrip` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_system_event_roundtrip"`.
- المتوقع: حفظ الحدث وقراءة تفاصيله وطوابعه الزمنية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ حفظ الحدث وقراءة تفاصيله وطوابعه الزمنية.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.067 ثانية.

**T25 — `test_session_scope_rolls_back_on_error` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_session_scope_rolls_back_on_error"`.
- المتوقع: رفض NULL الإلزامي والتراجع دون صفوف متبقية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ رفض NULL الإلزامي والتراجع دون صفوف متبقية.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.052 ثانية.

**T26 — `test_naive_datetimes_are_rejected` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_naive_datetimes_are_rejected"`.
- المتوقع: رفض datetime دون منطقة زمنية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ رفض datetime دون منطقة زمنية.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.047 ثانية.

**T27 — `test_timestamps_come_back_utc_aware` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_database.py::test_timestamps_come_back_utc_aware"`.
- المتوقع: تحويل 15:00+03:00 إلى 12:00Z مع حفظ اللحظة نفسها.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تحويل 15:00+03:00 إلى 12:00Z مع حفظ اللحظة نفسها.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.049 ثانية.

**T28 — `test_events_are_json_with_expected_fields` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_logging.py::test_events_are_json_with_expected_fields"`.
- المتوقع: حدث structlog صالح بصيغة JSON مع الحقول المطلوبة.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ حدث structlog صالح بصيغة JSON مع الحقول المطلوبة.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.006 ثانية.

**T29 — `test_sensitive_keys_are_redacted` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_logging.py::test_sensitive_keys_are_redacted"`.
- المتوقع: حجب مفاتيح سرية مباشرة في المستوى الأعلى.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ حجب مفاتيح سرية مباشرة في المستوى الأعلى.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.005 ثانية.

**T30 — `test_contextvars_are_included` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_logging.py::test_contextvars_are_included"`.
- المتوقع: تضمين request_id من السياق.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ تضمين request_id من السياق.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.005 ثانية.

**T31 — `test_level_filtering_drops_debug_when_level_is_info` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_logging.py::test_level_filtering_drops_debug_when_level_is_info"`.
- المتوقع: عدم تسجيل DEBUG عند INFO.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ عدم تسجيل DEBUG عند INFO.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.005 ثانية.

**T32 — `test_exceptions_are_rendered_with_traceback` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_logging.py::test_exceptions_are_rendered_with_traceback"`.
- المتوقع: وجود traceback وValueError: boom؛ لا يختبر الحجب.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ وجود traceback وValueError: boom؛ لا يختبر الحجب.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.006 ثانية.

**T33 — `test_upgrade_head_creates_the_expected_schema` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_migrations.py::test_upgrade_head_creates_the_expected_schema"`.
- المتوقع: إنشاء جدول الأحداث والأعمدة والفهارس عبر Alembic على SQLite.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ إنشاء جدول الأحداث والأعمدة والفهارس عبر Alembic على SQLite.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.091 ثانية.

**T34 — `test_migrations_match_the_models` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_migrations.py::test_migrations_match_the_models"`.
- المتوقع: عدم وجود فروق بين المخطط المرحّل والنماذج على SQLite.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ عدم وجود فروق بين المخطط المرحّل والنماذج على SQLite.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.081 ثانية.

**T35 — `test_downgrade_is_reversible` — PASS**

- المجموعة المنفذة: `submitted`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "tests/unit/test_migrations.py::test_downgrade_is_reversible"`.
- المتوقع: إزالة جدول الأحداث عند downgrade إلى base على SQLite.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ إزالة جدول الأحداث عند downgrade إلى base على SQLite.
- الدليل: `reports/evidence/submitted-pytest.xml`، testcase بالاسم أعلاه، المدة 0.099 ثانية.

**T36 — `test_query_password_redacted_from_info` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_query_password_redacted_from_info"`.
- المتوقع: حجب جميع أشكال بيانات الاعتماد من safe_dump وrepr والاستجابة.
- الفعلي: HTTP 200 يتضمن ?password=QA_FAKE_SECRET؛ الحجب يزيل userinfo فقط.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.015 ثانية.؛ مرتبط بـ QA-001.

**T37 — `test_database_errors_do_not_expose_invalid_dsn` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_database_errors_do_not_expose_invalid_dsn"`.
- المتوقع: HTTP 503 مع وصف عام آمن، دون تفاصيل التهيئة الداخلية.
- الفعلي: الاستجابة تتضمن ValueError: invalid literal for int() with base 10: 'BADPORT'. لا يدّعي هذا الاختبار تسريب كلمة مرور من هذا الاستثناء تحديدًا.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.015 ثانية.؛ مرتبط بـ QA-002.

**T38 — `test_factory_settings_used_by_routes` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_factory_settings_used_by_routes"`.
- المتوقع: استخدام إعدادات التطبيق نفسه في المسارات وبدء التشغيل.
- الفعلي: يسجل بدء التشغيل QA isolated app لكن /info يعيد Atlas AI من الإعدادات العامة.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.039 ثانية.؛ مرتبط بـ QA-003.

**T39 — `test_nested_log_secret_redacted` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_nested_log_secret_redacted"`.
- المتوقع: عدم ظهور السر الاصطناعي في أي مخرج للسجل.
- الفعلي: السر يظهر في details وفي traceback؛ format_exc_info يعمل بعد معالج الحجب في السطر 88.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.004 ثانية.؛ مرتبط بـ QA-004.

**T40 — `test_exception_log_secret_redacted` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_exception_log_secret_redacted"`.
- المتوقع: عدم ظهور السر الاصطناعي في أي مخرج للسجل.
- الفعلي: السر يظهر في details وفي traceback؛ format_exc_info يعمل بعد معالج الحجب في السطر 88.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.003 ثانية.؛ مرتبط بـ QA-004.

**T41 — `test_stdlib_logging_is_json_and_redacted` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_stdlib_logging_is_json_and_redacted"`.
- المتوقع: حدث JSON قابل للتحليل على غرار structlog.
- الفعلي: الناتج plain message ثم سطر جديد؛ يفشل json.loads بـ JSONDecodeError. هذا الاختبار يثبت خلل التنسيق، ولا يثبت تسريب extra.password الذي أسقطه التنسيق.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.002 ثانية.؛ مرتبط بـ QA-005.

**T42 — `test_percent_encoded_database_password_migrates_offline` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_percent_encoded_database_password_migrates_offline"`.
- المتوقع: إنشاء SQL دون محاولة اتصال أو خطأ بسبب ترميز كلمة المرور.
- الفعلي: ValueError: invalid interpolation syntax ويظهر DSN الاصطناعي كاملًا في الاستثناء قبل الاتصال.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.014 ثانية.؛ مرتبط بـ QA-006.

**T43 — `test_api_port_out_of_range_rejected` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_api_port_out_of_range_rejected"`.
- المتوقع: ValidationError قبل تشغيل الخادم.
- الفعلي: يقبل نموذج الإعدادات القيمة؛ التحقق يكتفي بكونها موجبة.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.002 ثانية.؛ مرتبط بـ QA-007.

**T44 — `test_audit_severity_rejects_invalid_value` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_audit_severity_rejects_invalid_value"`.
- المتوقع: رفض القيمة خارج info وwarning وerror عند الكتابة.
- الفعلي: تنجح الكتابة؛ type annotation لا يفرض قيودًا على String(16).
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.04 ثانية.؛ مرتبط بـ QA-008.

**T45 — `test_error_response_has_request_id` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_error_response_has_request_id"`.
- المتوقع: HTTP 500 برسالة عامة وترويسة x-request-id نفسها.
- الفعلي: الجسم العام صحيح، لكن الترويسة غير موجودة لأن middleware يعيد رفع الاستثناء قبل إضافتها.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.016 ثانية.؛ مرتبط بـ QA-009.

**T46 — `test_environment_cannot_disable_simulation` — PASS**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_environment_cannot_disable_simulation"`.
- المتوقع: رفض DRY_RUN_ONLY=false من البيئة بـ ValidationError.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ رفض DRY_RUN_ONLY=false من البيئة بـ ValidationError.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.002 ثانية.

**T47 — `test_restart_preserves_committed_events` — PASS**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_restart_preserves_committed_events"`.
- المتوقع: استمرار الحدث بعد dispose_engine وإعادة فتح قاعدة SQLite الملفية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ استمرار الحدث بعد dispose_engine وإعادة فتح قاعدة SQLite الملفية.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.039 ثانية.

**T48 — `test_production_docs_disabled` — PASS**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_production_docs_disabled"`.
- المتوقع: GET /docs يعيد 404 في production.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ GET /docs يعيد 404 في production.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.009 ثانية.

**T49 — `test_no_order_routes` — PASS**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_no_order_routes"`.
- المتوقع: مخطط API لا يعرض إلا /health و/health/ready و/info؛ لا توجد مسارات أوامر مالية.
- الفعلي: اجتاز جميع assertions في هذه الحالة؛ مخطط API لا يعرض إلا /health و/health/ready و/info؛ لا توجد مسارات أوامر مالية.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.014 ثانية.

**T50 — `test_docker_uses_lockfile` — FAIL**

- المجموعة المنفذة: `independent`.
- أمر إعادة الإنتاج: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -c pyproject.toml "../qa_tests/test_independent.py::test_docker_uses_lockfile"`.
- المتوقع: مسار البناء يعتمد الإصدارات المقفلة أو قيودًا مكافئة لها.
- الفعلي: لا ينسخ Dockerfile ملف lock ولا يستخدمه؛ يحل pip نطاقات pyproject.toml مجددًا. الاختبار ساكن ولا يدّعي تنفيذ Docker.
- الدليل: `reports/evidence/independent.xml`، testcase بالاسم أعلاه، المدة 0.001 ثانية.؛ مرتبط بـ QA-010.

### 3.3 فحوص الأدوات والتكامل والتسليم

**Ruff — PASS**

- الأمر: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m ruff check .`.
- المتوقع: لا مخالفات lint في المصدر المقدم.
- الفعلي: All checks passed!
- الدليل: `reports/evidence/submitted-ruff.log`.

**pip check — PASS**

- الأمر: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pip check`.
- المتوقع: اعتماديات البيئة المركبة متوافقة.
- الفعلي: No broken requirements found.
- الدليل: `reports/evidence/pip-check.log`.

**PostgreSQL / restart / JSONB integration — BLOCKED**

- الأمر: `& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -m integration --collect-only`.
- المتوقع: اختبارات تكامل قابلة للتشغيل على PostgreSQL 16.
- الفعلي: no tests collected (35 deselected)؛ لا psql أو خدمة اختبار موفرة. لم ينفذ اختبار PostgreSQL.
- الدليل: `reports/evidence/integration-collection.log`.

**Docker Compose build and run — BLOCKED**

- الأمر: `Get-Command docker,psql -ErrorAction SilentlyContinue`.
- المتوقع: وجود أدوات البنية التحتية المطلوبة.
- الفعلي: لم يعثر على docker أو psql في PATH؛ لم ينفذ build أو compose up.
- الدليل: `reports/evidence/environment.json`.

**QA handoff — BLOCKED**

- الأمر: `Get-Content docs/QA_HANDOFF.md`.
- المتوقع: وجود تسليم بمعايير قبول محددة.
- الفعلي: الملف غير موجود في الشجرة المقدمة؛ استعيض عنه بـ docs/phase-1.md وdocs/architecture.md وREADME.md.
- الدليل: `reports/evidence/source-manifest.json`.

## 4. Bugs

أرقام الأسطر تخص SHA المختبر. جميع إعادة الإنتاج تستخدم بيانات اصطناعية. لإعادة أي حالة، استخدم أمرها الفردي في القسم 3 داخل مجلد اللقطة.

### QA-001 — تسريب كلمة مرور DSN عبر /info

- **Severity:** High.
- **Affected file and line:** `app/config/settings.py:117`.
- **Reproduction steps:**

1. اضبط DATABASE_URL على postgresql+psycopg://atlas@localhost/atlas?password=QA_FAKE_SECRET.
2. أنشئ التطبيق واطلب GET /info؛ لا يحتاج إثبات التسريب إلى اتصال قاعدة بيانات.

- **Expected behavior:** حجب جميع أشكال بيانات الاعتماد من safe_dump وrepr والاستجابة.
- **Actual behavior:** HTTP 200 يتضمن ?password=QA_FAKE_SECRET؛ الحجب يزيل userinfo فقط.
- **Recommended fix:** حلّل الرابط ومعاملاته باستخدام محلل مناسب واحجب معاملات الاعتماد؛ أضف حالات query وuserinfo وrepr إلى اختبارات القبول.
- **اختبارات الإثبات:** `test_query_password_redacted_from_info`.

### QA-002 — إرجاع استثناء قاعدة البيانات الخام إلى عميل غير موثّق

- **Severity:** Medium.
- **Affected file and line:** `app/database/session.py:86`.
- **Reproduction steps:**

1. اضبط DSN اصطناعيًا على postgresql+psycopg://atlas:QA_FAKE_SECRET@localhost:BADPORT/atlas.
2. اطلب GET /health/ready.

- **Expected behavior:** HTTP 503 مع وصف عام آمن، دون تفاصيل التهيئة الداخلية.
- **Actual behavior:** الاستجابة تتضمن ValueError: invalid literal for int() with base 10: 'BADPORT'. لا يدّعي هذا الاختبار تسريب كلمة مرور من هذا الاستثناء تحديدًا.
- **Recommended fix:** أعد رمز خطأ عامًا من readiness وسجّل تفاصيل منقحة داخليًا؛ راجع أيضًا app/api/routes/health.py:57 وapp/api/app.py:39.
- **اختبارات الإثبات:** `test_database_errors_do_not_expose_invalid_dsn`.

### QA-003 — مسارات API تتجاهل Settings الممررة إلى مصنع التطبيق

- **Severity:** Medium.
- **Affected file and line:** `app/api/routes/health.py:87`.
- **Reproduction steps:**

1. مرّر Settings(app_name="QA isolated app", environment="test", database_url="sqlite://") إلى create_app.
2. اطلب /info دون ترقيع get_settings.

- **Expected behavior:** استخدام إعدادات التطبيق نفسه في المسارات وبدء التشغيل.
- **Actual behavior:** يسجل بدء التشغيل QA isolated app لكن /info يعيد Atlas AI من الإعدادات العامة.
- **Recommended fix:** وحّد مصدر الإعدادات عبر request.app.state أو اعتماد واضح، وأزل حاجة الاختبارات إلى monkeypatch وdependency_overrides لإخفاء التباين؛ يشمل السطرين 43 و53.
- **اختبارات الإثبات:** `test_factory_settings_used_by_routes`.

### QA-004 — حجب السجلات لا يغطي البيانات المتداخلة أو نصوص الاستثناءات

- **Severity:** High.
- **Affected file and line:** `app/observability.py:41`.
- **Reproduction steps:**

1. سجّل details={"password":"QA_FAKE_SECRET"} عبر get_logger.
2. ارفع RuntimeError("password=QA_FAKE_SECRET") ثم سجله عبر logger.exception.

- **Expected behavior:** عدم ظهور السر الاصطناعي في أي مخرج للسجل.
- **Actual behavior:** السر يظهر في details وفي traceback؛ format_exc_info يعمل بعد معالج الحجب في السطر 88.
- **Recommended fix:** احجب البنى المتداخلة ونقّح الاستثناءات قبل إخراجها؛ لا تعتمد على أسماء مفاتيح المستوى الأعلى وحدها. اختبر أيضًا logger.exception المستخدم في app/api/app.py:79.
- **اختبارات الإثبات:** `test_nested_log_secret_redacted`, `test_exception_log_secret_redacted`.

### QA-005 — سجلات stdlib لا تمر بخط JSON الموحد

- **Severity:** Medium.
- **Affected file and line:** `app/observability.py:80`.
- **Reproduction steps:**

1. هيّئ log_format=json مع StringIO.
2. سجّل logging.getLogger("qa.stdlib").warning("plain message").
3. حلّل السطر الناتج باستخدام json.loads.

- **Expected behavior:** حدث JSON قابل للتحليل على غرار structlog.
- **Actual behavior:** الناتج plain message ثم سطر جديد؛ يفشل json.loads بـ JSONDecodeError. هذا الاختبار يثبت خلل التنسيق، ولا يثبت تسريب extra.password الذي أسقطه التنسيق.
- **Recommended fix:** استخدم formatter يمرر سجلات المكتبة القياسية والخوادم عبر المعالجات والحجب نفسها.
- **اختبارات الإثبات:** `test_stdlib_logging_is_json_and_redacted`.

### QA-006 — فشل الترحيلات وتسريب DSN في الخطأ مع كلمات المرور المرمّزة

- **Severity:** High.
- **Affected file and line:** `app/database/migrations/env.py:27`.
- **Reproduction steps:**

1. اضبط DATABASE_URL على postgresql+psycopg://atlas:fake%40password@localhost/atlas.
2. نفّذ Alembic upgrade head في وضع sql=True أو alembic upgrade head --sql.

- **Expected behavior:** إنشاء SQL دون محاولة اتصال أو خطأ بسبب ترميز كلمة المرور.
- **Actual behavior:** ValueError: invalid interpolation syntax ويظهر DSN الاصطناعي كاملًا في الاستثناء قبل الاتصال.
- **Recommended fix:** تعامل مع interpolation الخاص بـ ConfigParser عند إدخال DSN، دون تغيير ترميز URL، وتجنب كشفه في رسائل الفشل؛ اختبر %40 و%25.
- **اختبارات الإثبات:** `test_percent_encoded_database_password_migrates_offline`.

### QA-007 — قبول منفذ API خارج النطاق

- **Severity:** Low.
- **Affected file and line:** `app/config/settings.py:78`.
- **Reproduction steps:**

1. أنشئ Settings(_env_file=None, api_port=65536).

- **Expected behavior:** ValidationError قبل تشغيل الخادم.
- **Actual behavior:** يقبل نموذج الإعدادات القيمة؛ التحقق يكتفي بكونها موجبة.
- **Recommended fix:** اقصر api_port على 1..65535 وأضف اختبارات حدية؛ راجع أيضًا قيود مهلة LLM.
- **اختبارات الإثبات:** `test_api_port_out_of_range_rejected`.

### QA-008 — عمود شدة الحدث يسمح بقيم خارج EventSeverity

- **Severity:** Medium.
- **Affected file and line:** `app/database/models.py:49`.
- **Reproduction steps:**

1. أنشئ مخطط SQLite مع Base.metadata.create_all في قاعدة مؤقتة.
2. أضف SystemEvent(severity="INVALID", component="qa", event_type="test", message="synthetic") ثم flush.

- **Expected behavior:** رفض القيمة خارج info وwarning وerror عند الكتابة.
- **Actual behavior:** تنجح الكتابة؛ type annotation لا يفرض قيودًا على String(16).
- **Recommended fix:** عرّف تحققًا صريحًا وقيد CHECK أو Enum مع ترحيل مناسب واختبارات إدخال غير صالح على PostgreSQL. هذا مطلب سلامة بيانات مستنتج من EventSeverity، وليس بند قبول صريحًا في ملف تسليم مفقود.
- **اختبارات الإثبات:** `test_audit_severity_rejects_invalid_value`.

### QA-009 — استجابات 500 تفقد معرف الطلب

- **Severity:** Low.
- **Affected file and line:** `app/api/app.py:79`.
- **Reproduction steps:**

1. اجعل check_database_connection المستخدم في مسار readiness يرفع RuntimeError اصطناعيًا.
2. اطلب المسار مع x-request-id: qa-request وبـ raise_server_exceptions=False.

- **Expected behavior:** HTTP 500 برسالة عامة وترويسة x-request-id نفسها.
- **Actual behavior:** الجسم العام صحيح، لكن الترويسة غير موجودة لأن middleware يعيد رفع الاستثناء قبل إضافتها.
- **Recommended fix:** أضف معرف الطلب أيضًا في معالج الاستثناء النهائي واختبر حالات 200 و503 و500.
- **اختبارات الإثبات:** `test_error_response_has_request_id`.

### QA-010 — البناء يتجاهل ملف تثبيت إصدارات الاعتماديات

- **Severity:** Medium.
- **Affected file and line:** `Dockerfile:21`.
- **Reproduction steps:**

1. اقرأ COPY في Dockerfile والأمر RUN pip install --no-cache-dir .
2. قارن ذلك بوجود requirements.lock.txt ووعد reproducibility في pyproject.toml.

- **Expected behavior:** مسار البناء يعتمد الإصدارات المقفلة أو قيودًا مكافئة لها.
- **Actual behavior:** لا ينسخ Dockerfile ملف lock ولا يستخدمه؛ يحل pip نطاقات pyproject.toml مجددًا. الاختبار ساكن ولا يدّعي تنفيذ Docker.
- **Recommended fix:** استخدم lock/constraints في البناء والتثبيت المعتمد، وحدد آلية تحديث وفحص الاعتماديات. اختبر صورة نظيفة وقارن الإصدارات الفعلية بالملف.
- **اختبارات الإثبات:** `test_docker_uses_lockfile`.

## 5. Security Findings

- **المحاكاة فقط:** بعد حذف scaffold، لا توجد في شجرة التنفيذ app أو Dockerfile مسارات لوضع أوامر أو سحب أموال، ولا حقول إعداد لمفاتيح منصات تداول. اختبار DRY_RUN_ONLY=false يرفض البدء، وفحص OpenAPI لا يظهر مسارات تداول. جرى فحص المصدر والتبعيات المباشرة؛ لم تُجرّب أي عملية مالية أو مصادقة حقيقية. هذا إثبات لنطاق الكود الحالي وليس عزلًا شبكيًا يقي من تعديل مستقبلي أو إضافة كود خبيث.
- **الأسرار:** QA-001 وQA-004 وQA-006 إخفاقات مثبتة باستخدام قيم مصطنعة؛ QA-002 يكشف تفاصيل داخلية. SecretStr يحمي بعض القيم المباشرة فقط. لا تُرسل السجلات الخام إلى Telegram.
- **سطح الوصول:** Compose يربط المنافذ بـ127.0.0.1 ويستخدم مستخدم atlas غير root. لكن التشغيل المحلي الافتراضي API_HOST=0.0.0.0 في settings.py:42 و.env.example يتيح الاستماع على جميع الواجهات؛ /info بلا مصادقة. أثر الوصول الخارجي يعتمد على الجدار الناري والشبكة ولم يُختبر. يُنصح بجعل التشغيل المحلي loopback افتراضيًا أو فرض حماية وصول.
- **الأخطاء والتهيئة:** ترويسة request-id لا تُتحقق من طولها أو شكلها، و500 يفقدها. الإعدادات لا تتحقق مبكرًا من صيغة DSN ومدى api_port. راجع الحدود قبل نشر الخدمة.
- **الاعتماديات:** pip check يثبت التوافق المثبت فقط؛ لا يمثل مسح CVE أو تحقق سلامة supply chain. ملف lock يثبت أرقام إصدارات دون hashes، والبناء الحالي يتجاهله. لم يُجر مسح ثغرات حديث عبر قاعدة خارجية ولم تثبت خلو الحزم من الثغرات.

## 6. Architecture Findings

- الفصل بين liveness وreadiness مناسب؛ المعاملات تتراجع عند الخطأ وUTC مطبع، والترحيل قابل للعكس على SQLite وفق التنفيذ الفعلي.
- app.state.settings ومسارات get_settings والمحرك العام ليست مصدر حالة واحدًا؛ ترقيع fixture للمسارات أخفى عيب QA-003. يوصى باختبار مصنع التطبيق دون تجاوز اعتمادات الإعدادات.
- check_database_connection يتحقق من SELECT 1 فقط؛ نجاح readiness لا يثبت تطبيق Alembic أو وجود جدول الأحداث. تشغيل الترحيلات يدوي في README، ويجب توثيق ترتيب النشر ومراقبة توافق المخطط.
- وصف سجل الأحداث بأنه append-only يعتمد على الانضباط البرمجي؛ لا توجد حماية تعديل أو حذف على مستوى قاعدة البيانات. لا يوجد تنفيذ audit writer أو متطلبات صلاحيات منشورة في هذه المرحلة.
- اختبار restart المستقل يثبت استعادة SQLite بعد التخلص من engine وإعادة إنشائه، ولا يثبت crash recovery لعملية أو إعادة تشغيل PostgreSQL. اختبار shutdown الأصلي يستدعي dispose_engine مباشرة؛ ليس اختبار إنهاء خادم كامل.
- لا توجد اختبارات PostgreSQL فعلية رغم توثيق marker integration، ولا CI. وحدات البحث والمحاكاة والتقييم والتقارير حاليًا placeholders؛ لم تُختبر حسابات مالية غير منفذة.

## 7. Untested Areas and Limitations

- ملف التسليم ومعايير قبوله التفصيلية غائبان؛ المقارنة مبنية على الوثائق المتاحة وعلى خصائص السلامة المعلنة.
- Docker وCompose وPostgreSQL 16 وPython 3.12 غير مختبرة هنا؛ لا JSONB أو timestamptz على الخادم الحقيقي، ولا انقطاع/عودة اتصال pool أو تنافس كتابات أو persistence لحاوية.
- لم يُشغّل خادم uvicorn عبر TCP أو اختبار متصفح؛ API اختُبر بـTestClient. لا اختبارات تحميل أو توقف بالقوة أو فحص تعرّض فعلي من جهاز خارجي.
- Backtesting وحساب الربح والرسوم والانزلاق وlook-ahead bias غير منطبقة على المرحلة الأولى: لا تنفيذ لها. لا يجوز اعتبارها ناجحة.
- LLM وTelegram والجدولة وجلب السوق ومصادقة المنصات غير منفذة في النسخة النهائية؛ لم تُختبر اتصالاتها الخارجية.
- reports/ متجاهل في Git وفق الالتزام الأخير، ويشمل ذلك التقرير والاختبارات المستقلة الموجودة فيه. الملفات محفوظة محليًا على فرع QA، ولم تُرفع أو تُلتزم. يجب حفظها في نظام تسليم الأدلة أو نقل اختبارات QA إلى مسار متتبع عند اعتمادها؛ لا تغيّر هذا التقرير التنفيذ الأصلي.

## 8. Release Gate

**FAIL — لا أعتمد المرحلة الأولى حاليًا.** تحقق جزء كبير من الأساس على SQLite، لكن متطلبات حجب الأسرار والتسجيل الموحد والإعدادات والترحيلات وقابلية تكرار البناء غير مستوفاة. لا يوجد Critical مثبت في SHA النهائي، ومع ذلك تمنع عيوب High الحالية الموافقة. اكتمال قبول Docker/PostgreSQL BLOCKED حتى توفير بيئة واختبارات، وتبقى مطابقة التسليم التفصيلية محجوبة لغياب QA_HANDOFF.md.

شروط إعادة الفحص: معالجة العيوب العالية أولًا، اجتياز اختبارات الانحدار المستقلة، تشغيل PostgreSQL/Docker على إصدار ثابت، وتقديم تسليم يحدد معايير القبول والاستثناءات المقبولة. لا تُعامل عدم توفر البنية التحتية كنجاح.

## 9. Required Developer Actions

1. أنشئ docs/QA_HANDOFF.md يتضمن commit صريحًا ونطاق المرحلة ومعايير قبول وأوامر تشغيل، وسلّم نسخة ثابتة للمراجعة لتجنب تغييرات متزامنة.
2. أصلح QA-001 وQA-004 وQA-006؛ أثبت حجب query credentials والبنى المتداخلة والاستثناءات، ونجاح Alembic مع %40 و%25 دون كشف الرابط.
3. عالج QA-002 وQA-003 وQA-005: أخطاء readiness آمنة، إعدادات موحدة لكل تطبيق، وخط JSON موحد لمكتبات التسجيل.
4. عالج QA-007 وQA-008 وQA-009: حدود منفذ صحيحة، قيم severity مقيدة مع ترحيل عند الحاجة، ومعرف طلب على استجابات الخطأ.
5. أصلح QA-010 واستخدم lock في صورة بناء نظيفة؛ أضف CI للتثبيت والفحص والاختبارات، ثم وثّق الإصدارات الحقيقية الناتجة.
6. أضف اختبارات PostgreSQL 16 للترحيل upgrade/check/downgrade وJSONB وUTC والتراجع وعودة الاتصال بعد restart. شغّل Docker Compose مع تحقق بقاء البيانات ومنع تعرّض المنافذ خارجيًا.
7. أعد تشغيل 35 اختبارًا أصليًا و15 مستقلًا، وأرفق JUnit والسجلات وإصدارًا جديدًا للمراجعة. حافظ على إزالة scaffold الموثّق ولا تضف مفاتيح تداول أو مسارات أوامر حقيقية.
8. احتفظ بالتقرير وQA_REPORT.json والأدلة رغم تجاهل reports في Git. لا تعتبر تغييرات QA إصلاحًا للكود ولا تدمجها تلقائيًا.

**الإشعار:** لا ملف .env ولا Telegram مفعّل أو مهيأ في البيئة المفحوصة؛ app/reporting فارغ وظيفيًا. لم يُرسل إشعار، ولا يوجد ادعاء تسليم. التقرير الكامل محفوظ في reports/QA_REPORT.md والنتائج القابلة للمعالجة في reports/QA_REPORT.json.
