"""The test chat's example questions are one tap away (design pass of 7 Dec)."""

from urllib.parse import urlencode

from .test_web import client, login  # noqa: F401 - the client fixture


def test_example_chips_send_the_question(client, business):
    token = login(client)
    page = client.get("/panel/try").text
    assert 'formnovalidate name="text" value="' in page and "нажмите пример" in page
    example = page.split('formnovalidate name="text" value="')[1].split('"')[0]
    body = urlencode([("text", example), ("csrf", token), ("text", "")])  # the pressed chip first, then the empty box: as Chromium sends it
    r = client.post("/panel/try", content=body, headers={"content-type": "application/x-www-form-urlencoded"},
                    follow_redirects=True)
    assert example in r.text and "нажмите пример" not in r.text


def test_a_long_example_wraps_instead_of_running_off_a_phone(client):
    """«Готов мой заказ? Квитанция 1042, телефон 0555 121 212» is 66 characters: as one line it made the page
    scroll sideways at 390 px (repair, cargo, auto parts, driving schools). The chip's own rule must undo `.chip`'s
    nowrap."""
    import re

    css = client.get("/static/app.css").text
    rule = re.search(r"\.try-examples \.chip \{([^}]*)\}", css).group(1)
    assert "white-space: normal" in rule and "max-width: 100%" in rule
    assert "white-space: nowrap" in re.search(r"^\.chip \{([^}]*)\}", css, re.M).group(1)  # status chips stay on one line
