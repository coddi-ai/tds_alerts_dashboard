import dash

from dashboard.auth import current_dashboard_user_data
from dashboard.tabs.tab_ai_evaluation import create_layout, not_allowed_layout
from src.data import ai_evaluation_access as access
from src.data import ai_evaluation_store as store
from src.i18n import page_title


def layout(**kwargs):
    # The route guard already sends anyone else away; this is the second check, on the server, for the page itself.
    if not access.can_evaluate(current_dashboard_user_data()):
        return not_allowed_layout()
    return create_layout(store.active_round(), store.storage_mode())


dash.register_page(__name__, path="/evaluation/oil", title=page_title("page.title.evaluation_oil"), layout=layout)
