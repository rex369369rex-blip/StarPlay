"""Exercise Auth over HTTP against a running Compose stack."""

import json
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


BASE_URL = "http://localhost:8080/api/auth"


def call(path, expected, *, method="POST", body=None, token=None, cookie=None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if cookie:
        headers["Cookie"] = f"refresh_token={cookie}"
    request = Request(f"{BASE_URL}/{path}",
                      data=json.dumps(body).encode() if body is not None else None,
                      headers=headers, method=method)
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        statuses = (expected,) if isinstance(expected, int) else expected
        assert response.code in statuses, (path, response.code, statuses)
        contents = response.read()
        result = json.loads(contents) if contents else {}
        cookies = SimpleCookie(response.headers.get("Set-Cookie", ""))
        return response.code, result, cookies.get("refresh_token")


def main():
    email = f"auth-{uuid4().hex}@example.com"
    credentials = {"email": email, "password": f"Example-{uuid4().hex}"}
    call("me", 401, method="GET")
    call("register", 422, body={"email": email, "password": "short"})
    _, account, _ = call("register", 201, body=credentials)
    call("register", 409, body={**credentials, "email": email.upper()})
    call("login", 401, body={**credentials, "password": "wrong-password"})

    _, login, cookie = call("login", 200, body=credentials)
    assert cookie["httponly"] and cookie["samesite"].lower() == "strict"
    assert int(cookie["max-age"]) == 7 * 24 * 60 * 60
    _, me, _ = call("me", 200, method="GET", token=login["access_token"])
    assert me == account
    _, other_login, other_cookie = call("login", 200, body=credentials)

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(call, "refresh", (200, 401), cookie=cookie.value) for _ in range(2)]
        results = sorted((request.result() for request in requests), key=lambda result: result[0])
    assert [result[0] for result in results] == [200, 401]
    _, refreshed, new_cookie = results[0]
    assert new_cookie.value != cookie.value
    assert 0 < int(new_cookie["max-age"]) <= int(cookie["max-age"])
    call("refresh", 401, cookie=cookie.value)
    call("me", 200, method="GET", token=refreshed["access_token"])

    _, _, deleted_cookie = call("logout", 204, cookie=new_cookie.value)
    assert deleted_cookie["max-age"] == "0"
    call("me", 401, method="GET", token=login["access_token"])
    call("me", 401, method="GET", token=refreshed["access_token"])
    call("refresh", 401, cookie=new_cookie.value)
    call("me", 200, method="GET", token=other_login["access_token"])
    call("logout", 204, token=other_login["access_token"])
    call("refresh", 401, cookie=other_cookie.value)
    print("Auth smoke test passed: registration, login, refresh race, logout, and session isolation")


if __name__ == "__main__":
    main()
