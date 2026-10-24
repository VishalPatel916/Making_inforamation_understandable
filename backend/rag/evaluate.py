"""
Retrieval check: does search return the right document for known questions, and nothing
for unrelated ones?

    cd backend && ./venv/bin/python -m rag.evaluate

Each case is a question and the documents (file names without .md, exact) that may
answer it; one of them must be in the top 6. An empty list means the question is
unrelated and search must return nothing. Exits with code 1 if any case fails, so it
can run in CI. Add cases when you add knowledge.
"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND / ".env")

from .embeddings import embed_query  # noqa: E402
from .retriever import KnowledgeIndex  # noqa: E402

GUIDELINES = ["tif-guidelines-management-tdt-2025", "iap-pho-thalassemia-guidelines-2023",
              "nhm-guidelines-hemoglobinopathies"]

CASES = [
    ("How do I check if I am eligible for PM-JAY at the hospital?", ["pm-jay-process-flow", "government-health-schemes"]),
    ("Can thalassemia patients get a railway ticket concession?", ["railway-concession-form"]),
    ("What are the types of thalassemia?", ["understanding-thalassemia"] + GUIDELINES),
    ("How often does a thalassemia major child need blood transfusion?", GUIDELINES),
    ("What is iron chelation and why is it needed?", GUIDELINES),
    ("Is bone marrow transplant a cure? Is there financial help for it?", ["support-projects"] + GUIDELINES),
    ("Do thalassemia patients have to pay processing charges for blood?", ["nbtc-blood-processing-charges-2022"]),
    ("Can a government employee caring for a disabled child avoid transfer?", ["dopt-transfer-exemption-caregivers-2018"]),
    ("How is thalassemia disability percentage assessed for a certificate?", ["gazette-disability-assessment-guidelines-2024"]),
    ("How can carrier screening prevent thalassemia major?", GUIDELINES + ["understanding-thalassemia"]),
    ("How do I contact Thalassemics India?", ["contact-thalassemics-india"]),
    ("Who can donate blood? What is the minimum weight?", ["donor-eligibility"]),
    ("How long after a tattoo can I donate blood?", ["donor-eligibility"]),
    ("How can I organise a blood donation camp?", ["get-involved-donate-volunteer", "blood-donation"]),
    # Hindi / Telugu questions must find English passages (embedding search).
    ("थैलेसीमिया मेजर में कितनी बार खून चढ़ाना पड़ता है?", GUIDELINES),
    ("पीएम-जय योजना में अस्पताल में क्या प्रक्रिया है?", ["pm-jay-process-flow", "government-health-schemes"]),
    ("థలసేమియా రోగులకు రైల్వే రాయితీ లభిస్తుందా?", ["railway-concession-form"]),
    ("రక్తదానం చేయడానికి కనీస బరువు ఎంత?", ["donor-eligibility"]),
    # Unrelated questions: nothing should come back ("no platform information").
    ("What is the capital of France?", []),
    ("How do I cook chicken biryani?", []),
]


def main() -> int:
    index = KnowledgeIndex(BACKEND / "knowledge" / ".index", embed_query)
    if not index.ready:
        print("No index — run: ./venv/bin/python -m rag.ingest")
        return 1
    print(f"index: {len(index.chunks)} passages, embeddings: {index.embeddings is not None}\n")

    passed = 0
    for question, expected in CASES:
        results = index.search(question, k=6)  # the app searches every document for every role
        docs = [Path(r.doc).stem for r in results]
        ok = (not results) if not expected else any(d in expected for d in docs)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {question}")
        if results:
            print(f"       top: {results[0].doc} p{results[0].page} (sim {results[0].similarity:.2f})")
        if not ok:
            print(f"       expected {expected or 'no results'}, got: {docs}")
    print(f"\n{passed}/{len(CASES)} cases passed")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
