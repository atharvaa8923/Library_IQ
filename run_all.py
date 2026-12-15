"""Run the whole pipeline in order:  python run_all.py [--skip-generate]

1. generate + seed MySQL / MongoDB / external files
2. ETL into PostgreSQL (staging -> star schema), DQ + reconciliation
3. EDA figures       4. ML models (scores written back to dw)
5. RAG vector index (Ollama embeddings, TF-IDF fallback)
"""
import argparse

import config
from ai import llm, rag
from analytics import eda, ml_models
from data_gen import generate
from etl import pipeline

log = config.get_logger("run_all")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-generate", action="store_true")
    a = ap.parse_args()
    if not a.skip_generate:
        generate.main()
    pipeline.run(rebuild=not a.skip_generate)
    eda.run()
    ml_models.run()
    log.info("RAG index: %s", rag.build_index())
    log.info("Local Llama available: %s", llm.is_available())
    log.info("Done. Start the app with:  streamlit run app/streamlit_app.py")
