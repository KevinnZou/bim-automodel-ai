"""Task-first CAD modeling workspace; recognition remains in bim_automodel."""
from app.ui import shell,developer_navigation
from app.workspace import new_model,history,help_page
from app.results import results
from app.development import development
from app.model_settings import model_settings
from bim_automodel.llm_config import model_scope

page=shell()
config=model_settings()
developer_navigation(page)
with model_scope(config):
    {'new':new_model,'history':history,'help':help_page,'result':results,'development':development}.get(page,new_model)()
