"""Run against actual local databases and Ollama; writes measured results only."""
import json
from pathlib import Path
from datetime import datetime, timezone
from ai import nl2sql, rag

SQL_CASES = [
 ('How many physical loans are there?', 'SELECT COUNT(*) FROM dw.fact_loans'),
 ('How many branches are there?', 'SELECT COUNT(*) FROM dw.dim_branch'),
 ('How many members are there?', 'SELECT COUNT(*) FROM dw.dim_member'),
 ('How many titles are there?', 'SELECT COUNT(*) FROM dw.dim_title'),
 ('How many fines were assessed?', 'SELECT COUNT(*) FROM dw.fact_fines'),
 ('How many holds are waiting?', "SELECT COUNT(*) FROM dw.fact_holds WHERE status='WAITING'"),
 ('How many feedback submissions?', 'SELECT COUNT(*) FROM dw.fact_feedback'),
 ('How many programs?', 'SELECT COUNT(*) FROM dw.dim_program'),
 ('How many digital borrowing events?', "SELECT COUNT(*) FROM dw.fact_digital_activity WHERE event_type IN ('borrow_ebook','stream')"),
 ('How many high risk members?', "SELECT COUNT(*) FROM dw.ml_member_scores WHERE risk_band='High'")]
RAG_CASES = [('How long can books be borrowed?', 'POL-001'), ('What is the overdue fine per day for adults?', 'POL-002'), ('How do I register for membership?', 'POL-003'), ('How do I reserve a book?', 'POL-004'), ('What digital library services are offered?', 'POL-007'), ('What is the orbital period of Neptune?', None)]

def main():
    out={'timestamp':datetime.now(timezone.utc).isoformat(),'sql':[],'rag':[]}
    for q,ref in SQL_CASES:
        r=nl2sql.ask(q, explain=False)
        expected=nl2sql.run_sql(ref).iloc[0,0]
        actual=r.data.iloc[0,0] if r.data.shape==(1,1) else None
        out['sql'].append(dict(question=q,reference=ref,generated=r.sql,expected=str(expected),actual=str(actual),correct=bool(r.error is None and actual==expected),error=r.error))
    for q,doc in RAG_CASES:
        r=rag.answer(q,k=5,source='knowledge_docs')
        ids=[x['doc_id'] for x in r['sources']]; unique=set(ids)
        out['rag'].append(dict(question=q,expected_doc=doc,retrieved=ids,precision_at_5=(int(doc in unique)/len(unique) if unique and doc else None),recall_at_5=(int(doc in unique) if doc else None),answer=r['answer'],cited=r['cited'],human_grounding_review='PENDING'))
    out['execution_accuracy']=sum(x['correct'] for x in out['sql'])/len(SQL_CASES)
    Path('reports/live_ai_evaluation.json').write_text(json.dumps(out,indent=2))
if __name__=='__main__': main()
