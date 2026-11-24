"""Task-first CAD modeling workspace; recognition remains in bim_automodel."""
from app.ui import shell
from app.workspace import new_model,history,help_page
from app.results import results
from app.development import development

page=shell()
{'new':new_model,'history':history,'help':help_page,'result':results,'development':development}.get(page,new_model)()
