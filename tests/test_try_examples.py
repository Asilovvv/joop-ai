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
