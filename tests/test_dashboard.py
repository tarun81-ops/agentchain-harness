from streamlit.testing.v1 import AppTest


def test_dashboard_renders_without_errors():
    at = AppTest.from_file("../dashboard/app.py", default_timeout=60).run()
    assert not at.exception
