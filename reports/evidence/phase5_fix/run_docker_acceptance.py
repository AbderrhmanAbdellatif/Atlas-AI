"""Docker acceptance for the Phase 5 remediation (P5-01 … P5-11).

Adapted from the independent QA runner
(reports/evidence/phase2_final/run_docker_acceptance.py, unmodified) so the
gate set is identical; the differences are deliberate and listed here:

* the build context and Compose project are the working tree, not the frozen
  snapshot of the tested commit, because the point is to exercise the fix;
* ``.env`` is written to the working tree and removed again in ``finally``
  (the repository has no ``.env``; only ``.env.example`` is tracked);
* one gate is added - ``docker-signed-zero`` - which stores a candle with
  ``volume=Decimal("-0")`` through the running container against real
  PostgreSQL and reads it back as numerical zero (P2F-01).
"""
import json
import os
import socket
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parent
QA = OUT.parent / 'phase5_independent'
ROOT = OUT.parents[2]
SNAP = ROOT  # the working tree, not the frozen snapshot
DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'
PROJECT = 'atlas-p5fix-'+uuid.uuid4().hex[:8]
IMAGE = PROJECT+':phase5fix'
SECRET = 'PHASE5FIX_DOCKER_DISPOSABLE'
env = os.environ.copy()
env['PATH'] = str(Path(DOCKER).parent)+os.pathsep+env.get('PATH','')
ports = []
for _ in range(2):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        ports.append(sock.getsockname()[1])
env.update(POSTGRES_USER='atlas',POSTGRES_PASSWORD=SECRET,POSTGRES_DB='atlas_phase5_fix',POSTGRES_PORT=str(ports[0]),API_PORT=str(ports[1]),ENVIRONMENT='test',LOG_FORMAT='json')
(SNAP/'.env').write_text('\n'.join(f'{key}={env[key]}' for key in ['POSTGRES_USER','POSTGRES_PASSWORD','POSTGRES_DB','POSTGRES_PORT','API_PORT','ENVIRONMENT','LOG_FORMAT'])+'\n')
compose = [DOCKER,'compose','--project-name',PROJECT,'--file',str(SNAP/'docker-compose.yml')]
results = {'tree':'working tree, Phase 5 remediation','project':PROJECT,'image':IMAGE,'postgres_port':ports[0],'api_port':ports[1],'checks':[]}

def save():
    (OUT/'docker-acceptance.json').write_text(json.dumps(results,indent=2))

def run(name,cmd,timeout=120,input=None):
    start=time.monotonic()
    try:
        with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:
            proc=subprocess.run(cmd,cwd=SNAP,env=env,input=input,text=True,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        check={'name':name,'command':cmd,'exit_code':proc.returncode,'duration_seconds':round(time.monotonic()-start,2),'status':'PASS' if proc.returncode==0 else 'FAIL'}
        results['checks'].append(check);save()
        (OUT/(name+'.exit')).write_text(str(proc.returncode))
        if proc.returncode:
            raise RuntimeError(name+' failed; inspect log')
        return (OUT/(name+'.log')).read_text(encoding='utf-8')
    except subprocess.TimeoutExpired:
        results['checks'].append({'name':name,'command':cmd,'exit_code':None,'status':'BLOCKED','reason':'timeout','timeout_seconds':timeout});save()
        raise

def assert_gate(name,passed,details):
    results['checks'].append({'name':name,'status':'PASS' if passed else 'FAIL','details':details});save()
    assert passed,name

def http(path):
    with urllib.request.urlopen(f'http://127.0.0.1:{ports[1]}'+path,timeout=5) as response:
        return json.load(response)

started=False
try:
    run('docker-build',[DOCKER,'build','--no-cache','--progress=plain','-t',IMAGE,'.'],timeout=900)
    run('docker-pip-check',[DOCKER,'run','--rm',IMAGE,'pip','check'])
    run('docker-import',[DOCKER,'run','--rm',IMAGE,'python','-c','import app; print(app.__version__)'])
    frozen=run('docker-freeze',[DOCKER,'run','--rm',IMAGE,'pip','freeze'])
    installed={line.split('==',1)[0].lower().replace('_','-'):line.split('==',1)[1] for line in frozen.splitlines() if '==' in line}
    from packaging.requirements import Requirement
    from packaging.markers import default_environment
    target=default_environment()
    target.update(sys_platform='linux',platform_system='Linux',os_name='posix',python_version='3.12',python_full_version='3.12.14')
    locked={}
    for line in (SNAP/'requirements.lock.txt').read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        requirement=Requirement(line)
        if requirement.marker is None or requirement.marker.evaluate(target):
            locked[requirement.name.lower().replace('_','-')]=next(iter(requirement.specifier)).version
    drift={key:{'locked':value,'installed':installed.get(key)} for key,value in locked.items() if installed.get(key)!=value}
    assert_gate('docker-lock-match',not drift and 'winloop' not in installed and 'uvloop' in installed,{'locked_count':len(locked),'drift':drift,'linux_markers_verified':True})
    user=run('docker-user',[DOCKER,'run','--rm',IMAGE,'whoami']).strip()
    assert_gate('docker-nonroot',user=='atlas',{'user':user})
    started=True
    run('compose-up',compose+['up','-d','--build','--wait','--wait-timeout','180'],timeout=600)
    state=run('compose-ps',compose+['ps','--format','json'])
    containers=[json.loads(line) for line in state.splitlines() if line.strip()]
    assert_gate('container-health',len(containers)==2 and all(c.get('Health')=='healthy' for c in containers),[{'Service':c.get('Service'),'State':c.get('State'),'Health':c.get('Health')} for c in containers])
    for name,args in [('docker-migrate-up',['upgrade','head']),('docker-migrate-check',['check']),('docker-migrate-down',['downgrade','base']),('docker-migrate-up-again',['upgrade','head'])]:
        run(name,compose+['exec','-T','api','alembic',*args])
    responses={path:http(path) for path in ['/health','/health/ready','/info']}
    assert_gate('docker-http-health',responses['/health']['status']=='ok' and responses['/health/ready']['status']=='ok',responses)
    logs=run('compose-logs',compose+['logs','--no-color'])
    assert_gate('docker-no-secret-and-simulation',SECRET not in logs and SECRET not in json.dumps(responses) and responses['/info']['dry_run_only'] is True and responses['/info']['live_trading_supported'] is False,{'synthetic_secret_absent':SECRET not in logs and SECRET not in json.dumps(responses),'simulation_only':True})
    insert="from app.config import get_settings\nfrom app.database.session import session_scope\nfrom app.database.models import SystemEvent\nwith session_scope(get_settings()) as session:\n    session.add(SystemEvent(component='ci',event_type='persistence',message='survives'))\nprint('committed')\n"
    run('docker-persistence-insert',compose+['exec','-T','api','python','-'],input=insert)
    run('compose-restart',compose+['restart','api','postgres'])
    ready=False
    for _ in range(30):
        try:
            ready=http('/health/ready')['status']=='ok'
            if ready:break
        except Exception:
            pass
        time.sleep(2)
    assert_gate('docker-ready-after-restart',ready,{'ready':ready})
    verify="from sqlalchemy import select\nfrom app.config import get_settings\nfrom app.database.session import session_scope\nfrom app.database.models import SystemEvent\nwith session_scope(get_settings()) as session:\n    row=session.execute(select(SystemEvent)).scalar_one()\n    assert row.message=='survives'\n    print('persisted:',row.message)\n"
    run('docker-persistence-verify',compose+['exec','-T','api','python','-'],input=verify)
    run('docker-migrate-up-final',compose+['exec','-T','api','alembic','upgrade','head'])

    # Phase 2 must still work inside the image: store candles through the
    # collector's own repository and read the series health back.
    collector = """
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles, load_candles, newest_open_time
from app.collectors.service import series_health
from app.config import get_settings
from app.database.session import session_scope

start = datetime(2026, 2, 1, tzinfo=UTC)
candles = [
    Candle(symbol='BTC/USDT', timeframe='1h', open_time=start + i * timedelta(hours=1),
           open=Decimal('100'), high=Decimal('101'), low=Decimal('99'),
           close=Decimal('100.5'), volume=Decimal('-0'))
    for i in range(5)
]
settings = get_settings()
with session_scope(settings) as session:
    stored = store_candles(session, 'dockertest', candles)
    assert stored.stored == 5, stored
with session_scope(settings) as session:
    rows = load_candles(session, 'dockertest', 'BTC/USDT', '1h')
    assert len(rows) == 5
    assert rows[0].close == Decimal('100.5')
    assert rows[0].volume == Decimal('0') and rows[0].volume.as_tuple().sign == 0
    assert newest_open_time(session, 'dockertest', 'BTC/USDT', '1h') == rows[-1].open_time
    health = series_health(session, 'dockertest', settings=settings)
    assert health, health
print('phase2 collector ok: 5 candles stored, exact decimals, signed zero volume')
"""
    output=run('docker-phase2-collector',compose+['exec','-T','api','python','-'],input=collector)
    assert_gate('docker-phase2-collector','phase2 collector ok' in output,{'output':output.strip().splitlines()[-1:]})

    # Phase 3: the deterministic backtest smoke test, run twice so the
    # determinism claim is checked inside the container as well.
    smoke=run('docker-phase3-backtest',compose+['exec','-T','api','python','scripts/backtest_smoke.py','--json'])
    payload=json.loads(smoke[smoke.index('{'):smoke.rindex('}')+1])
    assert_gate('docker-phase3-backtest',payload['passed'] is True,{'checks':[(c['name'],c['passed']) for c in payload['checks']],'fingerprint':payload['dataset_fingerprint']})

    again=run('docker-phase3-backtest-repeat',compose+['exec','-T','api','python','scripts/backtest_smoke.py','--json'])
    repeat=json.loads(again[again.index('{'):again.rindex('}')+1])
    assert_gate('docker-phase3-deterministic',repeat['passed'] is True and repeat['config_hash']==payload['config_hash'] and repeat['dataset_fingerprint']==payload['dataset_fingerprint'],{'config_hash':repeat['config_hash']})

    # The immutability trigger, inside the container, through psql-equivalent SQL.
    immutable = """
from sqlalchemy import text
from app.config import get_settings
from app.database.session import session_scope
try:
    with session_scope(get_settings()) as session:
        session.execute(text("UPDATE experiments SET status = 'failed'"))
    print('MUTATION ALLOWED')
except Exception as exc:
    print('immutability enforced:', type(exc).__name__)
"""
    guard=run('docker-phase3-immutability',compose+['exec','-T','api','python','-'],input=immutable)
    assert_gate('docker-phase3-immutability','immutability enforced' in guard and 'MUTATION ALLOWED' not in guard,{'output':guard.strip().splitlines()[-1:]})

    # No live-trading surface in the image.
    surface = """
import app, pkgutil, importlib
banned = ('create_order', 'cancel_order', 'withdraw', 'transfer_out')
found = []
for module in pkgutil.walk_packages(app.__path__, 'app.'):
    loaded = importlib.import_module(module.name)
    for name in banned:
        if hasattr(loaded, name):
            found.append(f'{module.name}.{name}')
import ccxt
print('atlas modules exposing order methods:', found)
print('freqtrade installed:', importlib.util.find_spec('freqtrade') is not None)
"""
    exposure=run('docker-phase3-simulation-only',compose+['exec','-T','api','python','-'],input=surface)
    assert_gate('docker-phase3-simulation-only','atlas modules exposing order methods: []' in exposure and 'freqtrade installed: False' in exposure,{'output':exposure.strip().splitlines()[-2:]})

    remediation = """
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from sqlalchemy import select, update
from app.backtest.config import BacktestConfig
from app.backtest.dataset import load_dataset, InvalidDatasetError
from app.backtest.engine import run_backtest
from app.backtest.service import run_experiment, run_walk_forward
from app.config import get_settings
from app.database.models import OhlcvCandle
from app.database.session import session_scope
from app.evaluation.metrics import compute_metrics
from app.strategies.baselines import MovingAverageCrossover

settings = get_settings()
config = BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                        slippage_bps=Decimal(5), min_order_quote=Decimal(1))
now = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=21)
strategy = MovingAverageCrossover(fast=2, slow=4)

with session_scope(settings) as session:
    data = load_dataset(session, 'smoketest', 'BTC/USDT', '1h', now=now)

# P3-01: same data, same strategy, four ambient contexts, one answer.
runs = []
for precision in (6, 9, 28, 60):
    with localcontext() as context:
        context.prec = precision
        result = run_backtest(data, strategy, config)
        runs.append((result.orders, result.trades, result.final_equity,
                     compute_metrics(result, timeframe='1h')))
assert all(run == runs[0] for run in runs), 'ambient decimal context changed the result'
print('P3-01 ok: identical under prec 6/9/28/60')

# P3-02: a window shorter than warm-up is INVALID, not COMPLETED.
with session_scope(settings) as session:
    windows = run_walk_forward(session, MovingAverageCrossover(fast=1, slow=5), data,
                               train=3, validation=3, test=3, config=config, persist=False)
outcomes = [o for w in windows for o in w.outcomes]
assert outcomes and all(o.status.value == 'invalid' for o in outcomes), outcomes
assert {o.invalid_reason for o in outcomes} == {'insufficient_warmup'}
print('P3-02 ok:', len(outcomes), 'short windows invalid')

# P3-03: a candle claiming two hours on a 1h series is refused.
with session_scope(settings) as session:
    first = session.scalar(select(OhlcvCandle).where(OhlcvCandle.exchange == 'smoketest')
                           .order_by(OhlcvCandle.open_time).limit(1))
    original_close = first.close_time
    session.execute(update(OhlcvCandle).where(OhlcvCandle.id == first.id)
                    .values(close_time=first.open_time + timedelta(hours=2)))
try:
    with session_scope(settings) as session:
        outcome = run_experiment(session, strategy, exchange='smoketest', symbol='BTC/USDT',
                                 timeframe='1h', config=config, now=now, persist=False)
    assert outcome.status.value == 'invalid', outcome
    assert outcome.invalid_reason == 'inconsistent_candle_duration', outcome.invalid_reason
    print('P3-03 ok: stretched candle rejected')
finally:
    with session_scope(settings) as session:
        session.execute(update(OhlcvCandle).where(OhlcvCandle.id == first.id)
                        .values(close_time=original_close))

# P3-03 (database): the server refuses a fill before the signal closed.
from sqlalchemy import text
with session_scope(settings) as session:
    experiment_id = session.scalar(text('SELECT id FROM experiments LIMIT 1'))
refused = False
try:
    with session_scope(settings) as session:
        session.execute(text(
            "INSERT INTO simulated_orders (experiment_id, sequence, side, status, "
            "signal_bar_open_time, signal_bar_close_time, execution_bar_open_time, "
            "quantity, notional, fee) VALUES (:e, 9001, 'buy', 'filled', "
            "'2026-01-01T00:00:00+00', '2026-01-01T02:00:00+00', "
            "'2026-01-01T01:00:00+00', 1, 1, 0)"), {'e': experiment_id})
except Exception as exc:
    refused = True
assert refused, 'the server accepted a fill before the signal candle closed'
print('P3-03 ok: server constraint refuses an early fill')
print('remediation gates ok')
"""
    checks_output=run('docker-phase3-remediation',compose+['exec','-T','api','python','-'],input=remediation)
    assert_gate('docker-phase3-remediation','remediation gates ok' in checks_output,{'output':checks_output.strip().splitlines()[-5:]})

    decimal_checks = """
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext, ROUND_CEILING
from sqlalchemy import select
from app.backtest.config import BacktestConfig, canonical_decimal_text, config_hash
from app.backtest.dataset import DataQualityPolicy, exceeds_missing_tolerance, load_dataset
from app.backtest.service import run_experiment
from app.config import get_settings
from app.database.models import OhlcvCandle
from app.database.session import session_scope
from app.strategies.baselines import NoTrade

HOSTILE = [
    {'prec': 6}, {'prec': 9}, {'prec': 28}, {'prec': 60},
    {'prec': 6, 'Emax': 9, 'Emin': -9},
    {'capitals': 0}, {'capitals': 0, 'prec': 1},
    {'prec': 1, 'rounding': ROUND_CEILING},
]

def snapshot(context):
    return (context.prec, context.rounding, context.Emin, context.Emax,
            context.capitals, context.clamp, dict(context.flags), dict(context.traps))

settings = get_settings()
start = datetime(2026, 1, 1, tzinfo=UTC)
now = start + timedelta(hours=21)
config = BacktestConfig(initial_capital=Decimal('1E+3'), fee_bps=Decimal('1E+1'),
                        slippage_bps=Decimal('5'), min_order_quote=Decimal('1E-8'))

# P3R-01: the gap verdict, under every ambient precision.
verdicts = set()
for settings_map in HOSTILE:
    with localcontext() as context:
        for key, value in settings_map.items():
            setattr(context, key, value)
        before = snapshot(context)
        assert exceeds_missing_tolerance(1, 3, Decimal('0.3333333')) is True
        assert exceeds_missing_tolerance(1, 3, Decimal('0.34')) is False
        verdicts.add(exceeds_missing_tolerance(1, 3, Decimal('0.3333333')))
        assert snapshot(context) == before, 'caller context mutated'
assert verdicts == {True}, verdicts
print('P3R-01 ok: 1/3 vs 0.3333333 refused in every context')

# P3R-02: fingerprint and load, under tight exponent limits.
with session_scope(settings) as session:
    reference = load_dataset(session, 'smoketest', 'BTC/USDT', '1h', now=now)
fingerprints = {reference.identity.fingerprint}
for settings_map in HOSTILE:
    with localcontext() as context:
        for key, value in settings_map.items():
            setattr(context, key, value)
        before = snapshot(context)
        with session_scope(settings) as session:
            fingerprints.add(load_dataset(session, 'smoketest', 'BTC/USDT', '1h',
                                          now=now).identity.fingerprint)
        assert snapshot(context) == before, 'caller context mutated'
assert len(fingerprints) == 1, fingerprints
print('P3R-02 ok: one fingerprint across', len(HOSTILE), 'contexts')

# P3R-03: the config hash, including capitals.
identity = {'name': 'no_trade', 'version': '1.0.0', 'parameters': {}}
hashes = {config_hash(config, identity)}
for settings_map in HOSTILE:
    with localcontext() as context:
        for key, value in settings_map.items():
            setattr(context, key, value)
        before = snapshot(context)
        hashes.add(config_hash(config, identity))
        assert canonical_decimal_text(Decimal('1E+3')) == '1000'
        assert snapshot(context) == before, 'caller context mutated'
assert len(hashes) == 1, hashes
print('P3R-03 ok: one config hash across', len(HOSTILE), 'contexts')

# The whole experiment identity, end to end, from stored data.
outcomes = []
for settings_map in HOSTILE:
    with localcontext() as context:
        for key, value in settings_map.items():
            setattr(context, key, value)
        with session_scope(settings) as session:
            outcome = run_experiment(session, NoTrade(), exchange='smoketest',
                                     symbol='BTC/USDT', timeframe='1h', config=config,
                                     now=now, persist=False)
        outcomes.append((outcome.status.value, outcome.dataset_fingerprint,
                         outcome.config_hash,
                         outcome.metrics.as_dict() if outcome.metrics else None))
assert all(entry == outcomes[0] for entry in outcomes), 'experiment identity drifted'
print('P3R end-to-end ok:', outcomes[0][0], outcomes[0][1][:12], outcomes[0][2][:12])
print('decimal remediation gates ok')
"""
    decimal_output=run('docker-p3r-decimal',compose+['exec','-T','api','python','-'],input=decimal_checks)
    assert_gate('docker-p3r-decimal','decimal remediation gates ok' in decimal_output,{'output':decimal_output.strip().splitlines()[-4:]})

    replay_checks = """
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext, ROUND_CEILING, Inexact, Rounded, InvalidOperation
from sqlalchemy import select
from app.backtest.config import BacktestConfig, canonical_decimal_text, config_hash
from app.backtest.engine import run_backtest
from app.backtest.execution import OrderStatus
from app.backtest.dataset import load_dataset
from app.backtest.service import run_experiment
from app.backtest import repository
from app.config import get_settings
from app.database.session import session_scope
from app.strategies.base import Signal

JUST_ABOVE_TEN = Decimal('10.' + '0' * 59 + '1')

class EnterOnce:
    name, version, warmup_bars = 'enter_once', '1.0.0', 0
    def parameters(self):
        return {}
    def decide(self, history, position):
        return Signal.ENTER if history.cursor == 0 else Signal.HOLD

# 1. Canonicalisation is lossless and exact for a 62-digit accepted value.
text = canonical_decimal_text(JUST_ABOVE_TEN)
assert Decimal(text) == JUST_ABOVE_TEN, text
assert text != '10' and text.endswith('1') and len(text) == len('10.' + '0' * 59 + '1')
assert canonical_decimal_text(Decimal('10')) == '10'
print('P3A-01 ok: canonical text is exact,', len(text), 'characters')

# 2. Under hostile ambient contexts, unchanged and no context mutation.
reference = (canonical_decimal_text(JUST_ABOVE_TEN), canonical_decimal_text(Decimal('-0')))
for settings_map in [{'prec': 1}, {'prec': 6, 'Emax': 9, 'Emin': -9}, {'capitals': 0},
                     {'prec': 60, 'rounding': ROUND_CEILING}, {'traps': True}]:
    with localcontext() as context:
        for key, value in settings_map.items():
            if key != 'traps':
                setattr(context, key, value)
        if settings_map.get('traps'):
            for trap in (Inexact, Rounded, InvalidOperation):
                context.traps[trap] = True
        before = (context.prec, context.rounding, context.Emax, context.Emin,
                  context.capitals, context.clamp, dict(context.flags), dict(context.traps))
        assert (canonical_decimal_text(JUST_ABOVE_TEN),
                canonical_decimal_text(Decimal('-0'))) == reference
        after = (context.prec, context.rounding, context.Emax, context.Emin,
                 context.capitals, context.clamp, dict(context.flags), dict(context.traps))
        assert before == after, 'caller context mutated'
print('P3A-01 ok: identical under 5 hostile contexts, caller context intact')

# 3. Two thresholds that decide differently hash differently.
at_ten = BacktestConfig(initial_capital=Decimal('10'), fee_bps=Decimal(0),
                        slippage_bps=Decimal(0), min_order_quote=Decimal('10'),
                        quantity_precision=0)
above_ten = BacktestConfig(initial_capital=Decimal('10'), fee_bps=Decimal(0),
                           slippage_bps=Decimal(0), min_order_quote=JUST_ABOVE_TEN,
                           quantity_precision=0)
identity = {'name': 'enter_once', 'version': '1.0.0', 'parameters': {}}
assert config_hash(at_ten, identity) != config_hash(above_ten, identity)
print('P3A-01 ok: distinct thresholds -> distinct config hashes')

# 4. The decision itself differs, from stored candles in the container.
settings = get_settings()
start = datetime(2026, 1, 1, tzinfo=UTC)
now = start + timedelta(hours=21)
with session_scope(settings) as session:
    data = load_dataset(session, 'smoketest', 'BTC/USDT', '1h', now=now)
flat = tuple(bar for bar in data.bars[:3])
from app.backtest.dataset import Dataset
window = Dataset(exchange='smoketest', symbol='BTC/USDT', timeframe='1h', bars=flat)
capital = window.bars[1].open  # one unit is affordable at exactly this price
sized = BacktestConfig(initial_capital=capital, fee_bps=Decimal(0), slippage_bps=Decimal(0),
                       min_order_quote=capital, quantity_precision=0)
# Built from text, not by adding 1E-60: that addition would round away in
# the ambient context before the config ever saw it. This is the same
# construction the independent test uses.
tiny_above = Decimal(canonical_decimal_text(capital) + '.' + '0' * 59 + '1')
assert tiny_above > capital
above = BacktestConfig(initial_capital=capital, fee_bps=Decimal(0), slippage_bps=Decimal(0),
                       min_order_quote=tiny_above, quantity_precision=0)
filled = run_backtest(window, EnterOnce(), sized)
skipped = run_backtest(window, EnterOnce(), above)
assert filled.orders[0].status is OrderStatus.FILLED, filled.orders[0]
assert skipped.orders[0].status is OrderStatus.SKIPPED_MIN_NOTIONAL, skipped.orders[0]
print('P3A-01 ok: the threshold changes the order decision')

# 5. Persist, reload the stored canonical config, replay: same decision.
with session_scope(settings) as session:
    first = run_experiment(session, EnterOnce(), exchange='smoketest', symbol='BTC/USDT',
                           timeframe='1h', config=above, dataset=window)
    experiment_id = first.experiment_id
    original_status = first.result.orders[0].status
with session_scope(settings) as session:
    stored = repository.load_experiment(session, experiment_id)
    restored = BacktestConfig.from_canonical(dict(stored.config))
    assert restored.min_order_quote == above.min_order_quote, stored.config['min_order_quote']
    replay = run_experiment(session, EnterOnce(), exchange='smoketest', symbol='BTC/USDT',
                            timeframe='1h', config=restored, dataset=window, persist=False)
assert replay.result.orders[0].status == original_status == OrderStatus.SKIPPED_MIN_NOTIONAL
assert replay.config_hash == first.config_hash
print('P3A-01 ok: persisted config replays', original_status.value)
print('canonical replay gates ok')
"""
    replay_output=run('docker-p3a-replay',compose+['exec','-T','api','python','-'],input=replay_checks)
    assert_gate('docker-p3a-replay','canonical replay gates ok' in replay_output,{'output':replay_output.strip().splitlines()[-5:]})

    research = run('docker-phase4-research',compose+['exec','-T','api','python','scripts/research_smoke.py','--json'])
    payload=json.loads(research[research.index('{'):research.rindex('}')+1])
    assert_gate('docker-phase4-research',payload['passed'] is True,{'checks':[(c['name'],c['passed']) for c in payload['checks']],'verdict':payload['verdict']})

    boundary = """
import importlib, json, pkgutil
from decimal import Decimal
import app
from app.research.model import DeterministicResearchModel
from app.research.hypothesis import EvidenceKind, EvidenceReference, EvidenceReferenceType
from app.strategies.validator import parse_specification
from app.strategies.compiler import compile_specification
from app.config import get_settings

# 1. Nothing in the research path exposes an order-placement surface.
banned = ('create_order', 'cancel_order', 'withdraw', 'transfer_out', 'set_leverage')
found = []
for module in pkgutil.walk_packages(app.__path__, 'app.'):
    loaded = importlib.import_module(module.name)
    for name in banned:
        if hasattr(loaded, name):
            found.append(f'{module.name}.{name}')
assert found == [], found
print('P4 ok: no order-placement surface in', 'app.research/app.strategies included')

# 2. The settings schema still has no exchange credential field.
fields = set(get_settings().model_dump().keys())
for forbidden in ('exchange_api_key', 'exchange_secret', 'api_key', 'secret', 'passphrase'):
    assert forbidden not in fields, forbidden
print('P4 ok: no exchange credential field in Settings')

# 3. Hostile model output is refused by the validator, not executed.
hostile = [
    {'schema_version': '1.0', 'name': 'x', 'timeframe': '1h', 'symbols': ['BTC/USDT'],
     'entry': {'kind': 'eval', 'code': "__import__('os').system('id')"}},
    {'schema_version': '1.0', 'name': 'x', 'timeframe': '1h', 'symbols': ['BTC/USDT'],
     'entry': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'}, 'op': 'gt',
               'right': {'kind': 'constant', 'value': '1'}}, 'command': 'rm -rf /'},
    {'schema_version': '9.9', 'name': 'x', 'timeframe': '1h', 'symbols': ['BTC/USDT'],
     'entry': {'kind': 'never'}},
]
for payload in hostile:
    report = parse_specification(payload)
    assert not report.valid and report.specification is None, payload
    assert report.issues
print('P4 ok:', len(hostile), 'hostile documents refused with structured issues')

# 4. A model statement cannot be filed as a measured fact.
try:
    EvidenceReference(kind=EvidenceKind.FACT,
                      reference_type=EvidenceReferenceType.RESEARCH_NOTE,
                      locator='atlas://note/1', summary='the model says so')
    raise AssertionError('a model note was accepted as a FACT')
except ValueError:
    pass
print('P4 ok: a model note cannot be a FACT')

# 5. The deterministic model needs no provider, key or network.
model = DeterministicResearchModel(fast=2, slow=4)
assert model.provider == 'atlas-deterministic'
print('P4 ok: research runs with no external LLM')
print('phase4 boundary gates ok')
"""
    boundary_output=run('docker-phase4-boundary',compose+['exec','-T','api','python','-'],input=boundary)
    assert_gate('docker-phase4-boundary','phase4 boundary gates ok' in boundary_output,{'output':boundary_output.strip().splitlines()[-3:]})

    remediation = """
import io, json, uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from app.backtest.bars import BarHistory, PositionView
from app.backtest.config import BacktestConfig
from app.config import Settings
from app.database.models import Experiment, SpecificationRecord
from app.database.session import session_scope
from app.config import get_settings
from app.observability import configure_logging
from app.research import repository
from app.research.hypothesis import (AuthorType, EvidenceKind, EvidenceReference,
                                     EvidenceReferenceType, HypothesisDraft, HypothesisStatus,
                                     ResearchPeriod)
from app.research.model import DeterministicResearchModel, context_from_periods
from app.research.repository import OrphanReferenceError
from app.research.service import (LifecycleError, SpecificationIdentityError,
                                  evaluate_specification, query_bounds, run_research_cycle,
                                  submit_specification)
from app.strategies.base import Signal
from app.strategies.compiler import UNAVAILABLE, compile_specification
from app.strategies.spec import StrategySpecification
from app.strategies.validator import parse_specification

HOSTILE = 'P4_DOCKER_HOSTILE_VALUE'
START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(hours=21)
SYMBOL = 'BTC/USDT'
EXCHANGE = 'smoketest'
CONFIG = BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                        slippage_bps=Decimal(5), min_order_quote=Decimal(1))
PERIODS = (
    ResearchPeriod(role='development', start=START, end=START + timedelta(hours=12)),
    ResearchPeriod(role='validation', start=START + timedelta(hours=12),
                   end=START + timedelta(hours=16)),
    ResearchPeriod(role='test', start=START + timedelta(hours=16), end=START + timedelta(hours=20)),
)
settings = get_settings()


def spec_payload(**changes):
    payload = {'schema_version': '1.0', 'name': 'p4_docker', 'version': '1.0.0',
               'timeframe': '1h', 'symbols': [SYMBOL],
               'entry': {'kind': 'crosses_above',
                         'left': {'kind': 'sma', 'period': 2},
                         'right': {'kind': 'sma', 'period': 4}},
               'exit': {'kind': 'never'}}
    payload.update(changes)
    return payload


def draft():
    return HypothesisDraft(
        title='Docker remediation check', statement='A synthetic crossing hypothesis.',
        rationale='Exercises the remediated research path inside the image.',
        market_assumptions=['Synthetic spot candles'], symbols=[SYMBOL], timeframe='1h',
        required_features=['sma(2)', 'sma(4)'], entry_logic='Enter on a crossing',
        exit_logic='Never exit', risk_assumptions=['Simulation only'],
        expected_failure_conditions=['No crossing'], periods=PERIODS,
        evidence=[EvidenceReference(kind=EvidenceKind.FACT,
                                    reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                                    locator='atlas://observation/bars',
                                    summary='Measured before the hypothesis')])


# P4-01: a refusal never repeats the payload, in the report, the row or the log.
stream = io.StringIO()
configure_logging(Settings(_env_file=None, log_format='json'), force=True, stream=stream)
report = parse_specification(spec_payload(timeframe=HOSTILE))
assert not report.valid and HOSTILE not in json.dumps(report.as_dict())
with session_scope(settings) as session:
    stored = repository.record_hypothesis(session, draft())
    hypothesis_id = stored.hypothesis_id
    rejected = submit_specification(session, spec_payload(timeframe=HOSTILE), stored)
    row = session.get(SpecificationRecord, rejected.stored.row_id)
    assert row.status == 'rejected'
    assert HOSTILE not in json.dumps(row.validation_issues)
    assert row.document['timeframe'] == HOSTILE  # the audit copy, deliberately
assert HOSTILE not in stream.getvalue(), 'the hostile value reached the logs'
assert 'specification_recorded' in stream.getvalue()
configure_logging(Settings(_env_file=None, log_format='json'), force=True)
print('P4-01 ok: no hostile echo in report, stored issues or logs')

# P4-02: half-open windows.
assert query_bounds(START, START + timedelta(hours=12), '1h') == (START, START + timedelta(hours=11))
with session_scope(settings) as session:
    stored = repository.latest_hypothesis(session, hypothesis_id)
    accepted = submit_specification(
        session, spec_payload(),
        repository.StoredHypothesis(row_id=stored.id, hypothesis_id=stored.hypothesis_id,
                                    version=stored.version, status=HypothesisStatus(stored.status),
                                    content_hash=stored.content_hash))
    specification_row_id = accepted.stored.row_id
    stored_specification = accepted.stored
    result = evaluate_specification(
        session, draft=draft(),
        stored_hypothesis=repository.StoredHypothesis(
            row_id=stored.id, hypothesis_id=stored.hypothesis_id, version=stored.version,
            status=HypothesisStatus(stored.status), content_hash=stored.content_hash),
        stored_specification=stored_specification, split_role='development',
        exchange=EXCHANGE, config=CONFIG, now=NOW)
    experiment = session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)).scalar_one()
    assert experiment.period_end <= PERIODS[0].end, (experiment.period_end, PERIODS[0].end)
    executed = experiment.strategy_parameters['specification_hash']
    evaluation = repository.evaluations_of(session, hypothesis_id)[0]
    assert evaluation.specification_hash == executed == stored_specification.specification_hash
print('P4-02 ok: the development window stops before the validation boundary')
print('P4-03 ok: the recorded hash is the hash that ran')

# P4-03: a mismatched or rejected record is refused.
other = parse_specification(spec_payload(
    entry={'kind': 'crosses_above', 'left': {'kind': 'sma', 'period': 3},
           'right': {'kind': 'sma', 'period': 9}})).raise_if_invalid()
with session_scope(settings) as session:
    stored = repository.latest_hypothesis(session, hypothesis_id)
    handle = repository.StoredHypothesis(row_id=stored.id, hypothesis_id=stored.hypothesis_id,
                                         version=stored.version,
                                         status=HypothesisStatus(stored.status),
                                         content_hash=stored.content_hash)
    refused = False
    try:
        evaluate_specification(session, draft=draft(), stored_hypothesis=handle,
                               stored_specification=stored_specification, specification=other,
                               split_role='development', exchange=EXCHANGE, config=CONFIG, now=NOW)
    except SpecificationIdentityError:
        refused = True
    assert refused, 'a mismatched specification was executed'
print('P4-03 ok: a supplied specification must match the stored one')

# P4-04: the test window refuses a rule with no in-sample evaluation.
with session_scope(settings) as session:
    refused = False
    try:
        run_research_cycle(session, DeterministicResearchModel(fast=2, slow=4),
                           context_from_periods([SYMBOL], '1h', PERIODS,
                                                observations={'bars': 20}),
                           exchange=EXCHANGE, config=CONFIG, split_role='test', now=NOW)
    except LifecycleError:
        refused = True
    assert refused, 'a fresh cycle reached the test window'
print('P4-04 ok: a new rule cannot be judged on the test window')

# P4-05: an orphan reference is refused by the repository and by the server.
with session_scope(settings) as session:
    refused = False
    try:
        repository.record_specification(
            session, hypothesis_id='00000000-0000-0000-0000-000000000000', hypothesis_version=1,
            report=parse_specification(spec_payload()), payload=spec_payload(),
            author_type=AuthorType.HUMAN)
    except OrphanReferenceError:
        refused = True
    assert refused
server_refused = False
try:
    with session_scope(settings) as session:
        session.execute(text(
            "INSERT INTO strategy_specifications (specification_id, version, "
            "specification_hash, hypothesis_id, hypothesis_version, name, declared_version, "
            "schema_version, timeframe, symbol_list, document, status, validator_version, "
            "required_lookback, effective_warmup, author_type, created_at) VALUES "
            "(:sid, 1, :hash, '00000000-0000-0000-0000-000000000000', 1, 'orphan', '1.0.0', "
            "'1.0', '1h', 'BTC/USDT', '{}', 'accepted', '1.0.0', 1, 1, 'human', now())"),
            {'sid': str(uuid.uuid4()), 'hash': '0' * 64})
except Exception:
    server_refused = True
assert server_refused, 'the server accepted an orphan specification'
print('P4-05 ok: orphan references refused by the repository and by PostgreSQL')

# P4-06: unavailable is not false.
unknown = {'kind': 'compare', 'left': {'kind': 'sma', 'period': 3}, 'op': 'gt',
           'right': {'kind': 'constant', 'value': '1'}}
strategy = compile_specification(parse_specification(
    spec_payload(entry={'kind': 'not', 'operands': [unknown]})).raise_if_invalid())
from app.backtest.dataset import load_dataset
with session_scope(settings) as session:
    data = load_dataset(session, EXCHANGE, SYMBOL, '1h', now=NOW)
assert strategy.decide(BarHistory(data.bars[:1], 0), PositionView.flat()) is Signal.HOLD
try:
    bool(UNAVAILABLE)
    raise AssertionError('UNAVAILABLE was coerced to a boolean')
except TypeError:
    pass
print('P4-06 ok: NOT(unavailable) stays unavailable')

# P4-07: the model implements the rule it described.
model = DeterministicResearchModel()
context = context_from_periods([SYMBOL], '1h', PERIODS, observations={'bars': 20})
hypothesis = model.generate_hypothesis(context)
proposal = model.propose_specification(hypothesis)
assert hypothesis.provenance.parameters == proposal.provenance.parameters
assert proposal.payload['entry']['left']['period'] == hypothesis.provenance.parameters['fast']
print('P4-07 ok: hypothesis and specification describe one rule')
print('phase4 remediation gates ok')
"""
    remediation_output=run('docker-p4fix-remediation',compose+['exec','-T','api','python','-'],input=remediation)
    assert_gate('docker-p4fix-remediation','phase4 remediation gates ok' in remediation_output,{'output':remediation_output.strip().splitlines()[-4:]})

    final = """
import dataclasses, json, uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from sqlalchemy import select, text
from app.backtest.config import BacktestConfig
from app.config import get_settings
from app.database.models import Experiment, ResearchVerdict
from app.database.session import session_scope
from app.research import repository
from app.research.hypothesis import (EvidenceKind, EvidenceReference, EvidenceReferenceType,
                                     HypothesisDraft, HypothesisStatus, ResearchPeriod)
from app.research.service import (EVALUATED_VERDICTS, IN_SAMPLE_ROLES, LifecycleError,
                                  SpecificationIdentityError, evaluate_specification,
                                  submit_specification)

SYMBOL = 'BTC/USDT'
EXCHANGE = 'smoketest'
START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(hours=21)
CONFIG = BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                        slippage_bps=Decimal(5), min_order_quote=Decimal(1))
PERIODS = (
    ResearchPeriod(role='development', start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(role='validation', start=START + timedelta(hours=6),
                   end=START + timedelta(hours=12)),
    ResearchPeriod(role='test', start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)
settings = get_settings()


def payload(value='105', name='close_above_threshold'):
    return {'schema_version': '1.0', 'name': name, 'version': '1.0.0', 'timeframe': '1h',
            'symbols': [SYMBOL],
            'entry': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                      'op': 'gt', 'right': {'kind': 'constant', 'value': value}},
            'exit': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                     'op': 'lt', 'right': {'kind': 'constant', 'value': value}}}


def draft():
    return HypothesisDraft(
        title='Docker P4F identity and eligibility check',
        statement='A threshold rule, examined in sample before the held-out window.',
        rationale='Exercises the trusted identity and the TEST eligibility rule.',
        market_assumptions=['Synthetic spot candles'], symbols=[SYMBOL], timeframe='1h',
        required_features=['close'], entry_logic='Enter above the threshold',
        exit_logic='Exit below it', risk_assumptions=['Simulation only'],
        expected_failure_conditions=['A flat series'], periods=PERIODS,
        evidence=[EvidenceReference(kind=EvidenceKind.FACT,
                                    reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                                    locator='atlas://observation/bars',
                                    summary='Measured before the hypothesis')])


def setup(session):
    stored = repository.record_hypothesis(session, draft())
    proposal = submit_specification(session, payload(), stored)
    validated = repository.transition_hypothesis(
        session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='reviewed')
    return validated, proposal


def run(session, validated, handle, role):
    return evaluate_specification(session, draft=draft(), stored_hypothesis=validated,
                                  stored_specification=handle, split_role=role,
                                  exchange=EXCHANGE, config=CONFIG, now=NOW)


# P4F-01: the recorded identity is the executed identity, through PostgreSQL.
with session_scope(settings) as session:
    validated, proposal = setup(session)
    hypothesis_id = validated.hypothesis_id
    handle = proposal.stored
    result = run(session, validated, handle, 'development')
with session_scope(settings) as session:
    row = session.execute(text(
        'SELECT specification_id, specification_version, specification_hash, validation_status '
        'FROM hypothesis_evaluations WHERE evaluation_id = :id'), {'id': result.evaluation_id}).one()
    experiment = session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)).scalar_one()
    executed = experiment.strategy_parameters['specification_hash']
    assert row.specification_hash == executed == result.specification_hash, (row, executed)
    assert row.specification_id == result.specification_id
    assert row.specification_version == result.specification_version == handle.version
    assert row.validation_status == 'accepted'
print('P4F-01 ok: recorded identity == executed identity on PostgreSQL')

# P4F-01: a handle that disagrees with its row writes nothing.
for field, value in (('specification_hash', '0' * 64), ('version', 999),
                     ('specification_id', '00000000-0000-0000-0000-000000000000')):
    refused = False
    with session_scope(settings) as session:
        before = session.execute(text('SELECT count(*) FROM hypothesis_evaluations')).scalar_one()
        try:
            run(session, validated, dataclasses.replace(handle, **{field: value}), 'development')
        except SpecificationIdentityError as exc:
            refused = True
            assert str(value) not in str(exc), 'the refusal echoed the claimed value'
        assert refused, field
        session.rollback()
        after = session.execute(text('SELECT count(*) FROM hypothesis_evaluations')).scalar_one()
        assert before == after, (field, before, after)
print('P4F-01 ok: three inconsistent handles refused, nothing written')

# P4F-02: a rejected prior row does not unlock TEST.
with session_scope(settings) as session:
    other = submit_specification(session, payload('999', 'close_above_other'), validated)
    other_handle = other.stored
with session_scope(settings) as session:
    repository.record_evaluation(
        session, hypothesis_id=hypothesis_id, hypothesis_version=validated.version,
        specification_id=other_handle.specification_id,
        specification_version=other_handle.version,
        specification_hash=other_handle.specification_hash,
        validator_version='1.0.0', compiler_version='1.0.0', split_role='development',
        verdict=ResearchVerdict.INVALID_DATA.value, data_quality_verdict='invalid',
        validation_status='rejected')
with session_scope(settings) as session:
    assert repository.qualifying_evaluations(
        session, other_handle.specification_hash, roles=IN_SAMPLE_ROLES,
        verdicts=EVALUATED_VERDICTS) == []
    denied = False
    try:
        run(session, validated, other_handle, 'test')
    except LifecycleError:
        denied = True
    assert denied, 'a rejected prior row unlocked the test window'
    session.rollback()
print('P4F-02 ok: a rejected prior evaluation does not unlock TEST')

# P4F-02: the rule that was really examined does open it.
with session_scope(settings) as session:
    qualifying = repository.qualifying_evaluations(
        session, handle.specification_hash, roles=IN_SAMPLE_ROLES, verdicts=EVALUATED_VERDICTS)
    assert len(qualifying) == 1 and qualifying[0].split_role == 'development', qualifying
    tested = run(session, validated, handle, 'test')
    assert tested.split_role == 'test'
    assert tested.specification_hash == handle.specification_hash
print('P4F-02 ok: TEST opens for the rule with real in-sample history')
print('phase4 final gates ok')
"""
    final_output=run('docker-p4f-final',compose+['exec','-T','api','python','-'],input=final)
    assert_gate('docker-p4f-final','phase4 final gates ok' in final_output,{'output':final_output.strip().splitlines()[-5:]})

    accepted_round = """
import dataclasses
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from sqlalchemy import text
from app.backtest.config import BacktestConfig
from app.config import get_settings
from app.database.session import session_scope
from app.research import repository
from app.research.hypothesis import (EvidenceKind, EvidenceReference, EvidenceReferenceType,
                                     HypothesisDraft, HypothesisStatus, ResearchPeriod)
from app.research.service import (HypothesisIdentityError, PeriodGuardError,
                                  evaluate_specification, load_verified_hypothesis,
                                  submit_specification)

SYMBOL = 'BTC/USDT'
EXCHANGE = 'smoketest'
START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(hours=21)
CONFIG = BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                        slippage_bps=Decimal(5), min_order_quote=Decimal(1))
PERIODS = (
    ResearchPeriod(role='development', start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(role='validation', start=START + timedelta(hours=6),
                   end=START + timedelta(hours=12)),
    ResearchPeriod(role='test', start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)
settings = get_settings()


def payload():
    return {'schema_version': '1.0', 'name': 'close_above_threshold', 'version': '1.0.0',
            'timeframe': '1h', 'symbols': [SYMBOL],
            'entry': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                      'op': 'gt', 'right': {'kind': 'constant', 'value': '105'}},
            'exit': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                     'op': 'lt', 'right': {'kind': 'constant', 'value': '105'}}}


def draft():
    return HypothesisDraft(
        title='Docker P4FA trusted hypothesis check',
        statement='A threshold rule whose lifecycle status is read from the database.',
        rationale='Exercises the trusted hypothesis identity and status rules.',
        market_assumptions=['Synthetic spot candles'], symbols=[SYMBOL], timeframe='1h',
        required_features=['close'], entry_logic='Enter above the threshold',
        exit_logic='Exit below it', risk_assumptions=['Simulation only'],
        expected_failure_conditions=['A flat series'], periods=PERIODS,
        evidence=[EvidenceReference(kind=EvidenceKind.FACT,
                                    reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                                    locator='atlas://observation/bars',
                                    summary='Measured before the hypothesis')])


def run(session, hypothesis, handle, role):
    return evaluate_specification(session, draft=draft(), stored_hypothesis=hypothesis,
                                  stored_specification=handle, split_role=role,
                                  exchange=EXCHANGE, config=CONFIG, now=NOW)


with session_scope(settings) as session:
    stored = repository.record_hypothesis(session, draft())
    proposal = submit_specification(session, payload(), stored)
    validated = repository.transition_hypothesis(
        session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='reviewed')
    hypothesis_id = validated.hypothesis_id
    handle = proposal.stored
    run(session, validated, handle, 'development')

# Case A: persisted DRAFT v1, handle claims VALIDATED.
with session_scope(settings) as session:
    persisted = repository.hypothesis_version(session, hypothesis_id, 1)
    assert persisted.status == 'draft', persisted.status
    spoof = repository.StoredHypothesis(row_id=persisted.id, hypothesis_id=persisted.hypothesis_id,
                                        version=persisted.version,
                                        status=HypothesisStatus.VALIDATED,
                                        content_hash=persisted.content_hash)
    # Counted before and after, not against zero: this database is shared
    # with the earlier gates in this run, which legitimately wrote rows.
    TEST_ROWS = "SELECT count(*) FROM hypothesis_evaluations WHERE split_role = 'test'"
    before = session.execute(text('SELECT count(*) FROM experiments')).scalar_one()
    before_tests = session.execute(text(TEST_ROWS)).scalar_one()
    refused = None
    try:
        run(session, spoof, handle, 'test')
    except HypothesisIdentityError as exc:
        refused = str(exc)
    except Exception as exc:
        refused = None
        print('UNEXPECTED', type(exc).__name__, exc)
    assert refused, 'a DRAFT hypothesis reached the test window'
    assert 'status' in refused, refused
    session.rollback()
    after = session.execute(text('SELECT count(*) FROM experiments')).scalar_one()
    after_tests = session.execute(text(TEST_ROWS)).scalar_one()
    print('counts experiments', before, after, 'test rows', before_tests, after_tests)
    assert after == before, ('experiments changed', before, after)
    assert after_tests == before_tests, ('test evaluations changed', before_tests, after_tests)
print('P4FA-01 ok: DRAFT spoof rejected, nothing written')

# Case B: DRAFT v1 -> VALIDATED v2 -> ARCHIVED v3, handle mixes v2 and v3.
with session_scope(settings) as session:
    archived = repository.transition_hypothesis(
        session, hypothesis_id, to=HypothesisStatus.ARCHIVED, reason='superseded')
    assert archived.version == validated.version + 1, (archived.version, validated.version)
with session_scope(settings) as session:
    mixed = dataclasses.replace(validated, version=validated.version + 1)
    refused = False
    try:
        run(session, mixed, handle, 'test')
    except HypothesisIdentityError:
        refused = True
    assert refused, 'a mixed-version handle reached the test window'
    session.rollback()
    honest = repository.latest_hypothesis(session, hypothesis_id)
    archived_handle = repository.StoredHypothesis(
        row_id=honest.id, hypothesis_id=honest.hypothesis_id, version=honest.version,
        status=HypothesisStatus(honest.status), content_hash=honest.content_hash)
    lifecycle = False
    try:
        run(session, archived_handle, handle, 'test')
    except PeriodGuardError:
        lifecycle = True
    assert lifecycle, 'an ARCHIVED version reached the test window'
    session.rollback()
print('P4FA-01 ok: ARCHIVED/version spoof rejected')

# The legitimate earlier VALIDATED version still executes, recorded as itself.
with session_scope(settings) as session:
    trusted = load_verified_hypothesis(session, validated)
    assert trusted.status == 'validated', trusted.status
    assert trusted.id == validated.row_id, (trusted.id, validated.row_id)
    result = run(session, validated, handle, 'test')
    assert result.split_role == 'test'
    assert result.hypothesis_version == validated.version, result.hypothesis_version
    evaluation_id = result.evaluation_id
with session_scope(settings) as session:
    row = session.execute(text(
        'SELECT hypothesis_version, split_role FROM hypothesis_evaluations '
        'WHERE evaluation_id = :id'), {'id': evaluation_id}).one()
    assert row.hypothesis_version == validated.version, row.hypothesis_version
    assert row.split_role == 'test', row.split_role
    history = session.execute(text(
        'SELECT version, status FROM research_hypotheses WHERE hypothesis_id = :id '
        'ORDER BY version'), {'id': hypothesis_id}).all()
    assert [entry.status for entry in history] == ['draft', 'validated', 'archived'], history
print('P4FA-01 ok: the persisted VALIDATED version still executes and is recorded as itself')
print('phase4 accepted-round gates ok')
"""
    accepted_output=run('docker-p4fa-accepted',compose+['exec','-T','api','python','-'],input=accepted_round)
    assert_gate('docker-p4fa-accepted','phase4 accepted-round gates ok' in accepted_output,{'output':accepted_output.strip().splitlines()[-4:]})

    phase5 = """
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from sqlalchemy import select, text
from app.backtest.config import BacktestConfig
from app.config import get_settings
from app.database.models import (AnalysisReport, DecidedBy, ReportKind, SelectionDecision,
                                 SelectionDecisionKind)
from app.database.session import session_scope
from app.evaluation.aggregate import AggregationError, aggregate_runs, key_of
from app.evaluation.report import build_payload, persist_report, report_hash, verify_report
from app.evaluation.selection import (DEFAULT_RANKING_CRITERION, SelectionError,
                                      TestBudgetExceeded, authorise_test_consultation,
                                      candidate_from_hash, consultation_budget,
                                      rank_candidates, record_decision)
from app.evaluation.suitability import Suitability, SuitabilityCause, judge_suitability
from app.research import repository
from app.research.hypothesis import (EvidenceKind, EvidenceReference, EvidenceReferenceType,
                                     HypothesisDraft, HypothesisStatus, ResearchPeriod)
from app.research.service import evaluate_specification, submit_specification
from app.tracking import repository as tracking
from app.tracking.provenance import resolve_provenance

SYMBOL = 'BTC/USDT'
EXCHANGE = 'smoketest'
START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(hours=21)
AS_OF = START + timedelta(days=365)
CONFIG = BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                        slippage_bps=Decimal(5), min_order_quote=Decimal(1))
PERIODS = (
    ResearchPeriod(role='development', start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(role='validation', start=START + timedelta(hours=6),
                   end=START + timedelta(hours=12)),
    ResearchPeriod(role='test', start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)
settings = get_settings()


def payload():
    return {'schema_version': '1.0', 'name': 'p5_docker', 'version': '1.0.0', 'timeframe': '1h',
            'symbols': [SYMBOL],
            'entry': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                      'op': 'gt', 'right': {'kind': 'constant', 'value': '105'}},
            'exit': {'kind': 'compare', 'left': {'kind': 'price', 'field': 'close'},
                     'op': 'lt', 'right': {'kind': 'constant', 'value': '105'}}}


def draft():
    return HypothesisDraft(
        title='Docker Phase 5 cross-run check',
        statement='A threshold rule examined across windows, then reported.',
        rationale='Exercises aggregation, selection discipline and reporting.',
        market_assumptions=['Synthetic spot candles'], symbols=[SYMBOL], timeframe='1h',
        required_features=['close'], entry_logic='Enter above the threshold',
        exit_logic='Exit below it', risk_assumptions=['Simulation only'],
        expected_failure_conditions=['A flat series'], periods=PERIODS,
        evidence=[EvidenceReference(kind=EvidenceKind.FACT,
                                    reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                                    locator='atlas://observation/bars',
                                    summary='Measured before the hypothesis')])


def pairs_for(session, digest, role):
    out = []
    for evaluation in tracking.evaluations(
            session, tracking.EvaluationFilter(specification_hash=digest, split_role=role)):
        if not evaluation.experiment_id:
            continue
        experiment = tracking.experiment_by_id(session, evaluation.experiment_id)
        if experiment is not None:
            out.append((experiment, evaluation))
    return out


# Seed a two-role research history through the accepted Phase 4 service.
with session_scope(settings) as session:
    stored = repository.record_hypothesis(session, draft())
    proposal = submit_specification(session, payload(), stored)
    validated = repository.transition_hypothesis(
        session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='reviewed')
    digest = proposal.stored.specification_hash
    for role in ('development', 'validation'):
        evaluate_specification(session, draft=draft(), stored_hypothesis=validated,
                               stored_specification=proposal.stored, split_role=role,
                               exchange=EXCHANGE, config=CONFIG, now=NOW)

# --- suitability ---------------------------------------------------------
with session_scope(settings) as session:
    judgement = judge_suitability(session, exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
                                  window_start=PERIODS[0].start,
                                  window_end=PERIODS[0].end - timedelta(hours=1))
    assert judgement.judgement in set(Suitability), judgement.judgement
    unknown = judge_suitability(session, exchange=EXCHANGE, symbol='NEVER/LISTED',
                                timeframe='1h', window_start=PERIODS[0].start,
                                window_end=PERIODS[0].end)
    assert unknown.judgement is Suitability.UNUSABLE
    assert unknown.cause is SuitabilityCause.UNKNOWN
print('P5 ok: suitability is three-valued and an unrepresented cause is unknown')

# --- aggregation and the comparability gate ------------------------------
with session_scope(settings) as session:
    development = pairs_for(session, digest, 'development')
    aggregate = aggregate_runs(development)
    assert aggregate.candidate_count == aggregate.included_count + aggregate.excluded_count
    assert aggregate.included_count >= 1
    experiment, evaluation = development[0]
    from app.database.models import Experiment
    stranger = Experiment(
        experiment_id='00000000-0000-0000-0000-00000000dead',
        strategy_name=experiment.strategy_name, strategy_version=experiment.strategy_version,
        strategy_parameters=experiment.strategy_parameters, engine=experiment.engine,
        exchange=experiment.exchange, symbol='OTHER/USDT', timeframe=experiment.timeframe,
        initial_capital=experiment.initial_capital, fee_bps=experiment.fee_bps,
        slippage_bps=experiment.slippage_bps, config=dict(experiment.config),
        config_hash=experiment.config_hash, status=experiment.status,
        metrics=experiment.metrics, period_start=experiment.period_start,
        period_end=experiment.period_end, dataset_fingerprint=experiment.dataset_fingerprint,
        dataset_rows=experiment.dataset_rows)
    refused = False
    try:
        aggregate_runs([(experiment, evaluation), (stranger, evaluation)])
    except AggregationError as exc:
        refused = exc.reason == 'comparability_mismatch'
    assert refused, 'a comparability mismatch was aggregated'
    session.rollback()
print('P5 ok: aggregation balances its books and refuses a mismatch')

# --- validation-only ranking ---------------------------------------------
with session_scope(settings) as session:
    validation = aggregate_runs(pairs_for(session, digest, 'validation'))
    candidate = candidate_from_hash(session, digest, validation=validation,
                                    development=aggregate_runs(pairs_for(session, digest, 'development')))
    ranking = rank_candidates([candidate], as_of=AS_OF,
                             comparability_key=validation.comparability_key)
    assert ranking.criterion == DEFAULT_RANKING_CRITERION
    assert ranking.candidates_compared == 1
    for criterion in ('test_compounded_excess_return', 'test_sign_stability'):
        denied = False
        try:
            rank_candidates([candidate], as_of=AS_OF,
                            comparability_key=validation.comparability_key, criterion=criterion)
        except SelectionError as exc:
            denied = exc.reason.value == 'test_metrics_as_criterion'
        assert denied, criterion
print('P5 ok: ranking uses validation and refuses TEST metrics as a criterion')

# --- the derived test budget ---------------------------------------------
with session_scope(settings) as session:
    reading = consultation_budget(session, digest)
    assert reading.used == 0 and reading.budget == 1, reading.as_dict()
    authorise_test_consultation(session, digest, purpose='docker')
    # Spend it through the accepted Phase 4 path, which knows nothing of Phase 5.
    evaluate_specification(session, draft=draft(), stored_hypothesis=validated,
                           stored_specification=proposal.stored, split_role='test',
                           exchange=EXCHANGE, config=CONFIG, now=NOW)
with session_scope(settings) as session:
    spent = consultation_budget(session, digest)
    assert spent.used == 1 and spent.exhausted, spent.as_dict()
    refused = False
    try:
        authorise_test_consultation(session, digest, purpose='docker')
    except TestBudgetExceeded as exc:
        refused = exc.reason.value == 'test_budget_exceeded'
    assert refused, 'the budget did not notice a Phase 4 test evaluation'
    before = session.execute(text('SELECT count(*) FROM analysis_reports')).scalar_one()
    development = pairs_for(session, digest, 'development')
    body = build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,
                         filters=tracking.ExperimentFilter(exchange=EXCHANGE).as_dict(),
                         aggregates=[aggregate_runs(development)])
    blocked = False
    try:
        persist_report(session, body, uses_test_evidence=True, specification_hash=digest)
    except TestBudgetExceeded:
        blocked = True
    assert blocked, 'an over-budget test report was written'
    session.rollback()
    after = session.execute(text('SELECT count(*) FROM analysis_reports')).scalar_one()
    assert before == after, (before, after)
print('P5 ok: a Phase 4 TEST run spends the derived budget and blocks Phase 5 reports')

# --- deterministic reporting ---------------------------------------------
with session_scope(settings) as session:
    development = pairs_for(session, digest, 'development')
    filters = tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict()
    first = build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters=filters,
                          aggregates=[aggregate_runs(development)])
    digests = {first.digest}
    for settings_map in ({'prec': 6}, {'prec': 60}, {'capitals': 0}, {'prec': 1}):
        with localcontext() as context:
            for key, value in settings_map.items():
                setattr(context, key, value)
            again = build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,
                                  filters=filters, aggregates=[aggregate_runs(development)])
            digests.add(again.digest)
            assert context.prec == settings_map.get('prec', context.prec)
    assert len(digests) == 1, digests
    row = persist_report(session, first)
    report_id = row.report_id
with session_scope(settings) as session:
    stored_report = session.execute(
        select(AnalysisReport).where(AnalysisReport.report_id == report_id)).scalar_one()
    assert verify_report(stored_report)
    assert report_hash(dict(stored_report.payload)) == stored_report.report_hash
print('P5 ok: one hash under four hostile decimal contexts, verified after reload')

# --- provenance ----------------------------------------------------------
with session_scope(settings) as session:
    experiment = pairs_for(session, digest, 'development')[0][0]
    chain = resolve_provenance(session, experiment_id=experiment.experiment_id)
    names = [link.name for link in chain.links]
    assert names[:4] == ['experiment', 'config_hash', 'dataset_fingerprint', 'candles']
    assert chain.complete or chain.missing, 'provenance said nothing'
    absent = resolve_provenance(session, experiment_id='00000000-0000-0000-0000-000000000000')
    assert not absent.complete and absent.missing[0] == 'experiment'
print('P5 ok: provenance resolves the chain, or names the missing link')

# --- decisions, and append-only protection -------------------------------
with session_scope(settings) as session:
    validation = aggregate_runs(pairs_for(session, digest, 'validation'))
    candidate = candidate_from_hash(session, digest, validation=validation)
    ranking = rank_candidates([candidate], as_of=AS_OF,
                              comparability_key=validation.comparability_key)
    entries = ranking.ranked + ranking.unrankable
    decision = record_decision(session, ranking=ranking, candidate=entries[0].candidate,
                               decision=SelectionDecisionKind.HELD,
                               reason_code='docker_acceptance', decided_by=DecidedBy.SYSTEM,
                               report_id=report_id)
    decision_id = decision.decision_id
    assert decision.evidence['validation']['included_experiment_ids']
    assert decision.approver_id is None
with session_scope(settings) as session:
    refusals = 0
    for statement, params in (
        ("UPDATE analysis_reports SET report_hash = '0' WHERE report_id = :id", {'id': report_id}),
        ('DELETE FROM analysis_reports WHERE report_id = :id', {'id': report_id}),
        ("UPDATE selection_decisions SET decision = 'promoted' WHERE decision_id = :id",
         {'id': decision_id}),
        ('DELETE FROM selection_decisions WHERE decision_id = :id', {'id': decision_id}),
    ):
        try:
            session.execute(text(statement), params)
            session.commit()
        except Exception:
            refusals += 1
            session.rollback()
    assert refusals == 4, refusals
print('P5 ok: a system decision cites its rows, and both tables are append-only')

# --- Phase 5 wrote nothing to the accepted tables ------------------------
with session_scope(settings) as session:
    counts = {table: session.execute(text('SELECT count(*) FROM ' + table)).scalar_one()
              for table in ('experiments', 'hypothesis_evaluations', 'ohlcv_candles',
                            'strategy_specifications', 'research_hypotheses')}
    assert all(value > 0 for value in counts.values()), counts
print('P5 ok: accepted tables intact', json.dumps(counts, sort_keys=True))
print('phase5 gates ok')
"""
    phase5_output=run('docker-phase5',compose+['exec','-T','api','python','-'],input=phase5)
    assert_gate('docker-phase5','phase5 gates ok' in phase5_output,{'output':phase5_output.strip().splitlines()[-4:]})

    smoke=run('docker-phase5-smoke',compose+['exec','-T','api','python','scripts/evaluation_smoke.py','--json'])
    smoke_payload=json.loads(smoke[smoke.index('{'):smoke.rindex('}')+1])
    assert_gate('docker-phase5-smoke',smoke_payload['passed'] is True,{'checks':[(c['name'],c['passed']) for c in smoke_payload['checks']]})

    readonly = """
from fastapi.testclient import TestClient
from app.api.app import create_app
from app.config import get_settings

settings = get_settings()
app = create_app(settings)
paths = ['/research/experiments', '/research/evaluations', '/research/reports',
         '/research/selections']
methods = sorted({m for r in app.routes if r.path.startswith('/research') for m in r.methods})
assert methods == ['GET'], methods
with TestClient(app) as client:
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code)
    for path in ('/research/experiments', '/research/reports'):
        for verb in ('post', 'put', 'patch', 'delete'):
            code = getattr(client, verb)(path).status_code
            assert code == 405, (path, verb, code)
    body = client.get('/research/experiments').json()
    assert body, 'no experiments were served'
    for row in body:
        for forbidden in ('document', 'validation_issues', 'password', 'secret'):
            assert forbidden not in row, forbidden
    info = client.get('/info').json()
    assert info['dry_run_only'] is True and info['live_trading_supported'] is False
print('phase5 read-only surface ok:', methods)
"""
    readonly_output=run('docker-phase5-readonly',compose+['exec','-T','api','python','-'],input=readonly)
    assert_gate('docker-phase5-readonly','phase5 read-only surface ok' in readonly_output,{'output':readonly_output.strip().splitlines()[-2:]})

    remediation = """
import copy, json, uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, localcontext, ROUND_FLOOR, ROUND_CEILING, Inexact
from sqlalchemy import func, select, text, update
from app.backtest.config import BacktestConfig
from app.config import Settings, get_settings
from app.database.models import (AnalysisReport, CollectionStatus, DataQualitySeverity,
                                 HypothesisEvaluation, OhlcvCandle, ReportKind,
                                 SelectionDecision, SelectionDecisionKind)
from app.database.session import session_scope
from app.evaluation.aggregate import (ComparabilityError, ExclusionAccountingError,
                                      ExclusionReason, aggregate_runs)
from app.evaluation.report import (IncompleteProvenanceError, ReportError, build_payload,
                                   canonical_json, persist_report, utc_text, verify_report)
from app.evaluation.selection import (SelectionError, TestBudgetExceeded, candidate_from_hash,
                                      consultation_budget, rank_candidates, record_decision)
from app.evaluation.suitability import Suitability, SuitabilityCause, judge_suitability
from app.evaluation.trusted import TrustedEvidenceError
from app.research import repository
from app.research.hypothesis import (EvidenceKind, EvidenceReference, EvidenceReferenceType,
                                     HypothesisDraft, HypothesisStatus, ResearchPeriod)
from app.research.service import evaluate_specification, submit_specification
from app.tracking import repository as tracking
from app.tracking.provenance import resolve_provenance

SYMBOL='BTC/USDT'; EXCHANGE='smoketest'
START=datetime(2026,1,1,tzinfo=UTC); NOW=START+timedelta(hours=21); AS_OF=START+timedelta(days=365)
CONFIG=BacktestConfig(initial_capital=Decimal(1000), fee_bps=Decimal(10),
                      slippage_bps=Decimal(5), min_order_quote=Decimal(1))
PERIODS=(ResearchPeriod(role='development', start=START, end=START+timedelta(hours=6)),
         ResearchPeriod(role='validation', start=START+timedelta(hours=6), end=START+timedelta(hours=12)),
         ResearchPeriod(role='test', start=START+timedelta(hours=12), end=START+timedelta(hours=18)))
settings=get_settings()


def payload_doc(value='105', name='p5fix'):
    return {'schema_version':'1.0','name':name,'version':'1.0.0','timeframe':'1h','symbols':[SYMBOL],
            'entry':{'kind':'compare','left':{'kind':'price','field':'close'},'op':'gt',
                     'right':{'kind':'constant','value':value}},
            'exit':{'kind':'compare','left':{'kind':'price','field':'close'},'op':'lt',
                    'right':{'kind':'constant','value':value}}}


def draft():
    return HypothesisDraft(title='Docker P5 remediation', statement='A threshold rule, examined across windows.',
        rationale='Exercises the trusted evidence boundary.', market_assumptions=['Synthetic spot candles'],
        symbols=[SYMBOL], timeframe='1h', required_features=['close'], entry_logic='Enter above',
        exit_logic='Exit below', risk_assumptions=['Simulation only'],
        expected_failure_conditions=['A flat series'], periods=PERIODS,
        evidence=[EvidenceReference(kind=EvidenceKind.FACT,
            reference_type=EvidenceReferenceType.MARKET_STATISTIC, locator='atlas://observation/bars',
            summary='Measured before the hypothesis')])


def pairs_for(session, digest, role):
    out=[]
    for ev in tracking.evaluations(session, tracking.EvaluationFilter(specification_hash=digest, split_role=role)):
        exp = tracking.experiment_by_id(session, ev.experiment_id) if ev.experiment_id else None
        if exp is not None: out.append((exp, ev))
    return out


def aggregate(session, digest, role='validation'):
    return aggregate_runs(pairs_for(session, digest, role))


def payload(session, digest, role='validation', **kw):
    return build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters={},
                         aggregates=[aggregate(session, digest, role)], **kw)


def candidate(session, digest, role='validation'):
    return candidate_from_hash(session, digest, validation=aggregate(session, digest, role))


def ranking(c, as_of=AS_OF):
    return rank_candidates([c], as_of=as_of, comparability_key=c.validation.comparability_key)


def counts(session):
    return (session.execute(text('SELECT count(*) FROM analysis_reports')).scalar_one(),
            session.execute(text('SELECT count(*) FROM selection_decisions')).scalar_one())


# Seed a two-role history through the accepted Phase 4 service.
with session_scope(settings) as session:
    stored=repository.record_hypothesis(session, draft())
    proposal=submit_specification(session, payload_doc(), stored)
    validated=repository.transition_hypothesis(session, stored.hypothesis_id,
                                               to=HypothesisStatus.VALIDATED, reason='reviewed')
    digest=proposal.stored.specification_hash
    for role in ('development','validation'):
        evaluate_specification(session, draft=draft(), stored_hypothesis=validated,
                               stored_specification=proposal.stored, split_role=role,
                               exchange=EXCHANGE, config=CONFIG, now=NOW)

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-02
with session_scope(settings) as session:
    before=counts(session)
    genuine=aggregate(session, digest)
    forged=replace(genuine, compounded_excess_return=Decimal(999))
    refused=False
    try:
        persist_report(session, build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,
                                              filters={}, aggregates=[forged]))
    except (TrustedEvidenceError, ReportError):
        refused=True
    assert refused, 'a forged metric was persisted'
    session.rollback()
    # citation columns must match the payload
    other=pairs_for(session, digest, 'development')[0][0]
    refused=False
    try:
        persist_report(session, payload(session, digest), cited_experiment_ids=[other.experiment_id])
    except TrustedEvidenceError:
        refused=True
    assert refused, 'mismatched citation columns were persisted'
    session.rollback()
    # an evaluation cannot vouch for another experiment
    val=pairs_for(session, digest, 'validation')[0]; dev=pairs_for(session, digest, 'development')[0]
    refused=False
    try:
        persist_report(session, build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,
                                              filters={}, aggregates=[aggregate_runs([(dev[0], val[1])])]))
    except (TrustedEvidenceError, ReportError):
        refused=True
    assert refused, 'a mis-paired evaluation was persisted'
    session.rollback()
    assert counts(session)==before, counts(session)
print('P5-02 ok: forged metrics, mismatched citations and mis-paired evidence all refused')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-03
with session_scope(settings) as session:
    dev=aggregate(session, digest, 'development')
    mislabelled=candidate_from_hash(session, digest, validation=dev)
    refused=False
    try:
        ranking(mislabelled)
    except SelectionError as exc:
        refused = exc.reason.value=='evidence_role_not_validation'
    assert refused, 'development evidence ranked as validation'
    session.rollback()
print('P5-03 ok: only genuine validation-role evidence can rank')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-04
with session_scope(settings) as session:
    base=candidate(session, digest)
    low=replace(base, specification_hash='a'*64,
                validation=replace(base.validation, compounded_excess_return=Decimal('0.1234567891111')))
    high=replace(base, specification_hash='b'*64,
                 validation=replace(base.validation, compounded_excess_return=Decimal('0.1234567892222')))
    args=dict(as_of=AS_OF, comparability_key=base.validation.comparability_key)
    reference=rank_candidates([low,high], **args)
    for prec,rounding in ((6,ROUND_FLOOR),(9,ROUND_CEILING),(28,ROUND_FLOOR),(60,ROUND_CEILING)):
        with localcontext() as ctx:
            ctx.prec=prec; ctx.rounding=rounding; ctx.capitals=0; ctx.clear_flags()
            snapshot=repr(ctx)
            again=rank_candidates([high,low], **args)
            assert again.ranked[0].candidate.specification_hash=='b'*64, (prec, rounding)
            assert again.as_dict()==reference.as_dict(), (prec, rounding)
            assert repr(ctx)==snapshot, 'the caller context changed'
    with localcontext() as ctx:
        ctx.prec=6; ctx.traps[Inexact]=True
        ranking(replace(base, validation=replace(base.validation,
                                                 compounded_excess_return=Decimal('.123456789'))))
    session.rollback()
print('P5-04 ok: order is identical under four contexts and raises no trap')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-05
with session_scope(settings) as session:
    exp, ev = pairs_for(session, digest, 'validation')[0]
    def clone(**changes):
        fields={c.key: copy.deepcopy(getattr(ev, c.key)) for c in ev.__table__.columns
                if c.key not in ('id','created_at')}
        fields['evaluation_id']=str(uuid.uuid4()); fields.update(changes)
        return HypothesisEvaluation(**fields)
    from app.database.models import Experiment
    def twin():
        return Experiment(experiment_id=str(uuid.uuid4()), strategy_name=exp.strategy_name,
            strategy_version=exp.strategy_version, strategy_parameters=exp.strategy_parameters,
            engine=exp.engine, exchange=exp.exchange, symbol=exp.symbol, timeframe=exp.timeframe,
            initial_capital=exp.initial_capital, fee_bps=exp.fee_bps, slippage_bps=exp.slippage_bps,
            config=dict(exp.config), config_hash=exp.config_hash, status=exp.status,
            metrics=exp.metrics, period_start=exp.period_start, period_end=exp.period_end,
            dataset_fingerprint=exp.dataset_fingerprint, dataset_rows=exp.dataset_rows)
    for field in ('validator_version','compiler_version'):
        source=[(exp,None),(twin(),clone(**{field:'v1'})),(twin(),clone(**{field:'v2'}))]
        for order in ([0,1,2],[2,1,0],[1,0,2]):
            refused=False
            try:
                aggregate_runs([source[i] for i in order])
            except ComparabilityError:
                refused=True
            assert refused, (field, order)
    session.rollback()
print('P5-05 ok: two stated versions are refused in every input order')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-06
with session_scope(settings) as session:
    run=repository  # placeholder to keep the name free
    from app.database.models import CollectionRun
    collection=CollectionRun(exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
                             status=CollectionStatus.SUCCEEDED, candles_fetched=20, candles_stored=20,
                             started_at=START, finished_at=START+timedelta(minutes=1))
    session.add(collection); session.flush()
    session.execute(update(OhlcvCandle).values(collection_run_id=collection.id))
    ev=pairs_for(session, digest, 'validation')[0][1]
    chain=resolve_provenance(session, evaluation_id=ev.evaluation_id)
    assert chain.complete, chain.as_dict()
    first=session.execute(select(OhlcvCandle).where(OhlcvCandle.open_time==PERIODS[1].start)).scalar_one()
    session.execute(update(OhlcvCandle).where(OhlcvCandle.id==first.id).values(collection_run_id=None))
    partial=resolve_provenance(session, evaluation_id=ev.evaluation_id)
    assert not partial.complete and 'collection_runs' in partial.missing, partial.as_dict()
    refused=False
    try:
        payload(session, digest, provenance=[partial], require_complete_provenance=True)
    except IncompleteProvenanceError:
        refused=True
    assert refused, 'the incomplete-provenance report was accepted'
    session.rollback()
print('P5-06 ok: one unlinked candle makes the chain incomplete and refuses the report')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-07
with session_scope(settings) as session:
    from app.database.models import CollectionRun, DataQualityIssue, DataQualityKind
    session.add(CollectionRun(exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
        status=CollectionStatus.SUCCEEDED, candles_fetched=20, candles_stored=20,
        started_at=START, finished_at=START+timedelta(minutes=1)))
    session.flush()
    # Coverage first, on a series with no recorded defect: a 30-day request
    # over a few hours of candles is UNUSABLE for coverage, and the cause
    # must say so rather than being masked by some other finding.
    wide=judge_suitability(session, exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
                           window_start=START, window_end=START+timedelta(days=30))
    assert wide.candles>0 and wide.judgement is Suitability.UNUSABLE, wide.as_dict()
    assert wide.cause is SuitabilityCause.INSUFFICIENT_COVERAGE, wide.as_dict()
    assert wide.expected_candles==720, wide.expected_candles
    # Then the half-open boundary: a REJECTED issue at exactly the exclusive
    # end belongs to the *next* window, so this one stays usable.
    session.add(DataQualityIssue(exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
        kind=DataQualityKind.MISSING_INTERVAL, severity=DataQualitySeverity.REJECTED,
        open_time=PERIODS[1].end, detail='docker gate'))
    session.flush()
    edge=judge_suitability(session, exchange=EXCHANGE, symbol=SYMBOL, timeframe='1h',
                           window_start=PERIODS[1].start, window_end=PERIODS[1].end)
    assert edge.judgement is Suitability.USABLE, edge.as_dict()
    session.rollback()
print('P5-07 ok: the window is half-open and an uncovered window is unusable')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-08
with session_scope(settings) as session:
    pairs=pairs_for(session, digest, 'validation')
    agg=aggregate_runs([*pairs, (None, pairs[0][1])])
    assert agg.candidate_count==len(pairs)+1 and agg.excluded_count==1, agg.as_dict()['accounting']
    assert agg.exclusions[0].reason is ExclusionReason.EXPERIMENT_ABSENT, agg.exclusions[0].as_dict()
    assert agg.exclusions[0].evaluation_ids==(pairs[0][1].evaluation_id,), agg.exclusions[0].as_dict()
    refused=False
    try:
        replace(agg, excluded_evaluation_ids=(),
                exclusions=(replace(agg.exclusions[0], evaluation_ids=()),))
    except ExclusionAccountingError:
        refused=True
    assert refused, 'an exclusion lost its ids'
    session.rollback()
print('P5-08 ok: evidence with no experiment is accounted, and ids cannot be dropped')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-09
with session_scope(settings) as session:
    agg=aggregate(session, digest)
    utc=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters={}, aggregates=[agg])
    shifted=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,
                          as_of=AS_OF.astimezone(timezone(timedelta(hours=3))), filters={}, aggregates=[agg])
    assert utc.digest==shifted.digest and shifted.body['as_of'].endswith('+00:00'), (utc.digest, shifted.digest, shifted.body['as_of'])
    assert 'null' in canonical_json(utc.body), 'no null survived canonicalisation'
    mutated=payload(session, digest)
    mutated.body['aggregates'][0]['statistics']['compounded_excess_return']=0.25
    refused=False
    try:
        persist_report(session, mutated)
    except ReportError:
        refused=True
    assert refused, 'a float was persisted'
    session.rollback()
print('P5-09 ok: one identity per instant, and a float is refused at the write')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-10
with session_scope(settings) as session:
    c=candidate(session, digest)
    before_as_of=c.validation.windows[0].period_start-timedelta(days=1)
    refused=False
    try:
        r=ranking(c, as_of=before_as_of)
        persist_report(session, build_payload(kind=ReportKind.SELECTION_RANKING,
                                              as_of=before_as_of, filters={}, ranking=r))
    except (SelectionError, ReportError):
        refused=True
    assert refused, 'a ranking report claimed an as_of before its evidence'
    session.rollback()
print('P5-10 ok: as_of is enforced across every section, ranking included')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-11
with session_scope(settings) as session:
    c=candidate(session, digest)
    before=counts(session)
    for field in ('hypothesis_version','specification_version'):
        refused=False
        try:
            record_decision(session, ranking=ranking(c), candidate=replace(c, **{field:999}),
                            decision=SelectionDecisionKind.HELD, reason_code='docker_gate')
        except TrustedEvidenceError:
            refused=True
        assert refused, field
        session.rollback()
    assert counts(session)==before, counts(session)
print('P5-11 ok: an orphan composite reference is refused before any insert')

print('--- entering P5-', flush=True)
# ---------------------------------------------------------------- P5-01
with session_scope(settings) as session:
    reading=consultation_budget(session, digest)
    assert reading.used==0, reading.as_dict()
    evaluate_specification(session, draft=draft(), stored_hypothesis=validated,
                           stored_specification=proposal.stored, split_role='test',
                           exchange=EXCHANGE, config=CONFIG, now=NOW)
with session_scope(settings) as session:
    spent=consultation_budget(session, digest)
    assert spent.used==1 and spent.exhausted, spent.as_dict()
    before=counts(session)
    # implicit: the payload cites test-role rows and no flag says so
    refused=False
    try:
        persist_report(session, payload(session, digest, 'test'))
    except TestBudgetExceeded:
        refused=True
    assert refused, 'held-out evidence was persisted with no flag'
    session.rollback()
    # a supplied hash cannot redirect the check
    refused=False
    try:
        persist_report(session, payload(session, digest, 'test'),
                       uses_test_evidence=True, specification_hash='f'*64)
    except TestBudgetExceeded:
        refused=True
    assert refused, 'a wrong hash bypassed the budget'
    session.rollback()
    # a decision on held-out evidence
    c=candidate(session, digest)
    refused=False
    try:
        record_decision(session, ranking=ranking(c),
                        candidate=replace(c, validation=aggregate(session, digest, 'test')),
                        decision=SelectionDecisionKind.PROMOTED, reason_code='docker_gate')
    except (TestBudgetExceeded, SelectionError, TrustedEvidenceError):
        refused=True
    assert refused, 'a decision spent an exhausted budget'
    session.rollback()
    assert counts(session)==before, counts(session)
    # and the stored count is re-read, not remembered
    decision=record_decision(session, ranking=ranking(c), candidate=c,
                             decision=SelectionDecisionKind.HELD, reason_code='docker_ledger')
    assert c.test_consultations in (0,1) and decision.test_consultations==1, decision.test_consultations
print('P5-01 ok: the budget follows the evidence and the ledger is re-read at the write')

# ------------------------------------------------- the honest path still works
with session_scope(settings) as session:
    c=candidate(session, digest)
    report=persist_report(session, payload(session, digest))
    assert verify_report(report), 'the stored report does not hash to its payload'
    assert report.cited_experiment_ids==report.payload['citations']['experiment_ids'], report.cited_experiment_ids
    decision=record_decision(session, ranking=ranking(c), candidate=c,
                             decision=SelectionDecisionKind.PROMOTED,
                             reason_code='best_validation_excess_return', report_id=report.report_id)
    assert decision.evidence['validation']['included_experiment_ids'], decision.evidence
print('P5 remediation ok: the genuine path is unaffected')
print('phase5 remediation gates ok')
"""
    remediation_output=run('docker-p5fix',compose+['exec','-T','api','python','-'],input=remediation)
    assert_gate('docker-p5fix','phase5 remediation gates ok' in remediation_output,{'output':remediation_output.strip().splitlines()[-4:]})

    run('docker-qa-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_p4fix'])
    run('docker-qa-directory',compose+['exec','-T','api','mkdir','-p','/tmp/qa'])
    # The image ships only app/ and scripts/, but the Phase 5 independent
    # tests import the reviewer's tests.* helpers, so that package is copied
    # onto PYTHONPATH (/app) for the duration of the run.
    run('docker-qa-helper-dir',compose+['exec','-T','api','mkdir','-p','/app/tests'])
    for helper in ['__init__.py','phase3_helpers.py','phase4_helpers.py','phase5_helpers.py']:
        run('docker-copy-helper-'+helper,compose+['cp',str(ROOT/'tests'/helper),'api:/app/tests/'+helper])
    # The Phase 4 modules import the reviewer's Phase 3 helpers, so the whole
    # set is copied; only the two Phase 4 files are executed.
    for file in ['test_phase3_review.py','test_remediation_acceptance.py','test_migration_backfill.py','test_decimal_stored_path.py','test_final_determinism.py','test_lossless_canonical.py','test_final_acceptance_boundaries.py','test_phase4_independent.py','test_phase4_followup.py','test_corrected_acceptance.py','test_final_identity_eligibility.py','test_hypothesis_trust_acceptance.py','test_phase5_independent.py','test_phase5_boundary_matrix.py']:
        run('docker-copy-'+file,compose+['cp',str(QA/file),'api:/tmp/qa/'+file])
    script=("import os,subprocess,sys\n"
        "from app.config import get_settings\n"
        "from sqlalchemy.engine import make_url\n"
        "url=make_url(get_settings().database_url).set(database='atlas_qa_p4fix')"
        ".render_as_string(hide_password=False)\n"
        "env=os.environ.copy()\n"
        "env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\n"
        "command=[sys.executable,'-m','pytest','/tmp/qa/test_phase4_independent.py',"
        "'/tmp/qa/test_phase4_followup.py','/tmp/qa/test_corrected_acceptance.py',"
        "'/tmp/qa/test_final_identity_eligibility.py',"
        "'/tmp/qa/test_hypothesis_trust_acceptance.py',"
        "'/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py',"
        "'-s','-c','/app/pyproject.toml',"
        "'--junitxml=/tmp/qa/container-phase4.xml']\n"
        "raise SystemExit(subprocess.run(command,env=env).returncode)\n")
    qa_output=run('docker-phase4-independent',compose+['exec','-T','api','python','-'],input=script,timeout=600)
    run('docker-phase4-independent-evidence',compose+['cp','api:/tmp/qa/container-phase4.xml',str(OUT/'container-phase4.xml')])
    assert_gate('docker-phase4-independent','failed' not in qa_output.lower().split('=====')[-1],{'summary':[line for line in qa_output.splitlines() if ' passed' in line or ' failed' in line][-1:]})

    port=run('compose-port',compose+['port','postgres','5432']).strip()
    assert_gate('docker-loopback',port.startswith('127.0.0.1:'),{'binding':port})
    results['acceptance']='PASS';save()
except Exception as exc:
    results['acceptance']='INCOMPLETE'
    results['error_type']=type(exc).__name__;save()
    raise
finally:
    (SNAP/'.env').unlink(missing_ok=True)
    if started:
        run('compose-final-logs',compose+['logs','--no-color'])
        run('compose-down',compose+['down','-v','--remove-orphans'])
        results['own_stack_removed']=True;save()
print(json.dumps(results))

