# ABOUTME: Checks the dashboard exposes its live judgment and camera analysis tables.
# ABOUTME: Keeps the requested columns and manual capture controls in the rendered page.

import os
import sys
from html.parser import HTMLParser
from pathlib import Path

os.environ["TESTING"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from web_dashboard import app  # noqa: E402


class DashboardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def test_dashboard_has_judgment_and_camera_tables_before_legacy_panels():
    response = app.test_client().get("/")
    assert response.status_code == 200
    parser = DashboardParser()
    parser.feed(response.get_data(as_text=True))
    elements = parser.elements

    def position(element_id):
        return next(
            index
            for index, (_, attrs) in enumerate(elements)
            if attrs.get("id") == element_id
        )

    assert (
        position("judgment-rows")
        < position("camera-analysis-rows")
        < position("ai-messages")
    )
    assert position("refresh-all-btn") < position("camera-grid")
    assert len([tag for tag, _ in elements if tag == "table"]) == 2
    assert (
        len(
            [
                tag
                for tag, attrs in elements
                if tag == "th" and attrs.get("scope") == "col"
            ]
        )
        == 12
    )
    assert any(
        tag == "script" and attrs.get("src") == "/static/dashboard.js"
        for tag, attrs in elements
    )
