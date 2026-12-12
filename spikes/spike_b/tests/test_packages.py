"""Item 5: pinned versions and verified import paths (Doc 07 §3.1, §22.1)."""
import importlib
import importlib.metadata as md

import pytest

PINS = {"langchain": "1.6.0", "langchain-core": "1.9.4", "langchain-text-splitters": "1.2.0",
        "langchain-postgres": "0.0.19", "langchain-google-genai": "4.6.0", "langchain-pymupdf4llm": "2.2.0",
        "langchain-docling": "3.0.0", "langchain-classic": "1.1.0", "google-genai": "3.9.0"}

IMPORTS = [
    ("langchain_pymupdf4llm", "PyMuPDF4LLMLoader"), ("langchain_docling", "DoclingLoader"),
    ("langchain_text_splitters", "MarkdownHeaderTextSplitter"), ("langchain_text_splitters", "RecursiveCharacterTextSplitter"),
    ("langchain_postgres", "PGVectorStore"), ("langchain_postgres", "PGEngine"),
    ("langchain_postgres.v2.hybrid_search_config", "HybridSearchConfig"),
    ("langchain_postgres.v2.hybrid_search_config", "reciprocal_rank_fusion"),
    ("langchain_core.indexing", "index"), ("langchain_classic.indexes", "SQLRecordManager"),
    ("langchain.agents", "create_agent"), ("langchain.agents.middleware", "ToolCallLimitMiddleware"),
    ("langchain.agents.middleware", "ModelCallLimitMiddleware"),
    ("langchain_classic.retrievers", "ContextualCompressionRetriever"),
    ("langchain_classic.retrievers.document_compressors", "CrossEncoderReranker"),
    ("langchain_classic.retrievers", "ParentDocumentRetriever"),
    ("langchain_google_genai", "GoogleGenerativeAIEmbeddings"),
]


@pytest.mark.parametrize("pkg,version", PINS.items())
def test_pinned(pkg, version):
    assert md.version(pkg) == version


@pytest.mark.parametrize("mod,name", IMPORTS)
def test_import_paths(mod, name):
    assert hasattr(importlib.import_module(mod), name)


def test_retriever_helpers_are_not_in_langchain_v1():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("langchain.retrievers")
