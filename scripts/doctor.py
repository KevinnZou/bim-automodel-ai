import json,os,platform
from importlib.metadata import version
from dotenv import load_dotenv
from bim_automodel.ingestion import converter_status
from bim_automodel.dwg import conversion_capabilities
from bim_automodel.pipeline import ROOT
load_dotenv(ROOT/'.env',override=False)
print(json.dumps({'python':platform.python_version(),'dependencies':{n:version(n) for n in ['ezdxf','ifcopenshell','ifctester','pymupdf','streamlit']},
 'oda_converter_available':converter_status(),'dwg_conversion':conversion_capabilities(),'llm_key_configured':bool(os.getenv('LLM_API_KEY')),
 'llm_model_configured':bool(os.getenv('LLM_MODEL'))},indent=2))
