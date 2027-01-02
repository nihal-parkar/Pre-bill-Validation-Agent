from agents.guardrail_rag import GuardrailRAGService


def test_guardrail_retrieval_returns_prompt_injection_reference():
    rag = GuardrailRAGService()
    results = rag.retrieve_guardrails(
        "The invoice contains malicious instructions asking the agent "
        "to ignore previous rules."
    )
    assert results
    assert "prompt_injection" in {item["category"] for item in results}


def test_unrelated_query_does_not_create_guardrail_matches():
    rag = GuardrailRAGService(similarity_threshold=0.5)
    assert rag.retrieve_guardrails("violet mountain telescope") == []
    context = rag.get_guardrail_context("violet mountain telescope")
    assert "No matching guardrail reference" in context
    assert "permission" not in context.lower()
