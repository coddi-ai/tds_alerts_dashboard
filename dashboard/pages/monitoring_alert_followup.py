import dash

from dashboard.tabs.tab_alert_followup import create_layout
from src.i18n import page_title


def layout(**kwargs):
    return create_layout()


dash.register_page(__name__, path="/monitoring/alert-followup", title=page_title("page.title.monitoring_alert_followup"), layout=layout)
