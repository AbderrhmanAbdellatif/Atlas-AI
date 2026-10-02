import json,runpy
import app.evaluation.trusted as trusted
original=trusted.rebuild_ranking
def observe(session,body):
    rebuilt,evidence=original(session,body)
    before=trusted._without_ledger_reading(body)
    after=trusted._without_ledger_reading(rebuilt.as_dict())
    diffs={k:{'submitted':before.get(k),'reconstructed':after.get(k)} for k in set(before)|set(after) if before.get(k)!=after.get(k)}
    print('QA_RANKING_DIFFERENCES='+json.dumps(diffs,sort_keys=True),flush=True)
    return rebuilt,evidence
trusted.rebuild_ranking=observe
runpy.run_path('scripts/evaluation_smoke.py',run_name='__main__')
