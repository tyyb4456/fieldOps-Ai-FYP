"""Tiny live check of gemini-embedding-2 (< 1k tokens). Prints shapes and similarities only, never the key."""
import json, math, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1])))
from spike.config import RESULTS, google_api_key
from spike.embeddings import GeminiEmbeddings

def cos(a, b): return sum(x*y for x, y in zip(a, b)) / (math.sqrt(sum(x*x for x in a)) * math.sqrt(sum(y*y for y in b)))
docs = ["Grundfos ALPHA > Alarms\nCode 51 (Blocked motor). Display shows E1 and the pump stops. Remove the pump head and the deposits.",
        "Lennox GWB9 > Venting\nThe vent pipe must slope back toward the boiler a minimum of 1/4 inch per foot.",
        "Carrier 37MAHA > Refrigerant\nCheck the refrigerant charge using the superheat method."]
q = "pump shows E1 and will not run"
r = {}
e = GeminiEmbeddings()
dv = e.embed_documents(docs); qv = e.embed_query(q)
r["ours"] = {"n_vectors": len(dv), "dims": len(dv[0]), "norm": round(math.sqrt(sum(x*x for x in dv[0])), 4),
             "sims": [round(cos(qv, d), 4) for d in dv], "api_calls": e.api_calls}
# LangChain's class as shipped (sends task_type, no prefixes)
from langchain_google_genai import GoogleGenerativeAIEmbeddings
try:
    lc = GoogleGenerativeAIEmbeddings(model="gemini-embedding-2", google_api_key=google_api_key(), output_dimensionality=768)
    ldv = lc.embed_documents(docs); lqv = lc.embed_query(q)
    r["langchain"] = {"n_vectors": len(ldv), "dims": len(ldv[0]), "sims": [round(cos(lqv, d), 4) for d in ldv]}
except Exception as ex:
    r["langchain"] = {"error": f"{type(ex).__name__}: {str(ex)[:300]}"}
# Aggregation check with a bare list of strings
from google.genai import types
res = e.client.models.embed_content(model="gemini-embedding-2", contents=docs, config=types.EmbedContentConfig(output_dimensionality=768))
r["bare_list_of_strings_vectors"] = len(res.embeddings)
print(json.dumps(r, indent=1))
(RESULTS / "embedding_smoke.json").write_text(json.dumps(r, indent=1))
