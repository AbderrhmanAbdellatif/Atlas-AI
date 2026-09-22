"""Run independent isolated harnesses; no shared databases or application edits."""



import concurrent.futures



import json



import subprocess



import sys



from pathlib import Path







OUT=Path(__file__).resolve().parent



NAMES=['run_union_contract','run_final_contract','run_version_startup','run_soft_spots','run_typed_claims','run_local','run_reconstruction','run_trusted_edges','run_phase5_postgres','run_phase5_boundary','run_phase5_restart','run_sqlite_process','run_disposable_postgres','run_phase4_postgres','run_phase4_followup_postgres','run_review_postgres','run_determinism_postgres','run_followup_postgres','run_collection_postgres','run_remediation_postgres','run_decimal_stored_postgres','run_migration_postgres','run_lossless_postgres','run_boundaries_postgres','run_research_restart','run_corrected_postgres','run_final_matrix_postgres','run_hypothesis_trust_postgres','run_hypothesis_restart']







def run(name):



    with (OUT/(name+'-harness.log')).open('w',encoding='utf-8') as log:



        p=subprocess.run([sys.executable,str(OUT/(name+'.py'))],stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)



    return {'harness':name,'exit_code':p.returncode}







results=[]



with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:



    futures=[pool.submit(run,name) for name in NAMES]



    for future in concurrent.futures.as_completed(futures):



        result=future.result();results.append(result)



        (OUT/'harness-results.json').write_text(json.dumps(results,indent=2))



        print(json.dumps(result),flush=True)



