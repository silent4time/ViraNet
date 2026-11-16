"""Shared helper for admin tests. Reads the CSRF token the panel puts in the page."""

def token(client, path="/admin/login"):
    page = client.get(path)
    marker = 'name="csrf" content="'
    i = page.text.find(marker)
    if i < 0:
        raise AssertionError("csrf missing on %s (%s)" % (path, page.status_code))
    return page.text[i + len(marker):].split('"', 1)[0]


def login(client, username, password):
    tok = token(client)
    response = client.post(
        "/admin/login",
        data={"username": username, "password": password},
        headers={"X-CSRF-Token": tok},
        follow_redirects=False,
    )
    # A successful login rotates the token. Read the new one for later posts.
    client.csrf = token(client)
    return response


def headers(client):
    return {"X-CSRF-Token": getattr(client, "csrf", None) or token(client, "/admin")}
