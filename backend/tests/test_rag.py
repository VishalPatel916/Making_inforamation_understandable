import json

import numpy as np

from rag.documents import _looks_like_text, chunk_document
from rag.retriever import KnowledgeIndex, tokenize


def test_hindi_and_telugu_sentences_are_text_not_noise():
    hindi = "थैलेसीमिया एक आनुवंशिक रक्त विकार है जिसमें शरीर पर्याप्त हीमोग्लोबिन नहीं बनाता और मरीज़ को नियमित रूप से रक्त चढ़ाना पड़ता है"
    telugu = "థలసేమియా ఒక జన్యుపరమైన రక్త వ్యాధి ఇందులో శరీరం తగినంత హిమోగ్లోబిన్ తయారు చేయదు కాబట్టి రోగికి క్రమం తప్పకుండా రక్తం ఎక్కించాలి"
    assert _looks_like_text(hindi)
    assert _looks_like_text(telugu)
    assert not _looks_like_text("12 34 5.6 78 90 11 12 13 14 15 16 17 18 19")


def test_passage_keywords_keep_only_matching_passages():
    para = lambda topic: (f"This section explains the assessment of {topic} for the disability certificate "
                          "with the steps, the documents needed and how the percentage is worked out. ") * 20
    text = ("---\ntitle: \"Gazette\"\npassage_keywords: [thalass]\n---\n\n"
            "# Hearing\n\n" + para("hearing loss") + "\n\n# Blood\n\n" + para("thalassemia"))
    chunks = chunk_document("documents/gazette.md", text)
    assert chunks and all("thalassemia" in c.text for c in chunks)


def test_tokenize_folds_plurals_and_drops_stopwords():
    assert tokenize("The transfusions are needed") == ["transfusion", "needed"]


def build_index(tmp_path, vectors, texts):
    (tmp_path / "chunks.jsonl").write_text("\n".join(json.dumps({
        "doc": f"d{i}.md", "title": f"Doc {i}", "source_name": "s", "source_url": "", "roles": ["patient"],
        "area": "general", "page": None, "heading": "", "text": t, "note": ""}) for i, t in enumerate(texts)),
        encoding="utf-8")
    v = np.asarray(vectors, dtype=np.float32)
    np.save(tmp_path / "embeddings.npy", v / np.linalg.norm(v, axis=1, keepdims=True))
    np.save(tmp_path / "embedded_mask.npy", np.ones(len(texts), bool))
    (tmp_path / "meta.json").write_text(json.dumps({"documents": len(texts)}))


def test_unrelated_question_gets_no_passages(tmp_path):
    build_index(tmp_path, [[1, 0, 0], [0.9, 0.1, 0]], ["blood donation rules", "donor weight rules"])
    related = KnowledgeIndex(tmp_path, lambda q: [1, 0, 0]).search("donation rules", k=6)
    unrelated = KnowledgeIndex(tmp_path, lambda q: [0, 0, 1]).search("capital of France", k=6)
    assert [p.doc for p in related][:1] == ["d0.md"]
    assert unrelated == []


def test_keyword_search_still_works_without_embeddings(tmp_path):
    build_index(tmp_path, [[1, 0, 0], [0, 1, 0]], ["railway concession form", "iron chelation"])
    results = KnowledgeIndex(tmp_path, lambda q: None).search("railway concession", k=6)
    assert results and results[0].doc == "d0.md"
