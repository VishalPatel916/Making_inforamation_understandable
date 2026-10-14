"""
Retrieval check: does search return the right document for known questions?

    cd backend && ./venv/bin/python -m rag.evaluate

Each case lists the role, the question, and a substring of the document path that
should appear in the top results. Add cases when you add knowledge.
"""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND / ".env")

from .embeddings import embed_query  # noqa: E402
from .retriever import KnowledgeIndex  # noqa: E402

CASES = [
    ("patient", "How do I check if I am eligible for PM-JAY at the hospital?", "pm-jay"),
    ("patient", "Can thalassemia patients get a railway ticket concession?", "railway"),
    ("patient", "What are the types of thalassemia?", "understanding-thalassemia"),
    ("patient", "How often does a thalassemia major child need blood transfusion?", "guidelines"),
    ("patient", "What is iron chelation and why is it needed?", "guidelines"),
    ("patient", "Is bone marrow transplant a cure? Is there financial help for it?", "support-projects"),
    ("patient", "Do thalassemia patients have to pay processing charges for blood?", "nbtc-blood-processing"),
    ("patient", "Can a government employee caring for a disabled child avoid transfer?", "dopt-transfer"),
    ("patient", "How is thalassemia disability percentage assessed for a certificate?", "gazette"),
    ("patient", "How can carrier screening prevent thalassemia major?", ""),  # any doc; just must return
    ("patient", "How do I contact Thalassemics India?", "contact-thalassemics-india"),
    ("donor", "Who can donate blood? What is the minimum weight?", "donor-eligibility"),
    ("donor", "How can I organise a blood donation camp?", "get-involved"),
    # Hindi / Telugu questions must find English passages (embedding search).
    ("patient", "थैलेसीमिया मेजर में कितनी बार खून चढ़ाना पड़ता है?", "guidelines"),
    ("patient", "पीएम-जय योजना में अस्पताल में क्या प्रक्रिया है?", "pm-jay"),
    ("patient", "థలసేమియా రోగులకు రైల్వే రాయితీ లభిస్తుందా?", "railway"),
    ("donor", "రక్తదానం చేయడానికి కనీస బరువు ఎంత?", "donor-eligibility"),
]


def main() -> None:
    index = KnowledgeIndex(BACKEND / "knowledge" / ".index", embed_query)
    if not index.ready:
        raise SystemExit("No index — run: ./venv/bin/python -m rag.ingest")
    print(f"index: {len(index.chunks)} passages, embeddings: {index.embeddings is not None}\n")

    hits = 0
    for role, question, expected in CASES:
        results = index.search(question, role=role, k=6)
        docs = [r.doc for r in results]
        ok = bool(results) and (not expected or any(expected in d for d in docs))
        hits += ok
        top = results[0] if results else None
        print(f"{'PASS' if ok else 'FAIL'}  [{role}] {question}")
        if top:
            print(f"       top: {top.doc} p{top.page} (sim {top.similarity:.2f})")
        if not ok:
            print(f"       expected '{expected}' in: {docs}")
    print(f"\n{hits}/{len(CASES)} questions found the expected document in the top 6")


if __name__ == "__main__":
    main()
